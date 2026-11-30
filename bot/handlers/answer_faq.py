"""Checked FAQ answers, used only as a fallback in the general-question flow."""
from functools import lru_cache
import html
import json
from pathlib import Path
import re


FILE = Path('data/faq_data.json')
TAG = re.compile(r'</?(?:b|i|em|strong|a|u|code)(?:\s[^>]*)?>',re.I)
AVAILABILITY = re.compile(r'\b(?:лаборатор\w*|каталог\w*|переч\w*|баз\w*|источник\w*)\b')
NEGATIVE = re.compile(
    r'\b(?:не (?:применя\w*|провод\w*|выполня\w*|использу\w*|представлен\w*|указан\w*|наш[её]л\w*|найден\w*'
    r'|удалось найти|могу подтвердить)|отсутству\w*|нет (?:данн\w*|описан\w*|сведени\w*|информаци\w*))\b'
)
DEFINITION = re.compile(
    r'\b(?:это|основан\w*|заключается|представляет собой|с помощью|выявля\w*|обнаружива\w*|'
    r'измеря\w*|реагиру\w*|определя\w*|сравнива\w*|позволяет)\b'
)
FOLLOW_UP = re.compile(r'^(?:суть (?:метода|анализа)|в основе лежит|принцип (?:метода|анализа)|'
                       r'при этом методе|при таком исследовании)\b')
ANCILLARY = re.compile(r'^(?:для уточнения|за уточнением|рекомендую обратиться|обратитесь|поэтому обратитесь)\b')
METHODS = (
    re.compile(r'^(?:объясни(?:те)?|расскажи(?:те)?(?: про)?) (?:метод )?'),
    re.compile(r'^(?:в чем заключается (?:метод )?|чт[ое] (?:такое|(?:это )?за) |в чем суть |как работает |что означает )'
               r'(?:(?:метод|анализ|тест) )?'),
)


def normalize(value):
    text = html.unescape(TAG.sub(' ',value)).casefold().replace('ё','е')
    text = re.sub(r'[^\w+.-]+', ' ', text).strip(' .')
    text = re.sub(r'\b(?:maldi|малди)[ -]?(?:tof|тоф)\b','maldi-tof',text)
    return re.sub(r'\b(?:cross|кросс)[ -]?match\b|\bкросс[ -]?матч\b','кросс-матч',text)


def subject(value):
    phrase=normalize(value)
    phrase=re.sub(r'^(?:(?:подскажи(?:те)?|скаж(?:и|ите)) (?:пожалуйста )?|пожалуйста )','',phrase)
    phrase=re.sub(r' пожалуйста$','',phrase)
    for pattern in METHODS:
        if pattern.match(phrase):
            return pattern.sub('',phrase,count=1)
    return None


@lru_cache(maxsize=1)
def morphology():
    import pymorphy3
    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=2048)
def lemma(word):
    if re.fullmatch(r'[а-я]+', word):
        try:
            word = morphology().parse(word)[0].normal_form.replace('ё','е')
        except (ImportError, OSError, IndexError):
            pass
    if word in {'фекалии','фекалий','фекалия','фекалиями','кала'}:
        return 'кал'
    return word


def terms(text):
    return {lemma(word) for word in re.findall(r'[\w]+(?:-[\w]+)*',normalize(text))}


def method_missing(name,response):
    wanted=terms(name)
    if not wanted or not AVAILABILITY.search(normalize(response)):
        return False
    missing=False
    for raw in re.split(r'(?<=[.!?])\s+|[;\n]+|\b(?:однако|но|зато)\b',response,flags=re.I):
        line=normalize(raw)
        if not line:
            continue
        if FOLLOW_UP.search(line):
            return False
        if not wanted <= terms(line):
            continue
        if NEGATIVE.search(line):
            missing=True
        elif DEFINITION.search(line):
            return False
    return missing


def only_no_data(reply):
    pieces=[normalize(s) for s in re.split(r'(?<=[.!?])\s+|[\n]+',reply) if normalize(s)]
    return bool(pieces and AVAILABILITY.search(pieces[0]) and NEGATIVE.search(pieces[0])
                and not DEFINITION.search(pieces[0]) and all(ANCILLARY.match(p) for p in pieces[1:]))


@lru_cache(maxsize=4)
def read_index(path, stamp, size):
    with path.open(encoding='utf-8-sig') as stream:
        data=json.load(stream)['verified_dialogue']
    exact, methods = {}, {}
    for row in data:
        q,a,aliases=row['question'],row['answer'],row['aliases']
        record=(q,a)
        for phrasing in (q,*aliases):
            key=normalize(phrasing)
            exact.setdefault(key,set()).add(record)
            if topic:=subject(phrasing):
                methods.setdefault(topic,set()).add(record)
    return exact,methods


def faq_reply(question, primary=None, *, path=FILE):
    try:
        path=Path(path)
        stat=path.stat()
        exact,methods=read_index(path.resolve(),stat.st_mtime_ns,stat.st_size)
        topic=subject(question)
        matches=exact.get(normalize(question),set()) | methods.get(topic,set())
        if len(matches)!=1:
            return None
        canonical,reply=next(iter(matches))
        if not primary:
            return reply
        if topic and (canonical_topic:=subject(canonical)):
            return reply if method_missing(canonical_topic,primary) or only_no_data(primary) else None
        return reply if only_no_data(primary) else None
    except (OSError, ValueError, KeyError, TypeError):
        # Missing/old FAQ file must never break the normal answer route.
        return None
