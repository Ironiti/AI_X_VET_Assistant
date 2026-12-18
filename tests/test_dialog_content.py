"""Exercise the real inline keyboards without starting the bot or opening a database."""
import importlib
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch


class DialogContentTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        bot = ModuleType("bot")
        bot.__path__ = [str(root / "bot")]
        handlers = ModuleType("bot.handlers")
        handlers.__path__ = [str(root / "bot" / "handlers")]
        cls.db = AsyncMock()
        cls.send_doc = AsyncMock()
        modules = {
            "bot": bot,
            "bot.handlers": handlers,
            "src.database.db_init": SimpleNamespace(db=cls.db),
        }
        stubs = patch.dict(sys.modules, modules)
        stubs.start()
        cls.addClassCleanup(stubs.stop)
        for name in ("bot.handlers.content", "bot.handlers.news", "bot.keyboards"):
            sys.modules.pop(name, None)
        cls.content = importlib.import_module("bot.handlers.content")
        cls.news = importlib.import_module("bot.handlers.news")

    def setUp(self):
        self.db.reset_mock()
        self.db.get_user.return_value = {"role": "user"}
        self.message = SimpleNamespace(from_user=SimpleNamespace(id=1), answer_photo=AsyncMock(),
                                       answer_document=self.send_doc, answer=AsyncMock())
        self.entry = {"id": 3, "title": "A & B", "file_id": "untrusted"}
        self.send_doc.reset_mock()

    def assert_inline(self, sent, action):
        keyboard = sent.await_args.kwargs["reply_markup"]
        self.assertIn(action, [b.callback_data for row in keyboard.inline_keyboard for b in row])

    async def test_photo_and_document_are_reloaded_from_active_records(self):
        self.db.get_gallery_item.return_value = dict(self.entry, file_id="photo")
        await self.content.send_dialog_content(self.message, "gallery", self.entry)
        photo = self.message.answer_photo
        self.assertEqual(photo.await_args.kwargs["photo"], "photo")
        self.assert_inline(photo, "back_to_gallery")
        self.db.get_blank_document.return_value = dict(self.entry, file_id="doc")
        await self.content.send_dialog_content(self.message, "blank", self.entry)
        document = self.send_doc
        self.assertEqual(document.await_args.kwargs["document"], "doc")
        self.assert_inline(document, "back_to_blanks")

    async def test_unavailable_or_replaced_item_never_sends_an_attachment(self):
        self.db.get_gallery_item.return_value = None
        self.db.get_blank_document.return_value = dict(self.entry, title="Another")
        for action in ("gallery", "blank"):
            await self.content.send_dialog_content(self.message, action, self.entry)
            self.assertIn("недоступен", self.message.answer.await_args.args[0])
            self.assertEqual(self.message.answer.await_args.kwargs, {})
        self.send_doc.assert_not_awaited()
        self.message.answer_photo.assert_not_awaited()

    async def test_ambiguous_request_shows_choices_only(self):
        self.db.get_all_gallery_items.return_value = [self.entry, dict(self.entry, id=4)]
        self.db.get_all_blank_documents.return_value = [self.entry]
        self.db.get_stoplist_file.return_value = "stop-file"
        for action, button in (("gallery", "close_gallery"), ("blank", "close_blanks"), ("stoplist", "close_stoplist")):
            await self.content.send_dialog_content(self.message, action)
            self.assert_inline(self.message.answer, button)
        self.db.get_gallery_item.assert_not_awaited()
        self.db.get_blank_document.assert_not_awaited()

    async def test_only_selected_choices_are_shown(self):
        choices = [self.entry, dict(self.entry, title="C", id=4)]
        for action in ("gallery", "blank"):
            await self.content.send_dialog_content(self.message, action, choices=choices)
            sent = self.message.answer.await_args
            self.assertIn("Выберите нужный", sent.args[0])
            rows = sent.kwargs["reply_markup"].inline_keyboard
            self.assertEqual([row[0].text for row in rows[:-1]], ["A & B", "C"])
        self.db.get_all_gallery_items.assert_not_awaited()
        self.db.get_all_blank_documents.assert_not_awaited()

    async def test_unregistered_user_cannot_fetch_a_file(self):
        self.db.get_user.return_value = None
        await self.content.send_dialog_content(self.message, "blank", self.entry)
        self.assertIn("/start", self.message.answer.await_args.args[0])
        self.db.get_blank_document.assert_not_awaited()
