"""Actualizarea automată a aplicației instalate.

În fundal: întreabă GitHub care e ultima versiune lansată, descarcă PDF-Sign-Setup.exe și îi verifică amprenta
SHA-256 publicată de GitHub. Se instalează abia după ce se închide ultima fereastră (install_on_exit, chemat din
desktop.py), deci nu întrerupe niciodată lucrul. Orice eroare rămâne în jurnal: aplicația merge mai departe.

Doar aplicația din %LOCALAPPDATA%\\Programs se actualizează singură; modul din Claude și folderul de build, nu.
La teste: FX_UPDATE_API (altă adresă în loc de GitHub) și FX_INSTALL_DIR (alt folder de instalare).
"""
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlparse

from fx_sign import STATE

REPO = "FintaxyOrg/FintaxyPDFEditor"
ASSET = "PDF-Sign-Setup.exe"
API = os.environ.get("FX_UPDATE_API") or f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
FOLDER = STATE / "update"
INFO = FOLDER / "state.json"
LOG = FOLDER / "install.log"
EVERY = 4 * 3600        # cât de des întrebăm GitHub (și peste reporniri: limita lui e pe adresa de internet a biroului)
MAX_SIZE = 600 << 20
TRIES, PAUSE = 3, 24 * 3600  # după 3 instalări nereușite, mai încercăm o dată pe zi

_LOCK = threading.Lock()
NOW = {"restart": False, "path": ""}  # „Actualizează acum”: după instalare se redeschide documentul
UPDATED = {"version": ""}             # versiunea proaspăt instalată, de anunțat o dată


def log(text: str):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + "actualizare: " + text, file=sys.stderr, flush=True)


def current() -> str:
    import desktop
    return desktop.app_version()


def number(version: str) -> tuple:
    """„v0.27.0” -> (0, 27, 0); orice altceva -> () (mai mică decât orice versiune)."""
    v = str(version or "").strip().lstrip("v")
    return tuple(int(x) for x in v.split(".")) if re.fullmatch(r"\d+(\.\d+){1,3}", v) else ()


def install_dir() -> Path:
    return Path(os.environ.get("FX_INSTALL_DIR") or Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Fintaxy PDF Sign")


def enabled() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    try:
        return Path(sys.executable).resolve().parent == install_dir().resolve()
    except OSError:
        return False


def load() -> dict:
    try:
        d = json.loads(INFO.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(**changes) -> dict:
    with _LOCK:
        d = {**load(), **changes}
        FOLDER.mkdir(parents=True, exist_ok=True)
        tmp = INFO.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, INFO)
        return d


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pick(release: dict) -> dict:
    """Ce descărcăm dintr-o lansare GitHub, sau {} dacă nu e o versiune mai nouă, întreagă și cu amprentă."""
    if release.get("draft") or release.get("prerelease"):
        return {}
    new, mine = number(release.get("tag_name")), number(current())
    if not new or not mine or new <= mine:
        return {}
    for a in release.get("assets") or []:
        if a.get("name") != ASSET:
            continue
        url, digest = str(a.get("browser_download_url") or ""), str(a.get("digest") or "")
        trusted = url.startswith(DOWNLOADS) or (os.environ.get("FX_UPDATE_API") and urlparse(url).netloc == urlparse(API).netloc)
        if trusted and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) and 0 < int(a.get("size") or 0) <= MAX_SIZE:
            return {"version": ".".join(map(str, new)), "url": url, "sha256": digest[7:], "size": int(a["size"])}
    return {}


def download(new: dict) -> Path:
    import requests
    FOLDER.mkdir(parents=True, exist_ok=True)
    target = FOLDER / f"PDF-Sign-Setup-{new['version']}.exe"
    if target.exists() and sha256(target) == new["sha256"]:
        return target
    part = target.with_suffix(".part")
    for old in FOLDER.glob("PDF-Sign-Setup-*"):
        if old != part:
            old.unlink(missing_ok=True)
    have = part.stat().st_size if part.exists() else 0
    if have >= new["size"]:
        part.unlink()
        have = 0
    with requests.get(new["url"], headers={"Range": f"bytes={have}-"} if have else {}, stream=True, timeout=(20, 60)) as r:
        r.raise_for_status()
        if have and r.status_code != 206:  # serverul nu știe reluare: de la capăt
            have = 0
        with open(part, "ab" if have else "wb") as f:
            for chunk in r.iter_content(1 << 18):
                have += len(chunk)
                if have > new["size"]:
                    break
                f.write(chunk)
    if have < new["size"]:
        raise RuntimeError("descărcarea s-a întrerupt; se reia data viitoare")
    if sha256(part) != new["sha256"]:
        part.unlink()
        raise RuntimeError("fișierul descărcat nu are amprenta publicată; l-am șters")
    os.replace(part, target)
    return target


def check():
    """O verificare: versiune nouă -> descărcată, verificată și pusă la așteptat până se închide aplicația."""
    import requests
    r = requests.get(API, headers={"Accept": "application/vnd.github+json"}, timeout=(15, 30))
    r.raise_for_status()
    new = pick(r.json())
    if new:
        log(f"versiunea {new['version']} se descarcă")
        target = download(new)
        again = {} if load().get("version") == new["version"] else {"tries": 0, "tried": 0}
        save(version=new["version"], file=target.name, sha256=new["sha256"], **again)
        log(f"versiunea {new['version']} e gata; se instalează la închidere")
    save(checked=time.time())


def ready() -> str:
    """Versiunea descărcată care așteaptă închiderea aplicației, sau ''."""
    if not enabled():
        return ""
    d = load()
    ok = number(d.get("version")) > number(current()) and d.get("file") and (FOLDER / Path(d["file"]).name).is_file()
    return d["version"] if ok else ""


def _loop():
    time.sleep(float(os.environ.get("FX_UPDATE_DELAY") or 20))  # întâi se deschide documentul
    while True:
        try:
            if not 0 <= time.time() - float(load().get("checked") or 0) < EVERY:
                check()
        except Exception as err:  # fără internet, GitHub ocupat, disc plin: mai încercăm peste o jumătate de oră
            log(f"{type(err).__name__}: {err}")
        time.sleep(1800)


def start():
    """La pornirea aplicației: curăță după o actualizare reușită și pornește verificarea din fundal."""
    if not enabled():
        return
    try:
        import desktop
        mine, before = current(), desktop.settings().get("lastVersion")
        if before != mine:
            desktop.save_settings(lastVersion=mine)
            if before and number(mine) > number(before):
                UPDATED["version"] = mine
        d = load()
        if d.get("version") and number(d["version"]) <= number(mine):
            for old in FOLDER.glob("PDF-Sign-Setup-*"):
                old.unlink(missing_ok=True)
            save(version="", file="", sha256="", tries=0, tried=0)
        elif d.get("tries") and LOG.exists():
            log("instalarea trecută nu a reușit: " + LOG.read_text(encoding="utf-8", errors="replace").strip()[-600:])
    except Exception:
        traceback.print_exc(file=sys.stderr)
    threading.Thread(target=_loop, daemon=True).start()


def install_on_exit() -> bool:
    """Chemat după ce s-a închis ultima fereastră: pornește instalatorul, care așteaptă să ieșim și înlocuiește aplicația.
    Dacă omul redeschide aplicația între timp, instalatorul renunță și rămâne pentru închiderea următoare."""
    try:
        version = ready()
        if not version:
            return False
        d = load()
        if not NOW["restart"] and int(d.get("tries") or 0) >= TRIES and time.time() - float(d.get("tried") or 0) < PAUSE:
            return False
        setup = FOLDER / Path(d["file"]).name
        if sha256(setup) != d.get("sha256"):
            setup.unlink()
            save(version="", file="", sha256="", checked=0)
            log("fișierul descărcat s-a schimbat pe disc; l-am șters")
            return False
        save(tries=int(d.get("tries") or 0) + 1, tried=time.time())
        LOG.unlink(missing_ok=True)
        args = [str(setup), "/silent", "/auto", "/log", str(LOG)]
        if NOW["restart"]:
            args += ["/open", NOW["path"]] if NOW["path"] else ["/open"]
        # PyInstaller lasă copiilor folderul lui de DLL-uri: fără resetare, instalatorul ar ține ocupat ce trebuie să înlocuiască.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(args, cwd=tempfile.gettempdir(), close_fds=True, creationflags=flags,
                         env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        log(f"instalez {version}")
        return True
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return False
