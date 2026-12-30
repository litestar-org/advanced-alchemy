import logging
from typing import Any

from litestar.constants import HTTP_DISCONNECT, HTTP_RESPONSE_START, WEBSOCKET_CLOSE, WEBSOCKET_DISCONNECT

__all__ = (
    "SESSION_SCOPE_KEY",
    "SESSION_TERMINUS_ASGI_EVENTS",
    "log_metadata_creation_error",
)

SESSION_SCOPE_KEY = "_sqlalchemy_db_session"
"""Session scope key."""
SESSION_TERMINUS_ASGI_EVENTS = {HTTP_RESPONSE_START, HTTP_DISCONNECT, WEBSOCKET_DISCONNECT, WEBSOCKET_CLOSE}
"""ASGI events that terminate a session scope."""


def log_metadata_creation_error(logger: logging.Logger, exc: Exception) -> None:
    """Log target metadata creation failures via Litestar's CLI console when available.

    Args:
        logger: Logger used when Litestar's CLI console cannot be imported.
        exc: Exception raised while creating target metadata.
    """
    cli_console: Any = None
    try:
        from litestar.cli._utils import console  # pyright: ignore[reportPrivateImportUsage]
    except ImportError:
        cli_console = None
    else:
        cli_console = console
    if cli_console is None:
        logger.error("Could not create target metadata. Reason: %s", exc)
        return
    cli_console.print(f"[bold red] * Could not create target metadata.  Reason: {exc}")
