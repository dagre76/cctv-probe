from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from cctv_probe.models import AuditReport

console = Console()


def print_audit_report(report: AuditReport, dump_hex: bool = False, console: Console = console) -> None:
    s = report.stream_info
    b = report.bitstream
    sei = report.sei

    console.print(
        Panel.fit(
            f"[bold cyan]cctv-probe v{report.tool_version}[/bold cyan] - bitstream & SEI audit\n"
            f"[dim]Target:[/dim] {report.target}  |  "
            f"[dim]Codec:[/dim] [bold]{s.codec.upper()}[/bold] {s.width}x{s.height} ({s.transport})",
            border_style="cyan",
        )
    )

    tbl = Table(title="Bitstream Truth Metrics", show_header=True, header_style="bold magenta")
    tbl.add_column("Metric", style="bold")
    tbl.add_column("Value", justify="right")
    tbl.add_column("Notes")

    tbl.add_row(
        "Duration / Frames",
        f"{b.duration_sec:.2f}s / {b.frames_total}",
        f"I: {b.i_frames_total}, P/other: {b.p_frames_total}",
    )
    tbl.add_row(
        "FPS (avg / min-max 1s)",
        f"{b.fps_avg:.2f} / {b.fps_min_1s:.0f}-{b.fps_max_1s:.0f}",
        f"Declared: {s.declared_fps or 'N/A'}",
    )
    tbl.add_row(
        "GOP (frames / sec)",
        f"{b.gop_frames_avg:.1f} ({b.gop_frames_min}-{b.gop_frames_max}) / {b.gop_sec_avg:.2f}s",
        "Target <= 2.0s for VMS seeking",
    )
    tbl.add_row(
        "B-Frames", "[red]YES[/red]" if b.has_b_frames else "[green]NO[/green]", f"PTS reorders: {b.b_frame_reorders}"
    )
    tbl.add_row(
        "Bitrate Avg",
        f"{b.bitrate_avg_mbps:.2f} Mbps",
        f"I-frame avg: {b.i_frame_avg_kb:.1f} KB | P-frame: {b.p_frame_avg_kb:.1f} KB",
    )
    if b.burst_measured:
        par_color = "red" if b.peak_to_average_ratio > 4.0 else "green"
        tbl.add_row(
            f"Micro-Burst Peak ({b.burst_window_ms}ms)",
            f"[{par_color}]{b.bitrate_peak_mbps:.2f} Mbps (PAR {b.peak_to_average_ratio:.2f}x)[/{par_color}]",
            "Switch buffer risk if PAR > 4.0x",
        )
    else:
        tbl.add_row(
            f"Micro-Burst Peak ({b.burst_window_ms}ms)",
            "[dim]n/a[/dim]",
            "Live streams only (a file has no network timing)",
        )
    if b.container_encoder:
        tbl.add_row("Container writer", b.container_encoder, "Muxer/encoder tag in the file metadata")
    tbl.add_row(
        "Anomalies", f"DTS: {b.timestamp_anomalies} | Gaps: {b.reception_gaps}", "Reception gaps > 3x frame interval"
    )
    console.print(tbl)

    sei_tbl = Table(title="SEI & Authenticity Inspection", show_header=True, header_style="bold blue")
    sei_tbl.add_column("Check", style="bold")
    sei_tbl.add_column("Result")
    sei_tbl.add_row("Total SEI Messages", str(sei.total_sei_units))
    if sei.signed_video_detected:
        sei_tbl.add_row(
            "Signed Video",
            f"[green]DETECTED[/green] ({sei.signed_video_vendor}) - {sei.signed_video_count} units ({sei.signed_video_gop_coverage * 100:.0f}% GOP coverage)",
        )
    else:
        sei_tbl.add_row("Signed Video", "[yellow]Not detected[/yellow]")
    if sei.reencoding_signatures:
        sei_tbl.add_row("Re-encoding Signatures", f"[red]{', '.join(sei.reencoding_signatures)}[/red]")
    else:
        sei_tbl.add_row("Re-encoding Signatures", "[green]None detected[/green]")
    if sei.sei_type_counts:
        summary_str = ", ".join(f"{k}: {v}" for k, v in sei.sei_type_counts.items())
        sei_tbl.add_row("SEI Breakdown", summary_str)
    console.print(sei_tbl)

    if dump_hex and sei.sample_findings:
        dump_tbl = Table(title="Sample SEI Payloads (first 25)", show_header=True)
        dump_tbl.add_column("Pkt#")
        dump_tbl.add_column("Type")
        dump_tbl.add_column("Size")
        dump_tbl.add_column("UUID / Match")
        dump_tbl.add_column("ASCII / Hex Preview")
        for f in sei.sample_findings:
            match_col = f.vendor_match or f.reencoding_signature or f.uuid or "-"
            prev = f.ascii_preview or f.hex_preview or ""
            dump_tbl.add_row(
                str(f.packet_index),
                f"{f.payload_type} ({f.payload_type_name})",
                str(f.payload_size),
                match_col,
                prev[:64],
            )
        console.print(dump_tbl)

    if report.warnings:
        warn_text = "\n".join(f"- {w}" for w in report.warnings)
        console.print(Panel(warn_text, title="[bold yellow]Engineering Warnings[/bold yellow]", border_style="yellow"))
    else:
        console.print("[bold green]No engineering warnings detected.[/bold green]")
