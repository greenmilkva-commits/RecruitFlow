from datetime import datetime, timedelta, timezone
import re
import sqlite3

from userbot.storage.repository import utc_now

STATUSES = {"new": "Новый", "screening": "На рассмотрении", "interview": "Собеседование",
            "offer": "Оффер", "hired": "Нанят", "rejected": "Отказ"}
TRANSITIONS = {
    "new": {"screening", "rejected"},
    "screening": {"new", "interview", "rejected"},
    "interview": {"screening", "offer", "rejected"},
    "offer": {"interview", "hired", "rejected"},
    "hired": set(), "rejected": {"new"},
}
CONSENT_VERSION = "recruitflow-v1"


class ValidationError(Exception):
    pass


def clean(value, label, maximum=2000, required=True):
    value = str(value or "").strip()
    if (required and not value) or len(value) > maximum or "\x00" in value:
        raise ValidationError(f"{label}: заполните поле (не более {maximum} символов).")
    return value


async def rows(conn, query, params=()):
    async with conn.execute(query, params) as cur:
        return [dict(row) for row in await cur.fetchall()]


class CRM:
    def __init__(self, db):
        self.db = db

    async def vacancies(self, active_only=False):
        async with self.db.transaction() as conn:
            return await rows(conn, "SELECT v.*, COUNT(c.id) AS candidates_count FROM vacancies v "
                "LEFT JOIN candidates c ON c.vacancy_id=v.id " + ("WHERE v.status='open' " if active_only else "") +
                "GROUP BY v.id ORDER BY v.id DESC")

    async def add_vacancy(self, title, department, salary="", description=""):
        values = (clean(title,"Название",120), clean(department,"Отдел",120),
                  clean(salary,"Зарплата",120,False), clean(description,"Описание",4000,False), utc_now())
        async with self.db.transaction() as conn:
            async with conn.execute("INSERT INTO vacancies(title,department,salary,description,created_at) VALUES(?,?,?,?,?)", values) as cur:
                return cur.lastrowid

    async def vacancy_status(self, vacancy_id, status):
        if status not in {"open","closed"}:
            raise ValidationError("Некорректный статус вакансии.")
        async with self.db.transaction() as conn:
            async with conn.execute("UPDATE vacancies SET status=? WHERE id=?", (status,vacancy_id)) as cur:
                if not cur.rowcount:
                    raise ValidationError("Вакансия не найдена.")

    async def add_candidate(self, *, name, vacancy_id, experience="", salary="", email="",
                            telegram_id=None, consent=False, source="manual", consent_at=None, consent_version=CONSENT_VERSION,
                            answers=None, demo_token=None):
        if not consent:
            raise ValidationError("Для сохранения требуется согласие кандидата.")
        if source not in {"manual","telegram","demo"}:
            raise ValidationError("Некорректный источник.")
        if demo_token is not None and (source!="demo" or not re.fullmatch(r'[a-f0-9]{64}',demo_token)):
            raise ValidationError("Некорректный демонстрационный идентификатор.")
        name = clean(name,"Имя",120)
        experience = clean(experience,"Опыт",2000,False)
        salary = clean(salary,"Зарплатные ожидания",120,False)
        email = clean(email,"Email",254,False).casefold() or None
        if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):
            raise ValidationError("Введите корректный email.")
        now = utc_now()
        extra=None
        if answers is not None:
            extra=tuple(clean(answers.get(key),key,maximum,required) for key,maximum,required in (
                ('location',300,True),('education',500,True),('age',40,False),('hobby',500,False),
                ('desired_rate',60,True),('minimum_rate',60,True),('portfolio',1000,True)))
        try:
            async with self.db.transaction() as conn:
                vacancy = await rows(conn,"SELECT id FROM vacancies WHERE id=? AND status='open'",(vacancy_id,))
                if not vacancy:
                    raise ValidationError("Выберите открытую вакансию.")
                async with conn.execute("INSERT INTO candidates(name,email,telegram_id,vacancy_id,experience,salary,source,consent_at,consent_version,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (name,email,telegram_id,vacancy_id,experience,salary,source,consent_at or now,consent_version,now,now)) as cur:
                    candidate_id=cur.lastrowid
                if extra is not None:
                    await conn.execute("INSERT INTO candidate_answers VALUES(?,?,?,?,?,?,?,?)",(candidate_id,*extra))
                if demo_token is not None:
                    await conn.execute("INSERT INTO demo_submissions VALUES(?,?)",(demo_token,candidate_id))
                return candidate_id
        except sqlite3.IntegrityError:
            raise ValidationError("Кандидат с этим email или Telegram ID уже существует.") from None

    async def telegram_candidate_id(self, telegram_id):
        async with self.db.transaction() as conn:
            found=await rows(conn,"SELECT id FROM candidates WHERE telegram_id=?",(telegram_id,))
            return found[0]["id"] if found else None

    async def demo_candidate_id(self, token):
        async with self.db.transaction() as conn:
            found=await rows(conn,"SELECT candidate_id FROM demo_submissions WHERE token=?",(token,))
            return found[0]["candidate_id"] if found else None

    async def candidates(self, query="", status="", vacancy=""):
        if status and status not in STATUSES:
            raise ValidationError("Некорректный фильтр статуса.")
        query = clean(query,"Поиск",120,False)
        conditions, values = [], []
        if query:
            conditions.append("(casefold(c.name) LIKE casefold(?) ESCAPE '\\' OR casefold(COALESCE(c.email,'')) LIKE casefold(?) ESCAPE '\\')")
            escaped = query.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")
            values.extend([f"%{escaped}%"] * 2)
        if status:
            conditions.append("c.status=?"); values.append(status)
        if vacancy:
            conditions.append("c.vacancy_id=?"); values.append(vacancy)
        async with self.db.transaction() as conn:
            return await rows(conn,"SELECT c.*,v.title AS vacancy_title,v.department FROM candidates c "
                "JOIN vacancies v ON v.id=c.vacancy_id " + ("WHERE " + " AND ".join(conditions) if conditions else "") +
                " ORDER BY c.created_at DESC,c.id DESC",values)

    async def candidate(self, candidate_id):
        async with self.db.transaction() as conn:
            found = await rows(conn,"SELECT c.*,v.title AS vacancy_title FROM candidates c JOIN vacancies v ON v.id=c.vacancy_id WHERE c.id=?",(candidate_id,))
            if not found:
                raise ValidationError("Кандидат не найден.")
            item = found[0]
            extra=await rows(conn,"SELECT * FROM candidate_answers WHERE candidate_id=?",(candidate_id,))
            item['answers']=extra[0] if extra else None
            item["comments"] = await rows(conn,"SELECT * FROM comments WHERE candidate_id=? ORDER BY id DESC",(candidate_id,))
            item["history"] = await rows(conn,"SELECT * FROM status_history WHERE candidate_id=? ORDER BY id DESC",(candidate_id,))
            item["interviews"] = await rows(conn,"SELECT * FROM interviews WHERE candidate_id=? ORDER BY starts_at DESC",(candidate_id,))
            return item

    async def change_status(self,candidate_id,status):
        async with self.db.transaction() as conn:
            found = await rows(conn,"SELECT status FROM candidates WHERE id=?",(candidate_id,))
            if not found:
                raise ValidationError("Кандидат не найден.")
            old = found[0]["status"]
            if status not in TRANSITIONS[old]:
                raise ValidationError("Этот переход статуса недоступен. Выберите следующий этап из карточки.")
            now = utc_now()
            await conn.execute("UPDATE candidates SET status=?,updated_at=? WHERE id=?",(status,now,candidate_id))
            await conn.execute("INSERT INTO status_history(candidate_id,old_status,new_status,created_at) VALUES(?,?,?,?)",(candidate_id,old,status,now))
            if status in {"hired","rejected"}:
                await conn.execute("UPDATE interviews SET status='cancelled' WHERE candidate_id=? AND status='scheduled'",(candidate_id,))

    async def comment(self,candidate_id,text):
        text=clean(text,"Комментарий",2000)
        async with self.db.transaction() as conn:
            if not await rows(conn,"SELECT id FROM candidates WHERE id=?",(candidate_id,)):
                raise ValidationError("Кандидат не найден.")
            await conn.execute("INSERT INTO comments(candidate_id,text,created_at) VALUES(?,?,?)",(candidate_id,text,utc_now()))

    async def delete_candidate(self,candidate_id):
        async with self.db.transaction() as conn:
            async with conn.execute("DELETE FROM candidates WHERE id=?",(candidate_id,)) as cur:
                if not cur.rowcount:
                    raise ValidationError("Кандидат не найден.")

    async def schedule(self,candidate_id,starts_at,duration,location):
        if starts_at.tzinfo is None:
            raise ValidationError("Требуется временная зона.")
        start=starts_at.astimezone(timezone.utc)
        if start <= datetime.now(timezone.utc):
            raise ValidationError("Выберите время в будущем.")
        if not 15 <= duration <= 180:
            raise ValidationError("Длительность должна быть от 15 до 180 минут.")
        location=clean(location,"Место / ссылка",300)
        end=start+timedelta(minutes=duration)
        async with self.db.transaction() as conn:
            candidate=await rows(conn,"SELECT status FROM candidates WHERE id=?",(candidate_id,))
            if not candidate or candidate[0]["status"] not in {"screening","interview","offer"}:
                raise ValidationError("Собеседование доступно после начала рассмотрения кандидата.")
            for existing in await rows(conn,"SELECT starts_at,duration FROM interviews WHERE status='scheduled'"):
                other=datetime.fromisoformat(existing["starts_at"])
                if start < other+timedelta(minutes=existing["duration"]) and end > other:
                    raise ValidationError("В это время уже назначено собеседование.")
            await conn.execute("INSERT INTO interviews(candidate_id,starts_at,duration,location,created_at) VALUES(?,?,?,?,?)",
                               (candidate_id,start.isoformat(),duration,location,utc_now()))

    async def interviews(self):
        async with self.db.transaction() as conn:
            return await rows(conn,"SELECT i.*,c.name,v.title AS vacancy_title FROM interviews i JOIN candidates c ON c.id=i.candidate_id JOIN vacancies v ON v.id=c.vacancy_id ORDER BY i.starts_at")

    async def interview_status(self,interview_id,status):
        if status not in {"done","cancelled"}:
            raise ValidationError("Некорректный статус собеседования.")
        async with self.db.transaction() as conn:
            async with conn.execute("UPDATE interviews SET status=? WHERE id=? AND status='scheduled'",(status,interview_id)) as cur:
                if not cur.rowcount:
                    raise ValidationError("Собеседование не найдено или уже завершено.")

    async def stats(self):
        async with self.db.transaction() as conn:
            counts={key:0 for key in STATUSES}
            for item in await rows(conn,"SELECT status,COUNT(*) AS n FROM candidates GROUP BY status"):
                counts[item["status"]]=item["n"]
            vacancies=(await rows(conn,"SELECT COUNT(*) AS n FROM vacancies WHERE status='open'"))[0]["n"]
            interviews=(await rows(conn,"SELECT COUNT(*) AS n FROM interviews WHERE status='scheduled' AND starts_at>=?",(utc_now(),)))[0]["n"]
            total=sum(counts.values())
            return {"total":total,"vacancies":vacancies,"interviews":interviews,"hired":counts["hired"],
                    "counts":counts,"conversion":round(counts["hired"] / total * 100,1) if total else 0}
