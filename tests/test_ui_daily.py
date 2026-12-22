"""B07 on screen: save a setup, process dates, clear exceptions and delete an example."""

import shutil

from insightops.config import FIXTURE_DIR
from insightops.ui.daily_view import _name

from .test_ui_mapping import click, go, map_demo, words


def field(app, ending):
    boxes = [*app.text_input, *app.checkbox]
    return next(b for b in boxes if b.key.startswith("cfg_") and b.key.endswith(ending))


def button(app, ending):
    return next(b.key for b in app.button if b.key and b.key.endswith(ending))


def test_save_a_setup_process_dates_and_see_exceptions(app, tmp_path):
    inbox = shutil.copytree(FIXTURE_DIR / "inbox", tmp_path / "inbox")
    go(app, "Saved runs")
    assert "No configuration is saved yet" in words(app)
    go(app, "Sources")
    map_demo(app, "clean")
    go(app, "Saved runs")
    assert field(app, "_pattern").value == "sales_clean_{date}.csv"

    field(app, "_folder").set_value(str(tmp_path / "absent")).run()
    click(app, button(app, "_save"))
    assert "That folder does not exist" in words(app)

    field(app, "_folder").set_value(str(inbox)).run()
    field(app, "_name").set_value("Daily *sales*").run()
    field(app, "_pattern").set_value("sales_{date}.csv").run()
    field(app, "_complete").set_value(True).run()
    click(app, button(app, "_save"))
    assert "as revision 1" in words(app)

    app.date_input(key="config_date").set_value("2026-12-15").run()
    click(app, "run_date")
    assert "A draft report is ready" in words(app)
    app.date_input(key="config_date").set_value("2026-12-17").run()
    click(app, "run_date")
    assert "Needs attention" in [h.value for h in app.subheader] and "is missing" in words(app)

    click(app, next(b.key for b in app.button if b.key and b.key.startswith("inspect_")))
    assert app.session_state.page == "Mapping"
    assert _name("Daily sales, 2026-12-17") == "Daily sales"


def test_deleting_the_open_example_closes_it(app):
    click(app, "demo_staff")
    go(app, "Sources")
    assert app.button(key="delete_example").disabled
    next(c for c in app.checkbox if c.key.startswith("delete_sure")).set_value(True).run()
    click(app, "delete_example")
    assert "training records and everything made from it" in words(app)
    assert app.session_state.view is None and "What does this file contain?" in words(app)
    assert "Nothing saved yet" in words(app)
