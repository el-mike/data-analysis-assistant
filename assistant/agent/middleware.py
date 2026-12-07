"""Steps around the agent's LLM calls that the LLM can't skip."""

from langchain.agents.middleware import AgentMiddleware, before_agent, wrap_model_call
from langchain.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.exceptions import ModelAPIError
from pydantic import BaseModel

from assistant.agent.prompts import LIMIT_REACHED, REFUSAL, TOPIC_CHECK
from assistant.agent.runs import split_runs
from assistant.config import get_settings
from assistant.failures import SafetyCheckFailed
from assistant.llm import chat_model
from assistant.log import log_event
from assistant.pii import PiiFilter

HISTORY_FOR_TOPIC_CHECK = 6


class TopicDecision(BaseModel):
    allowed: bool


def create_topic_check() -> AgentMiddleware:
    """Refuses off-topic and malicious messages before the agent sees them."""
    settings = get_settings()
    classifier, fallback = (
        chat_model(name, "low").with_structured_output(TopicDecision)
        for name in (settings.small_model, settings.fallback_model)
    )
    classifier = classifier.with_fallbacks([fallback])

    @before_agent(can_jump_to=["end"])
    def topic_check(state, runtime):
        history = [
            m for m in state["messages"] if isinstance(m, (HumanMessage, AIMessage)) and m.text
        ]
        conversation = "\n".join(f"{m.type}: {m.text}" for m in history[-HISTORY_FOR_TOPIC_CHECK:])
        decision = classifier.invoke([SystemMessage(TOPIC_CHECK), HumanMessage(conversation)])
        if decision is None:
            raise SafetyCheckFailed("The topic check returned no decision")
        log_event("topic_check", allowed=decision.allowed)
        if not decision.allowed:
            return {"messages": [AIMessage(REFUSAL)], "jump_to": "end"}

    return topic_check


@wrap_model_call
def answer_at_limit(request, handler):
    """At the limit, takes the tools away so the LLM has to answer with what it has."""
    if reason := split_runs(request.messages)[-1].stop_reason:
        log_event("stopped", reason=reason)
        prompt = SystemMessage(f"{request.system_prompt}\n{LIMIT_REACHED}")
        request = request.override(tools=[], system_message=prompt)
    return handler(request)


@wrap_model_call
def reject_empty_answer(request, handler):
    """Gemini sometimes returns nothing. As an error, it goes to the fallback model."""
    response = handler(request)
    message = response.result[-1]
    if not message.text and not message.tool_calls:
        raise ModelAPIError("The model returned an empty answer")
    return response


def create_answer_masking(pii: PiiFilter) -> AgentMiddleware:
    """Masks PII in everything the LLM writes, before it is stored or shown."""

    @wrap_model_call
    def mask_answer(request, handler):
        response = handler(request)
        for message in response.result:
            if isinstance(message.content, str):
                message.content = pii.mask(message.content)
            else:
                for block in message.content:
                    if isinstance(block, dict) and "text" in block:
                        block["text"] = pii.mask(block["text"])
        return response

    return mask_answer
