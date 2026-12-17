"""Ce ascund formularele ANAF la deschidere, ca în Adobe: starea salvată de Adobe (pachetul „form”) și scripturile
de inițializare (evenimentul initialize) care schimbă prezența secțiunilor (D112: secțiunile A, B, C, D ale
asiguratului după tipul ales sus; butonul „Salt”).

pdf.js nu rulează scripturile formularului, deci desena toate secțiunile (D112: 15 pagini, Adobe 12). Aici le rulăm
cu emulatorul SOM al formularelor (xfa_emu.js, prin xfascript) peste datele formularului, doar pe cele care schimbă
`presence`, și scriem prezența rezultată în șablonul COPIEI pe care o desenează pdf.js (fișierul rămâne neatins).
Se aplică doar unde șablonul are un singur element cu acel nume, care nu se repetă el însuși, și unde toate
exemplarele lui (prin strămoșii care se repetă) primesc aceeași prezență: în șablon e una pentru toate.
Orice nereușită (fără Node.js, script necunoscut) lasă formularul ca înainte."""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
import xml.parsers.expat

import fitz

import xfascript
from xfascript import _CONTAINERS, _SKIP, _local

PRESENCE = {"visible", "hidden", "invisible", "inactive"}


def _code(event: ET.Element) -> str:
    script = next((x for x in event if _local(x.tag) == "script"), None)
    text = "".join(script.itertext()) if script is not None else ""
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("//"))


def _walk(e: ET.Element, path: list, repeated: bool, out: dict, inits: list):
    """Ca xfascript._containers (aceleași elemente, aceleași nume): calea de nume a fiecărui element și scripturile
    initialize care ating presence."""
    for c in e:
        k = _local(c.tag)
        named = k in _CONTAINERS or (k == "draw" and c.get("name"))
        if named:
            occ = next((x for x in c if _local(x.tag) == "occur"), None)
            own = occ is not None and occ.get("max") not in (None, "1")
            rep = repeated or own
            p = path + ([c.get("name")] if c.get("name") else [])
            out.setdefault(".".join(p), []).append((c, own))
            for ev in c:
                if _local(ev.tag) == "event" and ev.get("activity") == "initialize" and "presence" in _code(ev):
                    inits.append((p, _code(ev), rep))
            if k not in ("field", "draw"):
                _walk(c, p, rep, out, inits)
        elif k not in _SKIP:
            _walk(c, path, repeated, out, inits)


# every instance of the element (through its repeated ancestors), each script with `this` = its instance and bare
# names resolved as XFA does: from the instance up to the root (one scope object over the whole chain)
_PRELUDE = r"""
function __each(node, names, k, fn) {
  if (k === names.length) { fn(node); return; }
  var c = node[names[k]]; if (!c) return;
  var all = c.all; for (var i = 0; i < all.length; i++) __each(all.item(i), names, k + 1, fn);
}
function __scope(n) {
  var ch = []; for (var x = n; x; x = x._p) ch.push(x);
  var find = function (k) { if (typeof k !== "string") return null; for (var i = 0; i < ch.length; i++) if (k in ch[i]) return ch[i]; return null; };
  return new Proxy({}, {
    has: function (o, k) { return !!find(k); },
    get: function (o, k) { var f = find(k); return f ? f[k] : undefined; },
    set: function (o, k, v) { var f = find(k); if (f) f[k] = v; return true; }
  });
}
"""


def _expression(inits: list) -> str:
    parts = [_PRELUDE]
    for p, code, _rep in inits:
        where = json.dumps(".".join(p))
        # un script care cade la jumătate nu lasă nimic din ce a apucat să schimbe
        parts.append(f"(function () {{ var __snap = JSON.stringify(__presence); try {{ "
                     f"__each(form1, {json.dumps(p[1:])}, 0, function (__n) {{ with (__scope(__n)) {{ "
                     f"(function () {{\n{code}\n}}).call(__n); }} }}); }} catch (e) {{ "
                     f"for (var k in __presence) delete __presence[k]; Object.assign(__presence, JSON.parse(__snap)); "
                     f"app.alert(\"init \" + {where} + \": \" + e.message); }} }})();")
    return "\n".join(parts)


def _saved(form_packet: bytes | None) -> dict:
    """Starea salvată de Adobe (pachetul XFA „form”): {calea de nume: [prezența fiecărui exemplar, None = cea din
    șablon]}. Adobe o scrie la salvare: ce au ascuns scripturile, inclusiv cele de la click (D394: „sold negativ”
    rămâne ascuns cât timp nu e bifat; D300: butonul VALIDEAZA FORMULARUL după validare)."""
    found: dict = {}
    if not form_packet:
        return found
    root = ET.fromstring(form_packet)
    # Doar starea scrisă de Adobe Reader la salvare: ea are checksum (Adobe o folosește numai dacă datele sunt tot
    # cele de atunci). PDF-urile din SAGA Web (Aspose) au pachetul formularului gol ANAF, fără checksum: secțiunile
    # C–F ale D394 apar acolo ascunse oricâte operațiuni ar avea firma.
    if not root.get("checksum"):
        return found
    def walk(e, path):
        for c in e:
            p = path + ([c.get("name")] if c.get("name") else [])
            if c.get("name"):
                found.setdefault(".".join(p), []).append(c.get("presence"))
            walk(c, p)
    walk(root, [])
    return found


_FUNC = re.compile(r"\bfunction\s+\w+\s*\([^)]*\)\s*\{")
_STATUS = re.compile(r"([\w.]+)\.rawValue\s*=\s*\"([^\"]*VALIDAT[^\"]*)\"")
_SET_PRESENCE = re.compile(r"([\w.]+)\.presence\s*=\s*\"(\w+)\"")


def _bodies(code: str):
    """Corpurile funcțiilor dintr-un script (acolada de închidere găsită numărând acoladele, peste șiruri)."""
    for m in _FUNC.finditer(code):
        depth, i, quote = 1, m.end(), ""
        while i < len(code) and depth:
            ch = code[i]
            if quote:
                if ch == "\\":
                    i += 1
                elif ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1
        yield code[m.end():i - 1]


def _validated(template: bytes, datasets: bytes, name: str) -> dict:
    """Ce arată și ce ascunde formularul după VALIDARE, când datele spun deja că e validat.
    D300: VALIDARE apelează funcția formularului blochez(), care scrie „FORMULAR VALIDAT”, ascunde butonul
    VALIDEAZA FORMULARUL și arată LISTARE, DEBLOCARE, ZIP. Adobe ține minte prezența doar în starea salvată
    (pachetul „form”, cu checksum), pe care PDF-urile din conector / SAGA Web nu o au: butonul verde rămânea
    vizibil peste „FORMULAR VALIDAT” și îi încurca pe colegi (17.12.2026). Aici: funcția care scrie în câmpul de
    stare exact textul din date (…VALIDAT) își aplică atribuirile `….presence = "…"`. {calea de nume: prezența}"""
    import html
    import xfaversion
    out: dict = {}
    try:
        root = ET.fromstring(template)
    except ET.ParseError:
        return out
    for script in root.iter():
        if _local(script.tag) != "script":
            continue
        code = html.unescape("".join(script.itertext()))
        if "VALIDAT" not in code:
            continue
        for body in _bodies(code):
            for spath, literal in _STATUS.findall(body):
                parts = [p for p in spath.split(".") if p]
                if parts and parts[0] == name:
                    parts = parts[1:]
                if not parts or xfaversion.current(datasets, [name] + parts) != literal:
                    continue
                for target, value in _SET_PRESENCE.findall(body):
                    t = [p for p in target.split(".") if p]
                    if t and t[0] == name:
                        t = t[1:]
                    if t and value in PRESENCE:
                        out[".".join([name] + t)] = value
    return out


def presence(template: bytes, datasets: bytes, form_packet: bytes | None = None) -> dict:
    """{al câtelea element e în șablon (ordinea documentului): (prezența de pus, cea din șablon)}, doar unde se poate
    pune în șablon: un singur element cu acel nume, aceeași prezență la toate exemplarele lui.
    Întâi starea salvată de Adobe (dacă fișierul a trecut prin Adobe), apoi scripturile initialize peste datele de
    acum (ele urmează datele, dacă acestea s-au schimbat după salvare)."""
    root = ET.fromstring(template)
    form = next((c for c in root if _local(c.tag) == "subform"), None)
    if form is None:
        return {}
    out: dict = {}
    inits: list = []
    name = form.get("name") or "form1"
    out[name] = [(form, False)]
    _walk(form, [name], False, out, inits)
    order = {id(e): i for i, e in enumerate(root.iter())}
    found = {}

    def put(path, values):
        hits = out.get(path) or []
        # un subformular care se repetă el însuși (D394: sub3, produsele fiecărui partener) rămâne cum e: ascuns din
        # șablon, pdf.js se oprește din așezat pagina și pierde tot ce urmează, cu caseta de semnătură
        if len(hits) != 1 or hits[0][1]:
            return
        el = hits[0][0]
        now = el.get("presence") or "visible"
        values = {v or now for v in values}
        if len(values) == 1 and next(iter(values)) in PRESENCE:
            found[order[id(el)]] = (values.pop(), now)

    try:
        for path, values in _saved(form_packet).items():
            put(path, values)
    except ET.ParseError:
        pass
    if inits:
        data = next((x for x in ET.fromstring(datasets).iter() if _local(x.tag) == "data"), None)
        top = next((x for x in data if _local(x.tag) == name), None) if data is not None else None
        if top is not None:
            run = xfascript.run(template, xfascript._tree(top), _expression(inits), timeout=60)
            for path, values in run.presence.items():
                put(path, values)
    # ultima, ca la Adobe: VALIDARE e ce a făcut omul după deschidere
    for path, value in _validated(template, datasets, name).items():
        put(path, [value])
    return found


def _with_presence(template: bytes, todo: dict) -> bytes:
    """Șablonul cu atributul presence pus în eticheta de deschidere a fiecărui element (în textul lui, nu rescris
    prin ElementTree, care ar schimba prefixele și ar pierde instrucțiunile Designer). Eticheta se găsește după
    poziție (expat dă octetul fiecărei etichete, în aceeași ordine ca ElementTree), nu după nume: D112 are două
    subformulare sbfrmSectiuneaC."""
    starts: list[int] = []
    parser = xml.parsers.expat.ParserCreate()
    parser.StartElementHandler = lambda *_: starts.append(parser.CurrentByteIndex)
    parser.Parse(template, True)
    edits = []
    for index, (value, now) in todo.items():
        if value == now:
            continue
        at = starts[index]
        m = re.compile(rb'<[\w:.-]+((?:\s+[\w:.-]+\s*=\s*(?:"[^"]*"|\'[^\']*\'))*)\s*/?>').match(template, at)
        if not m:
            continue
        tag = m.group(0)
        if re.search(rb'\spresence\s*=\s*"[^"]*"', tag):
            new = re.sub(rb'(\spresence\s*=\s*)"[^"]*"', rb'\1"' + value.encode() + b'"', tag, count=1)
        else:
            name_end = re.match(rb"<[\w:.-]+", tag).end()
            new = tag[:name_end] + b' presence="' + value.encode() + b'"' + tag[name_end:]
        edits.append((at, at + len(tag), new))
    for a, b, new in sorted(edits, reverse=True):
        template = template[:a] + new + template[b:]
    return template


def apply(pdf: bytes) -> bytes:
    """Copia de desenat, cu prezența din scripturile initialize în șablon; altfel PDF-ul neschimbat."""
    try:
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            arr = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/XFA")
            found = {n: int(x) for n, x in re.findall(r"\(([^)]*)\)\s*(\d+) 0 R", arr[1])} if arr[0] == "array" else {}
            if "template" not in found or "datasets" not in found:
                return pdf
            template = doc.xref_stream(found["template"])
            todo = presence(template, doc.xref_stream(found["datasets"]),
                            doc.xref_stream(found["form"]) if "form" in found else None)
            if not todo:
                return pdf
            out = _with_presence(template, todo)
            doc.update_stream(found["template"], out)
            return doc.tobytes()
    except Exception as e:  # noqa: BLE001 — formularul se desenează oricum, ca înainte
        print(f"xfa: scripturile de inițializare nu au putut fi rulate: {e}", file=sys.stderr)
        return pdf
