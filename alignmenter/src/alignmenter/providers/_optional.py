"""Resolve hosted clients only when an adapter needs to create one."""


class MissingExtraError(RuntimeError):
    def __init__(self, extra: str):
        super().__init__(f"Install the optional dependency with pip install 'alignmenter[{extra}]'.")


def openai_client_class():
    try:
        from openai import OpenAI
    except ModuleNotFoundError as exc:
        if exc.name != "openai":
            raise
        raise MissingExtraError("openai") from exc
    return OpenAI


def anthropic_client_class():
    try:
        from anthropic import Anthropic
    except ModuleNotFoundError as exc:
        if exc.name != "anthropic":
            raise
        raise MissingExtraError("anthropic") from exc
    return Anthropic
