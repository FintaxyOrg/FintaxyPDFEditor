"""Traducerea (bin/translate.py), cu un Claude simulat: paragrafe, tabele, liste, scanări, semnate, cifre greșite, oprire.

  python tests/test_translate.py [FOLDER] [--live]     --live: și o traducere adevărată, pe contul Claude al calculatorului
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE = "--live" in sys.argv
folder = Path(next((a for a in sys.argv[1:] if not a.startswith("--")), None) or tempfile.mkdtemp(prefix="pdfsign-translate-")).resolve()
folder.mkdir(parents=True, exist_ok=True)
os.environ.update(FX_STATE=str(folder / "state"), FX_TOKEN="test", FX_NO_COMPONENTS="1")
if not LIVE:
    os.environ["FX_ACP_CMD"] = json.dumps([sys.executable, str(ROOT / "tests" / "fake_acp_agent.py")])
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
(folder / "state").mkdir(parents=True, exist_ok=True)

import fitz  # noqa: E402

import acp_chat  # noqa: E402
import translate  # noqa: E402

FAILED = []
ARIAL, BOLD = r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"
TIMES, TIMESB = r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\timesbd.ttf"


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{str(detail)[:400]}]" if detail != "" and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)


def contract() -> Path:
    """Un contract cu titlu centrat, paragrafe, listă, tabel, antet colorat, link și subsol (date inventate)."""
    doc = fitz.open()
    for n in range(2):
        p = doc.new_page(width=595, height=842)
        p.insert_font("ar", ARIAL)
        p.insert_font("tb", TIMESB)
        p.insert_font("tr", TIMES)
        p.insert_text((60, 40), "FIRMA TEST SRL, CUI 12345678", fontname="ar", fontsize=9, color=(0.4, 0.4, 0.4))
        p.insert_text((60, 815), "Document confidențial", fontname="ar", fontsize=8, color=(0.4, 0.4, 0.4))
        p.insert_text((500, 815), f"{n + 1} / 2", fontname="ar", fontsize=8)
        if n:
            p.insert_textbox((60, 80, 535, 300), "Prezentul contract intră în vigoare la data semnării și se poate rezilia cu un preaviz de 30 de zile.",
                             fontname="tr", fontsize=12)
            continue
        title = "CONTRACT DE PRESTĂRI SERVICII"
        w = fitz.Font(fontfile=TIMESB).text_length(title, 16)
        p.insert_text(((595 - w) / 2, 90), title, fontname="tb", fontsize=16, color=(0, 0.2, 0.5))
        p.insert_htmlbox((60, 110, 535, 200), '<p style="font-family:serif;font-size:12px;text-align:justify;margin:0">Între <b>FIRMA TEST SRL</b>, cu sediul în București, '
                         "str. Exemplului nr. 5, în calitate de Prestator, și clientul său s-a încheiat prezentul contract, având ca obiect servicii de "
                         "contabilitate și salarizare, în schimbul unui onorariu lunar de 1.250,00 lei plus TVA.</p>")
        y = 215
        for t in ("evidența contabilă lunară și depunerea declarațiilor;", "calculul salariilor pentru cel mult 5 angajați;"):
            p.insert_text((70, y), "•", fontname="ar", fontsize=11)
            p.insert_text((88, y), t, fontname="ar", fontsize=11)
            y += 18
        y = 280
        for r in (("Nr.", "Denumirea serviciului", "Cantitate", "Preț"), ("1", "Servicii de contabilitate", "1", "1.250,00"),
                  ("2", "Consultanță fiscală", "3", "450,50")):
            x = 60
            for cell, cw in zip(r, (40, 220, 100, 115)):
                p.draw_rect((x, y, x + cw, y + 22), color=(0, 0, 0), width=0.7, fill=(0.9, 0.94, 1) if r[0] == "Nr." else None)
                p.insert_text((x + 5, y + 15), cell, fontname="ar", fontsize=10)
                x += cw
            y += 22
        p.insert_text((60, 400), "Detalii pe site-ul nostru", fontname="ar", fontsize=11, color=(0, 0, 0.8))
        p.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(60, 388, 190, 404), "uri": "https://example.com/"})
        p.insert_text((60, 430), "Capitolul 1 ................................ 5", fontname="ar", fontsize=11)
    path = folder / "contract.pdf"
    doc.save(str(path))
    return path


def scan(src: Path) -> Path:
    out = fitz.open()
    with fitz.open(src) as d:
        pix = d[0].get_pixmap(dpi=200)
        p = out.new_page(width=595, height=842)
        p.insert_image(p.rect, stream=pix.tobytes("jpg"))
    path = folder / "scan.pdf"
    out.save(str(path))
    return path


CALLS = []


def fake(prompt, system="", model="", timeout=0):
    """Traducerea simulată: fiecare text primește în față „EN” și rămâne cu toate cifrele lui."""
    CALLS.append(prompt)
    d = json.loads(prompt[prompt.rindex("\n{") + 1:])
    return "```json\n" + json.dumps({k: "EN " + v for k, v in d.items()}, ensure_ascii=False) + "\n```"


def go(path, lang="en", **kw):
    r = translate.start(str(path), lang, **kw)
    while r["state"] == "running":
        time.sleep(0.05)
        r = translate.status(r["id"])
    return r


def squash(t):
    return " ".join(t.split())


def main():
    src = contract()
    before = src.read_bytes()
    if LIVE:
        for lang in ("en", "ru"):
            t0 = time.time()
            r = go(src, lang)
            print(f"  {lang}: {r['state']} {r['error']} {r['result']} în {time.time() - t0:.0f} s")
            check(f"traducerea adevărată în {lang}", r["state"] == "done", r["error"])
            if r["state"] == "done":
                with fitz.open(r["result"]["out"]) as d:
                    t = squash(d[0].get_text())
                check("sumele au rămas", "1.250,00" in t and "450,50" in t and "12345678" in t, t)
                check("nu mai e text românesc", "evidența" not in t and "Denumirea" not in t, t)
        r = go(scan(src), "en")
        check("scanare adevărată", r["state"] == "done", r["error"])
        print("  scanare:", r["result"])
        return
    acp_chat.AGENT.complete = fake

    print("\n== contract ==")
    with fitz.open(src) as d:
        units = translate.units_of(d[0].get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE))
    texts = [u.text for u in units]
    check("paragraful e o singură bucată, cu îngroșarea lui", any(t.startswith("Între <b>FIRMA TEST SRL</b>, cu") and t.endswith("plus TVA.") for t in texts), texts)
    check("celulele tabelului sunt separate", "Denumirea serviciului" in texts and "Cantitate" in texts, texts)
    check("semnul de listă rămâne pe loc", "evidența contabilă lunară și depunerea declarațiilor;" in texts, texts)
    check("numerele singure nu se trimit", not any(t in ("1", "1.250,00", "450,50", "1 / 2") for t in texts), texts)
    check("cuprinsul: fără puncte și pagină", "Capitolul 1" in texts, texts)
    r = go(src)
    check("traducerea e gata", r["state"] == "done", r["error"])
    out = Path(r["result"]["out"])
    check("lângă original, cu limba în nume", out == folder / "contract_en.pdf", out)
    check("originalul e neatins", src.read_bytes() == before)
    check("textul repetat pe pagini se cere o dată", "".join(CALLS).count('": "Document confidențial"') == 1)
    with fitz.open(out) as d, fitz.open(src) as o:
        t = squash(d[0].get_text())
        check("titlul, celulele, lista sunt traduse", all(x in t for x in ("EN CONTRACT DE", "EN Denumirea serviciului", "EN evidența contabilă")), t)
        check("numerele și cuprinsul au rămas", all(x in t for x in ("1.250,00", "450,50", "......")) and t.count("•") == 2, t)
        check("textul vechi a fost scos, nu acoperit", t.count("Denumirea serviciului") == 1 and t.count("Capitolul 1") == 1, t)
        title = next(s for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"] if "CONTRACT DE" in s["text"])
        check("titlul: centrat, colorat, îngroșat", abs((title["bbox"][0] + title["bbox"][2]) / 2 - 297.5) < 6 and title["color"] == 0x003380
              and "bold" in title["font"].lower(), title)
        check("spații și cratime obișnuite la copiere", "\u00a0" not in d[0].get_text() and "\u00ad" not in d[0].get_text() and "site-ul nostru" in t, ascii(t))
        new, old = d[0].search_for("EN Servicii de contabilitate"), o[0].search_for("Servicii de contabilitate")
        check("celula a rămas pe rândul ei", new and abs(new[0].y1 - old[-1].y1) < 3 and new[0].x1 < 320, (new, old))
        check("linkul merge mai departe", any(x.get("uri") == "https://example.com/" for x in d[0].get_links()))
        check("liniile tabelului au rămas", len(d[0].get_drawings()) == len(o[0].get_drawings()))

    print("\n== pagini alese, două limbi ==")
    r = go(src, pages="2", both=True)
    with fitz.open(r["result"]["out"]) as d:
        check("pagina 1, pagina 2, apoi traducerea ei", len(d) == 3 and "EN" not in d[1].get_text().split() and "EN" in d[2].get_text().split(), len(d))
    check("nu suprascrie traducerea dinainte", Path(r["result"]["out"]).name == "contract_en-2.pdf", r["result"])

    print("\n== scanare ==")
    r = go(scan(src))
    check("scanarea se traduce", r["state"] == "done", r["error"])
    if r["state"] == "done":
        with fitz.open(r["result"]["out"]) as d:
            t = squash(d[0].get_text())
            check("textul tradus e peste poză", "EN" in t and "TEST SRL" in t, t)
        check("omul e anunțat de OCR", any("OCR" in x for x in r["result"]["lines"]), r["result"])

    print("\n== pagină rotită ==")
    with fitz.open(src) as d:
        d[0].set_rotation(90)
        d.save(str(folder / "rotit.pdf"))
    r = go(folder / "rotit.pdf", pages="1")
    with fitz.open(r["result"]["out"]) as d:
        check("pagina rotită se traduce", "EN" in d[0].get_text().split() and d[0].rect.width > d[0].rect.height, d[0].rect)

    print("\n== semnat electronic ==")
    import make_fixtures
    f = make_fixtures.make(folder / "docs")
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import signers
    signer = signers.SimpleSigner.load_pkcs12(str(f["pfx_rsa"]), passphrase=make_fixtures.PFX_PASS.encode())
    with open(src, "rb") as i, open(folder / "semnat.pdf", "wb") as o:
        signers.sign_pdf(IncrementalPdfFileWriter(i), signers.PdfSignatureMetadata(field_name="Sig1"), signer=signer, output=o)
    r = go(folder / "semnat.pdf")
    import fx_sign
    with fitz.open(r["result"]["out"]) as d:
        check("copia tradusă nu se dă drept semnată", not fx_sign.is_signed(d) and any("semnătura" in x for x in r["result"]["lines"]), r["result"])

    print("\n== formular ANAF ==")
    (folder / "d300.pdf").write_bytes((ROOT / "tests" / "data" / "d300_saga_gbtest.pdf").read_bytes())
    r = go(folder / "d300.pdf", pages="1")
    check("formularul ANAF se traduce din pagina desenată", r["state"] == "done", r["error"])
    if r["state"] == "done":
        with fitz.open(r["result"]["out"]) as d:
            t = squash(d[0].get_text())
            check("fără „Please wait”, cu textul tradus", "Please wait" not in t and t.count("EN ") > 20, t[:300])
            d[0].get_pixmap(dpi=100).save(str(folder / "d300_en.png"))

    print("\n== răspunsuri proaste ==")
    def wrong(prompt, **kw):
        CALLS.append(prompt)
        return fake(prompt).replace("1.250,00", "1.205,00")
    acp_chat.AGENT.complete = wrong
    r = go(src)
    check("o sumă schimbată e semnalată", any("cifrele" in x for x in r["result"]["lines"]), r["result"])
    tries = []

    def second(prompt, **kw):
        tries.append(1)
        return "nu pot" if len(tries) == 1 else fake(prompt)
    acp_chat.AGENT.complete = second
    r = go(src)
    check("un răspuns fără JSON se cere din nou", r["state"] == "done" and not r["result"]["lines"], r)
    acp_chat.AGENT.complete = lambda p, **kw: "nu pot"
    r = go(src)
    check("fără traducere nu se scrie nimic", r["state"] == "error" and r["error"].startswith("Claude nu a întors"), r)

    def inject(prompt, **kw):
        return fake(prompt).replace("EN ", "<img src=x><script>1</script> ")
    acp_chat.AGENT.complete = inject
    r = go(src)
    with fitz.open(r["result"]["out"]) as d:
        check("HTML-ul din răspuns rămâne text", "<script>" in squash(d[0].get_text()))

    def login(prompt, **kw):
        raise acp_chat.AcpError("Authentication required")
    acp_chat.AGENT.complete = login
    r = go(src)
    check("Claude neconectat: trimite la conectare", r["state"] == "error" and r["setup"] == "login", r)

    print("\n== oprire ==")
    n = len(list(folder.glob("contract_en*.pdf")))

    def slow(prompt, **kw):
        time.sleep(0.6)
        return fake(prompt)
    acp_chat.AGENT.complete = slow
    r = translate.start(str(src), "en")
    translate.cancel(r["id"])
    while r["state"] == "running":
        time.sleep(0.05)
        r = translate.status(r["id"])
    check("oprit, fără fișier", r["state"] == "cancelled" and len(list(folder.glob("contract_en*.pdf"))) == n, r)


main()
acp_chat.shutdown()
print(f"\n{len(FAILED)} picate" if FAILED else "\nTRADUCEREA: TOATE TESTELE AU TRECUT")
sys.exit(1 if FAILED else 0)
