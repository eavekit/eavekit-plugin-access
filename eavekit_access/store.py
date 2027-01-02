"""四张表。只存用户编号，不存姓名和邮箱，也不对站点的表建外键。"""

import time

from eavekit import sql
from sqlalchemy import BigInteger, Boolean, Column, Index, Integer, MetaData, String, Table, insert, true

LONGEST = 40  # 角色名称最多几个字
NOTE = 200
KEY = 128
OWNER = "站长"  # i18n: 存下来的值，显示时换

meta = MetaData()
# 只有一行。谁要改，先占住它，所以改动总是一个接一个；version 每改一次加一，用来发现别人改过
state = Table("access_state", meta, Column("id", Integer, primary_key=True, autoincrement=False), Column("version", Integer, nullable=False))
roles = Table(
    "access_roles", meta, Column("id", sql.BigId, primary_key=True), Column("name", String(LONGEST), nullable=False, unique=True),
    Column("note", String(NOTE), nullable=False, server_default=""),
    Column("owner", Boolean, nullable=False),  # 只有“站长”一行是真的，它有全部权限，不在 access_role_perms 里存
    Column("active", Boolean, nullable=False, server_default=true()),
    Column("created", BigInteger, nullable=False), Column("changed", BigInteger, nullable=False),  # 毫秒
    sqlite_autoincrement=True)  # 删掉的编号不再用
perms = Table("access_role_perms", meta, Column("role_id", BigInteger, primary_key=True, autoincrement=False), Column("perm", String(KEY), primary_key=True))
members = Table("access_members", meta, Column("user_id", BigInteger, primary_key=True, autoincrement=False),
                Column("role_id", BigInteger, primary_key=True, autoincrement=False), Index("access_members_role", "role_id"))


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def begin(db) -> None:
    """新装时放好“站长”这个角色。谁是站长不自动指定，要在服务器上用命令定。"""
    now = now_ms()
    db.execute(insert(state).values(id=1, version=1))
    db.execute(insert(roles).values(name=OWNER, note="", owner=True, active=True, created=now, changed=now))
