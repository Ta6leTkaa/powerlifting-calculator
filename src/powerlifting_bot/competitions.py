from datetime import datetime
from decimal import Decimal
from secrets import token_urlsafe
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, case, cast, func, literal, or_, select, update
from sqlalchemy.exc import IntegrityError

from powerlifting_bot.db.models import Competition, CompetitionEntry, LiftResult, TotalResult, User
from powerlifting_bot.domain.movements import CATEGORIES
from powerlifting_bot.domain.scoring import FORMULAS, points
from powerlifting_bot.domain.wilks import FORMULA_VERSION, parse_weight, wilks
from powerlifting_bot.services import Service

RESULT_WEIGHTS = ("bodyweight", "squat", "bench", "deadlift")
EDITABLE_STATUSES = {"admitted", "returned", "submitted", "approved"}


def allowed_formulas(movement):
    return tuple(key for key in FORMULAS if key != "gl" or movement in {"total", "bench"})


def result_fields(movement):
    return RESULT_WEIGHTS if movement == "total" else ("bodyweight", movement)


def score(entry, formula="wilks", movement="total"):
    return points(formula, entry.sex, entry.bodyweight, entry.total, movement)


def published_result(entry):
    snapshot = entry.previous_result
    if snapshot is None:
        return entry
    return CompetitionEntry(
        id=entry.id,
        status="approved",
        sex=snapshot["sex"],
        formula_version=snapshot["formula_version"],
        **{name: Decimal(snapshot[name]) for name in RESULT_WEIGHTS},
    )


class Competitions:
    def __init__(self, sessions):
        self.sessions = sessions

    async def create(self, user_id, title, day, formula="wilks", movement="total"):
        if movement not in CATEGORIES or formula not in allowed_formulas(movement):
            raise ValueError("Выбери формулу, доступную для этой дисциплины.")
        async with self.sessions() as session:
            event = Competition(
                organizer_id=user_id,
                title=title,
                performed_on=day,
                scoring=formula,
                movement=movement,
                invite=token_urlsafe(24),
            )
            session.add(event)
            await session.commit()
            return event

    async def set_scoring(self, user_id, event_id, formula):
        if formula not in FORMULAS:
            raise ValueError("Неизвестная формула.")
        async with self.sessions() as session:
            event = await session.scalar(
                select(Competition).where(
                    Competition.id == event_id, Competition.organizer_id == user_id
                )
            )
            if event is None:
                raise ValueError("Формулу выбирает организатор.")
            if formula not in allowed_formulas(event.movement):
                raise ValueError("Формула недоступна для этой дисциплины.")
            event.scoring = formula
            await session.commit()

    async def edit_event(self, user_id, event_id, *, title=None, performed_on=None):
        if title is not None:
            title = title.strip()
            if not 1 <= len(title) <= 80:
                raise ValueError("Введи название длиной от 1 до 80 символов.")
        async with self.sessions() as session:
            event = await session.scalar(
                select(Competition)
                .where(Competition.id == event_id, Competition.organizer_id == user_id)
                .with_for_update()
            )
            if event is None:
                raise ValueError("Редактировать соревнование может только организатор.")
            if title is not None:
                event.title = title
            if performed_on is not None and performed_on != event.performed_on:
                event.performed_on = performed_on
                keys = select(literal("competition:") + cast(CompetitionEntry.id, String)).where(
                    CompetitionEntry.competition_id == event_id
                )
                totals = select(TotalResult.id).where(TotalResult.submission_key.in_(keys))
                await session.execute(
                    update(TotalResult)
                    .where(TotalResult.submission_key.in_(keys))
                    .values(performed_on=performed_on)
                )
                await session.execute(
                    update(LiftResult)
                    .where(
                        or_(
                            LiftResult.submission_key.in_(keys),
                            LiftResult.total_result_id.in_(totals),
                        )
                    )
                    .values(performed_on=performed_on)
                )
            await session.commit()

    async def join(self, user_id, invite):
        async with self.sessions() as session:
            event = await session.scalar(
                select(Competition).where(Competition.invite == invite).with_for_update()
            )
            if event is None:
                raise ValueError("Приглашение больше не действует.")
            if event.organizer_id != user_id:
                existing = await session.scalar(
                    select(CompetitionEntry.id).where(
                        CompetitionEntry.competition_id == event.id,
                        CompetitionEntry.user_id == user_id,
                    )
                )
                if existing is None:
                    session.add(
                        CompetitionEntry(
                            competition_id=event.id, user_id=user_id, status="joined_pending"
                        )
                    )
                    try:
                        await session.commit()
                    except IntegrityError:
                        event_id = event.id
                        await session.rollback()
                        existing = await session.scalar(
                            select(CompetitionEntry.id).where(
                                CompetitionEntry.competition_id == event_id,
                                CompetitionEntry.user_id == user_id,
                            )
                        )
                        if existing is None:
                            raise
                        return event_id
            return event.id

    async def enroll_organizer(self, user_id, event_id):
        async with self.sessions() as session:
            event = await session.scalar(
                select(Competition)
                .where(Competition.id == event_id, Competition.organizer_id == user_id)
                .with_for_update()
            )
            if event is None:
                raise ValueError("Только организатор может записаться этой кнопкой.")
            existing = await session.scalar(
                select(CompetitionEntry.id).where(
                    CompetitionEntry.competition_id == event_id, CompetitionEntry.user_id == user_id
                )
            )
            if existing is None:
                session.add(
                    CompetitionEntry(competition_id=event_id, user_id=user_id, status="admitted")
                )
                await session.commit()

    @staticmethod
    def visible(user_id):
        return (
            select(Competition, CompetitionEntry)
            .outerjoin(
                CompetitionEntry,
                and_(
                    CompetitionEntry.competition_id == Competition.id,
                    CompetitionEntry.user_id == user_id,
                ),
            )
            .where(or_(Competition.organizer_id == user_id, CompetitionEntry.id.is_not(None)))
        )

    async def events(self, user_id, page):
        async with self.sessions() as session:
            return (
                await session.execute(
                    self.visible(user_id)
                    .order_by(Competition.performed_on.desc(), Competition.id.desc())
                    .offset(page * 8)
                    .limit(9)
                )
            ).all()

    async def access(self, user_id, event_id):
        async with self.sessions() as session:
            row = (
                await session.execute(self.visible(user_id).where(Competition.id == event_id))
            ).one_or_none()
            if row is None:
                raise ValueError("Соревнование недоступно.")
            return row

    async def rotate(self, user_id, event_id):
        async with self.sessions() as session:
            event = await session.scalar(
                select(Competition)
                .where(Competition.id == event_id, Competition.organizer_id == user_id)
                .with_for_update()
            )
            if event is None:
                raise ValueError("Приглашениями управляет организатор.")
            event.invite = token_urlsafe(24)
            await session.commit()

    async def entries(self, user_id, event_id, *, review=False):
        event, entry = await self.access(user_id, event_id)
        owner = event.organizer_id == user_id
        if (review and not owner) or (not owner and entry.status == "joined_pending"):
            raise ValueError("Доступ появится после подтверждения вступления.")
        async with self.sessions() as session:
            query = (
                select(CompetitionEntry, User.nickname)
                .join(User)
                .where(CompetitionEntry.competition_id == event_id)
            )
            if not review:
                query = query.where(
                    or_(
                        CompetitionEntry.status == "approved",
                        CompetitionEntry.previous_result.is_not(None),
                    )
                )
            rows = (await session.execute(query.order_by(CompetitionEntry.id))).all()
            if review:
                return rows
            return [(published_result(entry), nickname) for entry, nickname in rows]

    async def review_queue(self, user_id, event_id, page, show_all):
        event, _ = await self.access(user_id, event_id)
        if event.organizer_id != user_id:
            raise ValueError("Заявки проверяет организатор.")
        query = (
            select(CompetitionEntry, User.nickname)
            .join(User)
            .where(CompetitionEntry.competition_id == event_id)
        )
        pending = CompetitionEntry.status.in_(("joined_pending", "submitted"))
        if not show_all:
            query = query.where(pending)
        async with self.sessions() as session:
            count = await session.scalar(select(func.count()).select_from(query.subquery()))
            page = min(page, max(0, (count - 1) // 8))
            rows = (
                await session.execute(
                    query.order_by(case((pending, 0), else_=1), CompetitionEntry.id)
                    .offset(page * 8)
                    .limit(9)
                )
            ).all()
        return rows, count, page

    async def review_entry(self, user_id, event_id, entry_id):
        async with self.sessions() as session:
            row = (
                await session.execute(
                    select(CompetitionEntry, User.nickname)
                    .join(User, User.id == CompetitionEntry.user_id)
                    .join(Competition, Competition.id == CompetitionEntry.competition_id)
                    .where(
                        Competition.organizer_id == user_id,
                        Competition.id == event_id,
                        CompetitionEntry.id == entry_id,
                    )
                )
            ).one_or_none()
        if row is None:
            raise ValueError("Заявка недоступна.")
        return row

    @staticmethod
    async def sync_diary_result(session, entry, event, weights):
        model = TotalResult if event.movement == "total" else LiftResult
        key = f"competition:{entry.id}"
        row = await session.scalar(
            select(model).where(model.user_id == entry.user_id, model.submission_key == key)
        )
        if row is None:
            row = model(user_id=entry.user_id, submission_key=key)
            session.add(row)
        row.performed_on = event.performed_on
        row.bodyweight = entry.bodyweight
        row.sex = entry.sex
        row.formula_version = entry.formula_version
        if event.movement == "total":
            for movement in ("squat", "bench", "deadlift"):
                setattr(row, movement, weights[movement])
            await session.flush()
            await session.refresh(row, ["updated_at"])
            await Service.sync_total_lifts(session, row)
        else:
            row.movement = event.movement
            row.lifted = weights[event.movement]

    async def submit(self, user, event_id, values, revision):
        async with self.sessions() as session:
            event = await session.scalar(
                select(Competition).where(Competition.id == event_id).with_for_update()
            )
            if event is None or event.performed_on > datetime.now(ZoneInfo(user.timezone)).date():
                raise ValueError("Заявку можно подать начиная с даты соревнования.")
            required = result_fields(event.movement)
            if set(values) != set(required):
                raise ValueError("Заполни все поля для этой дисциплины.")
            weights = {name: Decimal(0) for name in RESULT_WEIGHTS}
            weights.update({name: parse_weight(values[name]) for name in required})
            wilks(user.sex, weights["bodyweight"], Decimal(1))
            entry = await session.scalar(
                select(CompetitionEntry)
                .where(
                    CompetitionEntry.competition_id == event_id, CompetitionEntry.user_id == user.id
                )
                .with_for_update()
            )
            if entry is None or entry.status not in EDITABLE_STATUSES or entry.revision != revision:
                raise ValueError("Заявка изменилась. Откройте соревнование заново.")
            if entry.status == "approved":
                entry.previous_result = {
                    **{name: str(getattr(entry, name)) for name in RESULT_WEIGHTS},
                    "sex": entry.sex,
                    "formula_version": entry.formula_version,
                }
            for name, value in weights.items():
                setattr(entry, name, value)
            entry.sex = user.sex
            entry.formula_version = FORMULA_VERSION
            entry.status = "submitted"
            entry.comment = None
            entry.revision += 1
            await self.sync_diary_result(session, entry, event, weights)
            await session.commit()

    async def moderate(self, user_id, entry_id, revision, action, comment=None):
        async with self.sessions() as session:
            entry = await session.scalar(
                select(CompetitionEntry)
                .join(Competition)
                .where(Competition.organizer_id == user_id, CompetitionEntry.id == entry_id)
                .with_for_update(of=CompetitionEntry)
            )
            transitions = {
                "admit": ({"joined_pending"}, "admitted"),
                "approve": ({"submitted"}, "approved"),
                "return": ({"submitted", "approved"}, "returned"),
            }
            allowed, target = transitions[action]
            if entry is None or entry.revision != revision or entry.status not in allowed:
                raise ValueError("Заявка недоступна или уже изменилась.")
            if action == "approve":
                entry.previous_result = None
            entry.status = target
            entry.comment = comment
            entry.revision += 1
            await session.commit()
            return entry.competition_id
