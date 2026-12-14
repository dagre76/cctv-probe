"""Licence of the program and of the components it uses or bundles.

The text is built at run time from what is actually installed, so it matches
both a pip installation and the Windows programs (which bundle Python, Tk,
PyAV and the FFmpeg libraries).
"""

from __future__ import annotations

import platform
import sys
from importlib import metadata
from pathlib import Path

from cctv_probe import __version__

REPO = "https://github.com/dagre76/cctv-probe"

# Python packages the program uses, with their upstream home page.
PACKAGES = [
    ("av", "PyAV", "https://github.com/PyAV-Org/PyAV"),
    ("typer", "Typer", "https://github.com/fastapi/typer"),
    ("click", "Click", "https://github.com/pallets/click"),
    ("rich", "Rich", "https://github.com/Textualize/rich"),
    ("pygments", "Pygments", "https://github.com/pygments/pygments"),
    ("markdown-it-py", "markdown-it-py", "https://github.com/executablebooks/markdown-it-py"),
    ("mdurl", "mdurl", "https://github.com/executablebooks/mdurl"),
    ("pydantic", "Pydantic", "https://github.com/pydantic/pydantic"),
    ("pydantic-core", "pydantic-core", "https://github.com/pydantic/pydantic-core"),
    ("annotated-types", "annotated-types", "https://github.com/annotated-types/annotated-types"),
    ("typing-extensions", "typing_extensions", "https://github.com/python/typing_extensions"),
    ("typing-inspection", "typing-inspection", "https://github.com/pydantic/typing-inspection"),
    ("jinja2", "Jinja2", "https://github.com/pallets/jinja"),
    ("markupsafe", "MarkupSafe", "https://github.com/pallets/markupsafe"),
    ("shellingham", "shellingham", "https://github.com/sarugaku/shellingham"),
    ("colorama", "colorama", "https://github.com/tartley/colorama"),
]

INTRO = {
    "it": (
        "CCTV Probe {ver}\n"
        "Copyright (c) 2026 David Greco - Studio Greco Ingegneria\n"
        "Software libero e open source, licenza MIT: puoi usarlo, copiarlo, modificarlo e distribuirlo,\n"
        "anche per lavoro, mantenendo l'avviso di copyright. È fornito così com'è, senza garanzie.\n"
        "Codice sorgente: {repo}\n\n"
        "COMPONENTI DI TERZE PARTI\n"
        "Il programma usa i componenti elencati sotto, ciascuno con la propria licenza.\n"
        "I testi completi delle licenze sono nel file THIRD-PARTY-LICENSES.txt (nello zip per Windows)\n"
        "e nei pacchetti stessi; i sorgenti sono disponibili agli indirizzi indicati.\n"
    ),
    "en": (
        "CCTV Probe {ver}\n"
        "Copyright (c) 2026 David Greco - Studio Greco Ingegneria\n"
        "Free and open-source software, MIT licence: you may use, copy, modify and distribute it,\n"
        "including for work, keeping the copyright notice. Provided as is, without warranty.\n"
        "Source code: {repo}\n\n"
        "THIRD-PARTY COMPONENTS\n"
        "The program uses the components listed below, each under its own licence.\n"
        "The full licence texts are in THIRD-PARTY-LICENSES.txt (in the Windows zip)\n"
        "and in the packages themselves; sources are available at the addresses shown.\n"
    ),
}

FFMPEG_NOTE = {
    "it": (
        "FFmpeg - libavformat, libavcodec e altre ({ver}) - {lic}\n"
        "    https://ffmpeg.org  (incluso nei pacchetti binari di PyAV)\n"
        "    Le librerie FFmpeg incluse nei pacchetti di PyAV portano con sé altre librerie di codifica\n"
        "    (per esempio x264 e x265 sotto GPL v2 o successiva, dav1d, libvpx, opus sotto licenze BSD).\n"
        "    CCTV Probe legge soltanto i flussi (demux) e non usa i codificatori.\n"
    ),
    "en": (
        "FFmpeg - libavformat, libavcodec and others ({ver}) - {lic}\n"
        "    https://ffmpeg.org  (bundled in the PyAV binary packages)\n"
        "    The FFmpeg libraries bundled with PyAV carry further codec libraries (for example x264 and\n"
        "    x265 under GPL v2 or later, dav1d, libvpx, opus under BSD licences).\n"
        "    CCTV Probe only reads streams (demux) and does not use the encoders.\n"
    ),
}

RUNTIME_NOTE = {
    "it": (
        "Python {py} - Python Software Foundation License - https://www.python.org\n"
        "Tcl/Tk (finestra del programma) - licenza in stile BSD - https://www.tcl-lang.org\n"
        "PyInstaller (solo per i programmi Windows) - GPL v2 con eccezione per i programmi prodotti,\n"
        "    che restano sotto la propria licenza - https://pyinstaller.org\n"
    ),
    "en": (
        "Python {py} - Python Software Foundation License - https://www.python.org\n"
        "Tcl/Tk (program window) - BSD-style licence - https://www.tcl-lang.org\n"
        "PyInstaller (Windows programs only) - GPL v2 with an exception for the programs it builds,\n"
        "    which keep their own licence - https://pyinstaller.org\n"
    ),
}


def _licence(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expr = meta.get("License-Expression")
    if expr:
        return expr
    lic = (meta.get("License") or "").strip()
    if lic and len(lic) < 60 and "\n" not in lic:
        return lic
    for c in meta.get_all("Classifier") or []:
        if c.startswith("License :: OSI Approved :: "):
            return c.rsplit("::", 1)[1].strip()
    return "see the package licence file"


def _ffmpeg() -> tuple[str, str] | None:
    try:
        import av._core as core

        meta = core.library_meta
        ver = getattr(core, "ffmpeg_version_info", "") or ""
        lic = next(iter(meta.values())).get("license", "LGPL")
        return str(ver), str(lic)
    except Exception:
        return None


def packages() -> list[tuple[str, str, str, str]]:
    """(name, version, licence, url) of the Python packages actually installed."""
    out = []
    for dist_name, label, url in PACKAGES:
        try:
            dist = metadata.distribution(dist_name)
        except metadata.PackageNotFoundError:
            continue
        out.append((label, dist.version, _licence(dist), url))
    return out


def notices(lang: str = "en") -> str:
    lang = "it" if lang == "it" else "en"
    text = [INTRO[lang].format(ver=__version__, repo=REPO)]
    for label, ver, lic, url in packages():
        text.append(f"{label} {ver} - {lic} - {url}")
    ff = _ffmpeg()
    if ff:
        text.append("")
        text.append(FFMPEG_NOTE[lang].format(ver=ff[0], lic=ff[1]))
    text.append(RUNTIME_NOTE[lang].format(py=platform.python_version()))
    return "\n".join(text)


def full_licence_texts() -> str:
    """Notices plus the licence files shipped in each installed package (for THIRD-PARTY-LICENSES.txt)."""
    parts = [notices("en"), "", "=" * 78, "LICENCE TEXTS", "=" * 78]
    for dist_name, label, _url in PACKAGES:
        try:
            dist = metadata.distribution(dist_name)
        except metadata.PackageNotFoundError:
            continue
        for f in dist.files or []:
            name = f.name.upper()
            if any(k in name for k in ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")) and "dist-info" in str(f):
                try:
                    body = Path(dist.locate_file(f)).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                parts += ["", "-" * 78, f"{label} {dist.version}: {f.name}", "-" * 78, body.strip()]
    py_lic = Path(sys.base_prefix) / "LICENSE.txt"
    if py_lic.is_file():
        parts += ["", "-" * 78, f"Python {platform.python_version()}: LICENSE.txt", "-" * 78]
        parts.append(py_lic.read_text(encoding="utf-8", errors="replace").strip())
    for tcl in sorted((Path(sys.base_prefix) / "tcl").glob("t*/license.terms"))[:2]:
        parts += ["", "-" * 78, f"{tcl.parent.name}: license.terms", "-" * 78]
        parts.append(tcl.read_text(encoding="utf-8", errors="replace").strip())
    return "\n".join(parts) + "\n"


if __name__ == "__main__":  # used by the Windows build to write THIRD-PARTY-LICENSES.txt
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("THIRD-PARTY-LICENSES.txt")
    out.write_text(full_licence_texts(), encoding="utf-8")
    print(f"written {out}")
