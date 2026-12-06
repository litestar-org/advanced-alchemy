"""Dialect-aware vector-backed ADK memory mixin."""

from typing import Optional

from sqlalchemy.orm import Mapped, declarative_mixin, declared_attr, mapped_column

from advanced_alchemy.extensions.adk.models import ADKMemoryModelMixin
from advanced_alchemy.types import Vector


@declarative_mixin
class ADKVectorMemoryModelMixin(ADKMemoryModelMixin):
    """Mixin for Google ADK memory storage with a dialect-aware vector embedding."""

    __abstract__ = True
    __embedding_dimensions__: int = 1536

    @declared_attr
    def embedding(cls) -> Mapped[Optional[list[float]]]:
        return mapped_column(Vector(cls.__embedding_dimensions__), nullable=True)


__all__ = ("ADKVectorMemoryModelMixin",)
