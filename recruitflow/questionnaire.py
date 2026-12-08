"""Consent-first, rule-based dialogue. Personal draft answers exist in memory only."""
import asyncio
import os
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import logging
import random
import time

from recruitflow import conversation_rules as rules
from recruitflow.ai_engine import detect_intent, detect_answers, chat_reply
from recruitflow.conversation_texts import ASSISTANT_NAME, CONSENT_VERSION, MESSAGE_1, MESSAGE_3, say
from recruitflow.numbered_answers import answer_parts, QUESTIONS, REQUIRED
from recruitflow.dialog_state import DialogState
from recruitflow.demo import FICTIONAL_ANSWERS
from recruitflow.service import ValidationError
from userbot.storage.repository import utc_now

logger=logging.getLogger("userbot")
PUBLIC_MAX_DRAFTS = 50
PUBLIC_REPLY_INTERVAL = 2.0
PUBLIC_REPLIES_PER_MINUTE = 60


@dataclass
class Draft:
    step: str = "ready"
    values: dict = field(default_factory=dict)
    touched: float = field(default_factory=time.monotonic)
    answer_parts: dict = field(default_factory=dict)
    answer_errors: dict = field(default_factory=dict)
    pending_point: int | None = None


class Questionnaire:
    def __init__(self, crm, allowed_chats, *, clock=time.monotonic, state=None,
                 choose=random.choice, assistant=ASSISTANT_NAME, chat_mode="test", vacancy_id=None,
                 manager_contact="@Dmitry_Nilsen", referral_confirmed=False, demo=False, auto_confirm=False,
                 synthetic=False):
        if synthetic and not (demo and auto_confirm):
            raise ValueError("Synthetic submissions require the automatic fictional demo")
        if auto_confirm and not demo:
            raise ValueError("Automatic confirmation is restricted to fictional demos")
        if chat_mode not in {"test", "public"}:
            raise ValueError("Unknown chat mode")
        self.chat_mode=chat_mode
        self.vacancy_id=vacancy_id
        self.manager_contact=manager_contact
        self.referral_confirmed=referral_confirmed
        self.demo=demo
        self.auto_confirm=auto_confirm
        self.synthetic=synthetic
        self.crm=crm
        self.allowed=set(allowed_chats)
        self.clock=clock
        self.state=state if state is not None else DialogState()
        self.choose=choose
        self.assistant=assistant
        self.drafts: dict[int,Draft]={}
        self.lock=asyncio.Lock()

    def accepts(self, chat_id):
        return isinstance(chat_id,int) and chat_id>0 and (self.chat_mode=="public" or chat_id in self.allowed)

    async def candidate_id(self, chat_id):
        if self.synthetic:
            return await self.crm.demo_candidate_id(self.state.peer_key(chat_id))
        return await self.crm.telegram_candidate_id(chat_id)

    def text(self,key,**values):
        return say(key,choose=self.choose,assistant=self.assistant,**values)

    def expire(self):
        for chat_id in list(self.drafts):
            if self.clock()-self.drafts[chat_id].touched>1800:
                del self.drafts[chat_id]

    def prompt(self,draft):
        if draft.step=="answers" and draft.pending_point is not None:
            return QUESTIONS[draft.pending_point]
        if draft.step=="confirm":
            v=draft.values
            return (self.text("review")+f"\n\n1. {v['name']}\n2. {v['location']}\n"
                    f"3. {v['age']+' лет, ' if v['age'] else ''}{v['education']}\n4. {v['hobby'] or 'Не указано'}\n"
                    f"5. {v['experience']}\n6. {v['salary']}\n7. {v['portfolio']}\n\n"+self.text("confirm"))
        return self.text(draft.step)

    async def active_vacancy(self, vacancy_id=None):
        vacancies=await self.crm.vacancies(active_only=True)
        selected=vacancy_id or self.vacancy_id
        if selected is not None:
            return next((v for v in vacancies if v['id']==selected),None)
        return vacancies[0] if len(vacancies)==1 else None

    async def begin(self,chat_id,expired=False):
        if await self.candidate_id(chat_id):
            self.state.put(chat_id,state="completed")
            self.drafts.pop(chat_id,None)
            return self.text("already")
        if (self.chat_mode=="public" or self.auto_confirm) and chat_id not in self.drafts and len(self.drafts)>=PUBLIC_MAX_DRAFTS:
            return None
        vacancy=await self.active_vacancy()
        if vacancy is None:
            self.drafts.pop(chat_id,None)
            return self.text("vacancy_unavailable")
        self.state.put(chat_id,state="active")
        self.drafts[chat_id]=Draft(touched=self.clock(),values={"vacancy_id":vacancy['id']})
        return ((self.text("expired")+"\n\n") if expired else "")+self.text("ready")

    async def receive(self, chat_id, sender_id, message_id, text, *, incoming=True, private=True, forwarded=False):
        if (not incoming or not private or forwarded or not self.accepts(chat_id) or sender_id!=chat_id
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
            intent = rules.readiness_intent(text)

            if (
                self.demo
                and os.getenv("RECRUITFLOW_AI_TEST") == "1"
                and intent == "unknown"
                and len(text) <= 160
                and (
                    (draft is not None and draft.step == "ready")
                    or previous["state"] == "stopped"
                )
            ):
                intent = await detect_intent(text) or "unknown"

            if normalized in rules.HUMAN:
                self.drafts.pop(chat_id,None)
                self.state.put(chat_id,state="handoff")
                if previous["state"]=="handoff":
                    return None
                candidate_id=await self.candidate_id(chat_id)
                if candidate_id:
                    try:
                        await self.crm.comment(candidate_id,"Кандидат попросил связаться с рекрутером. Автоматическое анкетирование остановлено.")
                    except Exception as exc:
                        logger.warning("questionnaire_handoff_failure type=%s",type(exc).__name__)
                        return self.text("human_unrecorded")
                    return self.text("human_recorded")
                return self.text("human_unrecorded")
            # A bare "нет" is also a valid answer about hobbies/portfolio.
            field_no=draft is not None and draft.step=="answers" and draft.pending_point in {4,7} and normalized=="нет"
            if (normalized in rules.REFUSE or
                    (self.demo and draft is not None and draft.step == "ready"
                     and intent == "refuse")) and not field_no:
                self.drafts.pop(chat_id,None)
                self.state.put(chat_id,state="stopped")
                return None if previous["state"] in {"stopped","handoff"} else self.text("stop")
            if normalized in rules.RESTART:
                return await self.begin(chat_id)
            if draft is None:
                if previous["state"] in {"stopped","handoff"}:
                    if self.demo and intent == "agree":
                        response = await self.begin(chat_id)
                        restarted = self.drafts.get(chat_id)
                        if restarted is not None:
                            restarted.values["consent_at"] = utc_now()
                            restarted.step = "answers"
                            return self.prompt(restarted)
                        return response
                    return await self.begin(chat_id) if normalized in rules.AGREE else None
                if previous["state"]=="completed":
                    return None
                if await self.candidate_id(chat_id):
                    self.state.put(chat_id,state="completed")
                    return None
                return await self.begin(chat_id,expired=previous["state"]=="active")
            draft.touched=self.clock()
            if len(text)>6000 or "\x00" in text:
                return self.text("too_long")
            if normalized in rules.REPEAT:
                return self.prompt(draft)
            if draft.step=="ready":
                ready=rules.AGREE | ({"готов", "готова", "да готов", "да готова"} if self.demo else set())
                if normalized not in ready and not (
                        self.demo and intent == "agree"):
                    if (
                        self.synthetic
                        and os.getenv("RECRUITFLOW_AI_TEST") == "1"
                        and len(text) <= 500
                    ):
                        reply = await chat_reply(text, "ready")
                        if reply:
                            return reply
                    return self.text("ready_clarify")
                if self.demo:
                    # Fictional sandbox only; this is not a record of personal-data consent.
                    draft.values["consent_at"]=utc_now()
                    draft.step="answers"
                    return self.prompt(draft)
                draft.step="consent"
                return self.prompt(draft)
            if draft.step=="consent":
                if normalized not in rules.AGREE:
                    return self.text("consent_clarify")
                draft.values["consent_at"]=utc_now()
                draft.step="answers"
                return self.prompt(draft)
            if normalized in rules.EDIT or rules.edit_field(text):
                draft.step="answers"
                field=rules.edit_field(text)
                draft.pending_point={"name":1,"experience":5,"salary":6}.get(field)
                return self.prompt(draft)
            if draft.step=="answers" or (self.auto_confirm and draft.step=="confirm"):
                draft.step="answers"
                try:
                    parts,errors=answer_parts(text,draft.pending_point)
                except ValidationError:
                    return QUESTIONS[draft.pending_point or 1]
                for number,values in parts.items():
                    draft.answer_parts[number]=({key:FICTIONAL_ANSWERS[key] for key in values} if self.synthetic else values)
                    draft.answer_errors.pop(number,None)
                draft.answer_errors.update({number:error for number,error in errors.items() if number in QUESTIONS})
                if self.synthetic and self.auto_confirm:
                    if rules.is_question(text):
                        if os.getenv("RECRUITFLOW_AI_TEST") == "1" and len(text) <= 500:
                            reply = await chat_reply(text, "answers")
                            if reply:
                                return reply
                        return self.prompt(draft)

                    answer_intent = None

                    if not parts and os.getenv("RECRUITFLOW_AI_TEST") == "1":
                        answer_intent = await detect_answers(text)

                    if answer_intent == "refuse":
                        self.drafts.pop(chat_id, None)
                        self.state.put(chat_id, state="stopped")
                        return self.text("stop")

                    if len(text.split()) < 4 and len(parts) < 2:
                        return self.prompt(draft)

                    if len(parts) < 4:
                        return self.prompt(draft)

                    if not parts and answer_intent != "answers":
                        return self.prompt(draft)
                    for number, keys in {
                        1: ("name",),
                        2: ("location",),
                        3: ("age", "education"),
                        4: ("hobby",),
                        5: ("experience",),
                        6: ("salary", "desired_rate", "minimum_rate"),
                        7: ("portfolio",)
                    }.items():
                        draft.answer_parts[number] = {
                            key: FICTIONAL_ANSWERS[key] for key in keys
                        }
                    draft.answer_errors.clear()

                needed=(REQUIRED-draft.answer_parts.keys()) | draft.answer_errors.keys()
                if needed:
                    draft.pending_point=min(needed)
                    return self.prompt(draft)
                draft.pending_point=None
                draft.values['hobby']=''
                for values in draft.answer_parts.values():
                    draft.values.update(values)
                draft.step="confirm"
                if not self.auto_confirm:
                    return self.prompt(draft)
            if normalized not in rules.CONFIRM and not self.auto_confirm:
                return self.text("confirm_clarify")
            v=draft.values
            if not await self.active_vacancy(v['vacancy_id']):
                self.drafts.pop(chat_id,None)
                return self.text("vacancy_unavailable")
            try:
                await self.crm.add_candidate(name=v['name'],vacancy_id=v['vacancy_id'],experience=v['experience'],
                    salary=v['salary'],telegram_id=None if self.synthetic else chat_id,source="demo" if self.demo else "telegram",consent=True,
                    consent_at=v['consent_at'],consent_version="demo-fictional-no-personal-consent" if self.demo else CONSENT_VERSION,answers=v,
                    demo_token=self.state.peer_key(chat_id) if self.synthetic else None)
            except ValidationError:
                if await self.candidate_id(chat_id):
                    self.drafts.pop(chat_id,None)
                    self.state.put(chat_id,state="completed")
                    return self.text("already")
                return self.text("vacancy_unavailable")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("questionnaire_save_failure type=%s",type(exc).__name__)
                return self.text("save_failed")
            self.drafts.pop(chat_id,None)
            self.state.put(chat_id,state="completed")
            if (self.demo or self.referral_confirmed) and await self.active_vacancy(v['vacancy_id']):
                return MESSAGE_3 if self.demo else MESSAGE_3.replace('@Dmitry_Nilsen',self.manager_contact)
            return self.text("saved_pending")


class TelegramDialogue:
    """Serialize event+delivery; never scan dialogs/history to resolve an address."""
    def __init__(self,questionnaire,gateway,started_at, *, own_id=None, clock=time.monotonic,
                 delay_min=3, delay_max=8, sleep=asyncio.sleep):
        self.questionnaire=questionnaire
        self.gateway=gateway
        self.started_at=started_at
        self.chat_locks={}
        self.delay_min=delay_min
        self.delay_max=delay_max
        self.sleep=sleep
        self.pending=0
        self.own_id=own_id
        self.clock=clock
        self.replies=deque()

    def rate_limited(self,chat_id):
        now=self.clock()
        while self.replies and self.replies[0][0]<=now-60:
            self.replies.popleft()
        return (len(self.replies)>=PUBLIC_REPLIES_PER_MINUTE or
                any(peer==chat_id and now-stamp<PUBLIC_REPLY_INTERVAL for stamp,peer in self.replies))

    async def handle(self,event):
        if (event.out or not event.is_private or not self.questionnaire.accepts(event.chat_id)
                or event.sender_id==self.own_id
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
        entry=self.chat_locks.setdefault(event.chat_id,[asyncio.Lock(),0])
        entry[1]+=1
        try:
            async with entry[0]:
                from telethon import types
                sender=event.sender
                if sender is None:
                    sender=await event.get_sender()
                if not isinstance(sender,types.User) or sender.bot or sender.is_self or sender.id!=event.sender_id:
                    return
                limited=(self.questionnaire.chat_mode=="public" or self.questionnaire.auto_confirm) and self.rate_limited(event.chat_id)
                # Always honour opt-out, even when no further response may be sent.
                stopping=rules.normalize(event.raw_text) in rules.REFUSE | rules.HUMAN
                draft=self.questionnaire.drafts.get(event.chat_id)
                if self.questionnaire.demo and draft is not None and draft.step == "ready":
                    stopping = stopping or rules.readiness_intent(event.raw_text) == "refuse"
                if (draft is not None and draft.step=="answers" and draft.pending_point in {4,7}
                        and rules.normalize(event.raw_text)=="нет"):
                    stopping=False
                if limited:
                    if stopping:
                        await self.questionnaire.receive(event.chat_id,event.sender_id,event.id,event.raw_text)
                    return
                if self.questionnaire.chat_mode=="public" or self.questionnaire.auto_confirm:
                    # Reserve before any await: different chats must share the same budget.
                    self.replies.append((self.clock(),event.chat_id))
                # InputPeer includes the access hash supplied by this very event.
                # Using a bare positive ID can raise ValueError with an empty session cache.
                peer = event.input_chat or event.input_sender

                if peer is None:
                    try:
                        peer = await event.get_input_chat()
                    except ValueError:
                        peer = None

                if peer is None:
                    peer = await event.get_input_sender()

                if peer is None:
                    logger.warning("questionnaire_peer_unavailable")
                    return
                response=await self.questionnaire.receive(event.chat_id,event.sender_id,event.id,event.raw_text)
                if response:
                    delay = random.uniform(self.delay_min,self.delay_max)
                    client = getattr(self.gateway, "client", None)
                    if client is not None:
                        try:
                            async with client.action(peer, "typing"):
                                await self.sleep(delay)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            await self.sleep(delay)
                    else:
                        await self.sleep(delay)
                    # A vacancy may close while this response waits. Do not promise an interview.
                    if response.endswith(MESSAGE_1) and not await self.questionnaire.active_vacancy():
                        response=self.questionnaire.text("vacancy_unavailable")
                    if response.startswith("Отлично, спасибо! 🙌\n\nДальше"):
                        cid=await self.questionnaire.candidate_id(event.chat_id)
                        candidate=await self.questionnaire.crm.candidate(cid) if cid else None
                        if (not (self.questionnaire.demo or self.questionnaire.referral_confirmed) or not candidate or
                                not await self.questionnaire.active_vacancy(candidate['vacancy_id'])):
                            response=self.questionnaire.text("saved_pending")
                    await self.gateway.send(peer,event.id,response)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("questionnaire_failure type=%s",type(exc).__name__)
        finally:
            self.pending-=1
            entry[1]-=1
            if not entry[1]:
                self.chat_locks.pop(event.chat_id,None)


async def run_telegram(settings, crm):
    """Explicit --telegram only. Tests patch the client; never authorize implicitly."""
    from telethon import events
    from userbot.config import Config
    from userbot.telegram import build_client, TelegramGateway
    from userbot.instance_lock import InstanceLock
    if settings.telegram_demo and (settings.demo or settings.chat_mode!="public"):
        raise ValueError("Telegram demo must use the isolated public mode")
    config=replace(Config.load(),data_dir=settings.session_dir)
    with InstanceLock(settings.session_dir / "instance.lock"):
        client=build_client(config)
        client.session.save_entities=False
        gateway=TelegramGateway(client,prefix="")
        state=DialogState(settings.data_dir/"dialog-state.json",settings.secret("dialog.key"))
        questionnaire=Questionnaire(crm,settings.allowed_chats,state=state,chat_mode=settings.chat_mode,
            vacancy_id=1 if settings.telegram_demo else settings.vacancy_id,
            manager_contact=settings.manager_contact,referral_confirmed=settings.referral_confirmed,
            demo=settings.telegram_demo,auto_confirm=settings.telegram_demo,synthetic=settings.telegram_demo)
        started_at=datetime.now(timezone.utc)
        cleanup=None
        try:
            if not client.session.auth_key:
                raise RuntimeError("Telegram session missing; authorize separately")
            await client.connect()
            me=await client.get_me()
            if me is None or me.bot:
                raise RuntimeError("User authorization required")
            if settings.chat_mode=="test" and me.id in settings.allowed_chats:
                raise RuntimeError("Own account cannot be a candidate chat")
            handler=TelegramDialogue(questionnaire,gateway,started_at,own_id=me.id,
                delay_min=settings.reply_delay_min,delay_max=settings.reply_delay_max)
            chats=list(settings.allowed_chats) if settings.chat_mode=="test" else None
            client.add_event_handler(handler.handle,events.NewMessage(incoming=True,chats=chats))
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
