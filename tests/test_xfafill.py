"""Formularul ANAF colorat completat dintr-un XML (bin/xfafill.py), pe formularul oficial D700 (tests/data, cel de pe
static.anaf.ro, 11.03.2026) și pe XML-uri de test (firma de test 14626749, fără date reale). Are nevoie de Node.js
(scripturile formularului rulează în bin/xfa_emu.js); fără el, testele spun asta și se opresc.

  python tests/test_xfafill.py [FOLDER]           fără internet (formularul e în tests/data)
  python tests/test_xfafill.py [FOLDER] --live    în plus, validatorul ANAF adevărat (DUK D700, Java din Stirling) pe
                                                 PDF-ul colorat: XML-ul atașat și metadatele PDF față de XML
"""
import datetime as dt
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_args = [a for a in sys.argv[1:] if not a.startswith("--")]
LIVE = "--live" in sys.argv
folder = Path(_args[0]).resolve() if _args else Path(tempfile.mkdtemp(prefix="pdfsign-xfafill-"))
os.environ["FX_STATE"] = str(folder / "state")
os.environ["FX_NO_COMPONENTS"] = "1"
sys.path.insert(0, str(ROOT / "bin"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
(folder / "state").mkdir(parents=True, exist_ok=True)

import fitz  # noqa: E402

import xfafill  # noqa: E402
import xfascript  # noqa: E402

FORM = (ROOT / "tests" / "data" / "D700_XML_0126_110326.pdf").read_bytes()
FAILED = []
DAY = dt.date(2026, 12, 4)


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{str(detail)[:400]}]" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)
    return bool(ok)


def d700(**attrs) -> bytes:
    """O declarație de mențiuni (felD=2, DIF 010), secțiunea B.VII (art. 316 alin. 12 lit. c), firmă de test."""
    a = {"an": "2026", "luna": "12", "nume_decl": "TEST", "pren_decl": "REPREZENTANT", "func_decl": "ADMINISTRATOR",
         "felD": "2", "cif": "14626749", "den": "GARAGE BAVARIA TEST", "dec_inreg": "010",
         "Bifa_IV": "1", "Bifa_contab": "2",
         "Bifa_A": "0", "Bifa_B": "1", "Bifa_C": "0", "Bifa_D": "0", "Bifa_E": "0", "Bifa_F": "0", "Bifa_G": "0",
         "Bifa_B1": "0", "Bifa_B2": "0", "Bifa_B3": "0", "Bifa_B4": "0", "Bifa_B5": "0", "Bifa_B6": "0",
         "Bifa_B7": "1", "Bifa_B8": "0", "Bifa_7b": "3", "CifAf_7b": "100000", "Per_7b": "02", "totalPlata_A": "1"}
    a.update(attrs)
    a = {k: v for k, v in a.items() if v is not None}
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<D700 xmlns="mfp:anaf:dgti:d700:declaratie:v4" '
            + " ".join(f'{k}="{v}"' for k, v in a.items()) + " />\n").encode("utf-8")


def main():
    try:
        xfascript.node_binary()
    except xfascript.ScriptError as err:
        print(f"  (fără Node.js: {err})")
        return

    print("\n== maparea, citită din genXML() al formularului ==")
    tpl, _ds = xfafill.parts(FORM)
    rules = xfafill.rules(tpl)
    pick = lambda a: [(r.kind, r.field, r.const) for r in rules.get(a, [])]  # noqa: E731
    check("felD=2 = bifa DM, felD=3 = bifa DR", pick("felD") == [("tick", "form1.SubB.DM", "2"), ("tick", "form1.SubB.DR", "3")], pick("felD"))
    check("Bifa_7b = una din cele cinci bife a)–e)",
          [(f.split(".")[-1], c) for _k, f, c in pick("Bifa_7b")] == [("Bifa_7ba", "1"), ("Bifa_7bb", "2"), ("Bifa_7bc", "3"), ("Bifa_7bd", "4"), ("Bifa_7be", "5")],
          pick("Bifa_7b"))
    check("valori: CUI, denumire, cifra de afaceri, perioada, luna",
          pick("cif") == [("value", "form1.SubB.cif", None)] and pick("den") == [("value", "form1.SubB.den1", None)]
          and pick("CifAf_7b") == [("value", "form1.inf7_B.CifAf_7b", None)] and pick("Per_7b") == [("value", "form1.inf7_B.Per_7b", None)]
          and pick("luna") == [("value", "form1.final.luna_r", None)], [pick(a) for a in ("cif", "den", "CifAf_7b", "Per_7b", "luna")])
    check("bifă scrisă mereu (Bifa_B7) și bifă cu valoare (Bifa_contab NU = 2)",
          pick("Bifa_B7") == [("value", "form1.inf7_B.Bifa_B7", None)] and ("tick", "form1.inf4.NU", "2") in pick("Bifa_contab"), pick("Bifa_contab"))
    check("datele (test1.DT) se recunosc", pick("data_actR") == [("date", "form1.infR.data_actR", None)], pick("data_actR"))
    check("butonul VALIDARE: universalCode + validarea formularului",
          'universalCode.rawValue="D700_A1.0.0"' in xfafill.validare_script(tpl) and "genValid.validForm()" in xfafill.validare_script(tpl))

    print("\n== completat și validat de scripturile formularului ==")
    xml = d700()
    made = xfafill.make(FORM, xml, "D700", today=DAY)
    check("valid: fără erori și fără diferențe", made.pdf and not made.errors and not made.differences, (made.errors, made.differences))
    check("universalCode-ul scris de butonul VALIDARE", made.universal_code == "D700_A1.0.0", made.universal_code)
    root = ET.fromstring(made.xml.split("?>", 1)[1])
    given = ET.fromstring(xml).attrib
    check("XML-ul formularului are fiecare atribut din XML, cu aceeași valoare", all(root.get(k) == v for k, v in given.items()),
          {k: (v, root.get(k)) for k, v in given.items() if root.get(k) != v})
    check("ce scrie doar formularul: bifele lui cu 0", made.added and set(made.added.values()) == {"0"} and "Bifa_III" in made.added, made.added)
    check("spațiul de nume al formularului (v4)", root.tag == "{mfp:anaf:dgti:d700:declaratie:v4}D700", root.tag)
    out = folder / "D700_test.pdf"
    out.write_bytes(made.pdf)
    with fitz.open(out) as d:
        check("PDF-ul se deschide fără reparare", not d.is_repaired)
        check("D700.xml atașat = XML-ul scris de formular", d.embfile_names() == ["D700.xml"] and d.embfile_get("D700.xml").decode() == made.xml)
    check("formularul oficial + o actualizare (originalul nu se rescrie)", made.pdf[:len(FORM)] == FORM)
    _t, ds = xfafill.parts(made.pdf)
    text = ds.decode("utf-8")
    check("datele formularului: CUI, cifra de afaceri, data semnării, universalCode, suma de control",
          all(s in text for s in (">14626749<", ">100000<", ">2026-12-04<", ">D700_A1.0.0<", "<totalPlata_A>1<")), text[:600])
    check("caseta „Semnatura” e în formular (acolo se semnează)", b'name="semnatura"' in tpl and b"<signature" in tpl)

    pfx = os.environ.get("FX_TEST_PFX", "")
    signed = None
    if pfx and Path(pfx).is_file():
        print("\n== semnat în caseta formularului (certificatul de test din FX_TEST_PFX) ==")
        import logging

        import certsign
        logging.getLogger("pyhanko").setLevel(logging.CRITICAL)  # certificatul de test e autosemnat: fără traceback-ul lui
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.sign.validation import validate_pdf_signature
        check("locul „auto” = caseta semnatura a formularului", certsign.auto_place(str(out)) == {"xfa": "form1[0].final[0].semnatura[0]"},
              certsign.auto_place(str(out)))
        res = certsign.sign_many("", [{"path": str(out), "place": "auto"}], reason="test")
        if check("semnat", res and res[0].get("ok"), res):
            signed = Path(res[0]["out"])
            with open(signed, "rb") as f:
                sig = PdfFileReader(f).embedded_signatures
                st = validate_pdf_signature(sig[0], skip_diff=False) if sig else None
            check("semnătura: întreagă, pe tot fișierul, în câmpul semnatura",
                  st and st.intact and st.coverage.name == "ENTIRE_FILE" and sig[0].field_name == "form1[0].final[0].semnatura[0]",
                  st and (st.intact, st.coverage, sig[0].field_name))
    else:
        print("\n  (fără FX_TEST_PFX: semnarea nu se testează)")

    if LIVE:
        print("\n== validatorul ANAF adevărat (DUK D700) pe PDF-ul colorat ==")
        import shutil

        import anaf
        r = anaf.process(str(out), "D700")
        check("XML-ul atașat trece de DUK D700 (cel mult atenționări)", r["status"] in ("ok", "warnings"), r.get("messages"))
        work = anaf._workdir()
        shutil.copyfile(out, work / "f.pdf")
        said = anaf._duk(["-v", "D700", f"work/{work.name}/f.pdf", f"work/{work.name}/erori.txt"])
        shutil.rmtree(work, ignore_errors=True)
        check("PDF-ul: structura fără erori", "Validare fara erori fisier PDF" in said, said[-600:])
        check("PDF-ul: metadatele corespund cu XML-ul (universalCode)", "corespund cu valorile din XML" in said, said[-600:])
        if signed:
            work = anaf._workdir()
            shutil.copyfile(signed, work / "f.pdf")
            said = anaf._duk(["-v", "D700", f"work/{work.name}/f.pdf", f"work/{work.name}/erori.txt"])
            shutil.rmtree(work, ignore_errors=True)
            check("PDF-ul semnat: structura fără erori și metadatele = XML",
                  "Validare fara erori fisier PDF" in said and "corespund cu valorile din XML" in said, said[-600:])

    print("\n== ce oprește formularul colorat ==")
    no_iv = xfafill.make(FORM, d700(Bifa_IV=None, Bifa_contab=None), "D700", today=DAY)
    check("fără cap. IV la DM cu DIF 010: erorile formularului, fără PDF",
          not no_iv.pdf and any("cap.IV" in e for e in no_iv.errors), no_iv.errors)
    da = xfafill.make(FORM, d700(Bifa_contab="1"), "D700", today=DAY)
    check("contabilitate prin contract (DA) fără tabelul contractului: eroarea formularului",
          not da.pdf and any("tabel" in e for e in da.errors), da.errors)
    odd = xfafill.make(FORM, d700(adresaR="str. X"), "D700", today=DAY)
    check("un atribut fără câmp de completat (adresă compusă) e numit, fără PDF",
          not odd.pdf and odd.errors and "adresaR" in odd.errors[0], odd.errors)
    rows = xfafill.make(FORM, xml.replace(b" />", b"><sediu nr=\"1\"/></D700>"), "D700", today=DAY)
    check("secțiuni cu rânduri: refuzate deocamdată", not rows.pdf and "secțiuni" in rows.errors[0], rows.errors)
    check("compare: o valoare schimbată de formular e o diferență",
          xfafill.compare(made.xml.replace('CifAf_7b="100000"', 'CifAf_7b="9"'), ET.fromstring(xml))[0] == ["CifAf_7b: în XML '100000', formularul a scris '9'"])

    print("\n== formularul oficial ==")
    os.environ["FX_XFA_FORMS"] = str(ROOT / "tests" / "data")
    check("FX_XFA_FORMS: formularul din folderul dat", xfafill.form_pdf("D700").name == "D700_XML_0126_110326.pdf")
    del os.environ["FX_XFA_FORMS"]
    try:
        xfafill.form_pdf("D999")
        check("o declarație fără formular colorat e refuzată", False)
    except xfafill.FillError:
        check("o declarație fără formular colorat e refuzată", True)


if __name__ == "__main__":
    main()
    print("\n" + ("FORMULARUL COLORAT DIN XML: TOATE TESTELE AU TRECUT" if not FAILED else f"{len(FAILED)} TESTE PICATE: {FAILED}"))
    sys.exit(1 if FAILED else 0)
