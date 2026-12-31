// 权限的前端：只有逻辑，页面由站点写。界面上的几块由站点传进来
import { definePlugin } from 'eavekit-web'

export const accessPlugin = ({ blocks = [] } = {}) => definePlugin({ name: 'access', protocol: '0.1', blocks })

/** 当前登录的人有哪些权限。站点把 can 交给框架的 host，菜单和按钮就按权限显示。
 *
 * 没读到之前、读取失败以后，一律当没有。登录、换人、保存了权限以后，和别的接口回 403 时，都再调一次 load。 */
export const createMe = ({ api }, { reactive = x => x } = {}) => {
  const s = reactive({ ready: false, owner: false, perms: [] })
  let turn = 0
  const clear = () => { turn++; Object.assign(s, { ready: false, owner: false, perms: [] }) }
  return {
    s, clear, can: perm => s.perms.includes(perm),
    async load() {
      const mine = ++turn
      try {
        const got = await api.get('/access/me')
        if (mine === turn) Object.assign(s, { ready: true, owner: got.owner, perms: got.perms })
      } catch (e) { if (mine === turn) clear(); throw e }
    }
  }
}

const minus = (a, b) => a.filter(x => !b.includes(x))
/** 改了哪些：{ more: 添加的, lost: 移除的 } */
export const change = (was, now) => ({ more: minus(now, was), lost: minus(was, now) })

/** 用 Vue 的站点把 reactive 传进来。host.api 见协议第 10 节 */
export const createAccess = ({ api }, { reactive = x => x } = {}) => {
  // role 是只看哪个角色的用户，0 是全部；asked 是正在搜的字；listed 是站点能不能列出全部用户
  const s = reactive({ version: 0, me: {}, items: [], groups: [], users: [], more: false, listed: true, role: 0, asked: '' })
  let turn = 0 // 只认最后一次要的，慢回来的不盖掉后面的
  const load = async () => { const { version, me, items, groups } = await api.get('/access/roles'); Object.assign(s, { version, me, items, groups }) }
  const loadUsers = async (skip = 0) => {
    const mine = ++turn, { role, asked } = s
    const got = asked ? await api.post('/access/users/find', { text: asked, skip }) : await api.get('/access/users', { role, skip })
    if (mine !== turn) return
    const have = new Set(skip ? s.users.map(u => u.id) : [])
    Object.assign(s, { users: [...skip ? s.users : [], ...got.items.filter(u => !have.has(u.id))], more: got.more, listed: asked ? s.listed : role ? s.listed : got.listed, version: got.version })
  }
  /** 存的时候带上打开表单时的版本号，不用后来刷新到的，不然会盖掉别人的改动 */
  const post = (path, version, body = {}) => api.post(`/access/${path}`, { version, ...body })
  const perm = key => { for (const g of s.groups) for (const x of g.items) if (x.key === key) return x }
  return {
    s, load, loadUsers, perm,
    title: key => perm(key)?.name ?? key,
    role: id => s.items.find(r => r.id === id),
    pick(role) { Object.assign(s, { role, asked: '' }); return loadUsers() },
    find(text) { Object.assign(s, { asked: text.trim(), role: 0 }); return loadUsers() },
    next: () => loadUsers(s.users.length),
    async saveRole({ id, version, name, note, active, perms }) { await post(id ? `roles/${id}` : 'roles', version, { name, note, active, perms }); await load() },
    async removeRole(id) { await post(`roles/${id}/remove`, s.version); await load() },
    async saveUser({ id, version, roles }) { await post(`users/${id}`, version, { roles }); await load(); await loadUsers() }
  }
}
