"""Application alignment evaluation with durable evidence and release workflows."""

import os
import sys
from functools import lru_cache
from typing import TYPE_CHECKING

from ._version import __version__

if TYPE_CHECKING:
    from .config import Settings

# Hugging Face tokenizers will warn loudly when forked after parallelism is enabled.
# Default to disabling parallel threads unless the user explicitly overrides it.
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

__all__ = ["get_settings", "__version__", "app"]


@lru_cache(maxsize=1)
def get_settings() -> "Settings":
    from .config import Settings

    return Settings()


def __getattr__(name: str):
    if name == "app":
        from .cli import app

        return app
    raise AttributeError(name)


def _main() -> None:
    """Console entry point. Leave all parsing and completion to Typer."""
    if sys.argv[1:] == ["--version"] and "_ALIGNMENTER_COMPLETE" not in os.environ:
        print(__version__)
        return

    from .cli import app

    app()
