"""Exact name and department routing using the bot's already opened local store."""
import asyncio
import logging
import re
import time


logger = logging.getLogger(__name__)
_PAGE_SIZE = 32
_RETRY_SECONDS = 60
_PROFILE = re.compile(r"\b(?:обс|профил[иьяей]+|комплекс[ыа]?|панел[иья]|скрининг|чек-ап|check-up)\b")
_ALIASES = {
    "биохимическое исследование": ("биохимия",),
    "гормональное исследование": ("гормоны",),
    "исследование гемостаза": ("гемостаз",),
    "пцр-диагностика": ("пцр",),
    "цитологическое исследование": ("цита",),
    "гистологическое исследование": ("гиста",),
}


def _key(value):
    if not isinstance(value, str):
        return ""
    return " ".join(value.casefold().replace("ё", "е").split()).rstrip(".!").strip()


def _read_names(store):
    # Metadata also contains large fields. Keep only the keys, one page at a time.
    names, departments, codes = set(), set(), set()
    offset = 0
    while True:
        rows = store.get(include=["metadatas"], limit=_PAGE_SIZE, offset=offset)["metadatas"]
        for row in rows:
            if row:
                title = _key(row.get("test_name"))
                code = row.get("test_code")
                if isinstance(code, str):
                    codes.add(code.strip().upper())
                names.add(title)
                if "(" in title:
                    short = _short_title(title)
                    if len(short) >= 4 and _words(short):
                        names.add(short)
                departments.add(_key(row.get("department")))
        if len(rows) < _PAGE_SIZE:
            break
        offset += len(rows)

    for label in tuple(departments):
        departments.update(_ALIASES.get(label, ()))
        # E.g. «цитологическое исследование» → «цитология». Only derive from
        # actual departments, never from arbitrary words in titles or user text.
        match = re.fullmatch(r"([а-я]+лог)ическое исследовани[ея](?: [а-я]+)*", label)
        if match:
            departments.add(match[1] + "ия")
    return names, departments, codes


# Do not turn "AN123 + a question" into one long alphanumeric code.
_CODE = re.compile(r"(?:[aа][nн]\s*\d+[a-zа-яё\d-]*|\d{1,4}[a-zа-яё-]*)\*?", re.I)
_CONTEXT = re.compile(
    r"\b(?:преаналитик\w*|центрифугир\w*|срок\w*|хранени\w*|"
    r"хранит\w*|транспортиров\w*|подготовк\w*|времени|"
    r"в\s+каку[юя]|можно\b|пример\s+результат\w*|нужен\s+ли|обязательн\w*|"
    r"как(?:ой|ая|ие|ую|ом|ово)?|сколько|зачем|когда|почему|для\s+чего|чем|где|что)\b", re.I
)
_GENERIC = set("анализ тест исследование исследования тесты анализы кровь крови моча мочи кал кала "
               "вирус вируса на для у в и общий по кошек собак кошки собаки кошка собака "
               "материал контейнер пробирка пробирки название метод результат serum "
               "соотношение сывороточный респираторный витамин чувствительность".split())


def _words(text):
    return set(re.findall(r"[a-zа-я0-9]+", text)) - _GENERIC


def _short_title(text):
    return " ".join(re.sub(r"\([^()]*\)", " ", text).split()).strip(" ,.-")


def extract_catalogue_code_query(text: str | None) -> str | None:
    """Accept a whole code query; never normalize prose or a long order ID."""
    if not text:
        return None
    # Some catalogue entries store several explicit codes in one comma-separated key.
    if ',' in text:
        parts = [part.strip() for part in text.split(',')]
        if all(re.fullmatch(r'[aа][nн]\s*\d+[a-zа-яё0-9-]*\*?', part, re.IGNORECASE)
               for part in parts):
            return ','.join(re.sub(r'^[AА][NН]', 'AN', re.sub(r'\s+', '', part).upper())
                            for part in parts)
    match = re.fullmatch(
        r'\s*(?:(?:покажи|показать|найди|найти|ищи|открой|открыть)\s+)?'
        r'(?:(?:карточк[ау]|описание)\s+)?'
        r'(?:(?:код|тест[а]?|анализ[а]?|исследование|исследования)\s*[:№]?\s*)?'
        r'(?P<code>(?:[aа][nн]\s*\d+[a-zа-яё0-9-]*|\d{1,4}[a-zа-яё-]*)\*?)'
        r'\s*[.!?]?\s*', text, re.IGNORECASE)
    if not match:
        return None
    code = re.sub(r'\s+', '', match.group('code')).upper()
    code = re.sub(r'^[AА][NН]', 'AN', code)
    return 'AN' + code if code[0].isdigit() else code


_MENTION = re.compile(r"(?<!\w)[aа][nн]\s*\d+[a-zа-яё\d-]*\*?(?!\w)", re.I)


def extract_mentioned_test_codes(text):
    """Only explicit AN tokens, never bare numbers such as volumes or order IDs."""
    codes = []
    for match in _MENTION.finditer(text):
        code = "AN" + match.group()[2:].lstrip().upper()
        if code not in codes:
            codes.append(code)
            if len(codes) == 5:
                break
    return codes


def question_documents(processor, text, top_k):
    """An explicit code is an exact constraint, not a similarity-search hint."""
    codes = extract_mentioned_test_codes(text)
    if not codes:
        return [doc for doc, score in processor.search_test(query=text, top_k=top_k) if score > 0.3]
    docs = []
    for code in codes:
        hits = processor.search_test(filter_dict={"test_code": code}, top_k=1)
        docs.extend(doc for doc, _ in hits if str(doc.metadata.get("test_code", "")).upper() == code)
    return docs


# These complete requests incorrectly match unrelated catalogue entries by similarity.
_NO_MATCH_QUERIES = frozenset({
    "смыв кишки на посев",
    "смыв отделяемого прямой кишки на посев",
    "смыв отделяемого прямой кишки на посев с подтитровкой к антибиотикам",
})


class CatalogueNames:
    @staticmethod
    def is_excluded(text):
        # A copied list separator at the end is not part of the request.
        return _key(text).rstrip(" .!?/") in _NO_MATCH_QUERIES

    @staticmethod
    def pure_code(text):
        return bool(_CODE.fullmatch(text.strip()))

    @staticmethod
    def has_context(text):
        return bool(_CONTEXT.search(text) or
                    re.fullmatch(r"(?:[aа][nн]\d+\w*|[А-ЯA-Z]{2,6})\s+пробирк[аиу]", text))

    def __init__(self):
        self._terms = []
        self._lock = asyncio.Lock()
        self._store = None
        self._retry_after = 0
        self._names = self._departments = self._codes = frozenset()

    async def match(self, text, store):
        key = _key(text)
        if (store is None or not key or key.startswith("/") or "?" in key or _PROFILE.search(key)
                or key in {"-", "нет", "нет данных", "не указано", "не указан", "nan", "none", "null"}):
            return None

        async with self._lock:
            if self._store is not store or (self._retry_after and time.monotonic() >= self._retry_after):
                try:
                    self._names, self._departments, self._codes = await asyncio.to_thread(_read_names, store)
                    self._terms = [_words(name) for name in self._names if name]
                    self._retry_after = 0
                except Exception as exc:
                    logger.warning("[CLASSIFIER] catalogue_unavailable error=%s", type(exc).__name__)
                    self._terms = []
                    self._names = self._departments = self._codes = frozenset()
                    self._retry_after = time.monotonic() + _RETRY_SECONDS
                self._store = store

            if key in self._departments:
                return "catalogue_department_name"
            # Keep the full input for search. A matched title followed by the
            # same list of constituents is still a name, not a timing question.
            if "(" in key and key.endswith(")") and not self.has_context(key):
                title, _, constituents = key.partition("(")
                head = title.split(",", 1)[0].strip()
                if len(head) >= 4 and head in self._names and any(
                    name.startswith(head + " (") and name.partition("(")[2] == constituents
                    for name in self._names
                ):
                    return "catalogue_test_name"
            if key in self._names:
                return "catalogue_test_name"
            return None

    async def resolve(self, text, classifier, store):
        # The model sees the original message, not automatic expansions.
        kind, confidence, info = await classifier.classify_with_certainty(text)
        confident = info.get("method") == "llm" and confidence > 0.85
        if store is not None and (not confident or kind == "code"):
            # Only join a split code if the entire input matches a real card.
            candidate = re.sub(r"^№?\s*[АA][НN]", "AN", text.strip().upper())
            candidate = "".join(candidate.split())
            if (candidate.startswith("AN") and self.pure_code(candidate)
                    and not self.pure_code(text) and not self.has_context(text)):
                await self.match(candidate, store)
                if candidate in self._codes:
                    return "code", 1.0, {"method": "catalogue_code", "catalogue_code": candidate}
        if _MENTION.search(text) and not self.pure_code(text):
            # Keep code commands intact. A code plus prose is a question, even
            # when the classifier confidently guessed a name, profile or code.
            remainder = " ".join(re.sub(r"[^\w\s]", " ", _MENTION.sub(" ", text)).lower().split())
            if remainder and not re.fullmatch(
                r"(?:(?:покажи|показать|найди|найти|ищи|открой|открыть)\s*)?"
                r"(?:(?:карточк[ау]|описание)\s*)?(?:код|теста?|анализа?|исследовани[ея])?", remainder
            ):
                if self.has_context(text) or "?" in text or len(remainder.split()) > 1:
                    return "general", 0.95, {"method": "question_about_code"}
                return "general", 0.8, {"method": "mixed_code"}
        if confident:
            if kind != "code" or self.pure_code(text):
                return kind, confidence, info
            # A sentence must never be passed to exact lookup as one code.
            if self.has_context(text) or "?" in text:
                return "general", 0.95, {"method": "question_about_code"}
            return kind, 0.8, {"method": "mixed_code"}

        if self.has_context(text) or text.rstrip().endswith("?"):
            return "general", 0.95, {"method": "question_context"}
        if _PROFILE.search(_key(text)):
            return "profile", 0.95, {"method": "profile_keyword"}
        method = await self.match(text, store)
        if method:
            return "name", 1.0, {"method": method}
        if info.get("method") == "llm":
            return kind, confidence, info
        if store is not None and self.fallback_name(text):
            return "name", 0.9, {"method": "catalogue_terms"}
        local = await classifier.classify_locally(text)
        if local[0] != "code" and local[1] > 0.85:
            return local
        return kind, confidence, info

    def fallback_name(self, text):
        """Use terms from one title only if the provider did not decide."""
        key = _key(text)
        if not key or "?" in key or "/" in key or self.has_context(key) or _PROFILE.search(key):
            return False
        for variant in (key, _short_title(key)):
            words = _words(variant)
            if (1 <= len(words) <= 4 and max(map(len, words)) >= 4
                    and any(words <= title for title in self._terms)):
                return True
        return False


catalogue_names = CatalogueNames()
