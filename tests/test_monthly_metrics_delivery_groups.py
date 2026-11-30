import io
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from utils.monthly_metrics_delivery import (
    build_operations_workbook,
    operations_email_content,
    split_metrics_recipients,
)


_SHEET = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_CHART = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}


class MonthlyMetricsDeliveryTests(unittest.TestCase):
    def test_group_addresses_are_case_insensitive_disjoint_and_allowlisted(self):
        configured = "boss@example.org; OPS@example.org, fin@example.org, ops@example.org"
        full, limited = split_metrics_recipients(configured, "ops@example.org; missing@example.org")
        self.assertEqual(full, "boss@example.org, fin@example.org")
        self.assertEqual(limited, "OPS@example.org")

    def test_empty_groups_remain_empty_without_defaulting(self):
        self.assertEqual(split_metrics_recipients("", "ops@example.org"), ("", ""))
        self.assertEqual(split_metrics_recipients("ops@example.org", "ops@example.org"), ("", "ops@example.org"))
        self.assertEqual(split_metrics_recipients("fin@example.org", "ops@example.org"), ("fin@example.org", ""))

    def test_invalid_addresses_fail_before_any_delivery(self):
        for configured, operations in (
            ("ok@example.org, bad", "ops@example.org"),
            ("ops@example.org", "ops@example.org\nBcc: other@example.org"),
        ):
            with self.subTest(configured=configured, operations=operations):
                with self.assertRaises(ValueError):
                    split_metrics_recipients(configured, operations)

    def test_restricted_workbook_contains_only_click_metrics_and_native_chart(self):
        data = build_operations_workbook(
            [
                {"date": "2026-11-02", "analytics": 4, "forms": 3, "total_clicks": 7, "secret": "NO_EXPORT"},
                {"date": "2026-11-01", "analytics": 0, "forms": 2, "total_clicks": 2},
            ],
            [("analytics", "Аналитика"), ("forms", "Формы")],
        )
        with ZipFile(io.BytesIO(data)) as package:
            workbook = ET.fromstring(package.read("xl/workbook.xml"))
            self.assertEqual([sheet.attrib["name"] for sheet in workbook.findall("s:sheets/s:sheet", _SHEET)], ["⚙️ Технические"])
            sheets = [part for part in package.namelist() if part.startswith("xl/worksheets/sheet")]
            charts = [part for part in package.namelist() if part.startswith("xl/charts/chart")]
            self.assertEqual(sheets, ["xl/worksheets/sheet1.xml"])
            self.assertEqual(charts, ["xl/charts/chart1.xml"])
            shared = package.read("xl/sharedStrings.xml").decode()
            self.assertIn("Использование функций главного меню", shared)
            self.assertIn("Аналитика", shared)
            self.assertNotIn("NO_EXPORT", shared)
            sheet = ET.fromstring(package.read(sheets[0]))
            cells = {
                cell.attrib["r"]: cell.findtext("s:v", namespaces=_SHEET)
                for cell in sheet.findall("s:sheetData/s:row/s:c", _SHEET)
            }
            self.assertEqual([cells[key] for key in ("B3", "C3", "D3", "B4", "C4", "D4")], ["0", "2", "2", "4", "3", "7"])
            self.assertEqual(int(cells["A4"]) - int(cells["A3"]), 1)
            chart_xml = package.read(charts[0])
            self.assertIn("Все нажатия по дням", chart_xml.decode())
            chart = ET.fromstring(chart_xml)
            formulas = {node.text for node in chart.findall(".//c:f", _CHART)}
            self.assertEqual(formulas, {"'⚙️ Технические'!$A$3:$A$4", "'⚙️ Технические'!$D$3:$D$4"})

    def test_empty_workbook_has_no_invented_values(self):
        with ZipFile(io.BytesIO(build_operations_workbook([], [("forms", "Формы")]))) as package:
            self.assertFalse(any(name.startswith("xl/charts/") for name in package.namelist()))
            self.assertIn("Нет данных за период", package.read("xl/sharedStrings.xml").decode())

    def test_operations_copy_does_not_claim_to_contain_full_report(self):
        plain, html = operations_email_content("Ноябрь 2026 [<test>]")
        self.assertIn("Все нажатия по дням", plain)
        self.assertIn("Все нажатия по дням", html)
        self.assertIn("&lt;test&gt;", html)
        self.assertNotIn("<test>", html)
        self.assertNotIn("производительность", plain)


if __name__ == "__main__":
    unittest.main()
