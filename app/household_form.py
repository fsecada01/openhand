"""The household facts as a form: fields, values, and reading it back.

Used by the read-back step (design D7), and meant for the form-only
path too (D8). No language model is involved: what the person types is
what the engine screens.
"""

import math
from collections.abc import Mapping
from typing import NamedTuple

from pydantic import ValidationError

from app.schemas import (
    CHILD_AGE_LIMIT,
    MAX_HOUSEHOLD,
    BusinessStructure,
    FilingStatus,
    HouseholdProfile,
)

STATES = (
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD "
    "MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD "
    "TN TX UT VT VA WA WV WI WY"
).split()


class Field(NamedTuple):
    name: str
    kind: str  # state, int, money, ages, choice, tristate, flag
    label: str
    hint: str = ""
    main: bool = False
    required: bool = False
    options: tuple[tuple[str, str], ...] = ()


def _money(name, label, hint="dollars per month", **extra) -> Field:
    return Field(name, "money", label, hint, **extra)


YES_NO = (("", "Not stated"), ("yes", "Yes"), ("no", "No"))

FIELDS: tuple[Field, ...] = (
    Field("state", "state", "State", main=True, required=True),
    Field(
        "household_size",
        "int",
        "People in your household",
        "people who live together and buy and prepare food together",
        main=True,
        required=True,
    ),
    _money(
        "monthly_gross_income",
        "Total income before taxes",
        "dollars per month; business income before expenses",
        main=True,
        required=True,
    ),
    _money("monthly_earned_income", "Of that, money from work", main=True),
    Field("num_children", "int", "Children under 19", main=True),
    Field(
        "child_ages",
        "ages",
        "Children's ages",
        "years, separated by commas, like 4, 9",
        main=True,
    ),
    Field("adult_age", "int", "Your age", "years", main=True),
    Field(
        "adult_ages",
        "ages",
        "Ages of all adults, including you",
        "years, separated by commas",
    ),
    Field(
        "filing_status",
        "choice",
        "How you file taxes",
        options=(
            (FilingStatus.single, "Single"),
            (FilingStatus.head_of_household, "Head of household"),
            (FilingStatus.married_joint, "Married, filing together"),
            (FilingStatus.other, "Something else"),
        ),
    ),
    Field(
        "has_elderly_or_disabled",
        "tristate",
        "Is anyone 60 or older, or disabled?",
        options=YES_NO,
    ),
    Field("is_pregnant", "flag", "Someone is pregnant"),
    Field("has_disability", "flag", "Someone has a disability"),
    Field("is_veteran", "flag", "Someone is a veteran"),
    Field("receives_ssdi", "flag", "Someone gets SSDI disability payments"),
    Field("months_on_ssdi", "int", "Months on SSDI", "months"),
    Field("has_als_or_esrd", "flag", "Someone has ALS or kidney failure"),
    _money("monthly_housing_cost", "Rent or mortgage"),
    _money("monthly_utility_cost", "Utilities"),
    _money("monthly_dependent_care_cost", "Child or dependent care"),
    _money("monthly_medical_expenses", "Medical costs you pay"),
    _money("liquid_assets", "Cash and bank balances", "dollars in total"),
    _money("annual_investment_income", "Investment income", "dollars per year"),
    Field(
        "is_self_employed",
        "tristate",
        "Any income from your own business?",
        options=YES_NO,
    ),
    Field(
        "business_structure",
        "choice",
        "Type of business",
        options=(
            ("", "Not stated"),
            (BusinessStructure.sole_proprietor, "Sole proprietor or 1099"),
            (BusinessStructure.s_corp, "S corporation"),
            (BusinessStructure.partnership, "Partnership"),
            (BusinessStructure.other, "Something else"),
        ),
    ),
    _money("monthly_gross_receipts", "Business receipts before expenses"),
    _money("monthly_business_expenses", "Business expenses"),
    _money("monthly_w2_wages_from_business", "W-2 salary you pay yourself"),
    _money("monthly_k1_distributions", "K-1 profit paid to you"),
)


def state_options(current: str) -> list[str]:
    """The state list, keeping a value it lacks (a territory) so that
    showing the form cannot silently change it.
    """
    return STATES if current in STATES else [current, *STATES]


def _show(field: Field, value) -> str | bool:
    if field.kind == "flag":
        return bool(value)
    if value is None:
        return ""
    if field.kind == "tristate":
        return "yes" if value else "no"
    if field.kind == "money":
        return str(int(value)) if value == int(value) else repr(value)
    if field.kind == "ages":
        return ", ".join(str(age) for age in value)
    return str(value)


def values(profile: HouseholdProfile) -> dict[str, str | bool]:
    """What each control shows for `profile`."""
    return {f.name: _show(f, getattr(profile, f.name)) for f in FIELDS}


def shows_more(shown: Mapping) -> bool:
    """True when an optional section holds something to look at."""
    return any(
        shown.get(f.name) not in (None, "", False)
        and not (
            f.name == "filing_status" and shown[f.name] == FilingStatus.single
        )
        for f in FIELDS
        if not f.main
    )


def _read(field: Field, raw: str):
    """One control's value, or ValueError with a sentence for the person."""
    if field.kind == "flag":
        return bool(raw)
    if not raw:
        if field.required:
            raise ValueError("This one is needed.")
        if field.name == "num_children":
            return 0
        return None
    if field.kind == "state":
        if len(raw) != 2 or not raw.isalpha():
            raise ValueError("Choose a state.")
        return raw.upper()
    if field.kind == "tristate":
        return {"yes": True, "no": False}[raw]
    if field.kind == "choice":
        if raw not in [value for value, _ in field.options]:
            raise ValueError("Choose one of the listed answers.")
        return raw
    if field.kind == "money":
        try:
            amount = float(raw.replace(",", "").replace("$", ""))
        except ValueError:
            raise ValueError("Enter an amount in numbers.") from None
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("Enter an amount of zero or more.")
        return amount
    parts = raw.replace(",", " ").split() if field.kind == "ages" else [raw]
    if not all(part.isdecimal() for part in parts):
        raise ValueError("Enter whole numbers only.")
    numbers = [int(part) for part in parts]
    if field.kind == "ages":
        if len(numbers) > MAX_HOUSEHOLD or any(n > 130 for n in numbers):
            raise ValueError("Enter up to 20 ages, none over 130.")
        return numbers or None
    return numbers[0]


def _conflicts(facts: Mapping) -> dict[str, str]:
    """Pairs of answers that cannot both be true."""
    errors = {}
    size, children = facts.get("household_size"), facts.get("num_children", 0)
    under_19 = sum(a < CHILD_AGE_LIMIT for a in facts.get("child_ages") or [])
    if under_19 > children:
        errors["num_children"] = (
            f"You listed {under_19} ages under 19, so this can't be {children}."
        )
    elif size and children > size:
        errors["num_children"] = "This can't be more than the household."
    total = facts.get("monthly_gross_income")
    earned = facts.get("monthly_earned_income")
    if total is not None and earned is not None and earned > total:
        errors["monthly_earned_income"] = (
            "Money from work can't be more than the total. Check that "
            "both are per month."
        )
    return errors


def build(
    base: HouseholdProfile, sent: Mapping
) -> tuple[HouseholdProfile | None, dict[str, str]]:
    """`base` with the form's answers, or the errors keyed by field.

    Facts that are not on the form stay as `base` has them.
    """
    facts, errors = {}, {}
    for field in FIELDS:
        try:
            raw = str(sent.get(field.name) or "").strip()
            facts[field.name] = _read(field, raw)
        except (ValueError, KeyError) as exc:
            errors[field.name] = str(exc) or "Check this value."
    errors = errors or _conflicts(facts)
    if errors:
        return None, errors
    try:
        return HouseholdProfile(**{**base.model_dump(), **facts}), {}
    except ValidationError as exc:
        return None, {
            str(e["loc"][0]): "Check this value." for e in exc.errors()
        }


def summary(profile: HouseholdProfile) -> list[str]:
    """What was understood, in plain sentences with units."""
    children = profile.num_children
    ages = [a for a in profile.child_ages or [] if a < CHILD_AGE_LIMIT]
    if children:
        stated = (
            "ages " + " and ".join(map(str, ages))
            if ages
            else "ages not stated"
        )
        noun = "child" if children == 1 else "children"
        kids = f"{children} {noun} under 19, {stated}."
    else:
        kids = "No children under 19."
    return [
        f"Household of {profile.household_size} in {profile.state}.",
        f"About ${profile.monthly_gross_income:,.0f} per month before taxes.",
        kids,
        f"Your age: {profile.adult_age} years."
        if profile.adult_age is not None
        else "Your age: not stated.",
    ]
