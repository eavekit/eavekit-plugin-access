"""权限插件：角色、角色有哪些权限、谁是什么角色。声明和接口放这里，表在 store.py，规矩在 service.py。"""

import logging
from collections.abc import Mapping, Sequence
from typing import Annotated, Any

from eavekit import Command, Host, KitError, Migration, Permission, Plugin, Refuse, i18n
from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import store
from .service import ASSIGN, READ, ROLES, Eyes, Grants, Note, Role, Service
from .text import T

__all__ = ["Access", "Grants", "Role"]
log = logging.getLogger("eavekit.access")
PAGE = 50
NOBODY = T("nobody")

# 有了就约等于站长的，只有站长能有，不能分给别的角色。站点可以再加，不能减
OWNER_ONLY = {
    "manager:install": T("only.install"),
    "manager:use": T("only.use"),
}
# 能分给别的角色，勾选时说明后果。站点可以再加，也可以换说法
SENSITIVE = {
    ROLES: T("why.roles"),
    ASSIGN: T("why.assign"),
    "login:manage": T("why.login"),
    "login:reset": T("why.reset"),
    "security:address": T("why.address"),
    "deploy:manage": T("why.deploy"),
    "backup:run": T("why.backup"),
    "files:restricted": T("why.files"),
}

Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
Key = Annotated[str, Field(min_length=1, max_length=store.KEY)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int  # 打开页面时的版本号，变了就不收


class RoleIn(In):
    name: str = Field(min_length=1, max_length=200)
    note: str = Field("", max_length=1000)
    active: bool = True
    perms: list[Key] = Field(max_length=5000)


class UserIn(In):
    roles: list[int] = Field(max_length=1000)


class Find(BaseModel):
    """姓名放在请求体里，不放网址：网址会留在服务器的访问日志里。"""
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=100)
    skip: int = Field(0, ge=0, le=10**9)


class Access(Plugin):
    name = "access"
    title = "权限"
    about = "按角色管理用户权限，支持分级授权和操作日志，适合多人使用的后台"
    tags = ("安全", "用户")
    protocol = "0.1"
    version = "0.1.1"
    project = "eavekit/eavekit-plugin-access"
    needs = ("people", "step_up")
    uses = ("safety",)
    provides = ("access",)
    emits = ("access.changed",)
    essential = True  # 它坏了不能照常开门
    metadata = store.meta
    migrations = (Migration("begin", store.begin, new_site=True),)
    permissions = (Permission(READ, T("perm.read"), T("plugin.title")), Permission(ROLES, T("perm.roles"), T("plugin.title")),
                   Permission(ASSIGN, T("perm.assign"), T("plugin.title")))
    slots = {"monitor.checks": "checks"}
    commands = (Command("owner", "将一名用户设为站长", "make_owner", "owner_options"),)  # i18n: 服务器命令

    def __init__(self, permissions: Sequence[Permission] = (), owner_only: Mapping[str, str] | None = None, sensitive: Mapping[str, str] | None = None) -> None:
        """三样都可以不给。permissions 是站点自己的权限，写了才能分给角色；owner_only 和 sensitive 写成 {键: 原因}，加到内置的名单里。"""
        self.permissions = (*type(self).permissions, *permissions)
        self.owner_only = {**(owner_only or {}), **OWNER_ONLY}
        self.sensitive = {**SENSITIVE, **(sensitive or {})}
        if locked := sorted(k for k in (READ, ROLES, ASSIGN) if k in self.owner_only):
            log.info("%s 设为仅限站长，其他角色不能管理权限", "、".join(locked))

    def setup(self, kit):
        super().setup(kit)
        self.service = Service(kit, self.owner_only)
        kit.provide("access", self.service)

    def start(self):
        if not self.recorded():
            raise KitError("权限插件需要操作日志：安装安全防护插件，或由站点实现 Host.audit", self.name)
        with self.kit.host.session() as db:
            if not self.service._owners(db):
                log.warning(NOBODY)

    def recorded(self) -> bool:
        """有没有人记操作日志。站点没写 audit，防护插件又没装或停用了，拿到的就是什么也不做的那个。"""
        return getattr(self.kit.host.audit, "__func__", None) is not Host.audit

    def checks(self, db) -> dict[str, str]:
        return {} if self.service._owners(db) else {"access owner": NOBODY}

    # ---------------- 命令 ----------------

    def owner_options(self, parser):
        parser.add_argument("user", type=int, help="用户编号")  # i18n: 服务器命令

    def make_owner(self, args) -> int:
        if not self.recorded():
            print("没有操作日志，未做更改")  # i18n: 服务器命令
            return 1
        with self.kit.host.session() as db:
            try:
                done = self.service.make_owner(db, args.user)
            except Refuse as e:
                print(e.detail)
                return 1
            if done:
                self.kit.host.audit(db, None, done.action, done.target, done.detail)
                db.commit()
        print(f"用户 {args.user} 已设为站长" if done else f"用户 {args.user} 已经是站长")  # i18n: 服务器命令
        return 0

    # ---------------- 接口 ----------------

    def change(self, db, request, me, what: str, do) -> Any:
        """改动都走这里：验证身份，结束认人时的事务，轮到自己再核对和改，和操作日志一起提交。"""
        host, who = self.kit.host, me.id
        if not self.recorded():
            raise HTTPException(503, i18n.local(T("no.log")))
        host.step_up(db, request, me, what)
        db.commit()
        got = do(who)
        note = got if isinstance(got, Note) or got is None else got[1]
        if note:
            host.audit(db, me, note.action, note.target, note.detail, request)
        db.commit()
        return got

    def catalog(self, eyes: Eyes, used: set[str]) -> list[dict]:
        """全部权限，按插件分组。站点自己的按它写的分组。"""
        own, out = {x.key for x in type(self).permissions}, {}
        for p in self.kit.plugins:
            for x in p.permissions:
                group = (x.group or T("site")) if p is self and x.key not in own else i18n.about(p)[0] or p.name
                level = "owner" if x.key in self.owner_only else "sensitive" if x.key in self.sensitive else ""
                out.setdefault(group, []).append({
                    "key": x.key, "name": x.name, "level": level, "why": self.owner_only.get(x.key) or self.sensitive.get(x.key, ""),
                    "mine": x.key in eyes.perms, "used": x.key in used})
        return i18n.local([{"title": k, "items": v} for k, v in out.items()])

    def users(self, db, me, ids: list[int], people: Mapping[int, Any], version: int, more: bool, listed: bool) -> dict:
        has, eyes = self.service._roles_of(db, ids), self.service.eyes(db, me.id)
        may, items = ASSIGN in eyes.perms, []
        for i in ids:
            p, why = people.get(i), eyes.why_user(i, has[i])
            items.append({"id": i, "name": p.name if p else "", "active": bool(p and p.active), "gone": p is None, "roles": sorted(has[i]),
                          "can": may and not why, "why": why if may else ""})
        return i18n.local({"version": version, "more": more, "listed": listed, "items": items})

    def routers(self):
        host, service = self.kit.host, self.service
        api = APIRouter(prefix="/access")

        @api.get("/me")
        def mine(me=host.user(), db=host.db()):
            """自己有哪些权限，前端的 can 用它。以站点的 can 为准，和接口查的一样"""
            return {"owner": service.grants(db, me.id).owner, "perms": sorted(k for k in service.declared if host.can(me, k))}

        @api.get("/roles")
        def roles(me=host.user(READ), db=host.db()):
            """全部角色和全部权限"""
            version, eyes, counts = service.version(db), service.eyes(db, me.id), service.counts(db)
            mixed, may, give, known, items = service.mixed(db, eyes), ROLES in eyes.perms, ASSIGN in eyes.perms, service.declared, []
            for r in eyes.all.values():
                why, stop = eyes.why_role(r, mixed), eyes.why_grant(r)
                items.append({
                    "id": r.id, "name": r.name, "note": r.note, "owner": r.owner, "active": r.active, "users": counts.get(r.id, 0),
                    "perms": sorted(k for k in r.perms if k in known and k not in self.owner_only), "lost": sorted(k for k in r.perms if k not in known),
                    "can": may and not why, "why": why if may or r.owner else "", "give": give and not stop, "stop": stop})
            return {"version": version, "me": {"id": me.id, "owner": eyes.owner, "roles": may, "assign": give},
                    "groups": self.catalog(eyes, {k for r in eyes.all.values() for k in r.perms}), "items": i18n.local(items)}

        @api.post("/roles")
        def add(body: RoleIn, request: Request, me=host.user(ROLES), db=host.db()):
            """添加角色"""
            return {"id": self.change(db, request, me, T("act.add"), lambda who: service.save_role(db, who, body.version, None, body.name, body.note, body.active, body.perms))[0]}

        @api.post("/roles/{id}")
        def edit(id: Id, body: RoleIn, request: Request, me=host.user(ROLES), db=host.db()):
            """编辑角色，启用或停用也用它"""
            return {"id": self.change(db, request, me, T("act.edit"), lambda who: service.save_role(db, who, body.version, id, body.name, body.note, body.active, body.perms))[0]}

        @api.post("/roles/{id}/remove")
        def remove(id: Id, body: In, request: Request, me=host.user(ROLES), db=host.db()):
            """删除角色，还有用户的不能删除"""
            self.change(db, request, me, T("act.remove"), lambda who: service.remove_role(db, who, body.version, id))
            return {"ok": True}

        @api.get("/users")
        def users(role: int = Query(0, ge=0, le=2**63 - 1), skip: int = Query(0, ge=0, le=10**9), me=host.user(READ), db=host.db()):
            """用户和他们的角色。role 只看某个角色的，站点不能列出用户时只有分配过角色的"""
            version = service.version(db)
            people = None if role else host.everyone(db, "", skip, PAGE + 1)
            if people is not None:
                return self.users(db, me, [p.id for p in people[:PAGE]], {p.id: p for p in people}, version, len(people) > PAGE, True)
            ids = service.member_ids(db, role, skip, PAGE + 1)
            return self.users(db, me, ids[:PAGE], host.people(db, ids[:PAGE]) if ids else {}, version, len(ids) > PAGE, bool(role))

        @api.post("/users/find")
        def find(body: Find, me=host.user(READ), db=host.db()):
            """搜索用户。站点不能列出用户时按编号找"""
            version, text = service.version(db), body.text.strip()
            people = host.everyone(db, text, body.skip, PAGE + 1) if text.isprintable() else []
            if people is not None:
                return self.users(db, me, [p.id for p in people[:PAGE]], {p.id: p for p in people}, version, len(people) > PAGE, True)
            got = host.people(db, [int(text)]) if text.isascii() and text.isdigit() and len(text) < 19 else {}
            return self.users(db, me, list(got), got, version, False, False)

        @api.post("/users/{id}")
        def assign(id: Id, body: UserIn, request: Request, me=host.user(ASSIGN), db=host.db()):
            """设置一个用户的角色"""
            self.change(db, request, me, T("act.assign"), lambda who: service.set_roles(db, who, body.version, id, body.roles))
            return {"ok": True}

        return [api]
