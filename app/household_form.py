"""The household facts as a form: fields, values, and reading it back.

Used by the read-back step (design D7), and meant for the form-only
path too (D8). No language model is involved: what the person types is
what the engine screens.
"""

import math
import re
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
ELDERLY_AGE = 60
_THOUSANDS = re.compile(r"\d{1,3}(,\d{3})+(\.\d*)?")

RECEIPTS_QUESTION = (
    "Does your total above already include this? If not, change the "
    "total. If it does, press the button again."
)
EARNED_QUESTION = (
    "You changed the total. If money from work changed too, change it "
    "here. If it is still right, press the button again."
)
ELDERLY_QUESTION = (
    f"You removed an age of {ELDERLY_AGE} or older, or a disability. If "
    "someone is still older or disabled, press the button again. If not, "
    "change this."
)
DISABILITY_QUESTION = (
    "You ticked a disability and this says No. SNAP counts only some, "
    "mostly ones that pay benefits. If none does, press the button again."
)
CLEARED_AGE_QUESTION = (
    'You cleared "Your age", but it is still listed here. Remove it, or '
    "press the button again if that is someone else."
)
# The questions a second press answers: the hidden field that records
# the answer, the control whose value was asked about, the control the
# question is shown under, and the question.
QUESTIONS = (
    (
        "receipts_checked",
        "monthly_gross_receipts",
        "monthly_gross_receipts",
        RECEIPTS_QUESTION,
    ),
    (
        "earned_checked",
        "monthly_gross_income",
        "monthly_earned_income",
        EARNED_QUESTION,
    ),
    (
        "elderly_checked",
        "has_elderly_or_disabled",
        "has_elderly_or_disabled",
        ELDERLY_QUESTION,
    ),
    (
        "disability_checked",
        "has_elderly_or_disabled",
        "has_elderly_or_disabled",
        DISABILITY_QUESTION,
    ),
    ("ages_checked", "adult_ages", "adult_ages", CLEARED_AGE_QUESTION),
)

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
    _money(
        "monthly_gross_receipts",
        "Business receipts before expenses",
        "dollars per month; part of your total above, unless your business "
        "is an S corporation",
    ),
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
        return str(int(value)) if value == int(value) else f"{value:.2f}"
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
        text = raw.replace("$", "").strip()
        try:
            # "2000,00" must not be read as two hundred thousand.
            if "," in text and not _THOUSANDS.fullmatch(text):
                raise ValueError
            amount = float(text.replace(",", ""))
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
    elif (
        size
        and children == size
        and any(a is not None and a >= CHILD_AGE_LIMIT for a in _ages(facts))
    ):
        errors["num_children"] = (
            "You listed an adult's age, so not everyone here can be a child."
        )
    total = facts.get("monthly_gross_income")
    earned = facts.get("monthly_earned_income")
    if total is not None and earned is not None and earned > total:
        errors["monthly_earned_income"] = (
            "Money from work can't be more than the total. Check that "
            "both are per month."
        )
    if facts.get("has_elderly_or_disabled") is False and any(
        a is not None and a >= ELDERLY_AGE for a in _ages(facts)
    ):
        errors["has_elderly_or_disabled"] = (
            f"This says No, but you entered an age of {ELDERLY_AGE} or "
            "older. Change one of them."
        )
    return errors


def _ages(facts: Mapping) -> list[int | None]:
    """Every adult age on the form: yours and the list."""
    return [facts.get("adult_age"), *(facts.get("adult_ages") or [])]


def _counted_receipts(structure, self_employed, receipts) -> float:
    """The receipts the engine takes out of the total as business income."""
    if structure == BusinessStructure.s_corp or self_employed is False:
        return 0
    return receipts or 0


def _unsettled_receipts(
    base: HouseholdProfile, facts: Mapping, sent: Mapping
) -> str | None:
    """A question to ask when receipts are added or raised but the total
    is not.

    The total is meant to hold the receipts already, and the engine
    takes them out of it on that basis, so receipts it never held would
    make the business income disappear. Sending the same figure again
    answers the question.
    """
    if (
        not _adds_receipts(base, facts)
        or facts.get("monthly_gross_income") != base.monthly_gross_income
        or sent.get("receipts_checked") == sent.get("monthly_gross_receipts")
    ):
        return None
    return RECEIPTS_QUESTION


def _adds_receipts(base: HouseholdProfile, facts: Mapping) -> bool:
    """True when business receipts that count as income go up, whether
    by a bigger figure or by a business that now counts.
    """
    return _counted_receipts(
        facts.get("business_structure"),
        facts.get("is_self_employed"),
        facts.get("monthly_gross_receipts"),
    ) > _counted_receipts(
        base.business_structure,
        base.is_self_employed,
        base.monthly_gross_receipts,
    )


def _unsettled_earned(
    base: HouseholdProfile, facts: Mapping, sent: Mapping
) -> str | None:
    """A question to ask when the total changes and money from work does
    not, though it probably should have: receipts were added, or every
    dollar was from work before (a wrong pay period, say).
    """
    earned = facts.get("monthly_earned_income")
    if (
        earned is None
        or earned != base.monthly_earned_income
        or facts.get("monthly_gross_income") == base.monthly_gross_income
        or not (
            _adds_receipts(base, facts) or earned == base.monthly_gross_income
        )
        or sent.get("earned_checked") == sent.get("monthly_gross_income")
    ):
        return None
    return EARNED_QUESTION


def _unsettled_elderly(
    base: HouseholdProfile, facts: Mapping, sent: Mapping
) -> str | None:
    """A question to ask when the "60 or older, or disabled?" answer may
    have been left behind by a correction.
    """
    flag = facts.get("has_elderly_or_disabled")
    if flag is False:
        newly = facts.get("has_disability") and not base.has_disability
        if newly and sent.get("disability_checked") != "no":
            return DISABILITY_QUESTION
    if (
        flag
        and sent.get("elderly_checked") != "yes"
        and _shows_why(base.model_dump())
        and not _shows_why(facts)
    ):
        return ELDERLY_QUESTION
    return None


def _shows_why(facts: Mapping) -> bool:
    """True when these answers give a reason for a Yes."""
    return any(
        facts.get(name)
        for name in ("has_disability", "receives_ssdi", "has_als_or_esrd")
    ) or any(a is not None and a >= ELDERLY_AGE for a in _ages(facts))


def _as_screened(base: HouseholdProfile, facts: Mapping) -> Mapping:
    """`facts` with the adults list as it will be screened: a corrected
    "Your age" also takes its old place there.
    """
    changed = {
        name: value
        for name, value in facts.items()
        if value is not None and value != getattr(base, name)
    }
    try:
        profile = HouseholdProfile(**{**base.model_dump(), **facts})
        profile = profile.with_adult_ages_reconciled(base, changed)
    except ValidationError:
        return facts
    return {**facts, "adult_ages": profile.adult_ages}


def _unsettled_ages(
    base: HouseholdProfile, facts: Mapping, sent: Mapping
) -> str | None:
    """A question to ask when "Your age" is cleared but the untouched
    list of adults still holds it, so programs would still use it.
    """
    old, ages = base.adult_age, facts.get("adult_ages")
    if (
        old is None
        or facts.get("adult_age") is not None
        or ages != base.adult_ages
        or old not in (ages or [])
        or sent.get("ages_checked") == sent.get("adult_ages")
    ):
        return None
    return CLEARED_AGE_QUESTION


def answered(sent: Mapping, errors: Mapping) -> dict[str, str]:
    """Hidden fields to carry: questions just asked, or already answered,
    so that fixing some other field doesn't bring them back.
    """
    kept = {}
    for name, control, shown_under, question in QUESTIONS:
        value = str(sent.get(control) or "")
        if value and (
            errors.get(shown_under) == question or sent.get(name) == value
        ):
            kept[name] = value
    return kept


def _leaves_you_out(age: int | None, ages: list | None, room: int) -> bool:
    """True when the list covers every adult but not the person asking."""
    return (
        age is not None and bool(ages) and age not in ages and len(ages) >= room
    )


def _include_your_age(age: int) -> dict[str, str]:
    return {
        "adult_ages": f"Include your own age ({age}) here, or change "
        '"Your age".'
    }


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
            carried = getattr(base, field.name)
            if (
                field.kind == "money"
                and carried is not None
                and raw == _show(field, carried)
            ):
                # Shown in cents: an untouched amount stays exact.
                facts[field.name] = carried
            else:
                facts[field.name] = _read(field, raw)
        except (ValueError, KeyError) as exc:
            errors[field.name] = str(exc) or "Check this value."
    if not errors:
        total = facts["monthly_gross_income"]
        earned = facts["monthly_earned_income"]
        if earned is not None and f"{earned:.2f}" == f"{total:.2f}":
            # The same to the cent, as shown, is the same amount.
            facts["monthly_earned_income"] = total
        screened = _as_screened(base, facts)
        errors = _conflicts(screened)
        changed = {
            name: value
            for name, value in facts.items()
            if value != getattr(base, name)
        }
        under = CHILD_AGE_LIMIT
        ages = changed.get("child_ages") or []
        if any(age >= under for age in ages):
            errors["child_ages"] = (
                f"Only ages under {under} go here. Put grown children "
                "under the ages of all adults."
            )
        receipts = _unsettled_receipts(base, facts, sent)
        if receipts:
            errors["monthly_gross_receipts"] = receipts
        earned = _unsettled_earned(base, facts, sent)
        if earned:
            errors.setdefault("monthly_earned_income", earned)
        elderly = _unsettled_elderly(base, screened, sent)
        if elderly:
            errors.setdefault("has_elderly_or_disabled", elderly)
        cleared = _unsettled_ages(base, facts, sent)
        if cleared:
            errors["adult_ages"] = cleared
    if errors:
        return None, errors
    room = facts["household_size"] - facts["num_children"]
    # Checked before reconciling, which would clear or replace the age
    # the form still shows.
    if "adult_ages" in changed and _leaves_you_out(
        facts["adult_age"], facts["adult_ages"], room
    ):
        return None, _include_your_age(facts["adult_age"])
    typed = facts["adult_ages"] or []
    # A home shrunk to one, with you in the list: the one left is you.
    only_you = (
        "adult_ages" not in changed
        and "household_size" in changed
        and room == 1
        and facts["adult_age"] in typed
    )
    resized = {"adult_ages", "num_children", "household_size"} & set(changed)
    too_many = facts["household_size"] and len(typed) > max(room, 0)
    if resized and too_many and not only_you:
        return None, {
            "adult_ages": f"Your household has room for {room} "
            f"{'adult' if room == 1 else 'adults'}. Check these ages and "
            "the numbers above."
        }
    try:
        profile = HouseholdProfile(**{**base.model_dump(), **facts})
        # As in a follow-up round: changing one age fact must not leave
        # the other describing a second, phantom adult.
        profile = profile.with_adult_ages_reconciled(
            base, {k: v for k, v in changed.items() if v is not None}
        )
    except ValidationError as exc:
        return None, {
            str(e["loc"][0]): "Check this value." for e in exc.errors()
        }
    if "adult_age" in changed and _leaves_you_out(
        profile.adult_age, profile.adult_ages, room
    ):
        return None, _include_your_age(profile.adult_age)
    return profile, {}


def summary(profile: HouseholdProfile) -> list[str]:
    """What was understood, in plain sentences with units."""
    children = profile.num_children
    ages = [str(a) for a in profile.child_ages or [] if a < CHILD_AGE_LIMIT]
    if children:
        if not ages:
            stated = "ages not stated"
        elif len(ages) == 1:
            stated = f"age {ages[0]}"
        else:
            stated = f"ages {', '.join(ages[:-1])} and {ages[-1]}"
        if ages and len(ages) < children:
            stated += " (others not stated)"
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
