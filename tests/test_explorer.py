"""„Arată în Explorer”: comanda trimisă la Windows, pentru căi cu spații, virgule, diacritice; fișiere mutate; Word / Markdown.

  python tests/test_explorer.py [--real]      --real: deschide pe bune o fereastră Explorer, verifică folderul și o închide
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pdfsign-explorer-")).resolve()
os.environ["FX_STATE"] = str(tmp / "state")
(tmp / "state").mkdir()
sys.path.insert(0, str(ROOT / "bin"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import editor_server  # noqa: E402
import winenv  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)


def windows():
    """Ferestrele Explorer deschise: handle -> (folder, fișierele selectate)."""
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $o=@((New-Object -ComObject Shell.Application).Windows() | Where-Object { $_.FullName -like '*explorer.exe' } | "
          "ForEach-Object { @{h=[int64]$_.HWND; d=$_.Document.Folder.Self.Path; s=@($_.Document.SelectedItems() | ForEach-Object { $_.Path })} }); ConvertTo-Json -InputObject $o -Depth 4 -Compress")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, encoding="utf-8")
    return {w["h"]: (w["d"], w["s"]) for w in json.loads(r.stdout or "[]")}


def main():
    folder = tmp / "D700 Ion Popescu, în lucru & gata"
    folder.mkdir()
    pdf = folder / "D700_2026_12 recipisă.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    check("fișier: ghilimelele stau doar pe cale", winenv.explorer_cmd(pdf) == f'explorer.exe /select,"{pdf}"', winenv.explorer_cmd(pdf))
    check("calea cu / e întoarsă la \\", winenv.explorer_cmd(pdf.as_posix()) == f'explorer.exe /select,"{pdf}"')
    check("folder", winenv.explorer_cmd(folder) == f'explorer.exe "{folder}"')
    check("fișier mutat: folderul lui", winenv.explorer_cmd(folder / "lipsă.pdf") == f'explorer.exe "{folder}"')
    try:
        winenv.explorer_cmd(tmp / "nu exista" / "x.pdf")
        check("folder dispărut: mesaj, nu Documents", False)
    except FileNotFoundError:
        check("folder dispărut: mesaj, nu Documents", True)
    src = (ROOT / "bin" / "editor_server.py").read_text(encoding="utf-8")
    check("serverul nu mai cheamă explorer.exe direct", "explorer.exe" not in src)
    cache = tmp / "state" / "md" / "abc"
    cache.mkdir(parents=True)
    (cache / "nota.pdf").write_bytes(b"%PDF-1.4")
    (cache / "origin.json").write_text(json.dumps({"source": str(folder / "nota.md")}), encoding="utf-8")
    check("Markdown / Word: se arată fișierul omului", editor_server.md_source(str(cache / "nota.pdf")) == folder / "nota.md")

    import desktop
    check("calea de la Windows: fișierul existent", desktop.existing(str(pdf)) == str(pdf))
    check("calea de la Windows: fișier lipsă", desktop.existing(str(folder / "lipsă.pdf")) == "")
    real = Path.is_file
    Path.is_file = lambda self: False  # ca pe un PC fără căi lungi activate
    try:
        check("cale lungă: prefixul care o face citibilă", desktop.existing(str(pdf)) == "\\\\?\\" + str(pdf), desktop.existing(str(pdf)))
    finally:
        Path.is_file = real
    check("cale lungă: Explorer o primește fără prefix", winenv.explorer_cmd("\\\\?\\" + str(pdf)) == f'explorer.exe /select,"{pdf}"')
    out = sys.stdout  # start() mută stdout în jurnal
    os.environ["FX_TEST_ALERT"] = str(tmp / "alert.txt")
    desktop.start([str(folder / "lipsă.pdf")])
    sys.stdout = out
    check("fișier lipsă: mesaj cu calea lui", "lipsă.pdf" in (tmp / "alert.txt").read_text(encoding="utf-8"))
    if "--real" in sys.argv:
        before = windows()
        winenv.show_in_explorer(pdf)
        new = {}
        for _ in range(20):
            time.sleep(0.7)
            new = {h: w for h, w in windows().items() if h not in before}
            if any(s for _d, s in new.values()):
                break
        check("Explorer deschide folderul, cu fișierul selectat", any(Path(d) == folder and [Path(x) for x in s] == [pdf] for d, s in new.values()), new)
        for h, (d, _s) in new.items():
            if Path(d) == folder:
                winenv.user32.PostMessageW(winenv.HWND(h), 0x0010, 0, 0)


if __name__ == "__main__":
    main()
    if FAILED:
        print(f"{len(FAILED)} TESTE PICATE: {FAILED}")
        sys.exit(1)
    print("ARATĂ ÎN EXPLORER: TOATE TESTELE AU TRECUT")
