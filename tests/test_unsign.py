"""„Șterge semnătura” (bin/unsign.py): doar cu certificatul semnăturii conectat, doar ultima semnătură, într-o copie
egală octet cu octet cu fișierul de dinainte de semnare. Certificate de test (.pfx), nu cele din Windows.

  python tests/test_unsign.py [FOLDER]
"""
import io
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bin"), str(ROOT / "tests")]
import os  # noqa: E402

folder = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="pdfsign-unsign-"))
os.environ.setdefault("FX_STATE", str(folder / "state"))
import certsign  # noqa: E402
import make_fixtures  # noqa: E402
import unsign  # noqa: E402
from pyhanko.pdf_utils.reader import PdfFileReader  # noqa: E402

fails = []


def check(name, ok):
    print(("  ok    " if ok else "  FAIL  ") + name)
    if not ok:
        fails.append(name)


def sign(path, pfx):
    k = certsign.WinKey("", pfx=str(pfx), pfx_pass=make_fixtures.PFX_PASS)
    r = certsign.sign_many("", [{"path": str(path), "place": "auto"}], key=k)
    assert r[0]["ok"], r
    return Path(r[0]["out"])


def thumb(pfx):
    os.environ["FX_TEST_PFX"], os.environ["FX_TEST_PFX_PASS"] = str(pfx), make_fixtures.PFX_PASS
    try:
        return unsign._test_thumbs()
    finally:
        del os.environ["FX_TEST_PFX"]


def refused(path, field, have):
    try:
        unsign.clear(str(path), field, have)
        return ""
    except unsign.Refused as err:
        return str(err)


f = make_fixtures.make(folder / "docs")
A, B = thumb(f["pfx_rsa"]), thumb(f["pfx_ec"])
doc = Path(f["doc"])
one = sign(doc, f["pfx_rsa"])
one_bytes = one.read_bytes()
two = sign(shutil.copy(one, folder / "doua.pdf"), f["pfx_ec"])
s = unsign.signatures(str(two))
check("două semnături, în ordine", [x["name"] for x in s] == ["TEST SEMNATAR RSA", "TEST SEMNATAR EC"])
check("fără certificat conectat: refuz", "O poți șterge doar cu certificatul" in refused(two, s[1]["field"], set()))
check("cu certificatul altcuiva: refuz", "TEST SEMNATAR EC" in refused(two, s[1]["field"], A))
check("nu ultima: refuz", "Șterge-o întâi" in refused(two, s[0]["field"], A | B))
r = unsign.clear(str(two), s[1]["field"], B)
out = Path(r["out"])
check("copia are numele _fara_semnatura", out.name == "doua_fara_semnatura.pdf" and two.exists())
check("copia = fișierul de dinainte, octet cu octet", out.read_bytes() == one_bytes)
from pyhanko.sign.validation import validate_pdf_signature  # noqa: E402
left = PdfFileReader(io.BytesIO(out.read_bytes())).embedded_signatures
check("semnătura de dinainte rămâne validă", len(left) == 1 and validate_pdf_signature(left[0]).intact)
r2 = unsign.clear(str(out), s[0]["field"], A)
check("și prima se șterge: PDF-ul de la început", Path(r2["out"]).read_bytes() == doc.read_bytes())
check("numele nu se dublează", Path(r2["out"]).name == "doua_fara_semnatura_2.pdf")
xfa = shutil.copy(ROOT / "tests" / "data" / "d300_saga_gbtest.pdf", folder / "d300.pdf")
sx = sign(xfa, f["pfx_ec"])
rx = unsign.clear(str(sx), unsign.signatures(str(sx))[0]["field"], B)
check("declarație ANAF: înapoi exact la formularul nesemnat", Path(rx["out"]).read_bytes() == Path(xfa).read_bytes())

print("\nȘTERGE SEMNĂTURA: " + ("TOATE TESTELE AU TRECUT" if not fails else f"{len(fails)} AU PICAT"))
sys.exit(1 if fails else 0)
