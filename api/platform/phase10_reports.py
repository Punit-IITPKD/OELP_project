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
                   "unconditional_revenue","conditional_horizon_spending","expected_horizon_revenue","next_order_amount","next_order","cumulative_gross","gross_horizon","per_eligible_member",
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


def scope_report_section(section, values, horizons, currency, *, source_currency=None):
    """Apply explicit scope to projected financial and horizon summary records."""
    selected = dict(values)
    row_days = next((selected[field] for field in ("horizon_days", "days") if field in selected), None)
    if horizons and row_days is not None and row_days not in horizons:
        return None
    row_currency = selected.get("currency") or (selected.get("configuration") or {}).get("currency") or source_currency
    if row_currency:
        selected.setdefault("currency", row_currency)
    if currency and row_currency is not None and row_currency != currency:
        return None
    if section == "statistics" and currency:
        if isinstance(selected.get("monetary"), list):
            selected["monetary"] = [row for row in selected["monetary"] if row.get("currency") == currency]
        if isinstance(selected.get("periods"), list):
            selected["periods"] = [
                {**row, "gross_observed_by_currency": {
                    key: value for key, value in row.get("gross_observed_by_currency", {}).items() if key == currency}}
                for row in selected["periods"]
            ]
    if section == "reliability":
        if horizons and isinstance(selected.get("horizons"), list):
            selected["horizons"] = [row for row in selected["horizons"] if row.get("days") in horizons]
        if horizons or currency:
            withheld = [field for field in ("monetary_metrics", "monetary_baselines") if selected.pop(field, None)]
            if withheld:
                selected["limitations"] = [*selected.get("limitations", []),
                    "Monetary reliability aggregates lack the requested horizon or currency metadata."]
    if section == "drift" and horizons:
        for field in ("performance_brier_change", "performance_log_loss_change", "performance_coverage_change"):
            if isinstance(selected.get(field), dict):
                selected[field] = {key: value for key, value in selected[field].items()
                                   if key.isdecimal() and int(key) in horizons}
    return selected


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
            rendered_limitations = set()
            for section, record, metric, value, unit, horizon, currency, limitations in rows:
                suffix = " ".join(str(item) for item in (unit, currency, f"{horizon} days" if horizon else "") if item)
                shown = "Unavailable" if value is None else report_cell(value)
                if isinstance(value, (dict, list)):
                    shown = _readable_value(value)
                lines.extend(wrap(f"{section.title()} / {record} / {metric.replace('_', ' ')}    {shown} {suffix}", width=93))
                notes = limitations if isinstance(limitations, list) else ([limitations] if limitations else [])
                for limitation in notes:
                    key = (section, record, str(limitation))
                    if key not in rendered_limitations:
                        lines.extend(wrap(f"Limitation. {limitation}", width=89, subsequent_indent="  "))
                        rendered_limitations.add(key)
                if len(lines) > 2800:
                    raise EngineError("PDF_REPORT_RESOURCE_LIMIT", code="insufficient_data")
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


def _readable_value(value):
    if isinstance(value, dict):
        return ", ".join(f"{str(key).replace('_', ' ')} {_readable_value(item)}" for key, item in sorted(value.items()))
    if isinstance(value, list):
        return ", ".join(_readable_value(item) for item in value)
    return "Unavailable" if value is None else str(value)
