"""Гибкая система рангов (!ранги, !повысить, !понизить, !снять, !создать/переименовать/удалить/права ранга)."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.permissions import (
    can_act_on_target,
    get_effective_rank,
    get_effective_rank_level,
    get_telegram_chat_creator_id,
    has_permission,
    is_chat_owner,
)
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    CREATOR_RANK_LEVEL,
    MEMBER_RANK_LEVEL,
    PERMISSION_KEYS,
    PERMISSION_LABELS,
)
from utils.formatting import esc, user_mention

router = Router(name="ranks")


def _build_rank_perms_keyboard(chat_id: int, rank: dict) -> InlineKeyboardMarkup:
    level = int(rank["level"])
    rows: list[list[InlineKeyboardButton]] = []
    for perm_key in PERMISSION_KEYS:
        enabled = bool(rank.get(perm_key, 0))
        mark = "✅" if enabled else "❌"
        label = PERMISSION_LABELS[perm_key]
        rows.append([
            InlineKeyboardButton(
                text=f"{mark} {label}",
                callback_data=f"rperm:{chat_id}:{level}:{perm_key}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="✖️ Закрыть", callback_data=f"rperm_close:{chat_id}")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _format_rank_perms_text(rank: dict) -> str:
    return (
        f"⚙️ <b>Настройка прав ранга</b>\n\n"
        f"{esc(rank['emoji'])} <b>{esc(rank['name'])}</b> (уровень <code>{rank['level']}</code>)\n\n"
        "Нажимайте на пункты ниже, чтобы включать или отключать полномочия этого ранга:"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ранги", "список рангов"),
)
async def cmd_ranks_list(message: Message, db: Database) -> None:
    """Показать список всех рангов беседы."""
    ranks = await db.get_ranks(message.chat.id, ascending=False)
    lines = ["🎖 <b>Иерархия рангов беседы SchoolVips</b>\n"]
    for r in ranks:
        lvl = int(r["level"])
        emoji = esc(r["emoji"])
        name = esc(r["name"])
        if lvl == CREATOR_RANK_LEVEL:
            lines.append(f"{emoji} <b>[{lvl}] {name}</b> — <i>только владелец беседы (полный доступ)</i>")
        elif lvl == MEMBER_RANK_LEVEL:
            lines.append(f"{emoji} <b>[{lvl}] {name}</b> — <i>базовый ранг участника</i>")
        else:
            enabled = [
                PERMISSION_LABELS[k].split(" (")[0].lower()
                for k in PERMISSION_KEYS
                if r.get(k)
            ]
            perms_str = ", ".join(enabled) if enabled else "без админ-прав"
            lines.append(f"{emoji} <b>[{lvl}] {name}</b>\n   └ <i>{esc(perms_str)}</i>")

    lines.append(
        "\n📌 <i>Владелец может гибко настраивать ранги: "
        "<code>!создать ранг</code>, <code>!переименовать ранг</code>, "
        "<code>!права ранга</code>, <code>!удалить ранг</code> или через <code>!панель</code>.</i>"
    )
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("кто админ", "админы", "персонал", "стафф"),
)
async def cmd_staff_list(message: Message, bot: Bot, db: Database) -> None:
    """Список администрации беседы по рангам (как !кто админ в Iris)."""
    creator_id = await get_telegram_chat_creator_id(bot, db, message.chat.id)
    creator_rank = await db.get_rank(message.chat.id, CREATOR_RANK_LEVEL)
    staff = await db.get_staff_members(message.chat.id)

    lines = ["🛡 <b>Администрация беседы SchoolVips</b>\n"]

    # Блок Создателя (Владельца беседы)
    c_emoji = esc(creator_rank["emoji"]) if creator_rank else "👑"
    c_name = esc(creator_rank["name"]) if creator_rank else "Создатель"
    lines.append(f"{c_emoji} <b>{c_name}:</b>")
    if creator_id:
        creator_user = await db.get_user(creator_id)
        name_display = creator_user["full_name"] if creator_user else f"ID {creator_id}"
        lines.append(f"  • {user_mention(creator_id, name_display)}")
    else:
        lines.append("  • <i>Владелец беседы (Telegram)</i>")

    # Остальной персонал сгруппированный по рангу
    grouped: dict[int, list[dict]] = {}
    for row in staff:
        if creator_id and int(row["user_id"]) == creator_id:
            continue
        lvl = int(row["rank_level"])
        grouped.setdefault(lvl, []).append(row)

    if grouped:
        for lvl in sorted(grouped.keys(), reverse=True):
            items = grouped[lvl]
            r_emoji = esc(items[0]["rank_emoji"] or "⭐️")
            r_name = esc(items[0]["rank_name"] or f"Ранг {lvl}")
            lines.append(f"\n{r_emoji} <b>{r_name} [{lvl}]:</b>")
            for item in items:
                uid = int(item["user_id"])
                uname = item["full_name"] or f"ID {uid}"
                lines.append(f"  • {user_mention(uid, uname)}")
    else:
        lines.append("\n<i>Другие модераторы пока не назначены.</i>")

    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("создать ранг", "+ранг"),
)
async def cmd_create_rank(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Создать новый кастомный ранг (только владелец беседы)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Создавать и редактировать структуру рангов может только владелец беседы.")
        return

    parts = cmd_args.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[0].lstrip("-").isdigit():
        await message.reply(
            "📝 <b>Использование:</b> <code>!создать ранг &lt;уровень 1-99&gt; &lt;название&gt;</code>\n"
            "<b>Пример:</b> <code>!создать ранг 5 Куратор JB</code>"
        )
        return

    level = int(parts[0])
    name = parts[1].strip()

    if level == CREATOR_RANK_LEVEL:
        await message.reply("❌ Уровень 100 зарезервирован исключительно за рангом Создателя (владельца беседы)!")
        return
    if not (1 <= level <= 99):
        await message.reply("❌ Уровень кастомного ранга должен быть от <b>1</b> до <b>99</b>.")
        return
    if len(name) > 40:
        await message.reply("❌ Название ранга слишком длинное (максимум 40 символов).")
        return

    rank = await db.upsert_rank(message.chat.id, level, name, emoji="⭐️")
    await message.reply(
        f"✅ Ранг {esc(rank['emoji'])} <b>{esc(rank['name'])}</b> (уровень <code>{level}</code>) создан!\n"
        f"Настройте его права командой <code>!права ранга {level}</code> или кнопками ниже:",
        reply_markup=_build_rank_perms_keyboard(message.chat.id, rank),
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("переименовать ранг", "изменить ранг"),
)
async def cmd_rename_rank(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Переименовать существующий ранг (только владелец беседы)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Переименовывать ранги может только владелец беседы.")
        return

    parts = cmd_args.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        await message.reply(
            "📝 <b>Использование:</b> <code>!переименовать ранг &lt;уровень&gt; &lt;новое название&gt;</code>\n"
            "<b>Пример:</b> <code>!переименовать ранг 2 Старший надзиратель</code>\n"
            "Посмотреть уровни рангов: <code>!ранги</code>"
        )
        return

    level = int(parts[0])
    new_name = parts[1].strip()
    if len(new_name) > 40:
        await message.reply("❌ Название ранга не может быть длиннее 40 символов.")
        return

    ok = await db.rename_rank(message.chat.id, level, new_name)
    if not ok:
        await message.reply(f"❌ Ранг с уровнем <code>{level}</code> не найден. Смотрите <code>!ранги</code>.")
        return

    await message.reply(
        f"✅ Ранг уровня <code>{level}</code> переименован в <b>{esc(new_name)}</b>!"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("значок ранга", "эмодзи ранга", "иконка ранга", "смайлик ранга"),
)
async def cmd_set_rank_emoji(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Установить значок/смайлик рядом с названием ЛЮБОГО ранга, включая Создателя (100)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Менять значки рангов может только владелец беседы.")
        return

    parts = cmd_args.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        await message.reply(
            "🎨 <b>Установка значка (смайлика) рядом с рангом</b>\n\n"
            "<b>Использование:</b> <code>!значок ранга &lt;уровень&gt; &lt;смайлик&gt;</code>\n"
            "<b>Примеры:</b>\n"
            "• <code>!значок ранга 100 🩷</code> — поставить розовое сердечко для ранга Создатель\n"
            "• <code>!значок ранга 2 🔥</code> — изменить значок Модератора\n\n"
            "<i>Посмотреть уровни рангов: <code>!ранги</code> • Также доступно в <code>!панель</code> → Ранги.</i>"
        )
        return

    level = int(parts[0])
    new_emoji = parts[1].strip()
    if not new_emoji or len(new_emoji) > 16:
        await message.reply("❌ Укажите 1–2 смайлика (до 16 символов).")
        return

    ok = await db.update_rank_emoji(message.chat.id, level, new_emoji)
    if not ok:
        await message.reply(f"❌ Ранг с уровнем <code>{level}</code> не найден. Смотрите <code>!ранги</code>.")
        return

    rank = await db.get_rank(message.chat.id, level)
    r_name = esc(rank["name"]) if rank else f"Ранг {level}"
    await message.reply(
        f"✅ Значок ранга обновлён! Теперь ранг уровня <code>{level}</code> отображается как:\n"
        f"{esc(new_emoji)} <b>{r_name}</b>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("удалить ранг", "-ранг"),
)
async def cmd_delete_rank(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Удалить кастомный ранг (только владелец беседы; 0 и 100 удалить нельзя)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Удалять ранги может только владелец беседы.")
        return

    arg = cmd_args.strip()
    if not arg.isdigit():
        await message.reply(
            "📝 <b>Использование:</b> <code>!удалить ранг &lt;уровень&gt;</code>\n"
            "Посмотреть уровни: <code>!ранги</code>"
        )
        return

    level = int(arg)
    if level in (MEMBER_RANK_LEVEL, CREATOR_RANK_LEVEL):
        await message.reply("❌ Нельзя удалить базовый ранг участника (0) или ранг Создателя (100).")
        return

    ok = await db.delete_rank(message.chat.id, level)
    if not ok:
        await message.reply(f"❌ Ранг с уровнем <code>{level}</code> не найден.")
        return

    await message.reply(
        f"🗑 Ранг уровня <code>{level}</code> удалён. Участники с этим рангом переведены на ближайший нижестоящий ранг."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("права ранга", "настроить ранг"),
)
async def cmd_rank_permissions(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Интерактивная настройка полномочий ранга (только владелец беседы)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Настраивать права рангов может только владелец беседы.")
        return

    arg = cmd_args.strip()
    if not arg.isdigit():
        await message.reply(
            "📝 <b>Использование:</b> <code>!права ранга &lt;уровень&gt;</code>\n"
            "<b>Пример:</b> <code>!права ранга 2</code>"
        )
        return

    level = int(arg)
    if level == CREATOR_RANK_LEVEL:
        await message.reply("👑 Ранг Создателя всегда обладает полными правами и не ограничивается.")
        return
    if level == MEMBER_RANK_LEVEL:
        await message.reply("👤 Базовый ранг участника (0) не имеет административных прав.")
        return

    rank = await db.get_rank(message.chat.id, level)
    if not rank:
        await message.reply(f"❌ Ранг с уровнем <code>{level}</code> не найден. Смотрите <code>!ранги</code>.")
        return

    await message.reply(
        _format_rank_perms_text(rank),
        reply_markup=_build_rank_perms_keyboard(message.chat.id, rank),
    )


@router.callback_query(F.data.startswith("rperm:"))
async def cb_toggle_rank_perm(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        return
    chat_id = int(parts[1])
    level = int(parts[2])
    perm_key = parts[3]

    if not await is_chat_owner(bot, db, config, chat_id, callback.from_user.id):
        await callback.answer("❌ Только владелец беседы может изменять права рангов!", show_alert=True)
        return

    new_state = await db.toggle_rank_permission(chat_id, level, perm_key)
    if new_state is None:
        await callback.answer("❌ Не удалось изменить это право.", show_alert=True)
        return

    rank = await db.get_rank(chat_id, level)
    if rank:
        try:
            await callback.message.edit_text(
                _format_rank_perms_text(rank),
                reply_markup=_build_rank_perms_keyboard(chat_id, rank),
            )
        except TelegramBadRequest:
            pass
    await callback.answer("Право включено ✅" if new_state else "Право отключено ❌")


@router.callback_query(F.data.startswith("rperm_close:"))
async def cb_close_rank_perm(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    chat_id = int(callback.data.split(":")[1])
    if not await is_chat_owner(bot, db, config, chat_id, callback.from_user.id):
        await callback.answer("❌ Только владелец может закрыть это меню.", show_alert=True)
        return
    try:
        await callback.message.delete()
    except TelegramBadRequest:
        await callback.message.edit_text("✅ Настройка прав завершена.")
    await callback.answer()


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("повысить", "назначить"),
)
async def cmd_promote(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Повысить участника на следующий ранг или на указанный уровень."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_manage_ranks"
    ):
        await message.reply("❌ У вас нет права назначать и повышать ранги.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "📝 Ответьте на сообщение участника или укажите <code>@username</code>.\n"
            "<b>Пример:</b> <code>!повысить</code> (ответом) или <code>!повысить @user 2</code>"
        )
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    actor_level = await get_effective_rank_level(
        bot, db, config, message.chat.id, message.from_user.id
    )
    current_level = await get_effective_rank_level(
        bot, db, config, message.chat.id, target.user_id
    )
    ranks = await db.get_ranks(message.chat.id, ascending=True)
    assignable_levels = [
        int(r["level"])
        for r in ranks
        if MEMBER_RANK_LEVEL <= int(r["level"]) < CREATOR_RANK_LEVEL
    ]

    if rest.strip():
        token = rest.strip().split()[0]
        if not token.isdigit():
            await message.reply("❌ Укажите числовой уровень ранга. Список рангов: <code>!ранги</code>")
            return
        desired_level = int(token)
        if desired_level >= CREATOR_RANK_LEVEL:
            await message.reply(
                "👑 <b>Ранг Создателя может иметь исключительно владелец данной беседы!</b>\n"
                "Назначить его другому пользователю невозможно."
            )
            return
        if desired_level not in assignable_levels:
            await message.reply(
                f"❌ Ранг уровня <code>{desired_level}</code> не существует. Смотрите <code>!ранги</code>."
            )
            return
        if desired_level >= actor_level:
            await message.reply("❌ Нельзя выдать ранг, равный вашему или выше вашего.")
            return
        new_level = desired_level
    else:
        higher = [lvl for lvl in assignable_levels if current_level < lvl < actor_level]
        if not higher:
            await message.reply(
                "❌ Выше повысить нельзя (достигнут максимальный доступный для выдачи ранг)."
            )
            return
        new_level = higher[0]

    await db.set_member_fields(message.chat.id, target.user_id, rank_level=new_level)
    rank = await db.get_rank(message.chat.id, new_level)
    r_emoji = esc(rank["emoji"]) if rank else "⭐️"
    r_name = esc(rank["name"]) if rank else f"Ранг {new_level}"

    await message.reply(
        f"⬆️ {user_mention(target.user_id, target.full_name)} назначен на ранг "
        f"{r_emoji} <b>{r_name}</b> (уровень <code>{new_level}</code>)!\n"
        f"👤 Назначил: {user_mention(message.from_user.id, message.from_user.full_name)}"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("понизить"),
)
async def cmd_demote(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Понизить участника на ранг ниже."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_manage_ranks"
    ):
        await message.reply("❌ У вас нет права изменять ранги.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code>.")
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    current_level = await get_effective_rank_level(
        bot, db, config, message.chat.id, target.user_id
    )
    if current_level <= MEMBER_RANK_LEVEL:
        await message.reply("ℹ️ У участника уже базовый ранг (0).")
        return

    ranks = await db.get_ranks(message.chat.id, ascending=True)
    lower_levels = [int(r["level"]) for r in ranks if int(r["level"]) < current_level]

    if rest.strip() and rest.strip().split()[0].isdigit():
        desired = int(rest.strip().split()[0])
        if desired not in lower_levels:
            await message.reply("❌ Укажите существующий более низкий уровень ранга (<code>!ранги</code>).")
            return
        new_level = desired
    else:
        new_level = lower_levels[-1] if lower_levels else MEMBER_RANK_LEVEL

    await db.set_member_fields(message.chat.id, target.user_id, rank_level=new_level)
    rank = await db.get_rank(message.chat.id, new_level)
    r_emoji = esc(rank["emoji"]) if rank else "👤"
    r_name = esc(rank["name"]) if rank else "Участник"

    await message.reply(
        f"⬇️ {user_mention(target.user_id, target.full_name)} понижен до ранга "
        f"{r_emoji} <b>{r_name}</b> (уровень <code>{new_level}</code>)."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("снять ранг", "снять"),
    ~F.text.func(lambda t: t.strip().lower().startswith("!снять пред")),
)
async def cmd_strip_rank(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Снять все модераторские ранги с участника (вернуть уровень 0)."""
    if not message.from_user:
        return

    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_manage_ranks"
    ):
        await message.reply("❌ У вас нет права снимать ранги.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code>.")
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    await db.set_member_fields(message.chat.id, target.user_id, rank_level=MEMBER_RANK_LEVEL)
    base_rank = await db.get_rank(message.chat.id, MEMBER_RANK_LEVEL)
    r_name = esc(base_rank["name"]) if base_rank else "Участник"

    await message.reply(
        f"🔻 С участника {user_mention(target.user_id, target.full_name)} снят админ-ранг.\n"
        f"Текущий ранг: <b>{r_name}</b>."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ранг"),
)
async def cmd_show_rank(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Показать ранг свой или указанного участника."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name

    rank = await get_effective_rank(bot, db, config, message.chat.id, uid)
    await message.reply(
        f"🎖 Ранг {user_mention(uid, uname)}: "
        f"{esc(rank['emoji'])} <b>{esc(rank['name'])}</b> (уровень <code>{rank['level']}</code>)"
    )
