from decimal import Decimal

from .wilks import wilks

FORMULAS = {"wilks": "Wilks", "dots": "DOTS", "gl": "IPF GL"}
DOTS = {
    "male": ("-0.000001093", "0.0007391293", "-0.1918759221", "24.0900756", "-307.75076"),
    "female": ("-0.0000010706", "0.0005158568", "-0.1126655495", "13.6175032", "-57.96288"),
}
GL = {
    ("male", "total"): ("1199.72839", "1025.18162", "0.00921"),
    ("female", "total"): ("610.32796", "1045.59282", "0.03048"),
    ("male", "bench"): ("320.98041", "281.40258", "0.01008"),
    ("female", "bench"): ("142.40398", "442.52671", "0.04724"),
}


def points(formula, sex, mass, lifted, movement):
    if formula == "wilks":
        return wilks(sex, mass, Decimal(1)) * lifted
    if formula == "dots":
        mass = min(max(mass, Decimal(40)), Decimal(210 if sex == "male" else 150))
        denominator = Decimal(0)
        for coefficient in DOTS[sex]:
            denominator = denominator * mass + Decimal(coefficient)
        return 500 * lifted / denominator
    coefficients = GL.get((sex, movement))
    if coefficients is None:
        return None
    a, b, c = map(Decimal, coefficients)
    return 100 * lifted / (a - b * (-c * mass).exp())


def points_text(formula, sex, mass, lifted, movement):
    value = points(formula, sex, mass, lifted, movement)
    return f"{value:.2f} {FORMULAS[formula]}" if value is not None else "IPF GL — неприменим"
