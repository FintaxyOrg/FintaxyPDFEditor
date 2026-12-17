"""„Șterge semnătura” (clic dreapta pe o semnătură, ca „Clear Signature” din Adobe).

Reguli:
- se șterge doar o semnătură pe care o deții: certificatul ei e conectat în calculator acum (buletinul în cititor,
  tokenul sau stick-ul FintaxySign; un certificat ținut în Windows e mereu „conectat”);
- doar ultima semnătură: una mai veche se șterge după ce se șterg cele de după ea, altfel s-ar strica;
- originalul rămâne neatins: rezultatul e o copie „_fara_semnatura” lângă el.

Semnăturile se pun prin actualizare incrementală, deci fișierul de dinainte de semnare e chiar începutul lui:
copia e acel început, octet cu octet (formularul XFA, XML-ul atașat și semnăturile mai vechi rămân exact cum erau).
Dacă semnătura nu are o versiune de dinainte în fișier (semnat dintr-o bucată), golim câmpul și rescriem fișierul;
asta merge doar când e singura semnătură.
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
        # versiunea de dinainte trebuie să fie un PDF întreg, cu semnăturile vechi neatinse
        rest = signatures_of(before)
        if len(rest) != len(sigs) - 1:
            cut = 0
    if cut:
        out.write_bytes(before)
    else:
        if len(sigs) != 1:
            raise Refused("Semnătura nu are o versiune de dinainte în fișier; o pot șterge doar dacă e singura.")
        with fitz.open(path) as doc:
            for page in doc:
                for w in page.widgets(types=[fitz.PDF_WIDGET_TYPE_SIGNATURE]):
                    if (w.field_name or "") == sig["field"]:
                        doc.xref_set_key(w.xref, "V", "null")
                        doc.xref_set_key(w.xref, "AP", "null")
            doc.save(str(out), garbage=1, deflate=True)
    return {"out": str(out), "name": sig["name"]}


def signatures_of(data: bytes) -> list:
    try:
        r = PdfFileReader(io.BytesIO(data), strict=False)
        return list(r.embedded_signatures)
    except Exception:
        return []
