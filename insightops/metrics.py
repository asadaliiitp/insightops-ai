"""The metric registry: what each metric needs, how it is calculated, and why it is blocked."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from .contracts import AmountBasis, Blocker, IdScope, MappingSpec, Metric, Role, SignRule
from .typed import CURRENCIES, TypedEvents, exact_sum, repeated_order_totals, scoped_ids

METRIC_VERSION = "1"
REPEATED_TOTALS = "REPEATED_TOTALS"
ORDER_COUNT, UNITS, NET_SALES = "order_count", "units", "net_sales"


# A hyphen lets a line break after it, which could separate the sign from its figure.
MINUS = "\u2212"


def format_money(minor: int, currency: str) -> str:
    places = CURRENCIES[currency]
    return f"{currency} {Decimal(minor).scaleb(-places):,.{places}f}".replace("-", MINUS)


def format_quantity(value: Decimal) -> str:
    return f"{value:,f}".replace("-", MINUS)


def _rows(events: TypedEvents, problem: str) -> str:
    rows = events.problems[problem]
    shown = ", ".join(f"{r:,}" for r in rows[:5])
    return f"{len(rows):,} row(s): {shown}{', …' if len(rows) > 5 else ''}"


def _problems(events: TypedEvents, wanted: dict[str, tuple[str, str]]) -> Iterable[Blocker]:
    for problem, (message, fix) in wanted.items():
        if problem in events.problems:
            yield Blocker(message=f"{message} ({_rows(events, problem)}).", fix=fix)


def _blank_note(events: TypedEvents, problem: str, what: str) -> tuple[str, ...]:
    if problem not in events.problems:
        return ()
    return (f"Leaves out {_rows(events, problem)}, which have no {what}.",)


def _sign_blockers(spec: MappingSpec, events: TypedEvents, name: str) -> Iterable[Blocker]:
    if spec.sign_rule is None:
        yield Blocker(
            message="How returns are recorded is not confirmed.",
            fix="Choose the returns rule on the Mapping screen.",
        )
    if spec.sign_rule is SignRule.KIND and spec.column(Role.EVENT_KIND) is None:
        yield Blocker(
            message="The returns rule needs a sale or return column.",
            fix="Map that column, or choose the rule for already signed values.",
        )
    if spec.sign_rule is SignRule.KIND:
        yield from _problems(
            events,
            {
                "kind_unreadable": (
                    "The sale or return column has other values",
                    "Use only SALE and RETURN in the source.",
                ),
                "kind_blank": (
                    "Some rows do not say sale or return",
                    "Fill in SALE or RETURN in the source.",
                ),
                f"{name}_already_signed": (
                    "Some values are already negative, so subtracting returns again would be wrong",
                    "Choose the rule for already signed values, or correct the source.",
                ),
            },
        )
    else:
        yield from _problems(
            events,
            {
                f"{name}_sign_conflict": (
                    "Some signs disagree with the sale or return column",
                    "Choose the rule that uses the sale or return column, or correct the source.",
                )
            },
        )


def _order_count(spec: MappingSpec, events: TypedEvents) -> Metric:
    blockers: list[Blocker] = []
    value = None
    if spec.column(Role.ORDER_ID) is None:
        blockers.append(
            Blocker(
                message="No column is mapped as an order ID.",
                fix="Map the order ID column. Rows are never counted as orders.",
            )
        )
    elif spec.id_scope is None:
        blockers.append(
            Blocker(
                message="Where an ID is unique is not confirmed.",
                fix="Choose the ID scope on the Mapping screen.",
            )
        )
    else:
        ids = scoped_ids(events, Role.ORDER_ID, spec.id_scope)
        if ids is None:
            blockers.append(
                Blocker(
                    message="The ID scope uses a store or date that is not mapped.",
                    fix="Map the store and date, or choose another ID scope.",
                )
            )
        else:
            blockers.extend(_scope_problems(spec.id_scope, events))
            value = str(ids.nunique())
    return Metric(
        metric_id=ORDER_COUNT,
        metric_version=METRIC_VERSION,
        name="Orders",
        formula="Count of distinct, nonblank order IDs within the confirmed scope",
        unit="orders",
        value=value,
        display=f"{int(value):,}" if value else None,
        blockers=tuple(blockers),
        notes=_blank_note(events, "order_id_blank", "order ID"),
    )


def _scope_problems(scope: IdScope, events: TypedEvents) -> Iterable[Blocker]:
    fix = "Correct these rows in the source."
    if scope is not IdScope.FILE:
        yield from _problems(events, {"store_id_blank": ("Some rows have no store", fix)})
    if scope is IdScope.STORE_DAY:
        yield from _problems(
            events,
            {
                "date_blank": ("Some rows have no date", fix),
                "date_unreadable": ("Some dates cannot be read", fix),
            },
        )


def _units(spec: MappingSpec, events: TypedEvents) -> Metric:
    blockers: list[Blocker] = []
    value = None
    if spec.column(Role.QUANTITY) is None:
        blockers.append(
            Blocker(message="No column is mapped as a quantity.", fix="Map the quantity column.")
        )
    else:
        if not spec.quantity_unit:
            blockers.append(
                Blocker(
                    message="The quantity unit is not confirmed.",
                    fix="Name the one unit that every row uses.",
                )
            )
        blockers.extend(_sign_blockers(spec, events, "quantity"))
        blockers.extend(
            _problems(
                events,
                {
                    "quantity_unreadable": (
                        "Some quantities are not numbers",
                        "Correct these rows in the source.",
                    )
                },
            )
        )
        if not blockers:
            value = f"{exact_sum(events.frame[Role.QUANTITY.value].dropna()):f}"
    return Metric(
        metric_id=UNITS,
        metric_version=METRIC_VERSION,
        name="Net quantity",
        formula="Sum of quantity, with returns subtracted once",
        unit=spec.quantity_unit or "",
        value=value,
        display=f"{format_quantity(Decimal(value))} {spec.quantity_unit}" if value else None,
        blockers=tuple(blockers),
        notes=_blank_note(events, "quantity_blank", "quantity"),
    )


def _currency_blockers(spec: MappingSpec, events: TypedEvents) -> Iterable[Blocker]:
    if len(events.currencies_found) > 1:
        yield Blocker(
            message=f"The file mixes currencies: {', '.join(events.currencies_found[:5])}.",
            fix="Upload one currency at a time. Amounts are not converted.",
        )
    elif events.currency is None:
        yield Blocker(
            message="The currency is not confirmed.",
            fix="Choose the currency, or map a currency column.",
        )
    elif events.currency not in CURRENCIES:
        yield Blocker(
            message=f"The currency {events.currency[:10]} is not supported.",
            fix=f"Supported currencies: {', '.join(CURRENCIES)}.",
        )
    yield from _problems(
        events,
        {"currency_blank": ("Some rows have no currency", "Fill in the currency in the source.")},
    )


def _basis_blockers(spec: MappingSpec, events: TypedEvents) -> Iterable[Blocker]:
    if spec.amount_basis is None:
        yield Blocker(
            message="What each amount covers is not confirmed.",
            fix="Say whether an amount belongs to its row or to the whole order.",
        )
        return
    has_orders = spec.column(Role.ORDER_ID) is not None
    ids = scoped_ids(events, Role.ORDER_ID, spec.id_scope) if has_orders and spec.id_scope else None
    if spec.amount_basis is AmountBasis.ORDER_TOTAL:
        if ids is None:
            yield Blocker(
                message="Order totals cannot be checked for repeats without an order ID.",
                fix="Map the order ID and choose its scope.",
            )
        elif ids.duplicated().any():
            yield Blocker(
                message="Order totals repeat on several rows, so adding them would count them "
                "more than once.",
                fix="Upload a file with one amount per row, or with one row per order.",
            )
    elif has_orders and spec.id_scope and not spec.repeats_checked:
        repeats = repeated_order_totals(events, spec.id_scope)
        if repeats:
            yield Blocker(
                message=f"All {repeats:,} order(s) with several rows show the same amount on every "
                "row. These may be repeated order totals.",
                fix="Check the source. If they really are row amounts, tick the confirmation on "
                "the Mapping screen.",
                code=REPEATED_TOTALS,
            )


def _net_sales(spec: MappingSpec, events: TypedEvents) -> Metric:
    blockers: list[Blocker] = []
    value = display = None
    if spec.column(Role.REVENUE) is None:
        blockers.append(
            Blocker(
                message="No column is mapped as a sales amount.", fix="Map the sales amount column."
            )
        )
    else:
        blockers.extend(_basis_blockers(spec, events))
        blockers.extend(_currency_blockers(spec, events))
        if spec.amount_scale is None:
            blockers.append(
                Blocker(
                    message="The amount scale is not confirmed.",
                    fix="Say whether amounts are in rupees or paise (main or smallest unit).",
                )
            )
        blockers.extend(_sign_blockers(spec, events, "amount"))
        blockers.extend(
            _problems(
                events,
                {
                    "amount_unreadable": (
                        "Some amounts are not numbers",
                        "Correct these rows in the source.",
                    ),
                    "amount_too_precise": (
                        "Some amounts are finer than the smallest currency unit",
                        "Check the amount scale, or correct these rows.",
                    ),
                },
            )
        )
        if not blockers:
            total = sum(events.frame[Role.REVENUE.value].dropna())
            value, display = str(total), format_money(total, events.currency)
    notes = list(_blank_note(events, "amount_blank", "amount"))
    if spec.repeats_checked:
        notes.append("The analyst confirmed that equal amounts within an order are row amounts.")
    return Metric(
        metric_id=NET_SALES,
        metric_version=METRIC_VERSION,
        name="Net sales",
        formula="Sum of sales minus returns, in whole minor units",
        unit=events.currency or "",
        value=value,
        display=display,
        blockers=tuple(blockers),
        notes=tuple(notes),
    )


def compute_metrics(spec: MappingSpec, events: TypedEvents) -> tuple[Metric, ...]:
    """Totals for the whole file. A blocked metric never carries a value."""
    found = (_net_sales(spec, events), _order_count(spec, events), _units(spec, events))
    return tuple(m if m.available else without_value(m) for m in found)


def without_value(metric: Metric) -> Metric:
    return metric.model_copy(update={"value": None, "display": None})
