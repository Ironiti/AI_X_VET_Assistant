"""Route private dialog commands without live Telegram, database or API access."""
import ast
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

HANDLERS = Path(__file__).resolve().parents[1] / "bot" / "handlers"


class DialogTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("dialog_intent", HANDLERS / "dialog_intent.py")
        intent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(intent)
        self.db, self.model, self.state = AsyncMock(), AsyncMock(), AsyncMock()
        self.msg = SimpleNamespace(from_user=SimpleNamespace(id=9), chat=SimpleNamespace(id=9), answer=AsyncMock())
        self.video, self.content, self.callback = AsyncMock(), AsyncMock(), AsyncMock()
        ns = dict(vars(intent), db=self.db, llm=self.model, send_dialog_content=self.content,
                  start_callback=self.callback, _send_instruction_media_or_placeholder=self.video,
                  _get_callback_support_keyboard=Mock(return_value="support"))
        tree = ast.parse((HANDLERS / "questions.py").read_text(encoding="utf-8-sig"))
        tree.body = [f for f in tree.body if getattr(f, "name", "") == "_route_dialog_action"]
        exec(compile(tree, "questions.py", "exec"), ns)
        self.route = ns["_route_dialog_action"]

    async def ask(self, query, *replies):
        self.model.ainvoke.side_effect = [SimpleNamespace(content=s) if isinstance(s, str)
                                         else s for s in replies]
        return await self.route(self.msg, self.state, query)

    async def test_unavailable_model_keeps_catalogue_actions(self):
        doc = {"title": "Патоморфология", "id": 41}
        red = {"title": "Пробирка с красной крышкой", "id": 51}
        gel = {"title": "Пробирка с красной крышкой, с ГЕЛЕМ", "id": 52}
        box = {"title": "Стерильный контейнер с красной крышкой", "id": 53}
        self.db.get_all_blank_documents.return_value = [doc]
        self.db.get_all_gallery_items.return_value = [red, gel, box]
        await self.ask("Отправь бланк патоморфологии", TimeoutError(), TimeoutError())
        self.content.assert_awaited_with(self.msg, "blank", item=doc, choices=None)
        await self.ask("Покажи пробирку с красной крышкой с гелем", TimeoutError(), TimeoutError())
        self.content.assert_awaited_with(self.msg, "gallery", item=gel, choices=None)
        await self.ask("Покажи пробирку с красной крышкой", TimeoutError(), TimeoutError())
        self.content.assert_awaited_with(self.msg, "gallery", item=None, choices=[red, gel])
        self.video.assert_not_awaited()

    async def test_no_foreign_supply_form(self):
        for text in ("форма на заказ расходников", "Хочу заказать расходные материалы"):
            self.assertTrue(await self.ask(text))
            self.msg.answer.assert_awaited_with("В X-Lab нет формы заказа расходных материалов. "
                                                "Вы можете заказать звонок специалиста.",
                                                reply_markup="support")
        self.video.assert_not_awaited()
        self.model.ainvoke.assert_not_awaited()

    async def test_document_photo_and_sections(self):
        for text, action in (("Покажи стоп-лист", "stoplist"), ("Дай бланки", "blank"),
                             ("Покажи все пробирки", "gallery")):
            self.assertTrue(await self.ask(text))
            self.content.assert_awaited_with(self.msg, action, item=None, choices=None)
        doc = {"title": "Патоморфология", "id": 15}
        self.db.get_all_blank_documents.return_value = [doc]
        await self.ask("Пришли бланк патоморфологии", "document", "1")
        self.content.assert_awaited_with(self.msg, "blank", item=doc, choices=None)
        photo = {"title": "Пробирка с красной крышкой", "id": 12}
        self.db.get_all_gallery_items.return_value = [photo]
        await self.ask("Покажи пробирку с красной крышкой", "photo", "1")
        self.content.assert_awaited_with(self.msg, "gallery", item=photo, choices=None)
        await self.ask("Хочу заказать звонок")
        self.callback.assert_awaited_once_with(self.msg, self.state)
        self.video.assert_not_awaited()

    async def test_no_video_fallback(self):
        for text in ("AN38AC в стоп-листе?", "Какая форма эритроцитов?", "информация о тесте"):
            self.assertFalse(await self.ask(text, TimeoutError()))
        for text in ("AN38AC", "фруктозамин", "цитология", "куаголограма", "как хранить кровь"):
            self.model.reset_mock()
            self.assertFalse(await self.ask(text))
            self.model.ainvoke.assert_not_awaited()
        await self.ask("Пришли бланк", "instruction_stoplist")
        self.video.assert_not_awaited()
        text = "Пришли видео по стоп-листу"
        await self.ask(text)
        self.video.assert_awaited_once_with(self.msg, "instruction_stoplist", text)
