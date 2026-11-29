"""Bounded report encoders over projected, persisted numerical rows."""

from __future__ import annotations

import csv
import json
import re
from decimal import Decimal
from io import BytesIO, StringIO
from textwrap import wrap
from unicodedata import category

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from src.phase10.ingestion import EngineError


MIME_TYPES = {"pdf": "application/pdf", "csv": "text/csv; charset=utf-8",
              "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
_HEADERS = ("section", "record", "metric", "value", "unit", "horizon_days", "currency", "limitations")
_XML_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_NUMERIC = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
_DECIMAL_FIELDS = {"gross","cost","expected","reference","projected_total","paired_forecast_total","conditional_spending",
                   "hypothetical_incremental_gross","hypothetical_gross_less_campaign_cost","positive_exposure","signed_shortfall",
                   "unconditional_revenue","next_order","cumulative_gross","gross_horizon","per_eligible_member",
                   "per_active_member","paired_reference_total","signed_portfolio_shortfall","summed_positive_exposure"}


def report_cell(value, *, csv_mode=False):
    if value is None or isinstance(value, (Decimal, int, float, bool)):
        return value
    if isinstance(value, (list, dict)):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    text = _XML_CONTROL.sub("", str(value))[:8000]
    first = next((char for char in text if not char.isspace() and not category(char).startswith("C")), "")
    if csv_mode and first in {"=", "+", "-", "@"}:
        return "'" + text
    return text


def append_record(output, section, record, values):
    for metric, value in values.items():
        if metric in {"customer_id", "section", "record"}:
            continue
        if metric in _DECIMAL_FIELDS and isinstance(value, str) and _NUMERIC.fullmatch(value):
            value = Decimal(value)
        output.append((section, record, metric, value, values.get("unit"), values.get("horizon_days"),
                       values.get("currency"), values.get("limitations")))


def render_report(format, rows):
    if format not in MIME_TYPES or len(rows) > 6000:
        raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
    if format == "csv":
        target = StringIO(newline="")
        writer = csv.writer(target, lineterminator="\r\n")
        writer.writerow(_HEADERS)
        writer.writerows([report_cell(value, csv_mode=True) for value in row] for row in rows)
        payload = target.getvalue().encode("utf-8")
    elif format == "xlsx":
        workbook = Workbook(write_only=True)
        sheets = {}
        for row in rows:
            section = row[0]
            sheet = sheets.get(section)
            if sheet is None:
                sheet = workbook.create_sheet(section.replace("_", " ").title()[:31])
                sheet.append(_HEADERS)
                sheets[section] = sheet
            cells = []
            for value in row:
                cell = WriteOnlyCell(sheet, value=report_cell(value))
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                cells.append(cell)
            sheet.append(cells)
        if not sheets:
            workbook.create_sheet("Overview").append(_HEADERS)
        with BytesIO() as target:
            workbook.save(target)
            payload = target.getvalue()
    else:
        payload = _pdf(rows)
    if len(payload) > 5_000_000:
        raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
    return payload


def _pdf(rows):
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure

    if len(rows) > 700:
        raise EngineError("PDF_REPORT_RESOURCE_LIMIT", code="insufficient_data")
    with BytesIO() as target:
        with PdfPages(target, metadata={"Title": "Customer analytics report", "CreationDate": None}) as pdf:
            lines = []
            for section, record, metric, value, unit, horizon, currency, _ in rows:
                suffix = " ".join(str(item) for item in (unit, currency, f"{horizon} days" if horizon else "") if item)
                shown = "Unavailable" if value is None else report_cell(value)
                lines.extend(wrap(f"{section.title()} / {record} / {metric.replace('_', ' ')}    {shown} {suffix}", width=93))
            for first in range(0, max(1, len(lines)), 46):
                chart = Figure(figsize=(8.27, 11.69), facecolor="white")
                chart.text(.08, .94, "Customer analytics report", size=20, color="#163c32", weight="bold",
                           parse_math=False)
                chart.text(.08, .905, "Persisted analytical evidence", size=10, color="#455a52", parse_math=False)
                for offset, line in enumerate(lines[first:first+46]):
                    chart.text(.08, .865 - offset * .017, line, size=8, color="#202b28", parse_math=False)
                chart.text(.08, .06, f"Page {first // 46 + 1}", size=9, color="#455a52", parse_math=False)
                pdf.savefig(chart)
        return target.getvalue()
