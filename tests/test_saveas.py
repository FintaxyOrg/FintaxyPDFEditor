"""„Salvează ca” (/api/saveas): copia documentului deschis, modificările scrise în fișierul ales, renunțarea,
un .md salvat ca PDF. Fereastra Windows e înlocuită de FX_TEST_SAVEAS (calea aleasă; "" = omul a renunțat).

  python tests/test_saveas.py [FOLDER]
"""
import json
import os
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
folder = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="pdfsign-saveas-"))
PORT = "8794"
os.environ["FX_STATE"] = str(folder / "state")
os.environ["FX_TOKEN"] = "test"
os.environ["FX_PORT"] = PORT
os.environ["FX_NO_COMPONENTS"] = "1"
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
(folder / "state").mkdir(parents=True, exist_ok=True)

import fitz  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{str(detail)[:300]}]" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)
    return bool(ok)


def api(path, body=None, q=None):
    url = f"http://127.0.0.1:{PORT}/api/{path}?" + urllib.parse.urlencode({"t": "test", **(q or {})})
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"ok": False, **json.loads(e.read())}


def text_of(pdf):
    with fitz.open(pdf) as d:
        return "\n".join(p.get_text() for p in d).replace("\xa0", " ")


def main():
    import editor_server
    import make_fixtures

    f = make_fixtures.make(folder / "docs")
    (folder / "semnaturi").mkdir(exist_ok=True)
    srv = editor_server.make_server(str(folder / "semnaturi"), standalone=True)
    editor_server.CLIENTS["dev"] = 9e12
    threading.Thread(target=editor_server.run, args=(srv,), daemon=True).start()
    doc = f["doc"]
    before = doc.read_bytes()
    out = folder / "alt folder"
    out.mkdir(exist_ok=True)
    listing = lambda: sorted(p.name for p in doc.parent.iterdir())  # noqa: E731
    start = listing()

    print("== fără modificări: o copie ==")
    os.environ["FX_TEST_SAVEAS"] = str(out / "Contract copie.pdf")
    r = api("saveas", {"path": str(doc), "items": []})
    check("întoarce fișierul ales", r.get("ok") and Path(r.get("out", "")) == out / "Contract copie.pdf", r)
    check("copia e identică cu documentul", (out / "Contract copie.pdf").read_bytes() == before)

    print("== cu modificări: se scriu în fișierul ales ==")
    os.environ["FX_TEST_SAVEAS"] = str(out / "Contract cu text.pdf")
    item = {"type": "text", "page": 1, "x": 80, "y": 90, "fs": 14, "text": "Rând pus în editor", "color": "#141720", "bold": False}
    r = api("saveas", {"path": str(doc), "items": [item]})
    check("întoarce fișierul ales", r.get("ok") and Path(r.get("out", "")) == out / "Contract cu text.pdf", r)
    check("fișierul nou are textul pus", "Rând pus în editor" in text_of(out / "Contract cu text.pdf"))
    check("originalul e neatins", doc.read_bytes() == before)
    check("lângă original nu apare nimic (nici _editat.pdf)", listing() == start, listing())
    check("editorul deschide fișierul nou", len(api("doc", q={"path": str(out / "Contract cu text.pdf")}).get("pages", [])) == 3)

    print("== peste un fișier existent ==")
    os.environ["FX_TEST_SAVEAS"] = str(out / "Contract copie.pdf")
    r = api("saveas", {"path": str(out / "Contract cu text.pdf"), "items": []})
    check("îl înlocuiește", r.get("ok") and "Rând pus în editor" in text_of(out / "Contract copie.pdf"), r)
    r = api("saveas", {"path": str(out / "Contract copie.pdf"), "items": []})
    check("același fișier ca destinație, fără modificări: rămâne întreg", r.get("ok") and "Rând pus în editor" in text_of(out / "Contract copie.pdf"), r)
    r = api("saveas", {"path": str(out / "Contract copie.pdf"), "items": [{**item, "y": 140, "text": "Al doilea rând"}]})
    t = text_of(out / "Contract copie.pdf")
    check("același fișier ca destinație, cu modificări: se scriu în el", r.get("ok") and "Al doilea rând" in t and "Rând pus în editor" in t, r)

    print("== renunțare ==")
    os.environ["FX_TEST_SAVEAS"] = ""
    n = len(list(out.iterdir()))
    r = api("saveas", {"path": str(doc), "items": [item]})
    check("întoarce «renunțat», fără eroare", r.get("ok") and r.get("cancelled"), r)
    check("nu scrie nimic", len(list(out.iterdir())) == n and listing() == start)

    print("== un .md salvat ca PDF ==")
    md = doc.parent / "nota.md"
    pv = api("doc", q={"path": str(md)})
    os.environ["FX_TEST_SAVEAS"] = str(out / "nota.pdf")
    r = api("saveas", {"path": pv["path"], "items": []})
    check("scrie PDF-ul de citit în locul ales", r.get("ok") and "Test Markdown" in text_of(out / "nota.pdf"), r)

    print("== un PDF semnat ==")
    import certsign
    os.environ["FX_TEST_PFX"] = str(f["pfx_ec"])
    os.environ["FX_TEST_PFX_PASS"] = make_fixtures.PFX_PASS
    res = certsign.sign_many("", [{"path": str(f["doc2"]), "place": None}])
    if check("PDF-ul de test se semnează", res and res[0].get("ok"), res):
        signed = Path(res[0]["out"])
        os.environ["FX_TEST_SAVEAS"] = str(out / "semnat copie.pdf")
        r = api("saveas", {"path": str(signed), "items": []})
        check("copia unui PDF semnat e identică (semnătura rămâne)", r.get("ok") and (out / "semnat copie.pdf").read_bytes() == signed.read_bytes(), r)
        r = api("saveas", {"path": str(signed), "items": [item]})
        check("cu modificări pe un PDF semnat: refuz cu mesaj", r.get("ok") is False and "semnătur" in r.get("error", ""), r)


if __name__ == "__main__":
    main()
    print()
    if FAILED:
        print(f"{len(FAILED)} TESTE PICATE: {FAILED}")
        sys.exit(1)
    print("SALVEAZĂ CA: TOATE TESTELE AU TRECUT")
