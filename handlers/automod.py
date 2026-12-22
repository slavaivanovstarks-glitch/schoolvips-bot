"""Автомодерация чата: Анти-реклама и Стоп-слова с гибкой настройкой из админ-панели."""

from __future__ import annotations

import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import ChatPermissions, Message

from config import Config
from database.db import Database
from services.admin_log import send_moderation_log
from services.permissions import get_effective_rank, is_chat_owner
from utils.formatting import esc, format_duration_ru, user_mention
from utils.profanity import is_safe_exception_word, normalize_token_for_antimat

logger = logging.getLogger(__name__)
router = Router(name="automod")

# Ссылки, инвайты и домены (не ловит IP-адреса серверов вроде 37.230.210.239 и числа вроде 1.6!)
_URL_RE = re.compile(
    r"(?:https?://\S+|www\.\S+|(?:t\.me|telegram\.me|vk\.com|discord\.gg|discord\.com/invite|youtu\.be|youtube\.com|clck\.ru)/\S+|\b[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])?\.(?:ru|com|net|org|su|rf|рф|me|gg|io|pro|site|shop|xyz|info|biz|online|store|club|fun)\b)",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[а-яёa-z0-9]+", re.IGNORECASE)

_MUTE_PERMS = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
)


def _parse_whitelist(raw: str) -> list[str]:
    tokens = re.split(r"[,;\s]+", (raw or "").strip().lower())
    return [t.strip() for t in tokens if len(t.strip()) >= 2]


def _is_whitelisted(item: str, whitelist: list[str]) -> bool:
    low = item.lower()
    return any(w in low for w in whitelist)


def detect_ad_violation(message: Message, whitelist_raw: str = "") -> str | None:
    """
    Проверить сообщение на рекламу: ссылки, text_link-сущности или пересылка из чужого канала.
    Возвращает описание найденной рекламы или None.
    """
    whitelist = _parse_whitelist(whitelist_raw)

    # 1. Пересылка из внешнего Telegram-канала
    fwd_chat = getattr(message, "forward_from_chat", None)
    if fwd_chat and getattr(fwd_chat, "type", None) == ChatType.CHANNEL:
        label = f"t.me/{fwd_chat.username}" if getattr(fwd_chat, "username", None) else (getattr(fwd_chat, "title", "") or "channel")
        if not _is_whitelisted(label, whitelist):
            return f"пересылка из канала ({label})"

    fwd_origin = getattr(message, "forward_origin", None)
    if fwd_origin and getattr(fwd_origin, "type", None) == "channel":
        ch = getattr(fwd_origin, "chat", None)
        if ch:
            label = f"t.me/{ch.username}" if getattr(ch, "username", None) else (getattr(ch, "title", "") or "channel")
            if not _is_whitelisted(label, whitelist):
                return f"пересылка из канала ({label})"

    # 2. Встроенные URL / text_link в entities и caption_entities
    text = message.text or message.caption or ""
    entities = list(message.entities or []) + list(message.caption_entities or [])
    for ent in entities:
        if ent.type == "text_link" and ent.url:
            if not _is_whitelisted(ent.url, whitelist):
                return f"скрытая ссылка ({ent.url[:40]})"
        elif ent.type == "url" and text:
            url_str = text[ent.offset : ent.offset + ent.length]
            if url_str and not _is_whitelisted(url_str, whitelist):
                return f"ссылка ({url_str[:40]})"

    # 3. Регулярное выражение для текста/подписи
    if text:
        for m in _URL_RE.finditer(text):
            found = m.group(0)
            if not _is_whitelisted(found, whitelist):
                return f"ссылка ({found[:40]})"

    return None


def detect_stopword_match(text: str, stopwords: list[str]) -> tuple[str, str] | None:
    """
    Проверить текст на запрещённые стоп-слова (без учёта регистра, ё/е и латинских букв-двойников).
    Для префиксных правил вида «нах*» учитывается словарь безопасных исключений (находить, находка и т.д.).
    Возвращает кортеж (слово_из_сообщения, правило_стоп_слова) или None.
    """
    if not text or not stopwords:
        return None
    norm = text.lower().replace("ё", "е")
    orig_tokens = _WORD_RE.findall(text)
    norm_tokens = [normalize_token_for_antimat(t) for t in orig_tokens]

    for raw_sw in stopwords:
        sw = normalize_token_for_antimat(raw_sw.strip())
        if not sw:
            continue
        if sw.endswith("*") and len(sw) > 1:
            prefix = sw[:-1]
            for orig_t, norm_t in zip(orig_tokens, norm_tokens):
                if norm_t.startswith(prefix):
                    if is_safe_exception_word(norm_t):
                        continue
                    return orig_t, raw_sw.strip()
        elif " " in sw:
            if sw in norm:
                return raw_sw.strip(), raw_sw.strip()
        else:
            for orig_t, norm_t in zip(orig_tokens, norm_tokens):
                if norm_t == sw:
                    return orig_t, raw_sw.strip()
    return None


def detect_stopword_violation(text: str, stopwords: list[str]) -> str | None:
    """
    Проверить текст на запрещённые стоп-слова (без учёта регистра и ё/е).
    Поддерживает точные слова, фразы с пробелом и префиксный шаблон вида `слово*`.
    """
    match = detect_stopword_match(text, stopwords)
    return match[1] if match else None


class IsAutomodViolation(BaseFilter):
    """
    Фильтр срабатывает ТОЛЬКО при реальном нарушении Анти-рекламы или Стоп-слов.
    Обычные сообщения возвращают False и свободно проходят ко всем остальным роутерам!
    """

    async def __call__(
        self, message: Message, bot: Bot, db: Database, config: Config
    ) -> bool | dict[str, str]:
        if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
            return False
        if not message.from_user or message.from_user.is_bot:
            return False

        chat = await db.ensure_chat(message.chat.id, title=message.chat.title or "")
        anti_ad_on = bool(chat.get("anti_ad_enabled", 0))
        sw_on = bool(chat.get("stopwords_enabled", 0))
        if not anti_ad_on and not sw_on:
            return False

        # Владелец беседы, игроки с персональным иммунитетом и ранги >= automod_exempt_rank имеют иммунитет
        if await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
            return False
        member = await db.ensure_member(message.chat.id, message.from_user.id)
        if int(member.get("automod_exempt") or 0) == 1:
            return False
        exempt_lvl = int(chat.get("automod_exempt_rank", 1))
        rank = await get_effective_rank(bot, db, config, message.chat.id, message.from_user.id)
        if int(rank["level"]) >= exempt_lvl:
            return False

        if anti_ad_on:
            ad_hit = detect_ad_violation(message, str(chat.get("anti_ad_whitelist") or ""))
            if ad_hit:
                return {"automod_kind": "anti_ad", "automod_detail": ad_hit}

        if sw_on:
            text = message.text or message.caption or ""
            if text:
                stopwords = await db.list_stopwords(message.chat.id)
                sw_match = detect_stopword_match(text, stopwords)
                if sw_match:
                    matched_word, rule_word = sw_match
                    detail = (
                        f"«{matched_word}» (фильтр: {rule_word})"
                        if matched_word.lower() != rule_word.lower()
                        else f"«{matched_word}»"
                    )
                    return {"automod_kind": "stopwords", "automod_detail": detail}

        return False


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    IsAutomodViolation(),
)
async def on_automod_violation(
    message: Message,
    automod_kind: str,
    automod_detail: str,
    bot: Bot,
    db: Database,
) -> None:
    """Обработать нарушение Анти-рекламы или Стоп-слов согласно настройкам админ-панели."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    uid = message.from_user.id
    uname = message.from_user.full_name

    # 1. Всегда удаляем сообщение-нарушитель
    try:
        await message.delete()
    except TelegramAPIError:
        pass

    if automod_kind == "anti_ad":
        action = str(chat.get("anti_ad_action") or "delete")
        mute_sec = max(60, int(chat.get("anti_ad_mute_seconds") or 900))
        reason = f"Анти-реклама: {automod_detail}"
        title_badge = "🚫 <b>Анти-реклама</b>"
    else:
        action = str(chat.get("stopwords_action") or "delete")
        mute_sec = max(60, int(chat.get("stopwords_mute_seconds") or 900))
        reason = f"Запрещённое стоп-слово: {automod_detail}"
        title_badge = "🤬 <b>Стоп-слово</b>"

    u_link = user_mention(uid, uname)

    if action == "mute":
        until_ts = int(time.time()) + mute_sec
        try:
            await bot.restrict_chat_member(
                chat_id=message.chat.id,
                user_id=uid,
                permissions=_MUTE_PERMS,
                until_date=until_ts,
                use_independent_chat_permissions=True,
            )
        except TelegramAPIError:
            pass
        await db.add_punishment(
            chat_id=message.chat.id,
            user_id=uid,
            moderator_id=0,
            action="mute",
            reason=reason,
            duration_seconds=mute_sec,
            expires_at=until_ts,
            is_active=1,
        )
        await bot.send_message(
            chat_id=message.chat.id,
            text=(
                f"{title_badge}: сообщение {u_link} удалено, выдан автомут на "
                f"<b>{format_duration_ru(mute_sec)}</b>."
            ),
        )
        await send_moderation_log(
            bot,
            db,
            message.chat.id,
            admin_id=0,
            admin_name="Автомодерация",
            target_id=uid,
            target_name=uname,
            action_label="🔇 Автомут (Автомодерация)",
            duration_seconds=mute_sec,
            reason=reason,
        )
        return

    if action == "warn":
        member_row = await db.ensure_member(message.chat.id, uid)
        new_warns = int(member_row["warns_count"]) + 1
        max_warns = max(1, int(chat["max_warns"]))
        await db.add_punishment(
            chat_id=message.chat.id,
            user_id=uid,
            moderator_id=0,
            action="warn",
            reason=reason,
            duration_seconds=None,
            expires_at=None,
            is_active=0,
        )
        extra = ""
        if new_warns >= max_warns:
            await db.set_member_fields(message.chat.id, uid, warns_count=0)
            w_mute = int(chat["warn_mute_seconds"])
            until_ts = int(time.time()) + w_mute
            if chat["warn_action"] == "ban":
                try:
                    await bot.ban_chat_member(chat_id=message.chat.id, user_id=uid)
                except TelegramAPIError:
                    pass
                await db.add_punishment(
                    chat_id=message.chat.id,
                    user_id=uid,
                    moderator_id=0,
                    action="ban",
                    reason=f"Лимит предов ({max_warns}/{max_warns})",
                    duration_seconds=None,
                    expires_at=None,
                    is_active=1,
                )
                extra = "\n🔨 Достигнут лимит предов — автобан!"
            else:
                try:
                    await bot.restrict_chat_member(
                        chat_id=message.chat.id,
                        user_id=uid,
                        permissions=_MUTE_PERMS,
                        until_date=until_ts,
                        use_independent_chat_permissions=True,
                    )
                except TelegramAPIError:
                    pass
                await db.add_punishment(
                    chat_id=message.chat.id,
                    user_id=uid,
                    moderator_id=0,
                    action="mute",
                    reason=f"Лимит предов ({max_warns}/{max_warns})",
                    duration_seconds=w_mute,
                    expires_at=until_ts,
                    is_active=1,
                )
                extra = f"\n🔇 Достигнут лимит предов — автомут на <b>{format_duration_ru(w_mute)}</b>!"
        else:
            await db.set_member_fields(message.chat.id, uid, warns_count=new_warns)

        await bot.send_message(
            chat_id=message.chat.id,
            text=f"{title_badge}: сообщение {u_link} удалено, выдано предупреждение (<b>{new_warns}/{max_warns}</b>).{extra}",
        )
        await send_moderation_log(
            bot,
            db,
            message.chat.id,
            admin_id=0,
            admin_name="Автомодерация",
            target_id=uid,
            target_name=uname,
            action_label=f"⚠️ Автопред ({new_warns}/{max_warns})",
            reason=reason,
        )
        return

    # action == "delete"
    await bot.send_message(
        chat_id=message.chat.id,
        text=f"{title_badge}: сообщение {u_link} удалено. Пожалуйста, соблюдайте правила беседы!",
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=0,
        admin_name="Автомодерация",
        target_id=uid,
        target_name=uname,
        action_label="🗑 Автоудаление сообщения",
        reason=reason,
    )
