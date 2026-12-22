"""Day 3 screens through the real Streamlit script."""

import pytest

from .test_ui_mapping import click, go, map_demo, words


def forget_replaced_buttons(block):
    """The harness keeps the disabled buttons drawn while busy, and then runs their callbacks.

    A browser removes them. Without this, the next click would also ask a starter question.
    """
    for index, child in list(block.children.items()):
        if getattr(child, "type", "") == "button" and child.disabled:
            del block.children[index]
        elif hasattr(child, "children"):
            forget_replaced_buttons(child)


def ask(app, question):
    app.chat_input(key="question").set_value(question).run()
    assert not app.exception
    forget_replaced_buttons(app.main)


def test_compare_ask_report_and_export(app):
    map_demo(app, "clean")
    assert "confirm the two periods" in words(app)
    click(app, "confirm_scope")
    assert "−20\\.00%" in words(app) and "Decline: 10% or more" in words(app)
    assert "[Completeness unverified]" in words(app)
    assert len(app.get("plotly_chart")) == 2

    go(app, "Ask")
    ask(app, "Why did sales fall?")
    assert "Read by built-in rules, not AI" in words(app)
    assert "cannot show what caused it" in words(app)
    add = next(b for b in app.button if b.key and b.key.startswith("add_"))
    add.click().run()
    assert "Open Reports" in words(app)

    go(app, "Reports")
    assert "DRAFT" in words(app) and "Question: Why did sales fall" in words(app)
    assert app.button(key="approve").disabled and app.button(key="return").disabled
    next(t for t in app.text_input if t.key.startswith("reviewer_")).set_value("Asha").run()
    click(app, "approve")
    assert "APPROVED" in words(app) and app.get("download_button")

    go(app, "Saved runs")
    assert "EXPLORATORY" in app.table[0].value["Result"].tolist()
    click(app, "open_run")
    assert app.radio(key="page").value == "Overview"


def test_held_file_offers_no_questions_or_approval(app):
    map_demo(app, "incomplete")
    click(app, "demo_controls")
    go(app, "Ask")
    assert not app.chat_input and "questions are off" in words(app)
    go(app, "Reports")
    keys = {b.key for b in app.button}
    assert "approve" not in keys and "cannot be approved" in words(app)
    assert "INR" not in words(app).replace("Amount\\_INR", "")


def test_filters_change_the_figures_and_reset(app):
    map_demo(app, "clean")
    click(app, "confirm_scope")
    region = next(m for m in app.multiselect if "_c07_" in m.key)
    region.set_value(["North"]).run()
    click(app, "confirm_scope")
    assert "Region is North" in words(app) and "35,000" in words(app)
    click(app, "reset_filters")
    assert "Region is North" not in words(app) and "80,000" in words(app)


def test_no_answers_leak_to_another_file(app):
    map_demo(app, "clean")
    go(app, "Ask")
    ask(app, "What are total sales?")
    assert "INR 180,000" in words(app)
    go(app, "Sources")
    click(app, "demo_staff")
    go(app, "Ask")
    assert "INR" not in words(app) and not app.chat_input
    go(app, "Reports")
    assert "PROFILE ONLY" in words(app) and "INR" not in words(app)


@pytest.mark.parametrize("page", ["Ask", "Reports", "Overview"])
def test_screens_without_a_file_say_what_to_do(app, page):
    go(app, page)
    assert "No file is open" in words(app)


def test_saved_runs_start_empty(app):
    go(app, "Saved runs")
    assert "Nothing has been run yet" in words(app)
