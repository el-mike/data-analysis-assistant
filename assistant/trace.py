"""Shows what happened, from the logs.

python -m assistant.trace               metrics for all questions
python -m assistant.trace <trace ID>    one question, step by step
"""

import json
import sys
from collections import Counter
from datetime import datetime
from statistics import median

from rich.console import Console
from rich.table import Table

from assistant.log import LOG_FILE

console = Console()


def read_events() -> list[dict]:
    if not LOG_FILE.exists():
        return []
    return [json.loads(line) for line in LOG_FILE.read_text().splitlines()]


def show_trace(trace_id: str) -> None:
    events = [event for event in read_events() if event["trace_id"] == trace_id]
    if not events:
        console.print("No trace found.")
        return
    start = datetime.fromisoformat(events[0]["time"])
    table = Table("Time", "Event", "Details", title=f"Trace {trace_id}", show_lines=True)
    for event in events:
        seconds = (datetime.fromisoformat(event["time"]) - start).total_seconds()
        details = [
            f"{name}: {value}"
            for name, value in event.items()
            if name not in ("time", "level", "user", "trace_id", "event") and value is not None
        ]
        table.add_row(f"+{seconds:.1f}s", event["event"], "\n".join(details))
    console.print(table, markup=False)


def show_metrics() -> None:
    events = read_events()

    def count(event: str, field: str) -> str:
        values = Counter(e[field] for e in events if e["event"] == event and e.get(field))
        return ", ".join(f"{value}: {n}" for value, n in values.most_common()) or "none"

    seconds = [e["seconds"] for e in events if e["event"] == "outcome"]
    tokens = sum(e.get("tokens", 0) for e in events if e["event"] == "llm")
    table = Table("Metric", "Value", title=f"{len(seconds)} questions")
    table.add_row("Outcomes", count("outcome", "outcome"))
    table.add_row("Reasons for failed and partial answers", count("outcome", "reason"))
    table.add_row("SQL statuses", count("sql", "status"))
    table.add_row("LLM calls", count("llm", "model"))
    table.add_row("LLM errors", count("llm_error", "model"))
    table.add_row("PII found", str(sum(e["event"] == "pii_found" for e in events)))
    if seconds:
        table.add_row("Median seconds per question", f"{median(seconds):.0f}")
        table.add_row("Tokens per question", f"{tokens / len(seconds):,.0f}")
    console.print(table)


if __name__ == "__main__":
    show_trace(sys.argv[1]) if len(sys.argv) > 1 else show_metrics()
