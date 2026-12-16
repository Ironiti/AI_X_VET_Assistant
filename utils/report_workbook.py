"""Представление готового среза метрик. Здесь нет обращений к базе данных."""

import io
import re
from datetime import datetime, timedelta, timezone

import xlsxwriter


_KINDS = {"general": "Общий вопрос", "name_search": "Поиск по названию",
          "code_search": "Поиск по коду"}
_STATUS = {"found": "Данные найдены", "empty": "Нет данных", "off": "Вне специализации",
           "error": "Ошибка", "similar": "Похожие варианты", "unknown": "Статус неизвестен"}
_MSK = timezone(timedelta(hours=3))
_PRIVATE = re.compile(
    r"(?i)(?:\w+://|www\.|(?:t\.me|vk\.com|max\.ru)/)\S+"
    r"|(?<!\S)[^\s@]*@[^\s@]+"
    r"|\b(?:user[_ ]?id|telegram[_ ]?id|id|ид|код клиента)\s*[:=№#-]?\s*[\w-]+"
    r"|\+?\d(?:[ \t().\-/]*\d){6,}"
)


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
            view.clients(dau_only=True)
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


class _Report:
    def __init__(self, book, report):
        self.book = book
        self.report = report
        self.summary_data = report["summary"]
        self.features = report["feature_usage"]
        self.period = (f'{report["start"]:%d.%m.%Y %H:%M} — '
                       f'{report["end"]:%d.%m.%Y %H:%M} МСК (конец не включён)')

        def fmt(**kwargs):
            return book.add_format({"font_name": "Helvetica Neue", "font_size": 10,
                                    "font_color": "#183347", "valign": "vcenter", **kwargs})

        self.title = fmt(bold=True, font_size=14, bottom=1, bottom_color="#91BDBD")
        self.note = fmt(italic=True, font_color="#436574")
        self.header = fmt(bold=True, text_wrap=True, align="center", bg_color="#F2F2F2")
        self.section = fmt(bold=True, bg_color="#D9EEEF")
        self.marker = fmt(font_color="#BAD1D6")
        self.text = fmt()
        self.wrap = fmt(text_wrap=True)
        self.count = fmt(num_format="#,##0")
        self.decimal = fmt(num_format="#,##0.00")
        self.percent = fmt(num_format="0.0%")
        self.day = fmt(num_format="dd/mm/yyyy")
        self.month = fmt(num_format="mm/yyyy")
        self.timestamp = fmt(num_format="dd/mm/yyyy hh:mm:ss")

    def sheet(self, name, title, widths):
        ws = self.book.add_worksheet(name)
        ws.hide_gridlines(2)
        ws.set_landscape()
        ws.set_margins(0.25, 0.25, 0.25, 0.25)
        ws.fit_to_pages(1, 0)
        ws.set_column(0, 0, 2)
        ws.set_default_row(14)
        ws.set_row(1, 23)
        for col, width in enumerate(widths, 1):
            ws.set_column(col, col, width)
            ws.write_blank(1, col, None, self.title)
        ws.write_string(1, 1, title, self.title)
        ws.write_string(2, 1, name, self.note)
        ws.write_string(2, 2, self.period, self.note)
        return ws

    def band(self, ws, row, label, width):
        ws.set_row(row, 18)
        ws.write_string(row, 0, "x", self.marker)
        ws.write_string(row, 1, label, self.section)
        for col in range(2, width + 1):
            ws.write_blank(row, col, None, self.section)

    def headings(self, ws, row, labels, height=32):
        ws.set_row(row, height)
        ws.write_row(row, 1, labels, self.header)

    def line(self, ws, row, values, formats):
        for col, (value, fmt) in enumerate(zip(values, formats), 1):
            # Даже при strings_to_formulas=False ExcelWriter распознаёт «{=…}».
            if isinstance(value, str):
                ws.write_string(row, col, value, fmt)
            else:
                ws.write(row, col, value, fmt)

    def chart(self, ws, row, title, first, size, column, *, bars=False):
        if not size:
            return
        chart = self.book.add_chart({"type": "bar" if bars else "line"})
        last = first + size - 1
        series = {
            "name": title,
            "categories": [ws.name, first, 1, last, 1],
            "values": [ws.name, first, column, last, column],
        }
        if bars:
            series["fill"] = {"color": "#167982"}
            chart.set_x_axis({"min": 0, "major_gridlines": {"visible": False}})
            chart.set_y_axis({"reverse": True})
        else:
            series["line"] = {"color": "#167982", "width": 2}
            if size < 60:
                series["marker"] = {"type": "circle", "size": 4}
            chart.set_x_axis({"date_axis": True, "num_format": "dd/mm/yy",
                              "major_gridlines": {"visible": False}})
            chart.set_y_axis({"min": 0, "major_gridlines": {"visible": True,
                             "line": {"color": "#F2F2F2"}}})
        chart.add_series(series)
        chart.set_title({"name": title, "name_font": {"size": 11}})
        chart.set_legend({"none": True})
        chart.set_size({"width": 780, "height": 270})
        ws.insert_chart(row, 1, chart)

    def summary(self):
        ws = self.sheet("📊 Сводная панель", "Активность и результаты работы бота", [40, 17, 74])
        s = self.summary_data
        timing = s["timing"]
        base = s["requests"] - s["status"]["off"]
        daily = self.report["daily"]
        self.headings(ws, 4, ["Показатель", "Значение", "Как читать показатель"], 18)
        rows = [
            ("Запросы", s["requests"], self.count, "Общие вопросы и поиск по названию или коду."),
            ("Данные найдены", s["status"]["found"], self.count, "Наличие данных не подтверждает их правильность."),
            ("Доля запросов с ответом", _ratio(s["status"]["found"], base), self.percent,
             "Из всех запросов, кроме вопросов вне специализации."),
            ("Авторы запросов", s["askers"], self.count, "Разные пользователи, отправившие запрос за период."),
            ("Активные за период", s["active"], self.count, "Каждый пользователь учтён один раз."),
            ("Средний DAU", s["dau"], self.decimal, "Включает дни без активности."),
            ("MAU на конец периода", s["mau"], self.count, "Активные за последние 30 календарных дат."),
            ("Действия", s["actions"], self.count, "Все учтённые действия, а не только запросы."),
            ("Выбор из списка", s["select"], self.count, "Не считается новым запросом."),
            ("Переходы по ссылкам", s["links"], self.count, "Показаны отдельно от запросов."),
            ("Запросы с восстановленным автором", s["restored"], self.count, "Уже входят в число запросов."),
            ("Записи без установленного автора", s["unresolved"], self.count, "Не входят в итоги и детализацию."),
            ("Запросы за последнюю дату", daily[-1]["requests"] if daily else None, self.count,
             "Последний день может быть неполным."),
            ("Запросы за последние 7 дат", sum(d["requests"] for d in daily[-7:]), self.count,
             "Только даты в пределах отчёта."),
            ("Завершённые сессии", s["sessions"], self.count, ""),
            ("Активность, мин", s["session_minutes"], self.decimal, "Сумма длительностей сессий."),
            ("Средняя сессия, мин", _ratio(s["session_minutes"], s["sessions"]), self.decimal, ""),
            ("Сессии без корректного завершения", s["invalid_sessions"], self.count, ""),
            *[(f"Возврат D{lag} на последнюю дату", _ratio(back, base_count), self.percent,
               f"Вернулись {back} из {base_count} активных за {lag} дн. до этой даты.")
              for lag, (back, base_count) in (daily[-1]["retention"].items() if daily else ())],
            ("Среднее время ответа, с", timing["avg"], self.decimal, "Только запросы с замером."),
            ("Минимум, с", timing["min"], self.decimal, ""),
            ("Максимум, с", timing["max"], self.decimal, ""),
        ]
        for row, (label, value, fmt, note) in enumerate(rows, 5):
            self.line(ws, row, [label, value, note], [self.text, fmt, self.note])

        row = 6 + len(rows)
        self.headings(ws, row, ["Время ответа", "Запросы", "Доля среди запросов с замером"], 18)
        for label, amount in zip(("До 3 с включительно", "Свыше 3 до 6 с", "Свыше 6 до 10 с",
                                  "Свыше 10 с"), timing["buckets"]):
            row += 1
            self.line(ws, row, [label, amount, _ratio(amount, timing["measured"])],
                      [self.text, self.count, self.percent])
        self.headings(ws, row + 2, ["Наличие замера", "Запросы", "Доля от всех запросов"], 18)
        for offset, (label, key) in enumerate((("Замер есть", "measured"), ("Без замера", "missing")), 3):
            self.line(ws, row + offset, [label, timing[key], _ratio(timing[key], s["requests"])],
                      [self.text, self.count, self.percent])

    def clients(self, *, dau_only=False):
        headers = ["Дата", "DAU", "MAU", "Действия", "Запросы", "Авторы запросов", "Запросов на автора",
                   "Общие вопросы", "По названию", "По коду", "Выбор из списка", "Переходы по ссылкам",
                   "Автор восстановлен", "Сессии", "Минуты сессий", "Сессии без корректного завершения"]
        for n in (1, 7, 30):
            headers.extend([f"База D{n}", f"Вернулись D{n}", f"Доля D{n}"])
        ws = self.sheet("📊 DAU Отчет" if dau_only else "👥 Клиенты", "Активность по дням",
                        [29, 13, 13, 15, 15, 17, 18] + [17] * (len(headers) - 7))
        self.headings(ws, 4, headers, 36)
        ws.freeze_panes(5, 2)
        ws.repeat_rows(0, 4)
        daily = self.report["daily"]
        formats = ([self.day] + [self.count] * 5 + [self.decimal] + [self.count] * 7
                   + [self.decimal, self.count] + [self.count, self.count, self.percent] * 3)
        for row, d in enumerate(daily, 5):
            values = [_date(d["date"]), d["dau"], d["mau"], d["actions"], d["requests"], d["askers"],
                      _ratio(d["requests"], d["askers"]), d["general"], d["name_search"], d["code_search"],
                      d["select"], d["links"], d["restored"], d["sessions"], d["session_minutes"],
                      d["invalid_sessions"]]
            for n in (1, 7, 30):
                back, base = d["retention"][n]
                values.extend([base, back, _ratio(back, base)])
            self.line(ws, row, values, formats)
        row = 6 + len(daily)
        if daily:
            self.chart(ws, row, "Активные пользователи по дням (DAU)", 5, len(daily), 2)
            row += 16
        if dau_only:
            return

        self.band(ws, row, "Использование функций по месяцам", len(self.features) + 2)
        row = self.usage_table(ws, row + 1, monthly=True) + 1
        self.headings(ws, row, ["Функция меню", "Нажатия", "Пользователи", "Доля нажатий"])
        first = row + 1
        ranking = sorted(self.features, key=lambda item: -item["clicks"])
        total = sum(f["clicks"] for f in ranking)
        for row, f in enumerate(ranking, first):
            self.line(ws, row, [f["feature"], f["clicks"], f["unique_users"], _ratio(f["clicks"], total)],
                      [self.wrap, self.count, self.count, self.percent])
            ws.set_row(row, 30)
        self.chart(ws, row + 2, "Популярность функций за весь период", first, len(ranking), 2, bars=True)

    def usage_table(self, ws, row, *, monthly=False):
        data = self.report["monthly_usage" if monthly else "daily_usage"]
        labels = ["Месяц" if monthly else "Дата", *(f["feature"] for f in self.features), "Всего"]
        if not monthly:
            labels.append("Примечание")
        self.headings(ws, row, labels, 56)
        first = row + 1
        for row, item in enumerate(data, first):
            stamp = _date(item["date"] + ("-01" if monthly else ""))
            ws.write_datetime(row, 1, stamp, self.month if monthly else self.day)
            values = [item.get(f["key"], 0) for f in self.features]
            ws.write_row(row, 2, [*values, item["total_clicks"]], self.count)
        if not monthly and data:
            ws.autofilter(first - 1, 1, row, len(labels))
            self.chart(ws, row + 2, "Все нажатия по дням", first, len(data), len(labels) - 1)
        return row + 1

    def menu(self):
        ws = self.sheet("📌 Функции меню", "Нажатия на кнопки главного меню",
                        [17] + [22] * len(self.features) + [15, 30])
        ws.freeze_panes(5, 2)
        ws.repeat_rows(0, 4)
        self.usage_table(ws, 4)

    def technical(self, *, show_clicks):
        widths = [26, 18, 18, 18, 18, 18, 18]
        if show_clicks:
            widths.extend([22] * max(0, len(self.features) + 3 - len(widths)))
        ws = self.sheet("⚙️ Технические", "Скорость ответа и работа системы", widths)
        self.headings(ws, 4, ["Тип запроса", "Запросы", "С замером", "Среднее, с",
                              "Данные найдены", "Нет данных", "Ошибки"])
        for row, (kind, name) in enumerate(_KINDS.items(), 5):
            events = [entry for entry in self.report["rows"] if entry["kind"] == kind]
            times = [entry["seconds"] for entry in events if entry["seconds"] is not None]
            counts = [sum(e["status"] == status for e in events) for status in ("found", "empty", "error")]
            self.line(ws, row, [name, len(events), len(times), _ratio(sum(times), len(times)), *counts],
                      [self.text, self.count, self.count, self.decimal, self.count, self.count, self.count])

        self.band(ws, 9, "Мониторинг системных ресурсов", 6)
        self.headings(ws, 10, ["Дата замера", "Процессор", "Память", "Диск", "Активные сессии", "Ошибки"])
        system = self.report["system"]
        if not system:
            ws.write_string(11, 1, "Нет замеров за период", self.note)
        for row, snapshot in enumerate(system, 11):
            usage = [snapshot[key] / 100 if snapshot[key] is not None else None
                     for key in ("cpu_usage", "memory_usage", "disk_usage")]
            self.line(ws, row, [_date(snapshot["metric_date"]), *usage,
                                snapshot["active_sessions"], snapshot["error_count"]],
                      [self.day if len(str(snapshot["metric_date"])) == 10 else self.timestamp,
                       self.percent, self.percent, self.percent, self.count, self.count])
        if show_clicks:
            row = 12 + max(1, len(system))
            self.band(ws, row, "Использование функций главного меню", len(self.features) + 3)
            self.usage_table(ws, row + 1)

    def quality(self):
        ws = self.sheet("🎯 Качество", "Результаты запросов и оценки пользователей", [39, 20, 52])
        s = self.summary_data
        for start, label, names, data in ((4, "Статус", _STATUS, s["status"]), (12, "Тип запроса", _KINDS, s)):
            self.headings(ws, start, [label, "Запросы", "Доля от всех запросов"], 19)
            for row, (key, name) in enumerate(names.items(), start + 1):
                self.line(ws, row, [name, data[key], _ratio(data[key], s["requests"])],
                          [self.text, self.count, self.percent])
        self.headings(ws, 17, ["Оценки", "Значение", "Как рассчитана доля"], 19)
        ratings = s["ratings"]
        total = ratings["positive"] + ratings["negative"]
        values = (
            ("Положительные", ratings["positive"], self.count, ""),
            ("Отрицательные", ratings["negative"], self.count, ""),
            ("Всего оценок", total, self.count, ""),
            ("Доля положительных", _ratio(ratings["positive"], total), self.percent,
             "Среди положительных и отрицательных оценок."),
            ("Предложено оценить ответ", ratings["prompts"], self.count, ""),
            ("Предложений с оценкой", ratings["answered"], self.count, ""),
            ("Доля ответивших на оценку", _ratio(ratings["answered"], ratings["prompts"]),
             self.percent, "Среди показанных предложений оценить ответ."),
        )
        for row, (label, value, fmt, note) in enumerate(values, 18):
            self.line(ws, row, [label, value, note], [self.text, fmt, self.note])
        self.chart(ws, 26, "Распределение запросов по типам", 13, len(_KINDS), 2, bars=True)

    def details(self):
        ws = self.sheet("📋 Детали", "Запросы и выбор из списка", [25, 19, 24, 64, 15, 25, 19])
        self.headings(ws, 4, ["Дата и время", "Автор", "Тип", "Текст", "Время, с", "Результат",
                              "Автор восстановлен"])
        ws.freeze_panes(5, 2)
        ws.repeat_rows(0, 4)
        entries = self.report["rows"]
        if not entries:
            ws.write_string(5, 1, "Нет записей за период", self.note)
            return
        authors = {}
        for row, item in enumerate(entries, 5):
            uid = item["user_id"]
            author = authors.setdefault(uid, len(authors) + 1) if uid is not None else None
            query = _PRIVATE.sub("[скрыто]", " ".join((item["query"] or "").split()))
            ws.set_row(row, min(400, 16 * (len(query) // 52 + 1)))
            self.line(ws, row, [
                _date(item["timestamp"]), f"Автор {author}" if author else "Неизвестен",
                _KINDS.get(item["kind"], "Выбор из списка"), query,
                item["seconds"], _STATUS.get(item["status"], "Выбрано из списка"),
                "Да" if item["restored"] else "Нет",
            ], [self.timestamp, self.text, self.text, self.wrap, self.decimal, self.text, self.text])
        ws.autofilter(4, 1, 4 + len(entries), 7)

    def instructions(self):
        ws = self.sheet("📖 Инструкции", "Как читать отчёт", [34, 96])
        self.headings(ws, 4, ["Показатель", "Что входит в расчёт"], 18)
        items = (
            ("Период", "От начала первой даты до времени среза по Москве. Администраторы исключены. "
             "Данные за последний день могут быть неполными."),
            ("Запросы", "Общие вопросы и поиск по коду или названию. Выбор из списка и переходы по ссылкам "
             "учитываются отдельно."),
            ("Восстановленный автор", "Автора запроса удалось определить по связанным событиям. "
             "Записи без установленного автора в число запросов и в детализацию не входят."),
            ("Данные найдены", "Бот нашёл данные для ответа. Этот статус не означает, что ответ правильный. "
             "Похожие варианты не считаются найденными данными."),
            ("Доля запросов с ответом", "Запросы с найденными данными делим на все запросы, кроме вопросов "
             "вне специализации. В таблице статусов доли считаются от всех запросов."),
            ("DAU и MAU", "Число разных активных пользователей за день и за 30 дней по эту дату включительно. "
             "Активность не всегда связана с отправкой запроса."),
            ("Запросов на автора", "Число запросов за день делим на число разных авторов этих запросов."),
            ("Возврат D1, D7 и D30", "Из пользователей, активных 1, 7 или 30 дней назад, считаем тех, "
             "кто был активен и в указанную дату. База может выходить за начало периода."),
            ("Сессии", "Средняя длительность учитывает только завершённые сессии. Незавершённые сессии "
             "и записи с неверным временем учитываются отдельно."),
            ("Время ответа", "В интервалы и среднее входят только положительные замеры по запросам. "
             "Если замера нет, это не означает, что ответ был мгновенным."),
            ("Оценки", "Учитывается последняя оценка сообщения за период. Для отклика учитываем оценки "
             "после предложения оценить ответ. Отказ не считается отрицательной оценкой."),
            ("Функции меню", "На листе «Клиенты» показаны нажатия за выбранный период. Первый и последний "
             "месяцы могут быть неполными."),
            ("Мониторинг", "Активные сессии и ошибки отражают состояние системы на момент замера. "
             "Это не итог за период."),
            ("Детали", "Номера авторов действуют только в этом файле. Текст может содержать личные сведения "
             "даже после маскировки контактов."),
            ("Пустое значение", "Нет замера или базы для расчёта. Ноль означает, что наблюдений не было "
             "при наличии базы."),
        )
        for row, item in enumerate(items, 5):
            ws.set_row(row, 40)
            self.line(ws, row, item, [self.wrap, self.wrap])
