<img src="docs/banner.svg" width="100%" alt="权限：按角色管理用户权限，支持分级授权">

# 权限

简体中文 | [English](README.en.md)

[![版本](https://img.shields.io/badge/版本-0.1.2-blue)](CHANGELOG.md)
[![测试](https://github.com/eavekit/eavekit-plugin-access/actions/workflows/check.yml/badge.svg)](https://github.com/eavekit/eavekit-plugin-access/actions/workflows/check.yml)
[![框架](https://img.shields.io/badge/框架-≥%200.1.32-blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/badge/Python-≥%203.12-blue)](https://www.python.org/downloads/)
[![许可证](https://img.shields.io/badge/许可证-Apache--2.0-blue)](LICENSE)

按角色管理用户权限，支持分级授权和操作日志，适合多人使用的后台。

## 做什么

- 添加角色，按插件勾选权限。其他插件声明的权限自动列出，无需另外登记。
- 为用户分配角色，一个用户可以有多个角色，权限取并集。
- 管理角色和分配角色本身也是权限，可以分给其他角色，由多人分工管理。
- 菜单和按钮按权限显示，接口按权限拦截。
- 更改立即生效，每次更改都验证身份并写入操作日志。
- 界面支持简体中文和英文。

不支持：部门、岗位、数据范围、菜单管理、为单个用户单独授权，以及添加用户和修改密码。用户由站点或登录插件管理。

只有一名用户的后台不需要安装此插件，不安装时没有任何影响。

### 授权规则

“站长”是内置角色，拥有全部权限，不能更改、停用或删除，可以有多名。至少保留一名未停用的站长。

其他用户管理权限时，不能超出自己的范围：

| 规则 | 说明 |
|---|---|
| 只能授予自己拥有的权限 | 角色中没有的权限不能勾选，包含这些权限的角色不能分配，也不能从其他用户移除 |
| 不能更改自己 | 不能更改自己的角色，也不能更改自己所在的角色 |
| 不能更改权限更高的用户和角色 | 对方拥有任何一项自己没有的权限即算更高，双方各有不同的权限时也不能互相更改。权限完全相同的可以互相更改 |
| 不能间接更改 | 角色的用户中有人权限更高时，该角色也不能更改 |
| 停用的角色和未安装的插件也计入 | 按角色中保存的全部权限比较，避免重新启用后超出范围 |
| 保存时重新核对 | 编辑期间权限被收回、角色或账号被停用时，不能保存 |

以下权限约等于站长，仅限站长拥有，不能授予其他角色：

| 键 | 原因 |
|---|---|
| `manager:install` | 可安装插件，等于能在服务器上运行代码 |
| `manager:use` | 可停用其他插件，包括起防护作用的 |

没有分配角色、角色已停用、权限未声明、数据库读取失败时，一律按没有权限处理。

## 安装和开关

需要协议 0.1、框架 0.1.32，支持 SQLite、PostgreSQL、MySQL 和 MariaDB。站点需要提供 `people`（查询用户）和 `step_up`（重新验证身份），并有操作日志：安装安全防护插件，或由站点实现 `Host.audit`。缺少时无法启动。

完整的示例站点见 [`examples/many.py`](examples/many.py)，测试使用的就是它。

### 1. 加入清单

```python
kit = Kit(site, [..., Access()])
site.kit = kit
```

创建时可以不写参数。站点自己的权限写在这里，才能分给角色：

```python
Access(
    permissions=[Permission("site:settings", "更改设置", "站点")],
    owner_only={"site:settings": "可更改登录和安全设置"},  # 仅限站长，只能增加
    sensitive={"site:users": "停用后该用户无法登录"},      # 勾选时说明后果
)
```

站点的“更改设置”可以更改登录和安全设置时，应写进 `owner_only`。

### 2. 站点转交权限判断

识别登录的用户后，读取一次权限并放在该用户上，`can` 只看这个对象，不连接数据库：

```python
@dataclass(frozen=True)
class Member:
    id: int
    grants: object

class Site(Host):
    capabilities = frozenset({"people", "step_up"})

    def known(self, db, id):
        access = self.kit.service("access")
        return Member(id, access.grants(db, id) if access else None)

    def user(self, *perms):
        def allowed(account=Depends(one_user), db=Depends(one_db)):  # one_user 是站点自己的登录
            me = self.known(db, account.id)
            if not all(self.can(me, p) for p in perms):
                raise HTTPException(403, "没有权限。如需使用，请联系管理员")
            return me
        return Depends(allowed)

    def can(self, user, perm):
        access = self.kit.service("access")
        return bool(access and access.can(user.grants, perm))

    def who_can(self, db, perm):
        access = self.kit.service("access")
        return access.who_can(db, perm) if access else []

    def person(self, db, id):  # 停用的用户返回空
        return self.known(db, id) if self.is_active(db, id) else None

    def everyone(self, db, find="", skip=0, limit=50):
        ...  # 返回一页 Person。不写时，在页面上按编号搜索用户
```

不要把读出的权限保存到下一个请求，否则收回的权限不会立即失效。

### 3. 站点停用和删除用户时

```python
db.commit()                      # 结束识别用户时的事务
access.leaving(db, [id])         # 会没有站长时拒绝，同时占住顺序
if not access.manages(db, me.id, id):
    raise HTTPException(403, "该用户拥有你没有的权限")
access.leaving(db, [id], deleted=True)  # 只在删除用户时写，清除其角色。停用时不写这一行
...                              # 停用或删除用户，然后提交
```

次序不能调换：`manages` 按对方现有的角色判断，必须在清除角色之前调用。

重设他人的登录方式之前，也要用 `manages` 核对，否则权限低的用户可以借此登录权限高的账号。

### 4. 指定第一名站长

升级数据库后，在服务器上运行：

```bash
站点命令 access owner 用户编号
```

所有站长都无法登录时，也用此命令恢复。此操作写入操作日志。命令通过 `kit.add_commands` 接入。

### 5. 显示页面

```js
import { createMe } from 'eavekit-access-web'
import access from 'eavekit-access-web/page.js'

const me = createMe({ api }, { reactive })
await me.load()                                   // 登录和切换用户后也要调用，退出时调用 me.clear()
const host = { api, can: me.can }
createKit({ host, plugins: [access(host, { changed: () => me.load() })] })
```

其他接口返回 403 时也调用一次 `me.load()`，菜单随之更新。没有读取到权限时，`can` 一律返回没有。

安装了插件管理的站点，将此插件写进 `fixed`，避免在后台停用。

停用：先将站点的 `can` 和 `who_can` 改回原来的实现，再从清单中移除插件，然后重启。

## 依赖

没有必须安装的插件。

- 可选：安全防护插件，提供操作日志。站点自己实现了 `Host.audit` 时以站点为准。
- 提供给站点和其他插件：能力 `access`，以下函数都不提交。

| 函数 | 说明 |
|---|---|
| `grants(db, 编号)` | 该用户现在的权限，原样传给 `can` |
| `can(权限, 键)` | 是否拥有，不连接数据库 |
| `who_can(db, 键)` | 拥有该权限且未停用的用户编号 |
| `roles(db)`、`in_role(db, 角色编号)` | 全部角色；某个角色中未停用的用户编号 |
| `leaving(db, 编号们, deleted=False)` | 停用或删除用户之前调用。应在事务中最先调用，`deleted=True` 在 `manages` 通过之后再调用 |
| `manages(db, 谁, 对谁)` | 前者能否更改后者 |

- 发出的事件：

| 事件 | 参数 | 什么时候发 |
|---|---|---|
| `access.changed` | `db`、用户编号列表 | 用户的角色有变动时：更改用户角色、用命令指定站长、删除用户并清除其角色。写入数据之后、提交之前发出，与更改在同一个事务中 |

其他插件写在 `on` 中接收，例如 `on = {"access.changed": "moved"}`，不要自行提交。接收方抛出错误时，整个更改撤回。没有实际变动、仅停用用户、更改角色的权限时不发出。发出时 `access_state` 已锁定，接收方需要锁自己的表时在此之后加锁，次序固定才不会互相等待。

没有可用的站长时，在 `monitor.checks` 中报告。

## 设置

没有。

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `access:read` | 查看角色和用户权限 | 管理员 |
| `access:roles` | 管理角色，需要同时授予 `access:read` | 管理员。敏感 |
| `access:assign` | 为用户分配角色，需要同时授予 `access:read` | 管理员。敏感 |

插件升级后新增的权限，除站长外默认没有人拥有，页面上显示“尚未授予任何角色”。

## 接口

更改类接口都需要最近验证过身份，请求体中的 `version` 为打开页面时的版本号，已被他人更改时返回 409。

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /access/me` | 登录 | 返回自己是否为站长 `owner` 和拥有的权限 `perms` |
| `GET /access/roles` | `access:read` | 返回版本号、全部角色和按插件分组的全部权限，并标明哪些可以更改 |
| `POST /access/roles` | `access:roles` | 添加角色：`version`、`name`、`note`、`active`、`perms` |
| `POST /access/roles/{id}` | `access:roles` | 编辑、启用或停用角色，内容同上 |
| `POST /access/roles/{id}/remove` | `access:roles` | 删除角色。仍有用户时返回 409 |
| `GET /access/users` | `access:read` | 返回用户及其角色，每次 50 名。`role` 为角色编号，`skip` 为跳过的数量 |
| `POST /access/users/find` | `access:read` | 搜索用户，`text` 为搜索内容。站点没有实现 `everyone` 时为用户编号 |
| `POST /access/users/{id}` | `access:assign` | 更改用户的角色，`roles` 为全部角色编号 |

## 数据表

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `access_state` | 版本号，只有一行 | 没有 |
| `access_roles` | 角色的名称、说明、是否启用 | 没有 |
| `access_role_perms` | 每个角色的权限键 | 没有 |
| `access_members` | 用户编号和角色编号 | 只有用户编号，没有姓名和邮箱 |

操作日志中记录操作人、角色名称、权限键和用户编号，不含姓名和邮箱。

用户编号需要是不会改变的整数。以后增加数据范围或部门时，新增单独的表并引用角色编号，现有的表和接口不变。

## 停用和移除

停用后数据表保留，重新安装后恢复原有的角色和分配。其他插件卸载后，角色中保存的权限不起作用，重新安装后恢复，站长可以在编辑角色时清除。

不再使用时，先备份，再删除上面四张表。

能直接更改数据库或登录服务器的人不受此插件限制。

## 升级记录

### 0.1.2

各版本的更新内容、升级方法和能否回退，见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

使用 PostgreSQL、MySQL 或 MariaDB 测试时，会清空目标数据库，只能指向专用的空库：

```bash
EAVEKIT_TEST_DB=postgresql+psycopg://用户:密码@127.0.0.1/空库 pytest
```

[测试方法](https://github.com/eavekit/eavekit/blob/main/docs/test-a-plugin.md) · [发版方法](https://github.com/eavekit/eavekit/blob/main/docs/release.md)

## 许可证

[Apache-2.0](LICENSE)
