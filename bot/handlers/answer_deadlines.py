"""Read the catalogue for general questions that asked for a turnaround time."""
from dataclasses import dataclass
from functools import lru_cache
from html import unescape
from pathlib import Path
import re
from zipfile import BadZipFile


CATALOGUE = Path('data/processed/joined_data.xlsx')
CODE = re.compile(r'(?<!\w)[aа][nн]\s*\d+[a-zа-яё0-9-]*(?!\w)', re.I)
POLITE = re.compile(r'^(?:(?:подскажи(?:те)?|скаж(?:и|ите)) (?:пожалуйста )?|пожалуйста )')
HEAD = re.compile(r'^(?:(?:како\w* |каки\w* )?срок\w* (?:выполнен\w*|готовност\w*)|'
                  r'(?:сколько|за сколько|как долго)(?: (?:по времени|времени))? '
                  r'(?:дела\w*|готов\w*|выполня\w*|занима\w*)|когда будет готов\w*)\b')
TAIL = re.compile(r' (?:сколько (?:по времени )?(?:дела\w*|выполня\w*|готов\w*)|какой срок (?:выполнения|готовности))$')
LABEL = re.compile(r'^(?:(?:результат\w*|исследовани\w*|анализ\w*|тест\w*)(?: на)?(?: |$))+')
OUTSIDE = re.compile(r'\b(?:инз|мой|моего|моих|моей|моему|заказ\w*|статус|'
                     r'срок\w* (?:хранени\w*|действи\w*|доставк\w*|годност\w*))\b')
VARIANTS = {'cito': 'urgent', 'цито': 'urgent', 'срочный': 'urgent', 'срочно': 'urgent',
            'стандартный': 'standard', 'обычный': 'standard'}
TITLE_NOISE = {'анализ', 'тест', 'исследование', 'определение', 'титр', 'сертификат', 'на', 'к'}
NOT_EXECUTION = re.compile(r'натощак|голод|подготовк|хранени|до взятия|доставк|перевозк|отправк|забор|кормлени')
EXECUTION = re.compile(r'\b(?:срок\w*|выполн\w*|готов\w*|займет|занима\w*|дела\w*)\b')
DURATION = re.compile(r'\b(?:(?:\d+|один|одна|одни|два|две|двое|три|трое|четыре|пять|шесть|семь|'
                      r'восемь|девять|десять|несколько)\s*(?:(?:рабоч\w*|календарн\w*)\s+)?'
                      r'(?:сут\w*|час\w*|ч|дн\w*|день|недел\w*|минут\w*)|в тот же день|на следующий день|'
                      r'в день поступления|в течение (?:дня|суток)|через (?:день|сутки|неделю))\b')
STOP = re.compile(r'приостанов\w*|стоп\s*[-–—]?\s*лист|временно не (?:доступ\w*|выполня\w*)')


def clean(value):
    text = unescape(re.sub(r'<[^>]*>', ' ', str(value or ''))).casefold().replace('ё', 'е')
    return ' '.join(re.sub(r'[^\w-]+', ' ', text).split())


def code_key(code):
    return re.sub(r'^[AА][NН]', 'AN', re.sub(r'\s+', '', code).upper())


def one_edit(left, right):
    if len(left) == len(right):
        diff = [i for i, (a, b) in enumerate(zip(left, right)) if a != b]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and left[diff[0]:diff[1]+1] == right[diff[0]:diff[1]+1][::-1])
    short, long = sorted((left, right), key=len)
    if len(long) != len(short) + 1:
        return False
    i = next((i for i, (a, b) in enumerate(zip(short, long)) if a != b), len(short))
    return short[i:] == long[i+1:]


def target(question):
    phrase = POLITE.sub('', clean(question)).removesuffix(' пожалуйста')
    if OUTSIDE.search(phrase):
        return None
    if match := HEAD.match(phrase):
        return LABEL.sub('', phrase[match.end():].strip()) or None
    if match := TAIL.search(phrase):
        return LABEL.sub('', phrase[:match.start()].strip()) or None
    first, _, rest = phrase.partition(' ')
    if rest:
        for allowed in ('как', 'сколько', 'какой'):
            if one_edit(first, allowed) and (match := HEAD.match(repaired := f'{allowed} {rest}')):
                return LABEL.sub('', repaired[match.end():].strip()) or None
    return None


@lru_cache(maxsize=1)
def morphology():
    try:
        from pymorphy3 import MorphAnalyzer
    except ImportError:
        return None
    return MorphAnalyzer()


@lru_cache(maxsize=8192)
def lemma(word):
    if not re.fullmatch(r'[а-я]+', word) or morphology() is None:
        return word
    forms = [item for item in morphology().parse(word) if item.tag.POS in {'NOUN', 'ADJF'}]
    if known := [item for item in forms if item.is_known]:
        forms = known
    normalized = {item.normal_form.replace('ё', 'е') for item in forms}
    return next(iter(normalized)) if len(normalized) == 1 else word


def identity(label):
    words, variants = [], set()
    for token in clean(label).split():
        base = lemma(token)
        variant = VARIANTS.get(token) or VARIANTS.get(base)
        if variant:
            variants.add(variant)
        elif base not in TITLE_NOISE:
            words.append((token, base))
    return tuple(words), frozenset(variants)


def distance(requested, candidate, *, partial=False):
    words, variants = requested
    title, flags = candidate
    if not words or len(words) > len(title) or (len(words) != len(title) and not partial):
        return None
    if variants and variants != (flags or {'standard'}):
        return None
    remain, missing = list(title), []
    for word, base in words:
        i = next((i for i, (raw, form) in enumerate(remain) if word == raw or base == form), None)
        if i is None:
            missing.append((word, base))
        else:
            remain.pop(i)
    if not missing:
        return 0
    if not partial and len(missing) == len(remain) == 1:
        if any(min(len(a), len(b)) >= (7 if len(words) == 1 else 5) and a.isalpha() and b.isalpha()
               and one_edit(a, b) for a in missing[0] for b in remain[0]):
            return 1
    return None


def contains_deadline(answer):
    for fragment in re.split(r'[\r\n;]+|(?<=[.!?])\s+', answer):
        line = clean(fragment)
        for amount in DURATION.finditer(line):
            prefix = line[:amount.start()].strip()
            before = list(EXECUTION.finditer(prefix))
            if before and not NOT_EXECUTION.search(prefix[before[-1].end():]):
                if not NOT_EXECUTION.search(prefix) or re.search(r'срок\w* (?:выполн|готовност)|выполня\w*', prefix):
                    return True
            scope = re.sub(r'\bбез (?:учета )?доставк\w*', '', line)
            if (not prefix or CODE.fullmatch(prefix)) and not NOT_EXECUTION.search(scope):
                return True
    return False


@dataclass(frozen=True)
class Card:
    code: str
    title: str
    term: str
    state: str


class Deadlines:
    def __init__(self, cards):
        self.cards = cards
        self.identities = {code: identity(card.title) for code, card in cards.items()}

    def resolve(self, subject, answer, allowed):
        found = {code_key(code) for code in CODE.findall(subject)}
        if found:
            if len(found) != 1:
                return ()
            code = next(iter(found))
            extra = LABEL.sub('', CODE.sub('', subject).strip())
            if code in self.cards and (not extra or distance(identity(extra), self.identities[code], partial=True) == 0):
                return (self.cards[code],)
            return ()
        requested = identity(subject)
        hits = [(score, code) for code, label in self.identities.items()
                if (score := distance(requested, label)) is not None]
        if not hits:
            return ()
        closest = min(score for score, _ in hits)
        best = [code for score, code in hits if score == closest]
        if closest:
            # A spelling correction must be independently supported by the existing retrieval.
            cited = {code_key(code) for code in CODE.findall(clean(answer))}
            if len(best) != 1 or set(best) != cited or not cited <= {code_key(code) for code in allowed}:
                return ()
        if len(best) > 1:
            # Give both only for one exact assay with standard/urgent variants, never for unrelated matches.
            variants = {self.identities[code][1] for code in best}
            if len(best) != 2 or variants != {frozenset(), frozenset({'urgent'})}:
                return ()
            best.sort(key=lambda code: bool(self.identities[code][1]))
        return tuple(self.cards[code] for code in best)

    def answer(self, question, original='', context_codes=()):
        subject = target(question)
        if not subject or contains_deadline(original) or STOP.search(clean(original)):
            return None
        records = self.resolve(subject, original, context_codes)
        if not records or any(c.state not in {'suspended','removed'} and not c.term for c in records):
            return None
        lines = ['Сроки по карточкам каталога:']
        for card in records:
            if card.state in {'suspended', 'removed'}:
                lines.append(f'{card.code} — исследование в стоп-листе. Возможность выполнения уточните в лаборатории.')
            else:
                urgent = ' (CITO)' if 'urgent' in self.identities[card.code][1] else ''
                lines.append(f'{card.code}{urgent} — {card.term.rstrip(".")}.')
        return '\n'.join(lines)


@lru_cache(maxsize=3)
def read_catalogue(path, mtime, size):
    from openpyxl import load_workbook

    cards, duplicates = {}, set()
    with path.open('rb') as stream:
        book = load_workbook(stream, read_only=True, data_only=True)
        try:
            rows = iter(book.active.values)
            columns = {value: col for col, value in enumerate(next(rows))}
            if not {'test_code', 'test_name', 'term_of_execution', 'stoplist_status'} <= columns.keys():
                raise ValueError('Invalid catalogue columns')
            for row in rows:
                code = str(row[columns['test_code']] or '').strip().upper()
                if not CODE.fullmatch(code):
                    continue
                title = str(row[columns['test_name']] or '').strip()
                term = ' '.join(str(row[columns['term_of_execution']] or '').split())
                state = str(row[columns['stoplist_status']] or '').strip().lower()
                if code in cards:
                    duplicates.add(code)
                cards[code] = Card(code, title, term if clean(term) not in {'', '-', 'нет', 'не указано', 'nan'} else '', state)
        finally:
            book.close()
    for code in duplicates:
        cards.pop(code)
    return Deadlines(cards)


def answer_deadline(question, original='', context_codes=(), path=CATALOGUE):
    if not target(question):
        return None
    try:
        info = path.stat()
        return read_catalogue(path, info.st_mtime_ns, info.st_size).answer(question, original, context_codes)
    except (OSError, BadZipFile, ImportError, ValueError, KeyError, StopIteration):
        # A missing or invalid catalogue must never break the legacy answer path.
        return None
