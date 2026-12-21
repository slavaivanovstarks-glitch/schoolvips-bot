"""Мониторинг серверов Counter-Strike 1.6: +сервер IP (владелец), -сервер, !сервер (онлайн и игроки)."""

from __future__ import annotations

import asyncio
import re
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.a2s import ServerStatus, parse_server_address, query_cs16_server
from services.permissions import is_chat_owner
from utils.command_filter import PrefixCommand
from utils.formatting import esc, format_playtime, progress_bar

router = Router(name="servers")

PLAYERS_PER_PAGE = 15
_REFRESH_COOLDOWN: dict[tuple[int, int], float] = {}  # (chat_id, message_id) -> monotonic
_BARE_SERVER_RE = re.compile(r"^сервер(?:\s+(\d+))?$", re.IGNORECASE)


def _render_server_status(
    servers: list[dict],
    statuses: list[ServerStatus],
    selected_idx: int,
    chat_id: int,
    player_page: int = 0,
) -> tuple[str, InlineKeyboardMarkup]:
    selected_idx = max(0, min(selected_idx, len(servers) - 1))
    srv = servers[selected_idx]
    st = statuses[selected_idx]

    addr = f"{srv['host']}:{srv['port']}"
    display_custom = srv["custom_name"].strip()

    lines: list[str] = []
    if st.online and st.info is not None:
        info = st.info
        title = info.name or display_custom or f"Сервер CS 1.6 #{selected_idx + 1}"
        bar = progress_bar(info.players_count, info.max_players, length=10)
        pct = int((info.players_count / info.max_players) * 100) if info.max_players > 0 else 0
        ping_str = f" • 📶 {st.ping_ms} мс" if st.ping_ms is not None else ""
        lock_str = " 🔒" if info.password_protected else ""

        lines.append(f"🟢 <b>{esc(title)}</b>{lock_str}")
        if display_custom and display_custom.lower() != title.lower():
            lines.append(f"🏷 <i>{esc(display_custom)}</i>")
        lines.append(f"🌐 IP: <code>{esc(addr)}</code>  <i>(нажмите, чтобы скопировать)</i>")
        lines.append(f"🗺 Карта: <code>{esc(info.map_name or 'неизвестно')}</code>{ping_str}")
        lines.append(
            f"👥 Онлайн: <b>{info.players_count} / {info.max_players}</b> "
            f"<code>[{bar}]</code> {pct}%"
        )

        # Список игроков с пагинацией
        players = st.players
        total_pages = max(1, (len(players) + PLAYERS_PER_PAGE - 1) // PLAYERS_PER_PAGE)
        player_page = max(0, min(player_page, total_pages - 1))

        if players:
            chunk = players[player_page * PLAYERS_PER_PAGE : (player_page + 1) * PLAYERS_PER_PAGE]
            lines.append(f"\n📋 <b>Игроки на сервере ({len(players)}):</b>")
            start_i = player_page * PLAYERS_PER_PAGE + 1
            for i, p in enumerate(chunk, start=start_i):
                ptime = format_playtime(p.duration)
                lines.append(
                    f"<code>{i:>2}.</code> <b>{esc(p.name)}</b> — "
                    f"🎯 {p.score} • ⏱ {ptime}"
                )
            if total_pages > 1:
                lines.append(f"<i>Страница игроков {player_page + 1}/{total_pages}</i>")
        elif info.players_count == 0:
            lines.append("\n😴 <i>На сервере сейчас никого нет — заходи первым!</i>")
        else:
            lines.append(
                "\nℹ️ <i>Список имён игроков временно скрыт сервером или анти-DDoS защитой.</i>"
            )
    else:
        title = display_custom or f"Сервер CS 1.6 #{selected_idx + 1}"
        total_pages = 1
        lines.append(f"🔴 <b>{esc(title)}</b>")
        lines.append(f"🌐 IP: <code>{esc(addr)}</code>")
        lines.append(f"⚠️ Статус: <b>Не в сети / не отвечает</b>")
        if st.error:
            lines.append(f"<i>{esc(st.error)}</i>")

    # Если серверов больше одного (в SchoolVips 2 сервера!) — сводка остальных серверов
    if len(servers) > 1:
        lines.append("\n📡 <b>Все серверы проекта:</b>")
        for idx, (s, s_st) in enumerate(zip(servers, statuses)):
            marker = "▶️" if idx == selected_idx else "•"
            if s_st.online and s_st.info:
                sname = s["custom_name"] or s_st.info.name or f"Сервер #{idx + 1}"
                short = sname[:30] + ("…" if len(sname) > 30 else "")
                lines.append(
                    f"{marker} <b>#{idx + 1}</b> 🟢 {esc(short)} — "
                    f"<b>{s_st.info.players_count}/{s_st.info.max_players}</b> "
                    f"(<code>{esc(s_st.info.map_name)}</code>)"
                )
            else:
                sname = s["custom_name"] or f"{s['host']}:{s['port']}"
                lines.append(f"{marker} <b>#{idx + 1}</b> 🔴 {esc(sname)} — <i>офлайн</i>")

    # Кнопки управления
    kb_rows: list[list[InlineKeyboardButton]] = []

    if len(servers) > 1:
        switch_row: list[InlineKeyboardButton] = []
        for idx, (s, s_st) in enumerate(zip(servers, statuses)):
            dot = "🟢" if s_st.online else "🔴"
            cnt = f" ({s_st.info.players_count}/{s_st.info.max_players})" if (s_st.online and s_st.info) else ""
            active_mark = "• " if idx == selected_idx else ""
            switch_row.append(
                InlineKeyboardButton(
                    text=f"{active_mark}{dot} #{idx + 1}{cnt}",
                    callback_data=f"srv:show:{chat_id}:{idx}:0",
                )
            )
            if len(switch_row) == 2:
                kb_rows.append(switch_row)
                switch_row = []
        if switch_row:
            kb_rows.append(switch_row)

    if st.online and total_pages > 1:
        pnav: list[InlineKeyboardButton] = []
        if player_page > 0:
            pnav.append(
                InlineKeyboardButton(
                    text="◀️ Игроки",
                    callback_data=f"srv:show:{chat_id}:{selected_idx}:{player_page - 1}",
                )
            )
        if player_page + 1 < total_pages:
            pnav.append(
                InlineKeyboardButton(
                    text="Игроки ▶️",
                    callback_data=f"srv:show:{chat_id}:{selected_idx}:{player_page + 1}",
                )
            )
        if pnav:
            kb_rows.append(pnav)

    kb_rows.append([
        InlineKeyboardButton(
            text="🔄 Обновить онлайн",
            callback_data=f"srv:ref:{chat_id}:{selected_idx}:{player_page}",
        )
    ])

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "добавить сервер",
        exact_prefix_forms=("+сервер", "!+сервер"),
    ),
)
async def cmd_add_server(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """+сервер IP[:PORT] [название] — добавить игровой сервер CS 1.6 (только владелец беседы)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Добавлять игровые серверы CS 1.6 может только владелец беседы!")
        return

    raw = cmd_args.strip()
    if raw.lower().startswith("connect "):
        raw = raw[8:].strip()

    if not raw:
        await message.reply(
            "🖥 <b>Добавление сервера CS 1.6</b>\n\n"
            "<b>Использование:</b> <code>+сервер IP:PORT [опциональное название]</code>\n"
            "<b>Примеры:</b>\n"
            "• <code>+сервер 46.174.50.100:27015</code>\n"
            "• <code>+сервер 46.174.50.100:27015 [JB] ПОБЕГ ИЗ ШКОЛЫ 12+</code>\n\n"
            "<i>Если порт не указан, используется стандартный порт CS 1.6 — 27015.</i>"
        )
        return

    parsed = parse_server_address(raw)
    if not parsed:
        await message.reply(
            "❌ Некорректный адрес сервера! Укажите IP или домен, например:\n"
            "<code>+сервер 46.174.50.100:27015</code>"
        )
        return

    host, port = parsed
    tokens = raw.split(maxsplit=1)
    custom_name = tokens[1].strip() if len(tokens) > 1 else ""

    srv, created = await db.add_server(
        chat_id=message.chat.id,
        host=host,
        port=port,
        custom_name=custom_name,
        added_by=message.from_user.id,
    )

    wait_msg = await message.reply(f"🔍 Проверяю связь с сервером <code>{esc(host)}:{port}</code>...")
    status = await query_cs16_server(host, port, timeout=config.a2s_timeout)

    action_label = "добавлен" if created else "обновлён"
    if status.online and status.info:
        await wait_msg.edit_text(
            f"✅ <b>Сервер CS 1.6 успешно {action_label}!</b>\n\n"
            f"🖥 Название: <b>{esc(status.info.name or custom_name or host)}</b>\n"
            f"🌐 IP: <code>{esc(host)}:{port}</code>\n"
            f"🗺 Карта: <code>{esc(status.info.map_name)}</code>\n"
            f"👥 Текущий онлайн: <b>{status.info.players_count}/{status.info.max_players}</b>\n\n"
            f"Теперь участники могут проверять онлайн командой <code>!сервер</code>!"
        )
    else:
        await wait_msg.edit_text(
            f"✅ Сервер <code>{esc(host)}:{port}</code> {action_label} в список (ID #{srv['id']}), "
            f"но сейчас он не ответил на A2S-запрос.\n"
            f"⚠️ <i>{esc(status.error or 'Проверьте IP/порт или статус сервера.')}</i>\n\n"
            f"Проверить онлайн позже: <code>!сервер</code>"
        )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "удалить сервер",
        exact_prefix_forms=("-сервер", "!-сервер"),
    ),
)
async def cmd_remove_server(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """-сервер <номер или IP> — удалить сервер CS 1.6 (только владелец)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Удалять серверы может только владелец беседы.")
        return

    q = cmd_args.strip()
    if not q:
        servers = await db.list_servers(message.chat.id)
        if not servers:
            await message.reply("ℹ️ В беседе ещё нет добавленных серверов.")
            return
        lines = ["🗑 Укажите номер или IP сервера для удаления (например <code>-сервер 1</code>):\n"]
        for i, s in enumerate(servers, start=1):
            label = f" — {esc(s['custom_name'])}" if s["custom_name"] else ""
            lines.append(f"{i}. <code>{esc(s['host'])}:{s['port']}</code>{label}")
        await message.reply("\n".join(lines))
        return

    srv = await db.get_server_by_query(message.chat.id, q)
    if not srv:
        await message.reply("❌ Сервер не найден. Посмотрите список командой <code>!сервер</code>.")
        return

    await db.remove_server(message.chat.id, int(srv["id"]))
    await message.reply(
        f"🗑 Сервер <code>{esc(srv['host'])}:{srv['port']}</code> удалён из мониторинга."
    )


async def _send_server_status(
    message: Message, cmd_args: str, db: Database, config: Config
) -> None:
    servers = await db.list_servers(message.chat.id)
    if not servers:
        await message.reply(
            "🖥 Серверы CS 1.6 ещё не добавлены в эту беседу.\n"
            "Владелец может добавить сервер командой: <code>+сервер IP:PORT</code>"
        )
        return

    selected_idx = 0
    if cmd_args.strip().isdigit():
        req = int(cmd_args.strip())
        if 1 <= req <= len(servers):
            selected_idx = req - 1

    loading = await message.reply("📡 Опрашиваю серверы CS 1.6 SchoolVips...")
    statuses = await asyncio.gather(
        *(query_cs16_server(s["host"], int(s["port"]), timeout=config.a2s_timeout) for s in servers)
    )
    text, kb = _render_server_status(
        servers, list(statuses), selected_idx=selected_idx, chat_id=message.chat.id, player_page=0
    )
    try:
        await loading.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("сервер", "серверы", "онлайн", "server"),
)
async def cmd_server_status(message: Message, cmd_args: str, db: Database, config: Config) -> None:
    """!сервер [номер] — показать текущий онлайн, название и список игроков CS 1.6."""
    await _send_server_status(message, cmd_args, db, config)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    F.text.func(lambda t: bool(_BARE_SERVER_RE.match((t or "").strip()))),
)
async def cmd_bare_server_status(message: Message, db: Database, config: Config) -> None:
    """Опрос онлайна по слову «сервер» (в любом регистре, без знака !)."""
    m = _BARE_SERVER_RE.match((message.text or "").strip())
    arg = m.group(1) if (m and m.group(1)) else ""
    await _send_server_status(message, arg, db, config)


@router.callback_query(F.data.startswith("srv:"))
async def cb_server_view(callback: CallbackQuery, db: Database, config: Config) -> None:
    if not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 5:
        return

    mode = parts[1]
    chat_id = int(parts[2])
    selected_idx = int(parts[3])
    player_page = int(parts[4])

    # Антифлуд на кнопку обновления (5 сек на сообщение)
    if mode == "ref":
        key = (chat_id, callback.message.message_id)
        now = time.monotonic()
        last = _REFRESH_COOLDOWN.get(key, 0.0)
        if now - last < 5.0:
            await callback.answer("⏳ Подождите пару секунд перед повторным обновлением.", show_alert=False)
            return
        _REFRESH_COOLDOWN[key] = now

    servers = await db.list_servers(chat_id)
    if not servers:
        await callback.answer("Серверы не найдены.", show_alert=True)
        return

    await callback.answer("📡 Обновляю данные с сервера...")
    statuses = await asyncio.gather(
        *(query_cs16_server(s["host"], int(s["port"]), timeout=config.a2s_timeout) for s in servers)
    )
    text, kb = _render_server_status(
        servers, list(statuses), selected_idx=selected_idx, chat_id=chat_id, player_page=player_page
    )
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
