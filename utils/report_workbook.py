"""Представление готового среза метрик. Здесь нет обращений к базе данных."""

import io
import math
import re
from datetime import datetime, timedelta, timezone

import xlsxwriter
from xlsxwriter.utility import xl_col_to_name


_KINDS = {"general": "💬 Общий вопрос", "name_search": "📝 Поиск по названию",
          "code_search": "🔍 Поиск по коду"}
_STATUS = {"found": "✅ Успешно", "empty": "✅ Обработано (нет результата)", "off": "Вне специализации",
           "error": "❌ Ошибка", "similar": "Похожие варианты", "unknown": "Статус неизвестен"}
_MSK = timezone(timedelta(hours=3))
_CONTACTS = (
    r"(?i)(?:\w+://|www\.|(?:t\.me|vk\.com|max\.ru)/)\S+"
    r"|(?<!\S)[^\s@]*@[^\s@]+"
    r"|\+?\d(?:[ \t().\-/]*\d){6,}"
)
_ID_LABEL = r"|\b(?:(?:user|telegram|tg|vk)[_ ]?id|id|ид|код клиента)"
_ID_VALUE = r"\s*[:=№#-]?\s*[\w-]+"
_PRIVATE = re.compile(_CONTACTS + _ID_LABEL + _ID_VALUE)
# In a registration name, «Ида» and «Идрис» are not ID labels.
_NAME_PRIVATE = re.compile(_CONTACTS + _ID_LABEL + r"(?=\b|\d|_)" + _ID_VALUE)


def _ratio(count, base):
    return count / base if base else None


def _date(value):
    stamp = datetime.fromisoformat(str(value))
    if stamp.tzinfo:
        stamp = stamp.astimezone(_MSK).replace(tzinfo=None)
    return stamp


def render_report(report, *, dau_only=False, include_transitions=True, separate_menu=False):
    """Формирует XLSX в памяти. Любое содержимое сообщений остаётся текстом."""
    output = io.BytesIO()
    options = {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    with xlsxwriter.Workbook(output, options) as workbook:
        view = _Report(workbook, report)
        if dau_only:
            view.dau()
        else:
            view.summary()
            view.instructions()
            view.clients()
            view.technical(show_clicks=include_transitions and not separate_menu)
            view.quality()
            if include_transitions and separate_menu:
                view.menu()
            view.details()
    return output.getvalue()


def create_formats(workbook):
    """Создает все необходимые форматы для документа"""
    formats = {}

    # Корпоративная палитра цветов
    PRIMARY_BLUE = '#1E3A8A'
    LIGHT_BLUE = '#DBEAFE'
    ACCENT_BLUE = '#3B82F6'
    SUCCESS_GREEN = '#10B981'
    WARNING_YELLOW = '#F59E0B'
    ERROR_RED = '#EF4444'
    GRAY_LIGHT = '#F3F4F6'
    GRAY_DARK = '#6B7280'

    # Главный заголовок документа
    formats['main_title'] = workbook.add_format({
        'bold': True,
        'font_size': 20,
        'font_color': 'white',
        'bg_color': PRIMARY_BLUE,
        'align': 'center',
        'valign': 'vcenter',
        'border': 2,
        'border_color': PRIMARY_BLUE
    })

    # Подзаголовок документа
    formats['subtitle'] = workbook.add_format({
        'font_size': 12,
        'font_color': GRAY_DARK,
        'bg_color': LIGHT_BLUE,
        'align': 'center',
        'valign': 'vcenter',
        'border': 1,
        'border_color': ACCENT_BLUE
    })

    # Заголовок секции
    formats['section_header'] = workbook.add_format({
        'bold': True,
        'font_size': 14,
        'font_color': 'white',
        'bg_color': ACCENT_BLUE,
        'align': 'left',
        'valign': 'vcenter',
        'border': 1,
        'left': 2,
        'border_color': PRIMARY_BLUE
    })

    # Заголовок подсекции
    formats['subsection_header'] = workbook.add_format({
        'bold': True,
        'font_size': 12,
        'font_color': PRIMARY_BLUE,
        'bg_color': LIGHT_BLUE,
        'align': 'left',
        'valign': 'vcenter',
        'border': 1
    })

    # Заголовок таблицы
    formats['table_header'] = workbook.add_format({
        'bold': True,
        'font_size': 11,
        'font_color': 'white',
        'bg_color': PRIMARY_BLUE,
        'align': 'center',
        'valign': 'vcenter',
        'border': 1,
        'text_wrap': True
    })

    # Метка (label) для метрик
    formats['metric_label'] = workbook.add_format({
        'bold': True,
        'font_size': 11,
        'font_color': '#1F2937',
        'bg_color': GRAY_LIGHT,
        'align': 'left',
        'valign': 'vcenter',
        'border': 1,
        'indent': 1
    })

    # Значение метрики
    formats['metric_value'] = workbook.add_format({
        'bold': True,
        'font_size': 11,
        'font_color': '#1F2937',
        'align': 'right',
        'valign': 'vcenter',
        'border': 1,
        'num_format': '#,##0'
    })

    # Значение метрики (процент) - текстовый формат
    formats['metric_percent'] = workbook.add_format({
        'bold': True,
        'font_size': 11,
        'font_color': '#1F2937',
        'align': 'right',
        'valign': 'vcenter',
        'border': 1
    })

    # Значение метрики (десятичное)
    formats['metric_decimal'] = workbook.add_format({
        'bold': True,
        'font_size': 11,
        'font_color': '#1F2937',
        'align': 'right',
        'valign': 'vcenter',
        'border': 1,
        'num_format': '0.00'
    })

    # Ячейка данных таблицы
    formats['cell_data'] = workbook.add_format({
        'font_size': 10,
        'align': 'left',
        'valign': 'vcenter',
        'border': 1
    })

    # Ячейка данных таблицы (число)
    formats['cell_number'] = workbook.add_format({
        'font_size': 10,
        'align': 'right',
        'valign': 'vcenter',
        'border': 1,
        'num_format': '#,##0'
    })

    # Ячейка данных таблицы (десятичное)
    formats['cell_decimal'] = workbook.add_format({
        'font_size': 10,
        'align': 'right',
        'valign': 'vcenter',
        'border': 1,
        'num_format': '0.00'
    })

    # Положительный результат - текстовый формат
    formats['good'] = workbook.add_format({
        'bold': True,
        'font_color': SUCCESS_GREEN,
        'bg_color': '#D1FAE5',
        'align': 'right',
        'valign': 'vcenter',
        'border': 1
    })

    # Предупреждение - текстовый формат
    formats['warning'] = workbook.add_format({
        'bold': True,
        'font_color': WARNING_YELLOW,
        'bg_color': '#FEF3C7',
        'align': 'right',
        'valign': 'vcenter',
        'border': 1
    })

    # Негативный результат - текстовый формат
    formats['bad'] = workbook.add_format({
        'bold': True,
        'font_color': ERROR_RED,
        'bg_color': '#FEE2E2',
        'align': 'right',
        'valign': 'vcenter',
        'border': 1
    })

    # KPI - высокий показатель
    formats['kpi_high'] = workbook.add_format({
        'bold': True,
        'font_size': 14,
        'font_color': SUCCESS_GREEN,
        'bg_color': '#ECFDF5',
        'align': 'right',
        'valign': 'vcenter',
        'border': 2,
        'border_color': SUCCESS_GREEN,
        'num_format': '0.00'
    })

    # KPI - средний показатель
    formats['kpi_medium'] = workbook.add_format({
        'bold': True,
        'font_size': 14,
        'font_color': WARNING_YELLOW,
        'bg_color': '#FFFBEB',
        'align': 'right',
        'valign': 'vcenter',
        'border': 2,
        'border_color': WARNING_YELLOW,
        'num_format': '0.00'
    })

    # KPI - низкий показатель
    formats['kpi_low'] = workbook.add_format({
        'bold': True,
        'font_size': 14,
        'font_color': ERROR_RED,
        'bg_color': '#FEF2F2',
        'align': 'right',
        'valign': 'vcenter',
        'border': 2,
        'border_color': ERROR_RED,
        'num_format': '0.00'
    })

    # Дата/время
    formats['datetime'] = workbook.add_format({
        'font_size': 10,
        'font_color': GRAY_DARK,
        'align': 'center',
        'valign': 'vcenter',
        'border': 1
    })

    formats['total_row'] = workbook.add_format({
        'bold': True,
        'font_size': 10,
        'font_color': '#0F172A',
        'bg_color': LIGHT_BLUE,
        'align': 'right',
        'valign': 'vcenter',
        'border': 1,
        'num_format': '#,##0',
    })

    return formats


class _Report:
    """Прежний шаблон Excel. Все листы строятся из одного среза без повторных запросов."""

    def __init__(self, book, report):
        self.book = book
        self.formats = create_formats(book)
        self.report = report
        self.days = report.get("days", len(report["daily"]))
        self.features = [(f["key"], f["feature"]) for f in report["feature_usage"]]
        self.daily = list(reversed(report["daily"]))

    def performance(self):
        for kind in sorted(_KINDS):
            events = [r for r in self.report["rows"] if r["kind"] == kind]
            times = [r["seconds"] for r in events if r["seconds"] is not None and r["seconds"] > 0]
            yield dict(request_type=kind, count=len(events), avg_time=_ratio(math.fsum(times), len(times)),
                       successful=sum(r["status"] == "found" for r in events),
                       off_topic=sum(r["status"] == "off" for r in events),
                       no_answer=sum(r["status"] not in ("found", "off") for r in events))

    def menu(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('📌 Функции меню')
        daily_usage = self.report["daily_usage"]
        feature_keys = [feature_key for feature_key, _ in self.features]
        headers = ['Дата', *[label for _, label in self.features], 'Всего']

        worksheet.freeze_panes(1, 1)
        worksheet.set_column(0, 0, 13)
        worksheet.set_column(1, len(feature_keys), 25)
        worksheet.set_column(len(feature_keys) + 1, len(feature_keys) + 1, 12)

        for column, header in enumerate(headers):
            worksheet.write(0, column, header, formats['table_header'])

        for row, day_data in enumerate(daily_usage, start=1):
            worksheet.write(row, 0, day_data.get('date', ''), formats['cell_data'])
            for column, feature_key in enumerate(feature_keys, start=1):
                worksheet.write(
                    row,
                    column,
                    day_data.get(feature_key, 0) or 0,
                    formats['cell_number'],
                )
            worksheet.write(
                row,
                len(feature_keys) + 1,
                day_data.get('total_clicks', 0) or 0,
                formats['cell_number'],
            )

        if daily_usage:
            worksheet.autofilter(0, 0, len(daily_usage), len(headers) - 1)
            chart = workbook.add_chart({'type': 'line'})
            last_excel_row = len(daily_usage) + 1
            total_column = xl_col_to_name(len(feature_keys) + 1)
            chart.add_series({
                'name': 'Все нажатия',
                'categories': f"='📌 Функции меню'!$A$2:$A${last_excel_row}",
                'values': (
                    f"='📌 Функции меню'!${total_column}$2:"
                    f"${total_column}${last_excel_row}"
                ),
                'line': {'color': '#1E3A8A', 'width': 2.5},
                'marker': {'type': 'circle', 'size': 4},
            })
            chart.set_title({'name': 'Все нажатия по дням'})
            chart.set_x_axis({'name': 'Дата'})
            chart.set_y_axis({'name': 'Количество нажатий', 'min': 0})
            chart.set_legend({'none': True})
            chart.set_size({'width': 920, 'height': 430})
            worksheet.insert_chart(len(daily_usage) + 3, 0, chart)

    def summary(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('📊 Сводная панель')

        # Настройка размеров колонок
        worksheet.set_column('A:A', 40)
        worksheet.set_column('B:B', 20)
        worksheet.set_column('C:C', 25)
        worksheet.set_column('D:D', 60)  # Добавляем столбец для интерпретации

        row = 0

        # Главный заголовок
        worksheet.merge_range(row, 0, row, 3,
                            f'ОТЧЕТ ПО МЕТРИКАМ СИСТЕМЫ',
                            formats['main_title'])
        worksheet.set_row(row, 30)
        row += 1

        # Подзаголовок с периодом и датой
        period_text = f'Период анализа: {days} дней | Сформирован: {datetime.now(_MSK).strftime("%d.%m.%Y %H:%M")}'
        worksheet.merge_range(row, 0, row, 3, period_text, formats['subtitle'])
        worksheet.set_row(row, 20)
        row += 2

        # Получаем данные
        summary = self.report["summary"]

        # ===== КЛЮЧЕВЫЕ ПОКАЗАТЕЛИ (KPI) =====
        worksheet.merge_range(row, 0, row, 3,
                            '🎯 КЛЮЧЕВЫЕ ПОКАЗАТЕЛИ ЭФФЕКТИВНОСТИ',
                            formats['section_header'])
        worksheet.set_row(row, 25)
        row += 1

        dau_list = self.daily

        # Средний DAU
        if dau_list and len(dau_list) > 0:
            avg_dau = sum(d.get('dau', 0) for d in dau_list) / len(dau_list)
            worksheet.write(row, 0, '👥 Средний DAU (активных пользователей в день)', formats['metric_label'])
            # Норма задана как DAU/MAU = 5–15% (аналогичные продукты РФ).
            # В отчёте MAU сейчас не рассчитывается, поэтому НЕ оцениваем DAU по норме,
            # а показываем абсолютное значение и пояснение.
            worksheet.write(row, 1, avg_dau, formats['metric_decimal'])
            worksheet.write(row, 2, 'пользователей', formats['metric_value'])
            # По требованию: нормы для среднего DAU не выводим, так как в отчёте нет MAU.
            worksheet.write(row, 3, '', formats['cell_data'])
            row += 1

        # Успешность решения (conversion rate)
        # По требованию: «вне специализации» (🔵) НЕ должно влиять на проценты.
        # Поэтому считаем только по релевантным запросам: correct + no_answer (таймаут/нет информации).
        correct_answers = summary["status"]["found"]
        relevant_total = summary["requests"] - summary["status"]["off"]
        accuracy = (correct_answers / relevant_total * 100) if relevant_total > 0 else 0

        worksheet.write(row, 0, '✅ Успешность решения (доля запросов с результатом)', formats['metric_label'])

        # Создаем специальный формат с соответствующим цветом без процента в num_format
        # Цвета под «Успешность решения (conversion rate)».
        # Норма (аналогичные продукты РФ): 60–80%.
        # Логика цветов:
        # - < 60%  : 🔴 ниже нормы
        # - 60–80% : 🟡 в норме
        # - ≥ 80%  : 🟢 выше нормы
        acc_format = workbook.add_format({
            'bold': True,
            'font_size': 14,
            'font_color': '#10B981' if accuracy >= 80 else '#F59E0B' if accuracy >= 60 else '#EF4444',
            'bg_color': '#ECFDF5' if accuracy >= 80 else '#FFFBEB' if accuracy >= 60 else '#FEF2F2',
            'align': 'right',
            'valign': 'vcenter',
            'border': 2,
            'border_color': '#10B981' if accuracy >= 80 else '#F59E0B' if accuracy >= 60 else '#EF4444'
        })

        worksheet.write(row, 1, f'{accuracy:.1f}%' if relevant_total else None, acc_format)
        worksheet.write(row, 2, f'{correct_answers}/{relevant_total} вопросов' if relevant_total else None, formats['metric_value'])
        # Интерпретация
        # Норма по успешности решения (conversion rate) для аналогичных продуктов РФ: 60–80%.
        if accuracy >= 80:
            interpretation = '🟢 ≥ 80% — высокий уровень успешных решений (ориентир: 60–80%)'
        elif accuracy >= 60:
            interpretation = '🟡 60–80% — соответствует ориентиру (ориентир: 60–80%)'
        else:
            interpretation = '🔴 < 60% — ниже ориентира, требуется улучшение базы знаний/логики (ориентир: 60–80%)'
        worksheet.write(row, 3, interpretation if relevant_total else None, formats['cell_data'])
        row += 1

        # Оценки пользователей и response rate не выводятся в ежемесячном отчете.
        row += 1

        # ===== КЛИЕНТСКАЯ АКТИВНОСТЬ =====
        worksheet.merge_range(row, 0, row, 3,
                            '👥 КЛИЕНТСКАЯ АКТИВНОСТЬ',
                            formats['section_header'])
        worksheet.set_row(row, 25)
        row += 1

        # Retention
        if self.daily:
            retention = self.daily[0]["retention"]
            worksheet.merge_range(row, 0, row, 3, 'Показатели удержания (Retention)', formats['subsection_header'])
            row += 1

            returned, cohort = retention[1]
            ret_1d = 100 * returned / cohort if cohort else 0
            worksheet.write(row, 0, '  • Retention 1 день', formats['metric_label'])

            # Создаем формат с цветом без процента в num_format
            ret_1d_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981' if ret_1d >= 20 else '#EF4444',
                'bg_color': '#D1FAE5' if ret_1d >= 20 else '#FEE2E2',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1
            })
            worksheet.write(row, 1, f'{ret_1d:.1f}%' if cohort else None, ret_1d_format)
            worksheet.write(row, 2, self._get_retention_status_1d(ret_1d) if cohort else None, formats['cell_data'])
            # Интерпретация
            # Норма (аналогичные продукты РФ): 20–35%
            if ret_1d >= 35:
                interpretation = '🟢 ≥ 35% — отлично (ориентир: 20–35%)'
            elif ret_1d >= 20:
                interpretation = '🟢 20–35% — норма (норма: 20–35%)'
            else:
                interpretation = '🔴 < 20% — ниже нормы (норма: 20–35%)'
            worksheet.write(row, 3, interpretation if cohort else None, formats['cell_data'])
            row += 1

            returned, cohort = retention[7]
            ret_7d = 100 * returned / cohort if cohort else 0
            worksheet.write(row, 0, '  • Retention 7 дней', formats['metric_label'])

            ret_7d_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981' if ret_7d >= 10 else '#EF4444',
                'bg_color': '#D1FAE5' if ret_7d >= 10 else '#FEE2E2',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1
            })
            worksheet.write(row, 1, f'{ret_7d:.1f}%' if cohort else None, ret_7d_format)
            worksheet.write(row, 2, self._get_retention_status_7d(ret_7d) if cohort else None, formats['cell_data'])
            # Интерпретация
            # Норма (аналогичные продукты РФ): 10–20%
            if ret_7d >= 20:
                interpretation = '🟢 ≥ 20% — отлично (ориентир: 10–20%)'
            elif ret_7d >= 10:
                interpretation = '🟢 10–20% — норма (норма: 10–20%)'
            else:
                interpretation = '🔴 < 10% — ниже нормы (норма: 10–20%)'
            worksheet.write(row, 3, interpretation if cohort else None, formats['cell_data'])
            row += 1

            returned, cohort = retention[30]
            ret_30d = 100 * returned / cohort if cohort else 0
            worksheet.write(row, 0, '  • Retention 30 дней', formats['metric_label'])

            ret_30d_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981' if ret_30d >= 8 else '#EF4444',
                'bg_color': '#D1FAE5' if ret_30d >= 8 else '#FEE2E2',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1
            })
            worksheet.write(row, 1, f'{ret_30d:.1f}%' if cohort else None, ret_30d_format)
            worksheet.write(row, 2, self._get_retention_status_30d(ret_30d) if cohort else None, formats['cell_data'])
            # Интерпретация
            interpretation = f'Вернулись {returned} из {cohort} активных 30 дней назад. Ориентир: 8–15%.'
            worksheet.write(row, 3, interpretation if cohort else None, formats['cell_data'])
            row += 1

        row += 1

        # === ВРЕМЯ АКТИВНОСТИ ПОЛЬЗОВАТЕЛЕЙ ===
        worksheet.merge_range(row, 0, row, 3,
                            '⏱️ ВРЕМЯ АКТИВНОСТИ ПОЛЬЗОВАТЕЛЕЙ',
                            formats['section_header'])
        worksheet.set_row(row, 25)
        row += 1

        # Средняя длительность сессии
        total_sessions = summary["sessions"]
        if total_sessions:
            avg_duration = summary["session_minutes"] / total_sessions

            # Основная метрика - средняя длительность
            worksheet.write(row, 0, '📊 Средняя длительность сессии', formats['metric_label'])
            kpi_format_duration = workbook.add_format({
                'bold': True,
                'font_size': 14,
                'font_color': '#10B981' if 2 <= avg_duration <= 5 else '#F59E0B' if avg_duration < 2 or 5 < avg_duration <= 10 else '#EF4444',
                'bg_color': '#ECFDF5' if 2 <= avg_duration <= 5 else '#FFFBEB' if avg_duration < 2 or 5 < avg_duration <= 10 else '#FEF2F2',
                'align': 'center',
                'valign': 'vcenter',
                'border': 2,
                'border_color': '#10B981' if 2 <= avg_duration <= 5 else '#F59E0B' if avg_duration < 2 or 5 < avg_duration <= 10 else '#EF4444',
                'num_format': '0.00'
            })
            worksheet.write(row, 1, avg_duration, kpi_format_duration)
            worksheet.write(row, 2, 'минут', formats['metric_value'])
            # Интерпретация
            if 2 <= avg_duration <= 5:
                interpretation = '🟢 2–5 мин — оптимально (норма: 2-5 минут)'
            elif avg_duration < 1:
                interpretation = '🔴 < 1 мин — пользователь не находит нужное (норма: 2-5 минут)'
            elif avg_duration < 2:
                interpretation = '🟡 1-2 мин — быстрое использование (норма: 2-5 минут)'
            elif 5 < avg_duration <= 10:
                interpretation = '🟡 5-10 мин — приемлемо (норма: 2-5 минут)'
            else:
                interpretation = '🔴 > 10 мин — возможны сложности с навигацией (норма: 2-5 минут)'
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

            # Количество сессий
            worksheet.write(row, 0, '  📈 Всего сессий за период', formats['metric_label'])
            worksheet.write(row, 1, total_sessions, formats['metric_value'])
            row += 1

            # Общее время активности
            total_activity_time = summary["session_minutes"]
            worksheet.write(row, 0, '  ⏳ Суммарное время активности', formats['metric_label'])
            worksheet.write(row, 1, total_activity_time, formats['metric_decimal'])
            worksheet.write(row, 2, 'минут', formats['metric_value'])
            row += 1
        else:
            worksheet.write(row, 0, '⏱️ Средняя длительность сессии', formats['metric_label'])
            worksheet.merge_range(row, 1, row, 3, 'Данные недоступны', formats['metric_value'])
            row += 1

        row += 1

        row += 1

        # Объем обращений
        if dau_list:
            worksheet.merge_range(row, 0, row, 3, 'Объем обращений', formats['subsection_header'])
            row += 1

            # NOTE: dau_list приходит отсортированным по убыванию даты (ORDER BY activity_date DESC)
            # dau_list[0] = самая свежая дата (сегодня или последний день с данными)
            # dau_list[:7] = последние 7 дней
            today_req = dau_list[0]["requests"] if dau_list else 0
            week_req = sum(d["requests"] for d in dau_list[:7])
            month_req = sum(d["requests"] for d in dau_list)

            worksheet.write(row, 0, '  📅 За последний день', formats['metric_label'])
            worksheet.write(row, 1, today_req, formats['metric_value'])
            row += 1

            worksheet.write(row, 0, '  📅 За последние 7 дней', formats['metric_label'])
            worksheet.write(row, 1, week_req, formats['metric_value'])
            row += 1

            worksheet.write(row, 0, f'  📅 За весь период ({days} дней)', formats['metric_label'])
            worksheet.write(row, 1, month_req, formats['metric_value'])
            row += 2

        # ===== ПРОИЗВОДИТЕЛЬНОСТЬ СИСТЕМЫ =====
        worksheet.merge_range(row, 0, row, 3,
                            '⚡ ПРОИЗВОДИТЕЛЬНОСТЬ СИСТЕМЫ',
                            formats['section_header'])
        worksheet.set_row(row, 25)
        row += 1

        # Получаем данные о времени ответа
        overall = summary["timing"]
        if overall:
            total_requests = summary["requests"]
            no_response_time = overall["missing"]
            measured_requests = overall["measured"]
            le_3_sec, between_3_6_sec, between_6_10_sec, gt_10_sec = overall["buckets"]

            # Проценты считаем от ЗАМЕРЕННЫХ (measured_requests)
            pct_le_3 = (le_3_sec / measured_requests * 100) if measured_requests > 0 else 0
            pct_3_6 = (between_3_6_sec / measured_requests * 100) if measured_requests > 0 else 0
            pct_6_10 = (between_6_10_sec / measured_requests * 100) if measured_requests > 0 else 0
            pct_gt_10 = (gt_10_sec / measured_requests * 100) if measured_requests > 0 else 0

            # Отдельно показываем долю "не измерено" (NULL response_time) от общего числа запросов
            pct_no_rt = (no_response_time / total_requests * 100) if total_requests > 0 else 0

            percent_num_format = '0.0%'

            # 1) ≤ 3 секунд
            worksheet.write(row, 0, '⚡ Время ответа ≤ 3 секунд', formats['metric_label'])
            pct_3sec_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981',
                'bg_color': '#D1FAE5',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1,
                'num_format': percent_num_format
            })
            worksheet.write(row, 1, pct_le_3 / 100 if measured_requests else None, pct_3sec_format)
            worksheet.write(row, 2, f'{le_3_sec}/{measured_requests}', formats['metric_value'])
            worksheet.write(row, 3, 'Доля быстрых ответов среди замеренных', formats['cell_data'])
            row += 1

            # 2) 3–6 секунд
            worksheet.write(row, 0, '⚡ Время ответа 3–6 секунд', formats['metric_label'])
            # 30–60 сек находится в пределах нормы → зелёный
            pct_3_6_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981',
                'bg_color': '#D1FAE5',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1,
                'num_format': percent_num_format
            })
            worksheet.write(row, 1, pct_3_6 / 100 if measured_requests else None, pct_3_6_format)
            worksheet.write(row, 2, f'{between_3_6_sec}/{measured_requests}', formats['metric_value'])
            worksheet.write(row, 3, 'Доля ответов, укладывающихся в 3–6 секунд', formats['cell_data'])
            row += 1

            # 3) 6–10 секунд
            worksheet.write(row, 0, '🟡 Время ответа 6–10 секунд', formats['metric_label'])
            # 60–120 сек = верхняя часть нормы → жёлтый (требует наблюдения)
            pct_6_10_format = workbook.add_format({
                'bold': True,
                'font_color': '#F59E0B',
                'bg_color': '#FEF3C7',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1,
                'num_format': percent_num_format
            })
            worksheet.write(row, 1, pct_6_10 / 100 if measured_requests else None, pct_6_10_format)
            worksheet.write(row, 2, f'{between_6_10_sec}/{measured_requests}', formats['metric_value'])
            worksheet.write(row, 3, 'Пограничная зона: ответы заметно медленнее быстрых', formats['cell_data'])
            row += 1

            # 4) > 10 секунд
            worksheet.write(row, 0, '🔴 Время ответа > 10 секунд', formats['metric_label'])
            pct_10sec_format = workbook.add_format({
                'bold': True,
                'font_color': '#EF4444',
                'bg_color': '#FEE2E2',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1,
                'num_format': percent_num_format
            })
            worksheet.write(row, 1, pct_gt_10 / 100 if measured_requests else None, pct_10sec_format)
            worksheet.write(row, 2, f'{gt_10_sec}/{measured_requests}', formats['metric_value'])
            worksheet.write(row, 3, 'Доля очень медленных ответов (>10 секунд)', formats['cell_data'])
            row += 1

            # 5) Не измерено (response_time IS NULL) — отдельно, чтобы было понятно, почему распределение не даёт 100% от total_requests
            if total_requests > 0 and no_response_time > 0:
                worksheet.write(row, 0, '⚪ Ответы без метрики времени (NULL)', formats['metric_label'])
                pct_no_rt_format = workbook.add_format({
                    'bold': True,
                    'font_color': '#6B7280',
                    'bg_color': '#F3F4F6',
                    'align': 'right',
                    'valign': 'vcenter',
                    'border': 1,
                    'num_format': percent_num_format
                })
                worksheet.write(row, 1, (pct_no_rt / 100), pct_no_rt_format)
                worksheet.write(row, 2, f'{no_response_time}/{total_requests}', formats['metric_value'])
                worksheet.write(row, 3, 'Эти запросы НЕ вошли в распределение по времени ответа', formats['cell_data'])
                row += 1

            # Среднее время ответа
            avg_response = overall["avg"]
            worksheet.write(row, 0, '⏱️ Среднее время ответа', formats['metric_label'])
            worksheet.write(row, 1, avg_response, formats['metric_decimal'])
            worksheet.write(row, 2, 'секунд', formats['metric_value'])
            row += 1

            # Минимальное время ответа
            min_response = overall["min"]
            worksheet.write(row, 0, '⚡ Минимальное время ответа', formats['metric_label'])
            worksheet.write(row, 1, min_response, formats['metric_decimal'])
            worksheet.write(row, 2, 'секунд', formats['metric_value'])
            row += 1

            # Максимальное время ответа (с учетом аварийных случаев)
            max_response = overall["max"]
            worksheet.write(row, 0, '🔴 Максимальное время с учетом аварийных случаев', formats['metric_label'])
            worksheet.write(row, 1, max_response, formats['metric_decimal'])
            worksheet.write(row, 2, 'секунд', formats['metric_value'])
            row += 2

        # ===== КАЧЕСТВО ОБСЛУЖИВАНИЯ =====
        worksheet.merge_range(row, 0, row, 3,
                            '🎯 КАЧЕСТВО ОБСЛУЖИВАНИЯ',
                            formats['section_header'])
        worksheet.set_row(row, 25)
        row += 1

        if summary:
            total = summary["requests"]
            correct = correct_answers
            out_of_scope = summary["status"]["off"]
            no_answer = relevant_total - correct

            worksheet.write(row, 0, '📊 Всего запросов обработано', formats['metric_label'])
            worksheet.write(row, 1, total, formats['metric_value'])
            row += 1

            correct_pct = accuracy
            worksheet.write(row, 0, '✅ Корректных ответов (с данными)', formats['metric_label'])

            correct_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981' if correct_pct >= 95 else '#F59E0B' if correct_pct >= 90 else '#EF4444',
                'bg_color': '#D1FAE5' if correct_pct >= 95 else '#FEF3C7' if correct_pct >= 90 else '#FEE2E2',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1
            })
            worksheet.write(row, 1, f'{correct_pct:.1f}%' if relevant_total else None, correct_format)
            worksheet.write(row, 2, f'{correct} запросов', formats['metric_value'])
            # Интерпретация
            if correct_pct >= 95:
                interpretation = '🟢 Высокий уровень надёжности (норма: ≥95%)'
            elif correct_pct >= 90:
                interpretation = '🟡 Требует расширения базы знаний (норма: ≥95%)'
            else:
                interpretation = '🔴 База знаний требует коррекции (норма: ≥95%)'
            worksheet.write(row, 3, interpretation if relevant_total else None, formats['cell_data'])
            row += 1

            # По требованию: «Вопросы вне специализации» считаем как
            # ✅ Обработано (нет результата) из листа «📋 Детали»
            worksheet.write(row, 0, '🔵 Вопросы вне специализации бота', formats['metric_label'])

            out_of_scope_format = workbook.add_format({
                'bold': True,
                'font_color': '#3B82F6',  # Синий цвет (нейтральный)
                'bg_color': '#DBEAFE',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1
            })
            # По требованию: для «вне специализации» показываем только количество, без процента.
            worksheet.write(row, 1, '', out_of_scope_format)
            worksheet.write(row, 2, f'{out_of_scope} запросов', formats['metric_value'])
            # Интерпретация
            interpretation = '🔵 Бот корректно определил вопрос вне специализации (не влияет на точность)'
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

            # По требованию: «Без ответа» = пользователь не получил ответ в течение 60 секунд
            # (см. расчёт в get_quality_metrics_summary)
            no_answer_pct = no_answer / relevant_total * 100 if relevant_total else 0
            worksheet.write(row, 0, '⚠️ Без ответа (нет информации)', formats['metric_label'])

            no_answer_format = workbook.add_format({
                'bold': True,
                'font_color': '#10B981' if no_answer_pct <= 5 else '#F59E0B' if no_answer_pct <= 10 else '#EF4444',
                'bg_color': '#D1FAE5' if no_answer_pct <= 5 else '#FEF3C7' if no_answer_pct <= 10 else '#FEE2E2',
                'align': 'right',
                'valign': 'vcenter',
                'border': 1
            })
            worksheet.write(row, 1, f'{no_answer_pct:.1f}%' if relevant_total else None, no_answer_format)
            worksheet.write(row, 2, f'{no_answer} запросов', formats['metric_value'])
            # Интерпретация
            if no_answer_pct <= 5:
                interpretation = '🟢 Допустимо для редких формулировок (норма: ≤5%)'
            elif no_answer_pct <= 10:
                interpretation = '🟡 Имеются пробелы в базе знаний (норма: ≤5%)'
            else:
                interpretation = '🔴 > 10% — серьёзные пробелы в базе знаний (норма: ≤5%)'
            worksheet.write(row, 3, interpretation if relevant_total else None, formats['cell_data'])
            row += 1

    def _get_retention_status_1d(self, retention_pct):
        """Возвращает статус retention 1 день"""
        if retention_pct >= 35:
            return '🟢 Отлично'
        elif retention_pct >= 20:
            return '🟡 Норма'
        else:
            return '🔴 Требует внимания'

    def _get_retention_status_7d(self, retention_pct):
        """Возвращает статус retention 7 дней"""
        if retention_pct >= 20:
            return '🟢 Отлично'
        elif retention_pct >= 10:
            return '🟡 Норма'
        else:
            return '🔴 Требует внимания'

    def _get_retention_status_30d(self, retention_pct):
        """Возвращает статус retention 30 дней"""
        if retention_pct >= 15:
            return '🟢 Отлично'
        elif retention_pct >= 8:
            return '🟡 Норма'
        else:
            return '🔴 Требует внимания'

    def clients(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('👥 Клиенты')

        # Заголовок
        worksheet.merge_range(0, 0, 0, len(self.features) + 1,
                            f'КЛИЕНТСКИЕ МЕТРИКИ ЗА {days} ДНЕЙ',
                            formats['main_title'])
        worksheet.set_row(0, 30)

        # DAU по дням
        dau_data = self.daily
        row = 2

        if dau_data:
            worksheet.merge_range(row, 0, row, 3,
                                'Ежедневная активность пользователей (DAU)',
                                formats['section_header'])
            row += 1

            headers = ['Дата', 'DAU', 'Всего запросов', 'Запросов/пользователь']
            for col, header in enumerate(headers):
                worksheet.write(row, col, header, formats['table_header'])

            worksheet.set_column('A:A', 15)
            worksheet.set_column('B:B', 12)
            worksheet.set_column('C:C', 18)
            worksheet.set_column('D:D', 22)

            row += 1
            for data in dau_data:
                activity_date = data["date"]
                worksheet.write(row, 0, activity_date, formats['cell_data'])
                worksheet.write(row, 1, data.get('dau', 0), formats['cell_number'])
                # «Всего запросов» = валидные запросы (как раньше)
                worksheet.write(row, 2, data["requests"], formats['cell_number'])
                avg_req = _ratio(data["requests"], data["askers"])
                worksheet.write(row, 3, avg_req, formats['cell_decimal'])
                row += 1

            # Добавляем график DAU
            if len(dau_data) > 1:
                chart = workbook.add_chart({'type': 'line'})
                chart.add_series({
                    'name': 'DAU',
                    'categories': f'=\'👥 Клиенты\'!$A$5:$A${row}',
                    'values': f'=\'👥 Клиенты\'!$B$5:$B${row}',
                    'line': {'color': '#3B82F6', 'width': 2.5}
                })
                chart.set_title({
                    'name': f'Динамика активных пользователей ({days} дней)',
                    'name_font': {'size': 14, 'bold': True}
                })
                chart.set_x_axis({'name': 'Дата', 'name_font': {'size': 11}})
                chart.set_y_axis({'name': 'Пользователей', 'name_font': {'size': 11}})
                chart.set_size({'width': 720, 'height': 400})
                chart.set_legend({'position': 'bottom'})
                worksheet.insert_chart(row + 2, 0, chart)
                row += 24

        monthly_usage = self.report["monthly_usage"]
        if monthly_usage:
            row += 2
            feature_keys = [feature_key for feature_key, _ in self.features]
            headers = ['Месяц', *[label for _, label in self.features], 'Всего']
            worksheet.merge_range(
                row,
                0,
                row,
                len(headers) - 1,
                'Использование функций по месяцам',
                formats['section_header'],
            )
            row += 1
            header_row = row
            for column, header in enumerate(headers):
                worksheet.write(row, column, header, formats['table_header'])

            worksheet.set_column(0, 0, 12)
            worksheet.set_column(1, len(feature_keys), 24)
            worksheet.set_column(len(feature_keys) + 1, len(feature_keys) + 1, 12)

            row += 1
            feature_totals = {feature_key: 0 for feature_key in feature_keys}
            for month_data in monthly_usage:
                worksheet.write(row, 0, month_data["date"], formats['cell_data'])
                for column, feature_key in enumerate(feature_keys, start=1):
                    value = month_data.get(feature_key, 0) or 0
                    worksheet.write(
                        row,
                        column,
                        value,
                        formats['cell_number'],
                    )
                    feature_totals[feature_key] += value
                worksheet.write(
                    row,
                    len(feature_keys) + 1,
                    month_data.get('total_clicks', 0) or 0,
                    formats['cell_number'],
                )
                row += 1

            total_row = row
            worksheet.write(total_row, 0, 'Всего', formats['total_row'])
            for column, feature_key in enumerate(feature_keys, start=1):
                worksheet.write(total_row, column, feature_totals[feature_key], formats['total_row'])
            worksheet.write(
                total_row,
                len(feature_keys) + 1,
                sum(feature_totals.values()),
                formats['total_row'],
            )
            row += 1

            first_feature_col = xl_col_to_name(1)
            last_feature_col = xl_col_to_name(len(feature_keys))
            chart = workbook.add_chart({'type': 'bar'})
            chart.add_series({
                'name': 'Нажатия',
                'categories': (
                    f"='👥 Клиенты'!${first_feature_col}${header_row + 1}:"
                    f"${last_feature_col}${header_row + 1}"
                ),
                'values': (
                    f"='👥 Клиенты'!${first_feature_col}${total_row + 1}:"
                    f"${last_feature_col}${total_row + 1}"
                ),
                'fill': {'color': '#3B82F6'},
                'border': {'none': True},
                'data_labels': {'value': True},
            })
            chart.set_title({'name': 'Популярность функций за весь период'})
            chart.set_x_axis({'name': 'Количество нажатий', 'min': 0})
            chart.set_y_axis({'reverse': True, 'interval_unit': 1})
            chart.set_legend({'none': True})
            chart.set_size({'width': 920, 'height': 430})
            worksheet.insert_chart(row + 1, 0, chart)

    def technical(self, *, show_clicks):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('⚙️ Технические')

        # Заголовок
        worksheet.merge_range(0, 0, 0, 4,
                            f'ТЕХНИЧЕСКИЕ МЕТРИКИ ЗА {days} ДНЕЙ',
                            formats['main_title'])
        worksheet.set_row(0, 30)

        # Метрики производительности
        perf_data = list(self.performance())

        row = 2
        worksheet.merge_range(row, 0, row, 5,
                            'Производительность по типам запросов',
                            formats['section_header'])
        row += 1

        if perf_data:
            headers = ['Тип запроса', 'Количество', 'Среднее время (сек)', 'Успешных', 'Без ответа', 'Вне специализации']
            for col, header in enumerate(headers):
                worksheet.write(row, col, header, formats['table_header'])

            worksheet.set_column('A:A', 25)
            worksheet.set_column('B:E', 18)
            worksheet.set_column('F:F', 22)

            row += 1
            for type_data in perf_data:
                worksheet.write(row, 0, type_data.get('request_type', 'unknown'), formats['cell_data'])
                worksheet.write(row, 1, type_data.get('count', 0), formats['cell_number'])
                avg_time = type_data['avg_time']
                worksheet.write(row, 2, avg_time, formats['cell_decimal'])
                worksheet.write(row, 3, type_data.get('successful', 0), formats['cell_number'])
                worksheet.write(row, 4, type_data.get('no_answer', 0), formats['cell_number'])
                worksheet.write(row, 5, type_data['off_topic'], formats['cell_number'])
                row += 1

        # Системные метрики
        row += 2
        worksheet.merge_range(row, 0, row, 5,
                            'Мониторинг системных ресурсов',
                            formats['section_header'])
        row += 1

        sys_metrics = self.report["system"]

        if sys_metrics:
            headers = ['Дата', 'CPU %', 'Память %', 'Диск %', 'Активных сессий', 'Ошибок']
            for col, header in enumerate(headers):
                worksheet.write(row, col, header, formats['table_header'])

            worksheet.set_column('A:A', 15)
            worksheet.set_column('B:D', 12)
            worksheet.set_column('E:F', 16)

            row += 1
            for metric in sys_metrics:
                worksheet.write(row, 0, str(metric.get('metric_date', '')), formats['cell_data'])
                worksheet.write(row, 1, metric.get('cpu_usage'), formats['cell_decimal'])
                worksheet.write(row, 2, metric.get('memory_usage'), formats['cell_decimal'])
                worksheet.write(row, 3, metric.get('disk_usage'), formats['cell_decimal'])
                worksheet.write(row, 4, metric.get('active_sessions'), formats['cell_number'])
                worksheet.write(row, 5, metric.get('error_count'), formats['cell_number'])
                row += 1

    def quality(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('🎯 Качество')

        # Заголовок
        worksheet.merge_range(0, 0, 0, 2,
                            f'МЕТРИКИ КАЧЕСТВА ЗА {days} ДНЕЙ',
                            formats['main_title'])
        worksheet.set_row(0, 30)

        quality = self.report["summary"]

        row = 2
        worksheet.merge_range(row, 0, row, 2,
                            'Общая статистика качества ответов',
                            formats['section_header'])
        row += 1

        if quality:
            # Общая таблица
            headers = ['Метрика', 'Значение', 'От всех запросов, %']
            for col, header in enumerate(headers):
                worksheet.write(row, col, header, formats['table_header'])

            worksheet.set_column('A:A', 35)
            worksheet.set_column('B:C', 18)

            row += 1

            total = quality["requests"]
            status = quality["status"]
            metrics_data = [
                ('📊 Всего запросов обработано', total),
                ('✅ Корректных ответов (с данными)', status["found"]),
                ('🔵 Вопросы вне специализации', status["off"]),
                ('⚠️ Без ответа (нет информации)', total - status["found"] - status["off"]),
            ]

            for metric_name, value in metrics_data:
                percent = value / total * 100 if total else 0
                worksheet.write(row, 0, metric_name, formats['metric_label'])
                worksheet.write(row, 1, value, formats['metric_value'])

                # Цветовое выделение процентов
                if 'Корректных' in metric_name:
                    pct_format = formats['good'] if percent >= 70 else formats['warning'] if percent >= 50 else formats['bad']
                else:
                    pct_format = formats['metric_percent']

                worksheet.write(row, 2, f'{percent:.0f}%' if total else None, pct_format)
                row += 1

            # Распределение по типам
            row += 2
            worksheet.merge_range(row, 0, row, 2,
                                'Распределение запросов по типам',
                                formats['section_header'])
            row += 1

            headers = ['Тип запроса', 'Количество', 'От всех запросов, %']
            for col, header in enumerate(headers):
                worksheet.write(row, col, header, formats['table_header'])

            row += 1

            types_data = [
                ('🔍 Поиск по коду', quality['code_search']),
                ('📝 Поиск по названию', quality['name_search']),
                ('💬 Общие вопросы', quality['general']),
            ]

            for type_name, count in types_data:
                worksheet.write(row, 0, type_name, formats['metric_label'])
                worksheet.write(row, 1, count, formats['metric_value'])
                pct = (count / total * 100) if total > 0 else 0
                worksheet.write(row, 2, f'{pct:.0f}%' if total else None, formats['metric_percent'])
                row += 1

            # Горизонтальные столбцы проще сравнивать, чем сектора круга.
            if total > 0:
                chart = workbook.add_chart({'type': 'bar'})
                chart.add_series({
                    'name': 'Распределение по типам',
                    'categories': f'=\'🎯 Качество\'!$A${row-2}:$A${row}',
                    'values': f'=\'🎯 Качество\'!$B${row-2}:$B${row}',
                    'fill': {'color': '#3B82F6'},
                    'border': {'none': True},
                    'data_labels': {'value': True}
                })
                chart.set_title({
                    'name': 'Распределение запросов по типам',
                    'name_font': {'size': 14, 'bold': True}
                })
                chart.set_x_axis({'name': 'Количество', 'min': 0})
                chart.set_y_axis({'reverse': True})
                chart.set_legend({'none': True})
                chart.set_size({'width': 600, 'height': 320})
                worksheet.insert_chart(row + 2, 0, chart)

    def details(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('📋 Детали')

        # Заголовок
        worksheet.merge_range(0, 0, 0, 5,
                            f'ДЕТАЛЬНЫЕ ДАННЫЕ ЗА {days} ДНЕЙ',
                            formats['main_title'])
        worksheet.set_row(0, 30)

        interactions = self.report["rows"]

        if not interactions:
            worksheet.write(2, 0, 'Нет данных за указанный период', formats['metric_label'])
            return

        row = 2
        worksheet.merge_range(row, 0, row, 5,
                            'История валидных запросов (общие вопросы, поиск по коду, поиск по названию)',
                            formats['section_header'])
        row += 1

        # Заголовки
        headers = [
            'Дата/Время', 'Пользователь', 'Тип взаимодействия',
            'Текст/Сообщение', 'Время обработки (сек)', 'Статус'
        ]

        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])

        # Настройка ширины колонок
        worksheet.set_column('A:A', 18)
        worksheet.set_column('B:B', 25)
        worksheet.set_column('C:C', 20)
        worksheet.set_column('D:D', 50)
        worksheet.set_column('E:E', 20)
        worksheet.set_column('F:F', 12)

        row += 1

        # Данные - только валидные запросы
        authors = {}
        for interaction in interactions:
            uid = interaction["user_id"]
            author = authors.setdefault(uid, len(authors) + 1) if uid is not None else None
            query = _PRIVATE.sub("[скрыто]", " ".join((interaction["query"] or "").split()))
            worksheet.write(row, 0, str(_date(interaction["timestamp"])), formats["datetime"])
            name = " ".join(_NAME_PRIVATE.sub("", interaction.get("user_name") or "").split())
            if name.isdecimal():
                name = ""
            fallback = f"Автор {author}" if author else "Неизвестный"
            worksheet.write_string(row, 1, name or fallback, formats["cell_data"])
            worksheet.write(row, 2, _KINDS.get(interaction["kind"], "Выбор из списка"), formats["cell_data"])
            worksheet.write_string(row, 3, query, formats["cell_data"])
            worksheet.write(row, 4, interaction["seconds"], formats["cell_decimal"])
            status = _STATUS.get(interaction["status"], "Выбрано из списка")
            worksheet.write(row, 5, status, formats["cell_data"])
            row += 1

    def instructions(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('📖 Инструкции')

        # Настройка колонок
        worksheet.set_column('A:A', 30)  # Метрика
        worksheet.set_column('B:B', 50)  # Что обозначает
        worksheet.set_column('C:C', 25)  # Норма
        worksheet.set_column('D:D', 80)  # Интерпретация

        row = 0

        # Главный заголовок
        worksheet.merge_range(row, 0, row, 3,
                            'ИНСТРУКЦИЯ ПО ИНТЕРПРЕТАЦИИ МЕТРИК',
                            formats['main_title'])
        worksheet.set_row(row, 30)
        row += 2

        # === КЛЮЧЕВЫЕ ПОКАЗАТЕЛИ ЭФФЕКТИВНОСТИ ===
        worksheet.merge_range(row, 0, row, 3,
                            '🎯 КЛЮЧЕВЫЕ ПОКАЗАТЕЛИ ЭФФЕКТИВНОСТИ',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        headers = ['Метрика', 'Что обозначает', 'Норма', 'Интерпретация']
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по KPI
        kpi_data = [
            ('Средний DAU', 'Среднее число уникальных пользователей в день',
             '5 - 15% от месячной активности пользователей',
             '🔴 < 5 — низкая вовлечённость\n🟢 5–15 — норма\n🟢 >15 — высокая интеграция'),

            ('Коэффициент точности ответов', 'Доля корректных ответов среди оцененных',
             '≥ 95%',
             '🔴 < 90% — проблемы с контентом\n🟢 ≥ 95% — высокий показатель понимания сути'),

            ('Процент положительных оценок', 'Доля положительных оценок в бинарной системе (да/нет)',
             '≥ 80%',
             '🔴 < 60% — низкая удовлетворенность\n🟡 60-80% — требует внимания\n🟢 ≥ 80% — высокая удовлетворенность'),
        ]

        for metric, meaning, norm, interpretation in kpi_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

        row += 1

        # === КЛИЕНТСКАЯ АКТИВНОСТЬ (RETENTION) ===
        worksheet.merge_range(row, 0, row, 3,
                            '👥 КЛИЕНТСКАЯ АКТИВНОСТЬ (RETENTION)',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по Retention
        retention_data = [
            ('Retention 1 день', 'Доля пользователей, вернувшихся на следующий день',
             '20–35%',
             '🔴 < 20% — ниже нормы\n🟡 От 20% до 35% — норма\n🟢 ≥ 35% — отлично'),

            ('Retention 7 дней', 'Доля пользователей, вернувшихся ровно через 7 дней',
             '10–20%',
             '🔴 < 10% — ниже нормы\n🟡 От 10% до 20% — норма\n🟢 ≥ 20% — отлично'),

            ('Retention 30 дней', 'Доля пользователей, вернувшихся ровно через 30 дней',
             '8–15%',
             '🔴 < 8% — ниже нормы\n🟡 От 8% до 15% — норма\n🟢 ≥ 15% — отлично'),
        ]

        for metric, meaning, norm, interpretation in retention_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

        row += 1

        # === ВРЕМЯ АКТИВНОСТИ ПОЛЬЗОВАТЕЛЕЙ ===
        worksheet.merge_range(row, 0, row, 3,
                            '⏱️ ВРЕМЯ АКТИВНОСТИ ПОЛЬЗОВАТЕЛЕЙ',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по времени активности
        activity_data = [
            ('Средняя длительность сессии', 'Среднее время, которое пользователь проводит в боте за одну сессию',
             '2–5 минут',
             '🔴 < 1 мин — пользователь не находит нужное\n🟢 2–5 мин — оптимально\n🔴 > 10 мин — возможны сложности с навигацией или поиском'),

            ('Всего сессий за период', 'Общее число сессий всех пользователей за отчётный период',
             'Не нормируется, но важна стабильность или рост',
             '📉 Резкое снижение — сигнал к анализу вовлечённости\n📈 Пик активности — повод изучить внешние триггеры (обучение, рассылка и др.)'),

            ('Суммарное время активности', 'Общее время всех пользователей в боте за период',
             'Не нормируется',
             'Используется для расчёта средних значений и оценки общей нагрузки на систему'),
        ]

        for metric, meaning, norm, interpretation in activity_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

        row += 1

        # === ОБЪЁМ ОБРАЩЕНИЙ ===
        worksheet.merge_range(row, 0, row, 3,
                            '📊 ОБЪЁМ ОБРАЩЕНИЙ',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по объему обращений
        volume_data = [
            ('Запросов за день / неделю / месяц', 'Интенсивность использования бота',
             'Не нормируется',
             '🟢 Низкий, но стабильный объём — типично для профессиональных инструментов\n🔴 Полное отсутствие активности в течение недели — требует проверки доступности и вовлечённости'),
        ]

        for metric, meaning, norm, interpretation in volume_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

        row += 1

        # === ПРОИЗВОДИТЕЛЬНОСТЬ СИСТЕМЫ ===
        worksheet.merge_range(row, 0, row, 3,
                            '⚡ ПРОИЗВОДИТЕЛЬНОСТЬ СИСТЕМЫ',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по производительности
        performance_data = [
            ('Ответы < 6 сек', 'Доля запросов, обработанных менее чем за 6 секунд',
             '≥ 95%',
             ''),

            ('Ответы > 10 сек', 'Доля запросов с длительной обработкой',
             '≤ 2%',
             ''),

            ('Среднее время ответа', 'Средняя скорость генерации ответа',
             '< 6 секунд',
             ''),

            ('Максимальное время', 'Самое долгое время обработки за период (включая аварийные случаи)',
             '< 30 секунд',
             '🔴 Превышение — признак неоптимального запроса или технической проблемы, требует анализа'),
        ]

        for metric, meaning, norm, interpretation in performance_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

        row += 1

        # === КАЧЕСТВО ОБСЛУЖИВАНИЯ ===
        worksheet.merge_range(row, 0, row, 3,
                            '🎯 КАЧЕСТВО ОБСЛУЖИВАНИЯ',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по качеству
        quality_data = [
            ('Корректных ответов (с данными)', 'Доля запросов с точной и полезной информацией',
             '≥ 95%',
             '🟢 Высокий уровень надёжности\n🔴 < 90% — база знаний требует расширения или коррекции'),

            ('Вопросы вне специализации', 'Вопросы не относящиеся к лабораторной диагностике (цены, лечение, диагнозы и т.д.)',
             'Не нормируется',
             '🔵 Бот корректно определил вопрос вне специализации и сообщил об этом пользователю.\nНЕ влияет на коэффициент точности, т.к. это корректная работа бота'),

            ('Без ответа (нет информации)', 'Доля запросов в рамках специализации, по которым не найдена информация в базе знаний',
             '≤ 5%',
             '🟢 ≤ 5% — допустимо для редких формулировок\n🔴 > 5% — указывает на пробелы в базе знаний'),
        ]

        for metric, meaning, norm, interpretation in quality_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

        row += 1

        # === ОЦЕНКИ ПОЛЬЗОВАТЕЛЕЙ (БИНАРНАЯ СИСТЕМА) ===
        worksheet.merge_range(row, 0, row, 3,
                            '👍👎 ОЦЕНКИ ПОЛЬЗОВАТЕЛЕЙ (БИНАРНАЯ СИСТЕМА)',
                            formats['section_header'])
        row += 1

        # Заголовки таблицы
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])
        row += 1

        # Данные по оценкам пользователей
        user_feedback_data = [
            ('Процент положительных оценок (Satisfaction Rate)',
             'Доля ответов "Да" из всех полученных оценок',
             '≥ 80%',
             '🔴 < 60% — низкая удовлетворенность, требуется анализ проблем\n🟡 60-80% — требует внимания и улучшений\n🟢 ≥ 80% — высокая удовлетворенность пользователей'),

            ('Процент отрицательных оценок (Dissatisfaction Rate)',
             'Доля ответов "Нет" из всех полученных оценок',
             '< 10%',
             '🟢 < 10% — отличный показатель качества\n🟡 10-20% — требует улучшений и анализа причин\n🔴 ≥ 20% — критический уровень недовольства, нужны срочные меры'),

            ('Общее количество оценок',
             'Суммарное количество оценок (Да + Нет + Отказы от оценки) за период',
             'Не нормируется',
             'Используется для оценки статистической значимости и вовлеченности пользователей'),

            ('Коэффициент отклика (Response Rate)',
             'Соотношение полученных оценок к общему количеству валидных взаимодействий (general/code_search/name_search)',
             '≥ 20%',
             '🔴 < 10% — низкая вовлеченность, пользователи не оставляют обратную связь\n🟡 10-20% — средняя вовлеченность, можно улучшить\n🟢 ≥ 20% — высокая вовлеченность, пользователи активно оценивают'),
        ]

        for metric, meaning, norm, interpretation in user_feedback_data:
            worksheet.write(row, 0, metric, formats['cell_data'])
            worksheet.write(row, 1, meaning, formats['cell_data'])
            worksheet.write(row, 2, norm, formats['cell_data'])
            worksheet.write(row, 3, interpretation, formats['cell_data'])
            row += 1

    def dau(self):
        workbook, formats, days = self.book, self.formats, self.days
        worksheet = workbook.add_worksheet('📊 DAU Отчет')

        # Заголовок
        worksheet.merge_range(0, 0, 0, 3,
                            f'ОТЧЕТ ПО АКТИВНЫМ ПОЛЬЗОВАТЕЛЯМ (DAU)',
                            formats['main_title'])
        worksheet.set_row(0, 30)

        row = 2

        # Заголовки таблицы
        headers = ['Дата', 'DAU', 'Всего запросов', 'Запросов на пользователя']
        for col, header in enumerate(headers):
            worksheet.write(row, col, header, formats['table_header'])

        worksheet.set_column('A:D', 22)

        # Данные
        dau_data = self.daily

        row += 1
        for data in dau_data:
            worksheet.write(row, 0, data["date"], formats['cell_data'])
            worksheet.write(row, 1, data.get('dau', 0), formats['cell_number'])
            worksheet.write(row, 2, data["requests"], formats['cell_number'])
            avg_req = _ratio(data["requests"], data["askers"])
            worksheet.write(row, 3, avg_req, formats['cell_decimal'])
            row += 1

        # Создаем график
        if len(dau_data) > 1:
            chart = workbook.add_chart({'type': 'line'})

            chart.add_series({
                'name': 'DAU',
                'categories': f'=\'📊 DAU Отчет\'!$A$4:$A${row}',
                'values': f'=\'📊 DAU Отчет\'!$B$4:$B${row}',
                'line': {'color': '#3B82F6', 'width': 3}
            })

            chart.set_title({
                'name': f'Динамика активных пользователей ({days} дней)',
                'name_font': {'size': 16, 'bold': True}
            })
            chart.set_x_axis({'name': 'Дата', 'name_font': {'size': 12}})
            chart.set_y_axis({'name': 'Количество пользователей', 'name_font': {'size': 12}})
            chart.set_size({'width': 800, 'height': 450})
            chart.set_legend({'position': 'bottom'})

            worksheet.insert_chart(row + 2, 0, chart)
