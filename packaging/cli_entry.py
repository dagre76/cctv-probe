"""Entry point of the Windows command-line app (cctv-probe-cli.exe)."""

import sys

from cctv_probe.cli import app

if __name__ == "__main__":
    # Old Windows consoles use a code page without some symbols: replace them instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    app(prog_name="cctv-probe")
