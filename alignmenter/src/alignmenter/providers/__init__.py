"""Provider adapter scaffolds."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from .base import ChatProvider, parse_provider_model

if TYPE_CHECKING:
    from .anthropic import AnthropicProvider
    from .classifiers import load_safety_classifier
    from .local import LocalProvider
    from .openai import OpenAICustomGPTProvider, OpenAIProvider

__all__ = [
    "OpenAIProvider",
    "OpenAICustomGPTProvider",
    "AnthropicProvider",
    "LocalProvider",
    "load_safety_classifier",
    "load_chat_provider",
]


_EXPORTS = {
    "OpenAIProvider": ".openai",
    "OpenAICustomGPTProvider": ".openai",
    "AnthropicProvider": ".anthropic",
    "LocalProvider": ".local",
    "load_safety_classifier": ".classifiers",
}


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module(_EXPORTS[name], __name__), name)
    globals()[name] = value
    return value


def load_chat_provider(identifier: str | None) -> ChatProvider | None:
    """Instantiate a chat provider for the given identifier.

    Returns ``None`` when *identifier* is falsy or explicitly disabled.
    """

    if not identifier:
        return None

    identifier = identifier.strip()
    if identifier.lower() in {"none", "offline"}:
        return None

    provider_name, _ = parse_provider_model(identifier)

    if provider_name == "openai":
        from .openai import OpenAIProvider

        return OpenAIProvider.from_model_identifier(identifier)
    if provider_name == "openai-gpt":
        from .openai import OpenAICustomGPTProvider

        return OpenAICustomGPTProvider.from_model_identifier(identifier)
    if provider_name == "anthropic":
        from .anthropic import AnthropicProvider

        return AnthropicProvider.from_model_identifier(identifier)
    if provider_name == "local":
        from .local import LocalProvider

        return LocalProvider.from_identifier(identifier)

    raise ValueError(f"Unsupported chat provider prefix: '{provider_name}'.")
