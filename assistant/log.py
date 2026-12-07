import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from assistant.config import ROOT

LOG_FILE = ROOT / "logs" / "assistant.jsonl"

trace_id: ContextVar[str | None] = ContextVar("trace_id", default=None)
logger = logging.getLogger("assistant")


class JsonFormatter(logging.Formatter):
    def __init__(self, user_id: str) -> None:
        super().__init__()
        self.user_id = user_id

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "user": self.user_id,
            "trace_id": trace_id.get(),
            "event": record.getMessage(),
            **getattr(record, "data", {}),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup_logging(user_id: str) -> None:
    LOG_FILE.parent.mkdir(exist_ok=True)
    handler = logging.FileHandler(LOG_FILE)
    handler.setFormatter(JsonFormatter(user_id))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    logger.setLevel(logging.INFO)
    logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)


def log_event(event: str, exception: Exception | None = None, **data) -> None:
    level = logging.ERROR if exception else logging.INFO
    logger.log(level, event, extra={"data": data}, exc_info=exception)
