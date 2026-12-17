"""Formularele XFA dinamice (PDF-urile „inteligente” ale ANAF: D300, D394, D101, D112 nesalvate din Adobe).

În fișier, pagina PDF e doar mesajul „Please wait…”: conținutul adevărat stă în formularul XFA, pe care MuPDF nu
îl desenează. Aici îl desenăm cu pdf.js (motorul din Firefox, care știe XFA) și îl tipărim cu Edge, fără fereastră,
într-un PDF de vizualizare ținut în STATE/xfa. Editorul arată paginile din acest PDF; fișierul original rămâne
neatins și el e cel care se semnează.
"""
import functools
import hashlib
import http.server
import json
import os
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path

import fitz

import fx_sign

XFA_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "editor" / "xfa"
CACHE = fx_sign.STATE / "xfa"
PLACEHOLDER = ("please wait", "proper contents of the document")
TYPES = {".html": "text/html; charset=utf-8", ".mjs": "text/javascript", ".js": "text/javascript", ".css": "text/css",
         ".pdf": "application/pdf", ".json": "application/json", ".otf": "font/otf", ".ttf": "font/ttf"}
_lock = threading.Lock()
_failed: dict = {}  # cheia -> (când, de ce)
RETRY = 60          # secunde: o deschidere nereușită nu blochează formularul până la repornirea aplicației

# Fonturile Adobe ale formularelor ANAF (Myriad Pro, Minion Pro) nu sunt în Windows, dar vin cu Acrobat / Adobe Reader.
# Dacă sunt pe calculator, formularul se desenează cu ele (ca în Adobe); altfel pdf.js pune un font asemănător.
ADOBE_FONT_DIRS = [Path(os.environ.get(v, d)) / sub for v, d in (("ProgramFiles", r"C:\Program Files"),
                                                                   ("ProgramFiles(x86)", r"C:\Program Files (x86)"))
                   for sub in (r"Adobe\Acrobat DC\Resource\Font", r"Adobe\Acrobat Reader DC\Resource\Font",
                               r"Adobe\Acrobat Reader\Resource\Font")]
ADOBE_FONT_DIRS += [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
                    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
FONT_FILES = {  # fișier -> (familie, grosime, stil)
    f"{fam.replace(' ', '')}-{name}.otf": (fam, weight, style)
    for fam in ("Myriad Pro", "Minion Pro")
    for name, weight, style in (("Regular", "normal", "normal"), ("Bold", "bold", "normal"), ("It", "normal", "italic"),
                                ("BoldIt", "bold", "italic"))
}


@functools.lru_cache(maxsize=1)
def adobe_fonts() -> dict:
    """Fonturile Adobe găsite pe calculator: nume fișier -> cale (căutate o dată; editorul întreabă la fiecare pagină)."""
    found = {}
    for d in ADOBE_FONT_DIRS:
        for name in FONT_FILES:
            if name not in found and (d / name).is_file():
                found[name] = d / name
    return found


def placeholder(doc) -> bool:
    """Paginile din fișier sunt doar mesajul pentru cititoarele care nu știu XFA?"""
    if doc.page_count == 0 or doc.page_count > 2:
        return False
    text = doc[0].get_text().lower()
    return any(p in text for p in PLACEHOLDER)


def needs(doc) -> bool:
    """Formular XFA dinamic: catalogul spune /NeedsRendering true (paginile trebuie desenate din formular) sau, la
    fișierele fără acest semn, pagina e doar mesajul de așteptare."""
    if not fx_sign.is_xfa(doc):
        return False
    return doc.xref_get_key(doc.pdf_catalog(), "NeedsRendering")[1] == "true" or placeholder(doc)


RENDER_VERSION = 12  # crește la orice schimbare a desenării, ca PDF-urile de vizualizare vechi să fie refăcute


def _key(path: Path) -> str:
    st = path.stat()
    fonts = ",".join(sorted(adobe_fonts()))
    return hashlib.sha1(f"{RENDER_VERSION}|{path}|{st.st_mtime_ns}|{st.st_size}|{fonts}".encode("utf-8", "replace")
                        ).hexdigest()[:24]


GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")


def _serve(pdf: bytes, wait: int):
    """Server local doar pentru această tipărire: paginile pdf.js din editor/xfa și PDF-ul, sub o cale greu de ghicit.
    Edge tipărește la evenimentul „load”, iar pdf.js desenează după el; de aceea pagina are o imagine („hold.gif”) pe
    care o ținem în așteptare până când pagina anunță că a terminat („done”)."""
    token = secrets.token_hex(12)
    done = threading.Event()
    sigs: list = []  # casetele de semnătură desenate de pdf.js (xfa.html le trimite înainte de „done”)
    fonts = adobe_fonts()
    fonts_json = json.dumps([{"file": n, "family": FONT_FILES[n][0], "weight": FONT_FILES[n][1],
                              "style": FONT_FILES[n][2]} for n in fonts]).encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            if self.path.split("?", 1)[0] != f"/{token}/sigs":
                return self.send_error(404)
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 100_000)
                got = json.loads(self.rfile.read(n) or b"[]")
                sigs[:] = [b for b in got if isinstance(b, dict) and {"page", "x0", "y0", "x1", "y1"} <= b.keys()][:50]
            except (ValueError, TypeError):
                pass
            self.send_response(204)
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if not path.startswith(f"/{token}/"):
                return self.send_error(404)
            name = path[len(token) + 2:]
            if name == "doc.pdf":
                data = pdf
            elif name == "done":
                done.set()
                data = b"ok"
            elif name == "hold.gif":
                done.wait(wait)
                data = GIF
            elif name == "fonts.json":
                data = fonts_json
            elif name.startswith("font/") and name[5:] in fonts:
                data = fonts[name[5:]].read_bytes()
            else:
                f = (XFA_DIR / name).resolve()
                if XFA_DIR.resolve() not in f.parents or not f.is_file():
                    return self.send_error(404)
                data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", TYPES.get(Path(name).suffix.lower(), "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/{token}/xfa.html", sigs


def _draw(pdf: bytes, out: Path, timeout: int, printing: bool) -> tuple:
    """(desenat?, casetele de semnătură, motivul). A doua încercare are un profil Edge nou: cel obișnuit poate fi stricat
    sau ținut de un Edge rămas pornit."""
    why = ""
    for profile in (CACHE / "profile", CACHE / f"profile-{secrets.token_hex(4)}"):
        out.unlink(missing_ok=True)
        server, url, boxes = _serve(pdf, timeout - 30)
        t0 = time.time()
        try:
            fx_sign.print_page(url + ("?print=1" if printing else ""), out, profile, timeout)
            why = ""
        except Exception as e:  # noqa: BLE001 - Edge lipsă sau blocat
            why = f"{type(e).__name__}: {e}"
        finally:
            server.shutdown()
            server.server_close()
        if profile.name != "profile":
            shutil.rmtree(profile, ignore_errors=True)
        if _good(out):
            return True, boxes, ""
        why = why or f"Edge s-a oprit după {time.time() - t0:.1f} s fără formular ({'PDF nefolosibil' if out.exists() else 'niciun PDF'})"
        print(f"xfa: {why}", file=sys.stderr)
    return False, [], why


def _good(pdf: Path) -> bool:
    if not pdf.exists() or pdf.stat().st_size < 500:
        return False
    try:
        with fitz.open(pdf) as d:
            text = d[0].get_text() if d.page_count else ""
            return d.page_count > 0 and "XFA-ERROR" not in text and not placeholder(d)
    except Exception:
        return False


def visible_signatures(doc) -> list:
    """Semnăturile vizibile (semnate) din fișier: [(pagina, Rect brut [x0 y0 x1 y1], numele câmpului)]."""
    out = []
    for page in doc:
        for w in page.widgets() or []:
            if w.field_type != fitz.PDF_WIDGET_TYPE_SIGNATURE or doc.xref_get_key(w.xref, "V")[0] == "null":
                continue
            raw = [float(v) for v in doc.xref_get_key(w.xref, "Rect")[1].strip("[] ").split()]
            if len(raw) == 4 and abs(raw[2] - raw[0]) > 1 and abs(raw[3] - raw[1]) > 1:
                out.append((page.number, raw, w.field_name))
    return out


def place_signatures(src: Path, rendered: Path, boxes: list):
    """Pune aspectul semnăturilor vizibile din fișier în casetele de semnătură desenate de pdf.js, ca Acrobat.

    Pe un formular XFA dinamic, câmpul de semnătură AcroForm stă pe pagina „Please wait…”; Acrobat îl arată în
    câmpul XFA cu același nume. Aici: fiecare semnătură merge în caseta desenată cea mai apropiată de locul ei
    (/Rect e în coordonatele paginii formularului, ca la Acrobat), vectorial, din aspectul ei (/AP)."""
    with fitz.open(src) as d:
        sigs = visible_signatures(d)
        if not sigs or not boxes:
            return
        baked = fitz.open()
        baked.insert_pdf(d)
    for page in baked:  # rămân doar aspectele câmpurilor, fără textul paginii de așteptare
        for xr in page.get_contents():
            baked.update_stream(xr, b"")
    baked.bake(annots=False, widgets=True)
    free = list(boxes)
    with fitz.open(rendered) as r:
        for pno, (x0, y0, x1, y1), _name in sigs:
            if not free:
                break
            H = r[0].rect.height
            want = fitz.Rect(x0, H - y1, x1, H - y0)
            box = min(free, key=lambda b: abs(b["x0"] - want.x0) + abs(b["y0"] - want.y0) + 1000 * (b["page"] != pno))
            free.remove(box)
            if box["page"] >= r.page_count:
                continue
            sh = baked[pno].rect.height
            clip = fitz.Rect(x0, sh - y1, x1, sh - y0)
            dest = fitz.Rect(box["x0"], box["y0"], box["x1"], box["y1"])
            r[box["page"]].show_pdf_page(dest, baked, pno, clip=clip, keep_proportion=True, overlay=True)
        out = rendered.with_name(rendered.stem + ".sig.pdf")
        r.save(out, garbage=1, deflate=True)
    baked.close()
    os.replace(out, rendered)


def preview(path, timeout: int = 150, printing: bool = False):
    """PDF-ul de vizualizare al unui formular XFA dinamic (din cache sau făcut acum); None dacă nu se poate face.
    printing=True: varianta de tipar, ca la tipărirea din Adobe — fără butoanele și textele relevant="-print" și fără
    culorile de pe ecran (fundalul albastru al câmpurilor, conturul roșu al celor obligatorii); așezarea e aceeași."""
    path = Path(path)
    key = _key(path) + ("-print" if printing else "")
    target = CACHE / f"{key}.pdf"
    if target.exists():
        return target
    with _lock:
        if target.exists():
            return target
        if key in _failed and time.time() - _failed[key][0] < RETRY:
            return None
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = CACHE / f"{key}-{os.getpid()}.tmp.pdf"
        tmp.unlink(missing_ok=True)
        import xfainit  # ce ascund scripturile initialize ale formularului (D112: secțiunile A-D), ca în Adobe
        ok, boxes, why = _draw(xfainit.apply(path.read_bytes()), tmp, timeout, printing)
        if not ok:  # editorul arată pagina din fișier
            tmp.unlink(missing_ok=True)
            _failed[key] = (time.time(), why)
            return None
        _failed.pop(key, None)
        if not printing:
            try:  # casetele de semnătură ale formularului: semnarea vizibilă (xfasign) le folosește ca loc al câmpului
                (CACHE / f"{key}.sigs.json").write_text(json.dumps(boxes), encoding="utf-8")
            except OSError:
                pass
        try:
            place_signatures(path, tmp, boxes)
        except Exception as e:  # noqa: BLE001 — formularul se vede oricum; doar semnătura nu e pusă peste el
            print(f"xfa: semnăturile nu au putut fi puse peste formular: {e}", file=sys.stderr)
        os.replace(tmp, target)
        for old in sorted(CACHE.glob("*.pdf"), key=lambda f: f.stat().st_mtime)[:-40]:  # păstrăm ultimele 40
            old.unlink(missing_ok=True)
            old.with_suffix(".sigs.json").unlink(missing_ok=True)
        return target


def signature_boxes(path) -> list:
    """Casetele de semnătură desenate pe formularul XFA (puncte, origine sus-stânga, pe pagina formularului):
    [{"page", "x0", "y0", "x1", "y1", "pageHeight"}]. Desenează formularul dacă nu e deja în cache."""
    if not preview(path):
        return []
    f = CACHE / f"{_key(Path(path))}.sigs.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for arg in sys.argv[1:]:
        with fitz.open(arg) as d:
            print(arg, "| XFA dinamic:", needs(d))
            if needs(d):
                p = preview(arg)
                print("   ->", p, "|", fitz.open(p).page_count if p else _failed)
