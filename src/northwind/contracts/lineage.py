from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class StrictBase(BaseModel):
    """Base contract forbidding unknown fields and enforcing immutability."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceLineage(StrictBase):
    """Exact audit pointer to an immutable input record and transformation step."""

    file_name: str
    line_number: int = Field(ge=1)
    entity_id: Optional[str] = None
    source_code: str
    source_currency: str
    source_amount: Decimal
    transformation_step: str

    def with_step(self, step: str) -> "SourceLineage":
        """Return a copy annotated with a downstream transformation step."""
        return self.model_copy(update={"transformation_step": step})

    def format_ref(self) -> str:
        """Compact human-readable audit reference for CSV serialization."""
        ent = f"{self.entity_id}:" if self.entity_id else ""
        return (
            f"{self.file_name}:L{self.line_number}"
            f"[{ent}{self.source_code}={self.source_amount} {self.source_currency}|{self.transformation_step}]"
        )
