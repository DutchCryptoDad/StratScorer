"""Shared Word and Markdown exports for period analysis and comparisons."""

from datetime import datetime
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.shared import Inches, Pt, RGBColor
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

from period_performance import PERIOD_LABELS


def period_table(analysis, group):
    """Return the same date windows and returns shown in the report tab."""
    series = ["Strategy", "BTC", *analysis["selected_pairs"]]
    headers = ["Period", "Requested (UTC)", "Measured (UTC)", "Coverage", *series]

    def dates(start, end):
        return f"{start} – {end}" if start and end else "—"

    rows = []
    for period in analysis["periods"][group]:
        coverage = [period["coverage"]]
        if period["provisional"]:
            coverage.append("ongoing")
        if period["bounds_partial"]:
            coverage.append("incomplete BTC history")
        if period.get("base_date"):
            coverage.append(f"base {period['base_date']}")
        if period["observations"]:
            coverage.append(f'{period["observations"]} daily closes')
        rows.append([
            period["label"], dates(period["start"], period["end"]),
            dates(period["measured_start"], period["measured_end"]), " · ".join(coverage),
            *[
                f'{period["series"][name]["return_pct"]:.2f}%' if period["series"].get(name, {}).get("return_pct") is not None else "—"
                for name in series
            ],
        ])
    return headers, rows


def _markdown_cell(value):
    return str(value).replace("\\", "\\\\").replace("|", r"\|").replace("\n", " ").replace("\r", " ")


def _markdown_table(headers, rows, right=()):
    def line(values):
        return "| " + " | ".join(_markdown_cell(value) for value in values) + " |"

    return [line(headers), line(["---:" if index in right else "---" for index in range(len(headers))]),
            *(line(row) for row in rows), ""]


def _run_header(result):
    return f'#{result["id"]} · {result["strategy_name"]} · {result["timeframe"] or "—"}'


def _metric_rows(metrics):
    return [[label, *(value for value, _ in cells)] for label, cells in metrics]


def period_markdown(result, groups, analysis):
    """Render a single backtest's metrics and aligned period summaries."""
    lines = [f'# Backtest report · {_markdown_cell(result["strategy_name"])}', "",
             _markdown_cell(_run_header(result)), "", "## Contents", "",
             "- [Backtest metrics](#backtest-metrics)", "- [Performance by period](#performance-by-period)", "",
             "## Backtest metrics", ""]
    for title, metrics in groups:
        lines.extend([f"### {title}", "", *_markdown_table(["Metric", "Value"], _metric_rows(metrics), {1})])
    lines.extend(["## Performance by period", "", analysis["methodology"], "",
                  f'BTC source: {_markdown_cell(analysis["sources"]["btc"])}', "",
                  f'[Halving dates]({analysis["sources"]["halvings"]})', ""])
    lines.extend(f"- {_markdown_cell(warning)}" for warning in analysis["warnings"])
    for group, title in PERIOD_LABELS.items():
        headers, rows = period_table(analysis, group)
        lines.extend(["", f"### {title}", ""])
        if rows:
            lines.extend(_markdown_table(headers, rows, set(range(4, len(headers)))))
        else:
            lines.extend(["No periods available for this backtest.", ""])
    return "\n".join(lines).rstrip() + "\n"


def _comparison_summary(charts):
    if not charts.get("dates"):
        return charts["message"], []
    rows = [[f'#{run["id"]}', f'{run["equity"][-1] - 100:.2f}%',
             f'{abs(min(run["drawdown"])):.2f}%'] for run in charts["runs"] if "equity" in run]
    return (f'Shared period: {charts["start"]} to {charts["end"]} (UTC). '
            'Equity starts at 100. Drawdown is relative to the realized peak within this period.'), rows


def comparison_markdown(results, groups, charts):
    """Render the metrics and overlapping coverage for the selected runs."""
    lines = ["# Compare backtest results", "", "Metrics use each run’s own test period.", ""]
    headers = ["Metric", *[_run_header(result) for result in results]]
    for title, metrics in groups:
        lines.extend([f"## {title}", "", *_markdown_table(headers, _metric_rows(metrics), range(1, len(headers)))])
    note, rows = _comparison_summary(charts)
    lines.extend(["## Shared period", "", note, ""])
    if rows:
        lines.extend(_markdown_table(["Run", "Realized return", "Realized max drawdown"], rows, {1, 2}))
    return "\n".join(lines).rstrip() + "\n"


def style_word_report(doc):
    """Use one restrained heading palette and keep section headings with their content."""
    normal = doc.styles["Normal"]
    normal.font.name = "Aptos"
    normal.font.size = Pt(10)
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        style = doc.styles[name]
        style.font.name = "Aptos"
        style.font.color.rgb = RGBColor.from_string("26476A")
        style.paragraph_format.keep_with_next = True


def _word_table(doc, headers, rows, right=()):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Light Grid Accent 1"
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cells, values in ((table.rows[0].cells, headers),
                          *((table.add_row().cells, row) for row in rows)):
        for index, (value, cell) in enumerate(zip(values, cells)):
            cell.text = str(value)
            if index in right:
                cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return table


def _figure(doc, fig, caption):
    buffer = BytesIO()
    fig.savefig(buffer, format="png", dpi=150, bbox_inches="tight")
    buffer.seek(0)
    doc.add_picture(buffer, width=Inches(6.5))
    doc.add_paragraph(caption, style="Caption")


def _period_figure(doc, periods, group):
    if not any(item["series"] for item in periods):
        return
    fig = Figure(figsize=(7, 3.2))
    axis = fig.subplots()
    for period in periods:
        for name, linestyle in (("Strategy", "-"), ("BTC", "--")):
            data = period.get("chart_series", period["series"]).get(name)
            if data:
                axis.plot([point[1] for point in data["points"]], [point[2] for point in data["points"]],
                          label=f'{period["label"]} · {name}', linestyle=linestyle)
    axis.set_ylabel("Return (%)")
    if group == "years":
        axis.set_xticks([0, 60, 121, 182, 244, 305], ["Jan", "Mar", "May", "Jul", "Sep", "Nov"])
        axis.set_xlim(0, 365)
    else:
        axis.set_xlabel("Elapsed days")
    axis.grid(alpha=0.2)
    axis.legend(fontsize=6, ncol=2)
    _figure(doc, fig, "BTC context covers the full window where available. Strategy values cover the recorded backtest dates. Pair returns appear in the table.")


def add_periods_to_word(doc, analysis):
    """Append aligned period summaries and charts to a Word report."""
    doc.add_heading("Performance by period", 1)
    doc.add_paragraph(analysis["methodology"])
    doc.add_paragraph(f'BTC source: {analysis["sources"]["btc"]}')
    doc.add_paragraph(f'Halving dates: {analysis["sources"]["halvings"]}')
    for warning in analysis["warnings"]:
        doc.add_paragraph(warning, style="List Bullet")
    for group, title in PERIOD_LABELS.items():
        doc.add_heading(title, 2)
        headers, rows = period_table(analysis, group)
        if rows:
            if len(headers) > 7:
                rows = [[*row[:4], name, value] for row in rows for name, value in zip(headers[4:], row[4:])]
                headers = [*headers[:4], "Series", "Return"]
                _word_table(doc, headers, rows, {5})
            else:
                _word_table(doc, headers, rows, range(4, len(headers)))
            _period_figure(doc, analysis["periods"][group], group)
        else:
            doc.add_paragraph("No periods available for this backtest.")


def _comparison_figures(doc, charts):
    runs = [run for run in charts["runs"] if "equity" in run]
    for field, title in (("equity", "Realized equity"), ("drawdown", "Realized drawdown"),
                         ("monthly", "Monthly returns")):
        fig = Figure(figsize=(7, 2.2))
        axes = fig.subplots(1, len(runs), sharex=True, sharey=True, squeeze=False)[0]
        for axis, run in zip(axes, runs):
            if field == "monthly":
                axis.bar(range(len(charts["months"])), run[field], color="#2563eb")
                ticks = list(range(0, len(charts["months"]), max(1, len(charts["months"]) // 3)))
                axis.set_xticks(ticks, [charts["months"][index] for index in ticks], rotation=30)
            else:
                dates = [datetime.fromisoformat(item) for item in charts["dates"]]
                axis.plot(dates, run[field], color="#2563eb", linewidth=1)
                axis.set_xticks([dates[0], dates[-1]],
                                [dates[0].date().isoformat(), dates[-1].date().isoformat()], rotation=30)
            axis.set_title(f'#{run["id"]} · {run["timeframe"]}', fontsize=9)
            axis.tick_params(labelsize=7)
            axis.grid(alpha=0.2)
        if field != "equity":
            axes[0].yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}%"))
        _figure(doc, fig, title + (" (* partial month)." if field == "monthly" else "."))


def _comparison_outcomes(doc, charts):
    runs = [run for run in charts["runs"] if run.get("outcomes") and sum(run["outcomes"])]
    if not runs:
        return
    fig = Figure(figsize=(7, 2.2))
    axis = fig.subplots()
    labels = [f'#{run["id"]} · {run["timeframe"]}' for run in runs]
    left = [0.0] * len(runs)
    for index, (label, color) in enumerate((("Wins", "#229351"), ("Draws", "#8896ac"), ("Losses", "#d84b58"))):
        values = [100 * run["outcomes"][index] / sum(run["outcomes"]) for run in runs]
        axis.barh(labels, values, left=left, label=label, color=color)
        left = [base + value for base, value in zip(left, values)]
    axis.set_xlim(0, 100)
    axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}%"))
    axis.invert_yaxis()
    axis.legend(loc="upper center", bbox_to_anchor=(0.5, 1.21), ncol=3, fontsize=8)
    _figure(doc, fig, "Trade outcomes across each run’s full period.")


def comparison_word(results, groups, charts):
    """Create the Word comparison with identical metrics and shared-period chart data."""
    doc = Document()
    style_word_report(doc)
    doc.add_heading("Compare backtest results", 0)
    doc.add_paragraph("Metrics use each run’s own test period.")
    headings = ["Metric", *[_run_header(result) for result in results]]
    for title, metrics in groups:
        doc.add_heading(title, 2)
        _word_table(doc, headings, _metric_rows(metrics), range(1, len(headings)))
    doc.add_heading("Shared period", 1)
    note, rows = _comparison_summary(charts)
    doc.add_paragraph(note)
    if rows:
        _word_table(doc, ["Run", "Realized return", "Realized max drawdown"], rows, {1, 2})
        _comparison_figures(doc, charts)
    _comparison_outcomes(doc, charts)
    buffer = BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer
