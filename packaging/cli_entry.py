"""Entry point of the Windows command-line app (cctv-probe.exe)."""

from cctv_probe.cli import app

if __name__ == "__main__":
    app(prog_name="cctv-probe")
