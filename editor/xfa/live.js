// Completarea unui formular ANAF: pdf.js îl desenează (ca la previzualizare), motorul lui (bin/xfa_live.js, prin
// /api/xfa) rulează scripturile. Pagina trimite ce face omul (a ales, a scris, a apăsat) și pune înapoi ce s-a schimbat;
// redesenează doar când s-a schimbat așezarea (un rând adăugat, o secțiune ascunsă).
import * as pdfjsLib from './pdf.min.mjs'
import { setLang, tr } from '../i18n.js'

pdfjsLib.GlobalWorkerOptions.workerSrc = './pdf.worker.mjs'
const Q = new URLSearchParams(location.search)
const TOKEN = Q.get('t') || ''
setLang(Q.get('lang'))
const $ = s => document.querySelector(s)
const host = $('#pages')
const SHARP = 4 // ca în xfa.html: desenat de 4 ori mai mare, liniile de 0,5pt nu se rotunjesc
const SCALE = (96 / 72) * 1.15 // 100% = cât 100% în Adobe, ca în editor
const PRESS = ['button', 'checkButton', 'signature'] // câmpuri care se apasă, nu se scriu
const api = (p, q = {}) => `/api/xfa/${p}?` + new URLSearchParams({ t: TOKEN, ...q })

let id = '', version = 0, shown = 0, fields = {}, types = {}, zoom = 1, pdf = null, dirty = false, attached = []
let editor = null, focusNext = null, pressed = null, reveal = null
const families = new Set()

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v)
    else if (v != null && v !== false) e.setAttribute(k, v === true ? '' : v)
  }
  e.append(...kids.filter(k => k != null))
  return e
}
function toast(text, err, link) {
  const t = el('div', { class: 'toast' + (err ? ' err' : ''), role: 'status' }, tr(text), link ? el('a', { href: link, target: '_blank', rel: 'noopener' }, ' ' + link) : null)
  $('#toasts').append(t)
  setTimeout(() => t.remove(), link ? 12000 : 5000)
}

// ---------- cererile, una după alta ----------
let queue = Promise.resolve(), waiting = 0
function later(fn) {
  waiting++
  return (queue = queue.then(fn).catch(e => toast(e.message, true)).finally(() => { waiting-- }))
}
async function busy(fn) {
  const timer = setTimeout(() => { $('#busy').hidden = false }, 300)
  try { return await fn() } finally { clearTimeout(timer); $('#busy').hidden = true }
}
const call = body => busy(async () => {
  const r = await fetch('/api/xfa?t=' + encodeURIComponent(TOKEN), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const j = await r.json().catch(() => ({ ok: false, error: r.statusText }))
  if (!j.ok) throw new Error(j.error || r.statusText)
  return j
})
async function send(body) {
  let r = await call({ id, ...body })
  if (r.id) id = r.id
  while (r.ask) r = await call({ op: 'answer', id, value: await question(r.ask) })
  return r
}
const event = (type, path, value) => later(async () => apply(await send({ op: 'event', type, path, value })))

async function apply(r) {
  if (r.error) toast('Formularul a dat o eroare la această acțiune.', true)
  dirty = r.dirty ?? dirty
  if (r.view) ({ fields, types } = r.view)
  if (r.version) version = r.version
  if (r.focus) focusNext = r.focus
  if (r.attachments) attached = r.attachments
  if (version !== shown) await draw()
  for (const [path, f] of Object.entries(r.touched || {})) {
    fields[path] = f
    for (const e of at(path)) paint(e, f)
  }
  for (const a of r.actions || []) {
    if (a.type === 'url' && /^https?:/i.test(a.url)) toast('Formularul trimite la:', false, a.url)
    else if (a.type === 'export') toast('XML-ul e atașat la formular; îl găsești în copia salvată.')
    else if (a.type === 'print') toast('Salvează formularul, apoi printează-l din editor.')
  }
  if (focusNext) {
    const p = focusNext
    focusNext = null
    await go(p)
  }
}
const at = path => [...host.querySelectorAll(`[data-fx-path="${CSS.escape(path)}"]`)]

// ---------- desenarea ----------
async function adobeFonts() {
  try {
    for (const f of await (await fetch(api('fonts.json'))).json()) {
      const face = new FontFace(`Fx ${f.family}`, `url("${api('font', { f: f.file })}")`, { weight: f.weight, style: f.style })
      document.fonts.add(await face.load())
      families.add(f.family)
    }
  } catch {}
}
let watcher = null
const draw = () => busy(async () => {
  const v = version
  const doc = await pdfjsLib.getDocument({ url: api('doc.pdf', { id, v }), enableXfa: true, standardFontDataUrl: './standard_fonts/' }).promise
  if (!(await doc.allXfaHtml)) throw new Error(tr('Formularul nu a putut fi desenat'))
  const size = (await doc.getPage(1)).getViewport({ scale: SCALE })
  const scroll = host.scrollTop
  const sheets = Array.from({ length: doc.numPages }, (_x, i) =>
    el('div', { class: 'sheet', 'data-n': i + 1, style: `width:${size.width}px;height:${size.height}px` }))
  const render = async sheet => {
    if (sheet.firstChild) return
    const n = +sheet.dataset.n, layer = el('div')
    sheet.append(layer)
    const page = await doc.getPage(n)
    const vp = page.getViewport({ scale: SCALE }).clone({ dontFlip: true })
    sheet.style.width = vp.width + 'px'
    sheet.style.height = vp.height + 'px'
    const xfaHtml = await page.getXfa()
    if (!xfaHtml) return
    pdfjsLib.XfaLayer.render({ viewport: vp, div: layer, xfaHtml, intent: 'print', annotationStorage: doc.annotationStorage, linkService: { addLinkAttributes() {} } })
    layer.firstElementChild.style.zoom = SHARP
    layer.style.transform = `matrix(${vp.scale / SHARP},0,0,${vp.scale / SHARP},0,0)`
    ready(layer, n, doc.numPages)
  }
  // paginile din jurul locului unde e omul, acum; restul, când ajunge la ele (un D112 are și 260 de pagini)
  const here = Math.floor(scroll / zoom / (size.height + 14))
  await Promise.all(sheets.slice(Math.max(0, here - 1), here + 3).map(render))
  watcher?.disconnect()
  watcher = new IntersectionObserver(list => list.forEach(x => x.isIntersecting && render(x.target)), { root: host, rootMargin: '1500px 0px' })
  closeEditor()
  host.replaceChildren(...sheets)
  sheets.forEach(s => watcher.observe(s))
  host.scrollTop = scroll
  // pagina pe care e un câmp încă nedesenat (formularul duce omul la el cu setFocus)
  reveal = async path => {
    for (const s of sheets) {
      if (s.firstChild) continue
      if (JSON.stringify(await (await doc.getPage(+s.dataset.n)).getXfa()).includes(`"${path}"`)) return render(s)
    }
  }
  pdf?.destroy()
  pdf = doc
  shown = v
})
function ready(layer, n, total) {
  if (families.size) {
    for (const e of layer.querySelectorAll('[style*="PdfJS-XFA"]')) {
      e.style.fontFamily = e.style.fontFamily.replace(/"([^"]+)-PdfJS-XFA"/g, (m, name) => families.has(name) ? `"Fx ${name}", ${m}` : m)
    }
  }
  for (const e of layer.querySelectorAll('[required]')) e.removeAttribute('required')
  for (const e of layer.querySelectorAll('input, textarea, select, a, button')) e.tabIndex = -1
  for (const e of layer.querySelectorAll('[data-fx-layout]')) {
    e.dataset.page = (e.dataset.fxLayout === 'count' ? total : n) + (parseInt(e.dataset.fxOffset, 10) || 0)
    write(e, e.dataset.page)
  }
  for (const e of layer.querySelectorAll('[data-fx-path]')) {
    const f = fields[e.dataset.fxPath]
    if (f) paint(e, f)
  }
}
function write(e, text) {
  const comb = e.querySelector('.fxComb')
  if (comb) {
    const cells = [...comb.children], chars = [...text].slice(0, cells.length)
    const shift = comb.style.textAlign === 'right' ? cells.length - chars.length : 0
    cells.forEach((c, i) => { c.textContent = chars[i - shift] ?? '' })
    return
  }
  const box = e.querySelector('.xfaTextfield, .xfaSelect')
  if (!box || box.classList.contains('fxSignature')) return
  if ('value' in box) box.value = text
  else if (box.classList.contains('fxMultiline')) box.firstElementChild.textContent = text
  else box.textContent = text
}
// culoarea pusă de un script; albul înseamnă „ca la început”
const rgb = s => { const m = /^\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*$/.exec(s || ''); return m && m.slice(1).some(x => x !== '255') ? `rgb(${m[1]},${m[2]},${m[3]})` : '' }
function paint(e, [tid, value, text, access, required, , styles]) {
  const t = types[tid], open = access === 'open'
  const box = e.querySelector('.fxCheck, .xfaTextfield, .xfaSelect, .xfaButton') || e
  if (t.ui === 'checkButton') {
    const c = e.querySelector('.fxCheck')
    if (c) { c.style.backgroundSize = value ? '100% 100%' : '0 0'; c.setAttribute('aria-checked', value ? 'true' : 'false') }
  } else if (!PRESS.includes(t.ui) && t.ui !== 'imageEdit' && e.dataset.page == null) write(e, text)
  e.classList.toggle('xfaReadOnly', !open)
  e.classList.remove('xfaDisabled', 'xfaNonInteractive')
  box.classList.toggle('fxRequired', !!required && t.ui !== 'button')
  let back = '', ink = ''
  for (const [k, v] of Object.entries(styles || {})) {
    if (/^font/.test(k)) ink = rgb(v) || ink
    else if (/fill\.color\.value$|^fillColor$/.test(k)) back = rgb(v)
  }
  if (t.ui !== 'button') box.style.setProperty('background-color', back, back ? 'important' : '')
  if (ink) box.style.color = ink
  if (t.ui === 'signature') {      // caseta de semnătură: stegulețul roșu, ca în Adobe
    const place = e.querySelector('.fxSignature') || e
    place.classList.add('fxSign')
    if (!place.querySelector('.fxTag')) place.append(el('span', { class: 'fxTag' }, tr('Semnează')))
    e.title = tr('Semnează electronic aici')
  }
  const can = t.ui === 'signature' || open && t.ui !== 'imageEdit' // formularul validat e blocat, dar se semnează
  if (can) e.tabIndex = 0
  else e.removeAttribute('tabindex')
  e.classList.toggle('fxClick', can && (PRESS.includes(t.ui) || t.ui === 'choiceList'))
  if (t.tip && !e.title) e.title = t.tip
}

// ---------- editarea unui câmp ----------
const fieldAt = e => e.target.closest?.('[data-fx-path][tabindex]')
const typeOf = e => types[fields[e.dataset.fxPath]?.[0]]
host.addEventListener('pointerdown', e => {
  if (e.target === editor?.input) return
  const f = fieldAt(e)
  pressed = f && f.dataset.fxPath
  if (!f || e.button) return
  e.preventDefault()
  if (PRESS.includes(typeOf(f).ui)) { closeEditor(true); f.focus({ preventScroll: true }) } else begin(f, true)
})
// la ridicarea degetului, după cale: între timp formularul se poate redesena și elementul apăsat nu mai e același
host.addEventListener('pointerup', e => {
  const f = fieldAt(e)
  if (f && f.dataset.fxPath === pressed) act(f)
  pressed = null
})
host.addEventListener('focusin', e => {
  const f = e.target
  if (!pressed && f.matches('[data-fx-path][tabindex]') && !PRESS.includes(typeOf(f).ui)) begin(f)
})
host.addEventListener('keydown', e => {
  if (e.key === 'Tab') return tab(e)
  if (e.target.matches('[data-fx-path]') && (e.key === ' ' || e.key === 'Enter')) { e.preventDefault(); act(e.target) }
})
function act(f) {
  const t = typeOf(f), path = f.dataset.fxPath
  if (t.ui === 'button') event('click', path)
  else if (t.ui === 'checkButton') { if (!t.radio || !fields[path][1]) event('check', path, !fields[path][1]) }
  else if (t.ui === 'signature') sign(path)
}
// Semnătura se pune pe fișierul salvat: salvăm copia, iar editorul deschide semnarea pentru caseta apăsată.
function sign(path) {
  closeEditor(true)
  later(async () => {
    if (!attached.some(a => /\.xml$/i.test(a.name)) && await question({ kind: 'box', buttons: 1, title: tr('Declarația nu e validată'), msg: tr('Apasă întâi VALIDARE. Semnezi oricum?') }) !== 1) return
    await saveCopy(path)
  })
}
function tab(e) {
  const from = editor ? editor.field : e.target.closest('[data-fx-path]')
  const all = [...host.querySelectorAll('[data-fx-path][tabindex]')], next = from && all[all.indexOf(from) + (e.shiftKey ? -1 : 1)]
  if (!next) return
  e.preventDefault()
  closeEditor(true)
  later(() => go(next.dataset.fxPath))
}
async function go(path) {
  if (!at(path).length && reveal) await reveal(path)
  const e = at(path)[0]
  if (!e) return
  e.scrollIntoView({ block: 'nearest' })
  if (e.hasAttribute('tabindex')) e.focus({ preventScroll: true })
}
function begin(f, pointer) {
  const path = f.dataset.fxPath
  if (editor?.path === path) return
  closeEditor(true)
  const t = typeOf(f)
  // „enter” și „preOpen”: formularul își umple listele (localități, străzi) sau schimbă culoarea abia acum
  const before = t.on.filter(k => k === 'enter' || t.ui === 'choiceList')
  if (!before.length && !waiting) return openEditor(path, pointer)
  before.forEach(k => event(k, path))
  later(() => openEditor(path, pointer))
}
function openEditor(path, pointer) {
  const f = at(path)[0], box = f?.querySelector('.xfaTextfield, .xfaSelect')
  if (!box || !f.hasAttribute('tabindex')) return
  const t = typeOf(f), [, value, , , , changed] = fields[path], items = changed || t.items || []
  const sheet = f.closest('.sheet'), s = sheet.getBoundingClientRect(), b = box.getBoundingClientRect(), k = s.width / sheet.offsetWidth
  const look = getComputedStyle(box)
  let input
  if (t.ui === 'choiceList' && !(t.free && !items.length)) {
    input = el('select', {}, el('option', { value: '' }, ''), ...items.map(([label, v]) => el('option', { value: v }, label)))
    input.value = value
  } else if (t.ui === 'dateTimeEdit') {
    input = el('input', { type: 'date', max: '2999-12-31' })
    input.value = /^\d{4}-\d\d-\d\d/.test(value) ? value.slice(0, 10) : ''
  } else {
    input = el(t.multi ? 'textarea' : 'input', { maxlength: t.max || t.cells || null })
    input.value = t.num ? String(value).replace('.', ',') : value
  }
  input.className = 'editing'
  input.setAttribute('aria-label', f.title || path.split('.').pop())
  const high = Math.max(b.height / k, 18), size = Math.max(11, parseFloat(look.fontSize) * SCALE)
  Object.assign(input.style, { left: (b.left - s.left) / k + 'px', top: (b.top - s.top) / k - (high - b.height / k) / 2 + 'px',
    width: Math.max(b.width / k, t.ui === 'dateTimeEdit' ? 118 : 24) + 'px', height: high + 'px',
    font: `${look.fontStyle} ${look.fontWeight} ${size}px ${look.fontFamily}`, textAlign: t.multi ? 'left' : look.textAlign })
  sheet.append(input)
  const was = input.value
  editor = { path, input, field: f, type: t, was }
  input.addEventListener('blur', () => { if (editor?.input === input) closeEditor(true) })
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape') { input.value = was; closeEditor() } else if (e.key === 'Enter' && !t.multi) { e.preventDefault(); closeEditor(true) }
  })
  if (input.tagName === 'SELECT') input.addEventListener('change', () => closeEditor(true))
  input.focus({ preventScroll: true })
  input.select?.()
  if (pointer && input.tagName === 'SELECT') try { input.showPicker() } catch {}
}
function closeEditor(commit) {
  if (!editor) return
  const { path, input, type, was } = editor
  editor = null
  let v = input.value
  input.remove()
  if (!commit || v === was) return
  if (type.num && v.trim()) {
    v = v.replace(/[\s ]/g, '')
    if (v.includes(',')) v = v.replace(/\./g, '').replace(',', '.')
    else if (/^-?\d{1,3}(\.\d{3})+$/.test(v)) v = v.replace(/\./g, '')
    if (!/^-?(\d+\.?\d*|\.\d+)$/.test(v)) return toast('Aici merge doar un număr.', true)
    v = String(Number(v))
  }
  event(input.tagName === 'SELECT' ? 'choice' : 'set', path, v === '' ? null : v)
}

// ---------- ferestrele formularului ----------
function question(q) {
  return new Promise(done => {
    const d = el('dialog')
    const close = v => { d.close(); d.remove(); done(v) }
    const button = (text, v, main) => el('button', { class: main ? 'primary' : null, onclick: async () => close(typeof v === 'function' ? await v() : v) }, tr(text))
    const row = (...b) => el('div', { class: 'row' }, ...b)
    let cancel = null
    if (q.title) d.append(el('h3', {}, q.title))
    if (q.kind === 'box') {
      const ok = button('OK', 1, true), stop = button('Renunță', 2), no = button('Nu', 3), yes = button('Da', 4, true)
      cancel = { 0: 1, 2: 3 }[q.buttons] ?? 2
      d.append(el('p', {}, q.msg), row(...({ 1: [stop, ok], 2: [no, yes], 3: [stop, no, yes] }[q.buttons] || [ok])))
    } else if (q.kind === 'text') {
      const i = el('input', { value: q.value || '' })
      d.append(el('p', {}, q.msg), el('label', {}, i), row(button('Renunță', null), button('OK', () => i.value, true)))
    } else if (q.kind === 'menu') {
      const flat = (l, pad) => l.filter(x => x.label !== '-').flatMap(x => x.sub
        ? [el('div', { style: `padding:4px ${10 + pad}px` }, x.label), ...flat(x.sub, pad + 12)]
        : [el('button', { style: `padding-left:${10 + pad}px`, onclick: () => close(x.label) }, x.label)])
      d.append(el('menu', {}, ...flat(q.items, 0)), row(button('Renunță', null)))
    } else if (q.kind === 'file') {
      const i = el('input', { type: 'file' })
      const read = () => new Promise(ok => {
        const f = i.files[0], r = new FileReader()
        if (!f) return ok(null)
        r.onload = () => ok({ name: f.name, size: f.size, b64: String(r.result).split(',')[1] || '' })
        r.readAsDataURL(f)
      })
      d.append(el('h3', {}, tr('Alege fișierul de atașat')), el('label', {}, i), row(button('Renunță', null), button('Atașează', read, true)))
    } else if (q.kind === 'dialog') {
      const inputs = {}
      // OK fără nimic ales = Renunță
      const values = () => {
        const v = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value]))
        return Object.values(v).some(Boolean) ? v : null
      }
      for (const e of q.elements) {
        if (e.options) {
          const i = inputs[e.id] = el('select', { size: Math.min(14, Math.max(2, e.options.length)), ondblclick: () => close(values()) },
            ...e.options.map(o => el('option', { value: o.label, selected: o.on }, ' '.repeat(o.depth * 3) + o.label)))
          const find = e.options.length > 12 ? el('input', { placeholder: tr('Caută'), oninput: () => {
            const s = find.value.toLowerCase()
            for (const o of i.options) o.hidden = !o.text.toLowerCase().includes(s)
          } }) : null
          d.append(el('label', {}, e.name || '', find, i))
        } else if (e.type === 'edit_text') {
          inputs[e.id] = el(e.multiline ? 'textarea' : 'input')
          inputs[e.id].value = e.value ?? ''
          d.append(el('label', {}, e.name || '', inputs[e.id]))
        } else if (e.type === 'static_text' || e.type === 'title') d.append(el('p', {}, String(e.value ?? e.name)))
      }
      d.append(row(button('Renunță', null), button('OK', values, true)))
    } else return done(null)
    d.addEventListener('cancel', e => { e.preventDefault(); close(cancel) })
    document.body.append(d)
    d.showModal()
  })
}

// ---------- bara ----------
const say = (type, data) => parent.postMessage({ fxLive: type, ...data }, location.origin)
function setZoom(z) {
  closeEditor(true)
  zoom = Math.min(3, Math.max(0.5, z))
  host.style.setProperty('zoom', zoom)
  $('#pct').textContent = Math.round(zoom * 100) + '%'
}
$('#name').textContent = (Q.get('path') || '').split(/[\\/]/).pop()
$('#info').dataset.tip = tr('Scrii în câmpurile albastre și apeși butoanele formularului, ca în Adobe. Salvarea face o copie lângă original.')
$('#save').textContent = tr('Salvează')
$('#close').textContent = tr('Închide')
$('#zin').onclick = () => setZoom(zoom + 0.1)
$('#zout').onclick = () => setZoom(zoom - 0.1)
async function saveCopy(sign) {
  const r = await send({ op: 'save' })
  dirty = false
  call({ op: 'close', id }).catch(() => {})
  say('saved', { out: r.out, sign })
}
$('#save').onclick = () => {
  closeEditor(true)
  later(() => saveCopy())
}
$('#close').onclick = () => {
  closeEditor(true)
  later(async () => {
    if (dirty && await question({ kind: 'box', buttons: 1, title: tr('Închizi fără să salvezi?'), msg: tr('Ce ai completat se pierde.') }) !== 1) return
    if (id) call({ op: 'close', id }).catch(() => {})
    say('close')
  })
}
addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); $('#save').click() } })

later(async () => {
  const wait = el('p', { class: 'wait', role: 'status' }, tr('Se deschide formularul…'))
  host.append(wait)
  try {
    await adobeFonts()
    await apply(await send({ op: 'open', path: Q.get('path') }))
  } catch (e) {      // rămâne pe ecran: fără formular nu e nimic altceva de văzut
    wait.textContent = tr('Formularul nu se poate completa aici.') + ' ' + tr(e.message)
    $('#save').disabled = true
    throw e
  }
  document.title = `live-ok ${pdf?.numPages || 0}`
})
