// A minimal XFA SOM emulator (1.109.5, SAGA-35): runs an ANAF form's OWN scripts (its "Validare", its XML
// generator) over the form's data, as Adobe Reader does when the accountant presses VALIDARE — so the coloured
// form the connector hands out holds exactly what Adobe would have written. Driven by xfa_script.py; runs on the
// Node.js that Playwright ships.
//   stdin : {"tmpl": <template tree>, "scripts": {name: source}, "data": <form1 data tree>, "expr": "<js>"}
//   stdout: {"xml": <the declaration XML the form attached, or null>, "objects": {name: text}, "log": [...],
//            "data": <form1 data tree after the run>}
// What it models (checked on the four D394s filed through Adobe, 09.2026 / 05.2026): SOM navigation by name
// (unnamed containers, areas and subformSets are transparent; a bind="none" subform binds nothing); data binding
// (a subform takes a data GROUP, a field a data VALUE — an empty <x/> is a value; repeating subforms take every
// same-named group); rawValue (numbers for numeric / check fields, the selected item's value for a radio in an
// exclGroup); instanceManager; form1's children by their bare names. No layout, no events, no UI.
"use strict";
const vm = require("vm");

const inp = JSON.parse(require("fs").readFileSync(0, "utf8"));
const EXPR = inp.expr || "gen.generare()";
const LOG = [];

function linkData(d, parent) { d.parent = parent; for (const c of d.c) linkData(c, d); return d; }
const DATA = linkData(inp.data, null);
function linkT(t, parent) { t.parent = parent; for (const c of t.c || []) linkT(c, t); return t; }
const TMPL = linkT(inp.tmpl, null);

const transparent = (t) => t.k === "area" || t.k === "subformSet" || !t.n || t.bind === "none";
const repeatable = (t) => t.k === "subform" && t.max != null && t.max !== "1";

// template children reachable by name from t (through unnamed/transparent-for-SOM containers)
function somChild(t, name, draws) {
  for (const c of t.c || []) {
    if (c.n === name && (c.k === "draw") === !!draws) return c;
  }
  for (const c of t.c || []) {
    if ((!c.n || c.k === "area" || c.k === "subformSet") && c.c) { const r = somChild(c, name, draws); if (r) return r; }
  }
  // a named draw (static text) only when no container has that name; it binds no data
  return draws ? null : somChild(t, name, true);
}

// data scope for children of a SOM node
function instancesOf(t, scope) {
  if (t.k === "draw") return [{ n: t.n, t: "", c: [], parent: scope, phantom: true, g: false, draw: true }];
  if (transparent(t)) return [scope];
  // XFA: a subform binds only a data GROUP; a field / exclGroup only a data VALUE (an empty <x/> is a value)
  const wantGroup = t.k !== "field" && t.k !== "exclGroup";
  const list = scope ? scope.c.filter((d) => d.n === t.n && (wantGroup ? d.g : !d.g)) : [];
  if (list.length) {
    if (repeatable(t)) return list;
    // a non-repeating node with several data candidates (Adobe leaves empty twins): the fullest one
    const weight = (d) => (d.t ? 1 : 0) + d.c.reduce((a, c) => a + weight(c), 0);
    return [list.reduce((b, d) => (weight(d) > weight(b) ? d : b), list[0])];
  }
  const ph = { n: t.n, t: "", c: [], parent: scope, phantom: true, g: wantGroup };
  return [ph];
}

// a new instance of a repeating subform: its data group right after the last one (as Adobe's instanceManager), the
// scope attached first when the form's data did not have it yet (xfafill: the rows of a D700 section)
function newInstance(t, sc) {
  attach(sc);
  const d = { n: t.n, t: "", c: [], parent: sc, g: true };
  let at = -1;
  sc.c.forEach((x, i) => { if (x.n === t.n && x.g) at = i; });
  if (at < 0) sc.c.push(d); else sc.c.splice(at + 1, 0, d);
  return d;
}

function attach(d) {
  if (!d.phantom) return;
  if (d.parent) { attach(d.parent); if (!d.parent.c.includes(d)) d.parent.c.push(d); }
  d.phantom = false;
}

// presence set by the form's scripts (xfainit: its initialize scripts, run before PDF Sign draws the form), by the
// template node's path of names: every value any instance got (the template holds one presence for all of them)
const PRESENCE = {};
function tpath(t) { const a = []; for (let x = t; x; x = x.parent) if (x.n) a.unshift(x.n); return a.join("."); }

function som(t, data, idx, parentSom) {
  const self = {
    _t: t, _d: data, _i: idx, _p: parentSom,
    get name() { return t.n; },
    get index() { return idx; },
    get parent() { return parentSom; },
    get presence() { return "visible"; },
    set presence(v) { const k = tpath(t); (PRESENCE[k] = PRESENCE[k] || []).includes(String(v)) || PRESENCE[k].push(String(v)); },
    get access() { return "open"; }, set access(v) {},
    get mandatory() { return ""; }, set mandatory(v) {},
    get rawValue() {
      if (t.k === "field" && t.parent && t.parent.k === "exclGroup" && t.on != null) {
        const g = parentSom && parentSom._d && !parentSom._d.phantom ? parentSom._d.t : "";
        const num = (x) => (x !== "" && !isNaN(Number(x)) ? Number(x) : x);
        return g !== "" && String(g) === String(t.on) ? num(t.on) : (t.off != null && t.off !== "" ? num(t.off) : null);
      }
      if (t.k !== "field" && t.k !== "exclGroup") return null;
      const s = data && !data.phantom ? data.t : "";
      if (s === "" || s == null) return null;
      if (t.num || t.chk) { const n = Number(s); return isNaN(n) ? s : n; }
      return s;
    },
    set rawValue(v) {
      if (t.k === "field" && t.parent && t.parent.k === "exclGroup" && t.on != null) {
        const gd = parentSom && parentSom._d;
        if (gd && v != null && String(v) === String(t.on)) { gd.t = String(v); attach(gd); }
        return;
      }
      if (!data || t.k === "draw") return;
      data.t = v == null ? "" : String(v);
      attach(data);
    },
    get formattedValue() { const v = self.rawValue; return v == null ? "" : String(v); },
    get isNull() { return self.rawValue == null; },
    get all() {
      const sc = parentSom ? parentSom._scope : null;
      const inst = instancesOf(t, sc);
      const arr = inst.map((d, i) => som(t, d, i, parentSom));
      return { length: arr.length, item: (i) => arr[i] };
    },
    get instanceManager() {
      const sc = parentSom ? parentSom._scope : null;
      return {
        get count() { return instancesOf(t, sc).filter((d) => !d.phantom).length || 1; },
        addInstance() { const d = newInstance(t, sc); return som(t, d, sc.c.filter((x) => x.n === t.n && x.g).length - 1, parentSom); },
        removeInstance(i) { const l = sc.c.filter((x) => x.n === t.n && x.g); const d = l[i]; if (d) sc.c.splice(sc.c.indexOf(d), 1); },
        setInstances(n) { let l = sc.c.filter((x) => x.n === t.n && x.g); while (l.length > n) { sc.c.splice(sc.c.indexOf(l.pop()), 1); } while (l.length < n) { l.push(newInstance(t, sc)); } },
      };
    },
    get _scope() { return transparent(t) ? (parentSom ? parentSom._scope : data) : data; },
    execEvent() {}, execCalculate() {}, execValidate() { return true; }, setFocus() {},
    resolveNode(p) { return resolve(self, p); },
    clearItems() {}, addItem() {}, boundItem(v) { return v; },
    get somExpression() { return t.n; },
    toString() { return "[som " + t.n + "]"; },
  };
  const P = new Proxy(self, {
    get(o, k) {
      if (k in o || typeof k === "symbol") return o[k];
      if (k === "_") return self.instanceManager;
      // a subform's <variables> are its script objects (D301: form1.variables.ro_mof_D301.manageRegistrationNumber())
      if (k === "variables") return new Proxy({}, { get: (_o, n) => ctx[n] });
      const ct = somChild(t, k);
      if (!ct) return undefined;
      const scope = self._scope;
      const inst = instancesOf(ct, scope);
      return som(ct, inst[0], 0, P);
    },
    set(o, k, v) { o[k] = v; return true; },
    // D101: a calculate script names its siblings bare (R01.C1 inside Table4); `with (<container>)` resolves them
    // through this trap, as XFA's scope does (only names the template has, so locals and globals pass through)
    has(o, k) { if (typeof k === "symbol") return false; return k in o || k === "variables" || !!somChild(t, k); },
  });
  return P;
}

function resolve(from, path) {
  let cur = path.startsWith("form1") || path.startsWith("xfa.form") ? FORM1 : from;
  const parts = path.replace(/^xfa\.form\./, "").split(".");
  if (parts[0] === "form1") parts.shift();
  for (const p of parts) {
    const m = p.match(/^(\w+)(?:\[(\d+|\*)\])?$/);
    if (!m) return null;
    cur = cur[m[1]];
    if (!cur) return null;
    if (m[2] && m[2] !== "*") cur = cur.all.item(Number(m[2]));
  }
  return cur;
}

const FORM1 = som(TMPL, DATA, 0, null);
// the document's attachments as the form's scripts see them (event.target data objects). D700 writes D700.xml
// encoded (encodeURI), reads it back, decodes it and overwrites it (setDataObjectContents); its ZIP of scanned
// documents comes through importDataObject — given by the caller (inp.zip: the file's name), never asked for.
const STORE = new Map();   // name -> {name, path, text, size}
function putObject(n, text, path) {
  const s = String(text);
  STORE.set(n, { name: n, path: path || n, text: s, size: s.length });
}
const ctx = {
  form1: FORM1,
  xfa: {
    host: { messageBox: (m) => LOG.push("msg: " + m), numPages: 1, print() {}, setFocus() {}, currentPage: 0 },
    form: { recalculate() {}, form1: FORM1, execCalculate() {}, execValidate() { return true; } },
    layout: { relayout() {}, pageContent: () => ({ length: 0, item() {} }), pageCount: () => 1, page: () => 1, absPage: () => 0 },
    resolveNode: (p) => resolve(FORM1, p),
    resolveNodes: (p) => { const n = resolve(FORM1, p); return n ? n.all : { length: 0, item() {} }; },
    event: {},
  },
  app: { alert: (m) => { LOG.push("alert: " + m); return 4; }, thermometer: { begin() {}, end() {} }, response: () => null, beep() {} },
  util: { printd: () => "", stringFromStream: (s) => s, streamFromString: (s) => s },
  event: { target: {
    createDataObject: (n, x) => putObject(n, x),
    setDataObjectContents: (n, x) => { const o = STORE.get(n); putObject(n, x, o ? o.path : n); },
    getDataObjectContents: (n) => (STORE.has(n) ? STORE.get(n).text : null),
    removeDataObject: (n) => { STORE.delete(n); },
    getDataObject: (n) => (STORE.has(n) ? { name: n, path: STORE.get(n).path, size: STORE.get(n).size } : null),
    importDataObject: (n) => { if (!inp.zip) return false; STORE.set(n, { name: n, path: inp.zip, text: null, size: 1, zip: true }); return true; },
    exportDataObject() {}, resetForm() {},
    get dataObjects() { return [...STORE.values()].map((o) => ({ name: o.name, path: o.path, size: o.size })); },
  } },
  console, Math, Number, String, Array, Date, parseInt, parseFloat, isNaN, RegExp, encodeURI, decodeURI,
  __presence: PRESENCE,
};
// the root subform by its own name too (D112's is frmMAIN, not form1)
if (TMPL.n && !(TMPL.n in ctx)) ctx[TMPL.n] = FORM1;
// XFA scripts reach form1's own children by their bare names (universalCode, body1 ...)
for (const c of TMPL.c || []) { if (c.n && !(c.n in ctx)) Object.defineProperty(ctx, c.n, { get: () => FORM1[c.n], configurable: true }); }
vm.createContext(ctx);
for (const [name, src] of Object.entries(inp.scripts)) {
  const fns = [...src.matchAll(/^\s*function\s+(\w+)/gm)].map((m) => m[1]);
  const body = "(function(){\n" + src + "\n;return {" + fns.map((f) => `${f}: typeof ${f}==='function'?${f}:undefined`).join(",") + "};})()";
  try { ctx[name] = vm.runInContext(body, ctx, { filename: name }); }
  catch (e) { LOG.push("script " + name + " failed: " + e.message); ctx[name] = {}; }
}
let ret;
try { ret = vm.runInContext(EXPR, ctx); }
catch (e) { LOG.push("RUN ERROR: " + (e && e.stack ? e.stack.split("\n").slice(0, 4).join(" | ") : e)); }

function strip(d) { const o = { n: d.n, t: d.t, g: !!d.g, c: d.c.map(strip) }; if (d.a) o.a = d.a; return o; }
let OUT = null;
const OBJECTS = {};
const ATTACHED = [];
for (const o of STORE.values()) {
  ATTACHED.push({ name: o.name, path: o.path, zip: !!o.zip });
  if (o.zip) continue;
  if (/\.xml$/i.test(o.name)) OUT = o.text; else OBJECTS[o.name] = o.text;
}
process.stdout.write(JSON.stringify({ xml: OUT, objects: OBJECTS, attached: ATTACHED, ret: ret === undefined ? null : String(ret),
                                      log: LOG.slice(0, 60), data: strip(DATA), presence: PRESENCE }));
