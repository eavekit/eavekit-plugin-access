<img src="docs/banner.svg" width="100%" alt="Access Control: manage user permissions by role, with delegated administration">

# Access Control

[简体中文](README.md) | English

[![Version](https://img.shields.io/github/v/release/eavekit/eavekit-plugin-access?label=Version)](https://github.com/eavekit/eavekit-plugin-access/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/eavekit/eavekit-plugin-access/check.yml?event=pull_request&label=Tests)](https://github.com/eavekit/eavekit-plugin-access/actions/workflows/check.yml)
[![Framework](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-access%2Fmain%2Fpyproject.toml&search=eavekit%3E%3D%28%5B0-9.%5D%2B%29&replace=%E2%89%A5%20$1&label=Framework&color=blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-access%2Fmain%2Fpyproject.toml&label=Python)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/eavekit/eavekit-plugin-access?label=License)](LICENSE)

Manage user permissions by role, with delegated administration and an audit log. For admin panels shared by several people.

## What it does

- Add roles and check their permissions plugin by plugin. Permissions that other plugins declare are listed automatically, with nothing to register.
- Assign roles to users. A user can have several roles and gets the permissions of all of them.
- Managing roles and assigning roles are permissions too, and can be given to other roles, so several people can share the work.
- Menus and buttons are shown by permission, and routes are blocked by permission.
- Changes take effect right away. Every change verifies identity and is written to the audit log.
- Available in Simplified Chinese and English.

It doesn't support departments, positions, data scopes, menu management or permissions for a single user, and it doesn't add users or change passwords. The site or a login plugin manages users.

If your admin panel has only one user, you don't need this plugin, and leaving it out makes no difference.

### Rules for granting

“Owner” is a built-in role with every permission. It can't be changed, disabled or deleted, and there can be several owners. At least one owner who isn't disabled always has to remain.

When other users manage permissions, they can't go beyond their own:

| Rule | Description |
|---|---|
| You can only grant permissions you have | You can't check permissions you don't have, and you can't assign roles that contain them or take such roles away from other users |
| You can't change yourself | You can't change your own roles, or a role you have |
| You can't change users and roles with more permissions | Someone who has even one permission you don't have counts as having more. If each of you has something the other doesn't, neither can change the other. People with exactly the same permissions can change each other |
| You can't do it indirectly | If someone with a role has more permissions than you, you can't change that role either |
| Disabled roles and plugins that aren't installed count too | All permissions stored in a role are compared, so nothing goes out of bounds when they're enabled again |
| Checked again when saving | If your permission was taken away, or the role or account was disabled while you were editing, you can't save |

These permissions are about the same as being the owner. Only the owner has them, and they can't be granted to other roles:

| Key | Reason |
|---|---|
| `manager:install` | Can install plugins, which amounts to running code on the server |
| `manager:use` | Can disable other plugins, including the ones that protect the site |

Having no role, a disabled role, an undeclared permission or a failed database read all count as not having permission.

## Install and turn on

Requires protocol 0.1 and framework 0.1.32. Supports SQLite, PostgreSQL, MySQL and MariaDB. The site has to provide `people` (to look up users) and `step_up` (to verify identity again), and have an audit log: install the Safeguards plugin, or write `Host.audit` in your site. It doesn't start without them.

For a complete example site, see [`examples/many.py`](examples/many.py). The tests use it too.

### 1. Add it to the list

```python
kit = Kit(site, [..., Access()])
site.kit = kit
```

It can be created without arguments. Your site's own permissions go here, so that they can be given to roles:

```python
Access(
    permissions=[Permission("site:settings", "Change settings", "Site")],
    owner_only={"site:settings": "Can change login and security settings"},  # owner only. You can only add to this
    sensitive={"site:users": "Disabled users can't sign in"},      # explains the consequence when it's checked
)
```

If “Change settings” on your site can change login and security settings, put it in `owner_only`.

### 2. Hand permission checks over from your site

Once you've identified the signed-in user, read their permissions once and keep them on that user object. `can` looks only at this object and doesn't connect to the database:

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
        def allowed(account=Depends(one_user), db=Depends(one_db)):  # one_user is your site's own login
            me = self.known(db, account.id)
            if not all(self.can(me, p) for p in perms):
                raise HTTPException(403, "You don't have permission. Ask an administrator if you need it")
            return me
        return Depends(allowed)

    def can(self, user, perm):
        access = self.kit.service("access")
        return bool(access and access.can(user.grants, perm))

    def who_can(self, db, perm):
        access = self.kit.service("access")
        return access.who_can(db, perm) if access else []

    def person(self, db, id):  # returns None for disabled users
        return self.known(db, id) if self.is_active(db, id) else None

    def everyone(self, db, find="", skip=0, limit=50):
        ...  # returns one page of Person. Without it, users are searched by ID on the page
```

Don't keep the permissions for the next request. Otherwise taking one away doesn't take effect right away.

### 3. When your site disables or deletes users

```python
db.commit()                      # ends the transaction that identified the user
access.leaving(db, [id])         # refuses if no owner would be left, and also keeps the order
if not access.manages(db, me.id, id):
    raise HTTPException(403, "This user has permissions you don't have")
access.leaving(db, [id], deleted=True)  # only when deleting a user. Clears their roles. Leave this line out when disabling
...                              # disable or delete the user, then commit
```

Keep this order. `manages` decides by the roles the other person has now, so it must be called before the roles are cleared.

Check with `manages` before resetting someone else's sign-in method too. Otherwise a user with fewer permissions could use that to sign in to an account with more.

### 4. Name the first owner

After upgrading the database, run this on the server:

```bash
site-command access owner user-id
```

You can also use this command to recover when no owner can sign in. It's written to the audit log. The command is attached with `kit.add_commands`.

### 5. Show the page

```js
import { createMe } from 'eavekit-access-web'
import access from 'eavekit-access-web/page.js'

const me = createMe({ api }, { reactive })
await me.load()                                   // also call this after signing in or switching users. Call me.clear() on sign-out
const host = { api, can: me.can }
createKit({ host, plugins: [access(host, { changed: () => me.load() })] })
```

Also call `me.load()` once when another route returns 403, so that the menu is updated. Until the permissions have been read, `can` always says no.

On a site with Plugin Manager, put this plugin in `fixed` so that it can't be disabled from the admin panel.

To stop using it, first change your site's `can` and `who_can` back to what they were, then remove the plugin from the list and restart.

## Dependencies

No other plugin is required.

- Optional: the Safeguards plugin, for the audit log. If your site writes `Host.audit` itself, that one is used.
- For the site and other plugins: the `access` capability. None of these functions commits.

| Function | Description |
|---|---|
| `grants(db, id)` | The user's current permissions. Pass them to `can` as they are |
| `can(grants, key)` | Whether they have it. Doesn't connect to the database |
| `who_can(db, key)` | IDs of users who have the permission and aren't disabled |
| `roles(db)`, `in_role(db, role_id)` | All roles, and the IDs of users in a role who aren't disabled |
| `leaving(db, ids, deleted=False)` | Call before disabling or deleting users, and first in the transaction. Call it with `deleted=True` only after `manages` has passed |
| `manages(db, who, whom)` | Whether the first may change the second |

- Events it sends:

| Event | Arguments | When |
|---|---|---|
| `access.changed` | `db`, a list of user IDs | When users' roles change: changing a user's roles, naming an owner with the command, or deleting a user and clearing their roles. Sent after the data is written and before it's committed, in the same transaction as the change |

Other plugins receive it by writing it in `on`, for example `on = {"access.changed": "moved"}`, and mustn't commit themselves. If a receiver raises an error, the whole change is undone. It isn't sent when nothing really changed, when a user is only disabled, or when a role's permissions change. `access_state` is already locked when it's sent. A receiver that needs to lock its own tables does so after that, because a fixed order keeps them from waiting for each other.

If there's no usable owner, `monitor.checks` reports it.

## Settings

None.

## Permissions

| Key | What it allows | Suggested for |
|---|---|---|
| `access:read` | View roles and user permissions | Administrators |
| `access:roles` | Manage roles. Also needs `access:read` | Administrators. Sensitive |
| `access:assign` | Assign roles to users. Also needs `access:read` | Administrators. Sensitive |

When a plugin upgrade adds a permission, nobody but the owner has it by default. The page shows “Not granted to any role yet”.

## API

Routes that make changes all need a recent identity check. `version` in the request body is the version number from when the page was opened. If someone else has made changes since, they return 409.

| Route | Who can call it | What it does |
|---|---|---|
| `GET /access/me` | Anyone signed in | Returns whether they're the `owner` and the `perms` they have |
| `GET /access/roles` | `access:read` | Returns the version number, all roles and all permissions grouped by plugin, and says which can be changed |
| `POST /access/roles` | `access:roles` | Adds a role: `version`, `name`, `note`, `active`, `perms` |
| `POST /access/roles/{id}` | `access:roles` | Edits, enables or disables a role, with the same content |
| `POST /access/roles/{id}/remove` | `access:roles` | Deletes a role. Returns 409 if it still has users |
| `GET /access/users` | `access:read` | Returns users and their roles, 50 at a time. `role` is a role ID and `skip` is how many to skip |
| `POST /access/users/find` | `access:read` | Searches users by `text`. If the site hasn't written `everyone`, this is a user ID |
| `POST /access/users/{id}` | `access:assign` | Changes a user's roles. `roles` is the full list of role IDs |

## Tables

| Table | What it stores | Personal data |
|---|---|---|
| `access_state` | The version number, in a single row | No |
| `access_roles` | Each role's name, description and whether it's enabled | No |
| `access_role_perms` | Each role's permission keys | No |
| `access_members` | User IDs and role IDs | Only user IDs, no names or email addresses |

The audit log records who did it, role names, permission keys and user IDs, without names or email addresses.

User IDs have to be integers that never change. If data scopes or departments are added later, they get tables of their own that refer to role IDs, and the existing tables and routes stay the same.

## Disable and remove

The tables are kept after you disable the plugin, and the roles and assignments come back when you install it again. When another plugin is removed, its permissions stay in the roles without any effect and come back when it's installed again. The owner can clear them when editing a role.

If you no longer need it, back up first, then drop the four tables above.

This plugin doesn't restrict people who can change the database directly or sign in to the server.

## Upgrade notes

For what changed in each version, how to upgrade and whether you can roll back, see [CHANGELOG.md](CHANGELOG.md) (Chinese).

## Development

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

Testing on PostgreSQL, MySQL or MariaDB wipes the target database, so point it only at an empty one kept for testing:

```bash
EAVEKIT_TEST_DB=postgresql+psycopg://user:password@127.0.0.1/empty pytest
```

[Testing](https://github.com/eavekit/eavekit/blob/main/docs/en/test-a-plugin.md) · [Releasing](https://github.com/eavekit/eavekit/blob/main/docs/release.md) (Chinese)

## License

[Apache-2.0](LICENSE)
