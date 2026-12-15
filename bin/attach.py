"""Fișierele atașate PDF-ului (panoul „Atașamente” din editor): listă, scos, căutat, adăugat, șters.

Adăugarea și ștergerea scriu copia `_editat` de lângă original (regula editorului), cu Anulează. La formularele XFA
(ANAF) schimbarea e o actualizare incrementală: formularul și drepturile lui Adobe Reader rămân cum sunt. La celelalte
PDF-uri un fișier șters dispare de tot din copie. Un PDF semnat nu se schimbă: semnătura s-ar strica.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import fitz

import fx_sign

#: fișiere care pornesc programe: se salvează, dar nu se deschid direct dintr-un PDF
RISKY = {".exe", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".msi", ".msp",
         ".lnk", ".url", ".reg", ".jar", ".cpl", ".chm", ".application", ".appref-ms", ".settingcontent-ms", ".iso", ".img", ".vhd", ".py"}
TEXT = {".xml", ".txt", ".csv", ".json", ".html", ".htm", ".md", ".log", ".ini", ".xsd"}
MAX_ADD = 100_000_000


def _page_files(doc):
    for page in doc:
        for a in page.annots(types=[fitz.PDF_ANNOT_FILE_ATTACHMENT]):
            yield page, a


def _name(n: str) -> str:
    """PyMuPDF dă numele cu diacritice ca octeți UTF-8 citiți literă cu literă."""
    try:
        return n.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return n


def _delete(doc, i: int):
    """Perechea (nume, fișier) numărul i din listă. Document.embfile_del din PyMuPDF 1.27 scoate perechea greșită când i > 0."""
    from fitz import mupdf
    root = mupdf.pdf_dict_get(mupdf.pdf_trailer(fitz._as_pdf_document(doc)), mupdf.pdf_new_name("Root"))
    arr = root
    for key in ("Names", "EmbeddedFiles", "Names"):
        arr = mupdf.pdf_dict_get(arr, mupdf.pdf_new_name(key))
    mupdf.pdf_array_delete(arr, 2 * i + 1)
    mupdf.pdf_array_delete(arr, 2 * i)


def items(doc) -> list:
    """La nivelul documentului (cheia e<n>) și puse pe pagini (a<xref>)."""
    out = []
    for i in range(doc.embfile_count()):
        info = doc.embfile_info(i)
        out.append({"key": f"e{i}", "name": _name(info.get("filename") or info.get("name") or "") or f"atasament-{i + 1}",
                    "size": info["size"] if (info.get("size") or 0) > 0 else len(doc.embfile_get(i))})  # unele nu-și scriu mărimea
    for page, a in _page_files(doc):
        info = a.file_info
        out.append({"key": f"a{a.xref}", "name": info.get("filename") or f"atasament-{a.xref}", "size": max(0, info.get("size") or 0),
                    "page": page.number + 1})
    return out


def read(doc, key: str) -> tuple[str, bytes]:
    """(numele curat pentru disc, conținutul)."""
    item = next((i for i in items(doc) if i["key"] == key), None)
    if item is None:
        raise RuntimeError("Nu găsesc atașamentul.")
    if key.startswith("e"):
        data = doc.embfile_get(int(key[1:]))
    else:
        data = next(a.get_file() for _, a in _page_files(doc) if f"a{a.xref}" == key)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(item["name"].replace("\\", "/")).name).rstrip(". ")
    return name or "atasament", data


def search(doc, text: str) -> list:
    """Cheile atașamentelor care au `text` în nume sau, la fișierele text (XML, TXT…), în conținut."""
    q, hits = text.strip().casefold(), []
    for it in items(doc):
        found = q in it["name"].casefold()
        if not found and Path(it["name"]).suffix.lower() in TEXT:
            data = read(doc, it["key"])[1]
            enc = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
            found = q in data.decode(enc, "replace").casefold()
        if found:
            hits.append(it["key"])
    return hits


def _free(name: str, taken: set) -> str:
    p, n, out = Path(name), 2, name
    while out.casefold() in taken:
        out = f"{p.stem} ({n}){p.suffix}"
        n += 1
    taken.add(out.casefold())
    return out


def change(pdf: Path, add: list | None = None, remove: list | None = None) -> Path:
    """Copia `_editat` cu fișierele `add` atașate și fără cele din `remove` (cheile din items())."""
    files = []
    for f in add or []:
        p = Path(f)
        if p.stat().st_size > MAX_ADD:
            raise ValueError(f"„{p.name}” e prea mare (peste 100 MB).")
        files.append((p.name, p.read_bytes()))
    raw = pdf.read_bytes()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        if fx_sign.is_signed(doc):
            raise ValueError("PDF-ul e semnat: un atașament adăugat sau șters ar strica semnătura.")
    target = fx_sign.output_path(pdf, signed=False)
    tmp = target.with_name(f".{target.stem}.tmp.pdf")
    tmp.write_bytes(raw)
    try:
        with fitz.open(tmp) as doc:
            xfa, gone = fx_sign.is_xfa(doc), set(remove or [])
            if gone - {i["key"] for i in items(doc)}:
                raise RuntimeError("Nu găsesc atașamentul.")
            want = [read(doc, i["key"]) for i in items(doc) if i["key"] not in gone]
            for key in sorted((k for k in remove or [] if k[0] == "e"), key=lambda k: -int(k[1:])):
                _delete(doc, int(key[1:]))
            for page in doc:
                for a in list(page.annots(types=[fitz.PDF_ANNOT_FILE_ATTACHMENT])):
                    if f"a{a.xref}" in (remove or []):
                        page.delete_annot(a)
            taken = {i["name"].casefold() for i in items(doc)} | {n.casefold() for n in doc.embfile_names()}
            for name, data in files:
                name = _free(name, taken)
                doc.embfile_add(name, data, filename=name, ufilename=name)
                want.append((name, data))
            if (xfa or not remove) and doc.can_save_incrementally():
                doc.saveIncr()
                done = tmp
            else:
                done = tmp.with_name(f".{target.stem}.tmp2.pdf")
                doc.save(str(done), garbage=0 if xfa else 3, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        with fitz.open(done) as doc:
            if sorted(read(doc, i["key"]) for i in items(doc)) != sorted(want):  # exact ce era, minus / plus ce s-a cerut
                raise RuntimeError("Lista de atașamente a acestui PDF nu se poate schimba aici.")
        bak = fx_sign.backup_path(target)
        if target.exists():
            shutil.copy2(target, bak)
        elif bak.exists():
            bak.unlink()
        os.replace(done, target)
    finally:
        tmp.unlink(missing_ok=True)
        tmp.with_name(f".{target.stem}.tmp2.pdf").unlink(missing_ok=True)
    return target
