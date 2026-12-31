// 现成的权限页，在后台安装时由插件管理加载。站点也可以不用它，照 index.js 自己写
import { h, reactive } from 'vue'
import { accessPlugin, change, createAccess } from './index.js'
import { inZone, page } from './parts.js'

const tag = (text, kind = '') => h('span', { key: text, class: ['tag', kind] }, text)
const UNDER = 'access:read' // 能管角色或分配角色的，也要看得到

/** changed() 在保存以后调：自己的权限可能变了，站点再取一次 createMe 的 load */
export const createPage = (host, { changed = () => {} } = {}) => {
  inZone(host)
  const it = createAccess(host, { reactive }), { s } = it
  const loads = { roles: it.load, users: () => Promise.all([it.load(), it.loadUsers()]) }
  const go = (k, tab) => { Object.assign(k.s, { tab, edit: null, ready: false }); return k.look() }
  /** 没存成的，把列表换成新的，填的东西留着；别人改过的要重新打开才能存 */
  const save = async (k, what, said) => {
    try { await what() } catch (e) { await loads[k.s.tab]().catch(() => {}); throw e }
    k.s.edit = null; k.say(said)
    await changed()
  }
  const names = keys => keys.map(it.title).join('、')
  const box = (x, on, off, title, notes, set) => h('label', { key: x, class: ['one', off && 'off'] }, [
    h('input', { type: 'checkbox', checked: on, disabled: off, onChange: e => set(e.target.checked) }), h('span', [h('b', title), ...notes])])
  const diff = ({ more, lost }, name, all) => h('div', { class: 'diff', role: 'status' }, [
    h('p', ['将添加：', more.length ? name(more) : '无']), h('p', ['将移除：', lost.length ? name(lost) : '无']), all])

  // ---------------- 角色 ----------------

  const start = (k, r) => {
    k.say('')
    const perms = r ? [...r.perms] : []
    k.s.edit = { id: r?.id ?? 0, version: s.version, name: r?.name ?? '', note: r?.note ?? '', active: r?.active ?? true, on: r?.active ?? true, perms, was: r ? [...r.perms, ...r.lost] : [], lost: r ? [...r.lost] : [], users: r?.users ?? 0, find: '', old: r?.name, view: r ? !r.can : false, why: r?.why ?? '' }
  }
  const roles = k => k.s.edit ? role(k, k.s.edit) : [
    s.me.roles && h('p', k.main('添加角色', async () => start(k))),
    h('ul', s.items.map(r => k.row(r.id, [r.name, r.owner && tag('内置'), !r.active && tag('已停用', 'bad')], [
      `${r.owner ? '全部权限' : `${r.perms.length} 项权限`} · ${r.users} 名用户`, r.note, r.lost.length > 0 && `${r.lost.length} 项权限的插件未安装，不起作用`, s.me.roles && !r.owner && r.why], [
      r.users > 0 && k.button('查看用户', () => { s.role = r.id; s.asked = k.s.find = ''; return go(k, 'users') }),
      !r.owner && k.button(r.can ? '编辑' : '查看', () => start(k, r)),
      r.can && !r.users && k.sure(`role-${r.id}`, '删除', `将删除角色“${r.name}”，无法恢复`, '删除', () => save(k, () => it.removeRole(r.id), '已删除角色'))]))),
    s.items.length < 2 && k.none('暂无自定义角色')]

  const role = (k, x) => {
    const word = x.find.trim().toLowerCase(), full = [...x.perms, ...x.lost], d = change(x.was, full)
    const risky = d.more.filter(key => it.perm(key)?.level === 'sensitive')
    const set = (key, on) => {
      x.perms = on ? [...x.perms, key] : x.perms.filter(n => n !== key)
      if (on && ['access:roles', 'access:assign'].includes(key) && !x.perms.includes(UNDER) && it.perm(UNDER)?.mine) x.perms.push(UNDER)
      k.s.ask = ''
    }
    const go = () => save(k, () => it.saveRole({ ...x, perms: full }), '已保存')
    const other = s.items.filter(r => !r.owner && r.id !== x.id && r.perms.length)
    const one = p => {
      const on = x.perms.includes(p.key), mine = p.mine || x.was.includes(p.key), off = x.view || p.level === 'owner' || !mine
      return box(p.key, on, off, p.name, [
        p.level === 'owner' && h('small', [tag('仅限站长'), ' ', p.why]), p.level === 'sensitive' && h('small', [tag('敏感', 'bad'), ' ', p.why]),
        !x.view && p.level !== 'owner' && !mine && h('small', '你没有此权限，无法授予'), !p.used && p.level !== 'owner' && h('small', '尚未授予任何角色')], v => set(p.key, v))
    }
    const groups = s.groups.map(g => ({ ...g, show: g.items.filter(p => !word || `${g.title} ${p.name} ${p.key}`.toLowerCase().includes(word)) })).filter(g => g.show.length)
    return h('form', { onSubmit: e => { e.preventDefault(); if (risky.length) k.s.ask = 'risky'; else k.run(go) } }, [
      h('h3', x.view ? `查看角色“${x.name}”` : x.id ? `编辑角色“${x.old}”` : '添加角色'), x.view && x.why && k.none(x.why),
      !x.view && h('div', { class: 'grid' }, [
        k.field('名称', { value: x.name, required: true, maxlength: 40, autocomplete: 'off', onInput: e => { x.name = e.target.value } }),
        k.field('说明（可选）', { value: x.note, maxlength: 200, autocomplete: 'off', onInput: e => { x.note = e.target.value } }),
        !x.id && other.length > 0 && k.field('复制已有角色的权限', { value: '', onChange: e => { const from = it.role(Number(e.target.value)); if (from) x.perms = from.perms.filter(key => it.perm(key)?.mine); e.target.value = '' } }, 'select', [h('option', { value: '' }, '选择角色'), ...other.map(r => h('option', { value: r.id }, r.name))])]),
      !x.view && h('label', { class: 'check' }, [h('input', { type: 'checkbox', checked: x.active, onChange: e => { x.active = e.target.checked } }), '启用']),
      h('h3', `权限，已选 ${x.perms.length} 项`),
      k.field('搜索权限', { type: 'search', value: x.find, autocomplete: 'off', onInput: e => { x.find = e.target.value }, onKeydown: e => { if (e.key === 'Enter') e.preventDefault() } }),
      groups.length ? groups.map(g => h('fieldset', { key: g.title }, [h('legend', [g.title, h('small', `已选 ${g.items.filter(p => x.perms.includes(p.key)).length} / ${g.items.length}`)]), ...g.show.map(one)])) : k.none('未找到匹配的权限'),
      x.lost.length > 0 && h('fieldset', [h('legend', '插件未安装，重新安装后恢复'), ...x.lost.map(key => box(key, true, x.view, key, [], () => { x.lost = x.lost.filter(n => n !== key) }))]),
      !x.view && diff(d, names, x.users > 0 && (d.more.length || d.lost.length || x.active !== x.on) && h('p', `此更改影响 ${x.users} 名用户，保存后立即生效。`)),
      h('div', { class: 'acts' }, x.view ? k.button('返回', () => { k.s.edit = null }) : [
        k.s.ask === 'risky' ? k.sure('risky', '保存', `将授予敏感权限：${names(risky)}`, '保存', go) : h('button', { class: 'main', disabled: k.s.busy }, '保存'),
        k.s.ask !== 'risky' && k.button('取消', () => { k.s.edit = null })])])
  }

  // ---------------- 用户 ----------------

  const called = u => u.gone ? `已删除的用户 ${u.id}` : u.name || `用户 ${u.id}`
  const users = k => [
    h('form', { class: 'find', role: 'search', onSubmit: e => { e.preventDefault(); k.s.edit = null; k.run(() => it.find(k.s.find)) } }, [
      h('input', { type: 'search', value: k.s.find, 'aria-label': s.listed ? '搜索用户' : '用户编号', placeholder: s.listed ? '搜索姓名' : '输入用户编号', autocomplete: 'off', maxlength: 100, onInput: e => { k.s.find = e.target.value } }),
      h('button', { disabled: k.s.busy }, '搜索'), s.asked && k.button('清除', () => { k.s.find = ''; return k.soon(() => it.pick(0)) })]),
    k.field('角色', { value: s.role, disabled: !!s.asked, onChange: e => { k.s.edit = null; k.soon(() => it.pick(Number(e.target.value))) } }, 'select', [h('option', { value: 0 }, '全部'), ...s.items.map(r => h('option', { value: r.id }, r.name))]),
    !s.listed && !s.asked && !s.role && k.none('以下为已分配角色的用户。为其他用户分配角色时，请按编号搜索。'),
    s.users.length ? h('ul', s.users.map(u => k.s.edit?.user === u.id ? h('li', { key: u.id }, user(k, k.s.edit, u)) : k.row(u.id, [called(u), !u.active && !u.gone && tag('已停用', 'bad')], [
      u.roles.map(id => it.role(id)).filter(Boolean).map(r => r.active ? r.name : `${r.name}（已停用）`).join('、') || '未分配角色', s.me.assign && u.why],
    u.can ? [k.button('编辑', () => { k.say(''); k.s.edit = { user: u.id, version: s.version, roles: [...u.roles], was: [...u.roles] } })] : []))) : k.none(s.asked ? '未找到匹配的用户' : '暂无用户'),
    s.more && h('p', k.act('加载更多', it.next)),
    k.none('此处只分配角色。添加、停用和删除用户在站点的用户管理中进行。')]

  const user = (k, x, u) => {
    const d = change(x.was, x.roles), top = s.items.find(r => r.owner)?.id
    const go = () => save(k, () => it.saveUser({ id: u.id, version: x.version, roles: x.roles }), '已保存')
    const rises = d.more.includes(top), falls = d.lost.includes(top)
    return h('form', { class: 'edit', onSubmit: e => { e.preventDefault(); if (rises || falls) k.s.ask = 'top'; else k.run(go) } }, [
      h('h3', `编辑“${called(u)}”的角色`),
      h('fieldset', [h('legend', '角色'), ...s.items.map(r => box(r.id, x.roles.includes(r.id), !r.give || u.gone && !x.was.includes(r.id), [r.name, !r.active && tag('已停用', 'bad')], [h('small', r.owner ? '全部权限，包括安装插件和更改权限' : r.perms.length ? names(r.perms) : '没有权限'), r.stop && h('small', r.stop)],
        v => { k.s.ask = ''; x.roles = v ? [...x.roles, r.id] : x.roles.filter(n => n !== r.id) }))]),
      diff(d, ids => ids.map(id => it.role(id)?.name ?? id).join('、')),
      h('div', { class: 'acts' }, k.s.ask === 'top'
        ? k.sure('top', '保存', rises ? '将授予全部权限，包括安装插件和更改权限' : '将移除站长的全部权限，立即生效', rises ? '设为站长' : '移除站长', go)
        : [h('button', { class: 'main', disabled: k.s.busy || !d.more.length && !d.lost.length }, '保存'), k.button('取消', () => { k.s.edit = null })])])
  }

  return page('access', '权限', {
    state: { tab: 'roles', edit: null, find: '' }, load: k => loads[k.s.tab](),
    view: k => [
      !(k.s.tab === 'roles' && k.s.edit) && k.tabs(k.s.tab, [['roles', '角色'], ['users', '用户']], tab => { s.role = 0; s.asked = k.s.find = ''; return go(k, tab) }),
      { roles, users }[k.s.tab](k)]
  })
}

export default (host, options) => accessPlugin({
  blocks: [{ id: 'all', path: '/access', title: '权限', component: createPage(host, options), fits: ['page'], perm: 'access:read' }]
})
