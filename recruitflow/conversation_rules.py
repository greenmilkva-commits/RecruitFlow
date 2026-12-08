"""Conservative exact intents, vacancy matching and salary validation."""
import re


def normalize(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s/]", " ", text.casefold().replace("ё", "е"))).strip()


AGREE = {"да", "да конечно", "да согласен", "да согласна", "давайте", "конечно", "согласен", "согласна",
         "я согласен", "я согласна", "хорошо", "можно", "да удобно", "удобно", "согласен на обработку данных",
         "согласна на обработку данных"}
CONFIRM = AGREE | {"подтверждаю", "все верно", "да все верно", "все правильно", "верно", "можно отправлять",
                   "отправляйте", "подтверждаю анкету", "да подтверждаю"}
REFUSE = {"/stop", "стоп", "отмена", "нет", "не хочу", "не сейчас", "передумал", "передумала", "не интересно",
          "неинтересно", "не согласен", "не согласна", "я не согласен", "я не согласна", "прекратите общение",
          "не пишите мне", "не пишите", "хватит", "остановитесь", "прекратите", "не надо", "нет спасибо", "нет не хочу"}
HUMAN = {"рекрутер", "человек", "живой рекрутер", "хочу связаться с рекрутером", "свяжите с рекрутером",
         "позовите человека", "хочу поговорить с человеком", "позовите рекрутера", "можно человека",
         "можно поговорить с рекрутером", "хочу человека"}
RESTART = {"/anketa", "начать заново", "хочу начать заново", "давайте начнем заново", "начать анкету"}
REPEAT = {"повторите", "повторите вопрос", "повтори вопрос", "еще раз", "/repeat", "не понял", "не поняла"}
EDIT = {"исправить", "хочу исправить", "изменить", "хочу изменить", "исправить анкету", "есть ошибка"}
UNCLEAR = {"не уверен", "не уверена", "не знаю", "может быть", "наверное", "подумаю", "возможно"}
FIELDS = {"имя":"name", "фамилию":"name", "вакансию":"vacancy", "вакансия":"vacancy",
          "опыт":"experience", "опыт работы":"experience", "доход":"salary", "зарплату":"salary",
          "зарплата":"salary", "ожидания":"salary", "ожидания по доходу":"salary"}


def edit_field(text):
    value=normalize(text)
    for prefix in ("исправить ", "изменить ", "исправьте ", "хочу исправить ", "хочу изменить "):
        if value.startswith(prefix):
            return FIELDS.get(value[len(prefix):])
    return None


def vacancy_match(text, choices):
    value=normalize(text)
    if value in choices:
        return value
    exact=[key for key,title in choices.items() if normalize(title)==value]
    if len(exact)==1:
        return exact[0]
    partial=[key for key,title in choices.items() if len(value)>=3 and value in normalize(title)]
    return partial[0] if len(partial)==1 else None


def valid_name(text):
    return (normalize(text) not in AGREE and 0<len(text)<=120 and any(c.isalpha() for c in text)
            and all(c.isalpha() or c in " -'’" for c in text))


def is_question(text):
    return text.endswith('?') or bool(re.match(
        r'^(?:а )?(?:какая|какие|какой|какое|сколько|где|когда|почему|можно ли|что за|расскажите о)(?:\s|$)',
        normalize(text)))


def valid_salary(text):
    if not 0<len(text)<=120:
        return False
    number=r"(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,9})(?:[.,]\d{1,2})?"
    unit=r"(?:\s*(?:тысяч(?:и)?|тыс\.?|[кk]))?"
    amount=number+unit
    currency=r"(?:\s*(?:рублей|рубля|руб\.?|рубли|₽|долларов|usd|eur|евро|[$€]))?"
    pattern=rf"(?:от\s+|до\s+)?{amount}(?:\s*(?:[-–—]|до)\s*{amount})?{currency}(?:\s+(?:в месяц|в год|на руки|gross|net))?"
    return bool(re.fullmatch(pattern,text.casefold()) and any(c in "123456789" for c in text))


def readiness_intent(text):
    value = normalize(text)

    if value in REFUSE:
        return "refuse"

    if "?" in text or re.match(
        r"^(?:а )?(?:как|почему|зачем|когда|где|что)\b", value
    ):
        return "unknown"

    if re.search(
        r"\b(?:не готов[аы]?|не соглас(?:ен|на|ны)|"
        r"не хочу|отказываюсь|не пишите|не сейчас|"
        r"прекратите общение)\b", value
    ):
        return "refuse"

    if value.startswith("нет "):
        return "refuse"

    if value in AGREE:
        return "agree"

    if re.search(
        r"\b(?:возможно|наверное|может быть|подумаю|сомневаюсь)\b",
        value
    ):
        return "unknown"

    if re.match(
        r"^(?:(?:да|ладно|хорошо|конечно|я|вполне|ок|окей)\s+)*"
        r"(?:готов[аы]?|соглас(?:ен|на|ны))\b", value
    ):
        return "agree"

    if value in {
        "ага", "угу", "ок", "окей", "без проблем",
        "да без проблем", "да я готов", "погнали"
    }:
        return "agree"

    return "unknown"
