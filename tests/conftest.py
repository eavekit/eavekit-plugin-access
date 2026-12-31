"""用示例站点来测：几个用户、一个普通插件，权限真的由这个插件管。"""

import os
import sys
from pathlib import Path

import pytest
from eavekit import fit, testing
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select
from sqlalchemy.pool import QueuePool

from eavekit_access import Access, store

sys.path.insert(0, str(Path(__file__).parent.parent / "examples"))
os.environ.setdefault("EAVE_DB", "sqlite://")  # 引用示例时不要在当前目录建库
import many  # noqa: E402

OWNER, ADMIN, OTHER, EDITOR, NOBODY = 12, 15, 23, 31, 47


@pytest.fixture
def lab(tmp_path):
    """框架的假站点，只用来过每个插件都要过的几条。"""
    with testing.lab(tmp_path, Access(), capabilities=("people", "step_up")) as it:
        yield it


class World:
    """示例站点，加几样测试用得顺手的。一条连接就够：一个请求占两条会卡住。"""

    def __init__(self, folder, size=1):
        self.url = os.environ.get("EAVEKIT_TEST_DB") or f"sqlite:///{folder / 'many.db'}"
        self.site, self.kit = many.build(self.connect(size))
        from eavekit.sql import wipe
        wipe(self.site.engine())
        many.prepare(self.site, self.kit)
        self.app = many.make_app(self.site, self.kit)
        self.access = self.kit.service("access")
        with self.site.session() as db:
            db.add_all(many.Account(id=i, name=n, key=f"key-{i}") for i, n in many.PEOPLE.items())
            self.top = db.scalar(select(store.roles.c.id))
            db.execute(insert(store.members).values(user_id=OWNER, role_id=self.top))
            db.commit()

    def connect(self, size=1):
        return fit(create_engine(self.url, poolclass=QueuePool, pool_size=size, max_overflow=0, pool_timeout=10))

    def client(self, id, verified=True):
        return TestClient(self.app, headers={"x-key": f"key-{id}", **({"x-verified": "yes"} if verified else {})})

    def version(self):
        with self.site.session() as db:
            return self.access.version(db)

    def role(self, name, *perms, users=(), active=True):
        """直接放进库里，不经过接口的核对。"""
        with self.site.session() as db:
            row = {"name": name, "note": "", "owner": False, "active": active, "created": 0, "changed": 0}
            id = db.execute(insert(store.roles).values(**row)).inserted_primary_key[0]
            if perms:
                db.execute(insert(store.perms), [{"role_id": id, "perm": p} for p in perms])
            if users:
                db.execute(insert(store.members), [{"user_id": u, "role_id": id} for u in users])
            db.commit()
        return id

    def edit(self, who, id, *perms, name=None, active=True, version=None, note=""):
        body = {"version": self.version() if version is None else version, "name": name or f"角色 {id}", "note": note, "active": active, "perms": list(perms)}
        return self.client(who).post(f"/api/access/roles{f'/{id}' if id else ''}", json=body)

    def remove(self, who, id):
        return self.client(who).post(f"/api/access/roles/{id}/remove", json={"version": self.version()})

    def give(self, who, user, *roles, version=None):
        return self.client(who).post(f"/api/access/users/{user}", json={"version": self.version() if version is None else version, "roles": list(roles)})

    def roles_of(self, user):
        with self.site.session() as db:
            return self.access._roles_of(db, [user])[user]

    def perms(self, user):
        with self.site.session() as db:
            return set(self.access.grants(db, user).perms)

    def stored(self, role):
        with self.site.session() as db:
            return set(db.scalars(select(store.perms.c.perm).where(store.perms.c.role_id == role)))

    def log(self):
        with self.site.session() as db:
            return [(a.who, a.action, a.target, a.detail) for a in db.scalars(select(many.Audit).order_by(many.Audit.id))]

    def active(self, user, on):
        with self.site.session() as db:
            db.get(many.Account, user).active = on
            db.commit()


@pytest.fixture
def world(tmp_path):
    it = World(tmp_path)
    it.kit.start()
    yield it
    it.kit.stop()
    it.site.engine().dispose()


@pytest.fixture
def crowd(tmp_path):
    """同时来好几个请求用的，连接多几条。"""
    it = World(tmp_path, size=8)
    yield it
    it.site.engine().dispose()
