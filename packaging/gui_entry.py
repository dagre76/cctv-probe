"""Entry point of the Windows window app (CCTV-Probe.exe)."""

import os
import sys
import traceback


def _run() -> None:
    from cctv_probe.gui import main

    main()


if __name__ == "__main__":
    try:
        _run()
    except Exception:
        # A window app has no console: keep the error where the user (or the build check) can read it.
        log = os.environ.get("CCTV_SELFTEST_LOG") or os.path.join(os.path.expanduser("~"), "cctv-probe-error.log")
        with open(log, "w", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        try:
            import tkinter.messagebox

            if "--selftest" not in sys.argv:
                tkinter.messagebox.showerror("CCTV Probe", traceback.format_exc()[-1500:])
        except Exception:
            pass
        sys.exit(1)
