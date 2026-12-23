"""Versiunea formularului ANAF (`universalCode`) în datele unui formular XFA, înainte de semnare.

Butonul „Validare” al formularelor ANAF (în Adobe) scrie în datele formularului câmpul ascuns `universalCode`
(ex. D112_A7.2.4, D300_A12.0.2, D301_A2.0.4). Serverul ANAF citește de acolo versiunea formularului. Dacă lipsește,
respinge depunerea cu „Fisierul depus nu este un document valid - Versiunea formularului nu este corecta”.
Așa s-a întâmplat la un D112 din SAGA Web, semnat aici, pe 25.11.2026. PDF-urile scoase de SAGA Web sunt completate
fără Adobe, deci nu au câmpul. Validatorul ANAF de pe calculator (DUKIntegrator -v pe PDF) arată același lucru:
„Tipul declaratiei (D112) nu corespunde cu cel din PDF ()”.

Tot înainte de semnare se scot câmpurile GOALE care strică PDF-ul semnat: `<cifS/>` (CIF-ul succesorului), pe care
Adobe îl scrie gol în orice formular salvat (D300 în Antet, D112 în sfmIdentif). Nesemnat, PDF-ul trece validatorul
ANAF; după orice semnătură, validatorul nu mai citește datele: „Eroare structura PDF”, „Exista diferente la
urmatoarele campuri: an, luna, sumaControl” și „Tipul declaratiei (D300) nu corespunde cu cel din PDF ()”, deși
versiunea e acolo. Așa a pățit un D300 trecut prin VALIDARE în Adobe și semnat (CROC TEHNIC 11.2026, 17.12.2026).
Fără câmpul gol, același PDF semnat trece validatorul. Un câmp gol nu spune nimic, deci declarația rămâne aceeași.

Valoarea e cea pe care o scrie formularul însuși: cea mai nouă dintre atribuirile `universalCode.rawValue="…"` din
scripturile lui. La D112 e A7.2.4, deși valoarea implicită a câmpului e A7.2.5; ANAF a primit A7.2.4. Dacă scripturile
nu o scriu (D300), se ia valoarea implicită a câmpului. Câmpul se adaugă doar când lipsește sau e gol; restul datelor
rămân octet cu octet la fel.

Un grup poate apărea de mai multe ori în date. D101 are două `codF1`: primul gol, al doilea cu versiunea, și ANAF le
primește așa. De aceea versiunea se caută în toate grupurile cu același nume și lipsește doar dacă nu e în niciunul.
"""
import html
import re
import xml.etree.ElementTree as ET

FIELD = "universalCode"
EMPTY_FIELDS = ("cifS",)  # câmpuri goale care strică PDF-ul semnat la validatorul ANAF (vezi sus)
_EMPTY = re.compile(rb"<(?:" + b"|".join(f.encode() for f in EMPTY_FIELDS) + rb")\s*(?:/>|>\s*</(?:"
                    + b"|".join(f.encode() for f in EMPTY_FIELDS) + rb")\s*>)")


def empty_fields(datasets: bytes) -> int:
    """Câte câmpuri goale de scos are în date (`<cifS/>`)."""
    return len(_EMPTY.findall(datasets))


def drop_empty(datasets: bytes) -> bytes:
    """Datele fără câmpurile goale știute; restul rămâne octet cu octet la fel."""
    return _EMPTY.sub(b"", datasets)
_ASSIGN = re.compile(r"\buniversalCode\s*\.\s*rawValue\s*=\s*[\"']([^\"']+)[\"']")


def _tag(e) -> str:
    return e.tag.split("}")[-1] if isinstance(e.tag, str) else ""


def _version_key(code: str):
    return tuple(int(n) for n in re.findall(r"\d+", code.rsplit("_", 1)[-1]))


def _bind(node):
    return next((c for c in node if _tag(c) == "bind"), None)


def expected(template: bytes) -> dict | None:
    """{"path": ["frmMAIN", "universalCode"], "value": "D112_A7.2.4"} sau None: formularul nu are câmpul."""
    try:
        root = ET.fromstring(template)
    except ET.ParseError:
        return None
    found = []

    def walk(node, path):
        for c in node:
            t = _tag(c)
            if t in ("pageSet", "proto"):
                continue
            b = _bind(c)
            unbound = b is not None and b.get("match") == "none"
            if t == "field":
                if c.get("name") == FIELD and not unbound:
                    found.append((c, path))
            elif t in ("subform", "subformSet", "area", "exclGroup"):
                # un subformular cu nume e un grup în date; fără nume sau cu bind="none" e „transparent”
                walk(c, path + [c.get("name")] if c.get("name") and not unbound and t == "subform" else path)

    walk(root, [])
    if len(found) != 1:
        return None
    field, path = found[0]
    b = _bind(field)
    if b is not None and b.get("match") == "dataRef":
        ref = (b.get("ref") or "").strip()
        if not ref.startswith("$."):  # alt fel de legare decât relativă la subformular: nu ghicim
            return None
        path = path + [p for p in re.sub(r"\[\d+\]", "", ref[2:]).split(".") if p]
    else:
        path = path + [FIELD]
    text = html.unescape(template.decode("utf-8", "replace"))
    assigned = set(_ASSIGN.findall(text))
    if assigned:
        value = max(assigned, key=_version_key)
    else:
        v = next((c for c in field if _tag(c) == "value"), None)
        value = next(("".join(x.itertext()).strip() for x in (v if v is not None else []) if _tag(x) == "text"), "")
    if not value or not path:
        return None
    return {"path": path, "value": value}


def _data_root(datasets: bytes, top: str):
    root = ET.fromstring(datasets)
    data = next((e for e in root.iter() if _tag(e) == "data"), None)
    if data is None:
        return None
    return next((c for c in data if _tag(c) == top), None)


def _deepest(root, path: list) -> tuple:
    """(nodurile, câte nume din cale sunt găsite), căutând în toate grupurile cu același nume, nu doar în primul."""
    nodes, depth = [root], 1
    for name in path[1:]:
        below = [c for n in nodes for c in n if _tag(c) == name]
        if not below:
            break
        nodes, depth = below, depth + 1
    return nodes, depth


def current(datasets: bytes, path: list) -> str | None:
    """Prima valoare completată din date (\"\" = câmp gol sau lipsă peste tot). None: datele nu sunt ale acestui
    formular."""
    try:
        node = _data_root(datasets, path[0])
    except ET.ParseError:
        return None
    if node is None:
        return None
    nodes, depth = _deepest(node, path)
    if depth < len(path):
        return ""
    return next((v for v in ((n.text or "").strip() for n in nodes) if v), "")


def add(datasets: bytes, path: list, value: str) -> bytes:
    """Datele cu câmpul completat. Inserat ca text în datele existente (restul rămâne identic)."""
    node = _data_root(datasets, path[0])
    if node is None:
        raise ValueError("Datele formularului nu au grupul " + path[0])
    _, depth = _deepest(node, path)
    leaf = f"<{path[-1]}>{_esc(value)}</{path[-1]}>"
    if depth == len(path):  # câmpul există, dar e gol: <universalCode/> sau <universalCode></universalCode>
        pat = re.compile(rb"<" + path[-1].encode() + rb"\s*(/>|>\s*</" + path[-1].encode() + rb"\s*>)")
        hits = pat.findall(datasets)
        if len(hits) != 1:
            raise ValueError("Câmpul gol apare de mai multe ori în date; nu îl completez la ghici.")
        return pat.sub(leaf.encode(), datasets, count=1)
    frag = leaf
    for name in reversed(path[depth:-1]):
        frag = f"<{name}>{frag}</{name}>"
    anc = path[depth - 1].encode()
    close = re.compile(rb"</(?:\w+:)?" + anc + rb"\s*>")
    empty = re.compile(rb"<((?:\w+:)?" + anc + rb")(\s[^<>]*?)?\s*/>")
    if len(close.findall(datasets)) == 1 and not empty.search(datasets):
        m = close.search(datasets)
        return datasets[:m.start()] + frag.encode() + datasets[m.start():]
    if not close.search(datasets) and len(empty.findall(datasets)) == 1:
        m = empty.search(datasets)
        return (datasets[:m.start()] + b"<" + m.group(1) + (m.group(2) or b"") + b">" + frag.encode()
                + b"</" + m.group(1) + b">" + datasets[m.end():])
    raise ValueError(f"Grupul {path[depth - 1]} apare de mai multe ori în date; nu adaug versiunea la ghici.")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _packets(arr):
    """[(nume, index_în_listă_al_fluxului)] din lista /XFA."""
    out = []
    for i in range(0, len(arr) - 1, 2):
        out.append((str(arr[i]), i + 1))
    return out


def needed(path: str) -> dict | None:
    """Pentru un PDF: {"path", "value"} dacă formularul ANAF n-are versiunea în date (o completăm la semnare)."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    try:
        with open(path, "rb") as f:
            r = PdfFileReader(f, strict=False)
            return _needed_in(r.root)
    except Exception:  # noqa: BLE001  - nu e un formular XFA citibil: nu avem ce completa
        return None


def inspect(path: str) -> dict | None:
    """Pentru explicarea erorilor validatorului pe un PDF (semnat sau nu): {"version": valoarea din date ("" = lipsă),
    "empty": câte câmpuri goale de felul `<cifS/>`}. None: nu e un formular ANAF citibil."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    try:
        with open(path, "rb") as f:
            root = PdfFileReader(f, strict=False).root
            af = root.get("/AcroForm")
            arr = af.get_object().get("/XFA") if af is not None else None
            if arr is None or not hasattr(arr.get_object(), "__len__"):
                return None
            arr = arr.get_object()
            streams = {name: arr[i].get_object() for name, i in _packets(arr)}
            want = expected(streams["template"].data) if "template" in streams else None
            if not want or "datasets" not in streams:
                return None
            data = streams["datasets"].data
            return {"version": current(data, want["path"]) or "", "empty": empty_fields(data)}
    except Exception:  # noqa: BLE001
        return None


def _signed(af) -> bool:
    """Are deja o semnătură? Atunci datele nu se mai ating: o schimbare după semnare ar strica semnătura existentă."""
    stack = list(af.get("/Fields") or [])
    while stack:
        f = stack.pop().get_object()
        if f.get("/FT") == "/Sig" and f.get("/V") is not None:
            return True
        stack.extend(f.get("/Kids") or [])
    return False


def _plan(root) -> dict | None:
    """Ce e de făcut înainte de semnare: {"version": {"path", "value"} sau None, "empty": câte câmpuri goale}.
    None: nu e un formular XFA nesemnat, sau nu e nimic de făcut."""
    af = root.get("/AcroForm")
    if af is None:
        return None
    af = af.get_object()
    if _signed(af):
        return None
    arr = af.get("/XFA")
    if arr is None or not hasattr(arr.get_object(), "__len__"):
        return None
    arr = arr.get_object()
    streams = {name: arr[i].get_object() for name, i in _packets(arr)}
    if "template" not in streams or "datasets" not in streams:
        return None
    data = streams["datasets"].data
    want = expected(streams["template"].data)
    have = current(data, want["path"]) if want else None
    version = want if want and have == "" else None
    empty = empty_fields(data) if want else 0  # doar la formularele ANAF (cu versiune în șablon)
    if not version and not empty:
        return None
    return {"version": version, "empty": empty}


def _needed_in(root) -> dict | None:
    plan = _plan(root)
    return plan["version"] if plan else None


def fix(w) -> str | None:
    """În scriitorul incremental pyHanko `w` (înaintea semnăturii): completează versiunea formularului dacă lipsește
    și scoate câmpurile goale care strică PDF-ul semnat (`<cifS/>`). Întoarce versiunea pusă sau None."""
    from pyhanko.pdf_utils import generic

    try:
        plan = _plan(w.root)
    except Exception:  # noqa: BLE001
        return None
    if not plan:
        return None
    want = plan["version"]
    af_ref = w.root.raw_get("/AcroForm")
    af = af_ref.get_object()
    xfa_ref = af.raw_get("/XFA")
    arr = xfa_ref.get_object()
    idx = next(i for name, i in _packets(arr) if name == "datasets")
    old = arr[idx].get_object()
    data = old.data
    if want:
        data = add(data, want["path"], want["value"])
    if plan["empty"]:
        data = drop_empty(data)
    new = generic.StreamObject(stream_data=data)
    new.compress()
    arr[idx] = w.add_object(new)
    if isinstance(xfa_ref, generic.IndirectObject):
        w.mark_update(xfa_ref)
    elif isinstance(af_ref, generic.IndirectObject):
        w.mark_update(af_ref)
    else:
        w.update_root()
    return want["value"] if want else None
