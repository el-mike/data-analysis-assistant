from langchain_core.callbacks import BaseCallbackHandler
from langchain_google_genai import ChatGoogleGenerativeAI

from assistant.config import get_settings
from assistant.log import log_event


class LogCalls(BaseCallbackHandler):
    def __init__(self, model: str) -> None:
        self.model = model

    def on_llm_end(self, response, **kwargs) -> None:
        message = response.generations[0][0].message
        log_event(
            "llm",
            model=self.model,
            tokens=(message.usage_metadata or {}).get("total_tokens", 0),
            tool_calls=[call["name"] for call in message.tool_calls] or None,
        )

    def on_llm_error(self, error, **kwargs) -> None:
        log_event("llm_error", model=self.model, error=str(error)[:200])


def chat_model(name: str, thinking: str) -> ChatGoogleGenerativeAI:
    settings = get_settings()
    return ChatGoogleGenerativeAI(
        model=name,
        thinking_level=thinking,
        api_key=settings.google_api_key,
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_attempts,
        callbacks=[LogCalls(name)],
    )
