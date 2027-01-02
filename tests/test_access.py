"""接口和页面要的数据、填错了怎么说、装不上的情况。"""

import pytest
from conftest import EDITOR, NOBODY, OTHER, OWNER
from eavekit import Kit, KitError, i18n, testing

from eavekit_access import OWNER_ONLY, Access


def test_wrong_input(world):
    id = world.role("只读", "content:read", users=[EDITOR])
    say = lambda got: (got.status_code, got.json()["detail"] if isinstance(got.json()["detail"], str) else "")
    assert say(world.edit(OWNER, None, name="只读")) == (409, "已有同名的角色") == say(world.edit(OWNER, None, name=" 站长 "))
    assert say(world.edit(OWNER, None, name="  "))[0] == say(world.edit(OWNER, None, name="长" * 41))[0] == say(world.edit(OWNER, None, name="a\0b"))[0] == 422
    assert say(world.edit(OWNER, None, name="行", note="一\n二"))[0] == 422
    assert say(world.edit(OWNER, None, "content:typo", name="错"))[0] == 422
    assert say(world.edit(OWNER, 999))[0] == say(world.give(OWNER, NOBODY, 999))[0] == say(world.give(OWNER, 999, id))[0] == 404
    assert say(world.remove(OWNER, id)) == (409, "该角色仍有 1 名用户，无法删除。请先更改这些用户的角色")
    assert say(world.edit(OWNER, id, name="只读", version=0))[0] == 409
    assert world.client(OWNER).post(f"/api/access/users/{2**70}", json={"version": 1, "roles": []}).status_code == 422
    assert world.log() == []


def test_list_and_find(world):
    id = world.role("只读", "content:read", users=[EDITOR])
    mine = world.client(OWNER)
    every = mine.get("/api/access/users").json()
    assert [u["id"] for u in every["items"]] == [12, 15, 23, 31, 47] and every["listed"] and not every["more"]
    assert [u["id"] for u in mine.get("/api/access/users", params={"role": id}).json()["items"]] == [EDITOR]
    assert [u["name"] for u in mine.post("/api/access/users/find", json={"text": "王"}).json()["items"]] == ["王五"]
    assert mine.post("/api/access/users/find", json={"text": "%"}).json()["items"] == []
    assert mine.post("/api/access/users/find", json={"text": "\0"}).json()["items"] == []


def test_many_users_come_in_pages(world):
    import many
    with world.site.session() as db:
        db.add_all(many.Account(id=1000 + i, name=f"用户 {i}", key=f"k{i}") for i in range(120))
        db.commit()
    mine, got, skip = world.client(OWNER), [], 0
    while True:
        page = mine.get("/api/access/users", params={"skip": skip}).json()
        got += [u["id"] for u in page["items"]]
        skip += len(page["items"])
        if not page["more"]:
            break
    assert len(got) == len(set(got)) == 125


def test_site_that_cannot_list_users(world, monkeypatch):
    """站点没写 everyone：列出分配过角色的，别人按编号找。"""
    monkeypatch.setattr(type(world.site), "everyone", lambda self, *_: None)
    mine = world.client(OWNER)
    got = mine.get("/api/access/users").json()
    assert [u["id"] for u in got["items"]] == [OWNER] and not got["listed"]
    find = lambda text: [u["id"] for u in mine.post("/api/access/users/find", json={"text": text}).json()["items"]]
    assert find(str(OTHER)) == [OTHER] and find("999") == find("王五") == find("9" * 30) == find("²") == []


def test_deleted_account_can_still_be_cleaned(world):
    """站点删用户时忘了说一声：留下的能看到，也能移除。"""
    id = world.role("只读", "content:read", users=[999])
    (one,) = world.client(OWNER).get("/api/access/users", params={"role": id}).json()["items"]
    assert one["gone"] and one["can"] and world.give(OWNER, 999).status_code == 200 and world.roles_of(999) == set()


def test_groups_and_marks(world):
    page = world.client(OWNER).get("/api/access/roles").json()
    assert [g["title"] for g in page["groups"]] == ["内容", "权限", "站点"]
    flat = {x["key"]: x for g in page["groups"] for x in g["items"]}
    assert flat["access:assign"]["level"] == flat["site:users"]["level"] == "sensitive" and flat["site:settings"]["level"] == "owner" and flat["site:settings"]["why"]
    assert not flat["content:read"]["used"]
    world.role("旧", "content:read", "gone:all")
    page = world.client(OWNER).get("/api/access/roles").json()
    assert page["items"][1]["lost"] == ["gone:all"] and page["items"][1]["perms"] == ["content:read"]


def test_site_can_add_but_not_drop(tmp_path):
    """站点能把更多权限定成仅限站长，不能把内置的放开。"""
    it = Access(owner_only={"manager:install": "", "access:assign": "只让站长分"})
    assert it.owner_only["manager:install"] == OWNER_ONLY["manager:install"] and "access:assign" in it.owner_only


def test_will_not_start_without_a_log(tmp_path):
    class Silent(testing.Site):
        from eavekit import Host
        audit = Host.audit

    site = Silent(tmp_path, ("people", "step_up"))
    kit = Kit(site, [Access()])
    kit.prepare()
    with pytest.raises(KitError, match="需要操作日志") as e:
        kit.start()
    assert i18n.local(e.value.args[0], "en").startswith("Access Control needs an audit log")
    site.engine().dispose()


@pytest.mark.parametrize("have", [("people",), ("step_up",)])
def test_will_not_start_without_what_it_needs(tmp_path, have):
    site = testing.Site(tmp_path, have)
    with pytest.raises(KitError, match="没有提供"):
        Kit(site, [Access()])
    site.engine().dispose()


def test_cannot_be_skipped(tmp_path):
    """别的插件坏了可以跳过，它坏了后台不开门。"""
    site = testing.Site(tmp_path, ("people", "step_up"))
    with pytest.raises(KitError, match="access"):
        Kit(site, [Access()], tolerate=True, skippable=("access",))
    kit = Kit(site, [Access()], tolerate=True)
    with pytest.raises(Exception):  # noqa: B017 没有建表，读不到站长
        kit.start()
    site.engine().dispose()


def test_in_english(world):
    """角色、权限、报错和操作日志都能换成英文。站长这个角色存的是中文，显示时换。"""
    world.site.languages = ("zh-CN", "en")
    en, mine = {"accept-language": "en"}, world.client(OWNER)
    page = mine.get("/api/access/roles", headers=en).json()
    assert page["items"][0]["name"] == "Owner" and page["items"][0]["why"] == "Built-in role with every permission. It can't be changed"
    assert "Access Control" in [g["title"] for g in page["groups"]] and mine.get("/api/access/roles").json()["items"][0]["name"] == "站长"
    body = {"version": world.version(), "note": "", "active": True, "perms": []}
    assert mine.post("/api/access/roles", json=body | {"name": " "}, headers=en).json()["detail"] == "Enter a name"
    for name in ("站长", "Owner"):
        assert mine.post("/api/access/roles", json=body | {"name": name}).status_code == 409
    with world.site.session() as db:
        _, note = world.access.save_role(db, OWNER, world.version(), None, "x", "", True, ["content:read", "content:edit"])
        assert (note.action.to("en"), note.detail.to("en"), note.detail) == ("Added role", "added content:edit, content:read", "添加 content:edit、content:read")
        _, note = world.access.save_role(db, OWNER, world.access.version(db), _, "y", "", False, ["content:read"])
        assert note.detail.to("en") == "removed content:edit; previously named x; disabled"


def test_a_role_already_named_owner(world):
    """以前就叫 Owner 的角色，不改名就照样能编辑。"""
    id = world.role("Owner", "content:read")
    assert world.edit(OWNER, id, "content:read", name="Owner", note="新").status_code == 200
