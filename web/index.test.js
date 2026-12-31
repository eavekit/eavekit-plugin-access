import assert from 'node:assert/strict'
import { register } from 'node:module'
import { test } from 'node:test'

// 检查时不装 eavekit-web，给最小的替身。认不认得由框架那边拿真的再查一遍
const stub = 'data:text/javascript,' + encodeURIComponent('export const definePlugin = x => x')
register('data:text/javascript,' + encodeURIComponent(`export const resolve = (name, at, next) => name === 'eavekit-web' ? { url: ${JSON.stringify(stub)}, shortCircuit: true } : next(name, at)`))
const { accessPlugin, change, createAccess, createMe } = await import('./index.js')

test('报名字、版本和菜单', () => {
  assert.deepEqual(accessPlugin({ blocks: [{ path: '/access' }] }), { name: 'access', protocol: '0.1', blocks: [{ path: '/access' }] })
})
test('没读到之前和读取失败以后，都当没有权限', async () => {
  let fail = false
  const me = createMe({ api: { get: async () => { if (fail) throw new Error('断网'); return { owner: false, perms: ['content:read'] } } } })
  assert.equal(me.can('content:read'), false)
  await me.load()
  assert.deepEqual([me.can('content:read'), me.can('content:edit'), me.can(undefined)], [true, false, false])
  fail = true
  await assert.rejects(me.load(), /断网/)
  assert.equal(me.can('content:read'), false)
})
test('换了人，先前那个人的权限慢回来也不算', async () => {
  const wait = [], me = createMe({ api: { get: () => new Promise(ok => wait.push(ok)) } })
  const a = me.load(); me.clear(); const b = me.load()
  wait[1]({ owner: false, perms: [] }); await b
  wait[0]({ owner: true, perms: ['content:edit'] }); await a
  assert.deepEqual([me.s.owner, me.can('content:edit')], [false, false])
})
test('保存时带打开时的版本号，不带后来刷新到的', async () => {
  const sent = [], api = { get: async path => path === '/access/roles' ? { version: 9, me: {}, items: [], groups: [] } : { version: 9, items: [], more: false, listed: true }, post: async (...x) => { sent.push(x) } }
  const it = createAccess({ api })
  await it.load()
  await it.saveRole({ id: 3, version: 7, name: '编辑', note: '', active: true, perms: ['a'], find: '不该带上' })
  await it.saveRole({ id: 0, version: 9, name: '新', note: '', active: true, perms: [] })
  await it.saveUser({ id: 12, version: 8, roles: [3] })
  await it.removeRole(3)
  assert.deepEqual(sent, [['/access/roles/3', { version: 7, name: '编辑', note: '', active: true, perms: ['a'] }], ['/access/roles', { version: 9, name: '新', note: '', active: true, perms: [] }],
    ['/access/users/12', { version: 8, roles: [3] }], ['/access/roles/3/remove', { version: 9 }]])
})
test('姓名放在请求体里；慢回来的旧结果不盖掉新的', async () => {
  const wait = {}, asked = []
  const api = { get: (_, { role }) => new Promise(ok => { wait[role] = () => ok({ version: 1, items: [{ id: role }], more: false, listed: true }) }), post: async (...x) => { asked.push(x); return { version: 1, items: [{ id: 5 }], more: true, listed: true } } }
  const it = createAccess({ api }), a = it.pick(1), b = it.pick(2)
  wait[2](); await b; wait[1](); await a
  assert.deepEqual(it.s.users, [{ id: 2 }])
  await it.find(' 张三 ')
  assert.deepEqual([asked, it.s.role, it.s.more], [[['/access/users/find', { text: '张三', skip: 0 }]], 0, true])
  await it.next()
  assert.deepEqual(it.s.users, [{ id: 5 }]) // 重复的不列两遍
})
test('列出改了哪些', () => {
  assert.deepEqual(change(['a', 'b'], ['b', 'c']), { more: ['c'], lost: ['a'] })
})
