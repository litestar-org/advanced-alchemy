import sys

from advanced_alchemy.cli import add_migration_commands as build_cli_interface
from advanced_alchemy.exceptions import MissingDependencyError


def run_cli() -> None:  # pragma: no cover
    """Advanced Alchemy CLI."""
    try:
        cli_group = build_cli_interface()
    except MissingDependencyError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        raise SystemExit(1) from None
    cli_group()


if __name__ == "__main__":  # pragma: no cover
    run_cli()
