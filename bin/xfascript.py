"""Scripturile PROPRII ale unui formular XFA ANAF, rulate peste datele lui, ca butonul VALIDARE din Adobe
(xfa_emu.js, un emulator SOM XFA minimal, pe Node.js-ul din componentele PDF Sign).

Preluat din conectorul SAGA (fintaxy-connectors, app/services/declarations/xfa_script.py + xfa_emu.js, 1.109.5),
unde e verificat pe D394-urile depuse prin Adobe: generatorul de XML al formularului, rulat aici, scrie XML-ul depus
atribut cu atribut. Aici îl folosește xfafill (formularul colorat completat dintr-un XML: D700)."""
from __future__ import annotations

import html
import functools
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EMULATOR = Path(__file__).with_name("xfa_emu.js")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
XFA_DATA = "{http://www.xfa.org/schema/xfa-data/1.0/}"
_CONTAINERS = ("subform", "field", "exclGroup", "subformSet", "area")
#: template children never walked for containers (properties, scripts, page layout)
_SKIP = {"ui", "value", "font", "para", "border", "margin", "caption", "items", "assist", "traversal", "bind",
         "occur", "desc", "extras", "keep", "break", "breakBefore", "breakAfter", "overflow", "pageSet", "bookend",
         "proto", "variables", "event", "script", "calculate", "validate", "draw", "format", "connect",
         "setProperty", "edge", "corner", "fill", "medium", "certificates", "subjectDNs"}


class ScriptError(Exception):
    pass


@dataclass
class Run:
    xml: str | None                       # the XML the form attached (its generator), None when it did not
    objects: dict[str, str]               # other attachments it made (e.g. "Erori.txt")
    log: list[str]                        # alerts, messages, a run error
    data: dict = field(repr=False)        # form1's data after the run
    attached: list = field(default_factory=list)  # the attachments left at the end [{name, path, zip}]
    presence: dict = field(default_factory=dict)  # presence the scripts set {template path of names: value}


def _local(tag: str) -> str:
    return tag.split("}")[-1]


def _first(e: ET.Element, name: str) -> ET.Element | None:
    return next((x for x in e if _local(x.tag) == name), None)


def _containers(e: ET.Element) -> list[dict]:
    kids: list[dict] = []
    for c in e:
        k = _local(c.tag)
        if k in _CONTAINERS:
            b, occ = _first(c, "bind"), _first(c, "occur")
            node: dict[str, Any] = {"k": k, "n": c.get("name"), "bind": b.get("match") if b is not None else None,
                                    "max": occ.get("max") if occ is not None else None}
            if k == "field":
                ui = _first(c, "ui")
                kinds = [_local(x.tag) for x in ui] if ui is not None else []
                node["num"], node["chk"] = "numericEdit" in kinds, "checkButton" in kinds
                items = _first(c, "items")
                if items is not None and len(items):
                    node["on"] = (items[0].text or "").strip()
                    node["off"] = (items[1].text or "").strip() if len(items) > 1 else None
                    # 1.117.3: a check box whose values are <text> gives Adobe a STRING rawValue ("0"), not a
                    # number (D100's bifa_impozit_minim goes through Functii.EL -> .replace); <integer> stays a number
                    if node["chk"] and _local(items[0].tag) == "text":
                        node["chk"] = False
            else:
                node["c"] = _containers(c)
            kids.append(node)
        elif k == "draw" and c.get("name"):
            # D301 v1: a named draw is reachable by name (its VALIDARE reads AVERTISMENT.presence); it binds nothing
            kids.append({"k": "draw", "n": c.get("name")})
        elif k not in _SKIP:
            kids.extend(_containers(c))
    return kids


def template_tree(template: bytes) -> dict:
    root = ET.fromstring(template)
    form1 = next((c for c in root if _local(c.tag) == "subform"), None)
    if form1 is None:
        raise ScriptError("the form's template has no root subform")
    return {"k": "subform", "n": form1.get("name"), "c": _containers(form1)}


def scripts(template: bytes) -> dict[str, str]:
    """The form's script objects ({name: source}); Designer's processing instructions dropped."""
    t = template.decode("utf-8", "replace")
    out = {}
    for m in re.finditer(r'<script[^>]*\sname="([^"]+)"[^>]*>', t):
        end = t.find("</script", m.end())
        out[m.group(1)] = re.sub(r"<\?templateDesigner[^>]*\?>", "", html.unescape(t[m.end():end]))
    return out


def _tree(e: ET.Element) -> dict:
    # SAGA pads some values (the address of D101 / D100 / D394 ends in a space: "... jud. TIMIS "); the form's
    # generators copy them verbatim into the XML, so every value is read trimmed, as ANAF's prefilled forms carry it
    txt = (e.text or "").strip()
    node: dict[str, Any] = {"n": _local(e.tag), "t": txt,
                            "g": len(e) > 0 or e.get(XFA_DATA + "dataNode") == "dataGroup",
                            "c": [_tree(c) for c in e]}
    if e.attrib:
        node["a"] = dict(e.attrib)
    return node


def _form1(datasets: ET.Element) -> tuple[ET.Element, ET.Element]:
    data = next((x for x in datasets.iter() if _local(x.tag) == "data"), None)
    form1 = next((x for x in data if _local(x.tag) == "form1"), None) if data is not None else None
    if form1 is None:
        raise ScriptError("the form's datasets have no xfa:data/form1")
    return data, form1


def data_tree(datasets: bytes) -> dict:
    return _tree(_form1(ET.fromstring(datasets))[1])


def _element(node: dict) -> ET.Element:
    e = ET.Element(node["n"], dict(node.get("a") or {}))
    if node.get("t"):
        e.text = node["t"]
    for c in node["c"]:
        e.append(_element(c))
    return e


def datasets_with(datasets: bytes, form1: dict) -> bytes:
    """The original datasets packet with xfa:data/form1 replaced by `form1` (everything else kept)."""
    for pfx, uri in re.findall(rb'xmlns:(\w+)="([^"]+)"', datasets):
        ET.register_namespace(pfx.decode(), uri.decode())
    root = ET.fromstring(datasets)
    data, old = _form1(root)
    idx = list(data).index(old)
    data.remove(old)
    data.insert(idx, _element(form1))
    return ET.tostring(root, encoding="utf-8")


def node_binary() -> str:
    """Node.js: componenta „node” a PDF Sign (deps.node: PATH, Program Files sau componentele), altfel cel din
    Playwright, dacă e instalat."""
    try:
        import deps
        exe = deps.node()
        if exe:
            return exe
    except Exception:  # noqa: BLE001
        pass
    try:
        from playwright._impl._driver import compute_driver_executable
        exe = compute_driver_executable()[0]
        if exe and Path(exe).is_file():
            return str(exe)
    except Exception:  # noqa: BLE001
        pass
    exe = shutil.which("node")
    if not exe:
        raise ScriptError("Pentru scripturile formularului trebuie Node.js (componenta „Node.js” din PDF Sign).")
    return exe


@functools.lru_cache(maxsize=8)
def _permission_flag(exe: str) -> str:
    """Opțiunea care îi ia lui Node accesul la fișiere și programe, după versiunea lui ("" la cele prea vechi)."""
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.match(r"v(\d+)\.(\d+)", out.strip())
    v = (int(m[1]), int(m[2])) if m else (0, 0)
    if v >= (23, 5) or (22, 13) <= v < (23, 0):
        return "--permission"
    return "--experimental-permission" if v >= (20, 0) else ""


def sandboxed(script: Path, *flags: str) -> dict:
    """args + env pentru a porni un motor care rulează scripturile din PDF. Modulul vm din Node nu e o izolare: un PDF
    făcut cu rea intenție iese din el. De aceea procesul pornește fără drept la fișiere (în afară de motor) și fără drept
    de a porni programe, iar variabilele de mediu ale aplicației (tokenul editorului, chei) nu ajung la el."""
    exes = [node_binary()]
    try:
        import deps
        exes += [str(p) for p in (deps.COMP / "node").glob("*/node.exe")]
    except Exception:  # noqa: BLE001
        pass
    for exe in exes:
        flag = _permission_flag(exe)
        if flag:
            env = {k: os.environ[k] for k in ("SystemRoot", "SystemDrive", "TEMP", "TMP") if k in os.environ}
            return {"args": [exe, flag, f"--allow-fs-read={script}", *flags, str(script)], "env": env,
                    "creationflags": NO_WINDOW}
    raise ScriptError("Node.js de pe calculator e prea vechi pentru formularele ANAF. Instalează versiunea nouă de pe nodejs.org.")


def run(template: bytes, data: dict, expression: str, *, zip_name: str | None = None,
        timeout: float = 180) -> Run:
    """zip_name: the file name importDataObject answers with (the ZIP of scanned documents D700 asks for)."""
    payload = json.dumps({"tmpl": template_tree(template), "scripts": scripts(template), "data": data,
                          "expr": expression, "zip": zip_name})
    try:
        proc = subprocess.run(**sandboxed(EMULATOR), input=payload, capture_output=True, text=True,
                              encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ScriptError(f"the form's scripts ran longer than {timeout:.0f} s") from exc
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ScriptError(f"the form's scripts could not be run: {(proc.stderr or '').strip()[:300]}")
    out = json.loads(proc.stdout)
    return Run(xml=out.get("xml"), objects=out.get("objects") or {}, log=out.get("log") or [], data=out["data"],
               attached=out.get("attached") or [], presence=out.get("presence") or {})
