"""Read/Write routing configuration for Advanced Alchemy.

This module provides configuration classes for read/write replica routing,
enabling automatic routing of read operations to read replicas while directing
write operations to the primary database.
"""

from dataclasses import dataclass, field, fields
from enum import Enum, auto
from typing import Optional, Union

from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ArgumentError

from advanced_alchemy.utils.deprecation import warn_deprecation

__all__ = (
    "ReplicaConfig",
    "RoutingConfig",
    "RoutingStrategy",
)


class RoutingStrategy(Enum):
    """Strategy for selecting engines from a group.

    Determines how the routing layer chooses which engine to use
    when multiple engines are configured for a routing group.
    """

    ROUND_ROBIN = auto()
    """Cycle through engines in order."""

    RANDOM = auto()
    """Select engines randomly."""


def _default_read_replicas() -> list[Union[str, "EngineConfig"]]:
    """Return an empty list for read replica configuration."""
    return []


def _default_engines() -> dict[str, list[Union[str, "EngineConfig"]]]:
    """Return default empty engines map."""
    return {}


@dataclass(repr=False)
class EngineConfig:
    """Configuration for a single database engine."""

    connection_string: str = field(repr=False)
    """Connection string for the engine."""

    weight: int = 1
    """Relative weight for load balancing (higher weight = more traffic)."""

    name: str = ""
    """Optional human-readable name for this engine."""

    def __repr__(self) -> str:
        redacted = redact_connection_string(self.connection_string)
        return f"{type(self).__name__}(connection_string={redacted!r}, weight={self.weight!r}, name={self.name!r})"


# Alias for backward compatibility
ReplicaConfig = EngineConfig


@dataclass(repr=False)
class RoutingConfig:
    """Read/Write routing configuration.

    This configuration enables automatic routing of database operations
    to different engine groups (e.g., writer, reader, analytics).
    """

    primary_connection_string: Optional[str] = field(default=None, repr=False)
    """Deprecated — Connection string for the primary (write) database.
    Mapped to ``engines[default_group]``.
    """

    read_replicas: list[Union[str, EngineConfig]] = field(default_factory=_default_read_replicas, repr=False)
    """Deprecated — Read replica connection strings or configs.
    Mapped to ``engines[read_group]``.
    """

    engines: dict[str, list[Union[str, EngineConfig]]] = field(default_factory=_default_engines, repr=False)
    """Dictionary mapping group names to lists of engine configs.

    Example:
        .. code-block:: python

            {
                "writer": ["postgres://primary"],
                "reader": ["postgres://rep1", "postgres://rep2"],
                "analytics": ["postgres://warehouse"]
            }
    """

    default_group: str = "default"
    """Name of the group to use for write operations."""

    read_group: str = "read"
    """Name of the group to use for read operations."""

    routing_strategy: RoutingStrategy = RoutingStrategy.ROUND_ROBIN
    """Strategy for selecting engines within a group."""

    enabled: bool = True
    """Enable/disable routing."""

    sticky_after_write: bool = True
    """Stick to writer after first write in context (read-your-writes)."""

    reset_stickiness_on_commit: bool = True
    """Reset stickiness after commit."""

    def __post_init__(self) -> None:
        """Normalize configuration and warn when deprecated routing fields are used."""
        if self.primary_connection_string:
            warn_deprecation(
                version="1.13.0",
                deprecated_name="RoutingConfig.primary_connection_string",
                kind="parameter",
                removal_in="2.0.0",
                alternative="engines",
                stacklevel=4,
            )
            if self.default_group not in self.engines:
                self.engines[self.default_group] = []
            self.engines[self.default_group].insert(
                0, EngineConfig(connection_string=self.primary_connection_string, name="primary")
            )

        if self.read_replicas:
            warn_deprecation(
                version="1.13.0",
                deprecated_name="RoutingConfig.read_replicas",
                kind="parameter",
                removal_in="2.0.0",
                alternative="engines",
                stacklevel=4,
            )
            if self.read_group not in self.engines:
                self.engines[self.read_group] = []
            self.engines[self.read_group].extend(self.read_replicas)

    def get_engine_configs(self, group: str) -> list[EngineConfig]:
        """Get engine configs for a specific group.

        Args:
            group: Name of the engine group.

        Returns:
            List of :class:`EngineConfig` instances.
        """
        if group not in self.engines:
            return []

        configs = self.engines[group]
        return [
            config if isinstance(config, EngineConfig) else EngineConfig(connection_string=config) for config in configs
        ]

    def __repr__(self) -> str:
        parts: list[str] = []
        for f in fields(self):
            value: object
            if f.name == "primary_connection_string":
                value = (
                    redact_connection_string(self.primary_connection_string)
                    if isinstance(self.primary_connection_string, str)
                    else self.primary_connection_string
                )
            elif f.name == "read_replicas":
                value = [redact_connection_string(v) if isinstance(v, str) else v for v in self.read_replicas]
            elif f.name == "engines":
                value = {
                    k: [redact_connection_string(v) if isinstance(v, str) else v for v in vlist]
                    for k, vlist in self.engines.items()
                }
            elif not f.repr:
                continue
            else:
                value = getattr(self, f.name)
            parts.append(f"{f.name}={value!r}")
        return f"{type(self).__name__}({', '.join(parts)})"


def redact_connection_string(value: str) -> str:
    """Return a password-redacted form of a SQLAlchemy connection string."""
    try:
        return make_url(value).render_as_string(hide_password=True)
    except (ArgumentError, ValueError):
        return "***" if "://" in value and "@" in value else value
