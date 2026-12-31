"""一个多人后台的示例站点：几个用户，各有各的角色，权限交给权限插件管。照着接自己的站点，测试也用它走一遍。

    pip install vendor/*.whl uvicorn && pip install --find-links vendor -e .
    cd examples && python many.py          # 建表、放几个模拟用户、把 12 号设为站长
    npm i --no-save vue@3.5 ../../eavekit/web   # 要看页面才用装，后一个是框架的 web 文件夹
    uvicorn many:app                       # 接口在 /api，页面在 /，右上角换人

登录和验证身份是假的：x-key 就是口令，x-verified 写 yes 算刚验证过。用户都是模拟的。
"""

import argparse
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from eavekit import Host, Kit, Permission, Person, Plugin, fit
from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException
from fastapi import Path as Part
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Boolean, Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from eavekit_access import Access, Grants

HERE = Path(__file__).parent


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(40), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    who: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(String(4000))


@dataclass(frozen=True)
class Member:
    """登录的人，带着这一次请求读出来的权限。"""

    id: int
    grants: Grants | None


class Content(Plugin):
    """另一个普通的插件，只管声明权限、用 host.user 查，不知道权限是谁管的。"""

    name = "content"
    title = "内容"
    protocol = "0.1"
    version = "0.1.0"
    permissions = (Permission("content:read", "查看内容", "内容"), Permission("content:edit", "编辑内容", "内容"), Permission("content:remove", "删除内容", "内容"))

    def routers(self):
        host, api = self.kit.host, APIRouter(prefix="/content")

        @api.get("")
        def some(me=host.user("content:read")):
            return {"rows": ["第一篇"]}

        @api.post("")
        def edit(me=host.user("content:edit")):
            return {"ok": True}

        @api.post("/remove")
        def remove(me=host.user("content:remove")):
            return {"ok": True}

        return [api]


class Site(Host):
    capabilities = frozenset({"people", "step_up"})

    def __init__(self, engine):
        self._engine = engine
        self.kit: Kit | None = None

    def engine(self):
        return self._engine

    def session(self):
        return Session(self._engine)

    def one_db(self):
        with self.session() as db:
            yield db

    def db(self):
        return Depends(self.one_db)

    # ---- 谁登录了，他有什么权限 ----

    def known(self, db, id):
        """认出是谁以后，顺手读出他现在的权限。每个请求读一次，不记到下一个请求。"""
        access = self.kit.service("access")
        return Member(id, access.grants(db, id) if access else None)

    def user(self, *perms):
        def allowed(x_key: str = Header(""), db: Session = Depends(self.one_db)):
            me = db.scalar(select(Account).where(Account.key == x_key, Account.active))
            if me is None:
                raise HTTPException(401, "请先登录")
            me = self.known(db, me.id)
            if not all(self.can(me, p) for p in perms):
                raise HTTPException(403, "没有权限。如需使用，请联系管理员")
            return me

        return Depends(allowed)

    def can(self, user, perm):
        access = self.kit.service("access")
        return bool(access and access.can(user.grants, perm))

    # ---- 查人 ----

    def people(self, db, ids):
        return {a.id: Person(a.id, a.name, a.active) for a in db.scalars(select(Account).where(Account.id.in_(list(ids))))}

    def everyone(self, db, find="", skip=0, limit=50):
        some = select(Account).where(Account.name.contains(find, autoescape=True)).order_by(Account.id).offset(skip).limit(limit)
        return [Person(a.id, a.name, a.active) for a in db.scalars(some)]

    def who_can(self, db, perm):
        access = self.kit.service("access")
        return access.who_can(db, perm) if access else []

    def person(self, db, id):
        a = db.get(Account, id)
        return self.known(db, id) if a and a.active else None

    # ---- 验证身份和操作日志 ----

    def step_up(self, db, request, user, what):
        if request.headers.get("x-verified") != "yes":
            raise HTTPException(428, "请先验证身份")

    def audit(self, db, user, action, target="", detail="", request=None):
        db.add(Audit(who=getattr(user, "id", None), action=action, target=target[:300], detail=detail[:4000]))


def build(engine):
    """装好插件，返回 (站点, kit)。"""
    site = Site(engine)
    site.kit = Kit(site, [Content(), Access(
        permissions=[Permission("site:settings", "更改设置", "站点"), Permission("site:users", "停用和删除用户", "站点")],
        owner_only={"site:settings": "可更改登录和安全设置"},
        sensitive={"site:users": "停用后该用户无法登录"})])
    return site, site.kit


def make_app(site, kit):
    @asynccontextmanager
    async def life(_):
        kit.start()
        yield
        kit.stop(patience=8)

    app = FastAPI(lifespan=life)
    app.include_router(kit.router(), prefix="/api")

    @app.post("/api/users/{id}/active")
    def switch(id: int = Part(), active: bool = Body(embed=True), me=site.user("site:users"), db: Session = Depends(site.one_db)):
        """停用或启用用户。先问能不能动他，再问会不会没有站长。"""
        access, who = kit.service("access"), me.id
        db.commit()  # 结束认人时的事务，下面轮到自己以后读到的才是最新的
        if not active:
            access.leaving(db, [id])
        if site.person(db, who) is None or not site.can(site.known(db, who), "site:users") or not access.manages(db, who, id):
            raise HTTPException(403, "没有权限，或该用户拥有你没有的权限")
        if (a := db.get(Account, id)) is None:
            raise HTTPException(404, "没有这个用户")
        a.active = active
        site.audit(db, me, "启用用户" if active else "停用用户", f"用户 {id}")
        db.commit()
        return {"ok": True}

    if (HERE / "node_modules").is_dir():
        app.mount("/npm", StaticFiles(directory=HERE / "node_modules", follow_symlink=True))
        app.mount("/web", StaticFiles(directory=HERE.parent / "web"))
        app.get("/", response_class=FileResponse)(lambda: HERE / "index.html")
    return app


def prepare(site, kit):
    Base.metadata.create_all(site.engine())
    kit.prepare()


PEOPLE = {12: "张三", 15: "李四", 23: "王五", 31: "赵六", 47: "孙七"}  # 都是模拟的

site, kit = build(fit(create_engine(os.environ.get("EAVE_DB", "sqlite:///many.db"))))
app = make_app(site, kit)

if __name__ == "__main__":
    prepare(site, kit)
    if len(sys.argv) > 1:  # 例如 python many.py access owner 12
        parser = argparse.ArgumentParser(prog="many")
        kit.add_commands(parser.add_subparsers(required=True))
        args = parser.parse_args()
        sys.exit(args.run(args))
    with site.session() as db:
        db.add_all(Account(id=i, name=f"（模拟）{n}", key=f"key-{i}") for i, n in PEOPLE.items() if not db.get(Account, i))
        db.commit()
    kit.plugins[-1].make_owner(argparse.Namespace(user=12))
