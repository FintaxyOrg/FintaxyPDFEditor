"""Formularul ANAF colorat, completat dintr-un XML de declarație și validat de scripturile lui (D700).

Unele declarații nu vin dintr-un program de contabilitate ca PDF inteligent (D700 se scrie de mână sau de Claude ca
XML). Validatorul ANAF (DUK) face din XML doar PDF-ul alb-negru; formularul colorat îl dă doar Adobe, după ce
contabilul completează formularul oficial și apasă VALIDARE. Aici facem același lucru fără Adobe:

- formularul oficial e cel de pe pagina ANAF a declarației (static.anaf.ro/.../Declaratii_R/<nr>.html, primul PDF
  listat), descărcat în components/anaf/formulare și reluat cel mult o dată pe zi;
- maparea atribut XML → câmp e citită din genXML() al formularului (nu e scrisă aici): `var1 = form1.X.Y;
  if (var1.rawValue != null) xml += " attr=..."` (valoare), `if (bifa==1) xml += " attr=\\"" + "3"` (bifa care dă
  valoarea 3), `xml += " attr=\\"" + bifa1` (bifă scrisă mereu); un atribut nemapat (o adresă compusă din mai multe
  câmpuri) oprește completarea, cu numele lui;
- secțiunile cu rânduri (D700: <impozite_D/E/F>, <caen_F>, <sedii_G>, <contab> ...) vin din buclele genXML() peste
  un subformular care se repetă (`b1=form1.inf1_E.impozite1_E.all.item(i)`): atributele citite din rând (`b1.imp1`)
  se completează pe exemplarul rândului, cele citite din afara lui (`inf1_E.Per_e`, câmp unic pentru toată grupa)
  o singură dată, și trebuie să fie la fel pe toate rândurile grupei; când două bucle scriu același element
  (impozite_E: 611/451/461 în impozite1_E, 625/473/474 în impozite2_E), rândul merge în cea a cărei listă îi are
  valorile; apoi rulează calculele formularului din secțiunile atinse (bifele grupelor, nr. crt.), ca la Adobe;
- câmpurile se completează prin emulatorul SOM (xfascript, scripturile formularului pe Node.js), apoi rulează exact
  scriptul butonului VALIDARE (universalCode + validarea + genXML + atașarea XML-ului); erorile formularului
  (Erori.txt) se întorc, fără PDF;
- XML-ul scris de formular trebuie să aibă fiecare atribut din XML-ul primit, cu aceeași valoare, și aceleași rânduri
  (ordinea rândurilor aceluiași element nu contează); formularul mai scrie bifele lui cu 0 (ex. Bifa_III="0"), care
  se raportează, dar nu opresc;
- PDF-ul: formularul oficial + o actualizare incrementală (xref stream; drepturile Reader UR3 rămân) cu datele
  completate și XML-ul atașat (D700.xml), gata de semnat în caseta lui „Semnatura” (xfasign).
"""
from __future__ import annotations

import datetime as dt
import html
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import fitz

import xfascript

#: declarațiile care au formular colorat făcut aici: pagina ANAF (Declaratii_R/<page>.html) și câmpurile pe care
#: formularul le cere, dar XML-ul nu le are (data semnării: data de azi, ca la completarea în Adobe)
FORMS = {"D700": {"page": "700", "today": ("form1.final.data1",)}}
PAGE_URL = "https://static.anaf.ro/static/10/Anaf/Declaratii_R/{page}.html"
CHECK_EVERY = 24 * 3600
REF = r"(?:form1|\w+)(?:\.\w+(?:\[\d+\])?)+"


class FillError(ValueError):
    pass


# ---------------------------------------------------------------- formularul oficial

def _forms_dir() -> Path:
    import anaf
    return anaf.HOME / "formulare"


def form_pdf(code: str) -> Path:
    """Formularul oficial al declarației, descărcat de pe pagina ANAF (cel mult o verificare pe zi). La teste:
    FX_XFA_FORMS = un folder cu <cod>*.pdf."""
    local = os.environ.get("FX_XFA_FORMS")
    if local:
        hit = sorted(Path(local).glob(f"{code}*.pdf"))
        if not hit:
            raise FillError(f"Formularul {code} lipsește din {local}.")
        return hit[-1]
    if code not in FORMS:
        raise FillError(f"Nu am formularul colorat pentru {code}.")
    folder = _forms_dir()
    state_file = folder / "formulare.json"
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    known = state.get(code) or {}
    have = folder / known["file"] if known.get("file") else None
    if have and have.is_file() and time.time() - known.get("checked", 0) < CHECK_EVERY:
        return have
    try:
        url = _form_url(code)
        name = url.rsplit("/", 1)[-1]
        target = folder / name
        if not target.is_file():
            import anaf
            anaf._fetch(url, target, f"formularul {code}")
        state[code] = {"file": name, "url": url, "checked": time.time()}
        folder.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(state, indent=1), encoding="utf-8")
        return target
    except Exception as err:  # noqa: BLE001 — fără internet: formularul descărcat ultima dată
        if have and have.is_file():
            return have
        raise FillError(f"Nu am putut aduce formularul {code} de la ANAF ({err}).") from None


def _form_url(code: str) -> str:
    import requests
    page = PAGE_URL.format(page=FORMS[code]["page"])
    r = requests.get(page, timeout=(20, 60))
    r.raise_for_status()
    links = [u for u in re.findall(r'href="([^"]+\.pdf)"', r.text, re.I) if "structura" not in u.lower()]
    if not links:
        raise FillError(f"Pagina ANAF a declarației {code} nu are formularul PDF.")
    url = links[0] if links[0].startswith("http") else "https://static.anaf.ro" + links[0]
    if not url.startswith("https://static.anaf.ro/"):
        raise FillError("Formularul nu e pe site-ul ANAF.")
    return url


def parts(pdf: bytes) -> tuple[bytes, bytes]:
    """(template, datasets) ale formularului XFA."""
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        arr = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/XFA")
        found = {n: int(x) for n, x in re.findall(r"\(([^)]*)\)\s*(\d+) 0 R", arr[1])} if arr[0] == "array" else {}
        if "template" not in found or "datasets" not in found:
            raise FillError("PDF-ul nu e un formular XFA (șablon și date).")
        return doc.xref_stream(found["template"]), doc.xref_stream(found["datasets"])


# ---------------------------------------------------------------- maparea, din genXML()

@dataclass(frozen=True)
class Rule:
    attr: str
    kind: str          # "value" | "date" | "tick" (bifa care dă valoarea `const`)
    field: str | None  # calea SOM a câmpului (form1....); la rânduri, `row`: calea din exemplarul rândului
    const: str | None = None
    row: bool = False  # câmpul e în rândul secțiunii (altfel: un câmp unic, al formularului)


def _gen_xml(tpl: str) -> str:
    i = tpl.find("function genXML")
    if i < 0:
        raise FillError("Formularul nu are scriptul genXML().")
    j = tpl.find("//genXML", i)
    j = tpl.find("</script", i) if j < 0 else j
    return tpl[i:j]


def _gen_src(template: bytes) -> str:
    """genXML(), fără comentarii."""
    tpl = html.unescape(template.decode("utf-8", "replace"))
    src = re.sub(r"/\*.*?\*/", "", _gen_xml(tpl), flags=re.S)
    return "\n".join(re.sub(r"//.*$", "", ln) for ln in src.split("\n"))


def _tops(template: bytes) -> set[str]:
    return {c["n"] for c in xfascript.template_tree(template)["c"] if c.get("n")}


def rules(template: bytes) -> dict[str, list[Rule]]:
    """{atribut: [reguli]} citite din genXML(), în ordinea lui."""
    src = _gen_src(template)
    tops = _tops(template)
    alias: dict[str, str] = {}
    val: dict[str, str] = {}      # variabilă -> câmp
    raw: dict[str, str] = {}      # variabilă -> câmp.rawValue

    def absref(r: str) -> str:
        r = r[:-9] if r.endswith(".rawValue") else r
        head, _, rest = r.partition(".")
        if head in alias:
            r = alias[head] + ("." + rest if rest else "")
        elif head in tops:
            r = "form1." + r
        return r

    out: dict[str, list[Rule]] = {}
    for s in (x.strip() for x in re.split(r";|\n", src)):
        s = s.strip("{} \t")
        if not s:
            continue
        m = re.match(r"^(?:var\s+)?(\w+)\s*=\s*(" + REF + r")$", s)
        if m:
            v, r = m.groups()
            if r.endswith(".rawValue"):
                raw[v] = absref(r)
                val.pop(v, None)
            else:
                val[v] = alias[v] = absref(r)
                raw.pop(v, None)
            continue
        m = re.search(r'xml\s*\+?=\s*(?:xml\s*\+\s*)?"\s*(\w+)=\\""\s*\+\s*(.*?)\s*\+\s*"\\""', s)
        if not m:
            continue
        attr, expr = m.groups()
        cond = s[:m.start()]
        lit = re.fullmatch(r'"([^"]*)"', expr)
        tick = re.search(r"if\s*\(\s*(" + REF + r"|\w+)\s*==\s*1\s*\)", cond)
        filled = re.search(r"if\s*\(\s*(\w+)\.rawValue\s*!=\s*null\s*\)", cond)
        rule = None
        if lit and tick:
            ref = tick.group(1)
            if "." in ref and ref.split(".")[0] not in val and ref.split(".")[0] not in raw:
                f = absref(ref)
            elif ref.endswith(".rawValue"):
                f = val.get(ref[:-9])
            else:
                f = raw.get(ref) or val.get(ref)
            rule = Rule(attr, "tick", f, lit.group(1)) if f else None
        elif not lit and (filled or not cond.strip()):
            e = re.sub(r"\b(?:test1?\.(?:EL|DT)|String)\(", "", expr)
            e = re.sub(r"\.toString\(\)", "", e).strip("() ")
            first = e.split(".")[0]
            if first in val or first in raw:
                f = val.get(first) if e.endswith(".rawValue") else raw.get(first)
            else:
                f = absref(e) if re.fullmatch(REF, e) else None
            rule = Rule(attr, "date" if "test1.DT" in expr else "value", f) if f else None
        if rule:
            out.setdefault(attr, []).append(rule)
    return out


# ---------------------------------------------------------------- secțiunile cu rânduri, din buclele genXML()

@dataclass(frozen=True)
class Loop:
    """O buclă din genXML() care scrie câte un element (`tag`) pentru fiecare exemplar al subformularului `group`."""
    tag: str
    group: str                       # form1.inf1_E.impozite1_E
    sub: str                         # calea din exemplar până la câmpurile rândului ("" sau ".sediu_G")
    rules: dict                      # {atribut: [Rule]} (row=True: câmp din rând; altfel câmp unic)
    bad: frozenset = frozenset()     # atributele scrise (și) dintr-o expresie pe care nu o pot completa


def _block_end(code: str, brace: int) -> int:
    """Indexul acoladei care o închide pe cea de la `brace` (peste șirurile de caractere)."""
    depth, i, quote = 0, brace, ""
    while i < len(code):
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
            if not depth:
                return i
        i += 1
    return len(code)


_ITEM = re.compile(r"(\w+)\s*=\s*(form1(?:\.\w+)+)\.all\.item\(\s*i\s*\)((?:\.\w+)*)")
_ATTR = re.compile(r'xml\s*\+?=\s*(?:xml\s*\+\s*)?"\s*(\w+)=\\""\s*\+\s*(.*?)\s*\+\s*"\\""')


def loops(template: bytes) -> list[Loop]:
    """Buclele genXML() peste subformularele care se repetă, în ordinea lui."""
    src = _gen_src(template)
    tops = _tops(template)
    out: list[Loop] = []
    for m in _ITEM.finditer(src):
        fors = [f.start() for f in re.finditer(r"\bfor\s*\(", src[:m.start()])]
        if not fors:
            continue
        brace = src.find("{", fors[-1])
        body = src[m.end():_block_end(src, brace)]
        loop = _loop(m.group(1), m.group(2), m.group(3), body, tops)
        if loop:
            out.append(loop)
    return out


def _loop(rowvar: str, group: str, sub: str, body: str, tops: set[str]) -> Loop | None:
    vars_: dict = {}       # variabilă -> ("row"|"abs", cale) | ("choice", {valoare: (row, cale)}, implicita)
    out: dict[str, list[Rule]] = {}
    bad: set[str] = set()
    tag = None

    def ref(r: str):
        r = r[:-9] if r.endswith(".rawValue") else r
        if not re.fullmatch(r"\w+(?:\.\w+)*", r):
            return None
        head, _, rest = r.partition(".")
        if head == rowvar:
            return ("row", rest) if rest else None
        v = vars_.get(head)
        if v and v[0] in ("row", "abs"):
            return (v[0], v[1] + ("." + rest if rest else "")) if rest else v
        if head in tops:
            return ("abs", "form1." + r)
        if head == "form1" and rest:
            return ("abs", r)
        return None

    for s in (x.strip() for x in re.split(r";|\n", body)):
        s = s.strip("{} \t")
        if not s:
            continue
        m = re.match(r'xml\s*\+?=\s*"\\n\\t<(\w+)', s)
        if m:
            tag = m.group(1)
            continue
        m = _ATTR.search(s)
        if m:
            attr, expr = m.groups()
            e = re.sub(r"\b(?:test1?\.(?:EL|DT)|String)\(", "", expr)
            e = re.sub(r"\.toString\(\)", "", e).strip("() ")
            v = vars_.get(e)
            if v and v[0] == "choice":
                rs = [Rule(attr, "tick", f, c, row) for c, (row, f) in v[1].items()]
                rs.append(Rule(attr, "none", None, v[2]))
            else:
                t = v if v else ref(e)
                rs = [Rule(attr, "date" if "test1.DT" in expr else "value", t[1], None, t[0] == "row")] if t else []
            if rs:
                out.setdefault(attr, []).extend(rs)
            else:
                bad.add(attr)
            continue
        m = re.fullmatch(r"(?:var\s+)?(\w+)\s*=\s*(\d+)", s)
        if m:
            vars_[m.group(1)] = ("choice", {}, m.group(2))
            continue
        m = re.fullmatch(r"if\s*\(\s*([\w.]+?)(?:\.rawValue)?\s*==\s*1\s*\)\s*(\w+)\s*=\s*(\d+)", s)
        if m:
            t, v = ref(m.group(1)), vars_.get(m.group(2))
            if t and v and v[0] == "choice":
                v[1][m.group(3)] = (t[0] == "row", t[1])
            continue
        m = re.fullmatch(r"(?:var\s+)?(\w+)\s*=\s*(\w+)\.substr\([^)]*\)", s)
        if m:
            if m.group(2) in vars_:
                vars_[m.group(1)] = vars_[m.group(2)]
            else:
                vars_.pop(m.group(1), None)
            continue
        m = re.fullmatch(r"(?:var\s+)?(\w+)\s*=\s*(.+)", s)
        if m and not s.startswith("if"):
            t = ref(m.group(2).strip())
            if t:
                vars_[m.group(1)] = t
            else:
                vars_.pop(m.group(1), None)
    if not tag:
        return None
    return Loop(tag, group, sub, out, frozenset(bad))


def _field_items(template: bytes) -> dict[str, list[str]]:
    """{calea SOM a câmpului: valorile listei lui (cele salvate, dacă lista le are separat)}."""
    root = ET.fromstring(template)
    form = next((c for c in root if xfascript._local(c.tag) == "subform"), None)
    out: dict[str, list[str]] = {}
    if form is None:
        return out

    def walk(e, path):
        for c in e:
            k = xfascript._local(c.tag)
            if k in xfascript._CONTAINERS:
                p = path + ([c.get("name")] if c.get("name") else [])
                if k == "field":
                    lists = [x for x in c if xfascript._local(x.tag) == "items"]
                    if lists:
                        pick = next((x for x in lists if x.get("save") == "1"), lists[0])
                        out[".".join(p)] = [(x.text or "").strip() for x in pick]
                else:
                    walk(c, p)
            elif k not in xfascript._SKIP:
                walk(c, path)
    walk(form, ["form1"])
    return out


def _local_attrs(e: ET.Element) -> dict[str, str]:
    return {k: v for k, v in e.attrib.items() if not k.startswith("{")}


def _value(rule: Rule, v: str) -> str:
    if rule.kind == "date" and re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", v):
        return f"{v[6:]}-{v[3:5]}-{v[:2]}"   # test1.DT scrie aaaa-ll-zz ca zz.ll.aaaa
    return v


def _pick(rules_: list[Rule], v: str) -> Rule | None:
    for r in rules_:
        if r.kind in ("tick", "none"):
            if r.const == v:
                return r
            continue
        return r
    return None


def rows_script(given: ET.Element, all_loops: list[Loop], items: dict[str, list[str]]) -> tuple[str, list[str], list[Loop]]:
    """(JavaScript-ul care completează rândurile secțiunilor, ce nu se poate completa, buclele folosite)."""
    errors: list[str] = []
    plan: dict[int, list[dict]] = {}
    for child in given:
        tag = xfascript._local(child.tag)
        attrs = _local_attrs(child)
        if len(child):
            errors.append(f"<{tag}> are la rândul lui elemente: nu știu să le completez.")
            continue
        cands = [i for i, lp in enumerate(all_loops) if lp.tag == tag]
        if not cands:
            errors.append(f"Secțiunea <{tag}> nu are rânduri în formular pe care să le pot completa.")
            continue

        def misses(lp: Loop) -> list[str]:
            bad = []
            for a, v in attrs.items():
                r = _pick(lp.rules.get(a, []), v) if a not in lp.bad else None
                if r is None:
                    bad.append(a)
                elif r.row and r.kind == "value":
                    allowed = items.get(f"{lp.group}{lp.sub}.{r.field}")
                    if allowed and v not in allowed:
                        bad.append(f"{a}={v}")
            return bad

        fit = [i for i in cands if not misses(all_loops[i])]
        if not fit:
            errors.append(f"<{tag} {' '.join(f'{k}={v!r}' for k, v in attrs.items())}>: "
                          f"{', '.join(misses(all_loops[cands[0]]))} nu au un câmp în formular pe care să-l pot "
                          "completa (adresă compusă, valoare care nu e în lista formularului).")
            continue
        plan.setdefault(fit[0], []).append(attrs)
    lines: list[str] = []
    shared: dict[str, tuple[str, str]] = {}   # câmpul unic al grupei -> (valoarea scrisă, cea din XML)
    for i, rows in plan.items():
        lp = all_loops[i]
        lines.append(f"{lp.group}.instanceManager.setInstances({len(rows)});")
        for n, attrs in enumerate(rows):
            for a, v in attrs.items():
                r = _pick(lp.rules[a], v)
                if r.kind == "none":
                    continue
                val = "1" if r.kind == "tick" else _js(_value(r, v))
                if r.row:
                    lines.append(f"{lp.group}.all.item({n}){lp.sub}.{r.field}.rawValue={val};")
                    continue
                had = shared.get(r.field)
                if had is None:
                    shared[r.field] = (val, v)
                    lines.append(f"{r.field}.rawValue={val};")
                elif had[0] != val:
                    errors.append(f"Rândurile <{lp.tag}> au valori diferite pentru {a} ({had[1]!r} și {v!r}), dar "
                                  f"formularul are un singur câmp pentru toată grupa ({r.field}).")
    return "\n".join(lines), errors, [all_loops[i] for i in plan]


def calc_script(template: bytes, sections: set[str]) -> str:
    """Calculele formularului (scripturile `calculate`) din subformularele `sections` (căi SOM), pe fiecare exemplar,
    de două ori (unele depind de altele de mai jos): bifele grupelor din secțiunea E, nr. crt. al rândurilor. Adobe
    le rulează la deschidere; aici, înainte de VALIDARE, care le citește. Un calcul care cade nu oprește nimic."""
    import xfainit
    root = ET.fromstring(template)
    form = next((c for c in root if xfascript._local(c.tag) == "subform"), None)
    found: list[tuple[list[str], str]] = []

    def walk(e, path):
        for c in e:
            k = xfascript._local(c.tag)
            if k in xfascript._CONTAINERS:
                p = path + ([c.get("name")] if c.get("name") else [])
                dotted = ".".join(p)
                calc = next((x for x in c if xfascript._local(x.tag) == "calculate"), None)
                if calc is not None and any(dotted == s or dotted.startswith(s + ".") for s in sections):
                    code = xfainit._code(calc)
                    if code.strip():
                        found.append((p, code))
                if k != "field":
                    walk(c, p)
            elif k not in xfascript._SKIP:
                walk(c, path)
    if form is not None:
        walk(form, ["form1"])
    once = [f"(function () {{ try {{ __each(form1, {json.dumps(p[1:])}, 0, function (__n) {{ with (__scope(__n)) {{ "
            f"(function () {{\n{code}\n}}).call(__n); }} }}); }} catch (e) {{ "
            f"app.alert(\"calc \" + {json.dumps('.'.join(p))} + \": \" + e.message); }} }})();" for p, code in found]
    return xfainit._PRELUDE + "\n" + "\n".join(once + once) if once else ""


def _js(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def fill_script(xml: ET.Element, by_attr: dict[str, list[Rule]]) -> tuple[str, list[str]]:
    """(JavaScript-ul care completează câmpurile, atributele care nu au câmp)."""
    lines, missing = [], []
    for attr, value in xml.attrib.items():
        if attr.startswith("{"):
            continue
        done = False
        for r in by_attr.get(attr, []):
            if r.kind == "tick":
                if r.const == value:
                    lines.append(f"{r.field}.rawValue=1;")
                    done = True
                    break
                continue
            lines.append(f"{r.field}.rawValue={_js(_value(r, value))};")
            done = True
            break
        if not done:
            missing.append(attr)
    return "\n".join(lines), missing


def validare_script(template: bytes) -> str:
    """Scriptul butonului VALIDARE: cel care scrie universalCode în formular și pornește validarea."""
    t = template.decode("utf-8", "replace")
    m = re.search(r'<script[^>]*>\s*((?:\w+\.)*universalCode\.rawValue\s*=\s*"[^"]+"\s*;.*?)</script', t, re.S)
    if not m:
        raise FillError("Formularul nu are butonul VALIDARE (cu universalCode).")
    return re.sub(r"<\?templateDesigner[^>]*\?>", "", html.unescape(m.group(1)))


# ---------------------------------------------------------------- completarea

@dataclass
class Made:
    pdf: bytes | None                 # formularul completat și validat, cu XML-ul atașat (doar fără erori)
    xml: str | None                   # XML-ul scris de formular
    errors: list[str] = field(default_factory=list)       # ale formularului (Erori.txt) sau ale completării
    differences: list[str] = field(default_factory=list)  # XML-ul formularului față de cel primit (opresc)
    added: dict[str, str] = field(default_factory=dict)   # atributele pe care doar formularul le scrie (bife 0)
    universal_code: str = ""


def _attrs(xml_text: str) -> tuple[ET.Element, dict[str, str]]:
    root = ET.fromstring(xml_text.split("?>", 1)[-1] if xml_text.lstrip().startswith("<?") else xml_text)
    return root, {k: v for k, v in root.attrib.items() if not k.startswith("{")}


def compare(generated: str, given: ET.Element) -> tuple[list[str], dict[str, str]]:
    root, gen = _attrs(generated)
    want = {k: v for k, v in given.attrib.items() if not k.startswith("{")}
    diffs = [f"{k}: în XML {v!r}, formularul a scris {gen.get(k)!r}" for k, v in want.items() if gen.get(k) != v]
    added = {k: v for k, v in gen.items() if k not in want}
    diffs += [f"{k}={v!r} scris doar de formular" for k, v in added.items() if v not in ("0", "")]
    zeros = {k: v for k, v in added.items() if v in ("0", "")}
    # rândurile secțiunilor: fiecare rând din XML are un rând scris de formular cu aceleași atribute (în plus doar
    # bife cu 0); ordinea rândurilor aceluiași element nu contează (formularul le scrie pe grupe, ex. impozite_E)
    left = [(xfascript._local(e.tag), _local_attrs(e)) for e in root]
    show = lambda tag, a: f"<{tag} " + " ".join(f'{k}="{v}"' for k, v in a.items()) + "/>"  # noqa: E731
    for e in given:
        tag, a = xfascript._local(e.tag), _local_attrs(e)
        hit = next((i for i, (t, g) in enumerate(left) if t == tag and g == a), None)
        if hit is None:
            hit = next((i for i, (t, g) in enumerate(left) if t == tag and all(g.get(k) == v for k, v in a.items())
                        and all(v in ("0", "") for k, v in g.items() if k not in a)), None)
        if hit is None:
            diffs.append(f"rândul {show(tag, a)} din XML nu e în XML-ul formularului")
            continue
        t, g = left.pop(hit)
        zeros.update({f"{t}.{k}": v for k, v in g.items() if k not in a})
    diffs += [f"rândul {show(t, g)} scris doar de formular" for t, g in left]
    return diffs, zeros


def make(form: bytes, xml_bytes: bytes, code: str = "D700", *, today: dt.date | None = None) -> Made:
    """Formularul `form` completat din `xml_bytes` și validat de scripturile lui."""
    try:
        given = ET.fromstring(xml_bytes)
    except ET.ParseError as err:
        raise FillError(f"XML-ul nu se poate citi: {err}") from None
    template, datasets = parts(form)
    script, missing = fill_script(given, rules(template))
    if missing:
        return Made(None, None, errors=[f"Atributele {', '.join(missing)} nu au un câmp în formular pe care să-l "
                                        "pot completa (adresă compusă): completează formularul în Adobe."])
    calc = ""
    if len(given):
        rows, problems, used = rows_script(given, loops(template), _field_items(template))
        if problems:
            return Made(None, None, errors=problems + ["Completează formularul în Adobe."])
        script += "\n" + rows
        calc = calc_script(template, {lp.group.rsplit(".", 1)[0] for lp in used})
    day = (today or dt.date.today()).isoformat()
    extra = "\n".join(f"if ({f}.rawValue == null) {f}.rawValue={_js(day)};" for f in FORMS.get(code, {}).get("today", ()))
    run = xfascript.run(template, xfascript.data_tree(datasets),
                        f"{script}\n{calc}\n{extra}\n{validare_script(template)}")
    crash = [ln for ln in run.log if ln.startswith("RUN ERROR")]
    if crash:
        return Made(None, None, errors=[f"Scripturile formularului s-au oprit: {crash[0][:300]}"])
    errors = [ln.strip() for ln in (run.objects.get("Erori.txt") or "").replace("\r", "").split("\n") if ln.strip()]
    if errors or not run.xml:
        return Made(None, run.xml, errors=errors or ["Formularul nu a scris XML-ul (validarea nu s-a terminat)."])
    diffs, added = compare(run.xml, given)
    uc = _universal_code(run.data)
    if diffs:
        return Made(None, run.xml, differences=diffs, added=added, universal_code=uc)
    new_ds = xfascript.datasets_with(datasets, run.data)
    return Made(_pdf(form, new_ds, f"{code}.xml", run.xml.encode("utf-8")), run.xml, added=added, universal_code=uc)


def _universal_code(data: dict) -> str:
    stack = [data]
    while stack:
        n = stack.pop()
        if n["n"] == "universalCode" and n.get("t"):
            return n["t"]
        stack.extend(n["c"])
    return ""


def _pdf(form: bytes, datasets: bytes, xml_name: str, xml: bytes) -> bytes:
    """Formularul + o actualizare incrementală: datele noi și XML-ul atașat (UR3 rămâne)."""
    from pyhanko.pdf_utils import embed, generic
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

    w = IncrementalPdfFileWriter(io.BytesIO(form), strict=False)
    af_ref = w.root.raw_get("/AcroForm")
    af = af_ref.get_object()
    st = generic.StreamObject(stream_data=datasets)
    st.compress()
    st_ref = w.add_object(st)
    items = list(af["/XFA"])
    new_xfa = generic.ArrayObject()
    for i in range(0, len(items) - 1, 2):
        new_xfa.append(items[i])
        new_xfa.append(st_ref if str(items[i]) == "datasets" else items[i + 1])
    af[generic.NameObject("/XFA")] = new_xfa
    if isinstance(af_ref, generic.IndirectObject):
        w.mark_update(af_ref)
    else:
        w.update_root()
    spec = embed.FileSpec(file_spec_string=xml_name, file_name=xml_name,
                          embedded_data=embed.EmbeddedFileObject.from_file_data(w, data=xml, mime_type="text/xml"))
    embed.embed_file(w, spec)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def colored_pdf(xml_path: str, code: str, target: Path, *, today: dt.date | None = None) -> Made:
    """Formularul colorat al XML-ului `xml_path`, scris în `target` doar când e valid și egal cu XML-ul."""
    made = make(form_pdf(code).read_bytes(), Path(xml_path).read_bytes(), code, today=today)
    if made.pdf:
        tmp = target.with_name(f".{target.stem}.tmp.pdf")
        tmp.write_bytes(made.pdf)
        tmp.replace(target)
    return made
