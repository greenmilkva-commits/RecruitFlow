"""Consent-first, rule-based dialogue. Personal draft answers exist in memory only."""
import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import logging
import random
import time

from recruitflow import conversation_rules as rules
from recruitflow.conversation_texts import ASSISTANT_NAME, CONSENT_VERSION, say
from recruitflow.dialog_state import DialogState
from recruitflow.service import ValidationError
from userbot.storage.repository import utc_now

logger=logging.getLogger("userbot")


@dataclass
class Draft:
    step: str = "consent"
    values: dict = field(default_factory=dict)
    touched: float = field(default_factory=time.monotonic)
    resume: str | None = None


class Questionnaire:
    def __init__(self, crm, allowed_chats, *, clock=time.monotonic, state=None,
                 choose=random.choice, assistant=ASSISTANT_NAME):
        self.crm=crm
        self.allowed=set(allowed_chats)
        self.clock=clock
        self.state=state if state is not None else DialogState()
        self.choose=choose
        self.assistant=assistant
        self.drafts: dict[int,Draft]={}
        self.lock=asyncio.Lock()

    def text(self,key,**values):
        return say(key,choose=self.choose,assistant=self.assistant,**values)

    def expire(self):
        for chat_id in list(self.drafts):
            if self.clock()-self.drafts[chat_id].touched>1800:
                del self.drafts[chat_id]

    def prompt(self,draft):
        if draft.step=="confirm":
            v=draft.values
            return (self.text("review")+f"\n\nИмя: {v['name']}\nВакансия: {v['vacancy_title']}\n"
                    f"Опыт: {v['experience']}\nОжидания: {v['salary']}\n\n"+self.text("confirm"))
        if draft.step=="vacancy":
            return self.text("vacancy")+"\n"+"\n".join(f"{key}. {title}" for key,title in draft.values["choices"].items())
        return self.text(draft.step)

    async def choices(self,draft):
        draft.values["choices"]={str(v["id"]):v["title"] for v in await self.crm.vacancies(active_only=True)}
        return bool(draft.values["choices"])

    async def begin(self,chat_id,expired=False):
        if await self.crm.telegram_candidate_id(chat_id):
            self.state.put(chat_id,state="completed")
            self.drafts.pop(chat_id,None)
            return self.text("already")
        self.state.put(chat_id,state="active")
        self.drafts[chat_id]=Draft(touched=self.clock())
        return ((self.text("expired")+"\n\n") if expired else "")+self.text("hello")+"\n\n"+self.text("consent")

    async def receive(self, chat_id, sender_id, message_id, text, *, incoming=True, private=True, forwarded=False):
        if (not incoming or not private or forwarded or chat_id not in self.allowed or sender_id!=chat_id
                or not isinstance(text,str) or not text.strip()):
            return None
        async with self.lock:
            previous=self.state.get(chat_id)
            if message_id<=previous["last_message"]:
                return None
            # Reserve the event before answering: reconnect/replay cannot send a duplicate.
            self.state.put(chat_id,message_id=message_id)
            self.expire()
            draft=self.drafts.get(chat_id)
            text=text.strip()
            normalized=rules.normalize(text)
            if normalized in rules.HUMAN:
                self.drafts.pop(chat_id,None)
                self.state.put(chat_id,state="handoff")
                if previous["state"]=="handoff":
                    return None
                candidate_id=await self.crm.telegram_candidate_id(chat_id)
                if candidate_id:
                    try:
                        await self.crm.comment(candidate_id,"Кандидат попросил связаться с рекрутером. Автоматическое анкетирование остановлено.")
                    except Exception as exc:
                        logger.warning("questionnaire_handoff_failure type=%s",type(exc).__name__)
                        return self.text("human_unrecorded")
                    return self.text("human_recorded")
                return self.text("human_unrecorded")
            if normalized in rules.REFUSE:
                self.drafts.pop(chat_id,None)
                self.state.put(chat_id,state="stopped")
                return None if previous["state"] in {"stopped","handoff"} else self.text("stop")
            if normalized in rules.RESTART:
                return await self.begin(chat_id)
            if draft is None:
                if previous["state"] in {"stopped","handoff"}:
                    return await self.begin(chat_id) if normalized in rules.AGREE else None
                if previous["state"]=="completed":
                    return None
                if await self.crm.telegram_candidate_id(chat_id):
                    self.state.put(chat_id,state="completed")
                    return None
                return await self.begin(chat_id,expired=previous["state"]=="active")
            draft.touched=self.clock()
            if len(text)>2000 or "\x00" in text:
                return self.text("too_long")
            if normalized in rules.REPEAT:
                return self.prompt(draft)
            if normalized in rules.UNCLEAR:
                return self.text("unclear")+"\n\n"+self.prompt(draft)
            if draft.step=="consent":
                if normalized not in rules.AGREE:
                    return self.text("consent_clarify")
                draft.values["consent_at"]=utc_now()
                draft.step="name"
                return self.prompt(draft)
            field=rules.edit_field(text)
            if normalized in rules.EDIT or field:
                if draft.resume is None:
                    draft.resume=draft.step
                draft.step=field or "edit"
                if draft.step=="vacancy" and not await self.choices(draft):
                    return self.text("no_vacancies")
                return self.prompt(draft)
            if draft.step=="edit":
                field=rules.FIELDS.get(normalized)
                if not field:
                    return self.text("edit_invalid")
                draft.step=field
                if field=="vacancy" and not await self.choices(draft):
                    return self.text("no_vacancies")
                return self.prompt(draft)
            if draft.step=="confirm":
                if normalized not in rules.CONFIRM:
                    return self.text("confirm_clarify")
                v=draft.values
                try:
                    await self.crm.add_candidate(name=v['name'],vacancy_id=v['vacancy_id'],experience=v['experience'],
                        salary=v['salary'],telegram_id=chat_id,source="telegram",consent=True,
                        consent_at=v['consent_at'],consent_version=CONSENT_VERSION)
                except ValidationError:
                    if await self.crm.telegram_candidate_id(chat_id):
                        self.drafts.pop(chat_id,None)
                        self.state.put(chat_id,state="completed")
                        return self.text("already")
                    if not await self.choices(draft):
                        self.drafts.pop(chat_id,None)
                        self.state.put(chat_id,state="stopped")
                        return self.text("no_vacancies")
                    draft.step="vacancy"
                    draft.resume="confirm"
                    return self.text("vacancy_closed")+"\n\n"+self.prompt(draft)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("questionnaire_save_failure type=%s",type(exc).__name__)
                    return self.text("save_failed")
                self.drafts.pop(chat_id,None)
                self.state.put(chat_id,state="completed")
                return self.text("done",name=v['name'].split()[0])
            if rules.is_question(text):
                return self.text("clarify")+"\n\n"+self.prompt(draft)
            current=draft.step
            if current=="name":
                if not rules.valid_name(text):
                    return self.text("name_invalid")
                draft.values["name"]=text
            elif current=="vacancy":
                chosen=rules.vacancy_match(text,draft.values["choices"])
                if chosen is None:
                    return self.text("vacancy_invalid")+"\n\n"+self.prompt(draft)
                draft.values.update(vacancy_id=int(chosen),vacancy_title=draft.values["choices"][chosen])
            elif current=="experience":
                if not text or len(text)>2000:
                    return self.text("experience_invalid")
                draft.values["experience"]=text
            elif current=="salary":
                if not rules.valid_salary(text):
                    return self.text("salary_invalid")
                draft.values["salary"]=text  # Preserve wording; never guess currency or period.
            if draft.resume is not None:
                draft.step=draft.resume
                draft.resume=None
            else:
                draft.step={"name":"vacancy","vacancy":"experience","experience":"salary","salary":"confirm"}[current]
            if draft.step=="vacancy" and not await self.choices(draft):
                self.drafts.pop(chat_id,None)
                self.state.put(chat_id,state="stopped")
                return self.text("no_vacancies")
            greeting=self.text("meet",name=text.split()[0])+"\n\n" if current=="name" and draft.step=="vacancy" else ""
            return greeting+self.prompt(draft)


class TelegramDialogue:
    """Serialize event+delivery; never scan dialogs/history to resolve an address."""
    def __init__(self,questionnaire,gateway,started_at):
        self.questionnaire=questionnaire
        self.gateway=gateway
        self.started_at=started_at
        self.lock=asyncio.Lock()
        self.pending=0

    async def handle(self,event):
        if (event.out or not event.is_private or event.chat_id not in self.questionnaire.allowed
                or event.sender_id!=event.chat_id or event.message.fwd_from
                or event.message.action or event.message.media
                or event.message.date is None or event.message.date<self.started_at):
            return
        if not isinstance(event.raw_text,str) or not event.raw_text.strip():
            return
        if self.pending>=32:
            logger.warning("questionnaire_queue_full")
            return
        self.pending+=1
        try:
            async with self.lock:
                # InputPeer includes the access hash supplied by this very event.
                # Using a bare positive ID can raise ValueError with an empty session cache.
                peer = event.input_chat or event.input_sender

                if peer is None:
                    peer = await event.get_input_chat()

                if peer is None:
                    peer = await event.get_input_sender()

                if peer is None:
                    logger.warning("questionnaire_peer_unavailable")
                    return
                response=await self.questionnaire.receive(event.chat_id,event.sender_id,event.id,event.raw_text)
                if response:
                    await self.gateway.send(peer,event.id,response)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("questionnaire_failure type=%s",type(exc).__name__)
        finally:
            self.pending-=1


async def run_telegram(settings, crm):
    """Explicit --telegram only. Tests patch the client; never authorize implicitly."""
    from telethon import events
    from userbot.config import Config
    from userbot.telegram import build_client, TelegramGateway
    from userbot.instance_lock import InstanceLock
    config=replace(Config.load(),data_dir=settings.data_dir)
    with InstanceLock(settings.data_dir / "instance.lock"):
        client=build_client(config)
        client.session.save_entities=False
        gateway=TelegramGateway(client,prefix="")
        state=DialogState(settings.data_dir/"dialog-state.json",settings.secret("dialog.key"))
        questionnaire=Questionnaire(crm,settings.allowed_chats,state=state)
        started_at=datetime.now(timezone.utc)
        cleanup=None
        try:
            if not client.session.auth_key:
                raise RuntimeError("Telegram session missing; authorize separately")
            await client.connect()
            me=await client.get_me()
            if me is None or me.bot:
                raise RuntimeError("User authorization required")
            if me.id in settings.allowed_chats:
                raise RuntimeError("Own account cannot be a candidate chat")
            handler=TelegramDialogue(questionnaire,gateway,started_at)
            client.add_event_handler(handler.handle,events.NewMessage(incoming=True,chats=list(settings.allowed_chats)))
            async def expire_drafts():
                while True:
                    await asyncio.sleep(60)
                    questionnaire.expire()
            cleanup=asyncio.create_task(expire_drafts())
            await client.run_until_disconnected()
        finally:
            if cleanup:
                cleanup.cancel()
                await asyncio.gather(cleanup,return_exceptions=True)
            await client.disconnect()
