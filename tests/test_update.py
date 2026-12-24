"""Actualizarea automată (bin/updater.py), cu un GitHub simulat pe calculatorul ăsta.

  python tests/test_update.py            alegerea versiunii, descărcarea, reluarea, fișierul stricat
  python tests/test_update.py --kit      și cap-coadă, cu kitul din dist\\: o copie „mai veche”, într-un folder de test,
                                         se actualizează la închidere (nu atinge aplicația instalată a omului)
"""
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pdfsign-update-")).resolve()
STATE = tmp / "state"
STATE.mkdir()
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FAILED = []
SERVED = {"release": {}, "file": b"", "ranges": True, "asked": []}


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail != "" and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)
    return ok


class GitHub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        SERVED["asked"].append((self.path, self.headers.get("Range")))
        if self.path == "/latest":
            body, code = json.dumps(SERVED["release"]).encode(), 200
        else:
            body, code = SERVED["file"], 200
            rng = self.headers.get("Range")
            if rng and SERVED["ranges"]:
                body, code = body[int(rng[6:].rstrip("-")):], 206
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


gh = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
threading.Thread(target=gh.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{gh.server_address[1]}"


def release(version, data, digest=None, **more):
    SERVED["file"] = data
    SERVED["release"] = {"tag_name": f"v{version}", "draft": False, "prerelease": False, "assets": [
        {"name": "PDF-Sign-win64.zip", "browser_download_url": f"{BASE}/zip", "digest": "sha256:" + "0" * 64, "size": 5},
        {"name": "PDF-Sign-Setup.exe", "browser_download_url": f"{BASE}/setup", "size": len(data),
         "digest": "sha256:" + (digest or hashlib.sha256(data).hexdigest())}], **more}
    return SERVED["release"]


def units():
    os.environ.update(FX_STATE=str(STATE), FX_UPDATE_API=f"{BASE}/latest", FX_INSTALL_DIR=str(tmp / "app"))
    sys.path.insert(0, str(ROOT / "bin"))
    import updater as u
    print("== alegerea versiunii ==")
    check("din cod (neinstalată) nu se actualizează", not u.enabled())
    u.current = lambda: "0.27.0"
    data = os.urandom(3 << 20)
    check("versiune mai nouă", u.pick(release("0.28.0", data)).get("version") == "0.28.0")
    check("0.100 e mai nouă decât 0.27", bool(u.pick(release("0.100.0", data))))
    check("aceeași versiune: nimic", not u.pick(release("0.27.0", data)))
    check("versiune mai veche: nimic", not u.pick(release("0.26.9", data)))
    check("etichetă ciudată: nimic", not u.pick(release("nightly", data)))
    check("ciornă sau de probă: nimic", not u.pick(release("0.28.0", data, draft=True)) and not u.pick(release("0.28.0", data, prerelease=True)))
    r = release("0.28.0", data)
    r["assets"][1]["digest"] = None
    check("fără amprentă: nimic", not u.pick(r))
    r = release("0.28.0", data)
    r["assets"][1]["browser_download_url"] = "https://exemplu.ro/PDF-Sign-Setup.exe"
    check("de pe alt site: nimic", not u.pick(r))
    r["assets"] = r["assets"][:1]
    check("lansare fără kit (încă se urcă): nimic", not u.pick(r))

    print("== descărcarea ==")
    u.enabled = lambda: True
    release("0.28.0", data, digest="a" * 64)
    try:
        u.check()
        check("fișier stricat: eroare", False)
    except RuntimeError:
        check("fișier stricat: șters, nimic de instalat", not u.ready() and not list(u.FOLDER.glob("PDF-Sign-Setup-*")))
    release("0.28.0", data)
    part = u.FOLDER / "PDF-Sign-Setup-0.28.0.part"
    part.write_bytes(data[:1 << 20])
    SERVED["asked"].clear()
    u.check()
    check("descărcare întreruptă: se reia de unde a rămas", ("/setup", f"bytes={1 << 20}-") in SERVED["asked"], SERVED["asked"])
    f = u.FOLDER / "PDF-Sign-Setup-0.28.0.exe"
    check("fișierul e întreg și versiunea e gata", u.ready() == "0.28.0" and f.read_bytes() == data, u.load())
    SERVED["asked"].clear()
    u.check()
    check("a doua verificare nu mai descarcă", [a[0] for a in SERVED["asked"]] == ["/latest"], SERVED["asked"])
    SERVED["ranges"] = False
    f.unlink()
    part.write_bytes(data[:1 << 20])
    u.check()
    check("server fără reluare: de la capăt", f.read_bytes() == data)
    SERVED["ranges"] = True
    newer = os.urandom(1 << 20)
    release("0.29.0", newer)
    u.check()
    check("apare una și mai nouă: o înlocuiește", u.ready() == "0.29.0" and not f.exists())

    print("== la închidere ==")
    started = []
    real = u.subprocess.Popen
    u.subprocess.Popen = lambda a, **k: started.append(a)
    try:
        (u.FOLDER / "PDF-Sign-Setup-0.29.0.exe").write_bytes(b"altceva")
        check("fișier schimbat pe disc: nu se instalează", not u.install_on_exit() and not started and not u.ready())
        u.check()
        for _ in range(u.TRIES):
            u.install_on_exit()
        check("instalatorul pornește tăcut", len(started) == u.TRIES and started[0][1:3] == ["/silent", "/auto"], started)
        check("după 3 eșecuri: pauză o zi", not u.install_on_exit())
        u.NOW.update(restart=True, path=r"C:\Acte noi\contract.pdf")
        check("„Actualizează acum” trece peste pauză și redeschide documentul",
              u.install_on_exit() and started[-1][-2:] == ["/open", r"C:\Acte noi\contract.pdf"], started[-1:])
    finally:
        u.subprocess.Popen = real


# ---------- cap-coadă, cu kitul construit ----------

PORT = "8798"


def api(path, body=None, timeout=4):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/{path}?t=test", headers={"Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def wait(fn, seconds, step=0.5):
    end = time.time() + seconds
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


def close_windows():
    """Ca butonul X, apoi cu forța dacă Edge nu răspunde; doar ferestrele testului."""
    ps = (f"Get-CimInstance Win32_Process | Where-Object {{ $_.Name -eq 'msedge.exe' -and $_.CommandLine -match '--app=http://127.0.0.1:{PORT}/' }} "
          "| ForEach-Object { $_.ProcessId }")
    for force in ([], ["/T", "/F"]):
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
        for pid in r.stdout.split():
            subprocess.run(["taskkill", "/PID", pid, *force], capture_output=True)
        time.sleep(3)


def running(folder: Path, name: str = "", by_command: bool = False) -> int:
    """Câte procese rulează din folder (sau îl au în linia de comandă)."""
    where = "CommandLine" if by_command else "ExecutablePath"
    ps = f"@(Get-CimInstance Win32_Process -Filter \"Name<>'powershell.exe'\" | Where-Object {{ $_.Name -like '{name}*' -and $_.{where} -like '*{folder}*' }}).Count"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    return int(r.stdout.strip() or 0)


def files(folder: Path) -> dict:
    return {str(x.relative_to(folder)): x.stat().st_size for x in folder.rglob("*") if x.is_file()}


def installer_done(folder: Path) -> bool:
    """Așteaptă să se termine instalatorul pornit la închiderea aplicației, după proces, nu după un timp fix: pe un
    calculator încărcat durează și câteva minute. Abia atunci sunt șterse resturile, scris jurnalul și eliberat kitul."""
    ps = f"@(Get-Process -Name 'PDF-Sign-Setup-*' -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{folder}\\*' }}).Count"

    def none():
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
        return r.returncode == 0 and r.stdout.strip() == "0"
    return bool(wait(none, 600, 1))


def kit():
    dist = ROOT / "dist"
    want = (dist / "PDF Sign" / "version.txt").read_text().strip()
    setup = (dist / "PDF-Sign-Setup.exe").read_bytes()
    app = tmp / "Aplicatie de test" / "Fintaxy PDF Sign"
    state = tmp / "state-kit"
    doc = tmp / "acte noi" / "contract.pdf"
    doc.parent.mkdir()
    import fitz
    d = fitz.open()
    d.new_page().insert_text((72, 72), "Contract de test")
    d.save(doc)
    env = {**os.environ, "FX_STATE": str(state), "FX_PORT": PORT, "FX_TOKEN": "test", "FX_NO_COMPONENTS": "1", "FX_WINDOW_POS": "-3000,100",
           "FX_UPDATE_API": f"{BASE}/latest", "FX_INSTALL_DIR": str(app), "FX_UPDATE_DELAY": "2"}
    version = lambda: (app / "version.txt").read_text().strip()  # noqa: E731
    shutil.copytree(dist / "PDF Sign", app)

    def old():
        (app / "version.txt").write_text("0.26.9\n")
        # aplicația abia închisă mai poate ține jurnalul deschis câteva secunde
        if not wait(lambda: (shutil.rmtree(state, ignore_errors=True), not state.exists())[1], 120):
            raise RuntimeError(f"Folderul de stare e încă folosit: {[x.name for x in state.rglob('*')][:20]}")
        state.mkdir()
        (state / "settings.json").write_text(json.dumps({"onboarded": "test", "lastVersion": "0.26.9"}), encoding="utf-8")

    def launch():
        p = subprocess.Popen([str(app / "PDF Sign.exe"), str(doc)], env=env, cwd=str(app))
        return p if check("aplicația pornește", wait(lambda: api("info").get("ok"), 60)) else p

    try:
        print("== cap-coadă: se instalează singură la închidere ==")
        old()
        release(want, setup)
        (app / "rest-vechi.txt").write_text("din versiunea veche")
        p = launch()
        check("versiunea veche pornește fără mesaj", api("info").get("updated") == "")
        check("versiunea nouă se descarcă în fundal", wait(lambda: api("ping", {"id": "test"}).get("update") == want, 60))
        api("bye", {"id": "test"})
        check("cât e deschisă, nu se schimbă nimic", version() == "0.26.9" and p.poll() is None)
        close_windows()
        check("aplicația se oprește", wait(lambda: p.poll() is not None, 60))
        check("instalatorul termină", installer_done(state))
        check("se instalează singură", version() == want, version())
        check("fără resturi lângă ea", not (app / "rest-vechi.txt").exists() and [x.name for x in app.parent.iterdir()] == [app.name],
              [x.name for x in app.parent.iterdir()])
        check("nu se redeschide de capul ei", not wait(lambda: api("info").get("ok"), 4))
        p = launch()
        check("știe că e proaspăt actualizată", wait(lambda: json.loads((state / "settings.json").read_text(encoding="utf-8")).get("lastVersion") == want, 10))
        check("kitul descărcat e șters", wait(lambda: not list((state / "update").glob("PDF-Sign-Setup-*")), 10))
        close_windows()
        wait(lambda: p.poll() is not None, 60)

        print("== cap-coadă: omul o redeschide în timpul instalării ==")
        old()
        p = launch()
        wait(lambda: api("ping", {"id": "test"}).get("update") == want, 60)
        api("bye", {"id": "test"})
        close_windows()
        wait(lambda: p.poll() is not None, 60)
        p = launch()
        check("instalatorul renunță", installer_done(state))
        check("aplicația redeschisă nu e închisă", p.poll() is None and api("info").get("ok"))
        check("rămâne versiunea veche, întreagă", version() == "0.26.9" and (app / "_internal").is_dir())
        why = state / "update" / "install.log"
        why = why.read_text(encoding="utf-8", errors="replace") if why.exists() else "fără jurnal"
        check("motivul e în jurnal", "deschis" in why, why)

        check("copia pregătită nu rămâne pe disc", [x.name for x in app.parent.iterdir()] == [app.name], [x.name for x in app.parent.iterdir()])

        print("== cap-coadă: „Actualizează acum” ==")
        r = wait(lambda: api("update/now", {"id": "x", "path": str(doc)}), 10)
        check("cererea e primită", bool(r and r.get("ok")), r)
        close_windows()
        wait(lambda: p.poll() is not None, 60)
        check("instalatorul termină și acum", installer_done(state))
        check("se instalează", version() == want, version())
        check("se redeschide singură", wait(lambda: api("info").get("version") == want, 60))
        close_windows()
        wait(lambda: p.poll() is not None and not running(app), 60)

        print("== cap-coadă: redeschisă și închisă din nou în timpul instalării ==")
        old()
        p = launch()
        wait(lambda: api("ping", {"id": "test"}).get("update") == want, 60)
        api("bye", {"id": "test"})
        close_windows()
        wait(lambda: p.poll() is not None, 60)
        p = launch()
        wait(lambda: running(state, "msedge", True), 20)
        close_windows()
        check("aplicația se oprește din nou", wait(lambda: p.poll() is not None, 60))
        both = running(state)
        check("al doilea instalator pornește peste primul (cazul de verificat)", both == 2, both)
        check("instalatoarele termină", installer_done(state))
        check("versiunea nouă e instalată", version() == want, version())
        check("aplicația e întreagă, fișier cu fișier", files(app) == files(dist / "PDF Sign"),
              sorted(set(files(dist / "PDF Sign").items()) ^ set(files(app).items()))[:6])
        check("fără resturi lângă ea și fără erori", [x.name for x in app.parent.iterdir()] == [app.name] and not (state / "update" / "install.log").exists(),
              [x.name for x in app.parent.iterdir()])
    finally:
        # întâi aplicația, cu forța: închisă obișnuit după o eroare, ar porni încă o instalare
        ps = f"Get-Process -Name 'PDF Sign' -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{app}\\*' }} | Stop-Process -Force"
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True)
        close_windows()
        installer_done(state)
        log = state / "app-log.txt"
        if log.exists():
            print("\n".join("      " + ln for ln in log.read_text(encoding="utf-8", errors="replace").splitlines() if "actualizare" in ln or "Error" in ln))


if __name__ == "__main__":
    try:
        units()
        if "--kit" in sys.argv:
            kit()
    finally:
        gh.shutdown()
        wait(lambda: (shutil.rmtree(tmp, ignore_errors=True), not tmp.exists())[1], 60)
    if FAILED:
        print(f"{len(FAILED)} TESTE PICATE: {FAILED}")
        sys.exit(1)
    print("ACTUALIZAREA AUTOMATĂ: TOATE TESTELE AU TRECUT")
