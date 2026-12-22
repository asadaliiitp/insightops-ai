"""Approved column meanings, heading rules, and validation of a confirmed mapping."""

from __future__ import annotations

import re

from .contracts import (
    CandidateType,
    ColumnProfile,
    Confidence,
    MappingSpec,
    Profile,
    Role,
    SignRule,
    Suggestion,
    SuggestionSet,
)
from .errors import ErrorCode, InsightOpsError
from .typed import CURRENCIES
from .values import DATE_READERS

_NUMBERS = frozenset({CandidateType.INTEGER, CandidateType.DECIMAL})
_CODES = frozenset({CandidateType.INTEGER, CandidateType.IDENTIFIER, CandidateType.TEXT})
_LABELS = _CODES | {CandidateType.BOOLEAN}
COMPATIBLE: dict[Role, frozenset[CandidateType]] = {
    Role.EVENT_DATE: frozenset({CandidateType.DATE}),
    Role.REVENUE: _NUMBERS,
    Role.QUANTITY: _NUMBERS,
    Role.ORDER_ID: _CODES,
    Role.TRANSACTION_ID: _CODES,
    Role.STORE_ID: _CODES,
    Role.PRODUCT: _CODES,
    Role.REGION: _CODES,
    Role.CATEGORY: _CODES,
    Role.EVENT_KIND: frozenset({CandidateType.TEXT}),
    Role.CURRENCY: frozenset({CandidateType.TEXT}),
    Role.DIMENSION: _LABELS,
    Role.IGNORE: frozenset(CandidateType),
}
# These may be given to several columns. Every other role belongs to one column.
REPEATABLE = frozenset({Role.DIMENSION, Role.IGNORE})

_ALIASES: dict[Role, tuple[str, ...]] = {
    Role.EVENT_DATE: (
        *("date", "order date", "business date", "transaction date", "invoice date"),
        *("sale date", "sales date", "txn date", "event date"),
    ),
    Role.REVENUE: (
        *("amount", "revenue", "sales", "net sales", "total amount", "order total"),
        *("sales amount", "net amount", "line total", "turnover"),
    ),
    Role.QUANTITY: ("quantity", "qty", "units", "units sold", "quantity sold"),
    Role.ORDER_ID: (
        *("order id", "order no", "order number", "invoice id", "invoice no"),
        "invoice number",
    ),
    Role.TRANSACTION_ID: (
        *("transaction id", "transaction no", "transaction number", "txn id"),
        *("receipt id", "receipt no", "receipt number"),
    ),
    Role.STORE_ID: ("store", "store id", "store code", "shop", "shop id", "outlet", "branch"),
    Role.PRODUCT: ("product", "product name", "item", "item name", "sku", "product id"),
    Role.REGION: ("region", "zone", "territory", "sales region"),
    Role.CATEGORY: ("category", "product category", "department"),
    Role.EVENT_KIND: ("kind", "event kind", "event type", "transaction type", "sale type"),
    Role.CURRENCY: ("currency", "currency code"),
}
# Words showing that an amount is not additive sales.
_NOT_SALES = frozenset(
    ["price", "rate", "cost", "tax", "discount", "average", "avg", "target", "budget", "percent"]
)
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")


def compatible_roles(kind: CandidateType) -> tuple[Role, ...]:
    return tuple(role for role in Role if kind in COMPATIBLE[role])


def _suggest_one(column: ColumnProfile) -> Suggestion:
    def answer(role: Role | None, confidence: Confidence, reason: str) -> Suggestion:
        return Suggestion(
            column_id=column.column_id, role=role, confidence=confidence, reason=reason
        )

    if column.candidate_type is CandidateType.EMPTY:
        return answer(Role.IGNORE, Confidence.HIGH, "The column has no values")
    words = [w.lower() for w in _WORDS.findall(column.heading)]
    heading = f" {' '.join(words)} "
    matches = [
        (len(alias), role, alias)
        for role, aliases in _ALIASES.items()
        for alias in aliases
        if f" {alias} " in heading
    ]
    if not matches:
        return answer(None, Confidence.LOW, "The heading does not match a known meaning")
    _, role, alias = max(matches, key=lambda match: match[0])
    if role is Role.REVENUE and _NOT_SALES.intersection(words):
        return answer(None, Confidence.LOW, "The heading does not describe additive sales")
    if column.candidate_type not in COMPATIBLE[role]:
        return answer(
            None,
            Confidence.LOW,
            f"The heading suggests {role.value}, but the values look like {column.candidate_type}",
        )
    exact = heading.strip() == alias
    return answer(
        role,
        Confidence.HIGH if exact else Confidence.MEDIUM,
        f"The heading {'is' if exact else 'contains'} “{alias}” and the values fit",
    )


def suggest_by_rules(profile: Profile) -> SuggestionSet:
    return SuggestionSet(
        mode="rules", fields=settle(profile, [_suggest_one(c) for c in profile.columns])
    )


def settle(profile: Profile, proposed: list[Suggestion]) -> tuple[Suggestion, ...]:
    """Enforce types and one column per role. Doubtful suggestions become unresolved."""
    given = {s.column_id: s for s in proposed}
    settled: dict[str, Suggestion] = {}
    for column in profile.columns:
        s = given.get(column.column_id) or Suggestion(
            column_id=column.column_id,
            role=None,
            confidence=Confidence.LOW,
            reason="No suggestion was given",
        )
        if s.role and column.candidate_type not in COMPATIBLE[s.role]:
            s = s.model_copy(
                update={
                    "role": None,
                    "confidence": Confidence.LOW,
                    "reason": f"{s.role.value} does not fit {column.candidate_type} values",
                }
            )
        elif s.role and s.confidence is Confidence.LOW:
            s = s.model_copy(update={"role": None, "reason": f"Perhaps {s.role.value}: {s.reason}"})
        settled[column.column_id] = s
    order = {Confidence.HIGH: 0, Confidence.MEDIUM: 1, Confidence.LOW: 2}
    for role in Role:
        rivals = [s for s in settled.values() if s.role is role]
        if role in REPEATABLE or len(rivals) < 2:
            continue
        best = min(order[s.confidence] for s in rivals)
        leaders = [s for s in rivals if order[s.confidence] == best]
        for s in rivals:
            if len(leaders) > 1 or s is not leaders[0]:
                settled[s.column_id] = s.model_copy(
                    update={
                        "role": None,
                        "confidence": Confidence.LOW,
                        "reason": f"More than one column could be {role.value}",
                    }
                )
    return tuple(settled[c.column_id] for c in profile.columns)


def starting_spec(profile: Profile, suggestions: SuggestionSet) -> MappingSpec:
    """Fill in only what the values themselves show. The rest stays a question."""
    roles = {s.column_id: s.role for s in suggestions.fields}
    columns = {c.column_id: c for c in profile.columns}
    spec = MappingSpec(roles=roles)
    date_column = spec.column(Role.EVENT_DATE)
    return spec.model_copy(
        update={
            "date_format": columns[date_column].date_format if date_column else None,
            "sign_rule": SignRule.KIND
            if spec.column(Role.EVENT_KIND) and not _has_negative(columns, spec)
            else None,
        }
    )


def _has_negative(columns: dict[str, ColumnProfile], spec: MappingSpec) -> bool:
    mapped = (spec.column(Role.REVENUE), spec.column(Role.QUANTITY))
    return any((columns[c].minimum or "").startswith("-") for c in mapped if c)


def tidy_spec(spec: MappingSpec) -> MappingSpec:
    """Drop answers to questions that the chosen roles no longer ask."""
    has = {role: spec.column(role) is not None for role in Role}
    changes: dict[str, object] = {}
    if not has[Role.EVENT_DATE]:
        changes["date_format"] = None
    if not has[Role.REVENUE]:
        changes |= {"amount_scale": None, "amount_basis": None, "repeats_checked": False}
    if not has[Role.REVENUE] or has[Role.CURRENCY]:
        changes["currency"] = None
    if not has[Role.QUANTITY]:
        changes["quantity_unit"] = None
    if not (has[Role.REVENUE] or has[Role.QUANTITY]):
        changes["sign_rule"] = None
    if not (has[Role.ORDER_ID] or has[Role.TRANSACTION_ID]):
        changes["id_scope"] = None
    return spec.model_copy(update=changes)


def mapping_errors(spec: MappingSpec, profile: Profile) -> tuple[str, ...]:
    """Reasons a mapping cannot be confirmed at all. Open questions are not errors."""
    columns = {c.column_id: c for c in profile.columns}
    errors = []
    if spec.roles.keys() != columns.keys():
        return ("The mapping does not list exactly the columns of this file.",)
    for role in Role:
        names = [columns[c].heading for c, r in spec.roles.items() if r is role]
        if len(names) > 1 and role not in REPEATABLE:
            errors.append(f"Only one column can be the {ROLE_NAMES[role].lower()}: {names}.")
    for column_id, role in spec.roles.items():
        column = columns[column_id]
        if role and column.candidate_type not in COMPATIBLE[role]:
            errors.append(
                f"“{column.heading}” holds {column.candidate_type} values, which cannot be the "
                f"{ROLE_NAMES[role].lower()}."
            )
    if spec.grain is None:
        errors.append("Say what one row represents.")
    if spec.date_format is not None and spec.date_format not in DATE_READERS:
        errors.append("The date order is not a supported choice.")
    if spec.currency is not None and spec.currency not in CURRENCIES:
        errors.append("The currency is not a supported choice.")
    if spec.quantity_unit is not None and not 0 < len(spec.quantity_unit.strip()) <= 30:
        errors.append("Give the quantity unit a name of up to 30 characters.")
    return tuple(errors)


def require_valid(spec: MappingSpec, profile: Profile) -> None:
    if errors := mapping_errors(spec, profile):
        raise InsightOpsError(
            ErrorCode.MAPPING_INVALID,
            " ".join(errors),
            "Correct the mapping and confirm it again. Nothing was saved.",
        )


ROLE_NAMES = {
    Role.EVENT_DATE: "Date",
    Role.REVENUE: "Sales amount",
    Role.QUANTITY: "Quantity",
    Role.ORDER_ID: "Order ID",
    Role.TRANSACTION_ID: "Transaction ID",
    Role.STORE_ID: "Store",
    Role.PRODUCT: "Product",
    Role.REGION: "Region",
    Role.CATEGORY: "Category",
    Role.EVENT_KIND: "Sale or return",
    Role.CURRENCY: "Currency",
    Role.DIMENSION: "Other grouping",
    Role.IGNORE: "Ignore",
}
