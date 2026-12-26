"""Pydantic schemas shared by the intake LLM pass and the engine.

`IntakeExtraction` doubles as the structured-output schema for
`client.messages.parse()` — every household field is optional so the
model can report what it could NOT find instead of guessing.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

REQUIRED_FIELDS = ("state", "household_size", "monthly_gross_income")

# One member's age in years. The range is checked on the profile only:
# the structured-output schema the LLM sees may not carry numeric
# limits (see IntakeFacts).
Age = Annotated[int, Field(ge=0, le=130)]
# A household holds at most 20 people (see `household_size`).
MAX_HOUSEHOLD = 20
# `num_children` counts children under this age.
CHILD_AGE_LIMIT = 19


class FilingStatus(StrEnum):
    single = "single"
    head_of_household = "head_of_household"
    married_joint = "married_joint"
    other = "other"


class DisabilityCategory(StrEnum):
    mental_health = "mental_health"
    physical = "physical"
    other = "other"


class BusinessStructure(StrEnum):
    sole_proprietor = "sole_proprietor"
    s_corp = "s_corp"
    partnership = "partnership"
    other = "other"


class NoncitizenAnswer(StrEnum):
    """Is anyone in the household not a U.S. citizen?"""

    no = "no"
    yes = "yes"
    prefer_not_to_say = "prefer_not_to_say"


class HouseholdProfile(BaseModel):
    """Validated input to the deterministic eligibility engine."""

    state: str = Field(min_length=2, max_length=2)
    household_size: int = Field(ge=1, le=20)
    # ONE meaning: everything the household takes in each month before
    # taxes, with business income counted at GROSS receipts (before
    # business expenses). When `monthly_gross_receipts` is also given,
    # the receipts are already inside this total; see
    # `non_business_income_monthly`.
    monthly_gross_income: float = Field(
        ge=0,
        description="Total household income per month before taxes. "
        "Business income counts at gross receipts, so receipts given "
        "in `monthly_gross_receipts` are already included.",
    )
    # The part of the total that comes from work, wages and business
    # receipts together, so it is never more than the total.
    monthly_earned_income: float | None = Field(default=None, ge=0)
    num_children: int = Field(default=0, ge=0)
    # None means no ages were stated, which is different from an empty
    # list and from a guess. They may be partial: "three kids, one is
    # 5" gives num_children 3 and child_ages [5]. Never fewer children
    # than the under-19 ages stated (see `_children_cover_stated_ages`).
    child_ages: list[Age] | None = Field(
        default=None,
        max_length=MAX_HOUSEHOLD,
        description="Ages in years of the household's children under "
        "19, only the ones whose age was stated. None if no age was "
        "stated.",
    )
    adult_ages: list[Age] | None = Field(
        default=None,
        max_length=MAX_HOUSEHOLD,
        description="Ages in years of the household's adults, including "
        "the person asking, only the ones whose age was stated. None if "
        "no age was stated.",
    )
    filing_status: FilingStatus = FilingStatus.single
    # None means "never asked / not stated", which is different from an
    # explicit False: SNAP must not give a firm "no" off an unasked
    # question (see app.engine.snap). SNAP reads it through
    # `snap_elderly_or_disabled`, which adds the SSDI rule. That rule is
    # SNAP's alone (7 CFR 271.2): other programs read this raw field,
    # where None is falsy, and handle SSDI through `receives_ssdi`.
    has_elderly_or_disabled: bool | None = None
    is_pregnant: bool = False
    adult_age: int | None = Field(default=None, ge=0, le=130)
    annual_investment_income: float | None = Field(default=None, ge=0)
    receives_ssdi: bool = False
    months_on_ssdi: int | None = Field(default=None, ge=0)
    has_als_or_esrd: bool = False
    # Populated by app.services.disability_lookup at the router layer
    # — a deterministic SQLite keyword scan of the raw narrative, not
    # an LLM-extracted field (IntakeFacts is already right at Claude's
    # structured-output schema complexity limit). Never a decision,
    # only context for the Medicare-pathway wording.
    disability_diagnosis_match: str | None = Field(default=None, max_length=200)

    # --- Supplemental facts (app.llm.supplemental.SupplementalFacts) ---
    # All optional, extracted in a second LLM pass so IntakeFacts stays
    # under Claude's structured-output schema complexity limit. Never
    # gate the clarifying-question loop — they only sharpen results
    # when volunteered.
    monthly_housing_cost: float | None = Field(default=None, ge=0)
    monthly_utility_cost: float | None = Field(default=None, ge=0)
    liquid_assets: float | None = Field(default=None, ge=0)
    has_disability: bool = False
    is_veteran: bool = False
    # None means never asked or not stated. Never saved, logged, or
    # sent to search; see app.engine.immigration.
    household_has_noncitizen_member: NoncitizenAnswer | None = None
    monthly_dependent_care_cost: float | None = Field(default=None, ge=0)
    monthly_medical_expenses: float | None = Field(default=None, ge=0)
    # None means "never mentioned"; only an explicit False rules out the
    # S-Corp income path (see `uses_s_corp_income`).
    is_self_employed: bool | None = None
    business_structure: BusinessStructure | None = None
    monthly_gross_receipts: float | None = Field(default=None, ge=0)
    monthly_business_expenses: float | None = Field(default=None, ge=0)
    monthly_w2_wages_from_business: float | None = Field(default=None, ge=0)
    monthly_k1_distributions: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _children_cover_stated_ages(self) -> "HouseholdProfile":
        """num_children is never lower than the under-19 ages stated,
        so a round that brings ages ("they're 4 and 9") can't leave a
        carried count of 0 behind. A higher count stays: ages can be
        partial. Ages 19+ never raise it — num_children counts children
        under 19, so a disabled adult child or a 20-year-old in
        `child_ages` must not inflate the count the engine uses. A
        downward correction of the count is not reversed by stale
        carried ages: `updated_with` drops a carried list that
        contradicts an explicit correction before it gets here."""
        under_19 = sum(1 for age in self.child_ages or [] if age < 19)
        if under_19 > self.num_children:
            self.num_children = under_19
        return self

    @property
    def snap_elderly_or_disabled(self) -> bool | None:
        """The elderly/disabled answer SNAP should screen on.

        SNAP counts SSDI receipt as disability (7 CFR 271.2), so it
        overrides a missing or contradicting combined flag. Resolved at
        read time rather than stored: a stored value would be carried
        into later rounds as if the household had stated it, and could
        not be undone when `receives_ssdi` is corrected.
        """
        if self.receives_ssdi:
            return True
        return self.has_elderly_or_disabled

    @property
    def uses_s_corp_income(self) -> bool:
        """True for an S-Corp owner, unless they said they aren't
        self-employed. A never-mentioned flag (None) doesn't rule the
        S-Corp path out; an explicit False does.
        """
        return (
            self.business_structure == BusinessStructure.s_corp
            and self.is_self_employed is not False
        )

    @property
    def earned(self) -> float:
        if self.monthly_earned_income is not None:
            return self.monthly_earned_income
        return self.monthly_gross_income

    @property
    def annual_income(self) -> float:
        return self.monthly_gross_income * 12

    @property
    def self_employment_net_monthly(self) -> float | None:
        """Net business profit (gross receipts minus business expenses)
        that counts as income, else None.

        None when no receipts were stated, and also when the receipts
        are not the household's own business income: an S-Corp owner's
        receipts are the company's revenue (what reaches the owner is
        W-2 wages plus K-1 distributions), and someone who said they
        are not self-employed has told us to ignore the business.
        Callers fall back to the stated total in those cases.

        This is the tax-style net: stated expenses only. SNAP's own
        definition of net also counts principal payments on business
        assets as costs of producing income (7 CFR 273.11(a)(1)),
        which the tax programs do not allow; the screener has no field
        for it, so all three programs share this figure. A household
        that lists those payments as expenses is read right by SNAP and
        slightly low by Medicaid and EITC (issue #85, decision 2).
        """
        if (
            self.monthly_gross_receipts is None
            or self.is_self_employed is False
            or self.business_structure == BusinessStructure.s_corp
        ):
            return None
        return max(
            self.monthly_gross_receipts - (self.monthly_business_expenses or 0),
            0,
        )

    @property
    def non_business_income_monthly(self) -> float:
        """The stated total with the business receipts taken out of it.

        `monthly_gross_income` already includes the receipts, so the
        income that is not the business's is the total less receipts.
        A total below the receipts means the two figures cannot both
        be right (a take-home figure, a later phase-2 round, a misread
        extraction), so the split is untrustworthy: the floor of 0 here
        is only this property's own bound. `magi_income_monthly` and
        `eitc_earned_income_monthly` check `receipts_exceed_stated_total`
        and keep the stated total instead.
        """
        if self.self_employment_net_monthly is None:
            return self.monthly_gross_income
        return max(
            self.monthly_gross_income - (self.monthly_gross_receipts or 0),
            0,
        )

    @property
    def receipts_exceed_stated_total(self) -> bool:
        """True when stated business receipts are more than the stated
        total income and the receipts are being counted as the
        household's own business income.

        `monthly_gross_income` is supposed to already include the
        receipts, so a total below the receipts means that contract
        broke: the two figures cannot both be right. The stated total
        is the only trustworthy one, so it stands as both floor and
        ceiling — dropping it would lose stated wages, and keeping the
        full business net could count more than the household reported.
        (An S-Corp's receipts are legitimately larger than the owner's
        income, so they never trigger this: there the business net is
        None, see `self_employment_net_monthly`.)
        """
        return (
            self.self_employment_net_monthly is not None
            and self.monthly_gross_income < (self.monthly_gross_receipts or 0)
        )

    @property
    def non_business_earned_monthly(self) -> float:
        """Earned income that is not the business's, receipts removed.

        A stated earned figure counts the receipts too, so they come
        out here, and it can never exceed the non-business income. A
        stated figure below the receipts cannot contain them, so
        nothing is stripped: subtracting them would discard work income
        the household said it has. With no earned figure all
        non-business income is assumed earned (callers test the other
        reading separately).
        """
        if self.self_employment_net_monthly is None:
            return self.earned
        receipts = self.monthly_gross_receipts or 0
        stated = self.monthly_earned_income
        if stated is not None and stated < receipts:
            return min(stated, self.non_business_income_monthly)
        return min(
            max(self.earned - receipts, 0),
            self.non_business_income_monthly,
        )

    @property
    def s_corp_pay_stated(self) -> bool:
        """True when an S-Corp owner gave W-2 wages or K-1 distributions,
        the two figures that say what the company pays them.
        """
        return self.uses_s_corp_income and (
            self.monthly_w2_wages_from_business is not None
            or self.monthly_k1_distributions is not None
        )

    @property
    def magi_income_monthly(self) -> float:
        """Medicaid MAGI income, self-employment/S-Corp aware.

        S-Corp, wages or K-1 stated: W-2 wages plus K-1 distributions
        count toward MAGI. Other household income (a second job, a
        spouse's wages) is NOT added on that path — a standing limit of
        the S-Corp reading that predates issue #85; only the figures
        that say what the company pays the owner count here. S-Corp
        with neither stated: the stated total stands (the receipts are
        the company's, not the owner's). Sole proprietor/1099: other
        income plus net profit, so wages are not dropped (42 CFR
        435.603(e)); when the stated total is below the receipts the
        split is untrustworthy and the stated total stands on its own
        (see `receipts_exceed_stated_total`). Anyone else: the stated
        total.
        """
        if self.s_corp_pay_stated:
            return (self.monthly_w2_wages_from_business or 0) + (
                self.monthly_k1_distributions or 0
            )
        if self.receipts_exceed_stated_total:
            return self.monthly_gross_income
        return self.non_business_income_monthly + (
            self.self_employment_net_monthly or 0
        )

    @property
    def eitc_earned_income_monthly(self) -> float:
        """EITC "earned income", self-employment/S-Corp aware.

        S-Corp, wages or K-1 stated: ONLY W-2 wages count, K-1
        distributions are explicitly excluded by the IRS. S-Corp with
        neither stated: the stated earned income stands, as it does
        for SNAP and Medicaid. Sole proprietor/1099: other earned
        income plus net profit; when the stated total is below the
        receipts the split is untrustworthy and the stated total
        stands (see `receipts_exceed_stated_total`). Anyone else:
        unchanged `.earned`.
        """
        if self.s_corp_pay_stated:
            return self.monthly_w2_wages_from_business or 0
        if self.receipts_exceed_stated_total:
            return self.monthly_gross_income
        return self.non_business_earned_monthly + (
            self.self_employment_net_monthly or 0
        )

    def updated_with(
        self,
        facts: "IntakeFacts",
        supplemental: "SupplementalFacts | None" = None,
    ) -> "HouseholdProfile":
        """This profile overlaid with any newly-stated facts.

        Phase-2 feedback rounds extract ONLY that round's new text
        (see the screen router), so most fields come back None. None
        means "not mentioned this round", never "unset it" — the
        carried value survives. Non-null values override, so a
        correction ("actually my rent is $2,000") takes effect.

        Only `IntakeFacts`/`SupplementalFacts` fields are overlaid —
        `IntakeExtraction`'s bookkeeping fields are control flow, not
        household facts. The result is re-validated, so a bad overlay
        raises instead of reaching the engine.
        """
        updates = facts.model_dump(
            include=set(IntakeFacts.model_fields), exclude_none=True
        )
        if supplemental is not None:
            updates.update(supplemental.model_dump(exclude_none=True))
        if "state" in updates:
            updates["state"] = updates["state"].upper()
        self._ignore_a_bare_zero_count(updates)
        self._sanitize_age_lists(updates)
        self._keep_totals_holding_receipts(updates)
        self._drop_carried_ages_contradicting_count(updates)
        merged = HouseholdProfile(**{**self.model_dump(), **updates})
        return merged._with_adult_ages_reconciled(self, updates)

    def _with_adult_ages_reconciled(
        self, carried: "HouseholdProfile", updates: dict
    ) -> "HouseholdProfile":
        """This merged profile, with the person asking and the adults
        list agreeing after a round that restated only one of them.

        `adult_age` is the person asking and `adult_ages` lists the
        adults, that person included, but a round overlays each field
        only when it states it, so the other one can keep a superseded
        age ("I'm 34", then "we're 70 and 72" leaves a 34 beside
        [70, 72], and a 34-year-old nobody asked about).

        - A restated list, with the household size restated in the same
          round, that covers every adult (as many ages as adults) and no
          longer holds the carried `adult_age`: that age is superseded.
          In a one-adult household the list's single age is the person
          asking; with several adults there is no telling which entry is
          them, so `adult_age` is cleared. Without the size in the round
          the list says nothing about who else lives there ("my mother
          is 80" adds an adult as readily as "I'm actually 80" corrects
          one), so the carried `adult_age` stays; so it does when the
          list has room left.
        - A restated `adult_age` alone: the carried list entry that held
          the old age takes the new one; a one-adult list is replaced.
          A list that cannot be placed is left alone, since there is no
          telling which adult is the person asking.
        - A restated size alone that leaves the carried list with more
          ages than adults ("we're two" then "it's just me"): the list
          cannot all be current. A one-adult household keeps the person
          asking; otherwise the list is cleared (no age stated), since
          there is no telling who left.
        """
        adults = max(self.household_size - self.num_children, 0)
        asker = self.adult_age
        ages = list(self.adult_ages) if self.adult_ages else None
        restated_list = "adult_ages" in updates
        restated_asker = "adult_age" in updates
        restated_size = "household_size" in updates
        if restated_list and not restated_asker and asker is not None:
            if (
                restated_size
                and ages
                and asker not in ages
                and len(ages) >= adults
            ):
                asker = ages[0] if adults == 1 and len(ages) == 1 else None
        elif restated_asker and not restated_list and ages:
            old = carried.adult_age
            if old is not None and old in ages:
                ages[ages.index(old)] = asker
            elif old is None and adults == 1 and len(ages) == 1:
                ages = [asker]
        if restated_size and not restated_list and ages and len(ages) > adults:
            ages = [asker] if adults == 1 and asker in ages else None
        if asker == self.adult_age and ages == (self.adult_ages or None):
            return self
        return HouseholdProfile(
            **{**self.model_dump(), "adult_age": asker, "adult_ages": ages}
        )

    def restates_children_as_adults(self, facts: "IntakeFacts") -> bool:
        """Whether this round lists ages of 19 and over where the
        profile carries children, and no age under 19.

        "My kids are 22 and 25" after the profile carries children aged
        4 and 9 could mean extra grown children, or that an age was
        mistyped; the text cannot say which. `updated_with` keeps the
        carried children (dropping them on a guess was itself a High
        finding), so the router uses this to ask the person instead.
        Ages the profile would not accept do not count as a statement.
        """
        if self.num_children <= 0 or not facts.child_ages:
            return False
        return _usable_ages(facts.child_ages) is not None and (
            _usable_ages(facts.child_ages, under=CHILD_AGE_LIMIT) is None
        )

    def states_no_children(self, facts: "IntakeFacts") -> bool:
        """Whether this round says 0 children while children are carried.

        `_ignore_a_bare_zero_count` drops that 0, so it changes nothing;
        this lets the router say so instead of staying silent. The 0 may
        also be the model's default for a round about something else, so
        the alert it raises must not claim the person said it.
        """
        return self.num_children > 0 and facts.num_children == 0

    def children_check(
        self, facts: "IntakeFacts", merged: "HouseholdProfile"
    ) -> dict:
        """What to ask the person about their children after a round,
        as the keyword arguments the alert component takes; empty when
        there is nothing to ask.

        The round either said "no children" (`check_kind` "none") or
        listed only grown-up ages (`"adults"`), and the overlay kept the
        carried children anyway. The alert describes what the report
        uses, so it is raised only when `merged` still holds exactly the
        carried children: a round that also stated its own count has
        changed them, and naming the old ones would be false.
        """
        if self.states_no_children(facts):
            kind = "none"
        elif self.restates_children_as_adults(facts):
            kind = "adults"
        else:
            return {}
        if (
            merged.num_children != self.num_children
            or merged.child_ages != self.child_ages
        ):
            return {}
        return {
            "kept_children": merged.num_children,
            "kept_ages": [
                a for a in merged.child_ages or [] if a < CHILD_AGE_LIMIT
            ],
            "check_kind": kind,
        }

    def _keep_totals_holding_receipts(self, updates: dict) -> None:
        """Keep the carried totals true when a round brings business
        receipts, by editing `updates` in place.

        The stated total and earned figure are meant to already contain
        the receipts (see `non_business_income_monthly`). A round that
        only describes a new business ("a side business, $500 in") has
        a carried total that never held those receipts, and the round's
        own extraction either leaves the total null or reports just the
        business. Left alone, the counting rules would subtract receipts
        the total never held and drop the carried wages. So the change
        in receipts is added to the carried figure instead.

        A carried profile that already showed a business without
        receipts is left alone: its total is read as holding the
        business already, and adding the receipts would count them
        twice. So is anything where the receipts are not the
        household's own income (an S-Corp, or an owner who said they
        are not self-employed).

        Limit: a new total above the new receipts is trusted as the
        all-in figure, since it could be a real correction.
        """
        receipts = updates.get("monthly_gross_receipts")
        if receipts is None:
            return
        structure = updates.get("business_structure", self.business_structure)
        self_employed = updates.get("is_self_employed", self.is_self_employed)
        if structure == BusinessStructure.s_corp or self_employed is False:
            return
        if self.monthly_gross_receipts is not None:
            change = receipts - self.monthly_gross_receipts
        elif self.is_self_employed is not True and (
            self.business_structure is None
        ):
            change = receipts
        else:
            return
        if change == 0:
            return
        for field in ("monthly_gross_income", "monthly_earned_income"):
            carried = getattr(self, field)
            if carried is None:
                continue
            stated = updates.get(field)
            if stated is None or stated <= receipts:
                updates[field] = max(carried + change, 0)

    def _ignore_a_bare_zero_count(self, updates: dict) -> None:
        """Take a 0 `num_children` out of `updates` when the profile
        already carries children, editing `updates` in place.

        The schema is a nullable int, so a 0 the model returns for a
        round about rent or income looks exactly like a stated "no
        children". Believing it would switch off the EITC child tier
        and Medicaid child coverage with no error, however the carried
        children were recorded: with ages that cover the count the
        validator would put the count back, but with partial ages
        (5 children, one age: 5 became 1) or none (3 became 0) it
        would not. So a 0 never lowers a carried count. The cost is
        that a bare "actually, no kids" cannot take effect; a stated
        positive count still can. With no carried children there is
        nothing to protect and the 0 stands.
        """
        if updates.get("num_children") == 0 and self.num_children > 0:
            del updates["num_children"]

    def _drop_carried_ages_contradicting_count(self, updates: dict) -> None:
        """Let a lower stated `num_children` stand, editing `updates`
        in place.

        `exclude_none=True` means a round can never clear or shorten
        the carried `child_ages` list, so a downward correction ("one
        of them is staying with his dad, so one kid") would otherwise
        be reversed by `_children_cover_stated_ages` at construction:
        the stale carried list would pin the count back up. Ages stated
        THIS round are fresh, not stale, and still win (the validator
        raises the count to them); only the carried list yields, and
        only when its under-19 ages are more than the corrected count.

        A bare 0 never gets here: `_ignore_a_bare_zero_count` has
        already taken it out of `updates`.
        """
        stated = updates.get("num_children")
        if stated is None or "child_ages" in updates:
            return
        carried_under_19 = [a for a in self.child_ages or [] if a < 19]
        if len(carried_under_19) > stated:
            updates["child_ages"] = None

    def _sanitize_age_lists(self, updates: dict) -> None:
        """Keep only the ages the profile would accept, editing
        `updates` in place.

        The same guard `to_profile` applies via `_usable_ages`:
        `IntakeFacts` deliberately carries no range or length limits,
        so one impossible age from the model must not raise a
        `ValidationError` inside the `HouseholdProfile` construction
        below — the screen router catches any overlay failure and keeps
        the carried profile, which would silently discard every other
        fact the round stated. Ages of 19 and over are not children's
        (see `_usable_ages`) and are dropped from `child_ages`. A list
        left with nothing usable means no age was stated this round, so
        the key is dropped and the carried list, and the count, survive.
        The same goes for the single `adult_age`: out of range means no
        age was stated, so the carried one survives.
        """
        if "adult_age" in updates:
            updates["adult_age"] = _usable_age(updates["adult_age"])
            if updates["adult_age"] is None:
                del updates["adult_age"]
        for field in ("child_ages", "adult_ages"):
            if field in updates:
                usable = _usable_ages(
                    updates[field],
                    under=CHILD_AGE_LIMIT if field == "child_ages" else None,
                )
                if usable is None:
                    del updates[field]
                else:
                    updates[field] = usable


class IntakeFacts(BaseModel):
    """Structured-output schema for the intake LLM call itself.

    Kept lean (facts only, no `missing_required`/`clarifying_question`)
    because Claude's structured-outputs feature rejects schemas past a
    complexity threshold — this model sits right under that limit.
    Deciding what's missing and how to ask for it is control flow, not
    an extracted fact, so it lives in Python (see `IntakeExtraction`
    and `app.llm.intake.extract`) rather than in this schema.

    Facts are extracted only when explicitly stated; anything unknown
    stays None.
    """

    state: str | None = Field(
        default=None,
        description="Two-letter US state/DC code, e.g. 'TX'.",
    )
    household_size: int | None = Field(
        default=None,
        description="People who buy and prepare food together.",
    )
    monthly_gross_income: float | None = Field(
        default=None,
        description="Total household income per month before taxes, "
        "in dollars, from every source. Business income counts at "
        "gross receipts, before business expenses — except an S-Corp's "
        "revenue, which is the company's, not the owner's: count what "
        "the owner is paid from it, not what the company took in. "
        "Convert annual/weekly amounts to monthly.",
    )
    monthly_earned_income: float | None = Field(
        default=None,
        description="Portion of monthly_gross_income from work (wages "
        "and business receipts together), if distinguishable.",
    )
    num_children: int | None = Field(
        default=None,
        description="Children under 19 in the household. Leave null "
        "unless the person stated how many; null, not 0, when children "
        "were not mentioned. 0 only if they said they have none.",
    )
    # Two more nullable fields than this took before: 15 of the 16
    # union-typed parameters the structured-output API allows per
    # request. One more and the intake call needs splitting, as the
    # supplemental facts are (tests/test_household_ages.py guards it).
    child_ages: list[int] | None = Field(
        default=None,
        description="Ages in years of the household's children under "
        "19, only the ones whose age was explicitly stated, e.g. [4, "
        "9]. Leave null if no child's age was stated; never estimate "
        "from words like 'toddler' or 'teen'; a child 19 or older "
        "belongs in adult_ages.",
    )
    adult_ages: list[int] | None = Field(
        default=None,
        description="Ages in years of the household's adults, "
        "including the person writing, only the ones whose age was "
        "explicitly stated. Leave null if none was stated.",
    )
    filing_status: FilingStatus | None = None
    has_elderly_or_disabled: bool | None = Field(
        default=None,
        description="Anyone in the household aged 60+ or disabled.",
    )
    is_pregnant: bool | None = None
    adult_age: int | None = Field(
        default=None, description="Age of the person asking, if stated."
    )
    annual_investment_income: float | None = None
    receives_ssdi: bool | None = Field(
        default=None,
        description="True if someone in the household receives SSDI "
        "(Social Security Disability Insurance) payments.",
    )
    months_on_ssdi: int | None = Field(
        default=None,
        description="How many months SSDI has been received, if "
        "stated ('two years on disability' = 24).",
    )
    has_als_or_esrd: bool | None = Field(
        default=None,
        description="True if ALS (Lou Gehrig's disease) or end-stage "
        "renal/kidney disease (dialysis or transplant) is mentioned.",
    )


class SupplementalHousingFacts(BaseModel):
    """First of two supplemental structured-output schemas.

    Split from a single `SupplementalFacts` call into this plus
    `SupplementalSelfEmploymentFacts` — two smaller sequential calls
    instead of one call carrying all 13 fields, to reduce exposure to
    Claude's structured-output grammar-compilation ceiling. Neither
    half is ever required.
    """

    monthly_housing_cost: float | None = Field(
        default=None,
        description="Monthly rent or mortgage payment, in dollars.",
    )
    monthly_utility_cost: float | None = Field(
        default=None,
        description="Monthly utility bills (electric, gas, water), "
        "separate from rent/mortgage.",
    )
    liquid_assets: float | None = Field(
        default=None,
        description="Cash on hand plus bank account balances, "
        "combined into one number.",
    )
    has_disability: bool | None = Field(
        default=None,
        description="True if the person or someone in the household "
        "has a disability — distinct from being elderly.",
    )
    is_veteran: bool | None = Field(
        default=None,
        description="True if the person or someone in the household "
        "is a military veteran.",
    )
    monthly_dependent_care_cost: float | None = Field(
        default=None,
        description="Monthly cost of child care or care for a "
        "dependent that enables work or job searching.",
    )
    monthly_medical_expenses: float | None = Field(
        default=None,
        description="Monthly out-of-pocket medical expenses for an "
        "elderly or disabled household member.",
    )
    household_has_noncitizen_member: NoncitizenAnswer | None = Field(
        default=None,
        description="Whether anyone in the household is not a U.S. "
        "citizen. 'yes' only if the person says so; 'no' only if they "
        "say everyone in the household is a citizen; "
        "'prefer_not_to_say' only if they say they would rather not "
        "answer. Otherwise null. Never infer it from a name, language, "
        "country, or anything else.",
    )


class SupplementalSelfEmploymentFacts(BaseModel):
    """Second of two supplemental structured-output schemas.

    See `SupplementalHousingFacts` for why this is a separate call.
    """

    is_self_employed: bool | None = Field(
        default=None,
        description="True if any of the person's income comes from "
        "their own business, alone or on top of a job. False only if "
        "they say they have no business income.",
    )
    business_structure: BusinessStructure | None = Field(
        default=None,
        description="How the person's business is structured, if "
        "self-employed and stated.",
    )
    monthly_gross_receipts: float | None = Field(
        default=None,
        description="Total business revenue per month before "
        "expenses, for a sole proprietor/1099 contractor or a side "
        "business. Already counted inside monthly_gross_income.",
    )
    monthly_business_expenses: float | None = Field(
        default=None,
        description="Monthly business expenses/costs of doing "
        "business, to subtract from gross receipts.",
    )
    monthly_w2_wages_from_business: float | None = Field(
        default=None,
        description="Monthly W-2 salary the person pays themselves "
        "from their own S-Corp, separate from distributions.",
    )
    monthly_k1_distributions: float | None = Field(
        default=None,
        description="Monthly K-1 profit distributions from an "
        "S-Corp, separate from W-2 wages.",
    )


class SupplementalFacts(
    SupplementalHousingFacts, SupplementalSelfEmploymentFacts
):
    """Combined supplemental facts, merged from two extraction calls.

    `app.llm.supplemental.extract_supplemental` runs the housing and
    self-employment schemas as two separate `messages.parse` calls and
    merges the results into this type, which is what the rest of the
    app (routers, `HouseholdProfile.to_profile`, tests) still consumes
    — the two-call split is an internal detail of the extraction step,
    not a change to callers' contract.
    """


def _usable_age(age: int | None) -> int | None:
    """One age if the profile would accept it, else None (not stated)."""
    return age if age is not None and 0 <= age <= 130 else None


def _usable_ages(
    ages: list[int] | None, under: int | None = None
) -> list[int] | None:
    """The ages that fit the profile, dropping what it would reject.

    `IntakeFacts` deliberately carries no range or length constraints
    (the structured-output schema the LLM sees may not), and the
    routers call `to_profile` unguarded, so one impossible age from the
    model must not turn a whole screening into a `ValidationError`.
    Out-of-range entries (same bounds as `Age`) are dropped and an
    over-long list is capped at one household's worth; nothing left
    means no usable age was stated, i.e. None.

    `under` keeps only ages below it. `child_ages` holds the children
    `num_children` counts, and the model is told so, but it may still
    file a 22-year-old there ("my oldest is 22"). That is not a
    statement about the minors: it must neither pass for a full list of
    the children nor reach the engine's count. The age is dropped
    rather than moved to `adult_ages`, where a list replaced wholesale
    each round would lose the carried adults, or gain a duplicate of
    one already there. The filter runs before the cap, so minors listed
    after twenty adult ages are not cut off.
    """
    kept = [
        a for a in ages or [] if 0 <= a <= 130 and (under is None or a < under)
    ]
    return kept[:MAX_HOUSEHOLD] or None


class IntakeExtraction(IntakeFacts):
    """`IntakeFacts` plus the missing-fact bookkeeping the app needs.

    `app.llm.intake.extract` builds this from the LLM's `IntakeFacts`
    output and Python-computed `missing_required`/`clarifying_question`
    — never from a second model field the LLM fills in itself.
    """

    missing_required: list[str] = Field(
        default_factory=list,
        description="Required fields (state, household_size, "
        "monthly_gross_income) that could not be extracted.",
    )
    clarifying_question: str | None = Field(
        default=None,
        description="ONE friendly question asking for all missing "
        "required facts at once. None if nothing is missing.",
    )

    def to_profile(
        self, supplemental: SupplementalFacts | None = None
    ) -> HouseholdProfile:
        """Build an engine profile; raises if required facts missing."""
        extra = (
            supplemental.model_dump(exclude_none=True) if supplemental else {}
        )
        return HouseholdProfile(
            state=(self.state or "").upper(),
            household_size=self.household_size or 0,
            monthly_gross_income=(
                self.monthly_gross_income
                if self.monthly_gross_income is not None
                else -1
            ),
            monthly_earned_income=self.monthly_earned_income,
            num_children=self.num_children or 0,
            child_ages=_usable_ages(self.child_ages, under=CHILD_AGE_LIMIT),
            adult_ages=_usable_ages(self.adult_ages),
            filing_status=self.filing_status or FilingStatus.single,
            has_elderly_or_disabled=self.has_elderly_or_disabled,
            is_pregnant=bool(self.is_pregnant),
            adult_age=_usable_age(self.adult_age),
            annual_investment_income=self.annual_investment_income,
            receives_ssdi=bool(self.receives_ssdi),
            months_on_ssdi=self.months_on_ssdi,
            has_als_or_esrd=bool(self.has_als_or_esrd),
            **extra,
        )


class Status(StrEnum):
    likely_eligible = "likely_eligible"
    possibly_eligible = "possibly_eligible"
    likely_ineligible = "likely_ineligible"
    undetermined = "undetermined"


class Caveat(BaseModel):
    """A fixed-text warning attached to a result, never a change to it.

    The status stays whatever the program's rules produced; a caveat
    says what that status does not cover. `certainty` is "applies" when
    the stated facts settle that the caveat's rule reaches this
    household, and "may_apply" when a missing fact leaves it open, so
    the wording can say so instead of staying silent.
    """

    code: str
    certainty: Literal["applies", "may_apply"]
    text: str
    # Where to get help with what the warning describes, if anywhere.
    help_url: str | None = None


class Determination(BaseModel):
    """Auditable per-program result from the deterministic engine."""

    program: str
    program_name: str
    status: Status
    reasons: list[str]
    estimated_benefit: str | None = None
    # What this result checked and what it did not (app.engine.coverage).
    modeled: list[str] = Field(default_factory=list)
    not_modeled: list[str] = Field(default_factory=list)
    apply_url: str
    data_vintage: str
    source_url: str
    data_stale: bool = False
    caveats: list[Caveat] = Field(default_factory=list)


class ExplanationSection(BaseModel):
    """One program's plain-language write-up in the summary card."""

    heading: str = Field(
        description="The program name this section covers, or a "
        "short label like 'Next steps'."
    )
    points: list[str] = Field(
        description="2-4 short, plain-language bullet points: what "
        "the result means, then the single next step."
    )


class Explanation(BaseModel):
    """Structured-output schema for the explanation LLM pass.

    Rendered as real headings/lists (see ExplanationCard.jinja)
    instead of markdown-in-plain-text, so formatting can't leak as
    literal asterisks/hashes.
    """

    intro: str = Field(
        description="1-2 warm opening sentences, no program specifics."
    )
    sections: list[ExplanationSection]
    closing: str = Field(
        description="Closing note: these are screening estimates, "
        "and local mutual aid remains a great resource alongside "
        "these programs."
    )


class ResourceLink(BaseModel):
    """A single web-search result — informational, not a determination."""

    title: str
    url: str
    snippet: str = ""


class ResourceSearch(BaseModel):
    """Tavily results for one poorly-matched program.

    Explicitly non-authoritative and possibly state-specific —
    kept separate from `Determination` so the UI never conflates
    "provided as-is" web results with the deterministic federal
    screening above.
    """

    program_name: str
    query: str
    results: list[ResourceLink]
