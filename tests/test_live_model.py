"""B05: the only tests that use a real model. Skipped, never passed, when none is available."""

import os

import pytest

from insightops.ai.mapping_assistant import suggest_with_model
from insightops.ai.provider import ModelSettings, ModelUnavailable, OllamaModel
from insightops.contracts import Role
from insightops.demos import read_fixture
from insightops.pipeline import Coordinator
from insightops.profile import profile_table

from .helpers import csv_table

pytestmark = pytest.mark.live_model


@pytest.fixture(scope="module")
def model():
    settings = ModelSettings.from_env()
    settings = ModelSettings(
        settings.provider,
        settings.base_url,
        settings.model,
        float(os.environ.get("INSIGHTOPS_MODEL_TIMEOUT") or 180),
    )
    model = OllamaModel(settings)
    try:
        model.complete_json("Reply in JSON.", '{"ready": true}', {"type": "object"})
    except ModelUnavailable as problem:
        pytest.skip(f"BLOCKED, no real model: {problem}")
    return model


def test_real_model_maps_the_sales_example(model):
    profile = profile_table(csv_table(read_fixture("sales_clean.csv").decode()))
    found = suggest_with_model(profile, model)
    print(found.model_dump_json(indent=2))
    assert found.mode == "model", found.fallback_reason
    roles = {c.heading: s.role for c, s in zip(profile.columns, found.fields, strict=True)}
    assert roles["Order_Date"] is Role.EVENT_DATE
    assert roles["Amount_INR"] is Role.REVENUE


def test_real_model_reads_the_golden_questions(model, settings, clean_sales):
    """Real operations from the model. The figures always come from code."""
    app = Coordinator(settings, model)
    app.set_scope(clean_sales, *app.period_options(clean_sales)[1])
    seen = {}
    for question in (
        "Why did sales fall?",
        "Break that down by region",
        "Which store contributed most?",
        "How many rows are in this file?",
    ):
        answer = app.ask(clean_sales, question)
        print(question, answer.mode, answer.latency_ms, answer.tools)
        assert answer.mode == "model", answer.fallback_reason
        assert answer.outcome == "answered", answer.message
        assert answer.latency_ms < 30_000
        seen[question] = " ".join(f.text for f in answer.facts)
    assert "−INR 20,000.00 (−20.00%)" in seen["Why did sales fall?"]
    assert "Region North: −INR 25,000.00" in seen["Break that down by region"]
    assert "Store_ID A: −INR 25,000.00" in seen["Which store contributed most?"]
    assert "48 rows" in seen["How many rows are in this file?"]
    assert app.ask(clean_sales, "Forecast next month").outcome == "declined"


def test_real_model_does_not_fill_in_sales_for_a_table_without_any(model):
    profile = profile_table(csv_table(read_fixture("training_records.csv").decode()))
    found = suggest_with_model(profile, model)
    print(found.model_dump_json(indent=2))
    assert found.mode == "model", found.fallback_reason
    filled = {s.role for s in found.fields}
    assert not filled & {Role.REVENUE, Role.QUANTITY, Role.ORDER_ID, Role.EVENT_KIND}
