"""Panoul „Atașamente”: listă, căutare, salvare, adăugare, ștergere; PDF obișnuit, formular ANAF, PDF semnat.

  python tests/test_attach.py
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pdfsign-attach-"))
os.environ.update(FX_STATE=str(tmp / "state"), FX_TOKEN="test", FX_PORT="8797", FX_NO_COMPONENTS="1")
(tmp / "state").mkdir()
sys.path[:0] = [str(ROOT / "bin"), str(ROOT / "tests")]
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import fitz  # noqa: E402

import attach  # noqa: E402
import certsign  # noqa: E402
import editor_server  # noqa: E402
import fx_sign  # noqa: E402
import make_fixtures  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{str(detail)[:300]}]" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)


def names(path):
    with fitz.open(path) as d:
        return [i["name"] for i in attach.items(d)]


def post(p, **body):
    r = urllib.request.Request(f"http://127.0.0.1:8797/api/{p}?t=test", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(r, timeout=120))
    except urllib.error.HTTPError as e:
        return json.load(e)


def main():
    f = make_fixtures.make(tmp / "docs")
    files = tmp / "fisiere"
    files.mkdir()
    (files / "Notă țară.txt").write_text("suma SECRET-7781 lei", encoding="utf-8")
    (files / "date.xml").write_text("<a cui='123'/>", encoding="utf-8")
    (files / "program.cmd").write_text("rem", encoding="utf-8")

    print("== PDF obișnuit ==")
    src = Path(f["doc"])
    before = src.read_bytes()
    out = attach.change(src, [files / "Notă țară.txt", files / "date.xml", files / "date.xml"])
    check("adăugate, cu diacritice; același nume primește (2)", names(out) == ["Notă țară.txt", "date.xml", "date (2).xml"], names(out))
    check("copia e _editat, originalul neatins", out.name.endswith("_editat.pdf") and src.read_bytes() == before, out.name)
    with fitz.open(out) as d:
        check("conținutul e cel atașat", attach.read(d, "e0") == ("Notă țară.txt", (files / "Notă țară.txt").read_bytes()))
        check("căutarea găsește în nume și în conținut", attach.search(d, "secret-7781") == ["e0"] and attach.search(d, "DATE") == ["e1", "e2"])
    attach.change(out, remove=["e0"])
    check("șters doar cel ales", names(out) == ["date.xml", "date (2).xml"], names(out))
    with fitz.open(out) as d:
        left = b"".join(d.xref_stream(x) or b"" for x in range(1, d.xref_length()) if d.xref_is_stream(x))
    check("la un PDF obișnuit, fișierul șters nu mai e în copie", b"SECRET-7781" not in left)
    fx_sign.undo_file(str(out))
    check("Anulează îl pune la loc", len(names(out)) == 3, names(out))
    page = tmp / "pe pagina.pdf"
    with fitz.open(src) as d:
        d[0].add_file_annot((80, 80), b"pe pagina", "pagina.txt")
        d.save(page)
    with fitz.open(page) as d:
        key = attach.items(d)[0]["key"]
    check("atașamentul pus pe pagină se vede și se șterge", key[0] == "a" and names(attach.change(page, remove=[key])) == [])
    try:
        attach.change(src, remove=["e9"])
        check("cheie greșită: eroare", False)
    except RuntimeError:
        check("cheie greșită: eroare", True)

    print("== formular ANAF (XFA) ==")
    xfa = tmp / "D300.pdf"
    raw = (ROOT / "tests" / "data" / "d300_saga_gbtest.pdf").read_bytes()
    xfa.write_bytes(raw)
    out = attach.change(xfa, [files / "date.xml"])
    check("formularul rămâne întreg, doar cu o completare la sfârșit", out.read_bytes().startswith(raw) and names(out) == ["date.xml"])
    with fitz.open(out) as d:
        check("tot formular XFA", fx_sign.is_xfa(d))
    out = attach.change(out, remove=["e0"])
    check("se și șterge", names(out) == [] and out.read_bytes().startswith(raw))
    attach.change(out, [files / "date.xml"])
    os.environ.update(FX_TEST_PFX=str(f["pfx_ec"]), FX_TEST_PFX_PASS=make_fixtures.PFX_PASS)
    res = certsign.sign_many("", [{"path": str(out), "place": None}], "Test", "")[0]
    check("se semnează după aceea", res.get("ok"), res.get("error"))
    if res.get("ok"):
        from test_sign import validate
        v = validate(Path(res["out"]))
        check("semnătura e validă", len(v) == 1 and v[0][2] and v[0][3], v)
        check("atașamentul e și în cel semnat", names(res["out"]) == ["date.xml"])
        signed = Path(res["out"]).read_bytes()
        for what, kw in (("adăugarea", {"add": [files / "date.xml"]}), ("ștergerea", {"remove": ["e0"]})):
            try:
                attach.change(Path(res["out"]), **kw)
                check(f"PDF semnat: {what} e oprită", False)
            except ValueError:
                check(f"PDF semnat: {what} e oprită", Path(res["out"]).read_bytes() == signed)

    print("== serverul ==")
    srv = editor_server.make_server(str(tmp), standalone=True)
    editor_server.CLIENTS["test"] = 9e12
    threading.Thread(target=editor_server.run, args=(srv,), daemon=True).start()
    doc = tmp / "server.pdf"
    doc.write_bytes(before)
    os.environ["FX_TEST_PICK"] = ""
    check("renunțarea la alegere nu scrie nimic", post("attachchange", path=str(doc), pick=True).get("cancelled") and not (tmp / "server_editat.pdf").exists())
    os.environ["FX_TEST_PICK"] = "|".join(str(files / n) for n in ("date.xml", "program.cmd"))
    r = post("attachchange", path=str(doc), pick=True)
    check("adăugare prin server", r.get("ok") and names(r["out"]) == ["date.xml", "program.cmd"], r)
    target = r["out"]
    check("căutare prin server", post("attachsearch", path=target, q="cui=").get("keys") == ["e0"])
    os.environ["FX_TEST_SAVEAS"] = str(tmp / "ales.xml")
    r = post("attachment", path=target, key="e0", how="save")
    check("salvat unde a ales omul", r.get("ok") and (tmp / "ales.xml").read_bytes() == (files / "date.xml").read_bytes(), r)
    os.environ["FX_TEST_SAVEAS"] = target
    check("nu se salvează peste PDF-ul deschis", not post("attachment", path=target, key="e0", how="save").get("ok") and len(names(target)) == 2)
    check("un program nu se deschide din PDF", not post("attachment", path=target, key="e1", how="open").get("ok"))
    r = post("attachchange", path=target, remove=["e1"])
    check("ștergere prin server", r.get("ok") and names(r["out"]) == ["date.xml"], r)
    print("== caseta de semnătură, pe pagină ==")
    info = editor_server.doc_info(str(xfa))
    boxes = info["xfaSigfields"]
    sheet = info["pages"][boxes[0]["page"] - 1] if boxes and boxes[0].get("page") else None
    v = boxes[0].get("view") if boxes else None
    check("formular nesemnat: caseta are pagină și loc, în pagină", sheet and v and 0 <= v[0] < v[2] <= sheet["w"] and 0 <= v[1] < v[3] <= sheet["h"], boxes)
    if v:
        res = certsign.sign_many("", [{"path": str(xfa), "place": {"xfa": boxes[0]["name"]}}], "", "")[0]
        check("semnat chiar în caseta apăsată", res.get("ok"), res.get("error"))
        if res.get("ok"):
            info = editor_server.doc_info(res["out"])
            check("după semnare nu mai e de apăsat", boxes[0]["name"] not in [b["name"] for b in info["xfaSigfields"]] and info["signed"], info["xfaSigfields"])
    r = post("settings", cert="ABC123")
    with urllib.request.urlopen("http://127.0.0.1:8797/api/info?t=test", timeout=20) as resp:
        check("certificatul ales se ține minte", r.get("ok") and json.load(resp).get("cert") == "ABC123")
    print("\n" + ("ATAȘAMENTELE: TOATE TESTELE AU TRECUT" if not FAILED else f"{len(FAILED)} FAIL: {FAILED}"))
    os._exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
