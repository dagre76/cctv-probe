from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from cctv_probe.diagnostics import mask_secrets
from cctv_probe.models import AuditReport


def _get_template_dir() -> Path:
    import sys

    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = Path(base) / "cctv_probe" / "reporting" / "templates"
        if candidate.exists():
            return candidate
    return Path(__file__).parent / "templates"


TEMPLATE_DIR = _get_template_dir()


def export_json(report: AuditReport, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(mask_secrets(report.model_dump_json(indent=2)), encoding="utf-8")


def _build_svg_polyline(values: list[float], width: int = 600, height: int = 160) -> tuple[str, float]:
    if not values:
        return "", 0.0
    vmax = max(values) or 1.0
    n = len(values)
    step_x = width / max(n - 1, 1)
    pts = []
    for i, v in enumerate(values):
        x = round(i * step_x, 1)
        y = round(height - (v / vmax) * (height - 14) - 7, 1)
        pts.append(f"{x},{y}")
    return " ".join(pts), round(vmax, 2)


def export_html(report: AuditReport, output_path: Path) -> None:
    env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=True)
    tpl = env.get_template("report.html.j2")
    chart_points, chart_max = ("", 0.0)
    if report.bitstream.burst_measured and report.bitstream.burst_series_mbps:
        chart_points, chart_max = _build_svg_polyline(report.bitstream.burst_series_mbps)

    from markupsafe import Markup

    from cctv_probe.reporting.style import REPORT_CSS, band, doc_number

    when = report.generated_at[:19].replace("T", " ") + " UTC"
    html = tpl.render(
        report=report,
        mode="audit",
        title="Stream audit",
        chart_points=chart_points,
        chart_max=chart_max,
        css=Markup(REPORT_CSS),
        band=Markup(band("Bitstream &amp; SEI audit", "Test report no. " + doc_number(report.generated_at), when)),
        when=when,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(mask_secrets(html), encoding="utf-8")
