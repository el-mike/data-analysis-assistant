import pandas as pd
import pytest
from langchain.messages import AIMessage
from langchain_core.exceptions import ModelAPIError
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from rich.console import Console

from assistant.__main__ import render
from assistant.agent import graph, middleware
from assistant.agent.middleware import TopicDecision
from assistant.agent.prompts import REFUSAL
from assistant.agent.runs import split_runs
from assistant.config import get_settings
from assistant.data.reports import ReportStore
from assistant.data.users import User
from assistant.failures import failure_reason
from assistant.pii import PiiFilter

GOOD_SQL = "SELECT COUNT(*) AS orders FROM orders"
GOOD_QUERY = ("run_sql", {"sql": GOOD_SQL})
BAD_QUERY = ("run_sql", {"sql": "SELECT email FROM users"})
CEO = User(id="ceo", role="ceo")
CONFIG = {"configurable": {"thread_id": "conversation-1"}}


class FakeModel(BaseChatModel):
    """Plays back answers (str), tool calls (name, args), lists of parallel calls and exceptions."""

    script: list = []
    allowed: bool = True

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        return RunnableLambda(lambda _: TopicDecision(allowed=self.allowed))

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            message = AIMessage(step)
        else:
            calls = step if isinstance(step, list) else [step]
            message = AIMessage(
                "",
                tool_calls=[
                    {"name": name, "args": args, "id": f"call-{len(self.script)}-{i}"}
                    for i, (name, args) in enumerate(calls)
                ],
            )
        return ChatResult(generations=[ChatGeneration(message=message)])


class FakeWarehouse:
    def __init__(self, result=None):
        self.result = pd.DataFrame({"orders": [42]}) if result is None else result
        self.queries = []

    def execute_query(self, sql):
        self.queries.append(sql)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture(scope="module")
def pii():
    return PiiFilter([], [])


@pytest.fixture
def reports():
    return ReportStore(":memory:", "ceo")


@pytest.fixture
def build(monkeypatch, pii, reports):
    def build(script, warehouse=None, fallback=(), allowed=True, user=CEO):
        settings = get_settings()
        models = {
            settings.small_model: FakeModel(allowed=allowed),
            settings.large_model: FakeModel(script=list(script)),
            settings.fallback_model: FakeModel(script=list(fallback), allowed=allowed),
        }
        for module in (graph, middleware):
            monkeypatch.setattr(module, "chat_model", lambda name, thinking: models[name])
        return graph.build_agent(user, warehouse or FakeWarehouse(), reports, pii, InMemorySaver())

    return build


@pytest.fixture
def run(build):
    return lambda *args, **kwargs: ask(build(*args, **kwargs), "How many orders?")


def ask(agent, question):
    return agent.invoke({"messages": [{"role": "user", "content": question}]}, CONFIG)["messages"]


def statuses(messages):
    return [message.artifact for message in messages if message.type == "tool"]


def test_answers_from_query_results(run):
    messages = run([GOOD_QUERY, "42 orders"])
    assert statuses(messages) == ["ok"]
    assert "42" in messages[2].content
    assert messages[-1].text == "42 orders"


def test_refuses_off_topic_questions_without_calling_the_agent(run):
    assert run([], allowed=False)[-1].text == REFUSAL


def test_corrects_rejected_sql(run):
    warehouse = FakeWarehouse()
    messages = run([BAD_QUERY, GOOD_QUERY, "42 orders"], warehouse)
    assert statuses(messages) == ["rejected", "ok"]
    assert len(warehouse.queries) == 1


def test_stops_after_three_failures_in_a_row(run):
    messages = run([BAD_QUERY] * 3 + ["I couldn't get the data"])
    assert statuses(messages) == ["rejected"] * 3
    assert messages[-1].text == "I couldn't get the data"


def test_parallel_failures_count_as_one_attempt(run):
    messages = run([[BAD_QUERY] * 3, GOOD_QUERY, "42 orders"])
    assert statuses(messages) == ["rejected"] * 3 + ["ok"]
    assert split_runs(messages)[-1].outcome == "answered"


def test_managers_query_only_their_brands(run):
    warehouse = FakeWarehouse()
    run([GOOD_QUERY, "42"], warehouse, user=User(id="ben", role="manager", brands=["Carhartt"]))
    assert "brand IN ('Carhartt')" in warehouse.queries[0]


def test_masks_pii_in_query_results(run):
    warehouse = FakeWarehouse(pd.DataFrame({"name": ["jane@example.com"]}))
    [result] = [m for m in run([GOOD_QUERY, "Done"], warehouse) if m.type == "tool"]
    assert "<EMAIL_ADDRESS>" in result.content and "jane" not in result.content


def test_uses_the_fallback_model(run):
    assert run([RuntimeError("down")], fallback=["From the fallback"])[-1].text == (
        "From the fallback"
    )


def test_empty_answers_go_to_the_fallback_model(run):
    assert run([""], fallback=["From the fallback"])[-1].text == "From the fallback"


def test_llm_outage_has_a_clear_reason(run):
    with pytest.raises(ModelAPIError) as error:
        run([ModelAPIError("down")], fallback=[ModelAPIError("down")])
    assert failure_reason(error.value) == "llm_unavailable"


def test_shows_placeholders():
    console = Console(width=80)
    with console.capture() as output:
        console.print(render("I can't look up <PERSON>."))
    assert "<PERSON>" in output.get()


def test_masks_pii_in_the_answer(run):
    assert run(["Write to jane@example.com"])[-1].text == "Write to <EMAIL_ADDRESS>"


@pytest.mark.parametrize(
    ("sql", "result", "status"),
    [
        (GOOD_SQL, pd.DataFrame({"orders": []}), "empty"),
        (GOOD_SQL, pd.DataFrame({"orders": [None]}), "empty"),
        ("SELECT AVG(age) FROM users", pd.DataFrame({"age": []}), "too_few_customers"),
        (GOOD_SQL, pd.DataFrame({"orders": range(200)}), "truncated"),
        (GOOD_SQL, TimeoutError(), "failed"),
        (GOOD_SQL, ConnectionError(), "unavailable"),
    ],
)
def test_query_status(run, sql, result, status):
    assert statuses(run([("run_sql", {"sql": sql}), "done"], FakeWarehouse(result))) == [status]


def save(answers_back, title="Orders"):
    args = {"title": title, "entities": ["Diesel"], "answers_back": answers_back}
    return ("save_report", args)


def test_saves_an_earlier_answer_once(build, reports):
    agent = build([GOOD_QUERY, "42 orders", save(1), "Saved", save(2), "Again"])
    for question in ("How many orders?", "Save it", "Save it"):
        ask(agent, question)
    [report] = reports.all()
    assert (report.question, report.answer) == ("How many orders?", "42 orders")
    assert report.sql == [GOOD_SQL]


def test_saves_a_rewritten_answer_with_its_data(build, reports):
    agent = build([GOOD_QUERY, "There were 42 orders", "42", save(1), "Saved"])
    for question in ("How many orders?", "Make it shorter", "Save it"):
        ask(agent, question)
    [report] = reports.all()
    assert (report.question, report.answer) == ("How many orders?", "42")
    assert report.sql == [GOOD_SQL]


def test_does_not_save_a_failed_answer(build, reports):
    agent = build([GOOD_QUERY, "42 orders", *[BAD_QUERY] * 3, "Sorry", save(1), "Not saved"])
    for question in ("First?", "Second?", "Save it"):
        ask(agent, question)
    assert reports.all() == []


def test_does_not_save_an_answer_without_data_as_an_earlier_one(build, reports):
    warehouse = FakeWarehouse()
    agent = build([GOOD_QUERY, "42 orders", GOOD_QUERY, "None", "Nope", save(1), "No"], warehouse)
    ask(agent, "First?")
    warehouse.result = pd.DataFrame({"orders": []})
    for question in ("Second?", "Make it shorter", "Save it"):
        ask(agent, question)
    assert reports.all() == []


def test_saves_the_answer_being_written(run, reports):
    messages = run([save(0), GOOD_QUERY, "42 orders, ask jane@example.com"])
    assert reports.all()[0].answer == "42 orders, ask <EMAIL_ADDRESS>"
    assert messages[-1].text.endswith('*Saved as "Orders".*')


def test_does_not_save_an_incomplete_answer(run, reports):
    messages = run([save(0), *[BAD_QUERY] * 3, "Partial"])
    assert reports.all() == []
    assert "incomplete" in messages[-1].text


@pytest.mark.parametrize(("decision", "left"), [("approve", ["B"]), ("reject", ["B", "A"])])
def test_deletes_only_after_approval(build, reports, decision, left):
    delete = ("delete_reports", {"report_ids": [1]})
    agent = build(
        [GOOD_QUERY, "1", save(1, "A"), "ok"]
        + [GOOD_QUERY, "2", save(1, "B"), "ok"]
        + [delete, "Done"]
    )
    for question in ("First?", "Save it", "Second?", "Save it", "Delete A"):
        ask(agent, question)

    [interrupt] = agent.get_state(CONFIG).interrupts
    assert "#1 A" in interrupt.value["action_requests"][0]["description"]
    assert len(reports.all()) == 2

    agent.invoke(Command(resume={"decisions": [{"type": decision}]}), CONFIG)
    assert [report.title for report in reports.all()] == left


@pytest.mark.parametrize("args", [{"report_ids": ["1"]}, {}])
def test_invalid_ids_do_not_skip_the_approval(build, reports, args):
    agent = build([GOOD_QUERY, "1", save(1), "ok", ("delete_reports", args), "Sorry"])
    for question in ("First?", "Save it", "Delete it"):
        ask(agent, question)
    assert len(reports.all()) == 1


@pytest.mark.parametrize(
    ("script", "warehouse", "outcome", "reason"),
    [
        ([GOOD_QUERY, "42 orders"], None, "answered", None),
        ([GOOD_QUERY, *[BAD_QUERY] * 3, "Partial"], None, "partial", "sql_rejected"),
        ([*[GOOD_QUERY] * 3, "No"], FakeWarehouse(TimeoutError()), "failed", "sql_failed"),
        ([GOOD_QUERY, "No"], FakeWarehouse(OSError()), "failed", "warehouse_unavailable"),
        ([*[GOOD_QUERY] * 15, "Partial"], None, "partial", "limit_reached"),
    ],
)
def test_outcome_and_reason(run, script, warehouse, outcome, reason):
    last = split_runs(run(script, warehouse))[-1]
    assert (last.outcome, last.stop_reason) == (outcome, reason)
