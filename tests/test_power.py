"""能分权限的人不能超出自己：不能给自己提权，不能动更高的人和角色，也绕不过去。"""

from pathlib import Path

import pytest
from conftest import ADMIN, EDITOR, NOBODY, OTHER, OWNER

MANAGE = ("access:read", "access:roles", "access:assign")


@pytest.fixture
def team(world):
    """管理员能分权限，有“查看内容”和“编辑内容”，没有“删除内容”。"""
    world.manager = world.role("管理员", *MANAGE, "content:read", "content:edit", users=[ADMIN])
    world.reader = world.role("只读", "content:read", users=[EDITOR])
    world.cleaner = world.role("清理", "content:remove")
    return world


# ---------------- 能做的 ----------------


def test_manager_can_share_what_he_has(team):
    got = team.edit(ADMIN, None, "content:read", "content:edit", name="编辑")
    assert got.status_code == 200
    new = got.json()["id"]
    assert team.give(ADMIN, NOBODY, new, team.reader).status_code == 200
    assert team.perms(NOBODY) == {"content:read", "content:edit"}
    assert team.edit(ADMIN, new, "content:read", name="编辑").status_code == 200
    assert team.give(ADMIN, NOBODY).status_code == 200
    assert team.remove(ADMIN, new).status_code == 200


def test_manager_can_make_another_manager(team):
    """同样的权限不算更高，管理员可以找人一起管。"""
    assert team.give(ADMIN, NOBODY, team.manager).status_code == 200
    assert team.edit(NOBODY, team.reader, "content:edit", name="只读").status_code == 200


def test_two_kinds_of_managing_are_apart(team):
    roles = team.role("管角色", "access:read", "access:roles", "content:read", users=[OTHER])
    assert team.edit(OTHER, team.reader, name="只读").status_code == 200
    assert team.give(OTHER, NOBODY, team.reader).status_code == 403
    team.give(OWNER, OTHER, team.role("分配", "access:read", "access:assign", "content:read"))
    assert team.give(OTHER, NOBODY, team.reader).status_code == 200
    assert team.edit(OTHER, team.reader, name="只读").status_code == 403
    assert roles not in team.roles_of(OTHER)


# ---------------- 只能授予自己有的 ----------------


def test_cannot_grant_what_he_lacks(team):
    for id in (None, team.reader):
        got = team.edit(ADMIN, id, "content:read", "content:remove", name="新" if id is None else "只读")
        assert got.status_code == 403 and "content:remove" in got.json()["detail"]
    assert team.stored(team.reader) == {"content:read"}
    assert team.give(ADMIN, NOBODY, team.cleaner).status_code == 403 and team.roles_of(NOBODY) == set()


@pytest.mark.parametrize("key", ["manager:install", "manager:use", "site:settings"])
def test_owner_only_never_leaves_the_owner(team, key):
    """这几项约等于站长，站长自己也分不出去；有人直接写进库里，也不生效。"""
    for who in (OWNER, ADMIN):
        assert team.edit(who, team.reader, "content:read", key, name="只读").status_code == 403
    bad = team.role("被改过", key, "content:read", users=[NOBODY])
    assert key not in team.perms(NOBODY) and "content:read" in team.perms(NOBODY)
    with team.site.session() as db:
        assert NOBODY not in team.access.who_can(db, key)
    assert team.edit(OWNER, bad, "content:read", name="被改过").status_code == 200 and team.stored(bad) == {"content:read"}


def test_cannot_grant_a_stopped_role_above_him(team):
    """停用着的角色现在没有权限，可别人一启用就有了，所以照它存着的算。"""
    asleep = team.role("停用的清理", "content:remove", active=False)
    assert team.give(ADMIN, NOBODY, asleep).status_code == 403
    assert team.edit(ADMIN, asleep, "content:remove", name="停用的清理").status_code == 403


# ---------------- 不能改自己的 ----------------


def test_cannot_change_himself(team):
    assert team.give(ADMIN, ADMIN, team.manager, team.reader).status_code == 403
    assert team.give(ADMIN, ADMIN).status_code == 403
    assert team.edit(ADMIN, team.manager, *MANAGE, name="管理员").status_code == 403
    assert team.edit(ADMIN, team.manager, *MANAGE, "content:read", "content:edit", name="管理员", active=False).status_code == 403
    assert team.remove(ADMIN, team.manager).status_code == 403


def test_cannot_change_a_stopped_role_he_is_in(team):
    """自己的停用角色也不能改，不然改好再启用就提了权。"""
    old = team.role("旧角色", "content:read", users=[ADMIN], active=False)
    assert team.edit(ADMIN, old, "content:read", name="旧角色").status_code == 403


# ---------------- 不能动更高的 ----------------


def test_cannot_touch_the_owner(team):
    assert team.give(ADMIN, OWNER).status_code == 403 and team.give(ADMIN, OWNER, team.top, team.reader).status_code == 403
    assert team.give(ADMIN, NOBODY, team.top).status_code == 403
    for who in (ADMIN, OWNER):
        assert team.edit(who, team.top, name="站长", active=False).status_code == 403
        assert team.remove(who, team.top).status_code == 403
    assert team.roles_of(OWNER) == {team.top}


def test_cannot_touch_people_and_roles_above(team):
    high = team.role("高级", *MANAGE, "content:read", "content:edit", "content:remove", users=[OTHER])
    assert team.give(ADMIN, OTHER).status_code == 403
    assert team.edit(ADMIN, high, name="高级").status_code == 403
    assert team.remove(ADMIN, high).status_code == 403
    assert team.give(OTHER, ADMIN, team.reader).status_code == 200  # 反过来可以


def test_one_who_has_something_else_is_above_too(team):
    """各有各的，也算有他没有的，不能动。"""
    team.give(OWNER, NOBODY, team.cleaner)
    assert team.give(ADMIN, NOBODY, team.cleaner, team.reader).status_code == 403


def test_cannot_reach_someone_above_through_a_low_role(team):
    """权限更高的人也有一个低的角色：改那个低的角色，等于动了他。"""
    team.give(OWNER, OTHER, team.cleaner, team.reader)
    got = team.edit(ADMIN, team.reader, name="只读", active=False)
    assert got.status_code == 403 and "有人权限超出" in got.json()["detail"]


def test_friends_together_get_no_further(team):
    """管理员找来帮手，两个人换着改，也到不了管理员没有的权限。"""
    assert team.give(ADMIN, NOBODY, team.manager).status_code == 200
    for who, whom in ((NOBODY, ADMIN), (ADMIN, NOBODY)):
        assert team.give(who, whom, team.cleaner).status_code == 403
        assert team.edit(who, None, "content:remove", name="绕").status_code == 403
        assert team.edit(who, team.manager, *MANAGE, "content:remove", name="管理员").status_code == 403


def test_uninstalled_plugin_counts(team):
    """插件卸载了，存着的权限重装后又会有，所以没有它的人不能动、也不能给。站长可以清理。"""
    gone = team.role("旧插件", "content:read", "gone:all")
    assert team.give(ADMIN, NOBODY, gone).status_code == 403 and team.edit(ADMIN, gone, name="旧插件").status_code == 403
    assert team.edit(OWNER, gone, "content:read", "gone:all", name="改名").status_code == 200  # 留着
    assert team.edit(OWNER, team.reader, "gone:all", name="只读").status_code == 422  # 不能新加
    assert team.edit(OWNER, gone, "content:read", name="改名").status_code == 200 and team.stored(gone) == {"content:read"}


# ---------------- 谁能调 ----------------


@pytest.mark.parametrize("method,path,need", [
    ("GET", "/roles", "access:read"), ("GET", "/users", "access:read"), ("POST", "/users/find", "access:read"),
    ("POST", "/roles", "access:roles"), ("POST", "/roles/{role}", "access:roles"), ("POST", "/roles/{role}/remove", "access:roles"),
    ("POST", "/users/47", "access:assign")])
def test_every_route_needs_its_own_permission(team, method, path, need):
    path = "/api/access" + path.format(role=team.cleaner)
    bodies = {"find": {"text": ""}, "remove": {"version": 0}, "47": {"version": 0, "roles": []}}
    body = bodies.get(path.split("/")[-1], {"version": 0, "name": "x", "perms": []})
    ask = lambda c: c.request(method, path, **({"json": body} if method == "POST" else {})).status_code
    others = [k for k in MANAGE if k != need]
    team.role("别的都有", *others, "content:read", "content:edit", "content:remove", users=[OTHER])
    assert ask(team.client(999)) == 401
    assert ask(team.client(NOBODY)) == 403 and ask(team.client(OTHER)) == 403
    assert ask(team.client(OWNER)) in (200, 409)  # 版本号是假的，过了权限才会说它旧


def test_other_plugins_follow(team):
    """别的插件不用改，照样按角色查。"""
    calls = {"content:read": ("GET", "/api/content"), "content:edit": ("POST", "/api/content"), "content:remove": ("POST", "/api/content/remove")}
    for who in (OWNER, ADMIN, EDITOR, NOBODY):
        mine, has = team.client(who), team.perms(who)
        assert {k for k, (m, p) in calls.items() if mine.request(m, p).status_code == 200} == has & set(calls)
        assert set(mine.get("/api/access/me").json()["perms"]) == has
    assert team.client(OWNER).get("/api/access/me").json()["owner"] and not team.client(ADMIN).get("/api/access/me").json()["owner"]


def test_page_says_the_same_as_the_server(team):
    """页面上能不能点，和真的去改的结果一样。"""
    team.role("高级", *MANAGE, "content:remove", users=[OTHER])
    page = team.client(ADMIN).get("/api/access/roles").json()
    for r in page["items"]:
        assert (team.edit(ADMIN, r["id"], *r["perms"], name=r["name"]).status_code == 200) == r["can"], r
        assert r["can"] or r["why"]
        assert (team.give(ADMIN, NOBODY, r["id"]).status_code == 200) == r["give"], r
        team.give(OWNER, NOBODY)
    for u in team.client(ADMIN).get("/api/access/users").json()["items"]:
        assert (team.give(ADMIN, u["id"], *u["roles"]).status_code == 200) == u["can"], u
    flat = {x["key"]: x for g in page["groups"] for x in g["items"]}
    assert flat["content:edit"]["mine"] and not flat["content:remove"]["mine"] and flat["site:settings"]["level"] == "owner"


def test_site_asks_before_touching_an_account(team):
    """站点停用别人之前先问：权限低的不能停用权限高的。"""
    ops = team.role("管用户", "site:users", users=[OTHER])
    off = lambda who, whom: team.client(who).post(f"/api/users/{whom}/active", json={"active": False}).status_code
    assert ops and off(OTHER, ADMIN) == 403 and off(OTHER, OWNER) in (403, 409) and off(OTHER, NOBODY) == 200
    assert off(NOBODY, OTHER) == 401  # 停用了的人进不来


def test_deleting_follows_the_order_in_the_readme(team):
    """照说明的次序删人：先占住顺序，问过能不能动他，再清角色。"""
    steps = ["access.leaving(db, [id]) ", "access.manages(db, me.id, id)", "access.leaving(db, [id], deleted=True)"]
    text = (Path(__file__).parent.parent / "README.md").read_text("utf-8")
    assert sorted(steps, key=text.index) == steps
    access = team.access
    for user, may in ((OTHER, False), (NOBODY, True)):
        if user == OTHER:
            team.role("更高", "content:remove", users=(user,))
        had = team.roles_of(user)
        with team.site.session() as db:
            access.leaving(db, [user])
            assert access.manages(db, ADMIN, user) is may
            if may:
                access.leaving(db, [user], deleted=True)
            db.commit()
        assert team.roles_of(user) == (set() if may else had)
