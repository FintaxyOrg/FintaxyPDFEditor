"""Completarea formularelor ANAF (bin/xfalive.py + bin/xfa_live.js): câmpuri, liste, rânduri, VALIDARE, blocare, salvare.
Fără internet: nomenclatorul ANAF e simulat. Ecranul (editor/xfa/live.html) se probează în browser.

  python tests/test_xfalive.py
"""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
folder = Path(tempfile.mkdtemp(prefix="pdfsign-live-"))
PORT = "8796"
os.environ.update(FX_STATE=str(folder / "state"), FX_TOKEN="test", FX_PORT=PORT, FX_NO_COMPONENTS="1")
sys.path[:0] = [str(ROOT / "bin"), str(ROOT / "tests")]
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
(folder / "state").mkdir(parents=True)

import fitz  # noqa: E402

import xfalive  # noqa: E402
import xfascript  # noqa: E402

DATA = ROOT / "tests" / "data"
ZIP = io.BytesIO()
with zipfile.ZipFile(ZIP, "w") as z:
    z.writestr("act.pdf", "x" * 200)
ZIP = {"name": "acte.zip", "b64": base64.b64encode(ZIP.getvalue()).decode(), "size": len(ZIP.getvalue())}
FAILED = []


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{str(detail)[:300]}]" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)


def check_ok(name, ok, detail=""):
    check(name, ok, detail)
    return bool(ok)


class Form:
    """Ce face pagina: trimite evenimentele, răspunde la ferestre, ține câmpurile la zi."""

    def __init__(self, path, file=None):
        self.file, self.asked = file, []
        r = self.request({"op": "open", "path": str(path)})
        self.id, self.version = r["id"], r["version"]

    def request(self, body):
        r = xfalive.request(body)
        while "ask" in r:
            q = r["ask"]
            self.asked.append(q.get("msg") or q["kind"])
            r = xfalive.request({"op": "answer", "id": r["id"], "value": self.file if q["kind"] == "file" else 1})
        self.error = r.get("error")
        if r.get("view"):
            self.fields, self.types = r["view"]["fields"], r["view"]["types"]
        self.fields.update(r.get("touched") or {})
        self.version = r.get("version", 0)
        return r

    def do(self, kind, path, value=None):
        return self.request({"op": "event", "id": self.id, "type": kind, "path": f"form1[0].{path}", "value": value})

    def get(self, path):
        return self.fields[f"form1[0].{path}"]

    def save(self):
        return Path(self.request({"op": "save", "id": self.id})["out"])


def values(form):
    return {k: f[1] for k, f in form.fields.items()}


def creante():
    print("== D100: creanța scrisă în formatul vechi ==")
    tpl = b'<script>v1=v1.substr(5,3); /* "001.(604)--x":0, */ "006.(604)--Impozit":0, "021.(7011)--Constructii":0</script>'

    def label(text, template=tpl):
        d = {"n": "form1", "t": "", "c": [{"n": "COD_IMP", "t": text, "c": []}]}
        return xfalive.new_labels(d, template)["c"][0]["t"]
    check("numărul din nomenclator e pus în față, textul rămâne", label("604--Imp. dividende") == "006.(604)--Imp. dividende", label("604--Imp. dividende"))
    check("codurile de 4 cifre", label("7011--C") == "021.(7011)--C", label("7011--C"))
    check("formatul nou și codurile necunoscute rămân cum sunt", label("006.(604)--X") == "006.(604)--X" and label("999--X") == "999--X")
    check("formularele vechi nu se schimbă", label("604--X", b"v1.substr(0,3)") == "604--X")


def izolare():
    """Un PDF făcut cu rea intenție iese din modulul vm al lui Node: procesul nu trebuie să poată scrie, citi sau porni nimic."""
    print("\n== scripturile din PDF nu ajung la calculator ==")
    import subprocess
    secret = folder / "secret.txt"
    secret.write_text("SECRET-FISIER", encoding="utf-8")
    os.environ["FX_PROBA"] = "SECRET-MEDIU"
    mark = folder / "iesit.txt"
    js = lambda p: str(p).replace("\\", "/")  # noqa: E731
    attempts = {
        "scrie un fișier": f'P.getBuiltinModule("fs").writeFileSync("{js(mark)}","x")',
        "citește un fișier": f'OUT(P.getBuiltinModule("fs").readFileSync("{js(secret)}","utf8"))',
        "pornește un program": f'P.getBuiltinModule("child_process").execSync("echo x> \\"{js(mark)}\\"")',
        "vede variabilele aplicației": 'OUT(P.env.FX_PROBA+" "+P.env.FX_TOKEN)',
    }
    empty = {"n": "form1", "t": "", "g": True, "c": []}
    for name, code in attempts.items():
        for engine, host, out in ((xfalive.ENGINE, "app.alert", "console.println"), (xfascript.EMULATOR, "console.log", "app.alert")):
            src = f'var P={host}.constructor("return process")();var OUT=function(x){{{out}("IESIT "+x)}};{code}'
            if engine == xfalive.ENGINE:
                script = {"k": "script", "a": {"contentType": "application/x-javascript"}, "x": src}
                tree = {"k": "subform", "a": {"name": "form1"}, "c": [{"k": "field", "a": {"name": "F"}, "c": [
                    {"k": "event", "a": {"activity": "initialize"}, "c": [script]}]}]}
                req = {"op": "open", "tree": tree, "data": empty, "auto": {}, "attachments": [], "want": ["view"]}
            else:
                req = {"tmpl": {"k": "subform", "n": "form1", "c": []}, "scripts": {}, "data": empty, "expr": src, "zip": None}
            r = subprocess.run(**xfascript.sandboxed(engine), input=json.dumps(req) + "\n", capture_output=True, text=True, encoding="utf-8", timeout=60)
            check(f"{engine.name}: nu {name}", r.returncode == 0 and r.stdout and not mark.exists() and "SECRET" not in r.stdout, r.stdout[-300:] + r.stderr[:200])
            mark.unlink(missing_ok=True)


def d700():
    print("\n== D700: câmpuri, dată, listă de la ANAF, VALIDARE cu arhivă, blocare, salvare ==")
    src = folder / "d700.pdf"
    shutil.copyfile(DATA / "D700_XML_0126_110326.pdf", src)
    before = src.read_bytes()
    f = Form(src, ZIP)
    check("nomenclatorul răspunde: formularul e deschis la scris", f.get("SubB[0].cif[0]")[3] == "open", f.get("SubB[0].cif[0]"))
    f.do("preOpen", "inf1_A[0].jud[0]")
    f.do("enter", "inf1_A[0].jud[0]")
    check("lista de județe vine din nomenclator", [i[0] for i in f.get("inf1_A[0].jud[0]")[5] or []] == ["CLUJ", "IASI"], f.get("inf1_A[0].jud[0]"))
    rows = lambda: sum(k.startswith("form1[0].inf4[0].inf4_repet[") and k.endswith(".den1[0]") for k in f.fields)  # noqa: E731
    f.do("set", "SubB[0].cif[0]", "12345674")
    f.do("set", "SubB[0].den1[0]", "FIRMA TEST SRL")
    f.do("choice", "SubB[0].dec_inreg[0]", "010")
    f.do("check", "inf4[0].NU[0]", True)
    f.do("check", "inf7_B[0].Bifa_7bc[0]", True)
    f.do("set", "inf7_B[0].CifAf_7b[0]", "100000")
    f.do("choice", "inf7_B[0].Per_7b[0]", "02")
    for k, v in (("func1", "Administrator"), ("nume1", "Popescu"), ("pren1", "Ion"), ("data1", "2026-12-15")):
        f.do("set", f"final[0].{k}[0]", v)
    check("data trece de filtrul formularului și se vede ZZ.LL.AAAA", f.get("final[0].data1[0]")[1:3] == ["2026-12-15", "15.12.2026"], f.get("final[0].data1[0]"))
    check("suma cu separatori", f.get("inf7_B[0].CifAf_7b[0]")[2] == "100.000", f.get("inf7_B[0].CifAf_7b[0]"))
    check("tabelul are un rând", rows() == 1, rows())
    r = f.do("click", "SubA[0].B_valid[0]")
    check("VALIDARE: formular valid, cere arhiva", not f.error and any("este valid" in a for a in f.asked) and "file" in f.asked, (f.error, f.asked))
    check("XML-ul și arhiva sunt atașate", [a["name"] for a in r.get("attachments", [])][-1:] == ["D700.xml"] and len(r["attachments"]) == 2, r.get("attachments"))
    check("după VALIDARE câmpurile se blochează", f.get("SubB[0].cif[0]")[3] != "open", f.get("SubB[0].cif[0]"))
    was = values(f)
    out = f.save()
    raw = out.read_bytes()
    check("copia e lângă original: _validat", out == folder / "d700_validat.pdf", out)
    check("originalul e neatins, copia îl continuă", src.read_bytes() == before and raw.startswith(before))
    with fitz.open(out) as d:
        files = {d.embfile_info(i)["filename"]: d.embfile_get(i) for i in range(d.embfile_count())}
    check("în copie: D700.xml și arhiva, cu numele ei", set(files) == {"acte.zip", "D700.xml"} and files["acte.zip"] == base64.b64decode(ZIP["b64"]), list(files))
    check("XML-ul are datele scrise", b'cif="12345674"' in files["D700.xml"] and b'CifAf_7b="100000"' in files["D700.xml"])
    again = Form(out, ZIP)
    check("redeschisă, copia are aceleași valori", values(again) == was, [(k, v, values(again).get(k)) for k, v in was.items() if values(again).get(k) != v][:5])
    again.do("click", "SubA[0].B_debloc[0]")
    again.do("set", "SubB[0].den1[0]", "ALT NUME SRL")
    out2 = again.save()
    check("a doua salvare înlocuiește copia noastră, fără XML devine _completat", out2 == folder / "d700_completat.pdf", out2)
    check("copia nu crește la fiecare salvare (pornește de la original)", out2.read_bytes().startswith(before) and len(out2.read_bytes()) < len(before) + 200_000)
    shutil.copyfile(src, folder / "d700_completat.pdf")       # un fișier al omului, cu numele copiei
    out3 = again.save()
    check("un fișier care nu e copia noastră nu se suprascrie", out3.name == "d700_completat (2).pdf" and (folder / "d700_completat.pdf").read_bytes() == before, out3)


def signed():
    print("\n== formular semnat: se completează o copie ==")
    import certsign
    import fx_sign
    import make_fixtures
    fx = make_fixtures.make(folder / "fx")
    os.environ.update(FX_TEST_PFX=str(fx["pfx_ec"]), FX_TEST_PFX_PASS=make_fixtures.PFX_PASS)
    res = certsign.sign_many("", [{"path": str(folder / "d700_validat.pdf"), "place": "auto"}], "Test", "")
    res = (res.get("results") if isinstance(res, dict) else res)[0]
    if not check_ok("semnarea copiei validate", res.get("ok"), res):
        return
    out = Path(res["out"])
    raw = out.read_bytes()
    check("fișierul semnat se poate completa ca o copie", xfalive.can_fill(str(out)))
    f = Form(out, ZIP)
    check("copia are datele semnate", f.get("SubB[0].cif[0]")[1] == "12345674", f.get("SubB[0].cif[0]"))
    f.do("click", "SubA[0].B_debloc[0]")
    f.do("set", "SubB[0].den1[0]", "CORECTAT SRL")
    copy = f.save()
    with fitz.open(copy) as d:
        check("copia e nesemnată și încă formular", not fx_sign.is_signed(d) and fx_sign.is_xfa(d))
    check("fișierul semnat e neatins, copia nu suprascrie nimic", out.read_bytes() == raw and copy not in (out, folder / "d700_validat.pdf"), copy)


def d300():
    print("\n== D300 scos din SAGA: calcule și VALIDARE ==")
    src = folder / "d300.pdf"
    shutil.copyfile(DATA / "d300_saga_gbtest.pdf", src)
    f = Form(src)
    check("formularul se deschide fără erori", not f.error and len(f.fields) > 100, f.error)
    valid = next(k for k in f.fields if k.endswith("btnValid[0]"))[len("form1[0]."):]
    f.do("click", valid)
    check("VALIDARE răspunde fără erori de script", not f.error and f.asked, (f.error, f.asked))
    print("       ", f.asked[-1][:120].replace("\n", " "))


def server():
    print("\n== serverul editorului: /api/xfa ==")
    import editor_server
    srv = editor_server.make_server(str(folder))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{PORT}"

    def post(body, token="test"):
        req = urllib.request.Request(f"{base}/api/xfa?t={token}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return {"ok": False, "code": e.code}
        except OSError:      # fără token, serverul închide conexiunea înainte să citească cererea
            return {"ok": False}

    r = post({"op": "open", "path": str(folder / "d700.pdf")})
    check("open întoarce câmpurile", r.get("ok") and r["view"]["fields"], r.get("error"))
    with urllib.request.urlopen(f"{base}/api/xfa/doc.pdf?t=test&id={r['id']}&v=1", timeout=60) as d:
        raw = d.read()
    check("doc.pdf are starea formularului pentru desenat", raw.startswith(b"%PDF") and b"(fxstate)" in raw)
    with urllib.request.urlopen(f"{base}/editor/xfa/live.js", timeout=10) as d:
        check("pagina se servește ca JavaScript", "javascript" in d.headers["Content-Type"], d.headers["Content-Type"])
    check("fără token, refuzat", not post({"op": "open", "path": str(folder / "d700.pdf")}, "altul").get("ok"))
    check("după close, sesiunea nu mai există", post({"op": "close", "id": r["id"]}).get("ok") and not post({"op": "save", "id": r["id"]}).get("ok"))
    srv.shutdown()


def main():
    try:
        xfascript.node_binary()
    except xfascript.ScriptError as err:
        print(f"  (fără Node.js: {err})")
        return
    check("se cere doar nomenclatorul ANAF, nimic altceva", xfalive.nomenclator("https://example.com/x") == "" and xfalive.nomenclator("file:///c:/x") == "")
    xfalive.nomenclator = lambda url: '[{"denumire":"CLUJ","cod":"12","afp":[]},{"denumire":"IASI","cod":"22","afp":[]}]'
    try:
        creante()
        izolare()
        d700()
        signed()
        d300()
        server()
    finally:
        xfalive.close_all()
    print(f"\n{len(FAILED)} picate" if FAILED else "\nTOATE TRECUTE")
    shutil.rmtree(folder, ignore_errors=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
