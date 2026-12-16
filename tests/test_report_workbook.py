"""Проверки готовых XLSX без реальных данных и отправки файлов."""

import io
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from utils.metrics_exporter import MetricsExporter


SHEETS = ["📊 Сводная панель", "📖 Инструкции", "👥 Клиенты", "⚙️ Технические",
          "🎯 Качество", "📋 Детали"]
SEPARATE_MENU = True


def sample_report():
    daily = dict(date="2026-08-03", dau=4, mau=8, actions=11, requests=3, askers=2,
                 general=1, name_search=1, code_search=1, select=1, links=2, restored=1,
                 retention={1: (1, 2), 7: (0, 1), 30: (0, 0)},
                 sessions=1, session_minutes=1.5, invalid_sessions=0)
    summary = {k: v for k, v in daily.items() if k not in ("date", "retention")}
    summary.update(
        active=4, unresolved=0,
        status=dict(found=1, empty=1, off=1, error=0, similar=0, unknown=0),
        timing=dict(measured=2, missing=1, avg=4.5, min=3, max=6, buckets=[1, 1, 0, 0]),
        ratings=dict(positive=2, negative=1, prompts=5, answered=3),
    )
    rows = [
        dict(id=index, user_id=987654321 + index % 2, timestamp="2026-08-03 15:10:01",
             kind=kind, query=query, seconds=seconds, status=status, restored=index == 2)
        for index, (kind, query, seconds, status) in enumerate((
            ("general", "=2+3", 3, "found"),
            ("code_search", "https://example.org/@myname", 6, "empty"),
            ("name_search", "анализ @myname +7 (901) 123-45-67 mail@example.org", None, "off"),
            ("select", "{=2+2}", None, "selected"),
        ))
    ]
    return dict(
        start=datetime(2026, 8, 3), end=datetime(2026, 8, 4), days=1, daily=[daily],
        summary=summary, rows=rows,
        feature_usage=[dict(feature="Кнопка теста", key="test", clicks=3,
                            unique_users=2, share_percentage=100)],
        daily_usage=[dict(date="2026-08-03", test=3, total_clicks=3)],
        monthly_usage=[dict(date="2026-08", test=3, total_clicks=3)],
        system=[dict(metric_date="2026-08-03", cpu_usage=12, memory_usage=42,
                     disk_usage=None, active_sessions=11, error_count=2)],
    )


def inspect_xlsx(content):
    """Читаем значения, типы ячеек и привязки графиков из OOXML."""
    with ZipFile(io.BytesIO(content)) as archive:
        sheets = ET.fromstring(archive.read("xl/workbook.xml")).findall(".//{*}sheet")
        strings = ["".join(el.itertext()) for el in ET.fromstring(archive.read("xl/sharedStrings.xml"))]
        tables = {}
        for index, sheet in enumerate(sheets, 1):
            xml = ET.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
            if xml.findall(".//{*}hyperlink") or xml.findall(".//{*}f"):
                raise AssertionError("Выгрузка не должна превращать текст в формулы или ссылки")
            rows = []
            for row in xml.findall(".//{*}row"):
                values = []
                for cell in row.findall("{*}c"):
                    val = cell.findtext("{*}v")
                    if val is not None:
                        val = strings[int(val)] if cell.get("t") == "s" else float(val)
                    values.append(val)
                rows.append(values)
            tables[sheet.get("name")] = rows
        charts = [archive.read(name).decode() for name in archive.namelist()
                  if name.startswith("xl/charts/chart")]
        return tables, charts, "\n".join(strings)


def metric(table, label):
    return next(row[row.index(label) + 1] for row in table if label in row)


class ReportWorkbookTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_is_reused_and_details_are_safe(self):
        blob = await MetricsExporter(None).export_comprehensive_metrics(report=sample_report())
        tables, charts, text = inspect_xlsx(blob)
        names = SHEETS.copy()
        if SEPARATE_MENU:
            names.insert(-1, "📌 Функции меню")
        self.assertEqual(list(tables), names)
        self.assertEqual(len(charts), 4)
        self.assertEqual(metric(tables[SHEETS[0]], "Запросы"), 3)
        self.assertEqual(metric(tables[SHEETS[0]], "Доля запросов с ответом"), 0.5)
        self.assertAlmostEqual(metric(tables[SHEETS[4]], "Доля положительных"), 2 / 3)
        self.assertAlmostEqual(metric(tables[SHEETS[4]], "Доля ответивших на оценку"), 3 / 5)
        self.assertIn("Кнопка теста", text)
        self.assertIn("анализ", text)
        self.assertIn("=2+3", text)
        self.assertIn("{=2+2}", text)
        for secret in ("987654321", "987654322", "123-45-67", "myname", "example.org"):
            self.assertNotIn(secret, text)
        self.assertIn("Выбор из списка", text)
        self.assertIn("03.08.2026", text)
        self.assertIn("МСК", text)

    async def test_only_daily_clicks_are_optional(self):
        report = sample_report()
        full, _, _ = inspect_xlsx(await MetricsExporter(None).export_comprehensive_metrics(report=report))
        blob = await MetricsExporter(None).export_comprehensive_metrics(
            report=report, include_transitions=False,
        )
        tables, charts, text = inspect_xlsx(blob)
        self.assertEqual(list(tables), SHEETS)
        self.assertEqual(len(charts), 3)
        self.assertNotIn("Все нажатия по дням", "".join(charts))
        self.assertNotIn("Примечание", text)
        self.assertIn("Кнопка теста", text)
        self.assertIn("Использование функций по месяцам", text)
        self.assertIn("Мониторинг системных ресурсов", text)
        for name in SHEETS:
            if name != "⚙️ Технические":
                self.assertEqual(full[name], tables[name])

    async def test_empty_denominators_are_not_zero_percent(self):
        report = sample_report()
        report["summary"]["status"].update(found=0, off=3, empty=0)
        report["summary"]["ratings"].update(positive=0, negative=0, prompts=0, answered=0)
        report["summary"]["timing"].update(measured=0, missing=3, buckets=[0] * 4,
                                          avg=None, min=None, max=None)
        report.update(system=[], feature_usage=[], daily_usage=[], monthly_usage=[], rows=[])
        blob = await MetricsExporter(None).export_comprehensive_metrics(report=report)
        tables, _, _ = inspect_xlsx(blob)
        self.assertIsNone(metric(tables[SHEETS[0]], "Доля запросов с ответом"))
        self.assertIsNone(metric(tables[SHEETS[4]], "Доля положительных"))
        self.assertIsNone(metric(tables[SHEETS[4]], "Доля ответивших на оценку"))

    async def test_dau_and_full_report_load_one_snapshot_each(self):
        exporter = MetricsExporter(SimpleNamespace(db_path="fake.db"))
        loader = AsyncMock(return_value=sample_report())
        with patch.dict("sys.modules", {"src.database.report_metrics": SimpleNamespace(load_report=loader)}):
            blob = await exporter.export_dau_report(1)
            loader.assert_awaited_once_with("fake.db", days=1)
            loader.reset_mock()
            await exporter.export_comprehensive_metrics(1)
            loader.assert_awaited_once_with("fake.db", days=1)
        tables, charts, _ = inspect_xlsx(blob)
        self.assertEqual(list(tables), ["📊 DAU Отчет"])
        self.assertEqual(len(charts), 1)
        self.assertIn("<c:lineChart>", charts[0])
        self.assertIn("$C$6", charts[0])
        daily = next(row for row in tables["📊 DAU Отчет"] if 11 in row)
        self.assertEqual(daily[1:7], [4, 8, 11, 3, 2, 1.5])
