"""PDF Sign ca aplicație separată pe calculator: același editor ca în panoul lui Claude, fără Claude deschis.

  pythonw desktop.py [PDF ...]   -> deschide fiecare PDF într-o fereastră; fără PDF întreabă care

Un singur server pentru toate ferestrele (portul și tokenul în app.json); se oprește singur când se
închide ultima fereastră. Comentariile „pentru AI” pleacă la aplicația aleasă în editor (Claude Code,
Claude, ChatGPT, Gemini sau doar în clipboard), alegerea rămâne ținută minte în settings.json.
"""
import functools
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fx_sign import STATE  # noqa: E402

APP_FILE = STATE / "app.json"
SETTINGS = STATE / "settings.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---------- setări ----------


def settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**changes) -> dict:
    s = {**settings(), **changes}
    STATE.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    return s


def library() -> str:
    import fx_sign
    return fx_sign.default_library()


# ---------- alegerea fișierului ----------

_PICK = threading.Lock()


def pick_pdf(initial: str = "") -> str:
    """Fereastra Windows de alegere a unui PDF (merge și din firele serverului)."""
    import tkinter as tk
    from tkinter import filedialog
    folder = initial if initial and os.path.isdir(initial) else settings().get("lastDir", "")
    with _PICK:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)  # altfel apare în spatele editorului
        try:
            en = english()
            p = filedialog.askopenfilename(parent=root, title="Choose the PDF" if en else "Alege PDF-ul", initialdir=folder or None,
                                           filetypes=[("PDF, Word, Markdown", "*.pdf *.docx *.doc *.docm *.dotx *.dot *.rtf *.odt *.md *.markdown"),
                                                      ("PDF documents" if en else "Documente PDF", "*.pdf"),
                                                      ("All files" if en else "Toate fișierele", "*.*")])
        finally:
            root.destroy()
    if not p:
        return ""
    p = str(Path(p))
    save_settings(lastDir=str(Path(p).parent))
    return p


def pick_save(initial: str = "", name: str = "", any_type: bool = False) -> str:
    """Fereastra Windows „Salvează ca”: unde și cu ce nume se scrie PDF-ul (any_type: orice fișier, ex. un atașament). "" = omul renunță."""
    test = os.environ.get("FX_TEST_SAVEAS")  # testele dau calea prin mediu, fără fereastră
    if test is not None:
        return test
    import tkinter as tk
    from tkinter import filedialog
    folder = initial if initial and os.path.isdir(initial) else settings().get("lastDir", "")
    with _PICK:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            en = english()
            p = filedialog.asksaveasfilename(parent=root, title="Save as" if en else "Salvează ca", initialdir=folder or None,
                                             initialfile=name or None, defaultextension=Path(name).suffix if any_type else ".pdf",
                                             filetypes=[("All files" if en else "Toate fișierele", "*.*") if any_type
                                                        else ("PDF documents" if en else "Documente PDF", "*.pdf")])
        finally:
            root.destroy()
    if not p:
        return ""
    p = Path(p)
    if not any_type and p.suffix.lower() != ".pdf":
        p = p.with_name(p.name + ".pdf")
    save_settings(lastDir=str(p.parent))
    return str(p)


PICK_KINDS = {  # ce se poate alege la „Adaugă fișiere”: semnarea în bloc, unirea, imaginile, documentele Office
    "pdf": (("Documente PDF", "PDF documents"), "*.pdf"),
    "image": (("Imagini", "Images"), "*.jpg *.jpeg *.png *.bmp *.gif *.tif *.tiff *.webp"),
    "office": (("Word, Excel, PowerPoint", "Word, Excel, PowerPoint"), "*.doc *.docx *.rtf *.odt *.txt *.xls *.xlsx *.csv *.ods *.ppt *.pptx *.odp"),
    "any": (("Documente", "Documents"), "*.doc *.docx *.rtf *.odt *.txt *.xls *.xlsx *.csv *.ods *.ppt *.pptx *.odp *.odg *.vsd *.vsdx *.pub *.wpd *.html *.htm *.xml *.svg *.png *.jpg *.jpeg *.bmp *.tif *.tiff"),
    "svg": (("Desene SVG", "SVG drawings"), "*.svg"),
    "web": (("HTML, Markdown", "HTML, Markdown"), "*.html *.htm *.md *.markdown *.txt"),
    "all": (("Toate fișierele", "All files"), "*.*"),
    "anaf": (("Declarații (XML sau PDF)", "Tax returns (XML or PDF)"), "*.xml *.pdf"),
}


def pick_pdfs(initial: str = "", kind: str = "pdf") -> list:
    """Mai multe fișiere deodată (Ctrl/Shift + click): PDF-uri, imagini sau documente Office."""
    test = os.environ.get("FX_TEST_PICK")  # testele dau căile prin mediu, fără fereastră
    if test is not None:
        return [p for p in test.split("|") if p]
    import tkinter as tk
    from tkinter import filedialog
    folder = initial if initial and os.path.isdir(initial) else settings().get("lastDir", "")
    (ro, en_label), pattern = PICK_KINDS.get(kind, PICK_KINDS["pdf"])
    with _PICK:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            en = english()
            ps = filedialog.askopenfilenames(parent=root, title="Choose the files" if en else "Alege fișierele",
                                             initialdir=folder or None, filetypes=[(en_label if en else ro, pattern)])
        finally:
            root.destroy()
    ps = [str(Path(p)) for p in ps or []]
    if ps:
        save_settings(lastDir=str(Path(ps[-1]).parent))
    return ps


# ---------- aplicațiile AI ----------

APPS = [
    {"id": "chat", "name": "Claude, aici în PDF Sign", "hint": "chatul din dreapta; Claude vede PDF-ul și captura"},
    {"id": "claude", "name": "Claude Desktop", "hint": "aplicația Claude; captura e în clipboard (Ctrl+V)"},
    {"id": "claude-code", "name": "Claude Code", "hint": "terminal în folderul PDF-ului; vede PDF-ul și captura"},
    {"id": "chatgpt", "name": "ChatGPT", "hint": "chatgpt.com; captura e în clipboard (Ctrl+V)"},
    {"id": "gemini", "name": "Gemini", "hint": "textul e în clipboard: lipește-l cu Ctrl+V"},
    {"id": "copy", "name": "Clipboard", "hint": "doar copiază textul (și captura), lipești unde vrei"},
]
APP_BY_ID = {a["id"]: a for a in APPS}


def current_ai() -> str:
    ai = settings().get("ai", "")
    if ai in APP_BY_ID:
        return ai
    try:  # nimic ales încă: chatul din editor dacă e gata de folosit, altfel aplicația Claude
        import acp_chat
        return "chat" if acp_chat.status()["available"] else "claude"
    except Exception:
        return "claude"


@functools.lru_cache(maxsize=1)
def app_version() -> str:
    """Versiunea aplicației: version.txt lângă PDF Sign.exe (portabil) sau plugin.json (din cod). Citită o singură dată:
    dacă fișierele se actualizează cât rulează, rămâne versiunea pornită."""
    here = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
    try:
        if getattr(sys, "frozen", False):
            return (here / "version.txt").read_text(encoding="ascii").strip()
        return json.loads((here / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return ""


def english() -> bool:
    return settings().get("lang") == "en"


def message(c: dict, path: str) -> str:
    """La fel ca commentMessage din hooks/register.tsx (în engleză când editorul e în engleză)."""
    en = english()
    head = "PDF comment (#{n}, page {p}): {t}" if en else "Comentariu în PDF (#{n}, pagina {p}): {t}"
    lines = [head.format(n=c.get("number", "?"), p=c.get("page"), t=str(c.get("text", "")).strip()),
             f"{'File' if en else 'Fișier'}: {path}"]
    ctx = str(c.get("context") or "").strip()
    if c.get("kind") == "region":
        if ctx:
            lines.append(f"Selected area contains: “{ctx}”" if en else f"Zona selectată conține: „{ctx}”")
        if c.get("capture"):
            lines.append(f"{'Area capture' if en else 'Captura zonei'}: {c['capture']}")
    elif ctx:
        lines.append(f"Next to the text: “{ctx}”" if en else f"Lângă textul: „{ctx}”")
    return "\n".join(lines)


def clipboard(text: str = "", image: str = ""):
    """Textul și/sau imaginea în clipboard (o singură copiere, ambele formate)."""
    ps = ("Add-Type -AssemblyName System.Windows.Forms, System.Drawing;"
          "$d = New-Object System.Windows.Forms.DataObject;"
          "if ($env:FX_TEXT) { $d.SetText([IO.File]::ReadAllText($env:FX_TEXT, [Text.Encoding]::UTF8)) };"
          "if ($env:FX_IMAGE) { $d.SetImage([System.Drawing.Image]::FromFile($env:FX_IMAGE)) };"
          "[System.Windows.Forms.Clipboard]::SetDataObject($d, $true)")
    env = {**os.environ, "FX_TEXT": "", "FX_IMAGE": image if image and os.path.isfile(image) else ""}
    if text:
        f = STATE / "ai" / "clipboard.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        env["FX_TEXT"] = str(f)
    subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], env=env, creationflags=NO_WINDOW,
                   capture_output=True, timeout=30)


def claude_code(text: str, folder: str, cid: str):
    """Claude Code într-un terminal nou, pornit în folderul PDF-ului, cu comentariul ca prim mesaj."""
    work = STATE / "ai"
    work.mkdir(parents=True, exist_ok=True)
    msg = work / f"{cid}.txt"
    # Ghilimelele drepte se pierd la trecerea argumentului spre node în PowerShell 5.1.
    msg.write_text(text.replace('"', "”"), encoding="utf-8")
    script = work / f"{cid}.ps1"
    script.write_text(
        "$Host.UI.RawUI.WindowTitle = 'Claude Code - PDF Sign'\n"
        f"Set-Location -LiteralPath '{folder.replace(chr(39), chr(39) * 2)}'\n"
        f"$m = [IO.File]::ReadAllText('{str(msg).replace(chr(39), chr(39) * 2)}', [Text.Encoding]::UTF8)\n"
        "claude $m\n",
        encoding="utf-8-sig")
    args = ["powershell.exe", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    wt = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "wt.exe"
    if wt.exists():
        subprocess.Popen([str(wt), "-d", folder, *args], close_fds=True)
    else:
        subprocess.Popen(args, cwd=folder, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)


def send(app: str, c: dict, path: str) -> dict:
    app = app if app in APP_BY_ID else current_ai()
    text = message(c, path)
    image = c.get("capture") or ""
    if app == "claude-code":
        claude_code(text, str(Path(path).parent), c["id"])
        note = "Am deschis Claude Code în folderul PDF-ului, cu comentariul ca prim mesaj."
    elif app in ("claude", "chatgpt"):
        if image:
            clipboard(image=image)
        q = urllib.parse.quote(text)
        if app == "claude":
            try:  # aplicația desktop deschide linkul claude:// ; fără ea, claude.ai în browser
                os.startfile(f"claude://claude.ai/new?q={q}")
            except OSError:
                os.startfile(f"https://claude.ai/new?q={q}")
        else:
            os.startfile(f"https://chatgpt.com/?q={q}")
        name = APP_BY_ID[app]["name"]
        note = f"Am deschis {name} cu comentariul." + (" Captura e în clipboard: lipește-o cu Ctrl+V." if image else "")
    elif app == "gemini":
        clipboard(text=text)
        os.startfile("https://gemini.google.com/app")
        note = "Am deschis Gemini; comentariul e în clipboard: lipește-l cu Ctrl+V." + (
            f" Captura: {image}" if image else "")
    else:
        clipboard(text=text, image=image)
        note = "Comentariul" + (" și captura sunt" if image else " e") + " în clipboard."
    save_settings(ai=app)
    return {"app": app, "name": APP_BY_ID[app]["name"], "note": note}


# ---------- pornirea aplicației ----------

def running():
    """Serverul pornit deja de altă fereastră, dacă mai răspunde."""
    try:
        info = json.loads(APP_FILE.read_text(encoding="utf-8"))
        url = f"http://127.0.0.1:{info['port']}/api/info?t={urllib.parse.quote(info['token'])}"
        with urllib.request.urlopen(url, timeout=3) as r:
            if json.loads(r.read()).get("standalone"):
                return info
    except Exception:
        pass
    return None


def editor_url(port: int, token: str, path: str) -> str:
    q = {"t": token, "path": path}
    if not path:
        q["pick"] = "1"  # ecranul de start deschide singur alegerea fișierului (după ce ghidul a fost parcurs)
    return f"http://127.0.0.1:{port}/?" + urllib.parse.urlencode(q)


def alert(text: str):
    """Mesaj vizibil: aplicația n-are consolă, deci fără el o pornire nereușită arată ca și cum nu s-ar fi întâmplat nimic."""
    print(text)
    if os.environ.get("FX_TEST_ALERT"):  # la teste: în fișier, nu pe ecranul omului
        Path(os.environ["FX_TEST_ALERT"]).write_text(text, encoding="utf-8")
        return
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "PDF Sign", 0x30 | 0x10000)  # semnul de atenție, în față


def existing(arg: str) -> str:
    """Calea fișierului primit de la Windows, sau "" dacă nu există. Căile de peste 260 de caractere (dosare de clienți
    pe Drive) se citesc doar cu prefixul \\\\?\\ când Windows nu are activate căile lungi."""
    if not arg.strip():
        return ""
    if Path(arg).is_file():
        return str(Path(arg).resolve())
    p = os.path.abspath(arg)
    if p.startswith("\\\\"):
        return ""
    long = "\\\\?\\" + p
    return long if os.path.isfile(long) else ""


def main(argv: list):
    try:
        start(argv)
    except (Exception, SystemExit) as err:
        import traceback
        traceback.print_exc()
        alert(("PDF Sign could not start:" if english() else "PDF Sign nu a putut porni:") + f"\n{err}")
        sys.exit(1)


def start(argv: list):
    STATE.mkdir(parents=True, exist_ok=True)
    # pythonw n-are consolă: ce ar fi mers pe stdout (evenimentele) și erorile merg în jurnal.
    log = open(STATE / "app-log.txt", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + "start " + " | ".join(argv))

    files = [f for f in map(existing, argv) if f]
    missing = [a for a in argv if a.strip() and not existing(a)]
    if missing:
        alert(("Can't find the file:" if english() else "Nu găsesc fișierul:") + "\n" + "\n".join(missing))
        if not files:
            return
    if not files:
        # Fără PDF: ecranul de start. Fereastra de ales fișierul se deschide din el (singură, după prima pornire),
        # iar dacă omul renunță, aplicația rămâne deschisă.
        files = [""]
    else:
        save_settings(lastDir=str(Path(files[-1]).parent))

    import fx_sign
    info = running()
    if info:
        for f in files:
            fx_sign.window(editor_url(info["port"], info["token"], f))
        return

    import editor_server
    srv = editor_server.make_server(library(), standalone=True)
    port = srv.server_address[1]
    APP_FILE.write_text(json.dumps({"port": port, "token": editor_server.TOKEN, "pid": os.getpid()}), encoding="utf-8")
    try:
        for f in files:
            fx_sign.window(editor_url(port, editor_server.TOKEN, f))
        editor_server.run(srv)
    finally:
        try:
            if json.loads(APP_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
                APP_FILE.unlink()
        except (OSError, ValueError):
            pass
        print(time.strftime("%Y-%m-%d %H:%M:%S ") + "stop")
    import updater
    updater.install_on_exit()


if __name__ == "__main__":
    main(sys.argv[1:])
