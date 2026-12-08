import asyncio
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
import hmac
import secrets
import time
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from recruitflow.config import Settings
from recruitflow.database import CRMDatabase
from recruitflow.demo import seed
from recruitflow.questionnaire import Questionnaire, run_telegram
from recruitflow.service import CRM, STATUSES, TRANSITIONS, ValidationError
from userbot.instance_lock import InstanceLock

ROOT=Path(__file__).parent


def create_app(settings=None):
    settings=settings or Settings.load()
    settings.prepare()
    secret=settings.secret("web.key")
    password=settings.access_password()
    attempts=deque()
    templates=Jinja2Templates(directory=str(ROOT/"templates"))
    def localdate(value, pattern="%d.%m.%Y, %H:%M"):
        return datetime.fromisoformat(value).astimezone(ZoneInfo(settings.timezone)).strftime(pattern)
    templates.env.filters["localdate"]=localdate

    @asynccontextmanager
    async def lifespan(app):
        with InstanceLock(settings.data_dir/"web.lock"):
            db=CRMDatabase(settings.data_dir/"recruitflow.sqlite3")
            await db.open()
            crm=CRM(db)
            app.state.crm=crm
            app.state.telegram_status="Отключён"
            app.state.simulator=Questionnaire(crm,{900001},vacancy_id=1 if settings.demo else settings.vacancy_id,
                manager_contact=settings.manager_contact,referral_confirmed=settings.referral_confirmed,demo=settings.demo)
            app.state.sim_counter=0
            task=None
            try:
                if settings.demo or settings.telegram_demo:
                    await seed(crm)
                if settings.telegram:
                    app.state.telegram_status="Запущен · " + ("демо · публичный доступ" if settings.telegram_demo else "публичный режим" if settings.chat_mode=="public" else "только тестовые чаты")
                    async def telegram_worker():
                        try:
                            await run_telegram(settings,crm)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            app.state.telegram_status="Ошибка подключения · проверьте сессию"
                        else:
                            app.state.telegram_status="Отключён"
                    task=asyncio.create_task(telegram_worker())
                yield
            finally:
                if task:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                await db.close()

    app=FastAPI(title="RecruitFlow",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.settings=settings
    app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")

    def render(request, template, **values):
        return templates.TemplateResponse(request=request,name=template,context={
            "demo":settings.demo,"telegram_demo":settings.telegram_demo,"zone":settings.timezone,"statuses":STATUSES,"transitions":TRANSITIONS,
            "csrf":request.session["csrf"],"path":request.url.path,
            "telegram_status":getattr(app.state,"telegram_status","Отключён"),**values})

    @app.middleware("http")
    async def security(request,call_next):
        request.session.setdefault("csrf",secrets.token_urlsafe(32))
        if request.method not in {"GET","HEAD","OPTIONS"}:
            if len(await request.body()) > 32_768:
                return HTMLResponse("Слишком большой запрос",status_code=413)
            origin=request.headers.get("origin")
            expected_origin=str(request.base_url).rstrip("/")
            if origin is not None and origin.rstrip("/") != expected_origin:
                return HTMLResponse("Запрос с другого сайта запрещён",status_code=403)
            # Older clients may omit Origin; validate Referer when supplied.
            # Never fall back from an explicitly invalid/null Origin.
            referer=request.headers.get("referer")
            if origin is None and referer is not None:
                try:
                    parsed=urlsplit(referer)
                    referer_origin=f"{parsed.scheme}://{parsed.netloc}"
                except ValueError:
                    referer_origin=""
                if referer_origin != expected_origin:
                    return HTMLResponse("Запрос с другого сайта запрещён",status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return HTMLResponse("Запрос с другого сайта запрещён",status_code=403)
            form=await request.form()
            token=str(form.get("csrf",request.headers.get("x-csrf-token","")))
            if not hmac.compare_digest(token.encode(),request.session["csrf"].encode()):
                return HTMLResponse("Сессия формы истекла. Обновите страницу.",status_code=403)
        public=request.url.path == "/login" or request.url.path.startswith("/static/")
        if not settings.demo and not request.session.get("authenticated") and not public:
            return RedirectResponse("/login",status_code=303)
        response=await call_next(request)
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        response.headers["X-Content-Type-Options"]="nosniff"
        # no-referrer turns Origin into null on browser HTML form POSTs.
        # same-origin preserves local form origins without disclosing referrers externally.
        response.headers["Referrer-Policy"]="same-origin"
        response.headers["Cache-Control"]="no-store"
        return response

    # Cookies are not port-scoped: demo:8000 must not overwrite work:8001.
    app.add_middleware(SessionMiddleware,secret_key=secret,same_site="strict",
                       session_cookie="recruitflow_demo" if settings.demo else "recruitflow_work",max_age=8*3600)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])

    @app.exception_handler(ValidationError)
    async def invalid(request,exc):
        response=render(request,"error.html",title="Проверьте данные",error=str(exc))
        response.status_code=400
        return response

    @app.exception_handler(Exception)
    async def failure(request,exc):
        # Do not expose request bodies, SQL, credentials, or personal data.
        return HTMLResponse("Не удалось выполнить операцию. Обновите страницу и попробуйте позже.",status_code=500)

    def redirect(path):
        return RedirectResponse(path,status_code=303)

    async def form_data(request):
        return await request.form()

    def integer(value,label="ID"):
        try:
            number=int(value)
            if not 0 < number < 2**63:
                raise ValueError()
            return number
        except (ValueError,TypeError):
            raise ValidationError(f"{label}: укажите положительное число.") from None

    @app.get("/login",response_class=HTMLResponse)
    async def login(request:Request):
        return render(request,"login.html",title="Вход")

    @app.post("/login")
    async def authenticate(request:Request):
        now=time.monotonic()
        while attempts and now-attempts[0]>60:
            attempts.popleft()
        if len(attempts)>=10:
            return HTMLResponse("Слишком много попыток. Повторите через минуту.",status_code=429)
        form=await form_data(request)
        if not hmac.compare_digest(str(form.get("password","")).encode(),password.encode()):
            attempts.append(now)
            raise ValidationError("Неверный пароль локального доступа.")
        request.session.clear()
        request.session.update(authenticated=True,csrf=secrets.token_urlsafe(32))
        return redirect("/")

    @app.post("/logout")
    async def logout(request:Request):
        request.session.clear()
        return redirect("/login")

    @app.get("/",response_class=HTMLResponse)
    async def dashboard(request:Request):
        crm=app.state.crm
        return render(request,"dashboard.html",title="Обзор найма",stats=await crm.stats(),
                      candidates=(await crm.candidates())[:5],interviews=[i for i in await crm.interviews() if i["status"]=="scheduled"][:3])

    @app.get("/candidates",response_class=HTMLResponse)
    async def candidates(request:Request,q:str="",status:str="",vacancy:str=""):
        crm=app.state.crm
        return render(request,"candidates.html",title="Кандидаты",candidates=await crm.candidates(q,status,vacancy),
                      vacancies=await crm.vacancies(),q=q,selected_status=status,selected_vacancy=vacancy)

    @app.get("/candidates/new",response_class=HTMLResponse)
    async def candidate_form(request:Request):
        return render(request,"candidate_new.html",title="Новый кандидат",vacancies=await app.state.crm.vacancies(True))

    @app.post("/candidates")
    async def add_candidate(request:Request):
        f=await form_data(request)
        cid=await app.state.crm.add_candidate(name=f.get("name"),vacancy_id=integer(f.get("vacancy_id")),
            experience=f.get("experience"),salary=f.get("salary"),email=f.get("email"),consent=f.get("consent")=="yes")
        return redirect(f"/candidates/{cid}")

    @app.get("/candidates/{candidate_id}",response_class=HTMLResponse)
    async def candidate_detail(request:Request,candidate_id:int):
        return render(request,"candidate.html",title="Карточка кандидата",candidate=await app.state.crm.candidate(candidate_id))

    @app.post("/candidates/{candidate_id}/status")
    async def candidate_status(request:Request,candidate_id:int):
        f=await form_data(request)
        await app.state.crm.change_status(candidate_id,str(f.get("status","")))
        return redirect(f"/candidates/{candidate_id}")

    @app.post("/candidates/{candidate_id}/comments")
    async def comment(request:Request,candidate_id:int):
        f=await form_data(request)
        await app.state.crm.comment(candidate_id,f.get("text"))
        return redirect(f"/candidates/{candidate_id}")

    @app.post("/candidates/{candidate_id}/delete")
    async def delete(request:Request,candidate_id:int):
        f=await form_data(request)
        if f.get("confirm")!="delete":
            raise ValidationError("Подтвердите удаление данных.")
        await app.state.crm.delete_candidate(candidate_id)
        return redirect("/candidates")

    @app.get("/vacancies",response_class=HTMLResponse)
    async def vacancies(request:Request):
        return render(request,"vacancies.html",title="Вакансии",vacancies=await app.state.crm.vacancies())

    @app.get("/vacancies/new",response_class=HTMLResponse)
    async def vacancy_form(request:Request):
        return render(request,"vacancy_new.html",title="Новая вакансия")

    @app.post("/vacancies")
    async def add_vacancy(request:Request):
        f=await form_data(request)
        await app.state.crm.add_vacancy(f.get("title"),f.get("department"),f.get("salary"),f.get("description"))
        return redirect("/vacancies")

    @app.post("/vacancies/{vacancy_id}/status")
    async def vacancy_status(request:Request,vacancy_id:int):
        f=await form_data(request)
        await app.state.crm.vacancy_status(vacancy_id,str(f.get("status","")))
        return redirect("/vacancies")

    @app.get("/interviews",response_class=HTMLResponse)
    async def interviews(request:Request):
        return render(request,"interviews.html",title="Собеседования",interviews=await app.state.crm.interviews())

    @app.post("/candidates/{candidate_id}/interviews")
    async def schedule(request:Request,candidate_id:int):
        f=await form_data(request)
        try:
            start=datetime.fromisoformat(str(f.get("starts_at",""))).replace(tzinfo=ZoneInfo(settings.timezone))
        except ValueError:
            raise ValidationError("Введите дату и время собеседования.") from None
        await app.state.crm.schedule(candidate_id,start,integer(f.get("duration"),"Длительность"),f.get("location"))
        return redirect("/interviews")

    @app.post("/interviews/{interview_id}/status")
    async def interview_status(request:Request,interview_id:int):
        f=await form_data(request)
        await app.state.crm.interview_status(interview_id,str(f.get("status","")))
        return redirect("/interviews")

    @app.get("/statistics",response_class=HTMLResponse)
    async def statistics(request:Request):
        return render(request,"statistics.html",title="Статистика найма",stats=await app.state.crm.stats())

    @app.get("/settings",response_class=HTMLResponse)
    async def preferences(request:Request):
        return render(request,"settings.html",title="Настройки",allowed_count=len(settings.allowed_chats),chat_mode=settings.chat_mode)

    @app.get("/simulator",response_class=HTMLResponse)
    async def simulator(request:Request):
        if not settings.demo:
            raise ValidationError("Песочница доступна только в деморежиме.")
        return render(request,"simulator.html",title="Песочница анкеты",reply="Поздоровайтесь с Мией, чтобы пройти анкету вымышленного кандидата без Telegram.")

    @app.post("/simulator")
    async def simulate(request:Request):
        if not settings.demo:
            raise ValidationError("Песочница доступна только в деморежиме.")
        f=await form_data(request)
        app.state.sim_counter+=1
        reply=await app.state.simulator.receive(900001,900001,app.state.sim_counter,str(f.get("message","")))
        return render(request,"simulator.html",title="Песочница анкеты",reply=reply or "Автоответы выключены. Начать новую анкету: /anketa.")

    @app.get("/api/stats")
    async def api_stats():
        return JSONResponse(await app.state.crm.stats())

    return app
