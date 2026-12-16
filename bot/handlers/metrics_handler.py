"""
Обработчики для просмотра метрик администратором
"""
from aiogram import Router, F
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
import html
import logging

from src.database.db_init import db
from src.database.report_metrics import load_report
from bot.keyboards import get_admin_menu_kb

logger = logging.getLogger(__name__)
metrics_router = Router()


class MetricsStates(StatesGroup):
    """Состояния для работы с метриками"""
    viewing_metrics = State()
    selecting_period = State()


def get_metrics_main_kb():
    """Главное меню метрик"""
    from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
    keyboard = [
        [KeyboardButton(text="👥 Клиентские метрики")],
        [KeyboardButton(text="⚙️ Технические метрики")],
        [KeyboardButton(text="🎯 Метрики качества")],
        [KeyboardButton(text="📊 Полный отчет")],
        [KeyboardButton(text="🔙 Назад")]
    ]
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)


def get_period_selection_kb():
    """Клавиатура выбора периода"""
    from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
    keyboard = [
        [KeyboardButton(text="📅 За сегодня")],
        [KeyboardButton(text="📅 За 7 дней"), KeyboardButton(text="📅 За 30 дней")],
        [KeyboardButton(text="📅 За всё время")],
        [KeyboardButton(text="🔙 Назад")]
    ]
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)


@metrics_router.message(F.text == "📊 Метрики системы")
async def metrics_menu(message: Message, state: FSMContext):
    """Главное меню метрик"""
    user_id = message.from_user.id
    user = await db.get_user(user_id)
    
    if not user or user['role'] != 'admin':
        await message.answer("У вас нет доступа к этой функции.")
        return
    
    await message.answer(
        "📊 <b>Система метрик</b>\n\n"
        "Выберите категорию метрик для просмотра:",
        parse_mode="HTML",
        reply_markup=get_metrics_main_kb()
    )
    await state.set_state(MetricsStates.viewing_metrics)


def _percent(count, total):
    return f"{100 * count / total:.1f}%" if total else "н/д"


def _number(value, unit):
    return f"{value:.2f} {unit}" if value is not None else "н/д"


def _clients(report):
    s = report["summary"]
    last = report["daily"][-1]
    duration = s["session_minutes"] / s["sessions"] if s["sessions"] else None
    return [
        "👥 <b>Клиентские метрики</b>",
        f"• Активные за период: <b>{s['active']}</b>",
        f"• DAU за сегодня: <b>{last['dau']}</b>",
        f"• Средний DAU: <b>{s['dau']:.1f}</b>",
        f"• MAU за 30 дней: <b>{s['mau']}</b>",
        *[f"• Возврат D{lag}: <b>{_percent(back, base)}</b> ({back} из {base})"
          for lag, (back, base) in last["retention"].items()],
        f"• Завершённые сессии: <b>{s['sessions']}</b>",
        f"• Средняя сессия: <b>{_number(duration, 'мин')}</b>",
    ]


def _technical(report):
    timing = report["summary"]["timing"]
    lines = [
        "⚙️ <b>Технические метрики</b>",
        f"• Среднее время ответа: <b>{_number(timing['avg'], 'с')}</b>",
        f"• Максимальное время ответа: <b>{_number(timing['max'], 'с')}</b>",
        f"• С замером: <b>{timing['measured']}</b>, без замера: <b>{timing['missing']}</b>",
    ]
    if report["system"]:
        latest = report["system"][0]
        lines.append(f"Ресурсы сервера на {html.escape(latest['metric_date'])}:")
        for label, key in (("CPU", "cpu_usage"), ("Память", "memory_usage"), ("Диск", "disk_usage")):
            lines.append(f"• {label}: <b>{_number(latest[key], '%')}</b>")
    return lines


def _quality(report):
    s = report["summary"]
    status = s["status"]
    share = _percent(status["found"], s["requests"] - status["off"])
    votes = s["ratings"]
    positive = _percent(votes["positive"], votes["positive"] + votes["negative"])
    return [
        "🎯 <b>Качество ответов</b>",
        f"• Общие вопросы: <b>{s['general']}</b>",
        f"• Поиск по коду: <b>{s['code_search']}</b>, по названию: <b>{s['name_search']}</b>",
        f"• Данные найдены: <b>{status['found']}</b>",
        f"• Только похожие варианты: <b>{status['similar']}</b>",
        f"• Нет данных: <b>{status['empty']}</b>",
        f"• Вне специализации: <b>{status['off']}</b>",
        f"• Ошибки: <b>{status['error']}</b>",
        f"• Статус неизвестен: <b>{status['unknown']}</b>",
        f"• Доля запросов с ответом по специализации: <b>{share}</b>",
        f"• Положительные оценки: <b>{positive}</b> (👍 {votes['positive']}, 👎 {votes['negative']})",
    ]


def _menu(report):
    return [
        "⭐ <b>Нажатия в главном меню</b>",
        *[f"• {html.escape(item['feature'])}: <b>{item['clicks']}</b> "
          f"({item['share_percentage']:.1f}%, {item['unique_users']} польз.)"
          for item in report["feature_usage"]],
    ]


async def _show_report(message, days, *sections):
    user = await db.get_user(message.from_user.id)
    if not user or user["role"] != "admin":
        await message.answer("У вас нет доступа к этой функции.")
        return

    loading = await message.answer("⏳ Загружаю метрики...")
    try:
        report = await load_report(db.db_path, days=days)
        s = report["summary"]
        daily = report["daily"]
        lines = [
            f"📊 <b>Метрики за {days} дней</b>",
            f"{report['start']:%d.%m.%Y} — {report['end']:%d.%m.%Y %H:%M} МСК",
            f"• Запросы: <b>{s['requests']}</b>",
            f"• Авторы запросов: <b>{s['askers']}</b>",
            f"• Запросы за сегодня: <b>{daily[-1]['requests']}</b>",
            f"• Действия: <b>{s['actions']}</b>",
            f"• Выбор из списка: <b>{s['select']}</b>",
            f"• Переходы по ссылкам: <b>{s['links']}</b>",
        ]
        if days > 7:
            lines.append(f"• Запросы за 7 дней: <b>{sum(d['requests'] for d in daily[-7:])}</b>")
        for section in sections:
            lines.append("")
            lines.extend(section(report))
        response = "\n".join(lines)
    except Exception:
        logger.exception("Не удалось загрузить метрики")
        response = "❌ Не удалось загрузить метрики."
    finally:
        await loading.delete()
    await message.answer(response, parse_mode="HTML", reply_markup=get_metrics_main_kb())


@metrics_router.message(MetricsStates.viewing_metrics, F.text == "👥 Клиентские метрики")
async def show_client_metrics(message: Message, state: FSMContext):
    await _show_report(message, 30, _clients)


@metrics_router.message(MetricsStates.viewing_metrics, F.text == "⚙️ Технические метрики")
async def show_technical_metrics(message: Message, state: FSMContext):
    await _show_report(message, 7, _technical, _menu)


@metrics_router.message(MetricsStates.viewing_metrics, F.text == "🎯 Метрики качества")
async def show_quality_metrics(message: Message, state: FSMContext):
    await _show_report(message, 7, _quality)


@metrics_router.message(MetricsStates.viewing_metrics, F.text == "📊 Полный отчет")
async def show_comprehensive_metrics(message: Message, state: FSMContext):
    await _show_report(message, 30, _clients, _technical, _quality, _menu)


@metrics_router.message(MetricsStates.viewing_metrics, F.text == "🔙 Назад")
async def back_from_metrics(message: Message, state: FSMContext):
    """Возврат в главное меню админа"""
    await state.clear()
    await message.answer(
        "Главное меню администратора",
        reply_markup=get_admin_menu_kb()
    )
