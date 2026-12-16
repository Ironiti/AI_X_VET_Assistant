import importlib.util
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from utils.monthly_metrics_config import merge_monthly_metrics_recipients


def load_scheduler_with_fake_dependencies():
    db_init = ModuleType("src.database.db_init")
    db_init.db = SimpleNamespace(db_path="unused-test-db.sqlite3")
    reports = ModuleType("src.database.report_metrics")
    reports.load_report = AsyncMock()
    email_sender = ModuleType("utils.email_sender")
    email_sender.send_monthly_metrics_email = AsyncMock(return_value=True)
    metrics_exporter = ModuleType("utils.metrics_exporter")
    metrics_exporter.MetricsExporter = Mock()
    module_path = Path(__file__).resolve().parents[1] / "utils" / "monthly_metrics_scheduler.py"
    spec = importlib.util.spec_from_file_location("xlab_monthly_scheduler_test", module_path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "src.database.db_init": db_init,
        "src.database.report_metrics": reports,
        "utils.email_sender": email_sender,
        "utils.metrics_exporter": metrics_exporter,
    }):
        spec.loader.exec_module(module)
    return module


scheduler_module = load_scheduler_with_fake_dependencies()
monthly_report_day = scheduler_module.monthly_report_day


class MonthlyMetricsDeliveryTests(unittest.TestCase):
    def test_report_runs_on_penultimate_day_of_each_month(self):
        self.assertEqual(monthly_report_day(2026, 2), 27)
        self.assertEqual(monthly_report_day(2028, 2), 28)
        self.assertEqual(monthly_report_day(2026, 4), 29)
        self.assertEqual(monthly_report_day(2026, 10), 30)

    def test_required_recipients_are_appended_without_losing_existing_addresses(self):
        recipients = merge_monthly_metrics_recipients(
            "existing@example.by; FIN@ai-agentix.by"
        )

        self.assertEqual(
            recipients,
            "existing@example.by, FIN@ai-agentix.by, boss@ai-agentix.by, operations@ai-agentix.by",
        )

    def test_empty_configuration_still_contains_required_recipients(self):
        self.assertEqual(
            merge_monthly_metrics_recipients(None),
            "boss@ai-agentix.by, fin@ai-agentix.by, operations@ai-agentix.by",
        )


class MonthlyMetricsAudienceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scheduler = scheduler_module.MonthlyMetricsScheduler()
        self.scheduler.metrics_email = "full@example.test; OPERATIONS@ai-agentix.by"
        self.scheduler.metrics_source_name = "X-Lab"
        self.report = {"feature_usage": [{"feature": "Меню", "clicks": 5}]}
        self.load_report = AsyncMock(return_value=self.report)
        self.export = AsyncMock(side_effect=lambda **kw: b"full" if kw["include_transitions"] else b"ops")
        self.send = AsyncMock(return_value=True)
        self.clock = Mock()
        self.clock.now.return_value = datetime(2026, 11, 29, 23, 55)
        patches = patch.multiple(
            scheduler_module,
            datetime=self.clock,
            MetricsExporter=Mock(return_value=SimpleNamespace(export_comprehensive_metrics=self.export)),
            load_report=self.load_report,
            send_monthly_metrics_email=self.send,
        )
        patches.start()
        self.addCleanup(patches.stop)

    async def test_scheduled_delivery_sends_each_audience_only_its_workbook(self):
        self.assertTrue(await self.scheduler.check_and_send_metrics())
        self.clock.now.assert_called_once_with()
        self.load_report.assert_awaited_once_with("unused-test-db.sqlite3", days=29, as_of=self.clock.now.return_value)
        scheduler_module.MetricsExporter.assert_called_once_with(scheduler_module.db)
        self.assertEqual(self.export.await_count, 2)
        for request in self.export.await_args_list:
            self.assertIs(request.kwargs["report"], self.report)
            self.assertEqual(request.kwargs["days"], 29)
        self.assertEqual(self.send.await_count, 2)
        for address, attachment in (("full@example.test", b"full"), ("OPERATIONS@ai-agentix.by", b"ops")):
            self.send.assert_any_await(
                excel_data=attachment, month_name="Ноябрь 2026 [X-Lab]",
                metrics_recipient=address, operations_only=False,
            )
        self.clock.now.return_value = datetime(2026, 11, 30, 23, 55)
        self.assertFalse(await self.scheduler.check_and_send_metrics())
        self.assertEqual(self.send.await_count, 2)

    async def test_force_send_does_not_create_or_send_a_full_workbook_for_operations_only(self):
        self.scheduler.metrics_email = "operations@ai-agentix.by"
        self.assertTrue(await self.scheduler.force_send_now())
        self.load_report.assert_awaited_once_with("unused-test-db.sqlite3", days=29, as_of=self.clock.now.return_value)
        self.export.assert_awaited_once_with(days=29, report=self.report, include_transitions=False)
        self.send.assert_awaited_once_with(
            excel_data=b"ops", month_name="Ноябрь 2026 (тестовая отправка) [X-Lab]",
            metrics_recipient="operations@ai-agentix.by", operations_only=False,
        )

    async def test_operations_failure_does_not_send_full_workbook_to_operations(self):
        self.export.side_effect = [b"full", ValueError("bad input")]
        self.assertFalse(await self.scheduler.check_and_send_metrics())
        self.send.assert_awaited_once_with(
            excel_data=b"full", month_name="Ноябрь 2026 [X-Lab]",
            metrics_recipient="full@example.test", operations_only=False,
        )

if __name__ == "__main__":
    unittest.main()
