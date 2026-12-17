"""„Șterge semnătura” (clic dreapta pe o semnătură, ca „Clear Signature” din Adobe).

Reguli:
- se șterge doar o semnătură pe care o deții: certificatul ei e conectat în calculator acum (buletinul în cititor,
  tokenul sau stick-ul FintaxySign; un certificat ținut în Windows e mereu „conectat”);
- doar ultima semnătură: una mai veche se șterge după ce se șterg cele de după ea, altfel s-ar strica;
- originalul rămâne neatins: rezultatul e o copie „_fara_semnatura” lângă el.

Semnăturile se pun prin actualizare incrementală, deci fișierul de dinainte de semnare e de obicei chiar începutul
lui: copia e acel început, octet cu octet (formularul XFA, XML-ul atașat și semnăturile mai vechi rămân exact cum erau).
DAR Adobe pune în aceeași actualizare și ce s-a schimbat înainte de semnare (VALIDARE, datele completate, paginile
desenate): acolo începutul fișierului e formularul de dinainte de Adobe, de exemplu cel gol din SAGA (17.12.2026, un
D300 validat și semnat în Adobe ieșea „fără semnătură” gol). De aceea tăiem doar dacă versiunea de dinainte are
același conținut (pagini, texte, câmpuri, datele XFA; ce scrie PDF Sign însuși la semnare, versiunea formularului și
câmpurile goale `<cifS/>`, nu contează). Altfel golim câmpul semnăturii printr-o actualizare incrementală: datele
rămân toate, la fel drepturile de completare din Adobe Reader (UR3); merge doar când e singura semnătură.
"""
import hashlib
import io
import os
import re
from pathlib import Path

import fitz
from pyhanko.pdf_utils.reader import PdfFileReader

import fx_sign


class Refused(RuntimeError):
    """Semnătura nu se poate șterge; mesajul e pentru om."""


def _who(cert) -> str:
    try:
        return cert.subject.native.get("common_name") or cert.subject.human_friendly
    except Exception:
        return "alt semnatar"


def signatures(path: str) -> list:
    """Semnăturile digitale din PDF, în ordinea în care s-au pus: [{field, name, thumb, end, start}].
    end = unde se termină partea semnată; start = unde începe semnătura (ByteRange[1])."""
    data = Path(path).read_bytes()
    out = []
    r = PdfFileReader(io.BytesIO(data), strict=False)
    for s in r.embedded_signatures:
        br = list(s.sig_object["/ByteRange"])
        cert = s.signer_cert
        out.append({"field": s.field_name or "", "name": _who(cert), "thumb": hashlib.sha1(cert.dump()).hexdigest().upper(),
                    "start": int(br[1]), "end": int(br[2]) + int(br[3])})
    out.sort(key=lambda x: x["end"])
    return out


def _test_thumbs() -> set:
    """Certificatul de test al testelor (FX_TEST_PFX) contează ca un stick conectat."""
    pfx = os.environ.get("FX_TEST_PFX", "")
    if not pfx:
        return set()
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs12
    _, cert, _ = pkcs12.load_key_and_certificates(Path(pfx).read_bytes(), (os.environ.get("FX_TEST_PFX_PASS") or "").encode() or None)
    return {hashlib.sha1(cert.public_bytes(Encoding.DER)).hexdigest().upper()} if cert else set()


def held() -> set:
    """Amprentele certificatelor pe care omul le are acum: cu cheie privată și cu cardul conectat."""
    thumbs = _test_thumbs()
    if thumbs:
        return thumbs  # în teste nu ne uităm la certificatele reale ale calculatorului
    import certsign
    return {c["thumb"].upper() for c in certsign.list_certs(fresh=True)
            if not c.get("absent") and not c.get("pending")}


def _previous(data: bytes, start: int) -> int:
    """Unde se termină versiunea fișierului de dinainte de semnătura care începe la `start` (0 = nu există)."""
    end = 0
    for m in re.finditer(rb"%%EOF[ \t]*(\r\n|\r|\n)?", data[:start]):
        end = m.end()
    return end


def _sig_boxes(data: bytes) -> dict:
    """{pagina: [dreptunghiurile casetelor de semnătură]}: aspectul unei semnături vizibile se citește ca text."""
    with fitz.open(stream=data, filetype="pdf") as doc:
        return {p.number: [w.rect for w in p.widgets(types=[fitz.PDF_WIDGET_TYPE_SIGNATURE])] for p in doc}


def _content(data: bytes, skip: dict | None = None) -> tuple:
    """Ce vede și ce trimite omul din PDF, fără semnături: pagini, textul lor (fără casetele de semnătură din `skip`),
    valorile câmpurilor (fără cele de semnătură) și datele formularului XFA (fără ce scrie PDF Sign la semnare:
    versiunea și câmpurile goale)."""
    import xml.etree.ElementTree as ET
    skip = skip or {}
    with fitz.open(stream=data, filetype="pdf") as doc:
        pages = tuple(tuple(w[4] for w in p.get_text("words")
                            if not any(fitz.Rect(w[:4]).intersects(r) for r in skip.get(p.number, [])))
                      for p in doc)
        fields = tuple(sorted((w.field_name or "", str(w.field_value)) for p in doc for w in p.widgets()
                              if w.field_type != fitz.PDF_WIDGET_TYPE_SIGNATURE))
        leaves: list = []
        arr = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/XFA")
        found = {n: int(x) for n, x in re.findall(r"\(([^)]*)\)\s*(\d+) 0 R", arr[1])} if arr[0] == "array" else {}
        for name in ("datasets", "form"):
            if name not in found:
                leaves.append((name, None))
                continue
            raw = doc.xref_stream(found[name])
            if name == "form":
                leaves.append((name, hashlib.sha1(raw).hexdigest()))
                continue
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                leaves.append((name, hashlib.sha1(raw).hexdigest()))
                continue
            def walk(e, path):
                kids = list(e)
                tag = e.tag.split("}")[-1]
                if not kids:
                    text = (e.text or "").strip()
                    if text and tag != "universalCode":
                        leaves.append(("/".join(path + [tag]), text))
                for c in kids:
                    walk(c, path + [tag])
            walk(root, [])
        return (len(pages), pages, fields, tuple(sorted(leaves, key=str)))


def _same_content(before: bytes, data: bytes) -> bool:
    try:
        skip = _sig_boxes(data)
        for page, boxes in _sig_boxes(before).items():
            skip.setdefault(page, []).extend(boxes)
        return _content(before, skip) == _content(data, skip)
    except Exception:  # noqa: BLE001 — nu putem compara: nu tăiem
        return False


def _clear_field(data: bytes, field: str) -> bytes:
    """Fișierul cu câmpul de semnătură golit, printr-o actualizare incrementală (tot ce era rămâne, inclusiv UR3)."""
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

    w = IncrementalPdfFileWriter(io.BytesIO(data), strict=False)
    af = w.root["/AcroForm"]
    hit = None
    stack = [(ref, "") for ref in af.get("/Fields") or []]
    while stack:
        ref, parent = stack.pop()
        obj = ref.get_object()
        t = obj.get("/T")
        name = (parent + "." if parent and t is not None else parent) + (str(t) if t is not None else "")
        if name == field and "/V" in obj:
            hit = (ref, obj)
            break
        stack.extend((k, name) for k in obj.get("/Kids") or [])
    if hit is None:
        raise Refused("Nu găsesc câmpul semnăturii în PDF.")
    ref, obj = hit
    sig_ref = obj.raw_get("/V")
    del obj["/V"]
    if "/AP" in obj:  # aspectul semnăturii (numele, data); widgetul fiu, dacă e separat, la fel
        del obj["/AP"]
    w.mark_update(ref)
    for kid in obj.get("/Kids") or []:
        k = kid.get_object()
        if "/AP" in k:
            del k["/AP"]
            w.mark_update(kid)
    perms = w.root.get("/Perms")
    if perms is not None and "/DocMDP" in perms.get_object():
        p = perms.get_object()
        if p.raw_get("/DocMDP") == sig_ref:
            del p["/DocMDP"]  # certificarea făcută de această semnătură; UR3 (drepturile Reader) rămâne
            if isinstance(w.root.raw_get("/Perms"), generic.IndirectObject):
                w.mark_update(w.root.raw_get("/Perms"))
            else:
                w.update_root()
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def target_for(path: str) -> Path:
    src = Path(path)
    stem = re.sub(r"(_semnat|_fara_semnatura)(_\d+)?$", "", src.stem)
    out = fx_sign.home_dir(src) / f"{stem}_fara_semnatura.pdf"
    i = 2
    while out.exists():
        out = out.with_name(f"{stem}_fara_semnatura_{i}.pdf")
        i += 1
    return out


def clear(path: str, field: str, have: set | None = None) -> dict:
    """Șterge semnătura din câmpul `field` într-o copie. Întoarce {out, name}; refuză cu Refused."""
    sigs = signatures(path)
    sig = next((s for s in sigs if s["field"] == field), None) if field else (sigs[-1] if len(sigs) == 1 else None)
    if not sig:
        raise Refused("Nu găsesc semnătura asta în PDF.")
    have = held() if have is None else have
    if sig["thumb"] not in have:
        raise Refused(f"Semnătura e a lui {sig['name']}. O poți șterge doar cu certificatul cu care s-a semnat: "
                      "conectează stick-ul, tokenul sau buletinul lui.")
    later = [s for s in sigs if s["end"] > sig["end"]]
    if later:
        raise Refused(f"După ea mai e semnătura lui {later[-1]['name']}. Șterge-o întâi pe aceea, altfel s-ar strica.")
    data = Path(path).read_bytes()
    out = target_for(path)
    cut = _previous(data, sig["start"])
    if cut:
        before = data[:cut]
        # versiunea de dinainte trebuie să fie un PDF întreg, cu semnăturile vechi neatinse și cu același conținut
        # (Adobe pune VALIDARE, datele și paginile în aceeași actualizare cu semnătura)
        rest = signatures_of(before)
        if len(rest) != len(sigs) - 1 or not _same_content(before, data):
            cut = 0
    if cut:
        out.write_bytes(before)
    else:
        if len(sigs) != 1:
            raise Refused("Semnătura nu are o versiune de dinainte în fișier; o pot șterge doar dacă e singura.")
        out.write_bytes(_clear_field(data, sig["field"]))
    return {"out": str(out), "name": sig["name"]}


def signatures_of(data: bytes) -> list:
    try:
        r = PdfFileReader(io.BytesIO(data), strict=False)
        return list(r.embedded_signatures)
    except Exception:
        return []
