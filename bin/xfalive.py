"""Completarea formularelor ANAF (XFA) în PDF Sign, ca în Adobe: câmpuri editabile și butoanele formularului (VALIDARE,
„+”, „-”, liste, calcule). Scripturile formularului rulează în bin/xfa_live.js, un proces Node.js pe document deschis;
aici: pornirea lui, datele formularului la intrare și PDF-ul completat la ieșire.

Originalul rămâne neatins: salvarea scrie `<nume>_completat.pdf` (sau `<nume>_validat.pdf`, când formularul și-a atașat
XML-ul), cu o actualizare incrementală, ca la xfaprep / xfafill.
"""
from __future__ import annotations

import functools
import io
import json
import re
import subprocess
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import xfafill
import xfascript

ENGINE = Path(__file__).with_name("xfa_live.js")
#: singura adresă pe care o pot cere scripturile: nomenclatorul public ANAF de județe, localități, străzi
NOMENCLATOR = re.compile(r"^https://webnom\.anaf\.ro/Nomenclatoare/api/[\w/%.-]*$")
KEEP = 4 * 3600      # un formular nefolosit atâta timp se închide


class LiveError(ValueError):
    pass


def _tree(e: ET.Element) -> dict:
    """Șablonul ca JSON: {k: elementul, a: atribute, x: textul dinainte de copii, c: copii, t: textul de după}."""
    n: dict = {"k": e.tag.split("}")[-1]}
    if e.attrib:
        n["a"] = {k.split("}")[-1]: v for k, v in e.attrib.items()}
    if e.text and (len(e) == 0 or e.text.strip()):
        n["x"] = e.text
    if len(e):
        n["c"] = [_tree(c) for c in e if isinstance(c.tag, str)]
    if e.tail and e.tail.strip():
        n["t"] = e.tail
    return n


def template_json(template: bytes) -> dict:
    root = ET.fromstring(template)
    top = next((c for c in root if c.tag.split("}")[-1] == "subform"), None)
    if top is None:
        raise LiveError("Formularul nu are un șablon XFA.")
    return _tree(top)


def _data(e: ET.Element) -> dict:
    """Ca xfascript._tree, dar valorile rămân exact cum sunt (Adobe păstrează și spațiul de la sfârșitul adresei)."""
    text = e.text or ""
    d = {"n": e.tag.split("}")[-1], "t": text if text.strip() and len(e) == 0 else "",
         "g": len(e) > 0 or e.get(xfascript.XFA_DATA + "dataNode") == "dataGroup", "c": [_data(c) for c in e]}
    if e.attrib:
        d["a"] = dict(e.attrib)
    return d


def new_labels(data: dict, template: bytes) -> dict:
    """D100 / D710: formularul din 11.2026 ține creanța ca „006.(604)--Impozit…” și îi citește codul de pe pozițiile 5-7.
    Programele de contabilitate scriu încă „604--Impozit…”, iar formularul scoate de acolo un număr de evidență stricat
    („10Imp…NaN”). Punem în față numărul din nomenclatorul formularului; codul și textul rămân cele din fișier."""
    if b".substr(5,3)" not in template:
        return data
    known: dict = {}
    for head, code in re.findall(r'"(\d{3}\.)\((\d{3,4})\)--', re.sub(r"/\*.*?\*/", "", template.decode("utf-8", "replace"), flags=re.S).replace("&quot;", '"')):
        known.setdefault(code, head)

    def walk(d):
        m = re.match(r"(\d{3,4})--", d["t"]) if d["n"] == "COD_IMP" else None
        if m and m[1] in known:
            d["t"] = f"{known[m[1]]}({m[1]}){d['t'][len(m[1]):]}"
        for c in d["c"]:
            walk(c)
    walk(data)
    return data


def form_data(datasets: bytes, name: str) -> dict:
    """Datele formularului (elementul cu numele subformului principal: form1, la D112 frmMAIN)."""
    root = ET.fromstring(datasets) if datasets.strip() else None
    data = next((x for x in root.iter() if x.tag.split("}")[-1] == "data"), None) if root is not None else None
    top = next((x for x in data if x.tag.split("}")[-1] == name), None) if data is not None else None
    if top is None:
        return {"n": name, "t": "", "g": True, "c": []}
    d = _data(top)
    d["g"] = True
    return d


def _element(d: dict) -> ET.Element:
    e = ET.Element(d["n"], dict(d.get("a") or {}))
    if d["c"]:
        e.attrib.pop(xfascript.XFA_DATA + "dataNode", None)
    elif d.get("g"):
        e.set(xfascript.XFA_DATA + "dataNode", "dataGroup")       # o secțiune goală rămâne secțiune, ca la Adobe
    if d.get("t"):
        e.text = d["t"]
    for c in d["c"]:
        e.append(_element(c))
    return e


def datasets_with(datasets: bytes, name: str, form: dict) -> bytes:
    for pfx, uri in re.findall(rb'xmlns:(\w+)="([^"]+)"', datasets):
        if not re.fullmatch(rb"ns\d+", pfx):
            ET.register_namespace(pfx.decode(), uri.decode())
    root = ET.fromstring(datasets)
    data = next(x for x in root.iter() if x.tag.split("}")[-1] == "data")
    old = next((x for x in data if x.tag.split("}")[-1] == name), None)
    at = list(data).index(old) if old is not None else 0
    if old is not None:
        data.remove(old)
    data.insert(at, _element(form))
    return ET.tostring(root, encoding="utf-8")


class Live:
    def __init__(self, pdf: bytes, auto: dict | None = None, attachments: list | None = None, base: bytes | None = None):
        """`base`: formularul pe care se scrie, când nu e chiar `pdf` (la unul semnat, datele vin din `pdf`)."""
        self.pdf = pdf
        self.template, self.datasets = xfafill.parts(pdf)
        if base is not None:
            self.template = xfafill.parts(base)[0]
        tree = template_json(self.template)
        self.name = tree["a"].get("name", "form1")
        self.lock = threading.RLock()
        self.used = time.time()
        self.question = None
        self.proc = subprocess.Popen(**xfascript.sandboxed(ENGINE, "--stack-size=4000"), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.first = self.send({"op": "open", "tree": tree, "data": new_labels(form_data(self.datasets, self.name), self.template), "auto": auto,
                                "attachments": attachments or [], "want": ["view"]})

    def send(self, req: dict) -> dict:
        """Răspunsul la cerere; {"ask": întrebarea} când un script așteaptă omul (răspunsul vine prin answer())."""
        with self.lock:
            if self.question:
                raise LiveError("Formularul așteaptă un răspuns la întrebarea deschisă.")
            return self._talk(req)

    def answer(self, value) -> dict:
        with self.lock:
            if not self.question:
                raise LiveError("Formularul nu a întrebat nimic.")
            self.question = None
            return self._talk({"answer": value})

    def _talk(self, obj: dict) -> dict:
        self.used = time.time()
        while True:
            try:
                self.proc.stdin.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
            except OSError:
                line = b""
            if not line:
                raise LiveError("Motorul formularului s-a oprit. Deschide din nou documentul.")
            r = json.loads(line)
            q = r.get("ask")
            if q and q.get("kind") == "get":     # nomenclatorul: îl cerem noi, nu omul
                obj = {"answer": nomenclator(q["url"])}
                continue
            if q:
                self.question = q
            return r

    def close(self):
        try:
            self.proc.kill()
        except OSError:
            pass


def nomenclator(url: str) -> str:
    if not NOMENCLATOR.match(url):
        return ""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
            return r.read(5_000_000).decode("utf-8", "replace")
    except OSError:
        return ""


# ---------- PDF-ul: pentru desenat (cu starea formularului) și cel salvat ----------

def base_of(pdf: bytes) -> bytes:
    """Formularul de dinainte de completare: la o copie făcută de noi, /FxBase spune unde se termina originalul."""
    m = re.findall(rb"/FxBase (\d+)", pdf)
    n = int(m[-1]) if m else 0
    return pdf[:n] if 0 < n < len(pdf) and b"%%EOF" in pdf[max(0, n - 64):n] else pdf


def unsigned(pdf: bytes) -> bytes | None:
    """Formularul din care pornește completarea. La un PDF semnat: ultima lui variantă dinainte de semnătură (Adobe scrie
    semnătura, uneori și paginile „tipărite”, după formularul ANAF, care rămâne întreg la început). None = nu există."""
    import fitz

    import fx_sign
    import xfaview

    def form(part: bytes) -> bool:
        try:
            with fitz.open(stream=part, filetype="pdf") as d:
                return xfaview.needs(d) and not fx_sign.is_signed(d)
        except Exception:      # o bucată care nu e un PDF întreg
            return False

    base = base_of(pdf)
    if form(base):
        return base
    for m in reversed(list(re.finditer(rb"%%EOF[\r\n]*", base))):
        if m.end() < len(base) and form(base[:m.end()]):
            return base_of(base[:m.end()])
    return None


@functools.lru_cache(maxsize=64)
def _can_fill(path: str, _mtime: int, _size: int) -> bool:
    return unsigned(Path(path).read_bytes()) is not None


def can_fill(path: str) -> bool:
    """Formularul se poate completa aici (cel semnat: o copie a lui, nesemnată)."""
    st = Path(path).stat()
    return _can_fill(str(path), st.st_mtime_ns, st.st_size)


def ours(pdf: bytes) -> bool:
    return len(base_of(pdf)) < len(pdf)


def attachments_of(pdf: bytes) -> list:
    import base64

    import fitz
    out = []
    with fitz.open(stream=pdf, filetype="pdf") as d:
        for i in range(d.embfile_count()):
            info, data = d.embfile_info(i), d.embfile_get(i)
            item = {"name": info.get("filename") or info.get("name") or f"fisier{i + 1}", "size": len(data)}
            try:
                item["text"] = data.decode("utf-8")
            except UnicodeDecodeError:
                item["b64"] = base64.b64encode(data).decode("ascii")
            out.append(item)
    return out


def build(base: bytes, datasets: bytes, files: list | None = None, state: dict | None = None) -> bytes:
    """`base` + o actualizare incrementală: datele noi, fișierele atașate (files) și, pentru desenat, starea (fxstate).

    Pachetul „form” (starea salvată de Adobe pentru datele vechi) iese din formular: Adobe o reface din scripturi."""
    import base64
    import mimetypes

    from pyhanko.pdf_utils import embed, generic
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

    w = IncrementalPdfFileWriter(io.BytesIO(base), strict=False)

    def stream(data: bytes):
        st = generic.StreamObject(stream_data=data)
        st.compress()
        return w.add_object(st)

    af_ref = w.root.raw_get("/AcroForm")
    af = af_ref.get_object()
    xfa = af["/XFA"]
    if not isinstance(xfa, generic.ArrayObject):
        raise LiveError("Formularul e făcut altfel decât cele ale ANAF și nu poate fi completat aici.")
    pairs = [(str(xfa[i]), xfa.raw_get(i + 1)) for i in range(0, len(xfa) - 1, 2) if str(xfa[i]) != "form"]
    if not any(k == "datasets" for k, _v in pairs):
        pairs.insert(len(pairs) - 1, ("datasets", None))
    if state is not None:
        pairs.insert(len(pairs) - 1, ("fxstate", stream(json.dumps(state, ensure_ascii=False).encode("utf-8"))))
    new = generic.ArrayObject()
    for k, v in pairs:
        new.append(generic.pdf_string(k))
        new.append(stream(datasets) if k == "datasets" else v)
    af[generic.NameObject("/XFA")] = new
    if isinstance(af_ref, generic.IndirectObject):
        w.mark_update(af_ref)
    if files is not None:
        tree = generic.ArrayObject()
        for f in sorted(files, key=lambda f: f["name"]):
            data = base64.b64decode(f["b64"]) if f.get("b64") else (f.get("text") or "").encode("utf-8")
            kind = "text/xml" if f["name"].lower().endswith(".xml") else mimetypes.guess_type(f["name"])[0] or "application/octet-stream"
            spec = embed.FileSpec(file_spec_string=f.get("file") or f["name"], file_name=f.get("file") or f["name"],
                                  embedded_data=embed.EmbeddedFileObject.from_file_data(w, data=data, mime_type=kind))
            tree.append(generic.pdf_string(f["name"]))
            tree.append(w.add_object(spec.as_pdf_object()))
        names = w.root["/Names"] if "/Names" in w.root else {}
        fresh = generic.DictionaryObject({k: names.raw_get(k) for k in names})
        fresh[generic.NameObject("/EmbeddedFiles")] = generic.DictionaryObject({generic.NameObject("/Names"): tree})
        w.root[generic.NameObject("/Names")] = fresh
        w.root[generic.NameObject("/FxBase")] = generic.NumberObject(len(base))
    w.update_root()
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# ---------- sesiunile deschise în editor ----------

SESSIONS: dict[str, "Session"] = {}
_LOCK = threading.Lock()


class Session:
    def __init__(self, path: str):
        import secrets
        self.path = Path(path)
        raw = self.path.read_bytes()
        self.base = unsigned(raw)
        if self.base is None:
            raise LiveError("PDF-ul semnat nu mai are în el formularul nesemnat, deci nu se poate completa.")
        self.signed = b"/ByteRange" in raw[len(self.base):]
        self.id = secrets.token_hex(8)
        self.live = Live(raw, attachments=attachments_of(raw), base=self.base)
        self.data, self.state, self.version = None, {}, 0
        self.dirty = False

    def take(self, r: dict) -> dict:
        """Răspunsul pentru pagină: datele și starea rămân aici; pagina primește câmpurile și ce s-a schimbat."""
        if "ask" in r:
            return {"ok": True, "id": self.id, "ask": r["ask"]}
        if r.get("data"):
            self.data, self.state, self.version = r.pop("data"), r.pop("state", {}), self.version + 1
        self.dirty = self.dirty or bool(r["changed"])
        if r.get("log"):
            import sys
            print("formular:", *r["log"][:10], sep="\n  ", file=sys.stderr)
        return {"ok": True, "id": self.id, "version": self.version, "error": r.get("error"), "dirty": self.dirty,
                **{k: r[k] for k in ("view", "touched", "focus", "actions", "attachments") if k in r}}

    def drawing(self) -> bytes:
        return build(self.base, datasets_with(self.live.datasets, self.live.name, self.data), state=self.state)

    def save(self, r: dict) -> Path:
        """Scrie copia completată lângă original. `r`: răspunsul motorului cu data și files."""
        files = [f for f in r["files"] if f.get("text") is not None or f.get("b64")]
        pdf = build(self.base, datasets_with(self.live.datasets, self.live.name, r["data"]), files=files)
        stem = re.sub(r"([_ ](completat|validat|semnat|signed))+$", "", self.path.stem, flags=re.I)
        done = any(f["name"].lower().endswith(".xml") for f in files)
        target = self.path.with_name(f"{stem}_{'validat' if done else 'completat'}.pdf")
        n = 2
        # copia unui PDF semnat nu înlocuiește nimic: lângă el poate fi chiar copia din care a fost semnat
        while target.exists() and (self.signed or not _replaceable(target)):
            target = target.with_name(f"{stem}_{'validat' if done else 'completat'} ({n}).pdf")
            n += 1
        tmp = target.with_name(f".{target.stem}.tmp.pdf")
        tmp.write_bytes(pdf)
        tmp.replace(target)
        self.dirty = False
        return target


def _replaceable(p: Path) -> bool:
    """O copie făcută de noi și nesemnată se poate suprascrie; orice altceva, nu."""
    raw = p.read_bytes()
    return ours(raw) and b"/ByteRange" not in raw[len(base_of(raw)):]


def open_session(path: str) -> dict:
    with _LOCK:
        for k, s in list(SESSIONS.items()):
            if time.time() - s.live.used > KEEP:
                SESSIONS.pop(k).live.close()
    s = Session(path)
    SESSIONS[s.id] = s
    return {**s.take(s.live.first), "name": s.path.name}


def get(sid: str) -> "Session":
    s = SESSIONS.get(sid or "")
    if s is None:
        raise LiveError("Formularul s-a închis. Deschide-l din nou.")
    return s


def request(b: dict) -> dict:
    """POST /api/xfa: {op: open | event | answer | save | close, ...}."""
    op = b.get("op")
    if op == "open":
        return open_session(b["path"])
    s = get(b.get("id"))
    if op == "close":
        SESSIONS.pop(s.id, None)
        s.live.close()
        return {"ok": True}
    if op == "answer":
        r = s.live.answer(b.get("value"))
    elif op == "event":
        r = s.live.send({"op": "event", "type": b["type"], "path": b.get("path"), "value": b.get("value"), "want": ["layout"]})
    elif op == "save":
        r = s.live.send({"op": "event", "type": "preSave", "want": ["data", "files"]})
    else:
        raise LiveError("Cerere necunoscută.")
    if "files" in r:                      # salvarea, direct sau după răspunsul la o întrebare din preSave
        return {"ok": True, "id": s.id, "out": str(s.save(r))}
    return s.take(r)


def close_all():
    for s in SESSIONS.values():
        s.live.close()
