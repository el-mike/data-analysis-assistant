from datetime import date

from langchain.agents.middleware import AgentMiddleware, HumanInTheLoopMiddleware, after_agent
from langchain.messages import AIMessage
from langchain.tools import BaseTool, ToolRuntime, tool
from langgraph.config import get_config
from pydantic import StrictInt

from assistant.agent.runs import Run, split_runs
from assistant.data.reports import NewReport, Report, ReportStore
from assistant.log import log_event
from assistant.pii import PiiFilter

PAGE_SIZE = 50


def create_report_tools(store: ReportStore, pii: PiiFilter) -> list[BaseTool]:
    @tool
    def save_report(
        title: str, entities: list[str], answers_back: StrictInt, runtime: ToolRuntime
    ) -> str:
        """Save an answer in the user's Saved Reports, only when the user asks for it.

        Args:
            title: Short title.
            entities: Brands, categories, products and other names the report is about.
            answers_back: Where the report content is. 0 if this message also asks you to write or
                change something: your next answer is saved. Otherwise, count back to the answer
                with the figures the user wants to keep: 1 is your last message, 2 the one before.
                Small talk and side questions count as messages, but are not what to save.
        """
        if answers_back == 0:
            return "The answer will be saved when it is finished. Write it now."
        runs = [run for run in split_runs(runtime.state["messages"])[:-1] if run.answer]
        if not 0 < answers_back <= len(runs):
            return "There is no such answer."
        return _save(store, pii, runs[: len(runs) - answers_back + 1], title, entities)

    @tool
    def find_reports(
        terms: list[str] | None = None,
        this_conversation: bool = False,
        created_from: date | None = None,
        created_to: date | None = None,
    ) -> str:
        """Find the user's Saved Reports. Without filters, it lists all of them.

        Args:
            terms: Words or names to look for; any of them can match. Include acronyms and full
                names, for example ["TNF", "The North Face"].
            this_conversation: Only reports saved in this conversation.
            created_from: First day, in UTC.
            created_to: Last day, in UTC.
        """
        conversation_id = _conversation_id() if this_conversation else None
        exact, close = store.find(terms or [], conversation_id, created_from, created_to)
        lines = [f"{len(exact)} exact and {len(close)} close matches"]
        lines += [f"exact: {describe(report)}" for report in exact]
        lines += [f"close: {describe(report)}" for report in close]
        if len(lines) > PAGE_SIZE + 1:
            lines = [*lines[: PAGE_SIZE + 1], f"Only the first {PAGE_SIZE} are listed."]
        return "\n".join(lines)

    @tool
    def delete_reports(report_ids: list[StrictInt]) -> str:
        """Permanently delete Saved Reports, by the IDs from find_reports. The system asks the
        user to confirm, so don't ask for confirmation yourself."""
        deleted = store.delete(report_ids)
        log_event("reports_deleted", report_ids=report_ids, deleted=deleted)
        return f"Deleted {deleted} reports."

    return [save_report, find_reports, delete_reports]


def describe(report: Report) -> str:
    return f"#{report.id} {report.title} ({report.created_at:%Y-%m-%d}): {report.question}"


def create_deletion_confirmation(store: ReportStore) -> AgentMiddleware:
    """Pauses the run until the user approves or rejects the exact reports."""

    def requested(tool_call) -> list[Report]:
        return store.get(tool_call["args"].get("report_ids", []))

    def description(tool_call, state, runtime) -> str:
        return "\n".join(describe(report) for report in requested(tool_call))

    return HumanInTheLoopMiddleware(
        {
            "delete_reports": {
                "allowed_decisions": ["approve", "reject"],
                "description": description,
                "when": lambda request: bool(requested(request.tool_call)),
            }
        }
    )


def create_answer_saving(store: ReportStore, pii: PiiFilter) -> AgentMiddleware:
    """Saves the answer after its PII check, if the user asked for that in the same message."""

    @after_agent
    def save_answer(state, runtime):
        runs = split_runs(state["messages"])
        run = runs[-1]
        requests = [
            call["args"]
            for call in run.successful_calls("save_report")
            if call["args"]["answers_back"] == 0
        ]
        if not requests or not run.answer:
            return None
        if run.stop_reason:
            note = "This answer is incomplete, so it wasn't saved automatically."
        else:
            note = _save(store, pii, runs, requests[0]["title"], requests[0]["entities"])
        return {"messages": [AIMessage(f"{run.answer}\n\n*{note}*", id=run.messages[-1].id)]}

    return save_answer


def _conversation_id() -> str:
    return get_config()["configurable"]["thread_id"]


def _save(
    store: ReportStore, pii: PiiFilter, runs: list[Run], title: str, entities: list[str]
) -> str:
    """Saves the last answer, with the question and SQL it is based on. These are from an earlier
    run if the user only asked to change the text ("make it shorter")."""
    run = runs[-1]
    source = next((r for r in reversed(runs) if r.queried), None)
    if source is None or not source.sql or run.outcome == "refused":
        return "Not saved, because this answer has no data."
    title = pii.mask(title)
    saved = store.save(
        NewReport(
            conversation_id=_conversation_id(),
            run_id=run.id,
            title=title,
            entities=[pii.mask(entity) for entity in entities],
            question=source.question,
            sql=source.sql,
            answer=run.answer,
        )
    )
    log_event("report_saved", title=title, question=source.question, saved=saved)
    return f'Saved as "{title}".' if saved else "This answer is already in your Saved Reports."
