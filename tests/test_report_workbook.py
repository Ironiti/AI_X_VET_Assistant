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
    previous = dict(daily, date="2026-08-02", requests=0, askers=0, dau=0, actions=0)
    return dict(
        start=datetime(2026, 8, 2), end=datetime(2026, 8, 4), days=2, daily=[previous, daily],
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
        summary, instructions, clients, technical, quality, details = [tables[n] for n in SHEETS]
        self.assertEqual(summary[0][0], "ОТЧЕТ ПО МЕТРИКАМ СИСТЕМЫ")
        self.assertEqual(metric(summary, "📊 Всего запросов обработано"), 3)
        self.assertEqual(metric(summary, "  📅 За последний день"), 3)
        self.assertEqual(metric(summary, "  • Retention 1 день"), "50.0%")
        self.assertIsNone(metric(summary, "  • Retention 30 дней"))
        self.assertEqual(metric(summary, "✅ Успешность решения (доля запросов с результатом)"), "50.0%")
        self.assertEqual(instructions[2], ["Метрика", "Что обозначает", "Норма", "Интерпретация"])
        self.assertEqual(clients[2], ["Дата", "DAU", "Всего запросов", "Запросов/пользователь"])
        self.assertEqual(clients[3:5], [["2026-08-03", 4, 3, 1.5], ["2026-08-02", 0, 0, None]])
        self.assertIn(["2026-08", 3, 3], clients)
        self.assertEqual(technical[3][:5], ["code_search", 1, 6, 0, 1])
        self.assertEqual(technical[2][5], "Вне специализации")
        for kind, count, _, success, missing, off in technical[3:6]:
            self.assertEqual(count, success + missing + off, kind)
        self.assertEqual(technical[5][-1], 1)
        self.assertEqual(quality[3][1:], [3, "100%"])
        self.assertEqual(quality[4][1:], [1, "33%"])
        self.assertEqual(details[2], ["Дата/Время", "Пользователь", "Тип взаимодействия",
                                      "Текст/Сообщение", "Время обработки (сек)", "Статус"])
        self.assertIn("$B$5:$B$6", "".join(charts))
        self.assertIn("Кнопка теста", text)
        self.assertIn("анализ", text)
        self.assertIn("=2+3", text)
        self.assertIn("{=2+2}", text)
        for secret in ("987654321", "987654322", "123-45-67", "myname", "example.org"):
            self.assertNotIn(secret, text)
        self.assertIn("Выбор из списка", text)
        self.assertIn("2026-08-03", text)

    async def test_names_are_literal_in_manual_and_both_mail_exports(self):
        report = sample_report()
        names = ("Ида   Белова", "=2+3", "Ида Белова", "  ", "Идрис ID:1234",
                 "Ida mail@example.org", "123456", "vk_id:12345")
        for i in range(4):
            report["rows"].append(dict(report["rows"][-1], id=10+i, user_id=100+i))
        report["rows"][3]["user_id"] = 99
        for row, name in zip(report["rows"], names):
            row["user_name"] = name
        report["daily"][-1]["retention"][30] = (1, 10)
        exporter = MetricsExporter(SimpleNamespace(db_path="fake.db"))
        with patch.dict("sys.modules", {"src.database.report_metrics": SimpleNamespace(
                load_report=AsyncMock(return_value=report))}):
            manual = await exporter.export_comprehensive_metrics()
        for blob in (manual, await exporter.export_comprehensive_metrics(report=report),
                     await exporter.export_comprehensive_metrics(report=report, include_transitions=False)):
            tables, _, text = inspect_xlsx(blob)
            names = [row[1] for row in tables["📋 Детали"][3:]]
            self.assertEqual(names[:3], ["Ида Белова", "=2+3", "Ида Белова"])
            self.assertEqual(names[4:6], ["Идрис", "Ida"])
            self.assertTrue(all(n.startswith("Автор ") for n in names[6:]))
            self.assertTrue(names[3].startswith("Автор "))
            self.assertNotIn("98765432", text)
            self.assertNotIn("mail@example.org", text)
            retention = next(r for r in tables[SHEETS[0]] if "  • Retention 30 дней" in r)
            self.assertEqual(retention[1], "10.0%")
            self.assertIn("8–15%", retention[3])

    async def test_retention_status_and_description_agree_at_boundary(self):
        report = sample_report()
        report["daily"][-1]["retention"] = {1: (7, 20), 7: (1, 5), 30: (3, 20)}
        blob = await MetricsExporter(None).export_comprehensive_metrics(report=report)
        tables, _, _ = inspect_xlsx(blob)
        for label in ("1 день", "7 дней", "30 дней"):
            row = next(r for r in tables[SHEETS[0]] if f"  • Retention {label}" in r)
            self.assertIn("Отлично", row[2])
            self.assertNotIn(" — норма ", row[3])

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
        summary = tables[SHEETS[0]]
        self.assertIsNone(metric(summary, "✅ Успешность решения (доля запросов с результатом)"))
        self.assertIsNone(metric(summary, "⚡ Время ответа ≤ 3 секунд"))
        self.assertIsNone(metric(summary, "⏱️ Среднее время ответа"))

    async def test_dau_and_full_report_load_one_snapshot_each(self):
        exporter = MetricsExporter(SimpleNamespace(db_path="fake.db"))
        loader = AsyncMock(return_value=sample_report())
        with patch.dict("sys.modules", {"src.database.report_metrics": SimpleNamespace(load_report=loader)}):
            blob = await exporter.export_dau_report(2)
            loader.assert_awaited_once_with("fake.db", days=2)
            loader.reset_mock()
            await exporter.export_comprehensive_metrics(2)
            loader.assert_awaited_once_with("fake.db", days=2)
        tables, charts, _ = inspect_xlsx(blob)
        self.assertEqual(list(tables), ["📊 DAU Отчет"])
        self.assertEqual(len(charts), 1)
        self.assertIn("<c:lineChart>", charts[0])
        self.assertIn("$B$4:$B$5", charts[0])
        self.assertEqual(tables["📊 DAU Отчет"][2], ["2026-08-03", 4, 3, 1.5])
