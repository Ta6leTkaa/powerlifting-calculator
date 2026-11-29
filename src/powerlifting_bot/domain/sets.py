import re
from decimal import Decimal

from .wilks import parse_weight

MAX_REPS = 8


def validate_reps(reps):
    if type(reps) is not int or not 1 <= reps <= MAX_REPS:
        raise ValueError(f"Укажи от 1 до {MAX_REPS} повторений.")
    return reps


def parse_set(text, default_reps=1):
    parts = re.split(r"[xх×*]", text, flags=re.IGNORECASE)
    if len(parts) == 1:
        return parse_weight(parts[0]), validate_reps(default_reps)
    if len(parts) != 2 or not re.fullmatch(r"[0-9]{1,2}", parts[1].strip()):
        raise ValueError("Введи вес или подход в формате 100 × 5.")
    return parse_weight(parts[0]), validate_reps(int(parts[1]))


def estimated_max(weight: Decimal, reps: int) -> Decimal:
    return weight if reps == 1 else weight * (30 + reps) / 30
