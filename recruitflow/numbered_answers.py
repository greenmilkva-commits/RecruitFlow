"""Tolerant answer extraction with independent validation of each question."""
import re

from recruitflow.conversation_rules import valid_name, is_question
from recruitflow.service import ValidationError, clean

REQUIRED = {1,2,3,5,6,7}
QUESTIONS = {
    1: "Уточните пункт 1: как вас зовут?",
    2: "Уточните пункт 2: в каком городе/стране вы находитесь и какой у вас часовой пояс?",
    3: "Уточните пункт 3: какое у вас образование и специальность? Возраст можно не указывать.",
    4: "Уточните пункт 4: какое у вас хобби? Можно написать «пропустить».",
    5: "Уточните пункт 5: какой у вас опыт разработки ботов? Можно написать, что опыта пока нет.",
    6: "Уточните пункт 6: какая желаемая и минимальная ставка в час? Например, 1000 700. Валюта необязательна.",
    7: "Уточните пункт 7: есть ли примеры ваших работ? Если ссылок нет, напишите «нет ссылок».",
}
MARKER = re.compile(r'(?m)^[ \t]*(?:[-•]\s*)?(\d+)(?:\ufe0f?\u20e3|[.)\-:]|[ \t]+)[ \t]*')


def rates(text):
    text=clean(text,'Ставки',120)
    if re.search(r'(^|[/,:])\s*[-−]\s*\d',text):
        raise ValidationError(QUESTIONS[6])
    pattern=r'\d+(?:[ \u00a0]\d{3})*(?:[.,]\d{1,2})?'
    amounts=re.findall(pattern,text)
    # Two whitespace-separated amounts (1000 700) are not one grouped amount.
    if len(amounts)!=2:
        separate=re.findall(r'\d+(?:[.,]\d{1,2})?',text)
        if len(separate)==2 and all(float(x.replace(',','.'))>0 for x in separate):
            amounts=separate
    if len(amounts)!=2 or any(float(x.replace(' ','').replace('\u00a0','').replace(',','.'))<=0 for x in amounts):
        raise ValidationError(QUESTIONS[6])
    # Labels may explicitly reverse the usual desired/minimum order.
    minimum=re.search(r'миним\w*',text,re.I)
    desired=re.search(r'желаем\w*|хочу',text,re.I)
    if minimum and (not desired or minimum.start()<desired.start()):
        amounts.reverse()
    return dict(salary=text,desired_rate=amounts[0],minimum_rate=amounts[1])


def parse_point(number,text):
    if number==1:
        text=clean(text,'Имя',120)
        text=re.sub(r'^(?:меня зовут|имя)\s*[:—-]?\s*','',text,flags=re.I)
        if not valid_name(text) or is_question(text):
            raise ValidationError(QUESTIONS[1])
        return dict(name=text)
    if number==2:
        return dict(location=clean(text,'Местоположение',300))
    if number==3:
        education=clean(text,'Образование',500)
        age=''
        match=re.match(r'^(?:мне\s+|возраст\s*[:—-]?\s*)?(\d{1,3})\s*(?:(?:лет|год[а]?)\s*[,;.—-]*|[,;])\s*',education,re.I)
        if match:
            age=match[1]
            education=education[match.end():]
        return dict(age=age,education=clean(education,'Образование',500))
    if number==4:
        text=clean(text,'Хобби',500,False)
        return dict(hobby='' if text.casefold() in {'пропустить','не указывать','-'} else text)
    if number==5:
        return dict(experience=clean(text,'Опыт',2000))
    if number==6:
        return rates(text)
    if number==7:
        return dict(portfolio=clean(text,'Работы',1000))
    raise ValidationError('В анкете только семь пунктов')


def answer_parts(text, pending=None):
    """Return valid field groups and point-specific errors; never discard other groups."""
    text=clean(text,'Ответы',6000)
    markers=list(MARKER.finditer(text))
    raw={}
    errors={}
    # A bare clarification can be written freely, including numeric hourly rates.
    if pending and (not markers or (len(markers)==1 and '\n' not in text and
            (int(markers[0][1]) not in range(1,8) or
             (int(markers[0][1])!=pending and text[markers[0].end():].lstrip()[:1].isdigit())))):
        raw[pending]=text
    elif (pending is None
          and len([line for line in text.splitlines() if line.strip()]) in {6,7}
          and not MARKER.match(text)
          and sum(1 for marker in markers if 1 <= int(marker[1]) <= 7) < 2):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        raw = dict(zip(range(1,8) if len(lines)==7 else (1,2,3,5,6,7), lines))
    elif markers:
        for index,marker in enumerate(markers):
            number=int(marker[1])
            end=markers[index+1].start() if index+1<len(markers) else len(text)
            if number not in range(1,8):
                errors[number]='В анкете только семь пунктов'
            elif number in raw:
                errors[number]=QUESTIONS[number]
            else:
                raw[number]=text[marker.end():end].strip()
    else:
        lines=[line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) in {6,7}:
            raw=dict(zip(range(1,8) if len(lines)==7 else (1,2,3,5,6,7),lines))
        elif pending:
            raw[pending]=text
        else:
            raw[1]=text
    parsed={}
    for number,value in raw.items():
        if number in errors:
            continue
        try:
            parsed[number]=parse_point(number,value)
        except ValidationError:
            errors[number]=QUESTIONS[number]
    return parsed,errors


def parse_answers(text):
    """Compatibility API for a complete answer; dialogue uses incremental parts."""
    parts,errors=answer_parts(text)
    missing=REQUIRED-parts.keys()
    if errors or missing:
        raise ValidationError(next(iter(errors.values())) if errors else QUESTIONS[min(missing)])
    values={'hobby':''}
    for value in parts.values():
        values.update(value)
    return values
