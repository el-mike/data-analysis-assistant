from typing import Literal, Self

import yaml
from pydantic import BaseModel, model_validator

from assistant.config import ROOT


class User(BaseModel):
    id: str
    role: Literal["manager", "ceo"]
    brands: list[str] = []

    @model_validator(mode="after")
    def managers_need_brands(self) -> Self:
        if self.role == "manager" and not self.brands:
            raise ValueError(f"manager '{self.id}' has no brands")
        return self

    @property
    def scope(self) -> str:
        return "all brands" if self.role == "ceo" else ", ".join(self.brands)


def load_users() -> dict[str, User]:
    entries = yaml.safe_load((ROOT / "users.yaml").read_text())
    return {user_id: User(id=user_id, **entry) for user_id, entry in entries.items()}
