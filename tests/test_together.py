"""最后一个站长、几个人同时改、权限中途被收回、改动立即生效、出错不放行。"""

import threading

import many
import pytest
from conftest import ADMIN, EDITOR, NOBODY, OTHER, OWNER
from eavekit import Refuse
from sqlalchemy import delete, select, update

from eavekit_access import Grants, store
from eavekit_access.service import LAST, STALE

MANAGE = ("access:read", "access:roles", "access:assign")


def together(*jobs):
    """几件事同时开始，按先后给出结果。"""
    out, gate = [None] * len(jobs), threading.Barrier(len(jobs))

    def run(i, job):
        gate.wait()
        try:
            out[i] = job()
        except Exception as e:  # noqa: BLE001
            out[i] = e

    threads = [threading.Thread(target=run, args=x) for x in enumerate(jobs)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    return out


def owners(world):
    with world.site.session() as db:
        return world.access._owners(db)


# ---------------- 总要有站长 ----------------


def test_last_owner_stays(world):
    got = world.give(OWNER, OWNER)
    assert (got.status_code, got.json()["detail"]) == (409, LAST) and owners(world) == [OWNER]
    off = lambda id: world.client(OWNER).post(f"/api/users/{id}/active", json={"active": False})
    assert off(OWNER).status_code == 409
    with world.site.session() as db, pytest.raises(Refuse, match="至少保留"):
        world.access.leaving(db, [OWNER], deleted=True)
    world.give(OWNER, OTHER, world.top)
    world.active(OTHER, False)  # 停用着的站长不算
    assert world.give(OWNER, OWNER).status_code == 409 and off(OWNER).status_code == 409
    world.active(OTHER, True)
    assert world.give(OWNER, OWNER).status_code == 200 and owners(world) == [OTHER]


def test_two_owners_drop_each_other(crowd):
    crowd.give(OWNER, OTHER, crowd.top)
    v = crowd.version()
    got = together(lambda: crowd.give(OWNER, OTHER, version=v).status_code, lambda: crowd.give(OTHER, OWNER, version=v).status_code)
    assert sorted(got)[0] == 200 and got.count(200) == 1 and len(owners(crowd)) == 1


def test_two_owners_leave_at_once(crowd):
    """不走页面，直接调能力：站点同时停用两个站长，只有一个能成。"""
    crowd.give(OWNER, OTHER, crowd.top)

    def leave(id):
        with crowd.site.session() as db:
            crowd.access.leaving(db, [id])
            db.get(many.Account, id).active = False
            db.commit()
            return True

    got = together(lambda: leave(OWNER), lambda: leave(OTHER))
    assert got.count(True) == 1 and len(owners(crowd)) == 1, got


def test_second_waits_for_the_first(crowd):
    """先来的还没提交，后来的就等；等到以后看到的是改完的，不是一开始的样子。"""
    crowd.give(OWNER, OTHER, crowd.top)
    done, said = threading.Event(), []

    def second():
        with crowd.site.session() as db:
            try:
                crowd.access.leaving(db, [OTHER])
            except Refuse as e:
                said.append(e.detail)
        done.set()

    with crowd.site.session() as db:
        crowd.access.leaving(db, [OWNER])
        thread = threading.Thread(target=second)
        thread.start()
        assert not done.wait(0.5)
        db.get(many.Account, OWNER).active = False
        db.commit()
    thread.join(20)
    assert said == [LAST] and owners(crowd) == [OTHER]


def test_deleted_user_leaves_nothing(world):
    """编号以后给了别人，也不会带着原来的角色。"""
    world.role("只读", "content:read", users=[NOBODY])
    with world.site.session() as db:
        world.access.leaving(db, [NOBODY], deleted=True)
        db.delete(db.get(many.Account, NOBODY))
        db.commit()
    assert world.roles_of(NOBODY) == set() and world.perms(NOBODY) == set()


def test_command_brings_the_owner_back(world, capsys):
    from argparse import ArgumentParser
    with world.site.session() as db:
        db.execute(delete(store.members))
        db.commit()
        assert "access owner" in world.kit.ask(db, "monitor.checks")[0][0][1]
    parser = ArgumentParser()
    world.kit.add_commands(parser.add_subparsers())
    run = lambda *words: (lambda a: a.run(a))(parser.parse_args(["access", "owner", *words]))
    assert run("999") == 1 and "没有用户 999" in capsys.readouterr().out
    assert run(str(OTHER)) == 0 and run(str(OTHER)) == 0 and owners(world) == [OTHER]
    assert world.log() == [(None, "更改用户角色", f"用户 {OTHER}", "添加 站长，通过服务器命令")]
    with world.site.session() as db:
        assert world.kit.ask(db, "monitor.checks")[0] == [("access", {})]


# ---------------- 几个人同时 ----------------


def test_only_one_of_many_edits_wins(crowd):
    """八个人拿着同一个版本号一起保存，只有一个成功，别的都被告知要重新加载。"""
    id, v = crowd.role("只读", "content:read"), crowd.version()
    got = together(*[lambda i=i: crowd.edit(OWNER, id, "content:read", name=f"第 {i}", version=v) for i in range(8)])
    assert sorted(r.status_code for r in got) == [200] + [409] * 7
    assert {r.json()["detail"] for r in got if r.status_code == 409} == {STALE} and crowd.version() == v + 1


def test_managers_drop_each_other(crowd):
    """两个管理员同时移除对方：先轮到的成功，后轮到的那时已经没有权限了。"""
    crowd.role("管理员", *MANAGE, users=[ADMIN, OTHER])
    v = crowd.version()
    got = together(lambda: crowd.give(ADMIN, OTHER, version=v).status_code, lambda: crowd.give(OTHER, ADMIN, version=v).status_code)
    assert sorted(got) == [200, 403] and sorted(len(crowd.roles_of(i)) for i in (ADMIN, OTHER)) == [0, 1]


@pytest.mark.parametrize("how", ["移除角色", "停用角色", "收回权限", "停用用户"])
def test_power_taken_away_halfway(crowd, monkeypatch, how):
    """过了接口的检查、还没轮到改的时候权限没了，也不能改成。"""
    manager, low = crowd.role("管理员", *MANAGE, "content:read", users=[ADMIN]), crowd.role("只读", "content:read")
    turn, done = crowd.access._turn, []

    def first(db):
        if not done:
            done.append(1)
            with crowd.site.session() as other:
                if how == "移除角色":
                    other.execute(delete(store.members).where(store.members.c.user_id == ADMIN))
                elif how == "停用角色":
                    other.execute(update(store.roles).where(store.roles.c.id == manager).values(active=False))
                elif how == "收回权限":
                    other.execute(delete(store.perms).where(store.perms.c.role_id == manager, store.perms.c.perm == "access:assign"))
                else:
                    other.get(many.Account, ADMIN).active = False
                other.commit()
        return turn(db)

    monkeypatch.setattr(crowd.access, "_turn", first)
    v = crowd.version()
    got = crowd.give(ADMIN, NOBODY, low, version=v)
    assert done and got.status_code == 403 and crowd.roles_of(NOBODY) == set()


def test_share_lost_halfway(crowd, monkeypatch):
    """还能管角色，但想给出去的那项权限刚被收回：也给不出去。"""
    manager = crowd.role("管理员", *MANAGE, "content:read", users=[ADMIN])
    turn, done = crowd.access._turn, []

    def first(db):
        if not done:
            done.append(1)
            with crowd.site.session() as other:
                other.execute(delete(store.perms).where(store.perms.c.role_id == manager, store.perms.c.perm == "content:read"))
                other.commit()
        return turn(db)

    monkeypatch.setattr(crowd.access, "_turn", first)
    got = crowd.edit(ADMIN, None, "content:read", name="新", version=crowd.version())
    assert done and got.status_code == 403 and "只能授予" in got.json()["detail"]


# ---------------- 立即生效 ----------------


def test_change_is_seen_by_the_other_process_at_once(crowd):
    """两个进程，各有各的 kit 和连接：一边改，另一边的下一个请求就变。"""
    site, kit = many.build(crowd.connect(2))
    from fastapi.testclient import TestClient
    there = TestClient(many.make_app(site, kit), headers={"x-key": f"key-{EDITOR}"})
    ask = lambda: there.get("/api/content").status_code
    assert ask() == 403
    id = crowd.edit(OWNER, None, "content:read", name="只读").json()["id"]
    crowd.give(OWNER, EDITOR, id)
    assert ask() == 200
    crowd.edit(OWNER, id, "content:read", name="只读", active=False)
    assert ask() == 403
    crowd.edit(OWNER, id, "content:read", name="只读")
    assert ask() == 200
    crowd.edit(OWNER, id, name="只读")
    assert ask() == 403
    site.engine().dispose()


# ---------------- 没匹配就拒绝，出错不放行 ----------------


def test_nothing_means_no(world):
    with world.site.session() as db:
        for id in (NOBODY, 999, 0, -1):
            assert world.access.grants(db, id) == Grants()
        top = world.access.grants(db, OWNER)
        assert world.access.can(top, "content:edit") and not world.access.can(top, "content:typo")  # 写错的键，站长也没有
        assert not any(world.access.can(x, "content:edit") for x in (None, True, {"content:edit"}, "content:edit", Grants()))
        assert world.access.who_can(db, "content:typo") == []


def test_stopped_role_and_undeclared_key_do_nothing(world):
    world.role("停用的", "content:edit", users=[NOBODY], active=False)
    world.role("旧插件", "gone:all", users=[NOBODY])
    assert world.perms(NOBODY) == set()


def test_who_can_and_in_role_skip_stopped_users(world):
    id = world.role("只读", "content:read", users=[EDITOR, NOBODY])
    world.active(NOBODY, False)
    with world.site.session() as db:
        assert world.access.who_can(db, "content:read") == [OWNER, EDITOR] and world.access.in_role(db, id) == [EDITOR]
        assert world.kit.host.who_can(db, "content:read") == [OWNER, EDITOR]
        assert [(r.name, r.owner) for r in world.access.roles(db)] == [("站长", True), ("只读", False)]
        assert world.site.person(db, NOBODY) is None and world.site.can(world.site.person(db, EDITOR), "content:read")


def test_plugin_gone_means_no(world, monkeypatch):
    """取不到权限插件：登录了也什么都不能做，站长一样。"""
    monkeypatch.setattr(type(world.kit), "service", lambda self, name: None)
    assert world.client(OWNER).get("/api/content").status_code == 403
    assert world.client(999).get("/api/content").status_code == 401


def test_broken_database_means_no(world):
    """读不到权限的表，请求失败，不会当成有。"""
    with world.site.session() as db:
        store.perms.drop(db.connection())
        db.commit()
    mine = world.client(OWNER)
    mine._transport.raise_server_exceptions = False
    assert mine.get("/api/content").status_code == 500
    assert mine.get("/api/access/roles").status_code == 500


def test_must_verify_first(world):
    id, v = world.role("只读", "content:read"), world.version()
    raw = world.client(OWNER, verified=False)
    for path, body in (("/roles", {"name": "x", "perms": []}), (f"/roles/{id}", {"name": "x", "perms": []}), (f"/roles/{id}/remove", {}), (f"/users/{NOBODY}", {"roles": [id]})):
        assert raw.post(f"/api/access{path}", json={"version": v, **body}).status_code == 428
    assert world.version() == v and world.log() == []


def test_no_log_no_change(world, monkeypatch):
    """操作日志没记上，权限也不改；日志整个没了，不收改动。"""
    id, v = world.role("只读", "content:read"), world.version()

    def full(*_, **__):
        raise OSError("满了")

    monkeypatch.setattr(type(world.site), "audit", full)
    mine = world.client(OWNER)
    mine._transport.raise_server_exceptions = False
    assert mine.post(f"/api/access/users/{NOBODY}", json={"version": v, "roles": [id]}).status_code == 500
    assert world.roles_of(NOBODY) == set() and world.version() == v
    from eavekit import Host
    monkeypatch.setattr(type(world.site), "audit", Host.audit)
    assert world.give(OWNER, NOBODY, id).status_code == 503


def test_log_says_what_changed(world):
    id = world.edit(OWNER, None, "content:read", name="编辑").json()["id"]
    world.edit(OWNER, id, "content:edit", name="编辑")
    world.edit(OWNER, id, "content:edit", name="编辑")  # 没变的不记
    world.edit(OWNER, id, "content:edit", name="作者", active=False)
    world.give(OWNER, NOBODY, id)
    world.give(OWNER, NOBODY)
    world.remove(OWNER, id)
    assert world.log() == [(OWNER, *x) for x in (
        ("添加角色", "编辑", "添加 content:read"), ("更改角色权限", "编辑", "添加 content:edit；移除 content:read"), ("编辑角色", "作者", "原名称 编辑；停用"),
        ("更改用户角色", f"用户 {NOBODY}", "添加 作者"), ("更改用户角色", f"用户 {NOBODY}", "移除 作者"), ("删除角色", "作者", "原有权限 content:edit"))]


def test_functions_do_not_commit(world):
    from eavekit import check
    v = world.version()
    with world.site.session() as db, check.no_commit(db):
        id, _ = world.access.save_role(db, OWNER, v, None, "只读", "", True, ["content:read"])
        world.access.set_roles(db, OWNER, v + 1, NOBODY, [id])
        world.access.leaving(db, [NOBODY], deleted=True)
        world.access.remove_role(db, OWNER, v + 3, id)
        world.access.make_owner(db, OTHER)
    assert world.version() == v
    with world.site.session() as db:
        assert db.scalars(select(store.roles.c.name)).all() == ["站长"]
