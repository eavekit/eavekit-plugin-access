"""角色变了要告诉别的插件：和改动在同一个事务里，谁出错都一起撤回。"""

import many
import pytest
from conftest import EDITOR, NOBODY, OTHER, OWNER
from eavekit import Kit, Plugin, Refuse
from fastapi.testclient import TestClient
from sqlalchemy import select

from eavekit_access import Access, store


class Listener(Plugin):
    name = "listener"
    title = "在听的"
    protocol = "0.1"
    version = "0.1.0"
    on = {"access.changed": "moved"}

    def __init__(self):
        self.heard, self.fail = [], False

    def moved(self, db, users):
        """连同那时库里的角色一起记下，看发的时候写完了没有。"""
        self.heard.append((users, {r.user_id for r in db.execute(select(store.members).where(store.members.c.user_id.in_(users)))}))
        if self.fail:
            raise Refuse("这边做不了", 409)


@pytest.fixture
def heard(world):
    """同一个库，多装一个在听的插件。"""
    it = Listener()
    world.kit.stop()
    world.site.kit = world.kit = Kit(world.site, [many.Content(), Access(), it])
    world.kit.prepare()
    world.app = many.make_app(world.site, world.kit)
    world.access = world.kit.service("access")
    return it


def test_tells_who_was_changed(world, heard):
    role = world.role("只读", "content:read")
    assert world.give(OWNER, EDITOR, role).status_code == 200
    assert heard.heard == [([EDITOR], {EDITOR})]  # 发的时候已经写进去了
    assert world.give(OWNER, EDITOR).status_code == 200
    assert heard.heard[1:] == [([EDITOR], set())]
    with world.site.session() as db:
        world.access.make_owner(db, OTHER)
        db.commit()
    assert heard.heard[2:] == [([OTHER], {OTHER})]


def test_deleting_tells_only_those_who_had_roles(world, heard):
    world.role("只读", "content:read", users=(EDITOR, OTHER))
    with world.site.session() as db:
        world.access.leaving(db, [OTHER, NOBODY, EDITOR], deleted=True)
        assert heard.heard == [([OTHER, EDITOR], set())]
        world.access.leaving(db, [NOBODY], deleted=True)
        db.commit()
    assert len(heard.heard) == 1


def test_says_nothing_when_no_role_moved(world, heard):
    role = world.role("只读", "content:read", users=(EDITOR,))
    assert world.give(OWNER, EDITOR, role).status_code == 200  # 和原来一样
    assert world.edit(OWNER, role, "content:read", "content:edit").status_code == 200
    assert world.give(OWNER, OWNER).status_code == 409  # 最后一名站长，没改成
    with world.site.session() as db:
        world.access.leaving(db, [EDITOR])  # 只是停用
        assert world.access.make_owner(db, OWNER) is None
        db.commit()
    assert heard.heard == []


def test_listener_fails_nothing_changes(world, heard, capsys):
    role, heard.fail = world.role("只读", "content:read", users=(EDITOR,)), True
    before, logged = world.version(), world.log()
    assert world.give(OWNER, NOBODY, role).status_code == 409
    with world.site.session() as db, pytest.raises(Refuse):
        world.access.leaving(db, [EDITOR], deleted=True)
    assert world.kit.plugins[1].make_owner(type("A", (), {"user": OTHER})) == 1
    assert "这边做不了" in capsys.readouterr().out
    assert len(heard.heard) == 3
    assert (world.roles_of(NOBODY), world.roles_of(EDITOR), world.roles_of(OTHER)) == (set(), {role}, set())
    assert (world.version(), world.log()) == (before, logged)


def test_unexpected_error_in_listener_undoes_too(world, heard, monkeypatch):
    role = world.role("只读", "content:read")
    monkeypatch.setattr(Listener, "moved", lambda self, db, users: 1 / 0)
    client = TestClient(world.app, headers={"x-key": f"key-{OWNER}", "x-verified": "yes"}, raise_server_exceptions=False)
    assert client.post(f"/api/access/users/{NOBODY}", json={"version": world.version(), "roles": [role]}).status_code == 500
    assert world.roles_of(NOBODY) == set() and world.log() == []


def test_nobody_listening_is_fine(world):
    role = world.role("只读", "content:read")
    assert world.give(OWNER, EDITOR, role).status_code == 200
    assert world.roles_of(EDITOR) == {role}
