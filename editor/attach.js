// Panoul „Atașamente” din stânga, ca în Adobe: lista fișierelor atașate PDF-ului și butoanele lor.
import { tr } from './i18n.js'

const SVG = {
  add: '<path d="m19.5 9.5-8.3 8.3a5.4 5.4 0 0 1-7.6-7.6l7.9-7.9a3.6 3.6 0 0 1 5.1 5.1l-7.9 7.9a1.8 1.8 0 0 1-2.6-2.6l7.3-7.3"/><path d="M19 15v6"/><path d="M16 18h6"/>',
  clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
  code: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="m10 12-2 2.5 2 2.5"/><path d="m14 12 2 2.5-2 2.5"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h8"/><path d="M8 17h5"/>',
}
const svg = name => {
  const t = document.createElement('template')
  t.innerHTML = `<svg class="i" viewBox="0 0 24 24">${SVG[name]}</svg>`
  return t.content.firstChild
}
const size = n => !n ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`
const SIGNED = 'PDF-ul e semnat: atașamentele nu se mai pot schimba'

let X, panel, rail, badge, list, input, box, buttons
let sel = null, hits = null, closed = false, busy = false, seq = 0
const all = () => X.S.doc?.attachments || []
const fail = err => X.toast(err.message, { err: true, ms: 8000 })
const run = (how, key = sel) => X.post('attachment', { path: X.path(), key, how })

export function init(ctx) {
  X = ctx
  const { h, icon } = ctx
  badge = h('span', { class: 'count', hidden: true })
  rail = h('button', { 'data-panel': 'attach', title: 'Atașamente' }, svg('clip'), badge)
  rail.addEventListener('click', () => panel.hidden ? show(true) : close())
  ctx.$('#rail [data-panel=tools]').before(rail)
  const b = (id, title, ic, fn) => h('button', { class: 'icon', type: 'button', 'data-act': id, title, onclick: fn }, ic)
  buttons = {
    open: b('open', 'Deschide', icon('open'), () => run('open').catch(fail)),
    save: b('save', 'Salvează atașamentul…', icon('save'), save),
    add: b('add', 'Adaugă un atașament', svg('add'), add),
    del: b('del', 'Șterge atașamentul (Delete)', svg('trash'), remove),
    folder: b('folder', 'Arată în folder', icon('folder'), () => run('folder').catch(fail)),
    find: b('find', 'Caută în atașamente', icon('search'), () => toggleSearch()),
  }
  input = h('input', { placeholder: 'Nume sau text din fișier', type: 'search' })
  box = h('div', { class: 'search', hidden: true }, icon('search'), input)
  let timer
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(find, 200) })
  list = h('div', { class: 'atl', role: 'listbox', tabindex: '0' })
  panel = h('aside', { class: 'dock', id: 'attach', hidden: true },
    h('div', { class: 'dh' }, h('h2', {}, 'Atașamente'), h('button', { class: 'icon', type: 'button', title: 'Închide', onclick: close }, icon('x'))),
    h('div', { class: 'atb', role: 'toolbar' }, buttons.open, buttons.save, buttons.add, buttons.del, buttons.folder, h('span', { class: 'grow' }), buttons.find), box, list)
  panel.addEventListener('keydown', keys)
  document.body.append(panel)
}

function keys(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (e.key === 'Escape') { e.stopPropagation(); return box.hidden ? close() : toggleSearch(false) }
  if (e.target === input) return
  const rows = shown(), i = rows.findIndex(a => a.key === sel)
  if (e.key === 'Delete') remove()
  else if (e.key === 'Enter' && sel && !e.target.closest('button')) run('open').catch(fail)
  else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    const next = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]
    if (next) { sel = next.key; draw() }
  } else return
  e.preventDefault()
  e.stopPropagation() // Delete e al atașamentului de aici, nu al elementului ales pe pagină
}

const shown = () => hits ? all().filter(a => hits.has(a.key)) : all()

function show(on) {
  if (panel.hidden === !on) return
  panel.hidden = !on
  rail.classList.toggle('on', on)
  document.body.classList.toggle('docked', on)
  X.layout()
}
function close() { closed = true; show(false) }
/** Panoul din dreapta s-a deschis pe o fereastră unde nu încap amândouă: acesta se dă la o parte și revine după. */
let aside = false
export function makeRoom(on) {
  if (on && !panel.hidden && innerWidth < 1600) { aside = true; show(false) }
  else if (!on && aside) { aside = false; if (all().length) show(true) }
}

/** După fiecare deschidere: lista documentului de acum. Panoul se deschide singur când PDF-ul are fișiere atașate. */
export function refresh() {
  sel = all()[0]?.key || null
  hits = null
  seq++
  input.value = ''
  box.hidden = true
  badge.hidden = !all().length
  badge.textContent = all().length
  if (!all().length && !panel.matches(':focus-within') && !closed) show(false)
  else if (all().length && !closed && innerWidth >= 1100) {
    if (innerWidth < 1600 && !X.$('#drawer').hidden) aside = true
    else show(true)
  }
  draw()
}

function draw() {
  const { h } = X
  const signed = X.S.doc?.signed, rows = shown()
  if (!rows.some(a => a.key === sel)) sel = null
  list.replaceChildren(...rows.map(a => {
    const row = h('div', { class: 'at' + (a.key === sel ? ' on' : ''), role: 'option', 'aria-selected': String(a.key === sel) },
      svg(/\.xml$/i.test(a.name) ? 'code' : 'file'), name(a),
      h('span', { class: 'meta' }, [a.page ? `${tr('pag.')} ${a.page}` : '', size(a.size)].filter(Boolean).join(' · ')),
      /\.xml$/i.test(a.name) ? h('button', { class: 'secondary', type: 'button', title: 'Verifică XML-ul atașat cu validatorul ANAF', onclick: () => X.openAnaf(X.path()) }, 'Validează') : null)
    row.addEventListener('click', e => { if (!e.target.closest('button')) { sel = a.key; draw(); list.focus() } })
    row.addEventListener('dblclick', e => { if (!e.target.closest('button')) { sel = a.key; run('open').catch(fail) } })
    return row
  }))
  if (!rows.length) list.append(h('div', { class: 'empty' }, hits ? 'Nimic găsit.' : 'Niciun fișier atașat.'))
  list.querySelector('.on')?.scrollIntoView({ block: 'nearest' })
  for (const k of ['open', 'save', 'folder', 'del']) buttons[k].disabled = !sel || busy
  buttons.add.disabled = busy || !X.S.doc || signed
  if (signed) buttons.del.disabled = true
  buttons.find.disabled = !all().length
  buttons.find.classList.toggle('on', !box.hidden)
  buttons.add.title = tr(signed ? SIGNED : 'Adaugă un atașament')
  buttons.del.title = tr(signed ? SIGNED : 'Șterge atașamentul (Delete)')
}
function name(a) { // numele fișierului rămâne cum e, nu trece prin traducere
  const n = X.h('span', { class: 'an' })
  n.textContent = a.name
  n.title = a.name
  return n
}

function toggleSearch(on = box.hidden) {
  box.hidden = !on
  if (!on) { input.value = ''; hits = null; seq++ }
  draw()
  on ? input.focus() : list.focus()
}
async function find() {
  const q = input.value.trim(), mine = ++seq
  if (!q) { hits = null; return draw() }
  try {
    const r = await X.post('attachsearch', { path: X.path(), q })
    if (mine === seq) { hits = new Set(r.keys); draw() }
  } catch (err) { fail(err) }
}

async function save() {
  try {
    const r = await run('save')
    if (!r.cancelled) X.toast(`Salvat: ${r.out.split(/[\\/]/).pop()}`)
  } catch (err) { fail(err) }
}
const blocked = () => X.changed().length && (X.toast('Ai modificări nesalvate pe pagini: apasă întâi Salvează, apoi schimbă atașamentele.', { err: true, ms: 7000 }), true)
async function change(body, done) {
  const source = X.path()
  busy = true
  draw()
  try {
    const r = await X.post('attachchange', { path: source, ...body })
    if (r.cancelled) return
    closed = false
    await X.openDoc(r.out, X.S.cur)
    show(true)
    X.toast(`${done} ${r.out.split(/[\\/]/).pop()}`, { action: { label: 'Anulează', fn: () => X.undo(r.out, source) } })
  } catch (err) { fail(err) } finally {
    busy = false
    draw()
  }
}
function add() { if (!blocked()) change({ pick: true }, 'Atașament adăugat:') }
function remove() {
  const a = all().find(x => x.key === sel)
  if (!a || busy || X.S.doc.signed || blocked()) return
  if (X.S.doc.xfa && /\.xml$/i.test(a.name) && !confirm(tr('Fără XML-ul ei, declarația nu se poate depune. Îl ștergi?'))) return
  change({ remove: [a.key] }, 'Atașament șters:')
}
