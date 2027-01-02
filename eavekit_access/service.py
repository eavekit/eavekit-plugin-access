"""谁有哪些权限，和改动时的规矩。不认识 HTTP，也不提交，由调用的一方提交。

能分权限的人不能超出自己：只能给出自己有的，不能改自己的角色，不能动权限比自己高的人和角色。
“高”是指对方有他没有的权限，各有各的也算。这件事都化成一句：哪些角色他够不着（Eyes.high）。
"""

import logging
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from eavekit import KitError, Permission, Refuse
from sqlalchemy import and_, delete, func, insert, or_, select, update
from sqlalchemy.orm import Session

from .store import KEY, LONGEST, NOTE, members, now_ms, perms, roles, state
from .text import T, every, join

log = logging.getLogger("eavekit.access")
READ, ROLES, ASSIGN = "access:read", "access:roles", "access:assign"
STALE, LAST = T("stale"), T("last")


@dataclass(frozen=True)
class Grants:
    """一个人现在的权限。站点放在这个人身上，原样传回 can，不拆开看。"""

    owner: bool = False
    perms: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Role:
    """给别的插件和站点看的角色。"""

    id: int
    name: str
    owner: bool
    active: bool


@dataclass(frozen=True)
class Full:
    """一个角色的全部。perms 是库里存的，插件卸载了的也在。"""

    id: int
    name: str
    note: str
    owner: bool
    active: bool
    perms: frozenset[str]


@dataclass(frozen=True)
class Note:
    """要记进操作日志的一条。空的（None）是什么都没变。"""

    action: str
    target: str
    detail: str = ""


@dataclass
class Eyes:
    """站在一个人的位置看：他有什么，够不着哪些角色。"""

    id: int
    owner: bool
    perms: frozenset[str]  # 现在真的有的
    mine: frozenset[int]  # 他的角色，停用的也算
    all: dict[int, Full]
    high: frozenset[int] = field(default=frozenset())  # 权限超出他的角色，站长总在里面。他自己是站长时是空的

    def why_role(self, role: Full, mixed: Collection[int]) -> str:
        """不能改这个角色的原因，空的就是能改。mixed 是有用户同时还有更高角色的那些角色。"""
        if role.owner:
            return T("no.builtin")
        if self.owner:
            return ""
        if role.id in self.mine:
            return T("no.mine")
        if role.id in self.high:
            return T("no.high")
        return T("no.mixed") if role.id in mixed else ""

    def why_user(self, id: int, has: Collection[int]) -> str:
        if self.owner:
            return ""
        if id == self.id:
            return T("no.self")
        return T("no.user.high") if self.high & set(has) else ""

    def why_grant(self, role: Full) -> str:
        """不能把这个角色给人、也不能从别人那里移除的原因。"""
        if role.id not in self.high:
            return ""
        return T("no.owner") if role.owner else T("no.grant")


def _text(value: str, longest: int, what: str) -> str:
    value = value.strip()
    if len(value) > longest or not value.isprintable():
        raise Refuse(T("long", what=what, most=longest), 422)
    return value


def _called(row: Any) -> str:
    """角色的名称。站长这个角色的能换语言。"""
    return T("owner") if row.owner else row.name


class Service:
    """能力 access。都跟着调用的一方提交。"""

    def __init__(self, kit: Any, owner_only: Mapping[str, str]) -> None:
        self.kit, self.owner_only = kit, owner_only
        self._warned: set[str] = set()

    # ---------------- 站点用的 ----------------

    @property
    def declared(self) -> dict[str, Permission]:
        """装着的插件声明的全部权限。随时可能装上新的，所以每次现取。"""
        return {x.key: x for x in self.kit.permissions}

    def _live(self, stored: Iterable[str]) -> frozenset[str]:
        """库里存的，去掉没有插件声明的和仅限站长的：就算有人直接写进库里，也不生效。"""
        return frozenset(k for k in stored if k in self.declared and k not in self.owner_only)

    def grants(self, db: Session, id: int) -> Grants:
        """这个人现在的权限，只查一次。没分配过的什么也没有；读不到就抛错，让请求失败。"""
        rows = db.execute(select(roles.c.owner, perms.c.perm).select_from(members).join(roles, roles.c.id == members.c.role_id)
                          .outerjoin(perms, perms.c.role_id == roles.c.id).where(members.c.user_id == id, roles.c.active)).all()
        if any(r.owner for r in rows):
            return Grants(True, frozenset(self.declared))
        return Grants(False, self._live({r.perm for r in rows if r.perm is not None}))

    def can(self, grants: Any, key: str) -> bool:
        """不连数据库。不是 grants() 给的、键没有声明过，都是没有，站长也一样。"""
        if isinstance(grants, Grants) and key in grants.perms:
            return True
        if key not in self.declared and key not in self._warned:
            self._warned.add(key)
            log.warning("没有插件声明过权限 %s，按没有权限处理", key)
        return False

    def who_can(self, db: Session, key: str) -> list[int]:
        """谁有这项权限，只给没停用的人。"""
        if key not in self.declared:
            return []
        has = roles.c.owner if key in self.owner_only else or_(roles.c.owner, perms.c.perm.is_not(None))
        got = db.scalars(select(members.c.user_id).distinct().join(roles, roles.c.id == members.c.role_id)
                         .outerjoin(perms, and_(perms.c.role_id == roles.c.id, perms.c.perm == key)).where(roles.c.active, has))
        return self._active(db, got)

    def roles(self, db: Session) -> list[Role]:
        return [Role(r.id, _called(r), r.owner, r.active) for r in db.execute(select(roles).order_by(roles.c.owner.desc(), roles.c.id))]

    def in_role(self, db: Session, role: int) -> list[int]:
        """这个角色里没停用的人。角色停用了就是没有人。"""
        return self._active(db, db.scalars(select(members.c.user_id).join(roles, roles.c.id == members.c.role_id).where(roles.c.id == role, roles.c.active)))

    def manages(self, db: Session, who: int, whom: int) -> bool:
        """who 能不能动 whom。站点让人停用别人、重设别人的登录方式之前要问，不然能借此拿到权限更高的账号。"""
        if who == whom:
            return True
        eyes = self.eyes(db, who)
        return not eyes.high & self._roles_of(db, [whom])[whom]

    def leaving(self, db: Session, ids: Iterable[int], deleted: bool = False) -> None:
        """站点停用用户之前调，会让站点一个可用的站长都不剩时抛 Refuse。删除用户的写 deleted=True，连同角色一起清掉。

        要在这次事务里最先调：先调它，再读用户，再改。删除时调两次：先不带 deleted 占住顺序，manages 通过以后再带上，
        角色清掉以后 manages 就看不出对方原来有什么了。"""
        gone = set(ids)
        if not gone:
            return
        self._turn(db)
        left = set(self._owners(db))
        if left & gone and not left - gone:
            raise Refuse(LAST, 409)
        if deleted and (had := list(db.scalars(select(members.c.user_id).distinct().where(members.c.user_id.in_(gone)).order_by(members.c.user_id)))):
            db.execute(delete(members).where(members.c.user_id.in_(had)))
            self._bump(db)
            self._tell(db, had)

    # ---------------- 读 ----------------

    def _active(self, db: Session, ids: Iterable[int]) -> list[int]:
        ids = sorted(set(ids))
        return [i for i, p in sorted(self.kit.host.people(db, ids).items()) if p.active] if ids else []

    def _owners(self, db: Session) -> list[int]:
        """没停用的站长。"""
        return self._active(db, db.scalars(select(members.c.user_id).join(roles, roles.c.id == members.c.role_id).where(roles.c.owner, roles.c.active)))

    def _roles_of(self, db: Session, ids: Collection[int]) -> dict[int, set[int]]:
        out: dict[int, set[int]] = {i: set() for i in ids}
        for r in db.execute(select(members).where(members.c.user_id.in_(ids))) if ids else ():
            out[r.user_id].add(r.role_id)
        return out

    def eyes(self, db: Session, id: int) -> Eyes:
        has: dict[int, set[str]] = {}
        for r in db.execute(select(perms)):
            has.setdefault(r.role_id, set()).add(r.perm)
        rows = db.execute(select(roles).order_by(roles.c.owner.desc(), roles.c.id))
        every = {r.id: Full(r.id, _called(r), r.note, r.owner, r.active, frozenset(has.get(r.id, ()))) for r in rows}
        mine = frozenset(self._roles_of(db, [id])[id] & set(every))
        if any(every[r].owner and every[r].active for r in mine):
            return Eyes(id, True, frozenset(self.declared), mine, every)
        # 比高低时看库里存的，不只看现在生效的：停用的角色、卸载了的插件，重新启用后就又有了
        stored = frozenset(k for r in mine if every[r].active for k in every[r].perms)
        return Eyes(id, False, self._live(stored), mine, every, frozenset(r.id for r in every.values() if r.owner or not r.perms <= stored))

    def mixed(self, db: Session, eyes: Eyes) -> set[int]:
        """有用户同时还有更高角色的那些角色。改它们，等于动了权限更高的人。"""
        if not eyes.high:
            return set()
        above = select(members.c.user_id).where(members.c.role_id.in_(eyes.high))
        return set(db.scalars(select(members.c.role_id).distinct().where(members.c.user_id.in_(above))))

    def version(self, db: Session) -> int:
        return db.scalar(select(state.c.version))

    def counts(self, db: Session) -> dict[int, int]:
        return {r: n for r, n in db.execute(select(members.c.role_id, func.count()).group_by(members.c.role_id))}

    def member_ids(self, db: Session, role: int, skip: int, limit: int) -> list[int]:
        """分到过角色的人，role 是 0 时不分角色。站点删掉了的也在，好把它清掉。"""
        some = select(members.c.user_id).distinct().order_by(members.c.user_id).offset(skip).limit(limit)
        return list(db.scalars(some.where(members.c.role_id == role) if role else some))

    # ---------------- 改 ----------------

    def _turn(self, db: Session) -> int:
        """轮到自己改：占住那一行，别人在改就等。返回现在的版本号。

        先写再读，读到的才是别人改完以后的；SQLite 上也是这样才排得了队。以前读出来的对象作废，免得站点拿旧的来答。"""
        db.flush()
        if db.execute(update(state).where(state.c.id == 1).values(version=state.c.version)).rowcount != 1:
            raise KitError("access_state 表里没有那一行，数据库可能没有升级完整")
        db.expire_all()
        return self.version(db)

    def _bump(self, db: Session) -> None:
        db.execute(update(state).where(state.c.id == 1).values(version=state.c.version + 1))

    def _tell(self, db: Session, users: list[int]) -> None:
        """告诉别的插件这些人的角色变了。还没提交，听的一方抛错，整件事就撤回。"""
        self.kit.emit("access.changed", db, users)

    def _start(self, db: Session, who: int, need: str, version: int) -> Eyes:
        """轮到以后重新看一遍操作的人：等的时候他可能被停用，也可能没了权限。"""
        now = self._turn(db)
        eyes = self.eyes(db, who)
        if need not in eyes.perms or not self._active(db, [who]):
            raise Refuse(T("no.may"), 403)
        if version != now:
            raise Refuse(STALE, 409)
        return eyes

    def _role(self, db: Session, eyes: Eyes, id: int) -> Full:
        if (role := eyes.all.get(id)) is None:
            raise Refuse(T("no.role"), 404)
        if why := eyes.why_role(role, self.mixed(db, eyes)):
            raise Refuse(why, 403)
        return role

    def save_role(self, db: Session, who: int, version: int, id: int | None, name: str, note: str, active: bool, keys: Collection[str]) -> tuple[int, Note | None]:
        """添加（id 是 None）或编辑一个角色。返回它的编号，和要记的一条。"""
        eyes = self._start(db, who, ROLES, version)
        name, note, new = _text(name, LONGEST, T("field.name")), _text(note, NOTE, T("field.note")), frozenset(keys)
        if not name:
            raise Refuse(T("no.name"), 422)
        old = self._role(db, eyes, id) if id is not None else None
        had = old.perms if old else frozenset()
        if (not old or name != old.name) and name in every(T("owner")) or any(r.name == name and r.id != id for r in eyes.all.values()):
            raise Refuse(T("same"), 409)
        if never := new & set(self.owner_only):
            raise Refuse(T("never", keys=sorted(never)), 403)
        if unknown := [k for k in new - had if k not in self.declared or len(k) > KEY]:
            raise Refuse(T("unknown", keys=[k[:60] for k in sorted(unknown)[:5]]), 422)
        if beyond := new - had - eyes.perms:
            raise Refuse(T("beyond", keys=sorted(beyond)), 403)
        row, now = {"name": name, "note": note, "active": active}, now_ms()
        if old and new == had and row == {k: getattr(old, k) for k in row}:
            return old.id, None
        if old:
            db.execute(update(roles).where(roles.c.id == old.id).values(**row, changed=now))
        else:
            id = db.execute(insert(roles).values(**row, owner=False, created=now, changed=now)).inserted_primary_key[0]
        if lost := had - new:
            db.execute(delete(perms).where(perms.c.role_id == id, perms.c.perm.in_(lost)))
        if more := new - had:
            db.execute(insert(perms), [{"role_id": id, "perm": k} for k in sorted(more)])
        self._bump(db)
        said = [T("said.more", what=sorted(more)) if more else "", T("said.lost", what=sorted(lost)) if lost else ""]
        if old:
            said += [T("said.name", name=old.name) if old.name != name else "", (T("said.on") if active else T("said.off")) if old.active != active else "",
                     T("said.note") if old.note != note else ""]
        return id, Note((T("log.perms") if more or lost else T("log.edit")) if old else T("log.add"), name, join(said, T("semi")))

    def remove_role(self, db: Session, who: int, version: int, id: int) -> Note:
        role = self._role(db, self._start(db, who, ROLES, version), id)
        if n := db.scalar(select(func.count()).select_from(members).where(members.c.role_id == id)):
            raise Refuse(T("used", n=n), 409)
        db.execute(delete(perms).where(perms.c.role_id == id))
        db.execute(delete(roles).where(roles.c.id == id))
        self._bump(db)
        return Note(T("log.remove"), role.name, T("said.had", what=sorted(role.perms)) if role.perms else "")

    def set_roles(self, db: Session, who: int, version: int, user: int, wanted: Collection[int]) -> Note | None:
        """把一个用户的角色换成这几个。"""
        eyes = self._start(db, who, ASSIGN, version)
        had, new = self._roles_of(db, [user])[user], set(wanted)
        if why := eyes.why_user(user, had):
            raise Refuse(why, 403)
        if new - set(eyes.all):
            raise Refuse(T("no.role"), 404)
        more, lost = new - had, had - new
        if more and user not in self.kit.host.people(db, [user]):
            raise Refuse(T("no.user"), 404)
        for id in (more | lost) & set(eyes.all):
            if why := eyes.why_grant(eyes.all[id]):
                raise Refuse(T("no.change", name=eyes.all[id].name, why=why), 403)
        if not more and not lost:
            return None
        if lost:
            db.execute(delete(members).where(members.c.user_id == user, members.c.role_id.in_(lost)))
        if more:
            db.execute(insert(members), [{"user_id": user, "role_id": id} for id in sorted(more)])
        if any(id in eyes.all and eyes.all[id].owner for id in more | lost) and not self._owners(db):
            raise Refuse(LAST, 409)
        self._bump(db)
        self._tell(db, [user])

        def names(ids: Iterable[int]) -> list[str]:
            return sorted(eyes.all[i].name if i in eyes.all else T("gone.role", id=i) for i in ids)

        return Note(T("log.assign"), T("log.user", id=user), join([T("said.more", what=names(more)) if more else "", T("said.lost", what=names(lost)) if lost else ""], T("semi")))

    def make_owner(self, db: Session, user: int) -> Note | None:
        """服务器上的命令用，不看是谁在操作。已经是站长的返回空。"""
        self._turn(db)
        if not self._active(db, [user]):
            raise Refuse(T("no.active", id=user), 404)
        top = db.scalar(select(roles.c.id).where(roles.c.owner))
        if user in self._owners(db):
            return None
        db.execute(update(roles).where(roles.c.id == top).values(active=True))
        if top not in self._roles_of(db, [user])[user]:
            db.execute(insert(members).values(user_id=user, role_id=top))
        self._bump(db)
        self._tell(db, [user])
        return Note(T("log.assign"), T("log.user", id=user), T("said.command", name=T("owner")))
