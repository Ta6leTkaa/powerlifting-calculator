from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.deep_linking import create_start_link

from powerlifting_bot.competitions import (
    EDITABLE_STATUSES,
    Competitions,
    allowed_formulas,
    result_fields,
    score,
)
from powerlifting_bot.db.models import CompetitionEntry
from powerlifting_bot.domain.movements import CATEGORIES
from powerlifting_bot.domain.scoring import FORMULAS
from powerlifting_bot.domain.wilks import parse_weight, wilks

from .handlers import buttons, category_keyboard, kg, replace_panel, start

router = Router()
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")

STATUSES = {
    "joined_pending": "Вступление на проверке",
    "admitted": "Можно подать результат",
    "submitted": "Результат на проверке",
    "returned": "Нужно исправить результат",
    "approved": "Результат подтверждён",
}
FIELDS = {
    "bodyweight": "Масса тела",
    "squat": "Присед",
    "bench": "Жим",
    "deadlift": "Тяга",
}


form_input = (
    F.text
    & ~F.text.startswith("/")
    & ~F.text.in_({"Записать результат", "Записать жим", "История", "Профиль", "Соревнования"})
)


class Form(StatesGroup):
    title = State()
    day = State()
    discipline = State()
    scoring = State()
    edit_details = State()
    weights = State()
    comment = State()


def competition_scoring_keyboard(prefix, movement):
    return buttons([(FORMULAS[key], f"{prefix}{key}") for key in allowed_formulas(movement)])


def result_text(entry, formula, movement):
    lines = [f"{FIELDS[key]}: {kg(getattr(entry, key))} кг" for key in result_fields(movement)]
    if movement == "total":
        lines.append(f"Сумма: {kg(entry.total)} кг")
    lines.append(f"Баллы: {score(entry, formula, movement):.2f} {FORMULAS[formula]}")
    return "\n".join(lines)


def preview_entry(values, sex):
    lifts = dict.fromkeys(("squat", "bench", "deadlift"), 0)
    lifts.update({key: parse_weight(value) for key, value in values.items()})
    return CompetitionEntry(sex=sex, **lifts)


def pager(rows, page, prefix):
    nav = []
    if page:
        nav.append(("← Назад", f"{prefix}:{page - 1}"))
    if len(rows) > 8:
        nav.append(("Далее →", f"{prefix}:{page + 1}"))
    return [nav] if nav else []


async def listing(message, competitions, user, page=0):
    rows = await competitions.events(user.id, page)
    keys = [[(event.title, f"comp:open:{event.id}")] for event, _ in rows[:8]]
    await message.answer(
        "Соревнования" if rows else "У тебя пока нет соревнований на этой странице.",
        reply_markup=buttons(
            *keys, *pager(rows, page, "comp:list"), [("Создать соревнование", "comp:new")]
        ),
    )


async def card(message, competitions, user, event_id, *, edit=False):
    event, entry = await competitions.access(user.id, event_id)
    text = f"{event.title}\n{CATEGORIES[event.movement]} · {event.performed_on:%d.%m.%Y} · {FORMULAS[event.scoring]}"
    keys = []
    if event.organizer_id == user.id:
        link = await create_start_link(message.bot, f"comp_{event.invite}")
        text += f"\n\nПриглашение для участников\n{link}"
        keys.extend(
            [
                [("Проверить заявки", f"comp:review:{event.id}:0")],
                [("Настройки соревнования", f"comp:settings:{event.id}")],
            ]
        )
        if entry is None:
            keys.append([("Участвовать", f"comp:enroll:{event.id}")])
    if entry is not None:
        text += f"\n\n{STATUSES[entry.status]}"
        if entry.comment:
            text += f"\nКомментарий организатора: {entry.comment}"
        if entry.bodyweight is not None:
            text += "\n\n" + result_text(entry, event.scoring, event.movement)
        if entry.previous_result is not None:
            text += "\n\nВ таблице пока отображается предыдущий подтверждённый результат."
        if entry.status in EDITABLE_STATUSES:
            label = "Подать результат" if entry.status == "admitted" else "Обновить результат"
            keys.append([(label, f"comp:submit:{event.id}")])
    if entry is None or entry.status != "joined_pending":
        keys.append([("Таблица результатов", f"comp:board:{event.id}:0")])
    keys.append([("← Соревнования", "comp:list:0")])
    if edit:
        await replace_panel(message.bot, message.chat.id, message.message_id, text, buttons(*keys))
    else:
        await message.answer(text, reply_markup=buttons(*keys))


async def settings_panel(message, competitions, user, event_id, *, panel_id=None):
    event, _ = await competitions.access(user.id, event_id)
    if event.organizer_id != user.id:
        raise ValueError("Настройки доступны организатору.")
    link = await create_start_link(message.bot, f"comp_{event.invite}")
    await replace_panel(
        message.bot,
        message.chat.id,
        panel_id or message.message_id,
        f"Настройки соревнования\n\n{event.title} · {event.performed_on:%d.%m.%Y}"
        f"\nФормула: {FORMULAS[event.scoring]}\n\nСсылка для участников\n{link}",
        buttons(
            [
                ("Изменить название", f"comp:rename:{event.id}"),
                ("Изменить дату", f"comp:redate:{event.id}"),
            ],
            [("Изменить формулу", f"comp:scoring:{event.id}")],
            [("Заменить ссылку", f"comp:rotate:{event.id}")],
            [("← К соревнованию", f"comp:reviewback:{event.id}")],
        ),
    )


@router.message(CommandStart(deep_link=True, magic=F.args.startswith("comp_")))
async def invitation(message, command, state, service):
    token = command.args.removeprefix("comp_")
    user = await service.user(message.from_user.id)
    if user is None:
        await start(message, state, service)
        await state.update_data(competition_invite=token)
        return
    await state.clear()
    competitions = Competitions(service.sessions)
    try:
        event_id = await competitions.join(user.id, token)
        await card(message, competitions, user, event_id)
    except ValueError as error:
        await message.answer(str(error))


@router.message(Command("competitions"))
@router.message(F.text == "Соревнования")
async def open_competitions(message, state, service):
    await state.clear()
    user = await service.user(message.from_user.id)
    if user is None:
        await message.answer("Сначала создай профиль через /start.")
        return
    await listing(message, Competitions(service.sessions), user)


async def edit_result_panel(message, draft, sex):
    preview = preview_entry(draft["values"], sex)
    keys = [[(FIELDS[key], f"comp:field:{key}")] for key in result_fields(draft["movement"])]
    if draft["values"] != draft["original"] or draft["returned"]:
        keys.append([("Отправить на проверку", "comp:save")])
    keys.append([("Отмена", f"comp:reviewback:{draft['event_id']}")])
    await replace_panel(
        message.bot,
        message.chat.id,
        draft["preview_id"],
        "Изменение результата\n\n" + result_text(preview, draft["scoring"], draft["movement"]),
        buttons(*keys),
    )


@router.callback_query(F.data.startswith("comp:"))
async def action(callback, state, service):
    await callback.answer()
    message = callback.message
    user = await service.user(callback.from_user.id)
    if user is None:
        await message.answer("Сначала создай профиль через /start.")
        return
    competitions = Competitions(service.sessions)
    _, operation, *args = callback.data.split(":")
    try:
        if operation in {"save", "field", "editback"}:
            draft = await state.get_data()
            if (
                await state.get_state() != Form.weights.state
                or draft.get("preview_id") != message.message_id
            ):
                raise ValueError("Открой соревнование и начни ввод заново.")
            if operation != "save":
                if "original" not in draft:
                    raise ValueError("Открой редактирование результата заново.")
                if operation == "editback":
                    await state.update_data(field=None)
                    await edit_result_panel(message, draft, user.sex)
                    return
                key = args[0] if args else ""
                if key not in result_fields(draft["movement"]):
                    raise ValueError("Неизвестное поле.")
                await state.update_data(field=key)
                await replace_panel(
                    message.bot,
                    message.chat.id,
                    message.message_id,
                    f"{FIELDS[key]} · сейчас {kg(draft['values'][key])} кг\n\n"
                    "Введи новое значение в кг.",
                    buttons([("← К результату", "comp:editback")]),
                )
                return
            if "original" in draft and (
                draft.get("field")
                or (draft["values"] == draft["original"] and not draft["returned"])
            ):
                raise ValueError("Сначала измени нужные поля.")
            await competitions.submit(user, draft["event_id"], draft["values"], draft["revision"])
            await state.clear()
            await message.edit_reply_markup(reply_markup=None)
            await card(message, competitions, user, draft["event_id"])
            return

        if operation == "discipline":
            draft = await state.get_data()
            if (
                len(args) != 1
                or args[0] not in CATEGORIES
                or await state.get_state() != Form.discipline.state
                or draft.get("discipline_message_id") != message.message_id
            ):
                raise ValueError("Начни создание соревнования заново.")
            movement = args[0]
            await state.update_data(movement=movement, scoring_message_id=message.message_id)
            await state.set_state(Form.scoring)
            await replace_panel(
                message.bot,
                message.chat.id,
                message.message_id,
                "По какой формуле распределять места?",
                competition_scoring_keyboard("comp:formula:", movement),
            )
            return

        if operation == "formula":
            if len(args) not in {1, 2}:
                raise ValueError("Выбери формулу из меню.")
            formula = args[-1]
            if len(args) == 1:
                if await state.get_state() != Form.scoring.state:
                    raise ValueError("Начни создание соревнования заново.")
                draft = await state.get_data()
                if draft.get("scoring_message_id") != message.message_id:
                    raise ValueError("Используй последнее меню выбора формулы.")
                event = await competitions.create(
                    user.id,
                    draft["title"],
                    datetime.fromisoformat(draft["day"]).date(),
                    formula,
                    draft["movement"],
                )
                await state.clear()
                await card(message, competitions, user, event.id, edit=True)
            else:
                event_id = int(args[0])
                await competitions.set_scoring(user.id, event_id, formula)
                await settings_panel(message, competitions, user, event_id)
            return

        await state.clear()
        numbers = [int(value) for value in args]
        if any(not 0 <= value < 2**31 for value in numbers):
            raise ValueError("Некорректная кнопка.")
        if operation == "new":
            await state.set_state(Form.title)
            await message.answer("Введи название соревнования (до 80 символов). /cancel — отмена.")
        elif operation == "list":
            await listing(message, competitions, user, *numbers)
        elif operation == "open":
            await card(message, competitions, user, *numbers)
        elif operation == "settings":
            await settings_panel(message, competitions, user, *numbers)
        elif operation in {"rename", "redate"}:
            event, _ = await competitions.access(user.id, *numbers)
            if event.organizer_id != user.id:
                raise ValueError("Редактировать соревнование может только организатор.")
            await state.set_state(Form.edit_details)
            await state.set_data(
                {"event_id": event.id, "field": operation, "panel_id": message.message_id}
            )
            prompt = (
                f"Текущее название: {event.title}\nВведи новое название (до 80 символов)."
                if operation == "rename"
                else f"Текущая дата: {event.performed_on:%d.%m.%Y}\nВведи новую дату (ДД.ММ.ГГГГ)."
            )
            await replace_panel(
                message.bot,
                message.chat.id,
                message.message_id,
                prompt,
                buttons([("Отмена", f"comp:settings:{event.id}")]),
            )
        elif operation == "scoring":
            event, _ = await competitions.access(user.id, *numbers)
            if event.organizer_id != user.id:
                raise ValueError("Формулу выбирает организатор.")
            formulas = competition_scoring_keyboard(f"comp:formula:{event.id}:", event.movement)
            formulas.inline_keyboard.extend(
                buttons([("← К настройкам", f"comp:settings:{event.id}")]).inline_keyboard
            )
            await replace_panel(
                message.bot,
                message.chat.id,
                message.message_id,
                "Выбери формулу для таблицы результатов.",
                formulas,
            )
        elif operation == "rotate":
            await competitions.rotate(user.id, *numbers)
            await settings_panel(message, competitions, user, *numbers)
        elif operation == "review":
            await review_page(message, competitions, user, *numbers)
        elif operation == "reviewback":
            await card(message, competitions, user, *numbers, edit=True)
        elif operation == "entry":
            await review_card(message, competitions, user, *numbers)
        elif operation == "board":
            await results_page(message, competitions, user, *numbers)
        elif operation == "enroll":
            await competitions.enroll_organizer(user.id, *numbers)
            await card(message, competitions, user, *numbers)
        elif operation == "submit":
            event, entry = await competitions.access(user.id, *numbers)
            if entry is None or entry.status not in EDITABLE_STATUSES:
                raise ValueError("Сейчас подать результат нельзя.")
            if event.performed_on > datetime.now(ZoneInfo(user.timezone)).date():
                raise ValueError("Заявку можно подать начиная с даты соревнования.")
            await state.set_state(Form.weights)
            draft = {
                "event_id": event.id,
                "revision": entry.revision,
                "values": {},
                "scoring": event.scoring,
                "movement": event.movement,
            }
            if entry.bodyweight is not None:
                values = {
                    key: format(getattr(entry, key), ".2f") for key in result_fields(event.movement)
                }
                draft.update(
                    values=values.copy(),
                    original=values,
                    preview_id=message.message_id,
                    returned=entry.status == "returned",
                )
                await state.set_data(draft)
                await edit_result_panel(message, draft, user.sex)
                return
            await state.set_data(draft)
            await message.answer("Введи массу тела на дату соревнования в кг.")
        elif operation in {"admit", "approve", "return"}:
            if len(numbers) != 5:
                raise ValueError("Открой раздел «Проверить заявки» заново.")
            event_id, page, show_all, entry_id, revision = numbers
            if operation == "return":
                await competitions.review_entry(user.id, event_id, entry_id)
                await state.set_state(Form.comment)
                await state.set_data(
                    {
                        "entry_id": entry_id,
                        "revision": revision,
                        "page": page,
                        "show_all": show_all,
                        "panel_id": message.message_id,
                    }
                )
                await replace_panel(
                    message.bot,
                    message.chat.id,
                    message.message_id,
                    "Напиши комментарий участнику (до 300 символов).",
                    buttons(
                        [("← К заявке", f"comp:entry:{event_id}:{page}:{show_all}:{entry_id}")]
                    ),
                )
            else:
                await competitions.review_entry(user.id, event_id, entry_id)
                await competitions.moderate(user.id, entry_id, revision, operation)
                await review_page(message, competitions, user, event_id, page, show_all)
    except ValueError as error:
        await message.answer(str(error))


async def review_page(message, competitions, user, event_id, page, show_all=0, *, panel_id=None):
    event, _ = await competitions.access(user.id, event_id)
    formula = event.scoring
    batch, count, page = await competitions.review_queue(user.id, event_id, page, show_all)
    heading = "Все заявки" if show_all else "На проверке"
    lines = []
    choices = []
    for index, (entry, nickname) in enumerate(batch[:8], 1):
        nickname = " ".join(nickname.split())
        detail = STATUSES[entry.status]
        if entry.bodyweight is not None:
            detail += f" · {kg(entry.total)} кг · {score(entry, formula, event.movement):.2f} {FORMULAS[formula]}"
        lines.append(f"{index}. {nickname} · {detail}")
        choices.append((str(index), f"comp:entry:{event_id}:{page}:{show_all}:{entry.id}"))
    text = f"Заявки · {heading} ({count})\n\n" + ("\n".join(lines) or "Заявок пока нет.")
    nav = []
    if page:
        nav.append(("← Назад", f"comp:review:{event_id}:{page - 1}:{show_all}"))
    if len(batch) > 8:
        nav.append(("Далее →", f"comp:review:{event_id}:{page + 1}:{show_all}"))
    keyboard = buttons(
        *(choices[i : i + 4] for i in range(0, len(choices), 4)),
        *([nav] if nav else []),
        [
            (
                "Все заявки" if not show_all else "На проверке",
                f"comp:review:{event_id}:0:{int(not show_all)}",
            )
        ],
        [("← К соревнованию", f"comp:reviewback:{event_id}")],
    )
    await replace_panel(
        message.bot, message.chat.id, panel_id or message.message_id, text, keyboard
    )


async def review_card(message, competitions, user, event_id, page, show_all, entry_id):
    event, _ = await competitions.access(user.id, event_id)
    entry, nickname = await competitions.review_entry(user.id, event_id, entry_id)
    text = f"{nickname} · {STATUSES[entry.status]}"
    if entry.bodyweight is not None:
        text += "\n" + result_text(entry, event.scoring, event.movement)
    if entry.comment:
        text += f"\n\nКомментарий: {entry.comment}"
    actions = {
        "joined_pending": [("Допустить", "admit")],
        "submitted": [("Подтвердить", "approve"), ("Вернуть на исправление", "return")],
        "approved": [("Вернуть на исправление", "return")],
    }.get(entry.status, [])
    keys = [
        [(label, f"comp:{op}:{event_id}:{page}:{show_all}:{entry.id}:{entry.revision}")]
        for label, op in actions
    ]
    keys.append([("← К заявкам", f"comp:review:{event_id}:{page}:{show_all}")])
    await replace_panel(message.bot, message.chat.id, message.message_id, text, buttons(*keys))


async def results_page(message, competitions, user, event_id, page):
    event, _ = await competitions.access(user.id, event_id)
    formula = event.scoring
    rows = await competitions.entries(user.id, event_id)
    rows.sort(key=lambda row: (-score(row[0], formula, event.movement), -row[0].total, row[0].id))
    batch = rows[page * 8 : page * 8 + 9]
    lines = [
        f"{index}. {nickname} · {kg(entry.total)} кг · {score(entry, formula, event.movement):.2f} {FORMULAS[formula]}"
        for index, (entry, nickname) in enumerate(batch[:8], start=page * 8 + 1)
    ]
    text = "Таблица результатов\n\n" + ("\n".join(lines) or "Подтверждённых результатов пока нет.")
    await message.answer(
        text,
        reply_markup=buttons(
            *pager(batch, page, f"comp:board:{event_id}"),
            [("← К соревнованию", f"comp:open:{event_id}")],
        ),
    )


@router.message(Form.edit_details, form_input)
async def edit_details(message, state, service):
    draft = await state.get_data()
    user = await service.user(message.from_user.id)
    competitions = Competitions(service.sessions)
    value = message.text.strip()
    if draft["field"] == "rename":
        changes = {"title": value}
    else:
        try:
            changes = {"performed_on": datetime.strptime(value, "%d.%m.%Y").date()}
        except ValueError:
            await message.answer("Введи существующую дату в формате ДД.ММ.ГГГГ.")
            return
    try:
        await competitions.edit_event(user.id, draft["event_id"], **changes)
    except ValueError as error:
        await message.answer(str(error))
        return
    await state.clear()
    await settings_panel(message, competitions, user, draft["event_id"], panel_id=draft["panel_id"])


@router.message(Form.title, form_input)
async def title(message, state):
    name = message.text.strip()
    if not 1 <= len(name) <= 80:
        await message.answer("Введи название длиной от 1 до 80 символов.")
        return
    await state.update_data(title=name)
    await state.set_state(Form.day)
    await message.answer("Введи дату соревнования в формате ДД.ММ.ГГГГ.")


@router.message(Form.day, form_input)
async def day(message, state):
    try:
        performed_on = datetime.strptime(message.text.strip(), "%d.%m.%Y").date()
    except ValueError:
        await message.answer("Введи существующую дату в формате ДД.ММ.ГГГГ.")
        return
    await state.update_data(day=performed_on.isoformat())
    await state.set_state(Form.discipline)
    sent = await message.answer(
        "Выбери дисциплину.", reply_markup=category_keyboard("comp:discipline:")
    )
    await state.update_data(discipline_message_id=sent.message_id)


@router.message(Form.weights, form_input)
async def weights(message, state, service):
    draft = await state.get_data()
    values = draft["values"]
    fields = result_fields(draft["movement"])
    editing = "original" in draft
    field = (
        draft.get("field") if editing else next((key for key in fields if key not in values), None)
    )
    if field is None:
        await message.answer("Подтверди отправку кнопкой под заявкой. /cancel — отмена.")
        return
    user = await service.user(message.from_user.id)
    try:
        value = parse_weight(message.text)
        if field == "bodyweight":
            wilks(user.sex, value, parse_weight("1"))
    except ValueError as error:
        await message.answer(str(error))
        return
    values[field] = format(value, ".2f") if editing else str(value)
    await state.update_data(values=values)
    if editing:
        await state.update_data(field=None)
        await edit_result_panel(message, draft, user.sex)
        return
    next_field = next((key for key in fields if key not in values), None)
    if next_field:
        await message.answer(f"{FIELDS[next_field]} — введи вес штанги в кг.")
    else:
        preview = preview_entry(values, user.sex)
        sent = await message.answer(
            result_text(preview, draft["scoring"], draft["movement"]),
            reply_markup=buttons([("Отправить на проверку", "comp:save")]),
        )
        await state.update_data(preview_id=sent.message_id)


@router.message(Form.comment, form_input)
async def comment(message, state, service):
    text = message.text.strip()
    if not 1 <= len(text) <= 300:
        await message.answer("Введи комментарий длиной от 1 до 300 символов.")
        return
    draft = await state.get_data()
    user = await service.user(message.from_user.id)
    competitions = Competitions(service.sessions)
    try:
        event_id = await competitions.moderate(
            user.id, draft["entry_id"], draft["revision"], "return", text
        )
    except ValueError as error:
        await message.answer(str(error))
    else:
        await review_page(
            message,
            competitions,
            user,
            event_id,
            draft["page"],
            draft["show_all"],
            panel_id=draft["panel_id"],
        )
    finally:
        await state.clear()
