"""Shared look of the HTML reports: a printable test report, not a web dashboard.

Technical typefaces that ship with the operating systems (Bahnschrift on
Windows, DIN Alternate on macOS, DejaVu Sans Condensed on Linux), square
frames, a document header and a numeric font for the figures.
"""

REPORT_CSS = """
:root {
  --ink: #1b1f24; --ink-2: #4a525c; --ink-3: #7b838d; --rule: #1b1f24; --hair: #c9ced4;
  --paper: #ffffff; --band: #20262d; --band-ink: #f3f4f5; --mark: #e0a100;
  --ok: #2f7d32; --bad: #b3261e; --bad-bg: #fbeae8; --warn-bg: #fff6dc;
  --head: "Bahnschrift", "DIN Alternate", "D-DIN", "Barlow Semi Condensed", "Roboto Condensed",
          "DejaVu Sans Condensed", "Arial Narrow", sans-serif;
  --body: "Bahnschrift", "DIN Alternate", "D-DIN", "Barlow", "Roboto", "DejaVu Sans", Arial, sans-serif;
  --num: "Consolas", "Cascadia Mono", "Menlo", "DejaVu Sans Mono", monospace;
}
* { box-sizing: border-box; }
html { background: #e9ebee; }
body { margin: 0; padding: 28px 16px; color: var(--ink); font-family: var(--body); font-size: 14px; line-height: 1.45; }
.sheet { max-width: 1040px; margin: 0 auto; background: var(--paper); border: 1px solid #b8bec5; }
.band { display: flex; justify-content: space-between; align-items: stretch; background: var(--band); color: var(--band-ink); }
.brand { display: flex; align-items: center; gap: 12px; padding: 14px 20px; border-right: 4px solid var(--mark); }
.brand b { font-family: var(--head); font-size: 20px; letter-spacing: .18em; font-weight: 700; }
.brand small { font-family: var(--head); font-size: 11px; letter-spacing: .12em; color: #aab2bb; text-transform: uppercase; }
.docid { padding: 12px 20px; text-align: right; font-family: var(--head); font-size: 12px; letter-spacing: .08em; text-transform: uppercase; color: #c8ced5; }
.docid strong { display: block; color: var(--band-ink); font-size: 15px; letter-spacing: .1em; }
.content { padding: 22px 24px 18px; }
h1 { font-family: var(--head); font-weight: 600; font-size: 22px; letter-spacing: .02em; margin: 0 0 14px; text-transform: uppercase; }
h2 { font-family: var(--head); font-weight: 600; font-size: 13px; letter-spacing: .14em; text-transform: uppercase; margin: 22px 0 8px; padding-bottom: 4px; border-bottom: 2px solid var(--rule); }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); border-top: 1px solid var(--rule); border-left: 1px solid var(--rule); }
.field { border-right: 1px solid var(--rule); border-bottom: 1px solid var(--rule); padding: 6px 10px 8px; min-height: 52px; }
.field .k { font-family: var(--head); font-size: 10.5px; letter-spacing: .1em; text-transform: uppercase; color: var(--ink-2); }
.field .v { font-family: var(--num); font-size: 15px; margin-top: 3px; overflow-wrap: anywhere; }
.field .v.ok { color: var(--ok); } .field .v.bad { color: var(--bad); } .field .v.warn { color: #8a6100; }
.outcome { display: grid; grid-template-columns: 150px 1fr; border: 2px solid var(--rule); margin-top: 18px; }
.outcome .tag { display: flex; align-items: center; justify-content: center; text-align: center; font-family: var(--head); font-weight: 700; font-size: 13px; letter-spacing: .12em; text-transform: uppercase; padding: 10px; color: #fff; background: var(--ok); }
.outcome .tag.bad { background: var(--bad); }
.outcome .tag.warn { background: #8a6100; }
.outcome p { margin: 0; padding: 12px 16px; font-size: 15px; }
.charts { display: grid; grid-template-columns: repeat(3, 1fr); border-top: 1px solid var(--hair); border-left: 1px solid var(--hair); }
.chart { margin: 0; border-right: 1px solid var(--hair); border-bottom: 1px solid var(--hair); padding: 6px 6px 2px; }
.chart svg { display: block; width: 100%; height: auto; }
.chart text { font-family: var(--head); }
table { width: 100%; border-collapse: collapse; margin-top: 4px; font-size: 13px; }
th { background: var(--band); color: var(--band-ink); font-family: var(--head); font-weight: 600; font-size: 11px; letter-spacing: .08em; text-transform: uppercase; text-align: right; padding: 7px 8px; border: 1px solid var(--band); }
td { padding: 6px 8px; border: 1px solid var(--hair); text-align: right; font-family: var(--num); }
th.l, td.l { text-align: left; }
td.txt { font-family: var(--body); text-align: left; }
tr.bad td { background: var(--bad-bg); }
tr.bad td:first-child { box-shadow: inset 4px 0 0 var(--bad); }
.notes { background: var(--warn-bg); border: 1px solid #d9b65a; padding: 8px 14px; }
.notes ul { margin: 4px 0; padding-left: 18px; }
.small { color: var(--ink-2); font-size: 12.5px; }
code { font-family: var(--num); font-size: .95em; }
.foot { display: flex; justify-content: space-between; gap: 12px; border-top: 1px solid var(--rule); margin-top: 22px; padding-top: 8px; font-family: var(--head); font-size: 11px; letter-spacing: .06em; color: var(--ink-3); text-transform: uppercase; }
@media (max-width: 760px) { .charts { grid-template-columns: 1fr; } .outcome { grid-template-columns: 1fr; } .band { flex-direction: column; } .docid { text-align: left; } }
@media print { html { background: #fff; } body { padding: 0; } .sheet { border: 0; } .chart, table, .outcome { break-inside: avoid; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; } }
"""

# Line colours of the charts: an instrument-style palette.
CHART_COLORS = ["#1f4e79", "#c55a11", "#2e7d5b", "#6a3d9a", "#b3261e", "#7a6a00"]


def band(kind_label: str, doc_id: str, date_label: str) -> str:
    """Dark document header: product mark on the left, report number and date on the right."""
    return (
        '<div class="band"><div class="brand"><b>CCTV PROBE</b>'
        f"<small>{kind_label}</small></div>"
        f'<div class="docid">{doc_id}<strong>{date_label}</strong></div></div>'
    )


def doc_number(iso_utc: str) -> str:
    """A report number from the timestamp: 2026-12-13T11:34:37+00:00 -> 20261213-113437."""
    digits = "".join(ch for ch in iso_utc[:19] if ch.isdigit())
    return f"{digits[:8]}-{digits[8:14]}" if len(digits) >= 14 else iso_utc
