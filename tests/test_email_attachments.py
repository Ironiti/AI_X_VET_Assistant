import importlib.util
from email.mime.multipart import MIMEMultipart
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


fake_config = ModuleType("config")
fake_config.EMAIL_HOST = "smtp.example.test"
fake_config.EMAIL_PORT = 587
fake_config.EMAIL_LOGIN = "bot@example.test"
fake_config.EMAIL_PASSWORD = "password"
fake_config.EMAIL_TO = "lab@example.test"
fake_aiosmtplib = ModuleType("aiosmtplib")
fake_aiosmtplib.SMTPException = RuntimeError
original_config = sys.modules.get("config")
original_aiosmtplib = sys.modules.get("aiosmtplib")
sys.modules["config"] = fake_config
sys.modules["aiosmtplib"] = fake_aiosmtplib
try:
    module_path = Path(__file__).resolve().parents[1] / "utils" / "email_sender.py"
    spec = importlib.util.spec_from_file_location("tg_email_sender_test", module_path)
    email_sender = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(email_sender)
finally:
    if original_config is None:
        sys.modules.pop("config", None)
    else:
        sys.modules["config"] = original_config
    if original_aiosmtplib is None:
        sys.modules.pop("aiosmtplib", None)
    else:
        sys.modules["aiosmtplib"] = original_aiosmtplib


class EmailAttachmentTests(unittest.TestCase):
    def test_actual_file_bytes_are_added_as_mime_attachment(self):
        message = MIMEMultipart("mixed")
        attachment = SimpleNamespace(
            data=b"\x00actual-user-file\xff",
            filename="результат.pdf",
            content_type="application/pdf",
        )

        email_sender._attach_email_file(message, attachment)

        self.assertEqual(len(message.get_payload()), 1)
        part = message.get_payload()[0]
        self.assertEqual(part.get_content_type(), "application/pdf")
        self.assertEqual(part.get_filename(), "результат.pdf")
        self.assertEqual(part.get_payload(decode=True), attachment.data)
        self.assertEqual(part.get_content_disposition(), "attachment")


class MonthlyEmailTests(unittest.IsolatedAsyncioTestCase):
    async def test_operations_message_contains_only_operations_attachment_and_description(self):
        send = AsyncMock(return_value=({}, "OK"))
        with patch.object(fake_aiosmtplib, "send", send, create=True):
            ok = await email_sender.send_monthly_metrics_email(
                b"operations workbook", "Ноябрь 2026 [X-Lab]", "ops@example.test",
                operations_only=True,
            )

        self.assertTrue(ok)
        message = send.await_args.args[0]
        self.assertEqual(message["To"], "ops@example.test")
        self.assertIn("Технические метрики", message["Subject"])
        self.assertIn("[X-Lab]", message["Subject"])
        body, attachment = message.get_payload()
        self.assertTrue(attachment.get_filename().startswith("metrics_operations_"))
        self.assertEqual(attachment.get_payload(decode=True), b"operations workbook")
        plain, html = [part.get_payload(decode=True).decode("utf-8") for part in body.get_payload()]
        for content in (plain, html):
            self.assertIn("Все нажатия по дням", content)
            self.assertNotIn("Детальные данные", content)

    async def test_explicitly_empty_recipient_group_does_not_send_to_default(self):
        send = AsyncMock(return_value=({}, "OK"))
        with patch.object(fake_aiosmtplib, "send", send, create=True):
            for recipient, operations_only in (("", False), ("", True), (None, True)):
                self.assertFalse(await email_sender.send_monthly_metrics_email(
                    b"workbook", "Ноябрь 2026 [X-Lab]", recipient,
                    operations_only=operations_only,
                ))
        send.assert_not_awaited()

    async def test_full_report_keeps_its_subject_and_attachment(self):
        send = AsyncMock(return_value=({}, "OK"))
        with patch.object(fake_aiosmtplib, "send", send, create=True):
            ok = await email_sender.send_monthly_metrics_email(
                b"full workbook", "Ноябрь 2026 [X-Lab]", "full@example.test",
            )

        self.assertTrue(ok)
        message = send.await_args.args[0]
        self.assertEqual(message["To"], "full@example.test")
        self.assertIn("Ежемесячный отчет по метрикам X-LAB VET", message["Subject"])
        self.assertIn("[X-Lab]", message["Subject"])
        body, attachment = message.get_payload()
        self.assertTrue(attachment.get_filename().startswith("metrics_report_"))
        self.assertEqual(attachment.get_payload(decode=True), b"full workbook")
        self.assertEqual(body.get_content_subtype(), "alternative")


if __name__ == "__main__":
    unittest.main()
