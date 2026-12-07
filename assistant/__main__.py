"""The chat: python -m assistant --user anna"""

import argparse
import sys
import time
import uuid

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from markdown_it import MarkdownIt
from rich.console import Console
from rich.markdown import Markdown

from assistant.agent.graph import build_agent
from assistant.agent.runs import Run, split_runs
from assistant.config import ROOT
from assistant.data.reports import ReportStore
from assistant.data.users import load_users
from assistant.data.warehouse import Warehouse
from assistant.failures import DEFAULT_MESSAGE, MESSAGES, failure_reason
from assistant.log import log_event, setup_logging, trace_id
from assistant.pii import PiiFilter
from assistant.trace import show_trace

DATABASE = ROOT / "data" / "assistant.db"

console = Console()


def ask(agent: CompiledStateGraph, question: str, conversation_id: str) -> Run:
    config = {"configurable": {"thread_id": conversation_id}}
    request = {"messages": [{"role": "user", "content": question}]}
    while True:
        with console.status("Thinking...") as status:
            for step in agent.stream(request, config, stream_mode="updates"):
                # After an LLM step, the tools usually run next.
                status.update("Getting the data..." if "model" in step else "Thinking...")
        state = agent.get_state(config)
        if not state.interrupts:
            return split_runs(state.values["messages"])[-1]
        actions = state.interrupts[0].value["action_requests"]
        request = Command(resume={"decisions": [confirm(action) for action in actions]})


def confirm(action: dict) -> dict:
    console.print(f"\nThis permanently deletes:\n{action['description']}", markup=False)
    reply = console.input("Type [bold]yes[/bold] to delete, anything else to cancel: ")
    approved = reply.strip().lower() == "yes"
    log_event("deletion_decision", approved=approved, reports=action["args"]["report_ids"])
    return {"type": "approve" if approved else "reject"}


def render(text: str) -> Markdown:
    markdown = Markdown(text)
    # Rich's own parser allows HTML, which hides placeholders such as <PERSON>.
    markdown.parsed = MarkdownIt("js-default").parse(text)
    return markdown


def handle_question(
    agent: CompiledStateGraph, pii: PiiFilter, text: str, conversation_id: str
) -> None:
    start = time.monotonic()
    error = None
    try:
        question = pii.redact(text)
        log_event("question", conversation_id=conversation_id, question=question)
        run = ask(agent, question, conversation_id)
        outcome, reason = run.outcome, run.stop_reason
        reply = run.answer
    except Exception as e:
        error = e
        outcome, reason = "failed", failure_reason(e)
        reply = MESSAGES.get(reason, DEFAULT_MESSAGE)
    seconds = round(time.monotonic() - start, 1)
    log_event("outcome", error, outcome=outcome, reason=reason, seconds=seconds, answer=reply)
    console.print(render(reply))


def chat(agent: CompiledStateGraph, pii: PiiFilter) -> None:
    conversation_id = str(uuid.uuid4())
    while (text := console.input("\n[bold]You:[/bold] ").strip()) not in ("exit", "quit"):
        if text == "/trace":
            show_trace(trace_id.get() or "")
        elif text:
            trace_id.set(uuid.uuid4().hex[:8])
            handle_question(agent, pii, text, conversation_id)


def main() -> None:
    users = load_users()
    parser = argparse.ArgumentParser(prog="assistant")
    parser.add_argument("--user", choices=users, required=True)
    user = users[parser.parse_args().user]

    setup_logging(user.id)
    DATABASE.parent.mkdir(exist_ok=True)
    try:
        with console.status("Starting..."):
            warehouse = Warehouse()
            pii = PiiFilter(warehouse.catalog(), warehouse.places())
    except (GoogleAPIError, GoogleAuthError, OSError) as e:
        sys.exit(f"Can't connect to BigQuery. Check GCP_PROJECT_ID and your Google login.\n{e}")
    console.print(f"Signed in as [bold]{user.id}[/bold] ({user.scope}).")
    console.print("Type /trace to see how the last answer was made, or exit to leave.")

    reports = ReportStore(DATABASE, user.id)
    with SqliteSaver.from_conn_string(str(DATABASE)) as checkpointer:
        try:
            chat(build_agent(user, warehouse, reports, pii, checkpointer), pii)
        except (EOFError, KeyboardInterrupt):
            console.print("\nBye!")


if __name__ == "__main__":
    main()
