"""Saved configurations: what a repeated file must look like, and what was confirmed about it."""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

import pandas as pd
from pydantic import Field, ValidationError, field_validator, model_validator

from .analysis import ANALYSIS_VERSION
from .contracts import (
    AmountBasis,
    AmountScale,
    CandidateType,
    Evaluation,
    Grain,
    IdScope,
    MappingSpec,
    Profile,
    Record,
    Role,
    SignRule,
    Snapshot,
    TrustStatus,
)
from .errors import ErrorCode, InsightOpsError
from .mapping import COMPATIBLE, ROLE_NAMES
from .metrics import METRIC_VERSION, NET_SALES
from .quality import POLICY_VERSION

DATE_MARK = "{date}"
MARKER_SUFFIX = ".ready"
_MAX_CONFIG_BYTES = 1_000_000
_FILE_NAME = re.compile(r"[^<>:\"/\\|?*\x00-\x1f]+")


def _check_pattern(pattern: str) -> str:
    if pattern.count(DATE_MARK) != 1:
        raise ValueError(f"a file name must contain {DATE_MARK} once")
    if not _FILE_NAME.fullmatch(pattern) or not pattern.lower().endswith((".csv", ".xlsx")):
        raise ValueError("a file name must be a plain .csv or .xlsx name without a folder")
    return pattern


class ExpectedColumn(Record):
    heading: str
    type: CandidateType
    role: Role | None = None


class ConfirmedAnswers(Record):
    """MappingSpec without its columns, which are saved by heading instead of position."""

    grain: Grain
    id_scope: IdScope | None = None
    date_format: str | None = None
    currency: str | None = None
    amount_scale: AmountScale | None = None
    amount_basis: AmountBasis | None = None
    sign_rule: SignRule | None = None
    quantity_unit: str | None = None


class ControlFiles(Record):
    stores_pattern: str
    controls_pattern: str
    roster: tuple[str, ...] = Field(min_length=1)

    _patterns = field_validator("stores_pattern", "controls_pattern")(_check_pattern)


class RuleVersions(Record):
    policy: str
    metrics: str
    analysis: str
    decline_percent: str


class Configuration(Record):
    format_version: Literal["1"] = "1"
    name: str = Field(min_length=1, max_length=80)
    folder: str = Field(min_length=1)
    file_pattern: str
    sheet: str | None = None
    # How a writer shows that a file is complete: a final rename, or an extra marker file.
    ready: Literal["rename", "marker"]
    columns: tuple[ExpectedColumn, ...] = Field(min_length=1)
    answers: ConfirmedAnswers
    # The currency the confirmed file used, also when a column names it.
    currency_found: str | None = None
    controls: ControlFiles | None = None
    # The analyst's promise that each file is complete for its business date.
    dates_complete: bool = False
    metrics: tuple[str, ...] = ()
    rules: RuleVersions
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    run_at: dt.time = dt.time(8, 0)
    retry_at: dt.time = dt.time(8, 15)

    _pattern = field_validator("file_pattern")(_check_pattern)

    @model_validator(mode="after")
    def _consistent(self) -> Configuration:
        if self.retry_at <= self.run_at:
            raise ValueError("retry_at must be later than run_at")
        headings = [c.heading for c in self.columns]
        if len(set(headings)) != len(headings):
            raise ValueError("a column heading is listed twice")
        return self

    @property
    def config_id(self) -> str:
        """A name identifies a configuration. Saving it again makes a new revision."""
        return uuid5(NAMESPACE_URL, f"insightops:{self.name.casefold()}").hex

    def dataset_id(self, business_date: dt.date) -> str:
        """Each date has a dataset of its own, so a corrected file becomes its next revision."""
        return uuid5(NAMESPACE_URL, f"insightops:{self.config_id}:{business_date}").hex


class SavedConfiguration(Record):
    config_id: str
    revision: int
    config: Configuration
    saved_at: dt.datetime


def current_rules(decline_percent: object) -> RuleVersions:
    return RuleVersions(
        policy=POLICY_VERSION,
        metrics=METRIC_VERSION,
        analysis=ANALYSIS_VERSION,
        decline_percent=str(decline_percent),
    )


def _invalid(message: str, recovery: str) -> InsightOpsError:
    return InsightOpsError(ErrorCode.CONFIG_INVALID, message, recovery)


def _explain(problem: ValidationError) -> str:
    first = problem.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    text = first["msg"].removeprefix("Value error, ")
    return f"{where}: {text}" if where else text


def load_configuration(path: Path) -> Configuration:
    """Read a configuration file. A relative folder is taken from the file's own location."""
    try:
        if path.stat().st_size > _MAX_CONFIG_BYTES:
            raise ValueError
        content = json.loads(path.read_text(encoding="utf-8"))
        config = Configuration.model_validate(content)
    except ValidationError as cause:
        raise _invalid(
            f"The configuration is not valid. {_explain(cause)}.",
            "Correct the file, or save the configuration again from the app.",
        ) from cause
    except (OSError, ValueError) as cause:
        raise _invalid(
            "The configuration file could not be read.",
            "Check that the path is right and that the file is valid JSON.",
        ) from cause
    return config.model_copy(update={"folder": str((path.parent / config.folder).resolve())})


def build_configuration(
    *,
    name: str,
    folder: str,
    file_pattern: str,
    ready: str,
    dates_complete: bool,
    control_patterns: tuple[str, str] | None,
    snapshot: Snapshot,
    profile: Profile,
    evaluation: Evaluation,
    rules: RuleVersions,
) -> Configuration:
    """Save what was confirmed for the open file, so it can be reused on the next one."""
    if evaluation.mapping is None:
        raise _invalid("The mapping is not confirmed.", "Confirm the mapping first.")
    if evaluation.assessment.status not in (TrustStatus.RECONCILED, TrustStatus.EXPLORATORY):
        raise _invalid(
            f"This file is {evaluation.assessment.status.value}, so it is not a safe model for "
            "later files.",
            "Correct it first, or save the configuration from a file with usable figures.",
        )
    place = Path(folder.strip())
    if not folder.strip() or not place.is_absolute() or not place.is_dir():
        raise _invalid("That folder does not exist.", "Enter the full path of an existing folder.")
    if evaluation.control_set and not control_patterns:
        raise _invalid(
            "This dataset has controls, so later files need them too.",
            "Enter the names of the stores and controls files.",
        )
    spec = evaluation.mapping.spec
    controls = None
    if control_patterns:
        if not evaluation.control_set:
            raise _invalid(
                "Control files can be saved only after controls were attached once.",
                "Attach controls on Overview first, so the expected stores are known.",
            )
        controls = {
            "stores_pattern": control_patterns[0].strip(),
            "controls_pattern": control_patterns[1].strip(),
            "roster": evaluation.control_set.roster,
        }
    metrics = [m for m in evaluation.assessment.metrics if m.available]
    try:
        return Configuration.model_validate(
            {
                "name": " ".join(name.split()),
                "folder": str(place.resolve()),
                "file_pattern": file_pattern.strip(),
                "sheet": snapshot.sheet_name,
                "ready": ready,
                "columns": [
                    {
                        "heading": c.heading,
                        "type": c.candidate_type,
                        "role": spec.roles[c.column_id],
                    }
                    for c in profile.columns
                ],
                "answers": spec.model_dump(exclude={"roles", "repeats_checked"}),
                "currency_found": next((m.unit for m in metrics if m.metric_id == NET_SALES), None),
                "controls": controls,
                "dates_complete": dates_complete,
                "metrics": [m.metric_id for m in metrics],
                "rules": rules,
            }
        )
    except ValidationError as cause:
        raise _invalid(
            f"The configuration is not complete. {_explain(cause)}.", "Correct it and save again."
        ) from cause


def file_name(pattern: str, business_date: dt.date) -> str:
    return pattern.replace(DATE_MARK, business_date.isoformat())


def drift(
    config: Configuration, profile: Profile, frame: pd.DataFrame, rules: RuleVersions
) -> tuple[str, ...]:
    """Every way a file or the rules differ from what was confirmed. Column order may change."""
    found = {c.heading: c for c in profile.columns}
    expected = {c.heading: c for c in config.columns}
    problems = [f"“{h}” is missing" for h in expected if h not in found]
    problems += [f"“{h}” is new" for h in found if h not in expected]
    for heading, column in expected.items():
        now = found.get(heading)
        if now is None or column.role in (None, Role.IGNORE):
            continue
        if now.candidate_type not in COMPATIBLE[column.role]:
            problems.append(
                f"“{heading}” now holds {now.candidate_type} values, which do not fit "
                f"{ROLE_NAMES[column.role].lower()}"
            )
        elif column.role is Role.EVENT_DATE and now.date_format not in (
            None,
            config.answers.date_format,
        ):
            problems.append(f"“{heading}” now writes dates as {now.date_format}")
        elif column.role is Role.CURRENCY and config.currency_found:
            codes = {v.strip().upper() for v in frame[now.column_id].unique()} - {""}
            if codes != {config.currency_found}:
                shown = ", ".join(sorted(codes)[:3]) or "no currency"
                problems.append(f"“{heading}” now holds {shown}, not {config.currency_found}")
    if config.rules != rules:
        problems.append("the calculation rules changed since this configuration was saved")
    return tuple(problems)


def mapping_for(config: Configuration, profile: Profile) -> MappingSpec:
    """The confirmed mapping, matched to this file by heading. Use only without drift."""
    roles = {c.heading: c.role for c in config.columns}
    return MappingSpec(
        roles={c.column_id: roles[c.heading] for c in profile.columns},
        **config.answers.model_dump(),
    )
