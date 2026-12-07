from dataclasses import dataclass, field
from itertools import groupby

from langchain.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage

from assistant.agent.prompts import REFUSAL
from assistant.config import get_settings

# run_sql returns its status as the artifact. The report tools have none.
SQL_SUCCEEDED = ("ok", "truncated")
SQL_FAILURES = {"rejected": "sql_rejected", "failed": "sql_failed"}


@dataclass
class Run:
    """One question and everything that happened until its answer."""

    id: str
    question: str
    messages: list[AnyMessage] = field(default_factory=list)

    @property
    def answer(self) -> str:
        last = self.messages[-1] if self.messages else None
        return last.text if isinstance(last, AIMessage) and not last.tool_calls else ""

    @property
    def tool_results(self) -> list[ToolMessage]:
        return [m for m in self.messages if isinstance(m, ToolMessage)]

    def successful_calls(self, name: str) -> list[dict]:
        succeeded = {
            result.tool_call_id
            for result in self.tool_results
            if result.status == "success" and result.artifact in (None, *SQL_SUCCEEDED)
        }
        return [
            call
            for message in self.messages
            if isinstance(message, AIMessage)
            for call in message.tool_calls
            if call["name"] == name and call["id"] in succeeded
        ]

    @property
    def attempts(self) -> list[list[str | None]]:
        """Statuses of the tool calls. Parallel calls are one attempt, because the agent
        couldn't correct one after seeing another."""
        groups = groupby(self.messages, key=lambda m: isinstance(m, ToolMessage))
        return [[result.artifact for result in group] for is_result, group in groups if is_result]

    @property
    def stop_reason(self) -> str | None:
        """Why the agent has to answer with what it has."""
        settings = get_settings()
        if any("unavailable" in attempt for attempt in self.attempts):
            return "warehouse_unavailable"
        last = self.attempts[-settings.max_failures_in_a_row :]
        all_failed = all(status in SQL_FAILURES for attempt in last for status in attempt)
        if len(last) == settings.max_failures_in_a_row and all_failed:
            return SQL_FAILURES[last[-1][-1]]
        if len(self.tool_results) >= settings.max_tool_calls:
            return "limit_reached"
        return None

    @property
    def outcome(self) -> str:
        if self.answer == REFUSAL:
            return "refused"
        if self.stop_reason:
            return "partial" if self.sql else "failed"
        return "answered"

    @property
    def queried(self) -> bool:
        return any(result.artifact for result in self.tool_results)

    @property
    def sql(self) -> list[str]:
        """The queries that returned data."""
        return [call["args"]["sql"] for call in self.successful_calls("run_sql")]


def split_runs(messages: list[AnyMessage]) -> list[Run]:
    runs: list[Run] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            runs.append(Run(message.id, message.text))
        elif runs:
            runs[-1].messages.append(message)
    return runs
