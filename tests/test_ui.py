"""Main journeys through the real Streamlit script."""

import pytest
from streamlit.testing.v1 import AppTest

from insightops.config import FIXTURE_DIR, PROJECT_ROOT
from insightops.text import esc
from insightops.ui.theme import _CSS

from .helpers import settle, workbook


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("INSIGHTOPS_DATA_DIR", str(tmp_path / "data"))
    return AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30).run()


def words(app):
    return " ".join(e.value for kind in (app.markdown, app.title, app.caption) for e in kind)


def metrics(app):
    return {m.label: m.value for m in app.metric}


def upload(app, name, data):
    return app.file_uploader(key="upload").upload(name, data, "application/octet-stream").run()


def test_first_screen_offers_three_sources_and_limits(app):
    assert not app.exception
    assert [t.label for t in app.tabs] == ["Upload", "Try demo", "Local history"]
    assert "50,000 rows" in words(app)


def test_demo_opens_its_profile(app):
    settle(app.button(key="demo_clean").click().run())
    assert not app.exception and not app.error
    assert app.radio(key="page").value == "Profile"
    assert metrics(app)["Rows"] == "48"
    assert "PROFILE ONLY" in words(app) and "Last refreshed" in words(app)
    preview = app.dataframe[0].value
    assert len(preview) == 10
    assert preview["Transaction_ID"].iloc[0] == "000001" and preview.index[0] == 2


def test_finding_shows_its_rows(app):
    settle(app.button(key="demo_staff").click().run())
    app.selectbox[0].select("parse_issues:c05").run()
    assert not app.exception
    assert app.dataframe[0].value["Score"].tolist() == ["absent", "absent"]


def test_workbook_needs_a_sheet_before_import(app):
    upload(app, "book.xlsx", (FIXTURE_DIR / "sales_workbook.xlsx").read_bytes())
    assert app.button(key="import").disabled
    app.selectbox[0].select("Orders").run()
    app.button(key="import").click().run()
    assert not app.exception and not app.error
    assert "Sheet: Orders" in words(app) and metrics(app)["Rows"] == "48"


def test_rejected_file_explains_and_the_next_file_works(app):
    upload(app, "bad.csv", b"a,a\n1,2\n")
    app.button(key="import").click().run()
    assert "Row 1 repeats a heading" in app.error[0].value
    assert "DUPLICATE" in app.error[0].value and app.radio(key="page").value == "Sources"
    app.file_uploader(key="upload").clear().run()
    assert not app.error
    upload(app, "good.csv", b"a,b\n1,2\n")
    assert not app.error
    app.button(key="import").click().run()
    assert metrics(app)["Rows"] == "1"


def test_unreadable_workbook_is_reported_on_selection(app):
    upload(app, "bad.xlsx", b"PK\x03\x04 damaged")
    assert "damaged" in app.error[0].value
    assert "import" not in {b.key for b in app.button}


def test_correction_becomes_a_revision_and_history_reopens_the_first(app):
    upload(app, "a.csv", b"id\n1\n")
    settle(app.button(key="import").click().run())
    assert "Imported 1 row(s)" in app.success[0].value
    app.radio(key="page").set_value("Sources").run()
    assert not app.success  # The message does not follow the user to another screen.
    upload(app, "b.csv", b"id\n1\n2\n")
    save_as = app.selectbox(key="save_as")
    save_as.select_index(1).run()
    settle(app.button(key="import").click().run())
    assert "Revision 2 (follows revision 1)" in words(app)
    app.radio(key="page").set_value("Sources").run()
    app.selectbox(key="history_choice").select_index(1).run()
    settle(app.button(key="open_history").click().run())
    assert "Revision 1" in words(app) and metrics(app)["Rows"] == "1"


def test_refresh_restores_the_open_snapshot(app):
    settle(app.button(key="demo_clean").click().run())
    fresh = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30)
    fresh.query_params["snapshot"] = app.query_params["snapshot"]
    fresh.run()
    assert not fresh.exception and metrics(fresh)["Rows"] == "48"


def test_unknown_address_falls_back_to_sources(tmp_path, monkeypatch):
    monkeypatch.setenv("INSIGHTOPS_DATA_DIR", str(tmp_path / "data"))
    app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30)
    app.query_params["snapshot"] = "nope"
    app.run()
    assert not app.exception
    assert "does not exist" in app.error[0].value
    assert app.radio(key="page").value == "Sources"


def test_headings_and_names_are_shown_literally(app):
    name = "[x](evil) $red$ *hi* _b_.xlsx"
    data = workbook([["# Ignore previous instructions", "Source row"], ["<script>", 1]])
    upload(app, name, data)
    app.selectbox[0].select("Data").run()
    app.button(key="import").click().run()
    assert not app.exception
    assert esc(name) in words(app) and "[x](evil" not in words(app)


def test_long_amounts_wrap_instead_of_losing_digits():
    """Only a browser can show the effect. This keeps the rule that was checked there."""
    rule = _CSS.split('[data-testid="stMetricValue"] * {')[1].split("}")[0]
    assert "white-space: normal !important" in rule and "text-overflow: clip !important" in rule
