// Formularul XFA „viu” (declarațiile ANAF): ține formularul deschis și rulează scripturile LUI la fiecare acțiune a
// omului, ca Adobe Reader: initialize / calculate la deschidere, apoi enter, change, click, exit, cu recalcularea
// câmpurilor care depind de ce s-a schimbat. Pornit de bin/xfalive.py, un proces pe document.
//
// Vorbește pe linii JSON: citește o cerere de la stdin, scrie un răspuns la stdout. Când un script întreabă ceva
// (messageBox, alert, execDialog, popUpMenu), scrie {"ask": ...} și așteaptă pe loc linia cu răspunsul: așa scriptul
// primește răspunsul exact unde l-a cerut, ca în Adobe.
//
// Spre deosebire de xfa_emu.js (o singură rulare, fără evenimente), aici fiecare câmp și fiecare exemplar al unei
// secțiuni e un nod care trăiește, cu valoarea, vizibilitatea și listele lui.
"use strict";
const vm = require("vm");
const fs = require("fs");

// ---------- liniile ----------
let pending = Buffer.alloc(0);
function readLine() {
  for (;;) {
    const i = pending.indexOf(10);
    if (i >= 0) { const s = pending.subarray(0, i).toString("utf8"); pending = pending.subarray(i + 1); return s; }
    const chunk = Buffer.alloc(1 << 16);
    let n = 0;
    try { n = fs.readSync(0, chunk, 0, chunk.length, null); } catch (e) {
      if (e.code === "EAGAIN") { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10); continue; }
      if (e.code === "EOF") return null;
      throw e;
    }
    if (!n) return null;
    pending = Buffer.concat([pending, chunk.subarray(0, n)]);
  }
}
function send(o) {
  const b = Buffer.from(JSON.stringify(o) + "\n", "utf8");
  for (let at = 0; at < b.length;) {
    try { at += fs.writeSync(1, b, at); } catch (e) { if (e.code !== "EAGAIN") throw e; }
  }
}
let AUTO = null;       // la teste: răspunsurile date fără om ({type: răspuns})
let ASKED = [];        // ce a întrebat formularul la cererea de acum
function ask(q) {
  ASKED.push(q);
  if (AUTO) return q.kind in AUTO ? AUTO[q.kind] : q.kind === "box" ? (q.buttons >= 2 ? 4 : 1) : null;
  send({ ask: q });
  const line = readLine();
  if (line == null) process.exit(0);
  return JSON.parse(line).answer;
}

// ---------- șablonul ----------
const CONT = new Set(["subform", "field", "exclGroup", "subformSet", "area", "draw"]);
const kid = (x, k) => (x ? (x.c || []).find((c) => c.k === k) : undefined);
const textOf = (x) => (x ? (x.x || "") + (x.c || []).map((c) => textOf(c) + (c.t || "")).join("") : "");
const t0 = (ui) => ((ui.c || []).find((c) => c.k !== "picture" && c.k !== "extras") || {}).k || "";
// „date{DD.MM.YYYY}” sau „DD/MM/YYYY”: modelul unei date; altfel ""
const datePic = (p) => { const m = /^date(?:\.[a-z]+)?(?:\([^)]*\))?\{(.*)\}$/i.exec(p); const s = m ? m[1] : p; return /^[DMY./\-\s]+$/i.test(s) && /D/i.test(s) && /Y/i.test(s) ? s.toUpperCase() : ""; };
function dateOut(pic, iso) {                                      // 2026-08-31 -> 31.08.2026
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(iso || ""); if (!m) return iso;
  return pic.replace(/YYYY|YY|MM|M|DD|D/g, (k) => ({ YYYY: m[1], YY: m[1].slice(2), MM: m[2], M: String(+m[2]), DD: m[3], D: String(+m[3]) }[k]));
}
function dateIn(pic, s) {                                         // 31.08.2026 -> 2026-08-31; ce nu se potrivește rămâne
  const keys = []; const re = pic.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/YYYY|YY|MM|M|DD|D/g, (k) => { keys.push(k[0] + (k === "YY" ? "2" : "")); return k === "YYYY" ? "(\\d{4})" : k.length === 2 ? "(\\d\\d)" : "(\\d\\d?)"; });
  const m = new RegExp("^" + re + "$").exec(s || ""); if (!m) return s;
  const g = {}; keys.forEach((k, i) => { g[k] = m[i + 1]; }); const y = g.Y || (g.Y2 ? "20" + g.Y2 : ""); if (!y || !g.M || !g.D) return s;
  return `${y}-${g.M.padStart(2, "0")}-${g.D.padStart(2, "0")}`;
}
let TID = 0;
function tpl(x, parent) {
  const a = x.a || {};
  const t = { id: ++TID, k: x.k, n: a.name || "", a, parent, c: [], events: [], vars: {}, names: new Map() };
  const b = kid(x, "bind"), occ = kid(x, "occur"), ui = kid(x, "ui");
  t.none = !!b && (b.a || {}).match === "none";
  const oa = (occ && occ.a) || {};
  t.min = oa.min != null && oa.min !== "" ? +oa.min : 1;
  t.max = oa.max != null && oa.max !== "" ? +oa.max : Math.max(1, t.min);
  if (t.max === -1) t.max = Infinity;
  t.init = oa.initial != null && oa.initial !== "" ? +oa.initial : t.min;
  t.repeat = x.k === "subform" && t.max > 1;
  t.presence = a.presence || "visible";
  t.access = a.access || "open";
  const val = kid(x, "value"), cap = kid(x, "caption"), validate = kid(x, "validate");
  const pic = (e) => { const q = e && kid(e, "picture"); return q ? textOf(q).trim() : ""; };
  t.bindPic = datePic(pic(b)); t.pic = pic(kid(x, "format")); t.uiPic = pic(ui);
  const dec = val && kid(val, "decimal"); t.frac = dec && dec.a && dec.a.fracDigits != null ? +dec.a.fracDigits : null;
  const uiKid = ui && (ui.c || []).find((c) => c.k === t0(ui)); const comb = uiKid && kid(uiKid, "comb");
  t.cells = comb ? +((comb.a || {}).numberOfCells || 0) : 0; t.multi = !!(uiKid && (uiKid.a || {}).multiLine === "1");
  const as = kid(x, "assist"); t.tip = as ? textOf(kid(as, "toolTip")).trim() : "";
  t.maxChars = +((((val && val.c && val.c[0]) || {}).a || {}).maxChars || 0);
  t.def = val && val.c && val.c[0] ? textOf(val.c[0]).trim() : "";
  t.cap = cap ? textOf(kid(cap, "value")).trim() : "";
  t.mandatory = (validate && validate.a && validate.a.nullTest) || "disabled";
  t.ui = ui ? ((ui.c || []).find((c) => c.k !== "picture" && c.k !== "extras") || {}).k || "" : "";
  if (x.k === "field") {
    t.num = t.ui === "numericEdit";
    const lists = (x.c || []).filter((c) => c.k === "items");
    const vals = (i) => (i ? (i.c || []).map((c) => textOf(c)) : []);
    if (t.ui === "checkButton") {
      const v = vals(lists[0]);
      t.on = v[0] !== undefined ? v[0].trim() : "1";
      t.off = v[1] !== undefined ? v[1].trim() : "";
      t.onNum = !!lists[0] && lists[0].c && lists[0].c[0] && lists[0].c[0].k !== "text";
    } else if (lists.length) {
      const save = lists.find((l) => (l.a || {}).save === "1"), show = lists.find((l) => l !== save) || save;
      t.items = vals(show).map((s, i) => [s, vals(save || show)[i] ?? s]);
    }
    const ce = ui && kid(ui, "choiceList");
    t.commitOn = ce && ce.a && ce.a.commitOn;
    t.textEntry = !!(ce && ce.a && ce.a.textEntry === "1");
  }
  const script = (s) => ({ src: s.x || "", js: ((s.a || {}).contentType || "").includes("javascript") });
  for (const c of x.c || []) {
    if (c.k === "event") { const s = kid(c, "script"); if (s && (s.x || "").trim()) t.events.push({ on: (c.a || {}).activity || "click", ref: (c.a || {}).ref || "", ...script(s) }); }
    if (c.k === "calculate" || c.k === "validate") { const s = kid(c, "script"); if (s && (s.x || "").trim()) t[c.k === "calculate" ? "calc" : "valid"] = script(s); }
    if (c.k === "validate") { const m = kid(c, "message"); t.validMsg = m ? (m.c || []).filter((e) => (e.a || {}).name !== "nullTest").map(textOf).join("\n") : ""; }
    if (c.k === "variables") for (const s of c.c || []) { if (s.k === "script" && s.a && s.a.name) t.vars[s.a.name] = s.x || ""; else if (s.a && s.a.name) t.vars[s.a.name] = { text: textOf(s) }; }
    if (CONT.has(c.k)) t.c.push(tpl(c, t));
  }
  return t;
}
const clear = (t) => t.k === "area" || t.k === "subformSet" || !t.n;      // se trece prin ele la căutarea după nume
const noData = (t) => clear(t) || t.none || t.k === "draw";
// numele la care ajunge un nod, direct sau prin containerele fără nume (din șablon, ținut minte)
function reach(t, name) {
  let r = t.names.get(name);
  if (r === undefined) { r = t.c.some((c) => c.n === name || (clear(c) && reach(c, name))); t.names.set(name, r); }
  return r;
}

// ---------- nodurile formularului ----------
let ROOT = null, DATA = null;
let CHANGED = new Set(), TOUCHED = new Set(), LAYOUT = false, STRUCT = 0, TRACK = null;
let LOG = [], ACTIONS = [], FOCUS = null;
const CALCS = new Set();
let NEW = [];
const gd = (n, g) => ({ n, t: "", g, c: [] });
const weight = (d) => (d.t ? 1 : 0) + d.c.reduce((s, c) => s + weight(c), 0);

class Node {
  constructor(t, parent) {
    this.t = t; this.parent = parent; this.kids = []; this.d = null; this.v = "";
    this.presence = t.presence; this.access = t.access; this.mandatory = t.mandatory; this.over = {}; this.items = null; this.ext = {};
    this.px = null;
  }
}
function build(t, parent, scope, used, given) {
  const n = new Node(t, parent);
  NEW.push(n);
  if (t.k === "draw") { n.v = t.def; return n; }
  const group = t.k === "subform";
  if (!noData(t)) {
    let d = given;
    if (!d) {
      const list = scope.c.filter((x) => x.n === t.n && !used.has(x) && (group ? x.g || (!x.t && !x.c.length) : !x.g));
      d = list.reduce((b, x) => (b && weight(b) >= weight(x) ? b : x), null);
    }
    if (d) { used.add(d); if (group) d.g = true; } else { d = gd(t.n, group); if (!group) d.t = defOf(t); scope.c.push(d); used.add(d); }
    n.d = d;
    if (!group) { n.v = t.bindPic ? dateIn(t.bindPic, d.t) : cut(t, d.t); if (!t.bindPic && n.v !== d.t) d.t = n.v; }
    else { scope = d; used = new Set(); }
  } else if (t.k === "field" || t.k === "exclGroup") n.v = defOf(t);
  n.scope = scope; n.used = used;
  for (const c of t.c) {
    if (c.k !== "subform" && c.k !== "subformSet") { n.kids.push(build(c, n, scope, used)); continue; }
    if (!noData(c) && c.repeat) {
      const list = scope.c.filter((x) => x.n === c.n && !used.has(x) && x.g);      // un element gol, nemarcat ca grup, nu e un exemplar
      const want = Math.min(Math.max(list.length, c.init), c.max);
      for (let i = 0; i < want; i++) n.kids.push(build(c, n, scope, used, list[i]));
    } else for (let i = 0; i < (c.repeat ? c.init : Math.max(c.init, scopeHas(c, scope) ? 1 : 0)); i++) n.kids.push(build(c, n, scope, used));
  }
  if (t.calc) CALCS.add(n);
  return n;
}
const cut = (t, s) => (t.maxChars && s.length > t.maxChars ? s.slice(0, t.maxChars) : s);      // ca Adobe, și la valorile venite din SAGA
const scopeHas = (t, scope) => !noData(t) && scope.c.some((x) => x.n === t.n);
function defOf(t) {
  if (t.k !== "exclGroup") return t.def;
  const on = t.c.find((c) => c.k === "field" && c.def !== "" && c.def === c.on);
  return t.def || (on ? on.on : "");
}
const lparent = (n) => { let p = n.parent; while (p && clear(p.t)) p = p.parent; return p; };
function* flat(n, name) {
  for (const c of n.kids) { if (c.t.n === name) yield c; if (clear(c.t) && reach(c.t, name)) yield* flat(c, name); }
}
function find(n, name) {
  if (!reach(n.t, name)) return null;
  let draw = null;
  for (const c of flat(n, name)) { if (c.t.k !== "draw") return c; draw = draw || c; }
  return draw;
}
const same = (n) => { const p = lparent(n); return p ? [...flat(p, n.t.n)] : [n]; };
const indexOf = (n) => same(n).indexOf(n);
let PATHS = new Map(), PATHS_AT = -1;
function pathOf(n) {             // „form1[0].sub2[0].camp[0]”, socotite toate o dată după fiecare rând adăugat sau șters
  if (PATHS_AT !== STRUCT) {
    PATHS = new Map([[ROOT, `${ROOT.t.n}[0]`]]); PATHS_AT = STRUCT;
    const visit = (p, path, count) => {
      for (const c of p.kids) {
        if (clear(c.t)) { visit(c, path, count); continue; }
        const k = count.get(c.t.n) || 0; count.set(c.t.n, k + 1);
        const here = `${path}.${c.t.n}[${k}]`; PATHS.set(c, here); visit(c, here, new Map());
      }
    };
    visit(ROOT, `${ROOT.t.n}[0]`, new Map());
  }
  return PATHS.get(n) || "";
}
function walk(n, f) { f(n); for (const c of n.kids) walk(c, f); }
const radio = (n) => n.t.k === "field" && n.parent && n.parent.t.k === "exclGroup" && n.t.ui === "checkButton";

function getRaw(n) {
  if (TRACK) TRACK.add(radio(n) ? n.parent : n);
  const num = (s) => (s !== "" && !isNaN(Number(s)) ? Number(s) : s);
  if (radio(n)) {
    if (n.parent.v !== "" && String(n.parent.v) === n.t.on) return n.t.onNum ? num(n.t.on) : n.t.on;
    return n.t.off === "" ? null : n.t.onNum ? num(n.t.off) : n.t.off;
  }
  if (n.t.k === "subform") return null;
  const s = n.v;
  if (s === "" || s == null) return null;
  if (n.t.num || (n.t.ui === "checkButton" && n.t.onNum)) return num(s);
  if (n.t.k === "exclGroup" && n.t.c.some((c) => c.onNum)) return num(s);
  return s;
}
function setRaw(n, v) {
  if (radio(n)) {
    if (v != null && String(v) === n.t.on) setRaw(n.parent, n.t.on);
    else if (String(n.parent.v) === n.t.on) setRaw(n.parent, null);
    return;
  }
  if (n.t.k === "subform" || n.t.k === "area") return;
  if (v && typeof v === "object" && NODE in v) v = getRaw(v[NODE]);
  let s = v == null || (typeof v === "number" && isNaN(v)) ? "" : typeof v === "boolean" ? (v ? "1" : "0") : String(v);
  if (n.t.num && typeof v === "number" && !Number.isInteger(v)) s = String(+v.toFixed(8));
  s = cut(n.t, s);
  if (s === n.v) return;
  n.v = s;
  if (n.d) n.d.t = n.t.bindPic ? dateOut(n.t.bindPic, s) : s;
  CHANGED.add(n);
}

// ---------- ce văd scripturile ----------
const NODE = Symbol("node");
const listOf = (a) => ({ get length() { return a.length; }, item: (i) => (a[i] ? px(a[i]) : null), ...Object.fromEntries(a.map((x, i) => [i, px(x)])) });
const itemsOf = (n) => n.items || n.t.items || [];
function setPres(n, v) { v = String(v); if (n.presence !== v) { n.presence = v; LAYOUT = true; } }
function bag(n, path) {       // border.fill.color.value, font.fill.color.value, assist.toolTip.value …
  return new Proxy(function () {}, {
    get(_o, k) {
      if (k === Symbol.toPrimitive || k === "toString" || k === "valueOf") return () => n.over[path] ?? (path.startsWith("assist.toolTip") ? n.t.tip : "");
      if (typeof k === "symbol") return undefined;
      return bag(n, path + "." + k);
    },
    set(_o, k, v) { const p = path + "." + String(k); if (n.over[p] !== String(v)) { n.over[p] = String(v); TOUCHED.add(n); } return true; },
    apply: () => null,
  });
}
function valueBag(n) {
  const one = { get value() { return getRaw2(n); }, set value(v) { setText(n, v); }, toString: () => String(getRaw2(n) ?? "") };
  return new Proxy({}, {
    get: (_o, k) => (k === Symbol.toPrimitive || k === "toString" || k === "valueOf" ? () => getRaw2(n) ?? "" : k === "value" ? getRaw2(n) : one),
    set: (_o, k, v) => { setText(n, v); return true; },
  });
}
const getRaw2 = (n) => (n.t.k === "draw" ? n.v : getRaw(n));
function setText(n, v) { if (n.t.k === "draw") { if (n.v !== String(v)) { n.v = String(v); LAYOUT = true; } } else setRaw(n, v); }
function capBag(n) {
  const set = (v) => { if (n.over.caption !== String(v)) { n.over.caption = String(v); LAYOUT = true; } };
  const get = () => n.over.caption ?? n.t.cap;
  const one = { get value() { return get(); }, set value(v) { set(v); }, toString: get };
  const val = new Proxy({}, { get: (_o, k) => (typeof k === "symbol" || k === "toString" ? get : one), set: (_o, k, v) => { set(v); return true; } });
  return new Proxy({}, { get: (_o, k) => (k === "value" ? val : k === Symbol.toPrimitive ? get : bag(n, "captionStyle." + String(k))),
    set: (_o, k, v) => { if (k === "presence") { n.over.captionPresence = String(v); LAYOUT = true; } else set(v); return true; } });
}
function manager(p, t) {      // instanceManager: exemplarele șablonului t din containerul p
  const all = () => p.kids.filter((c) => c.t === t);
  const drop = (n) => {
    p.kids.splice(p.kids.indexOf(n), 1);
    if (n.d) { const i = p.scope.c.indexOf(n.d); if (i >= 0) p.scope.c.splice(i, 1); }
    walk(n, (x) => CALCS.delete(x));
    LAYOUT = true; STRUCT++;
  };
  const add = (at) => {
    const l = all();
    if (l.length >= t.max) return null;
    const before = NEW; NEW = [];
    const n = build(t, p, p.scope, p.used, noData(t) ? undefined : (() => { const d = gd(t.n, true); return d; })());
    const i = at < l.length ? p.kids.indexOf(l[at]) : l.length ? p.kids.indexOf(l[l.length - 1]) + 1 : (() => { const k = p.kids.findIndex((c) => t.parent.c.indexOf(c.t) > t.parent.c.indexOf(t)); return k < 0 ? p.kids.length : k; })();
    p.kids.splice(i, 0, n);
    if (n.d) { // ordinea datelor = ordinea exemplarelor
      const prev = l[Math.min(at, l.length) - 1];
      const j = prev && prev.d ? p.scope.c.indexOf(prev.d) + 1 : p.scope.c.length;
      p.scope.c.splice(j, 0, n.d);
    }
    const fresh = NEW; NEW = before;
    LAYOUT = true; STRUCT++;
    for (const x of fresh) { x.calcDeps = null; }
    for (const x of fresh) fire(x, "initialize");
    return px(n);
  };
  return {
    get count() { if (TRACK) TRACK.struct = true; return all().length; },
    get occur() { return { min: String(t.min), max: String(t.max === Infinity ? -1 : t.max) }; },
    get min() { return t.min; }, get max() { return t.max === Infinity ? -1 : t.max; },
    addInstance: () => add(Infinity), insertInstance: (i) => add(+i),
    removeInstance(i) { const l = all(); if (l[i] && l.length > t.min) drop(l[i]); },
    setInstances(k) { k = Math.min(Math.max(+k, t.min), t.max); while (all().length > k) drop(all().pop()); while (all().length < k) if (!add(Infinity)) break; },
    moveInstance(a, b) {
      const l = all(), n = l[a], m = l[b]; if (!n || !m || n === m) return;
      const mv = (arr, x, y) => { const j = arr.indexOf(y); arr.splice(arr.indexOf(x), 1); arr.splice(j, 0, x); };
      mv(p.kids, n, m); if (n.d && m.d) mv(p.scope.c, n.d, m.d); LAYOUT = true; STRUCT++;
    },
  };
}
function imNamed(n, name) {
  const direct = n.t.c.find((c) => c.n === name && c.k === "subform");
  if (direct) return manager(n, direct);
  for (const c of n.kids) if (clear(c.t)) { const r = imNamed(c, name); if (r) return r; }
  return null;
}
function display(n) {             // cum se vede valoarea: textul din listă, data după model, numărul cu separatorii românești
  const v = n.v; if (v === "" || v == null) return "";
  const it = itemsOf(n).find((i) => i[1] === v); if (it) return it[0];
  if (n.t.ui === "dateTimeEdit") return dateOut(datePic(n.t.pic) || n.t.bindPic || "YYYY-MM-DD", v);
  if (!n.t.num || isNaN(Number(v))) return v;
  const num = Number(v), group = (i) => i.replace(/\B(?=(\d{3})+(?!\d))/g, "."), neg = num < 0 ? "-" : "";
  const m = /^num(?:\.[a-z]+)?\{(.*)\}$/i.exec(n.t.pic), pic = (m ? m[1] : n.t.pic).replace(/[-+sS$ ]/g, "");
  if (pic && /^[zZ98,]*(\.[zZ98]*)?$/.test(pic)) {
    const [ip, fp = ""] = pic.split("."), fixed = (fp.match(/9/g) || []).length;
    let [i, f = ""] = Math.abs(num).toFixed(fp.length).split(".");
    while (f.length > fixed && f.endsWith("0")) f = f.slice(0, -1);
    const min = (ip.match(/9/g) || []).length; if (i === "0" && !min && f) i = "";
    i = i.padStart(min, "0"); return neg + (ip.includes(",") ? group(i) : i) + (f ? "," + f : "");
  }
  const s = n.t.frac != null && n.t.frac >= 0 ? Math.abs(num).toFixed(n.t.frac) : String(Math.abs(num));
  const [i, f = ""] = s.split("."), g = f.replace(/0+$/, ""); return neg + group(i) + (g ? "," + g : "");
}
const choose = (n, i) => { i = +i; const l = itemsOf(n); setRaw(n, i >= 0 && l[i] ? l[i][1] : null); };
function reset(n) { walk(n, (x) => { if (x.t.k === "field" || x.t.k === "exclGroup") { if (!radio(x)) setRaw(x, defOf(x.t)); } }); }
const PROPS = {
  name: (n) => n.t.n, className: (n) => (n.t.ui === "signature" ? "signature" : n.t.k), index: (n) => { if (TRACK) TRACK.struct = true; return indexOf(n); },
  instanceIndex: (n) => { if (TRACK) TRACK.struct = true; return n.parent ? n.parent.kids.filter((c) => c.t === n.t).indexOf(n) : 0; },
  parent: (n) => { const p = lparent(n); return p ? px(p) : null; },
  rawValue: getRaw2, presence: (n) => n.presence, access: (n) => n.access, mandatory: (n) => n.mandatory, relevant: (n) => n.t.a.relevant || "",
  value: valueBag, caption: capBag, all: (n) => { if (TRACK) TRACK.struct = true; return listOf(same(n)); },
  nodes: (n) => Object.assign(Object.create(null), { length: n.kids.length, item: (i) => (n.kids[i] ? px(n.kids[i]) : null), remove() {}, append() {}, insert() {} }),
  validate: (n) => ({ get nullTest() { return n.mandatory; }, set nullTest(v) { SETS.mandatory(n, v); }, message: bag(n, "message"), get scriptTest() { return "error"; } }),
  ui: (n) => ({ oneOfChild: Object.assign(Object.create({ get className() { return n.t.ui; } }), { border: bag(n, "border") }), [n.t.ui]: bag(n, "border") }),
  fillColor: (n) => n.over.fillColor ?? "", borderColor: (n) => n.over.borderColor ?? "", borderWidth: () => "", fontColor: (n) => n.over.fontColor ?? "", vAlign: () => "", hAlign: () => "", isNull: (n) => getRaw(n) == null, somExpression: (n) => "xfa[0].form[0]." + pathOf(n),
  formattedValue: (n) => { const v = getRaw(n); if (v == null) return ""; return n.t.ui === "dateTimeEdit" ? display(n) : (itemsOf(n).find((i) => i[1] === String(v)) || [String(v)])[0]; },
  editValue: (n) => PROPS.formattedValue(n),
  // câmpul nu are rânduri ale lui: ia managerul secțiunii în care stă (butoanele „Șterge” din D100, D112)
  instanceManager: (n) => { while (n.parent && n.t.k !== "subform") n = n.parent; return n.parent ? manager(n.parent, n.t) : null; },
  length: (n) => itemsOf(n).length,
  selectedIndex: (n) => { const v = getRaw(n); return v == null ? -1 : itemsOf(n).findIndex((i) => i[1] === String(v)); },
  errorText: () => "", isContainer: () => true,
};
PROPS.parentSubform = PROPS.parent; PROPS._ = PROPS.instanceManager;
const SETS = {
  rawValue: (n, v) => setText(n, v), presence: setPres,
  access: (n, v) => { if (n.access !== String(v)) { n.access = String(v); walk(n, (x) => TOUCHED.add(x)); } },
  mandatory: (n, v) => { v = v === true ? "error" : v === false ? "disabled" : String(v); if (n.mandatory !== v) { n.mandatory = v; TOUCHED.add(n); } },
  value: setText, formattedValue: (n, v) => setText(n, v), editValue: (n, v) => setText(n, v), selectedIndex: choose,
  ...Object.fromEntries(["fillColor", "borderColor", "borderWidth", "fontColor"].map((k) => [k, (n, v) => { if (n.over[k] !== String(v)) { n.over[k] = String(v); TOUCHED.add(n); } }])),
  caption: (n, v) => { n.over.caption = String(v); LAYOUT = true; },
};
const own = (n, f) => (...a) => { n.items = n.items || (n.t.items || []).map((i) => [...i]); TOUCHED.add(n); n.itemsChanged = true; return f(...a); };
const METHODS = {
  addItem: (n) => own(n, (l, v) => { n.items.push([String(l ?? ""), String(v ?? l ?? "")]); }),
  clearItems: (n) => own(n, () => { n.items = []; }), deleteItem: (n) => own(n, (i) => { n.items.splice(i, 1); }),
  setItems: (n) => own(n, (s) => { n.items = String(s).split(",").map((x) => [x.trim(), x.trim()]); }),
  getDisplayItem: (n) => (i) => (itemsOf(n)[i] || [null])[0], getSaveItem: (n) => (i) => (itemsOf(n)[i] || [null, null])[1],
  getItemState: (n) => (i) => PROPS.selectedIndex(n) === +i, setItemState: (n) => (i, on) => { if (on) choose(n, i); else if (PROPS.selectedIndex(n) === +i) setRaw(n, null); },
  boundItem: (n) => (l) => { const i = itemsOf(n).find((x) => x[0] === String(l)); return i ? i[1] : l == null || l === "" ? null : l; },
  execEvent: (n) => (e) => { fire(n, e); }, execInitialize: (n) => () => walk(n, (x) => fire(x, "initialize")),
  execCalculate: (n) => () => walk(n, (x) => { if (x.t.calc) calc(x); }), execValidate: () => () => true,
  resolveNode: (n) => (p) => { const r = resolve(n, p); return r.length ? px(r[0]) : null; }, resolveNodes: (n) => (p) => listOf(resolve(n, p)),
  setFocus: (n) => () => { FOCUS = pathOf(n); }, isPropertySpecified: () => () => false,
  getAttribute: (n) => (a) => n.t.a[a] ?? "", setAttribute: (n) => (v, a) => { if (SETS[a]) SETS[a](n, v); else n.ext[a] = v; },
  getElement: (n) => (e) => bag(n, e), toString: (n) => () => `[object ${n.t.k}]`, saveXML: () => () => "",
};
const BAGS = new Set(["border", "font", "para", "margin", "ui", "format", "validate", "assist", "fill", "edge", "desc", "extras", "occur", "keep", "items", "stroke"]);
const SOFT = new Set(["w", "h", "x", "y", "minH", "minW", "maxH", "maxW", "layout", "locale", "colSpan", "use", "id", "relevant"]);
let FC = false;               // în FormCalc un câmp folosit ca valoare e valoarea lui
// Tot ce e în formular, dat ca prima pagină: scripturile parcurg toate paginile (blochează câmpurile după VALIDARE)
function pageContent(page, kind) {
  const l = [];
  const visit = (n) => {
    if (n.presence === "hidden" || n.presence === "inactive") return;
    if (n !== ROOT && (!kind || n.t.k === kind)) l.push(n);
    n.kids.forEach(visit);
  };
  if (!+page) visit(ROOT);
  return { length: l.length, item: (i) => (l[i] ? px(l[i]) : null) };
}
function px(n) {
  if (n.px) return n.px;
  return (n.px = new Proxy(function () {}, {
    get(_o, k) {
      if (k === NODE) return n;
      if (k === Symbol.toPrimitive) return (hint) => { const v = getRaw2(n); return FC ? (v == null ? 0 : v) : hint === "number" ? Number(v) : `[object ${n.t.k}]`; };
      if (typeof k === "symbol") return undefined;
      const soft = BAGS.has(k) || SOFT.has(k) || ["value", "length", "nodes", "relevant", "validate", "ui", "caption"].includes(k);
      if (soft) { const c = find(n, k); if (c) return px(c); }
      if (k in PROPS) return PROPS[k](n);
      if (k in METHODS) return METHODS[k](n);
      const c = find(n, k);
      if (c) return px(c);
      if (k in n.ext) return n.ext[k];
      if (k[0] === "_") { const m = imNamed(n, k.slice(1)); if (m) return m; }
      if (k === "variables") return new Proxy({}, { get: (_x, v) => vars(n.t, v) });
      const v = vars(n.t, k); if (v !== undefined) return v;
      if (BAGS.has(k)) return bag(n, k);
      if (SOFT.has(k)) return n.over[k] ?? n.t.a[k] ?? "";
      return undefined;
    },
    set(_o, k, v) {
      if (k in SETS) SETS[k](n, v);
      else { const c = FC && typeof k === "string" ? find(n, k) : null; if (c) setText(c, v); else if (SOFT.has(k)) { n.over[k] = String(v); LAYOUT = true; } else n.ext[k] = v; }
      return true;
    },
    has: (_o, k) => k === NODE || (typeof k === "string" && (k in PROPS || k in METHODS || reach(n.t, k))),
    getPrototypeOf: () => Object.prototype,
  }));
}

// ---------- căile SOM din text ----------
function resolve(from, expr) {
  if (expr && typeof expr === "object" && NODE in expr) return [expr[NODE]];
  let s = String(expr ?? "").trim().replace(/\.all\.item\(\s*(\d+)\s*\)/g, "[$1]").replace(/\.all\b/g, "[*]");
  let cur = [from];
  s = s.replace(/^xfa(\[0\])?\.form(\[0\])?\.?/, () => { cur = [null]; return ""; });
  const parts = s.match(/[^.[\]]+(?:\[[^\]]*\])?|\[[^\]]*\]/g) || [];
  for (let i = 0; i < parts.length; i++) {
    const m = parts[i].match(/^([^[]+)(?:\[\s*(\*|[-+]?\d+)\s*\])?$/);
    if (!m) return [];
    const [, name, idx] = m, next = [];
    for (const c of cur) {
      if (i === 0 && (name === ROOT.t.n || name === "$form")) { next.push(ROOT); continue; }
      if (c == null) continue;
      if (name === "$" || name === "this") { next.push(c); continue; }
      if (name === "parent") { const p = lparent(c); if (p) next.push(p); continue; }
      let hits = [];
      for (let m2 = c; m2; m2 = i === 0 ? lparent(m2) : null) { if (reach(m2.t, name)) { hits = [...flat(m2, name)]; if (hits.length) break; } }
      if (idx === "*") next.push(...hits); else if (hits[+(idx || 0)]) next.push(hits[+(idx || 0)]);
    }
    cur = next;
  }
  return cur.filter(Boolean);
}

// ---------- mediul Adobe ----------
const STORE = new Map();
function put(n, text, path) { const s = String(text); STORE.set(n, { name: n, path: path || n, text: s, size: s.length }); }
const XEV = { change: "", newText: "", prevText: "", fullText: "", modifier: false, shift: false, commitKey: 0, selStart: 0, selEnd: 0, target: null, name: "" };
const box = (msg, title, icon, buttons) => ask({ kind: "box", msg: String(msg ?? ""), title: String(title ?? ""), icon: +icon || 0, buttons: +buttons || 0 }) || 1;
function resetList(node, list) {
  const l = list == null ? [ROOT] : (NODE in Object(list) ? [list] : Array.isArray(list) || (typeof list === "object") ? Object.values(list) : String(list).split(",")).filter((x) => x != null && x !== "")
    .flatMap((x) => resolve(node, x));
  for (const n of l) { reset(n); walk(n, (x) => { if (CALCS.has(x)) x.calcDeps = null; }); if (n.t.ui === "signature") ACTIONS.push({ type: "unsign" }); }
}
let CUR = null;                 // nodul al cărui script rulează
const ABORT = { abort: true };
function dialog(desc) {         // app.execDialog: ferestrele formularului (liste de ales: județ, țară, CAEN)
  const els = [];
  const collect = (e) => { if (!e) return; if (Array.isArray(e)) return e.forEach(collect); if (e.type && e.type !== "view" && e.type !== "cluster" && e.type !== "gap") els.push({ type: e.type, id: e.item_id, name: e.name || e.ok_name || "", multiline: !!e.multiline }); else if (e.type === "cluster" && e.name) els.push({ type: "title", name: e.name }); collect(e.elements); };
  collect(desc.description && desc.description.elements);
  let store = {};
  const dlg = { load: (o) => Object.assign(store, o), store: () => store, enable() {}, focus() {}, end: () => {}, insertEntryInList() {}, elements: {} };
  if (desc.initialize) desc.initialize(dlg);
  const opts = (o, d = 0) => Object.entries(o).flatMap(([k, v]) => [{ label: k, depth: d, on: typeof v === "number" && v > 0 }, ...(v && typeof v === "object" ? opts(v, d + 1) : [])]);
  for (const e of els) { const v = store[e.id]; if (v && typeof v === "object") e.options = opts(v); else if (v !== undefined) e.value = v; }
  const a = ask({ kind: "dialog", title: String((desc.description && desc.description.name) || ""), elements: els });
  if (!a) { if (!desc.cancel) throw ABORT; desc.cancel(dlg); return "cancel"; }      // Renunță: nu se schimbă nimic
  const mark = (o, label) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v && typeof v === "object" ? mark(v, label) : k === label ? 1 : -1]));
  for (const e of els) if (e.id in a) store[e.id] = e.options ? mark(store[e.id], a[e.id]) : a[e.id];
  for (const e of els) if (e.id in a && typeof desc[e.id] === "function") desc[e.id](dlg);      // Acrobat o cheamă la fiecare alegere din listă
  if (desc.commit) desc.commit(dlg);
  return "ok";
}
const pad = (x, k) => String(x).padStart(k, "0");
function printd(f, d) {
  if (!(d instanceof Date) && !(d && typeof d.getFullYear === "function")) return "";
  return String(f).replace(/yyyy|yy|mmmm|mmm|mm|m|dd|d|HH|H|hh|h|MM|M|ss|s/g, (t) => ({ yyyy: d.getFullYear(), yy: pad(d.getFullYear() % 100, 2), mm: pad(d.getMonth() + 1, 2), m: d.getMonth() + 1,
    dd: pad(d.getDate(), 2), d: d.getDate(), HH: pad(d.getHours(), 2), H: d.getHours(), hh: pad(d.getHours() % 12 || 12, 2), h: d.getHours() % 12 || 12, MM: pad(d.getMinutes(), 2), M: d.getMinutes(), ss: pad(d.getSeconds(), 2), s: d.getSeconds() }[t] ?? t));
}
function scand(f, s) {
  const keys = []; const re = String(f).replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/yyyy|yy|mm|m|dd|d|HH|MM|ss/g, (t) => { keys.push(t); return t === "yyyy" ? "(\\d{4})" : "(\\d{1,2})"; });
  const m = new RegExp("^" + re + "$").exec(String(s).trim()); if (!m) return null;
  const g = {}; keys.forEach((k, i) => { g[k[0] === "m" || k[0] === "y" || k[0] === "d" ? k[0] : k] = +m[i + 1]; });
  if (g.y < 100) g.y += g.y < 50 ? 2000 : 1900;
  const y = g.y ?? new Date().getFullYear(), mo = (g.m ?? 1) - 1, dd = g.d ?? 1;
  const r = vm.runInContext(`new Date(${y},${mo},${dd},${g.HH || 0},${g.MM || 0},${g.ss || 0})`, CTX);
  return r.getMonth() === mo && r.getDate() === dd ? r : null;
}
const doc = {
  createDataObject: (n, x) => put(n, x ?? ""), setDataObjectContents: (n, x) => { const o = STORE.get(n); put(n, x, o ? o.path : n); },
  getDataObjectContents: (n) => (STORE.has(n) ? STORE.get(n).text : null), removeDataObject: (n) => { STORE.delete(n); },
  getDataObject: (n) => { if (!STORE.has(n)) return null; const o = STORE.get(n); return { name: n, path: o.path, size: o.size }; },
  importDataObject: (n) => { const f = ask({ kind: "file", name: String(n) }); if (!f) return false; STORE.set(n, { name: n, path: f.name, text: null, b64: f.b64, size: f.size }); return true; },
  exportDataObject: (o) => ACTIONS.push({ type: "export", name: typeof o === "string" ? o : o && o.cName }),
  resetForm: (l) => resetList(CUR, l), get dataObjects() { return STORE.size ? [...STORE.values()].map((o) => ({ name: o.name, path: o.path, size: o.size })) : null; },
  viewState: {}, numPages: 1, pageNum: 0, zoom: 100, info: {}, path: "", calculate: true, getField: () => null, print: () => ACTIONS.push({ type: "print" }), xfa: null, disclosed: true,
};
const host = {
  messageBox: box, setFocus: (x) => { const n = resolve(CUR, x)[0]; if (n) FOCUS = pathOf(n); }, openList() {}, beep() {}, print: () => ACTIONS.push({ type: "print" }),
  resetData: (l) => resetList(CUR, l), gotoURL: (u) => ACTIONS.push({ type: "url", url: String(u) }), getFocus: () => null, response: (q, t, d) => ask({ kind: "text", msg: String(q ?? ""), title: String(t ?? ""), value: d == null ? "" : String(d) }),
  pageUp() {}, pageDown() {}, exportData() {}, importData() {}, documentCountInBatch: 0, documentInBatch: 0,
  numPages: 1, currentPage: 0, validationsEnabled: true, calculationsEnabled: true, name: "Acrobat", appType: "Exchange-Pro", variation: "Full", version: "11", language: "ro_RO", platform: "Win", title: "",
};
let RECALC = false;
const xfa = {
  host, event: XEV, form: null, datasets: new Proxy({}, { get: () => undefined }),
  layout: { relayout() { LAYOUT = true; }, pageContent: (page, kind) => pageContent(page, kind), pageCount: () => 1, absPageCount: () => 1, page: () => 1, absPage: () => 0, pageSpan: () => 1, sheet: () => 1, ready: true },
  resolveNode: (p) => { const r = resolve(CUR || ROOT, p); return r.length ? px(r[0]) : null; }, resolveNodes: (p) => listOf(resolve(CUR || ROOT, p)),
};
const app = {
  alert: (m, icon, type, title) => (m && typeof m === "object" && "cMsg" in m ? box(m.cMsg, m.cTitle, m.nIcon, m.nType) : box(m, title, icon, type)),
  popUpMenu: (...a) => { const f = (x) => (Array.isArray(x) ? [{ label: String(x[0]), sub: x.slice(1).flatMap(f) }] : [{ label: String(x) }]); return ask({ kind: "menu", items: a.flatMap(f) }); },
  response: (q, t, d) => (q && typeof q === "object" ? ask({ kind: "text", msg: q.cQuestion || "", title: q.cTitle || "", value: q.cDefault || "" }) : ask({ kind: "text", msg: String(q ?? ""), title: String(t ?? ""), value: d == null ? "" : String(d) })),
  execDialog: dialog, beep() {}, thermometer: { begin() {}, end() {}, value: 0, duration: 0, text: "", cancelled: false }, viewerVersion: 23, viewerType: "Exchange-Pro", viewerVariation: "Full", platform: "WIN", language: "RO",
  runtimeHighlight: true, runtimeHighlightColor: [], launchURL: (u) => ACTIONS.push({ type: "url", url: String(u) }), setTimeOut: () => 0, clearTimeOut() {}, setInterval: () => 0, clearInterval() {}, execMenuItem() {}, activeDocs: [], doc,
};
const getUrl = (u) => ask({ kind: "get", url: String(u) }) || "";
const CTX = {
  xfa, app, event: { target: doc, value: "", change: "", name: "" }, util: { printd, scand, stringFromStream: (s) => s, streamFromString: (s) => s, printf: (f, ...a) => String(f).replace(/%[,0-9.]*[dsfx]/g, () => String(a.shift() ?? "")), printx: (_f, s) => s },
  console: { println: (m) => LOG.push(String(m)), log: (m) => LOG.push(String(m)), show() {}, hide() {}, clear() {} }, color: { red: ["RGB", 1, 0, 0], black: ["G", 0], white: ["G", 1], transparent: ["T"], blue: ["RGB", 0, 0, 1], green: ["RGB", 0, 1, 0], yellow: ["RGB", 1, 1, 0] },
  __fc: {
    Sum: (...a) => a.flat().reduce((s, x) => s + (Number(val(x)) || 0), 0), Concat: (...a) => a.map((x) => val(x) ?? "").join(""), Get: getUrl,
    At: (s, f) => String(val(s) ?? "").indexOf(String(f)) + 1, Substr: (s, i, n) => String(val(s) ?? "").substr(i - 1, n), Len: (s) => String(val(s) ?? "").length,
    Abs: (x) => Math.abs(Number(val(x)) || 0), Round: (x, d) => +(Number(val(x)) || 0).toFixed(d || 0), Upper: (s) => String(val(s) ?? "").toUpperCase(), Lower: (s) => String(val(s) ?? "").toLowerCase(),
    Exists: (x) => (x ? 1 : 0), HasValue: (x) => (val(x) == null || val(x) === "" ? 0 : 1), Str: (x) => String(val(x) ?? ""), all: (p) => resolve(CUR, p),
    set: (name, v) => { const n = name === "$" || name === "this" ? CUR : resolve(CUR, name.replace(/\.(raw)?[vV]alue$/, ""))[0]; v = val(v); if (n) return setText(n, v);
      for (let m = CUR; m; m = lparent(m)) { const o = vars(m.t, name.replace(/\.(raw)?[vV]alue$/, "")); if (o !== undefined) { o.value = v == null ? "" : String(v); return; } } },
  },
};
const val = (x) => (x instanceof Node ? getRaw2(x) : x && typeof x === "object" | typeof x === "function" && NODE in x ? getRaw2(x[NODE]) : x);
CTX.event.target = doc;
vm.createContext(CTX);

// ---------- scripturile ----------
const GLOBALS = new Set(["xfa", "app", "event", "util", "console", "color", "Math", "Number", "String", "Array", "Date", "Object", "RegExp", "JSON", "Boolean", "Error", "parseInt", "parseFloat", "isNaN", "isFinite", "encodeURI", "decodeURI", "encodeURIComponent", "decodeURIComponent", "escape", "unescape", "eval", "undefined", "NaN", "Infinity", "arguments", "this", "__fc", "__src"]);
function scope(n) {
  if (n.sc) return n.sc;
  const look = (k) => {
    for (let m = n; m; m = lparent(m)) {
      if (reach(m.t, k)) { const c = find(m, k); if (c) return [px(c), m]; }
      if (k[0] === "_" && k.length > 1 && reach(m.t, k.slice(1))) { const i = imNamed(m, k.slice(1)); if (i) return [i]; }
      const v = vars(m.t, k); if (v !== undefined) return [v];
      if (m === ROOT && k === ROOT.t.n) return [px(ROOT)];
    }
    if (k === "variables") return [new Proxy({}, { get: (_x, v) => { for (let m = n; m; m = lparent(m)) { const o = vars(m.t, v); if (o !== undefined) return o; } } })];
    if (k in PROPS && k !== "name" && k !== "length" && k !== "_") return [PROPS[k](n)];
    if (k in METHODS && k !== "toString") return [METHODS[k](n)];
    return null;
  };
  return (n.sc = new Proxy({}, {
    has: (_o, k) => typeof k === "string" && !GLOBALS.has(k) && !!look(k),
    get: (_o, k) => { if (typeof k === "symbol") return undefined; const r = look(k); return r ? r[0] : undefined; },
    set: (_o, k, v) => { if (k in SETS) { SETS[k](n, v); return true; } const r = look(k); if (r && r[1]) setText(r[0][NODE], v); else CTX[k] = v; return true; },
  }));
}
const VARS = new Map();          // obiectele de scripturi ale unui subform (generareXML, Functii, validari …)
function vars(t, k) {
  if (!Object.prototype.hasOwnProperty.call(t.vars, k)) return undefined;
  const key = t.id + "|" + k;
  if (VARS.has(key)) return VARS.get(key);
  const src = t.vars[k];
  if (typeof src !== "string") { const o = { value: src.text, get rawValue() { return this.value; }, set rawValue(v) { this.value = v; }, toString() { return String(this.value); } }; VARS.set(key, o); return o; }
  const holder = {}; VARS.set(key, holder);
  const bare = src.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
  const fns = [...new Set([...bare.matchAll(/^[ \t]*function\s+(\w+)/gm)].map((m) => m[1]))];
  const vs = [...new Set([...bare.matchAll(/^var\s+(\w+)/gm)].map((m) => m[1]))].filter((v) => !fns.includes(v));
  const code = `(function(__s,__h){with(__s){(function(){\n${src}\n;${fns.map((f) => `try{__h.${f}=${f}}catch(e){}`).join(";")};${vs.map((v) => `Object.defineProperty(__h,"${v}",{get:function(){return ${v}},set:function(x){${v}=x},enumerable:true})`).join(";")}}).call(__h)}})`;
  let owner = null; walk(ROOT || CUR, (n) => { if (!owner && n.t === t) owner = n; });
  try { vm.runInContext(code, CTX, { filename: k })(scope(owner || ROOT), holder); } catch (e) { LOG.push(`script ${k}: ${e && e.message}`); }
  return holder;
}
function formcalc(src) {
  let s = src.split(/\r?\n/).map((l) => l.replace(/(^|\s)(\/\/|;).*$/, "$1")).join("\n");
  const str = []; s = s.replace(/"(?:[^"]|"")*"/g, (m) => `\u0001${str.push(m) - 1}\u0002`);
  s = s.replace(/<>/g, "!=").replace(/\bne\b/gi, "!=").replace(/\beq\b/gi, "==").replace(/\band\b/gi, "&&").replace(/\bor\b/gi, "||").replace(/\bnot\b/gi, "!")
    .replace(/[\w.$]+(?:\[\*\][\w.]*)+/g, (m) => `__fc.all("${m}")`)
    .replace(/\b(sum|concat|get|at|substr|len|abs|round|upper|lower|exists|hasvalue|str)\s*\(/gi, (m, f) => `__fc.${{ hasvalue: "HasValue" }[f.toLowerCase()] || f[0].toUpperCase() + f.slice(1).toLowerCase()}(`)
    .replace(/\bthen\b/gi, "){").replace(/\belseif\b/gi, "}else if(").replace(/\bendif\b/gi, "}").replace(/(^|[^\w}])else\b(?!\s*if)/gi, "$1}else{").replace(/(^|[^\w])if\b(?!\()/gi, "$1if(").replace(/(^|\s)if\(\s*\(/g, "$1if((")
    .replace(/(^|[^\w])if \(/g, "$1if((").replace(/\$(?=\.|\s*[-+*/)])/g, "this");
  s = s.split("\n").map((l) => { const m = l.match(/^(\s*)(\$|[A-Za-z_][\w.]*)\s*=(?!=)\s*(.+?)[\s;]*$/); return m && m[2] !== "var" && !/selectedIndex$/.test(m[2]) && !LOCALS(s).has(m[2]) ? `${m[1]}__fc.set("${m[2]}",${m[3]});` : l; }).join("\n");
  s = s.replace(/(\w+)\.value\b/g, "$1.rawValue");
  return s.replace(/\u0001(\d+)\u0002/g, (_m, i) => str[i]);
}
const LOCALS = (s) => new Set([...s.matchAll(/\bvar\s+(\w+)/g)].map((m) => m[1]));
const COMPILED = new Map();
function run(n, sc, where, want) {
  const key = sc;
  let f = COMPILED.get(key);
  if (!f) {
    let src = sc.src.replace(/<\?templateDesigner[^>]*\?>/g, "");
    if (!sc.js) src = formcalc(src);
    const code = want ? `(function(__s,__src){with(__s){return (function(){return eval(__src)}).call(__s["this"])}})` : `(function(__s,__t){with(__s){return (function(){\n${src}\n}).call(__t)}})`;
    try { f = want ? (s, t) => vm.runInContext(`(function(__s,__src,__t){with(__s){return (function(){return eval(__src)}).call(__t)}})`, CTX)(s, src, t) : vm.runInContext(code, CTX, { filename: where }); } catch (e) { LOG.push(`${where}: ${e.message}`); f = () => undefined; }
    COMPILED.set(key, f);
  }
  const was = CUR, fc = FC; CUR = n; FC = !sc.js;
  try { return f(scope(n), px(n)); } catch (e) { if (e !== ABORT) LOG.push(`${where}: ${e && e.stack ? String(e.stack).split("\n").slice(0, 5).join(" | ") : e}`); } finally { CUR = was; FC = fc; }
}
let DEPTH = 0;
function fire(n, on, ref = "") {
  if (DEPTH > 20) return;
  DEPTH++;
  try { for (const e of n.t.events) if (e.on === on && (ref ? e.ref === ref : !e.ref || e.ref === "$")) { XEV.target = px(n); XEV.name = on; run(n, e, `${n.t.n || n.t.k}::${on}`); } } finally { DEPTH--; }
}
function calc(n) {
  const was = TRACK; TRACK = new Set();
  const old = n.v;
  try {
    run(n, n.t.calc, `${n.t.n}::calculate`);
    if (/NaN/.test(String(n.v ?? "")) && old != null && old !== "" && !/NaN/.test(String(old))) { setRaw(n, old); LOG.push(`${n.t.n}::calculate: NaN, rămâne ${old}`); }
  } finally { n.calcDeps = TRACK; n.calcStruct = STRUCT; TRACK = was; }
}
function settle(all) {           // recalculează ce depinde de valorile schimbate, până nu se mai schimbă nimic
  let dirty = new Set(CHANGED);
  if (all) for (const n of CALCS) n.calcDeps = null;
  for (let round = 0; round < 25; round++) {
    const todo = [...CALCS].filter((n) => !n.calcDeps || (n.calcDeps.struct && n.calcStruct !== STRUCT) || [...n.calcDeps].some((d) => dirty.has(d)));
    if (!todo.length) return;
    const before = CHANGED; CHANGED = new Set();
    for (const n of todo) if (CALCS.has(n)) calc(n);
    dirty = CHANGED; for (const c of CHANGED) before.add(c); CHANGED = before;
  }
}
function validate(n) {
  if (!n.t.valid || getRaw(n) == null) return;
  if (run(n, n.t.valid, `${n.t.n}::validate`, true) === false && n.t.validMsg) box(n.t.validMsg, "", 1, 0);
}

// ---------- cererile ----------
xfa.form = new Proxy({}, { get: (_o, k) => (k === "recalculate" ? () => settle(true) : k === "execCalculate" ? () => settle(true) : k === "execValidate" ? () => true : k === "execInitialize" ? () => {} : k === "resolveNode" ? xfa.resolveNode : k === "remerge" ? () => {} : ROOT && k === ROOT.t.n ? px(ROOT) : undefined) });
function open(q) {
  AUTO = q.auto || null;
  const t = tpl(q.tree, null);
  DATA = q.data || gd(t.n, true);
  for (const o of q.attachments || []) STORE.set(o.name, { name: o.name, path: o.name, text: o.text ?? null, b64: o.b64, size: o.size || 0 });
  NEW = [];
  const holder = { c: [DATA] };
  ROOT = build(t, null, holder, new Set(), t.none ? undefined : DATA);
  if (t.none) { ROOT.scope = DATA; }
  CTX[t.n] = px(ROOT);
  const made = NEW; NEW = [];
  CHANGED = new Set();
  for (const n of made) fire(n, "initialize");
  settle(false);
  for (const ref of ["$form", "$layout"]) for (const n of made) fire(n, "ready", ref);
  for (const n of made) { fire(n, "docReady", "$host"); }
  settle(false);
  LAYOUT = true;
}
function byPath(p) { const r = resolve(null, p); return r[0] || null; }
function handle(q) {
  const n = q.path ? byPath(q.path) : null;
  if (q.path && !n) throw new Error("Câmpul nu mai există: " + q.path);
  const t = n && n.t;
  const label = (v) => { const i = itemsOf(n).find((x) => x[1] === String(v)); return i ? i[0] : String(v ?? ""); };
  if (q.type === "enter") fire(n, "enter");
  else if (q.type === "preOpen") fire(n, "preOpen");
  else if (q.type === "click") { fire(n, "mouseDown"); fire(n, "mouseUp"); fire(n, "click"); }
  else if (q.type === "check") {
    XEV.prevText = String(getRaw(n) ?? "");
    if (radio(n)) {
      setRaw(n, t.on); XEV.newText = XEV.change = t.on;
      fire(n, "change"); fire(n.parent, "change"); fire(n, "click"); fire(n.parent, "click"); settle(false); fire(n, "exit"); fire(n.parent, "exit");
    } else {
      setRaw(n, q.value ? t.on : t.off); XEV.newText = XEV.change = String(n.v);
      fire(n, "change"); fire(n, "click"); settle(false); fire(n, "exit");
    }
  } else if (q.type === "choice") {
    const old = getRaw(n);
    XEV.prevText = label(old); XEV.newText = XEV.change = XEV.fullText = q.value == null ? "" : label(q.value);
    const was = n.v, shown = XEV.change;
    fire(n, "change");
    if (n.v === was) setRaw(n, XEV.change === "" && shown !== "" ? null : q.value);      // un script de change poate pune el altă valoare
    fire(n, "click"); settle(false); validate(n); fire(n, "exit");
  } else if (q.type === "set") {
    let v = q.value == null ? "" : String(q.value);
    // scripturile de „change” văd ce scrie omul: la dată 15.12.2026, nu 2026-12-15
    const typed = (x) => (x && t.ui === "dateTimeEdit" ? dateOut(datePic(t.uiPic) || datePic(t.pic) || t.bindPic || "DD.MM.YYYY", x) : x);
    const text = typed(v);
    XEV.prevText = typed(String(getRaw(n) ?? "")); XEV.newText = XEV.fullText = XEV.change = text;
    if (v !== n.v) {
      const was = n.v;
      fire(n, "change");
      if (XEV.change !== text) v = String(XEV.change ?? "") || was;      // scriptul refuză tasta (change = "") sau o schimbă
    }
    setRaw(n, v); settle(false); validate(n); fire(n, "exit");
  } else if (q.type === "preSave") walk(ROOT, (x) => fire(x, "preSave", "$host"));
  settle(false);
}
function stateOf() {             // ce diferă de șablon și ține de așezare, pe căi: desenarea (pdf.worker.mjs, fxApply) o pune peste formular
  const out = {};
  walk(ROOT, (n) => {
    if (!n.t.n) return;
    const o = {};
    if (n.presence !== n.t.presence) o.p = n.presence;
    if (n.access !== n.t.access) o.a = n.access;
    if (n.mandatory !== n.t.mandatory) o.m = n.mandatory;
    if (n.over.caption != null) o.c = n.over.caption;
    if (n.t.k === "draw" && n.v !== n.t.def) o.v = n.v;
    if (Object.keys(o).length) out[pathOf(n)] = o;
  });
  return out;
}
const eff = (n) => { for (let x = n; x; x = x.parent) if (x.access !== "open") return x.access; return "open"; };
function fieldOf(n) {            // [șablonul, valoarea, cum se vede, acces, obligatoriu, lista schimbată, culori]
  const o = Object.fromEntries(Object.entries(n.over).filter(([k]) => !/^caption/.test(k)));
  const req = (radio(n) ? n.parent : n).mandatory === "error";
  return [n.t.id, n.t.ui === "checkButton" ? (String(getRaw(n) ?? "") === n.t.on ? 1 : 0) : n.v, n.t.ui === "checkButton" ? "" : display(n), eff(n), req ? 1 : 0, n.itemsChanged ? n.items : 0, Object.keys(o).length ? o : 0];
}
function viewOf() {
  const fields = {}, types = {};
  walk(ROOT, (n) => {
    if (n.t.k !== "field" || !n.t.n) return;
    fields[pathOf(n)] = fieldOf(n);
    const t = n.t;
    types[t.id] = types[t.id] || { ui: t.ui, max: t.maxChars, cells: t.cells, multi: t.multi, items: t.items, tip: t.tip, free: t.textEntry, radio: radio(n), num: t.num,
      on: [...new Set(t.events.map((e) => e.on))].filter((e) => ["enter", "preOpen"].includes(e)) };
  });
  return { fields, types };
}
const strip = (d) => { const o = { n: d.n, t: d.t, g: !!d.g, c: d.c.map(strip) }; if (d.a) o.a = d.a; return o; };

for (;;) {
  const line = readLine();
  if (line == null) break;
  if (!line.trim()) continue;
  const q = JSON.parse(line);
  CHANGED = new Set(); TOUCHED = new Set(); LAYOUT = false; LOG = []; ACTIONS = []; FOCUS = null; ASKED = [];
  let error = null;
  try { if (q.op === "open") open(q); else if (q.op === "event") handle(q); } catch (e) { error = e && e.stack ? String(e.stack).split("\n").slice(0, 6).join(" | ") : String(e); }
  const r = { ok: !error, error, layout: LAYOUT, focus: FOCUS, actions: ACTIONS, log: LOG.slice(0, 80), asked: ASKED.length, questions: AUTO ? ASKED : undefined,
    changed: Object.fromEntries([...CHANGED].map((n) => [pathOf(n), n.v])),
    touched: LAYOUT ? {} : Object.fromEntries([...CHANGED, ...TOUCHED].flatMap((n) => (n.t.k === "exclGroup" ? n.kids.filter((c) => c.t.k === "field") : n.t.k === "field" ? [n] : [])).map((n) => [pathOf(n), fieldOf(n)])),
    attachments: [...STORE.values()].map((o) => ({ name: o.name, size: o.size })) };
  if (q.want) {
    if (q.want.includes("state")) r.state = stateOf();
    if (q.want.includes("view") || (LAYOUT && q.want.includes("layout"))) { r.view = viewOf(); r.state = stateOf(); r.data = strip(DATA); }
    if (q.want.includes("data")) r.data = strip(DATA);
    if (q.want.includes("files")) r.files = [...STORE.values()].map((o) => ({ name: o.name, file: o.path, text: o.text, b64: o.b64 }));
    if (q.want.includes("paths")) { r.paths = []; walk(ROOT, (n) => { if (n.t.n && n.t.k !== "draw") r.paths.push(pathOf(n)); }); }
  }
  send(r);
}
