"""Reasons for questions that end with an exception. Run.stop_reason has the others."""

import httpx
from langchain_core.exceptions import ModelError

DEFAULT_MESSAGE = "Something went wrong and I couldn't answer. Please try again."
MESSAGES = {
    "llm_unavailable": "The AI service isn't available right now. Please try again later.",
    "safety_check_failed": "A safety check couldn't run, so I can't answer. Please try again.",
}


class SafetyCheckFailed(Exception):
    pass


def failure_reason(error: Exception) -> str:
    match error:
        case SafetyCheckFailed():
            return "safety_check_failed"
        case ModelError() | httpx.TransportError():
            return "llm_unavailable"
    return "internal_error"
