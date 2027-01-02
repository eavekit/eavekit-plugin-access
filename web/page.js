// 现成的权限页，在后台安装时由插件管理加载。站点也可以不用它，照 index.js 自己写
import { h, reactive } from 'vue'
import { accessPlugin, change, createAccess } from './index.js'
import { inZone, page, t } from './parts.js'
import { words } from './text.js'

const tag = (text, kind = '') => h('span', { key: text, class: ['tag', kind] }, text)
const list = of => t('list', { of })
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
  const names = keys => list(keys.map(it.title))
  const box = (x, on, off, title, notes, set) => h('label', { key: x, class: ['one', off && 'off'] }, [
    h('input', { type: 'checkbox', checked: on, disabled: off, onChange: e => set(e.target.checked) }), h('span', [h('b', title), ...notes])])
  const diff = ({ more, lost }, name, all) => h('div', { class: 'diff', role: 'status' }, [
    h('p', t('more', { what: more.length ? name(more) : t('nothing') })), h('p', t('lost', { what: lost.length ? name(lost) : t('nothing') })), all])

  // ---------------- 角色 ----------------

  const start = (k, r) => {
    k.say('')
    const perms = r ? [...r.perms] : []
    k.s.edit = { id: r?.id ?? 0, version: s.version, name: r?.name ?? '', note: r?.note ?? '', active: r?.active ?? true, on: r?.active ?? true, perms, was: r ? [...r.perms, ...r.lost] : [], lost: r ? [...r.lost] : [], users: r?.users ?? 0, find: '', old: r?.name, view: r ? !r.can : false, why: r?.why ?? '' }
  }
  const roles = k => k.s.edit ? role(k, k.s.edit) : [
    s.me.roles && h('p', k.main(t('role.add'), async () => start(k))),
    h('ul', s.items.map(r => k.row(r.id, [r.name, r.owner && tag(t('builtin')), !r.active && tag(t('disabled'), 'bad')], [
      t('role.told', { owner: r.owner ? 'yes' : 'no', n: r.perms.length, users: r.users }), r.note, r.lost.length > 0 && t('role.lost', { n: r.lost.length }), s.me.roles && !r.owner && r.why], [
      r.users > 0 && k.button(t('see.users'), () => { s.role = r.id; s.asked = k.s.find = ''; return go(k, 'users') }),
      !r.owner && k.button(r.can ? t('edit') : t('view'), () => start(k, r)),
      r.can && !r.users && k.sure(`role-${r.id}`, t('delete'), t('role.delete', { name: r.name }), t('delete'), () => save(k, () => it.removeRole(r.id), t('role.deleted')))]))),
    s.items.length < 2 && k.none(t('none.roles'))]

  const role = (k, x) => {
    const word = x.find.trim().toLowerCase(), full = [...x.perms, ...x.lost], d = change(x.was, full)
    const risky = d.more.filter(key => it.perm(key)?.level === 'sensitive')
    const set = (key, on) => {
      x.perms = on ? [...x.perms, key] : x.perms.filter(n => n !== key)
      if (on && ['access:roles', 'access:assign'].includes(key) && !x.perms.includes(UNDER) && it.perm(UNDER)?.mine) x.perms.push(UNDER)
      k.s.ask = ''
    }
    const go = () => save(k, () => it.saveRole({ ...x, perms: full }), t('saved'))
    const other = s.items.filter(r => !r.owner && r.id !== x.id && r.perms.length)
    const one = p => {
      const on = x.perms.includes(p.key), mine = p.mine || x.was.includes(p.key), off = x.view || p.level === 'owner' || !mine
      return box(p.key, on, off, p.name, [
        p.level === 'owner' && h('small', [tag(t('owner.only')), ' ', p.why]), p.level === 'sensitive' && h('small', [tag(t('sensitive'), 'bad'), ' ', p.why]),
        !x.view && p.level !== 'owner' && !mine && h('small', t('not.mine')), !p.used && p.level !== 'owner' && h('small', t('unused'))], v => set(p.key, v))
    }
    const groups = s.groups.map(g => ({ ...g, show: g.items.filter(p => !word || `${g.title} ${p.name} ${p.key}`.toLowerCase().includes(word)) })).filter(g => g.show.length)
    return h('form', { onSubmit: e => { e.preventDefault(); if (risky.length) k.s.ask = 'risky'; else k.run(go) } }, [
      h('h3', x.view ? t('role.view', { name: x.name }) : x.id ? t('role.edit', { name: x.old }) : t('role.add')), x.view && x.why && k.none(x.why),
      !x.view && h('div', { class: 'grid' }, [
        k.field(t('name'), { value: x.name, required: true, maxlength: 40, autocomplete: 'off', onInput: e => { x.name = e.target.value } }),
        k.field(t('note'), { value: x.note, maxlength: 200, autocomplete: 'off', onInput: e => { x.note = e.target.value } }),
        !x.id && other.length > 0 && k.field(t('copy'), { value: '', onChange: e => { const from = it.role(Number(e.target.value)); if (from) x.perms = from.perms.filter(key => it.perm(key)?.mine); e.target.value = '' } }, 'select', [h('option', { value: '' }, t('choose')), ...other.map(r => h('option', { value: r.id }, r.name))])]),
      !x.view && h('label', { class: 'check' }, [h('input', { type: 'checkbox', checked: x.active, onChange: e => { x.active = e.target.checked } }), t('enabled')]),
      h('h3', t('perms', { n: x.perms.length })),
      k.field(t('perms.find'), { type: 'search', value: x.find, autocomplete: 'off', onInput: e => { x.find = e.target.value }, onKeydown: e => { if (e.key === 'Enter') e.preventDefault() } }),
      groups.length ? groups.map(g => h('fieldset', { key: g.title }, [h('legend', [g.title, h('small', t('picked', { n: g.items.filter(p => x.perms.includes(p.key)).length, all: g.items.length }))]), ...g.show.map(one)])) : k.none(t('none.perms')),
      x.lost.length > 0 && h('fieldset', [h('legend', t('gone.plugin')), ...x.lost.map(key => box(key, true, x.view, key, [], () => { x.lost = x.lost.filter(n => n !== key) }))]),
      !x.view && diff(d, names, x.users > 0 && (d.more.length || d.lost.length || x.active !== x.on) && h('p', t('affects', { n: x.users }))),
      h('div', { class: 'acts' }, x.view ? k.button(t('back'), () => { k.s.edit = null }) : [
        k.s.ask === 'risky' ? k.sure('risky', t('save'), t('risky', { what: names(risky) }), t('save'), go) : h('button', { class: 'main', disabled: k.s.busy }, t('save')),
        k.s.ask !== 'risky' && k.button(t('cancel'), () => { k.s.edit = null })])])
  }

  // ---------------- 用户 ----------------

  const called = u => u.gone ? t('user.gone', { id: u.id }) : u.name || t('user.id', { id: u.id })
  const users = k => [
    h('form', { class: 'find', role: 'search', onSubmit: e => { e.preventDefault(); k.s.edit = null; k.run(() => it.find(k.s.find)) } }, [
      h('input', { type: 'search', value: k.s.find, 'aria-label': s.listed ? t('users.find') : t('users.number'), placeholder: s.listed ? t('users.find.fill') : t('users.number.fill'), autocomplete: 'off', maxlength: 100, onInput: e => { k.s.find = e.target.value } }),
      h('button', { disabled: k.s.busy }, t('search')), s.asked && k.button(t('clear'), () => { k.s.find = ''; return k.soon(() => it.pick(0)) })]),
    k.field(t('role'), { value: s.role, disabled: !!s.asked, onChange: e => { k.s.edit = null; k.soon(() => it.pick(Number(e.target.value))) } }, 'select', [h('option', { value: 0 }, t('all')), ...s.items.map(r => h('option', { value: r.id }, r.name))]),
    !s.listed && !s.asked && !s.role && k.none(t('unlisted')),
    s.users.length ? h('ul', s.users.map(u => k.s.edit?.user === u.id ? h('li', { key: u.id }, user(k, k.s.edit, u)) : k.row(u.id, [called(u), !u.active && !u.gone && tag(t('disabled'), 'bad')], [
      list(u.roles.map(id => it.role(id)).filter(Boolean).map(r => r.active ? r.name : t('role.off', { name: r.name }))) || t('no.roles'), s.me.assign && u.why],
    u.can ? [k.button(t('edit'), () => { k.say(''); k.s.edit = { user: u.id, version: s.version, roles: [...u.roles], was: [...u.roles] } })] : []))) : k.none(s.asked ? t('none.match') : t('none.users')),
    s.more && h('p', k.act(t('load'), it.next)),
    k.none(t('users.note'))]

  const user = (k, x, u) => {
    const d = change(x.was, x.roles), top = s.items.find(r => r.owner)?.id
    const go = () => save(k, () => it.saveUser({ id: u.id, version: x.version, roles: x.roles }), t('saved'))
    const rises = d.more.includes(top), falls = d.lost.includes(top)
    return h('form', { class: 'edit', onSubmit: e => { e.preventDefault(); if (rises || falls) k.s.ask = 'top'; else k.run(go) } }, [
      h('h3', t('user.edit', { name: called(u) })),
      h('fieldset', [h('legend', t('roles')), ...s.items.map(r => box(r.id, x.roles.includes(r.id), !r.give || u.gone && !x.was.includes(r.id), [r.name, !r.active && tag(t('disabled'), 'bad')], [h('small', r.owner ? t('owner.all') : r.perms.length ? names(r.perms) : t('no.perms')), r.stop && h('small', r.stop)],
        v => { k.s.ask = ''; x.roles = v ? [...x.roles, r.id] : x.roles.filter(n => n !== r.id) }))]),
      diff(d, ids => list(ids.map(id => it.role(id)?.name ?? id))),
      h('div', { class: 'acts' }, k.s.ask === 'top'
        ? k.sure('top', t('save'), rises ? t('rises.why') : t('falls.why'), rises ? t('rises') : t('falls'), go)
        : [h('button', { class: 'main', disabled: k.s.busy || !d.more.length && !d.lost.length }, t('save')), k.button(t('cancel'), () => { k.s.edit = null })])])
  }

  return page('access', () => t('page.title'), {
    state: { tab: 'roles', edit: null, find: '' }, load: k => loads[k.s.tab](),
    view: k => [
      !(k.s.tab === 'roles' && k.s.edit) && k.tabs(k.s.tab, [['roles', t('roles')], ['users', t('users')]], tab => { s.role = 0; s.asked = k.s.find = ''; return go(k, tab) }),
      { roles, users }[k.s.tab](k)]
  })
}

export default (host, options) => accessPlugin({
  blocks: [{ id: 'all', path: '/access', title: '权限', label: () => words(host)('page.title'), component: createPage(host, options), fits: ['page'], perm: 'access:read' }] // i18n: 旧版框架只认 title
})
