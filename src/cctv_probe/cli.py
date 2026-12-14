"""Command line: `cctv-probe bench | audit | sei | fakecam | gui | version`."""

from __future__ import annotations

import getpass
import sys
import time
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel

from cctv_probe import __version__
from cctv_probe.ingest.reader import apply_credentials, is_rtsp, mask_url

for _stream in (sys.stdout, sys.stderr):
    try:  # old Windows consoles: replace symbols they cannot show instead of crashing
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

console = Console()
app = typer.Typer(
    name="cctv-probe",
    help="cctv-probe: how many viewers a camera really serves, and what its stream really carries.",
    add_completion=False,
    no_args_is_help=True,
)


@app.callback()
def _main(
    log_dir: Path | None = typer.Option(
        None, "--log-dir", help="Folder of the technical log (default Documents/cctv-probe)."
    ),
    no_log: bool = typer.Option(False, "--no-log", help="Do not write the technical log."),
) -> None:
    """cctv-probe: how many viewers a camera really serves, and what its stream really carries."""
    if not no_log:
        try:
            from cctv_probe.diagnostics import setup_logging

            setup_logging(log_dir)
        except OSError:
            pass  # a read-only folder must not stop a test


def _with_auth(url: str, user: str | None, ask_password: bool) -> str:
    if not is_rtsp(url):
        return url
    password = getpass.getpass("Camera password: ") if ask_password else None
    return apply_credentials(url, user=user, password=password)


@app.command()
def gui() -> None:
    """Open the window for field tests (same tests, no command line)."""
    from cctv_probe.gui import main as gui_main

    gui_main([])


@app.command()
def version() -> None:
    """Show the cctv-probe version."""
    console.print(f"cctv-probe {__version__}")


@app.command()
def licenses(lang: str = typer.Option("en", "--lang", help="en or it.")) -> None:
    """Licence of cctv-probe and of the third-party components it uses."""
    from cctv_probe.notices import notices

    typer.echo(notices("it" if lang.lower().startswith("it") else "en"))


# --------------------------------------------------------------------------- bench


@app.command()
def bench(
    url: str = typer.Argument(..., help="RTSP URL of the camera stream. Leave credentials out: see --user."),
    max_clients: int = typer.Option(8, "--max-clients", "-n", help="Maximum extra viewers to add (hard cap 32)."),
    start_clients: int = typer.Option(
        1, "--start", help="Open this many viewers at once before the first measured step (fast ramp)."
    ),
    step_seconds: float = typer.Option(15.0, "--step", help="Seconds measured at each step."),
    settle_seconds: float = typer.Option(3.0, "--settle", help="Seconds to wait after adding a viewer."),
    transport: str = typer.Option("tcp", "--transport", "-t", help="tcp (default) or udp."),
    user: str | None = typer.Option(None, "--user", "-u", help="Camera user (or set CCTV_USER)."),
    ask_password: bool = typer.Option(False, "--ask-password", help="Prompt for the password (or set CCTV_PASSWORD)."),
    no_autostop: bool = typer.Option(False, "--no-autostop", help="Keep adding viewers after the first degradation."),
    no_ttff: bool = typer.Option(False, "--no-time-to-image", help="Skip the time-to-image probe at each step."),
    html_out: Path | None = typer.Option(None, "--html", help="Write the HTML report here."),
    json_out: Path | None = typer.Option(None, "--json", help="Write the JSON report here."),
    lang: str = typer.Option("en", "--lang", help="Report language: en or it."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the safety confirmation."),
) -> None:
    """How many viewers can the camera serve? Add them one at a time and measure the recording stream."""
    from cctv_probe.bench.report import export_bench, print_bench
    from cctv_probe.bench.runner import HARD_MAX_CLIENTS, run_bench

    lang = "it" if lang.lower().startswith("it") else "en"
    full_url = _with_auth(url, user, ask_password)
    n = max(1, min(max_clients, HARD_MAX_CLIENTS))
    start_clients = max(1, min(start_clients, n))
    est = (n - start_clients + 2) * (step_seconds + settle_seconds + 2)
    console.print(
        Panel(
            f"Camera: [bold]{mask_url(full_url)}[/bold]\n"
            f"Up to {n} extra viewers, {step_seconds:.0f} s each (about {est / 60:.1f} min at most).\n\n"
            "[yellow]This test pushes the camera to its limit on purpose. While it runs, recording on the NVR "
            "can lose quality or frames.[/yellow]\n"
            "Run it on a test camera, before handover, or in an agreed maintenance window.\n"
            + (
                "The test stops at the first sign of degradation and closes every session it opened."
                if not no_autostop
                else "[red]Autostop is off: the camera will stay overloaded until the last step.[/red]"
            ),
            title="cctv-probe bench",
            border_style="yellow",
        )
    )
    if not yes and not typer.confirm("Start the test?", default=False):
        raise typer.Exit(1)

    def on_step(step):
        tag = "[green]OK[/green]" if not step.degraded else f"[red]{'; '.join(step.reasons)}[/red]"
        console.print(
            f"  {step.clients:>2} clients | {step.fps:5.1f} fps | missing {step.skipped_pct:4.1f}% | "
            f"{step.bitrate_mbps:5.2f} Mbps | bpp {step.bits_per_pixel:.3f} | "
            f"image {('-' if step.ttff_sec is None else f'{step.ttff_sec:.2f} s')} -> {tag}"
        )

    report = run_bench(
        full_url,
        max_clients=n,
        start_clients=start_clients,
        step_seconds=step_seconds,
        settle_seconds=settle_seconds,
        transport=transport,
        autostop=not no_autostop,
        measure_time_to_image=not no_ttff,
        on_step=on_step,
    )
    print_bench(report, console, lang)
    export_bench(report, html_out, json_out, lang)
    for p in (html_out, json_out):
        if p:
            console.print(f"[dim]Saved {p}[/dim]")
    if report.aborted:
        raise typer.Exit(2)


# --------------------------------------------------------------------------- probe


def _audit(source, duration, transport, user, ask_password, dump, html_out, json_out):
    from cctv_probe.core.auditor import run_audit
    from cctv_probe.reporting.console import print_audit_report
    from cctv_probe.reporting.exporter import export_html, export_json

    full = _with_auth(source, user, ask_password)
    with console.status("Reading the bitstream (demux only, no decoding)..."):
        report = run_audit(source=full, duration=duration, transport=transport)
    print_audit_report(report, dump_hex=dump)
    if json_out:
        export_json(report, json_out)
        console.print(f"[dim]Saved {json_out}[/dim]")
    if html_out:
        export_html(report, html_out)
        console.print(f"[dim]Saved {html_out}[/dim]")


@app.command()
def audit(
    source: str = typer.Argument(..., help="RTSP URL or an exported .mp4/.mkv file."),
    duration: float = typer.Option(30.0, "--duration", "-d", help="Seconds to capture (RTSP only)."),
    transport: str = typer.Option("tcp", "--transport", "-t", help="tcp, udp or udp_multicast."),
    user: str | None = typer.Option(None, "--user", "-u", help="Camera user (or set CCTV_USER)."),
    ask_password: bool = typer.Option(False, "--ask-password", help="Prompt for the password (or set CCTV_PASSWORD)."),
    dump: bool = typer.Option(False, "--dump", help="Also show hex/ASCII previews of SEI payloads."),
    html_out: Path | None = typer.Option(None, "--html", help="Write the HTML report here."),
    json_out: Path | None = typer.Option(None, "--json", help="Write the JSON report here."),
) -> None:
    """What the stream really carries: FPS, GOP, B-frames, bitrate, SEI, Signed Video, re-encoding traces."""
    _audit(source, duration, transport, user, ask_password, dump, html_out, json_out)


@app.command()
def sei(
    source: str = typer.Argument(..., help="RTSP URL or an exported .mp4/.mkv file."),
    duration: float = typer.Option(15.0, "--duration", "-d", help="Seconds to capture (RTSP only)."),
    transport: str = typer.Option("tcp", "--transport", "-t", help="tcp, udp or udp_multicast."),
    user: str | None = typer.Option(None, "--user", "-u", help="Camera user (or set CCTV_USER)."),
    ask_password: bool = typer.Option(False, "--ask-password", help="Prompt for the password (or set CCTV_PASSWORD)."),
    json_out: Path | None = typer.Option(None, "--json", help="Write the JSON report here."),
) -> None:
    """Same audit, focused on SEI messages, with hex/ASCII previews."""
    _audit(source, duration, transport, user, ask_password, True, None, json_out)


# --------------------------------------------------------------------------- fakecam


@app.command()
def fakecam(
    port: int = typer.Option(8554, "--port", help="RTSP port."),
    host: str = typer.Option("127.0.0.1", "--host", help="Address to listen on."),
    max_sessions: int = typer.Option(6, "--max-sessions", help="Sessions accepted before refusing (RTSP 453)."),
    degrade_after: int | None = typer.Option(
        3, "--degrade-after", help="Above this many viewers, lower quality and skip frames."
    ),
    fps: int = typer.Option(25, "--fps"),
) -> None:
    """A local RTSP test camera, to try cctv-probe without real cameras."""
    from cctv_probe.fakecam.server import FakeCamera

    with console.status("Encoding the test picture..."):
        cam = FakeCamera(host=host, port=port, max_sessions=max_sessions, degrade_after=degrade_after, fps=fps)
    cam.start()
    console.print(
        f"Test camera at [bold]{cam.url}[/bold] (TCP only). "
        f"Limit {max_sessions} sessions, degrades above {degrade_after}. Ctrl+C to stop."
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        cam.stop()


if __name__ == "__main__":
    app()
