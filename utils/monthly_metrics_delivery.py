"""Audience-specific monthly metrics attachments and email content."""

import re
from datetime import date
from html import escape
from io import BytesIO

from xlsxwriter import Workbook


_EMAIL_ADDRESS = re.compile(r"[^@\s<>()\[\],;:\"]+@[^@\s<>()\[\],;:\".]+(?:\.[^@\s<>()\[\],;:\".]+)+")
_TECHNICAL_SHEET = "⚙️ Технические"


def _unique_recipients(addresses: str | None) -> dict[str, str]:
    result = {}
    for token in re.split(r"[,;]", addresses or ""):
        address = token.strip()
        if not address:
            continue
        if not _EMAIL_ADDRESS.fullmatch(address):
            raise ValueError("Invalid address in monthly metrics recipient configuration")
        result.setdefault(address.casefold(), address)
    return result


def split_metrics_recipients(configured: str | None, operations: str | None) -> tuple[str, str]:
    """Partition configured recipients without adding any address or defaulting."""
    recipients = _unique_recipients(configured)
    operations_keys = _unique_recipients(operations)
    full_group, operations_group = [], []
    for key, address in recipients.items():
        group = operations_group if key in operations_keys else full_group
        group.append(address)
    return ", ".join(full_group), ", ".join(operations_group)


def build_operations_workbook(daily_usage, feature_columns) -> bytes:
    """Build a new workbook from allowed data only; never filter a full report."""
    feature_columns = tuple(feature_columns)
    rows = sorted(daily_usage, key=lambda row: row["date"])
    output = BytesIO()
    with Workbook(output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as workbook:
        sheet = workbook.add_worksheet(_TECHNICAL_SHEET)
        title = workbook.add_format({"bold": True, "font_size": 14, "bg_color": "#E8EFFB", "font_color": "#1E3A8A", "valign": "vcenter"})
        header_format = workbook.add_format({"bold": True, "bg_color": "#1E3A8A", "font_color": "#FFFFFF", "text_wrap": True, "valign": "vcenter"})
        date_format = workbook.add_format({"num_format": "dd.mm.yyyy"})
        count_format = workbook.add_format({"num_format": "#,##0"})

        headers = ["Дата", *(label for _, label in feature_columns), "Всего", "Примечание"]
        total_col = len(feature_columns) + 1
        sheet.merge_range(0, 0, 0, len(headers) - 1, "Использование функций главного меню", title)
        sheet.set_row(0, 28)
        sheet.set_row(1, 30)
        sheet.write_row(1, 0, headers, header_format)
        sheet.set_column(0, 0, 14)
        if feature_columns:
            sheet.set_column(1, total_col - 1, 24)
        sheet.set_column(total_col, total_col, 13)
        sheet.set_column(total_col + 1, total_col + 1, 24)
        sheet.freeze_panes(2, 1)

        for row_index, row in enumerate(rows, start=2):
            raw_date = row["date"]
            day = date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
            sheet.write_datetime(row_index, 0, day, date_format)
            for col_index, (key, _) in enumerate(feature_columns, start=1):
                sheet.write_number(row_index, col_index, row.get(key) or 0, count_format)
            sheet.write_number(row_index, total_col, row.get("total_clicks") or 0, count_format)

        if rows:
            last_row = len(rows) + 1
            sheet.autofilter(1, 0, last_row, len(headers) - 1)
            chart = workbook.add_chart({"type": "line"})
            chart.add_series({
                "name": "Все нажатия",
                "categories": [_TECHNICAL_SHEET, 2, 0, last_row, 0],
                "values": [_TECHNICAL_SHEET, 2, total_col, last_row, total_col],
                "line": {"color": "#1E3A8A", "width": 2.5},
                "marker": {"type": "circle", "size": 4},
            })
            chart.set_title({"name": "Все нажатия по дням"})
            chart.set_x_axis({"name": "Дата", "date_axis": True, "num_format": "dd.mm"})
            chart.set_y_axis({"name": "Количество нажатий", "min": 0})
            chart.set_legend({"none": True})
            chart.set_size({"width": 920, "height": 430})
            sheet.insert_chart(last_row + 2, 0, chart)
        else:
            sheet.write(2, 0, "Нет данных за период")

    return output.getvalue()


def operations_email_content(month_name: str) -> tuple[str, str]:
    """Render a message describing only the restricted operations attachment."""
    details = (
        "В приложении — использование функций главного меню и график «Все нажатия по дням»."
    )
    text = f"Ежемесячный отчёт по метрикам\n{month_name}\n\n{details}"
    html = (
        '<div style="font-family:Arial,sans-serif;color:#172033;background:#f3f6fc;padding:24px;">'
        '<div style="max-width:640px;margin:auto;background:#fff;border-radius:12px;overflow:hidden;">'
        '<div style="background:#152c66;color:#fff;padding:22px;font-size:20px;font-weight:bold;">'
        'Ежемесячный отчёт по метрикам</div>'
        f'<div style="padding:22px;"><p style="margin:0 0 12px;font-weight:bold;">{escape(month_name)}</p>'
        f'<p style="margin:0;">{escape(details)}</p></div></div></div>'
    )
    return text, html
