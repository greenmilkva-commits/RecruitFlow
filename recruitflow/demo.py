from datetime import datetime, timedelta, timezone

from recruitflow.service import CRM, rows

# Public Telegram demo never persists the participant's supplied answers.
FICTIONAL_ANSWERS = dict(name="Демо-кандидат",location="Демо-город, UTC+0",
    education="Вымышленное образование, информатика",age="",hobby="Демонстрационное хобби",
    experience="Вымышленный опыт: учебный Telegram-бот",salary="1000 / 700 условных единиц",
    desired_rate="1000",minimum_rate="700",portfolio="https://example.test/demo-portfolio")


async def seed(crm: CRM):
    async with crm.db.transaction() as conn:
        if await rows(conn,"SELECT value FROM crm_meta WHERE key='demo_seeded'"):
            return
    positions=[("Python Developer","Разработка","180 000–260 000 ₽","Backend-сервисы на Python и FastAPI. Удалённая работа."),
               ("Product Designer","Дизайн","150 000–220 000 ₽","Исследования, интерфейсы и развитие дизайн-системы."),
               ("HR Business Partner","People & Culture","140 000–190 000 ₽","Поддержка команды и развитие процессов найма.")]
    ids=[await crm.add_vacancy(*position) for position in positions]
    people=[("Алина Морозова",0,"5 лет · Python, PostgreSQL, FastAPI","220 000 ₽","interview"),
            ("Михаил Соколов",0,"3 года · Python, Django, Docker","180 000 ₽","screening"),
            ("Дарья Волкова",1,"4 года · B2B SaaS, Figma, исследования","190 000 ₽","offer"),
            ("Артём Лебедев",0,"2 года · API и автоматизация","160 000 ₽","new"),
            ("София Белова",2,"6 лет · HR-партнёрство в IT","170 000 ₽","hired"),
            ("Иван Ковалёв",1,"3 года · веб и мобильные приложения","170 000 ₽","new"),
            ("Мария Орлова",2,"4 года · рекрутинг и адаптация","150 000 ₽","screening"),
            ("Никита Павлов",0,"1 год · Python и SQL","130 000 ₽","rejected")]
    for index,(name,v,experience,salary,target) in enumerate(people):
        cid=await crm.add_candidate(name=name,vacancy_id=ids[v],experience=experience,salary=salary,
                                   email=f"candidate{index+1}@example.test",source="demo",consent=True)
        if target == "rejected":
            await crm.change_status(cid,"rejected")
        elif target != "new":
            for step in ["screening","interview","offer","hired"]:
                await crm.change_status(cid,step)
                if step == target:
                    break
        if index in (0,2):
            start=(datetime.now(timezone.utc)+timedelta(days=1+index)).replace(hour=7,minute=0,second=0,microsecond=0)
            await crm.schedule(cid,start,45,"Онлайн · ссылка будет добавлена рекрутером")
            await crm.comment(cid,"Демонстрационный комментарий. Обсудить опыт работы в продуктовой команде.")
    async with crm.db.transaction() as conn:
        await conn.execute("INSERT INTO crm_meta VALUES ('demo_seeded','1')")
