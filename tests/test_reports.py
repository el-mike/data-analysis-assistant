from datetime import UTC, date, datetime, timedelta

import pytest

from assistant.data.reports import NewReport, ReportStore


def report(title, conversation="c1", entities=(), answer=""):
    return NewReport(
        conversation_id=conversation,
        run_id=title,
        title=title,
        entities=list(entities),
        question="",
        sql=[],
        answer=answer,
    )


@pytest.fixture
def store():
    store = ReportStore(":memory:", "anna")
    store.save(report("Q1 sales", entities=["The North Face"]))
    store.save(report("Jeans", conversation="c2", answer="Levi's grew, The North Face didn't"))
    store.save(report("Returns", conversation="c2"))
    return store


def titles(reports):
    return {report.title for report in reports}


def test_finds_text_anywhere_in_a_report(store):
    exact, close = store.find(["TNF", "the north face"])
    assert titles(exact) == {"Q1 sales", "Jeans"}
    assert close == []


def test_matches_whole_words(store):
    store.save(report("Carhartt", answer="Jackets are in stock"))
    assert "Carhartt" not in titles(store.find(["CK"])[0])


def test_typos_are_close_matches(store):
    exact, close = store.find(["The Nroth Face"])
    assert exact == []
    assert titles(close) == {"Q1 sales"}


def test_filters_by_conversation_and_date(store):
    today = datetime.now(UTC).date()
    assert titles(store.find([], conversation_id="c2")[0]) == {"Jeans", "Returns"}
    assert len(store.find([], created_from=today)[0]) == 3
    assert store.find([], created_to=today - timedelta(days=1))[0] == []
    assert store.find([], created_from=date(2100, 1, 1))[0] == []


def test_only_the_author_can_see_and_delete_reports(tmp_path):
    anna = ReportStore(tmp_path / "test.db", "anna")
    ceo = ReportStore(tmp_path / "test.db", "ceo")
    anna.save(report("Q1 sales"))
    assert ceo.all() == []
    assert ceo.delete([1]) == 0
    assert anna.delete([1]) == 1
    assert anna.all() == []
