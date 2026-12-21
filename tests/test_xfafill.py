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


def d700_rows(rows: list[str], **attrs) -> bytes:
    """O declarație de mențiuni cu secțiunea E (impozite cu reținere la sursă), rândurile date, firmă de test."""
    base = {"Bifa_B": "0", "Bifa_B7": None, "Bifa_7b": None, "CifAf_7b": None, "Per_7b": None, "Bifa_E": "1",
            **{f"Bifa_B{i}": None for i in range(1, 9)}}
    base.update(attrs)
    head = d700(**base).decode("utf-8").replace(" />\n", ">")
    return (head + "".join(rows) + "</D700>\n").encode("utf-8")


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

    print("\n== secțiunile cu rânduri (D700: impozite_E) ==")
    loops = xfafill.loops(tpl)
    e = [lp for lp in loops if lp.tag == "impozite_E"]
    check("genXML: două bucle scriu <impozite_E> (impozite1_E 611/451/461, impozite2_E 625/473/474)",
          [lp.group for lp in e] == ["form1.inf1_E.impozite1_E", "form1.inf1_E.impozite2_E"], [lp.group for lp in loops])
    rmap = lambda lp, a: [(r.kind, r.field, r.row) for r in lp.rules[a]]  # noqa: E731
    check("Imp_e din rând (imp1); Per_e, Data1_e, Data2_e din câmpul unic al grupei (inf1_E / inf1_E.gap1)",
          rmap(e[0], "Imp_e") == [("value", "imp1", True)] and rmap(e[0], "Data2_e") == [("date", "form1.inf1_E.data2", False)]
          and rmap(e[1], "Per_e") == [("value", "form1.inf1_E.gap1.Per_e", False)]
          and rmap(e[1], "Data1_e") == [("date", "form1.inf1_E.gap1.data1", False)], [rmap(lp, "Data2_e") for lp in e])
    g = next(lp for lp in loops if lp.tag == "sedii_G")
    check("sedii_G: zona_g din bifele Rom/Str, adresa compusă (judet_g ...) nu se poate completa",
          g.sub == ".sediu_G" and [(r.kind, r.field, r.const) for r in g.rules["zona_g"]][:2] == [("tick", "Bifa_Rom", "1"), ("tick", "Bifa_Str", "2")]
          and {"judet_g", "localit_g", "strada_g"} <= g.bad, (g.rules.get("zona_g"), g.bad))

    rx = d700_rows(['<impozite_E Imp_e="611" Data2_e="01.01.2027" />', '<impozite_E Imp_e="451" Data2_e="01.01.2027" />',
                    '<impozite_E Imp_e="461" Data2_e="01.01.2027" />'])
    made_e = xfafill.make(FORM, rx, "D700", today=DAY)
    check("scoatere din evidență 611/451/461: valid, fără diferențe", made_e.pdf and not made_e.errors and not made_e.differences,
          (made_e.errors, made_e.differences))
    if made_e.xml:
        got = ET.fromstring(made_e.xml.split("?>", 1)[1])
        check("XML-ul formularului: cele trei rânduri, cu aceleași atribute",
              [dict(c.attrib) for c in got] == [dict(c.attrib) for c in ET.fromstring(rx)], [dict(c.attrib) for c in got])
        check("universalCode-ul scris de VALIDARE", made_e.universal_code == "D700_A1.0.0", made_e.universal_code)
    if made_e.pdf:
        ds_e = xfafill.parts(made_e.pdf)[1].decode("utf-8")
        check("datele: trei exemplare impozite1_E, data scoaterii o dată, bifa grupei și nr. crt. calculate",
              ds_e.count("<impozite1_E>") == 3 and ">611<" in ds_e and ">461<" in ds_e and "<data2>2027-01-01<" in ds_e
              and "<bifa1>1</bifa1>" in ds_e and "<seq>3.</seq>" in ds_e, ds_e[ds_e.find("<inf1_E"):ds_e.find("</inf1_E")][:800])
        with fitz.open(stream=made_e.pdf, filetype="pdf") as d:
            check("D700.xml atașat = XML-ul formularului", d.embfile_get("D700.xml").decode() == made_e.xml)
        e_pdf = folder / "D700_E_test.pdf"
        e_pdf.write_bytes(made_e.pdf)
        if LIVE:
            import shutil

            import anaf
            r = anaf.process(str(e_pdf), "D700")
            check("DUK D700: XML-ul atașat (cu rândurile) trece", r["status"] in ("ok", "warnings"), r.get("messages"))
            work = anaf._workdir()
            shutil.copyfile(e_pdf, work / "f.pdf")
            said = anaf._duk(["-v", "D700", f"work/{work.name}/f.pdf", f"work/{work.name}/erori.txt"])
            shutil.rmtree(work, ignore_errors=True)
            check("DUK D700: PDF-ul fără erori și metadatele = XML (universalCode)",
                  "Validare fara erori fisier PDF" in said and "corespund cu valorile din XML" in said, said[-600:])

    both = xfafill.make(FORM, d700_rows(['<impozite_E Imp_e="611" Data2_e="01.01.2027" />',
                                          '<impozite_E Imp_e="625" Per_e="01" Data1_e="01.02.2027" />',
                                          '<impozite_E Imp_e="473" Per_e="01" Data1_e="01.02.2027" />']), "D700", today=DAY)
    check("ambele grupe: fiecare rând în grupa a cărei listă îi are impozitul (ordinea din XML nu contează)",
          both.pdf and not both.errors and not both.differences, (both.errors, both.differences))
    split = xfafill.make(FORM, d700_rows(['<impozite_E Imp_e="611" Data2_e="01.01.2027" />',
                                           '<impozite_E Imp_e="451" Data2_e="02.01.2027" />']), "D700", today=DAY)
    check("date diferite în aceeași grupă (un singur câmp în formular): numite, fără PDF",
          not split.pdf and "Data2_e" in split.errors[0] and "form1.inf1_E.data2" in split.errors[0], split.errors)
    odd_imp = xfafill.make(FORM, d700_rows(['<impozite_E Imp_e="999" Data2_e="01.01.2027" />']), "D700", today=DAY)
    check("un impozit care nu e în lista formularului: numit, fără PDF",
          not odd_imp.pdf and "Imp_e=999" in odd_imp.errors[0], odd_imp.errors)
    no_per = xfafill.make(FORM, d700_rows(['<impozite_E Imp_e="611" Data1_e="01.01.2027" />']), "D700", today=DAY)
    check("luare în evidență fără perioadă: eroarea formularului (verif_E), fără PDF",
          not no_per.pdf and any("Sectiunea  E(611,451,461)" in x for x in no_per.errors), no_per.errors)
    sed = xfafill.make(FORM, d700_rows(['<sedii_G zona_g="1" den_g="X" judet_g="CJ" />'], Bifa_E="0"), "D700", today=DAY)
    check("sediu cu adresă compusă: atributul numit, fără PDF", not sed.pdf and "judet_g" in sed.errors[0], sed.errors)
    if made_e.xml:
        miss = xfafill.compare(made_e.xml.replace('Imp_e="461"', 'Imp_e="452"'), ET.fromstring(rx))[0]
        check("compare: un rând schimbat de formular e o diferență (lipsește și e scris doar de formular)",
              len(miss) == 2 and "461" in miss[0] and "452" in miss[1], miss)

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
    check("un element de rând pe care formularul nu-l are e numit, fără PDF",
          not rows.pdf and "<sediu>" in rows.errors[0], rows.errors)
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
