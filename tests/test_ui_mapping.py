"""Mapping and Overview journeys through the real Streamlit script."""

from insightops.contracts import AmountBasis, AmountScale, Grain, IdScope, Role, SignRule

from .helpers import settle


def words(app):
    kinds = (app.markdown, app.title, app.caption, app.info, app.warning, app.error, app.success)
    figures = [f"{m.label} {m.value}" for m in app.metric]
    return " ".join([*(e.value for kind in kinds for e in kind), *figures])


def go(app, page):
    app.radio(key="page").set_value(page).run()
    assert not app.exception


def pick(app, ending, value):
    box = next(s for s in app.selectbox if s.key and s.key.endswith(ending))
    box.set_value(value).run()
    assert not app.exception


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception
    settle(app)


def map_demo(app, key):
    click(app, f"demo_{key}")
    click(app, "to_mapping")
    pick(app, "_grain", Grain.TRANSACTION)
    pick(app, "_scope", IdScope.STORE_DAY)
    pick(app, "_basis", AmountBasis.ROW)
    pick(app, "_scale", AmountScale.MAJOR)
    app.text_input[0].set_value("units").run()
    click(app, "confirm_mapping")


def metrics(app):
    return {m.label: m.value for m in app.metric}


def upload(app, data):
    app.file_uploader(key="upload").upload("a.csv", data, "text/csv").run()
    click(app, "import")
    go(app, "Mapping")


def test_exploratory_then_reconciled(app):
    map_demo(app, "clean")
    assert app.radio(key="page").value == "Overview"
    assert metrics(app)["Net sales"] == "INR 180,000.00"
    assert "EXPLORATORY" in words(app) and "[Completeness unverified]" in words(app)
    click(app, "demo_controls")
    assert "RECONCILED" in words(app) and "[Completeness unverified]" not in words(app)
    assert "Not covered by the controls" in words(app)


def test_held_file_shows_evidence_and_no_figures(app):
    map_demo(app, "incomplete")
    click(app, "demo_controls")
    assert "HELD" in words(app) and not app.metric
    found = app.dataframe[0].value
    assert found["Expected"].tolist() == ["12"] and found["Found"].tolist() == ["0"]


def test_confirm_waits_for_the_row_meaning(app):
    click(app, "demo_clean")
    go(app, "Mapping")
    assert app.button(key="confirm_mapping").disabled
    pick(app, "_grain", Grain.OTHER)
    assert not app.button(key="confirm_mapping").disabled


def test_unconfirmed_choices_survive_a_visit_to_another_screen(app):
    click(app, "demo_clean")
    go(app, "Mapping")
    pick(app, "_grain", Grain.OTHER)
    pick(app, "_c07", "")
    go(app, "Profile")
    go(app, "Mapping")
    values = {s.key.split("_", 2)[2]: s.value for s in app.selectbox}
    assert values["grain"] is Grain.OTHER and values["c07"] == ""
    click(app, "reset_mapping")
    values = {s.key.split("_", 2)[2]: s.value for s in app.selectbox}
    assert values["grain"] is None and values["c07"] is Role.REGION


def test_missing_model_is_labelled_and_manual_mapping_still_works(app):
    click(app, "demo_clean")
    go(app, "Mapping")
    click(app, "ask_model")
    assert "Suggested by heading rules, not AI" in words(app)
    assert "local model was not used" in words(app)
    pick(app, "_grain", Grain.OTHER)
    click(app, "confirm_mapping")
    assert "Mapping 1 is confirmed" in words(app)


def test_repeated_order_totals_need_an_explicit_check(app):
    upload(app, b"Order ID,Amount\n1,500\n1,500\n2,80\n2,80\n")
    for ending, value in (
        ("_grain", Grain.ITEM),
        ("_scope", IdScope.FILE),
        ("_basis", AmountBasis.ROW),
        ("_scale", AmountScale.MAJOR),
        ("_currency", "INR"),
        ("_sign", SignRule.SIGNED),
    ):
        pick(app, ending, value)
    assert "order total was copied" in words(app)
    click(app, "confirm_mapping")
    assert "Net sales" not in metrics(app) and metrics(app)["Orders"] == "2"
    go(app, "Mapping")
    app.checkbox[0].check().run()
    click(app, "confirm_mapping")
    assert metrics(app)["Net sales"] == "INR 1,160.00"


def test_unclear_date_order_is_asked(app):
    upload(app, b"Date,Amount\n08/12/2026,5\n09/12/2026,6\n")
    assert "day-month or month-day" in words(app)
    assert "date order is not chosen" in words(app)


def test_change_in_another_window_appears_on_the_next_run(app):
    map_demo(app, "clean")
    from insightops.ui.state import coordinator

    view = app.session_state["view"]
    coordinator().add_demo_controls(view.snapshot.dataset_id)
    app.run()
    assert "RECONCILED" in words(app)
