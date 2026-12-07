from langchain.agents import create_agent
from langchain.agents.middleware import ModelFallbackMiddleware, ToolCallLimitMiddleware
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from assistant.agent.middleware import (
    answer_at_limit,
    create_answer_masking,
    create_topic_check,
    reject_empty_answer,
)
from assistant.agent.prompts import system_prompt
from assistant.agent.report_tools import (
    create_answer_saving,
    create_deletion_confirmation,
    create_report_tools,
)
from assistant.agent.sql_tool import create_sql_tool
from assistant.config import get_settings
from assistant.data.reports import ReportStore
from assistant.data.users import User
from assistant.data.warehouse import Warehouse
from assistant.llm import chat_model
from assistant.pii import PiiFilter


def build_agent(
    user: User,
    warehouse: Warehouse,
    reports: ReportStore,
    pii: PiiFilter,
    checkpointer: BaseCheckpointSaver,
) -> CompiledStateGraph:
    settings = get_settings()

    return create_agent(
        model=chat_model(settings.large_model, "medium"),
        tools=[create_sql_tool(user, warehouse, pii), *create_report_tools(reports, pii)],
        system_prompt=system_prompt(user, settings.min_customers),
        # Outermost first, so masking also covers the fallback model.
        middleware=[
            create_topic_check(),
            ToolCallLimitMiddleware(run_limit=settings.max_tool_calls),
            answer_at_limit,
            create_deletion_confirmation(reports),
            create_answer_saving(reports, pii),
            create_answer_masking(pii),
            ModelFallbackMiddleware(chat_model(settings.fallback_model, "medium")),
            reject_empty_answer,
        ],
        checkpointer=checkpointer,
    )
