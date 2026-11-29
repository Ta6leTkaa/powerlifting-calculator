from datetime import date, timedelta
from decimal import Decimal as D

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from powerlifting_bot.db.models import Base, User
from powerlifting_bot.services import Service


@pytest_asyncio.fixture
async def service():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    yield Service(sessions)
    await engine.dispose()


async def test_registration_history_snapshot_and_duplicate(service):
    user = await service.register(123, "Атлет", "male", D(85), "Europe/Moscow")
    await service.register(123, "Другой ник", "male", D(90), "Europe/Moscow")
    assert (await service.user(123)).nickname == "Атлет"
    first = await service.add_bench(123, D(130), D(85), date(2020, 1, 2), "one")
    duplicate = await service.add_bench(123, D(130), D(85), date(2020, 1, 2), "one")
    assert duplicate.id == first.id
    async with service.sessions() as session:
        stored = await session.get(User, user.id)
        stored.bodyweight = D(90)
        stored.sex = "female"
        await session.commit()
    history = await service.history(123)
    assert len(history) == 1
    assert history[0].bodyweight == D(85)
    assert history[0].sex == "male"
    assert history[0].performed_on == date(2020, 1, 2)
    assert history[0].created_at.date() != date(2020, 1, 2)
    assert await service.history(999) == []


async def test_missing_profile_and_future_date(service):
    with pytest.raises(ValueError):
        await service.add_bench(123, D(130), D(85), date(2020, 1, 1), "x")
    await service.register(123, "Атлет", "male", D(85), "UTC")
    with pytest.raises(ValueError):
        await service.add_bench(123, D(130), D(85), date.today() + timedelta(days=2), "x")


async def test_history_order_and_pagination(service):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    days = [
        date(2026, 11, 18),
        date(2026, 11, 14),
        date(2026, 11, 16),
        date(2026, 11, 18),
        date(2026, 11, 11),
        date(2006, 11, 28),
        date(2026, 11, 18),
        date(2006, 11, 19),
    ]
    rows = [
        await service.add_bench(123, D(100), D(85), day, str(index))
        for index, day in enumerate(days)
    ]
    first = await service.history(123, category="bench")
    second = await service.history(123, 1, category="bench")
    assert len(first) == 6  # five visible + next-page sentinel
    assert [row.id for row in first[:5] + second] == [
        rows[index].id for index in (6, 3, 0, 2, 1, 4, 5, 7)
    ]


async def test_edit_preserves_snapshot_and_creation_time(service):
    user = await service.register(123, "Атлет", "male", D(85), "UTC")
    original = await service.add_bench(123, D(130), D(85), date(2020, 1, 2), "edit")
    async with service.sessions() as session:
        stored = await session.get(User, user.id)
        stored.sex = "female"
        stored.bodyweight = D(70)
        await session.commit()
    updated = await service.update_result(123, original.id, D(140), D(160), date(2020, 2, 1))
    persisted = await service.result(123, original.id)
    assert persisted.lifted == D(140)
    assert persisted.bodyweight == D(160)  # Valid under original male formula only.
    assert persisted.sex == "male"
    assert persisted.formula_version == original.formula_version
    assert persisted.created_at == original.created_at.replace(tzinfo=None)
    assert persisted.updated_at > persisted.created_at
    assert updated.performed_on == date(2020, 2, 1)
    assert len(await service.history(123)) == 1
    assert (await service.user(123)).bodyweight == D(70)


async def test_edit_rejects_other_users_missing_and_invalid_values(service):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    await service.register(456, "Другой", "male", D(90), "UTC")
    original = await service.add_bench(123, D(130), D(85), date(2020, 1, 2), "edit")
    assert await service.result(456, original.id) is None
    for owner, result_id, lifted, bodyweight, day in [
        (456, original.id, D(140), D(85), date(2020, 1, 1)),
        (123, 99999, D(140), D(85), date(2020, 1, 1)),
        (123, original.id, D(0), D(85), date(2020, 1, 1)),
        (123, original.id, D("140.001"), D(85), date(2020, 1, 1)),
        (123, original.id, D(140), D(20), date(2020, 1, 1)),
        (123, original.id, D(140), D(85), date.today() + timedelta(days=2)),
    ]:
        with pytest.raises(ValueError):
            await service.update_result(owner, result_id, lifted, bodyweight, day)
    assert (await service.result(123, original.id)).lifted == D(130)


async def test_delete_requires_owner(service):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    await service.register(456, "Другой", "male", D(90), "UTC")
    row = await service.add_bench(123, D(130), D(85), date(2020, 1, 2), "delete")
    with pytest.raises(ValueError):
        await service.delete_result(456, row.id)
    assert await service.result(123, row.id) is not None
    await service.delete_result(123, row.id)
    assert await service.history(123) == []
    with pytest.raises(ValueError):
        await service.delete_result(123, row.id)


@pytest.mark.parametrize("movement", ["bench", "squat", "deadlift"])
async def test_individual_categories_are_separate(service, movement):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    row = await service.add_lift(123, D("150.5"), D(85), date(2020, 1, 2), movement, movement)
    assert (await service.result(123, row.id, movement)).movement == movement
    assert len(await service.history(123, category=movement)) == 1
    assert await service.history(123, category="total") == []
    other = "squat" if movement != "squat" else "bench"
    assert await service.result(123, row.id, other) is None
    with pytest.raises(ValueError):
        await service.update_result(123, row.id, D(200), D(85), date(2020, 1, 2), category=other)
    await service.update_result(123, row.id, D(160), D(85), date(2020, 1, 3), category=movement)
    assert (await service.result(123, row.id, movement)).lifted == D(160)


async def test_total_is_atomic_separate_and_idempotent(service):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    day = date(2020, 1, 2)
    single = await service.add_bench(123, D(130), D(85), day, "single")
    row = await service.add_total(123, D(400), D(300), D(400), D(85), day, "total")
    duplicate = await service.add_total(123, D(400), D(300), D(400), D(85), day, "total")
    assert duplicate.id == row.id
    assert row.lifted == D(1100)
    assert row.performed_on == day
    assert len(await service.history(123, category="total")) == 1
    assert len(await service.history(123)) == 4  # Original bench + three linked lifts.
    assert (await service.result(123, single.id)).lifted == D(130)
    updated = await service.update_total(
        123, row.id, D(410), D(300), D(400), D(84), date(2020, 2, 1)
    )
    assert updated.lifted == D(1110)
    assert updated.created_at.replace(tzinfo=None) == row.created_at.replace(tzinfo=None)
    assert (await service.user(123)).bodyweight == D(85)
    for movement, expected in [("squat", D(410)), ("bench", D(300)), ("deadlift", D(400))]:
        rows = await service.history(123, category=movement)
        child = next(item for item in rows if item.total_result_id == row.id)
        assert child.lifted == expected
        assert child.bodyweight == D(84)
        assert child.performed_on == date(2020, 2, 1)
        with pytest.raises(ValueError, match="троеборье"):
            await service.update_result(123, child.id, D(150), D(84), date(2020, 1, 1), movement)
        with pytest.raises(ValueError, match="троеборье"):
            await service.delete_result(123, child.id, movement)
    await service.delete_result(123, row.id, "total")
    assert await service.history(123, category="total") == []
    assert len(await service.history(123)) == 1
    assert await service.result(123, single.id) is not None  # IDs may overlap across tables.


@pytest.mark.parametrize("bad", [None, D(0), D(-1), D("NaN"), D("1000.01")])
async def test_total_requires_three_valid_weights(service, bad):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    with pytest.raises(ValueError):
        await service.add_total(123, D(200), D(130), bad, D(85), date(2020, 1, 2), "bad")
    assert await service.history(123, category="total") == []


async def test_total_permissions_snapshot_and_invalid_update(service):
    user = await service.register(123, "Атлет", "male", D(85), "UTC")
    await service.register(456, "Другой", "male", D(90), "UTC")
    row = await service.add_total(123, D(200), D(130), D(220), D(85), date(2020, 1, 2), "total")
    assert await service.result(456, row.id, "total") is None
    with pytest.raises(ValueError):
        await service.update_total(456, row.id, D(210), D(130), D(220), D(85), date(2020, 1, 2))
    with pytest.raises(ValueError):
        await service.delete_result(456, row.id, "total")
    with pytest.raises(ValueError):
        await service.update_total(123, row.id, D(210), D(130), D(0), D(85), date(2020, 1, 2))
    assert (await service.result(123, row.id, "total")).squat == D(200)
    async with service.sessions() as session:
        stored = await session.get(User, user.id)
        stored.sex = "female"
        await session.commit()
    updated = await service.update_total(
        123, row.id, D(210), D(130), D(220), D(160), date(2020, 2, 1)
    )
    assert updated.sex == "male"
    with pytest.raises(ValueError):
        await service.add_total(
            123, D(200), D(130), D(220), D(85), date.today() + timedelta(days=2), "future"
        )


async def test_best_results_include_linked_lifts_and_recalculate(service):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    await service.register(456, "Другой", "male", D(90), "UTC")
    assert all(row is None for row in (await service.best_results(123)).values())
    day = date(2020, 1, 2)
    bench = await service.add_bench(123, D(150), D(85), day, "bench")
    total = await service.add_total(123, D(200), D(130), D(220), D(84), day, "total")
    await service.add_bench(456, D(500), D(90), day, "other")
    # The best single lifts can belong to different dates, but the best total cannot.
    await service.add_lift(123, D(300), D(85), day, "squat", "squat")
    await service.add_lift(123, D(320), D(85), day, "deadlift", "deadlift")
    best = await service.best_results(123)
    assert best["bench"].id == bench.id
    assert best["squat"].lifted == D(300)
    assert best["deadlift"].lifted == D(320)
    assert best["total"].lifted == D(550)  # Not the sum of unrelated single-lift records.
    await service.update_total(123, total.id, D(210), D(160), D(230), D(83), date(2020, 1, 3))
    best = await service.best_results(123)
    assert best["bench"].lifted == D(160)
    assert best["total"].lifted == D(600)
    await service.delete_result(123, total.id, "total")
    best = await service.best_results(123)
    assert best["bench"].lifted == D(150)
    assert best["total"] is None
    await service.update_result(123, bench.id, D(100), D(85), day)
    assert (await service.best_results(123))["bench"].lifted == D(100)


async def test_best_results_choose_weight_before_date_and_use_full_history(service):
    await service.register(123, "Атлет", "male", D(85), "UTC")
    record = await service.add_bench(123, D(150), D(85), date(2019, 1, 1), "record")
    for day in range(1, 8):
        await service.add_bench(123, D(100), D(85), date(2020, 1, day), f"day-{day}")
    assert (await service.best_results(123))["bench"].id == record.id
    newer = await service.add_bench(123, D(150), D(85), date(2020, 2, 1), "same-weight")
    assert (await service.best_results(123))["bench"].id == newer.id


async def test_private_competition_and_result_review(service):
    from powerlifting_bot.competitions import Competitions

    owner = await service.register(123, "Организатор", "male", D(85), "UTC")
    first = await service.register(456, "Первый", "male", D(80), "UTC")
    second = await service.register(789, "Второй", "female", D(60), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1))
    assert await competitions.join(first.id, event.invite) == event.id
    await competitions.rotate(owner.id, event.id)
    with pytest.raises(ValueError):
        await competitions.join(second.id, event.invite)
    with pytest.raises(ValueError):
        await competitions.entries(second.id, event.id)
    current, _ = await competitions.access(owner.id, event.id)
    await competitions.join(second.id, current.invite)
    with pytest.raises(ValueError):
        await competitions.entries(first.id, event.id)
    with pytest.raises(ValueError):
        await competitions.entries(first.id, event.id, review=True)
    rows = await competitions.entries(owner.id, event.id, review=True)
    assert len(rows) == 2
    for entry, _ in rows:
        await competitions.moderate(owner.id, entry.id, entry.revision, "admit")
    values = {"bodyweight": "82", "squat": "180", "bench": "130", "deadlift": "220"}
    for user in (first, second):
        _, entry = await competitions.access(user.id, event.id)
        await competitions.submit(user, event.id, values, entry.revision)
    assert await competitions.entries(first.id, event.id) == []
    _, entry = await competitions.access(first.id, event.id)
    with pytest.raises(ValueError):
        await competitions.moderate(second.id, entry.id, entry.revision, "approve")
    await competitions.moderate(owner.id, entry.id, entry.revision, "approve")
    board = await competitions.entries(second.id, event.id)
    assert [(row.total, name) for row, name in board] == [(D(530), "Первый")]
    await competitions.moderate(owner.id, entry.id, board[0][0].revision, "return", "Уточни вес")
    assert await competitions.entries(second.id, event.id) == []
    _, returned = await competitions.access(first.id, event.id)
    assert returned.comment == "Уточни вес"
    await competitions.submit(first, event.id, {**values, "bench": "140"}, returned.revision)
    with pytest.raises(ValueError):
        await competitions.moderate(owner.id, entry.id, entry.revision, "approve")
    [diary] = await service.history(first.telegram_id, category="total")
    assert diary.bench == D(140)


async def test_organizer_can_submit_own_result(service):
    from powerlifting_bot.competitions import Competitions

    owner = await service.register(123, "Организатор", "male", D(85), "UTC")
    guest = await service.register(456, "Гость", "male", D(80), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1))
    with pytest.raises(ValueError):
        await competitions.enroll_organizer(guest.id, event.id)
    await competitions.enroll_organizer(owner.id, event.id)
    _, entry = await competitions.access(owner.id, event.id)
    assert entry.status == "admitted"
    weights = {"bodyweight": "85", "squat": "180", "bench": "130", "deadlift": "220"}
    await competitions.submit(owner, event.id, weights, entry.revision)
    await competitions.enroll_organizer(owner.id, event.id)
    assert await competitions.entries(owner.id, event.id) == []
    _, submitted = await competitions.access(owner.id, event.id)
    await competitions.moderate(owner.id, submitted.id, submitted.revision, "approve")
    [[approved, _]] = await competitions.entries(owner.id, event.id)
    assert approved.total == D(530)


async def test_competition_review_queue_keeps_page_and_filters_resolved_requests(service):
    from powerlifting_bot.competitions import Competitions

    owner = await service.register(111, "Организатор", "male", D(85), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1))
    for number in range(9):
        guest = await service.register(200 + number, f"Атлет {number}", "male", D(80), "UTC")
        await competitions.join(guest.id, event.invite)
    with pytest.raises(ValueError):
        await competitions.review_queue(guest.id, event.id, 0, False)
    rows, count, page = await competitions.review_queue(owner.id, event.id, 1, False)
    assert (len(rows), count, page) == (1, 9, 1)
    entry, _ = await competitions.review_entry(owner.id, event.id, rows[0][0].id)
    await competitions.moderate(owner.id, entry.id, entry.revision, "admit")
    rows, count, page = await competitions.review_queue(owner.id, event.id, 1, False)
    assert (len(rows), count, page) == (8, 8, 0)
    rows, count, page = await competitions.review_queue(owner.id, event.id, 1, True)
    assert (len(rows), count, page) == (1, 9, 1)
    assert rows[0][0].status == "admitted"


async def test_competition_update_preserves_published_result_until_approval(service):
    from powerlifting_bot.competitions import Competitions, score

    owner = await service.register(123, "Организатор", "male", D(85), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1))
    await competitions.enroll_organizer(owner.id, event.id)
    _, entry = await competitions.access(owner.id, event.id)
    values = {"bodyweight": "85", "squat": "180", "bench": "130", "deadlift": "220"}
    await competitions.submit(owner, event.id, values, entry.revision)
    _, entry = await competitions.access(owner.id, event.id)
    await competitions.moderate(owner.id, entry.id, entry.revision, "approve")
    [[old, _]] = await competitions.entries(owner.id, event.id)
    await competitions.submit(owner, event.id, {**values, "bench": "140"}, old.revision)
    _, pending = await competitions.access(owner.id, event.id)
    assert pending.total == D(540)
    [diary] = await service.history(owner.telegram_id, category="total")
    assert diary.lifted == D(540)
    [bench] = await service.history(owner.telegram_id, category="bench")
    assert bench.lifted == D(140)
    assert bench.total_result_id == diary.id
    assert await service.diary_competition(diary) == event.id
    [[published, _]] = await competitions.entries(owner.id, event.id)
    assert published.total == old.total
    assert score(published) == score(old)
    await competitions.moderate(owner.id, pending.id, pending.revision, "return", "Уточни вес")
    [[published, _]] = await competitions.entries(owner.id, event.id)
    assert published.total == old.total
    _, returned = await competitions.access(owner.id, event.id)
    await competitions.submit(owner, event.id, {**values, "bench": "145"}, returned.revision)
    _, updated = await competitions.access(owner.id, event.id)
    with pytest.raises(ValueError):
        await competitions.moderate(owner.id, updated.id, pending.revision, "approve")
    await competitions.moderate(owner.id, updated.id, updated.revision, "approve")
    [[published, _]] = await competitions.entries(owner.id, event.id)
    assert published.total == D(545)
    assert published.previous_result is None


async def test_scoring_preferences_are_independent_and_organizer_can_change_formula(service):
    from powerlifting_bot.competitions import Competitions

    owner = await service.register(123, "Организатор", "male", D(85), "UTC")
    guest = await service.register(456, "Гость", "female", D(63), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1), "dots")
    assert event.scoring == "dots"
    await service.set_scoring(owner.telegram_id, "gl")
    assert (await service.user(owner.telegram_id)).scoring == "gl"
    assert (await competitions.access(owner.id, event.id))[0].scoring == "dots"
    with pytest.raises(ValueError):
        await competitions.set_scoring(guest.id, event.id, "wilks")
    await competitions.set_scoring(owner.id, event.id, "wilks")
    assert (await competitions.access(owner.id, event.id))[0].scoring == "wilks"


@pytest.mark.parametrize(
    "movement,formula", [("bench", "gl"), ("squat", "dots"), ("deadlift", "wilks")]
)
async def test_single_lift_competition_review_and_update(service, movement, formula):
    from powerlifting_bot.competitions import Competitions, score
    from powerlifting_bot.domain.scoring import points

    owner = await service.register(123, "Атлет", "male", D(85), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1), formula, movement)
    await competitions.enroll_organizer(owner.id, event.id)
    _, entry = await competitions.access(owner.id, event.id)
    with pytest.raises(ValueError):
        await competitions.submit(owner, event.id, {"bodyweight": "85"}, entry.revision)
    values = {"bodyweight": "85", movement: "150"}
    await competitions.submit(owner, event.id, values, entry.revision)
    assert await competitions.entries(owner.id, event.id) == []
    _, entry = await competitions.access(owner.id, event.id)
    await competitions.moderate(owner.id, entry.id, entry.revision, "approve")
    _, entry = await competitions.access(owner.id, event.id)
    await competitions.submit(owner, event.id, {**values, movement: "155"}, entry.revision)
    [[published, _]] = await competitions.entries(owner.id, event.id)
    assert published.total == D(150)
    assert score(published, formula, movement) == points(formula, "male", D(85), D(150), movement)
    _, entry = await competitions.access(owner.id, event.id)
    await competitions.moderate(owner.id, entry.id, entry.revision, "approve")
    [[published, _]] = await competitions.entries(owner.id, event.id)
    assert published.total == D(155)
    if movement != "bench":
        with pytest.raises(ValueError):
            await competitions.set_scoring(owner.id, event.id, "gl")


@pytest.mark.parametrize("movement", ["bench", "total"])
async def test_edit_competition_details_updates_diary_dates(service, movement):
    from powerlifting_bot.competitions import Competitions

    owner = await service.register(123, "Атлет", "male", D(85), "UTC")
    guest = await service.register(456, "Гость", "male", D(80), "UTC")
    competitions = Competitions(service.sessions)
    event = await competitions.create(owner.id, "Кубок", date(2020, 1, 1), movement=movement)
    await competitions.enroll_organizer(owner.id, event.id)
    _, entry = await competitions.access(owner.id, event.id)
    weights = {"bodyweight": "85", "bench": "130"}
    if movement == "total":
        weights.update(squat="180", deadlift="220")
    await competitions.submit(owner, event.id, weights, entry.revision)
    manual = await service.add_bench(owner.telegram_id, D(100), D(85), date(2020, 1, 1), "manual")
    new_date = date(2020, 2, 1)
    with pytest.raises(ValueError):
        await competitions.edit_event(guest.id, event.id, title="Чужое", performed_on=new_date)
    await competitions.edit_event(owner.id, event.id, title="Новый кубок", performed_on=new_date)
    edited, entry = await competitions.access(owner.id, event.id)
    assert edited.title == "Новый кубок"
    assert edited.performed_on == new_date
    assert entry.status == "submitted"
    rows = await service.history(owner.telegram_id)
    assert [row.performed_on for row in rows if row.id != manual.id] == [new_date] * (
        3 if movement == "total" else 1
    )
    if movement == "total":
        [total] = await service.history(owner.telegram_id, category="total")
        assert total.performed_on == new_date
    assert (await service.result(owner.telegram_id, manual.id)).performed_on == date(2020, 1, 1)


async def test_multi_rep_sets_stay_out_of_actual_records_and_graph(service):
    from powerlifting_bot.domain.sets import estimated_max, parse_set

    await service.register(123, "Атлет", "male", D(85), "UTC")
    day = date(2020, 1, 2)
    await service.add_bench(123, D(100), D(85), day, "single")
    weight, reps = parse_set("105,5 х 5")
    row = await service.add_lift(123, weight, D(85), day, "set", reps=reps)
    assert estimated_max(weight, reps).quantize(D(".1")) == D("123.1")
    assert [result.reps for result in await service.history(123)] == [5, 1]
    assert (await service.best_results(123))["bench"].lifted == D(100)
    assert [result.reps for result in await service.progress_results(123, "bench")] == [1]
    assert [
        result.reps for result in await service.progress_results(123, "bench", estimated=True)
    ] == [1, 5]
    updated = await service.update_result(123, row.id, weight, D(85), day, reps=3)
    assert updated.reps == 3
    with pytest.raises(ValueError):
        parse_set("105 × 9")
