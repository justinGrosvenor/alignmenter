"""Exercise startup in fresh interpreters, including when extras are installed."""

import os
import re
import subprocess
import sys
from textwrap import dedent

import pytest

from alignmenter import __version__


def _python(source, *args, expected=0, **env):
    result = subprocess.run(
        [sys.executable, "-c", dedent(source), *map(str, args)],
        env={**os.environ, "NO_COLOR": "1", **env},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    # Some terminals keep bold and dim spans inside option names even with NO_COLOR.
    return re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)


def _cli(*args, **kwargs):
    return _python(
        """
        import sys
        from alignmenter.cli import app

        try:
            app(prog_name="alignmenter")
        finally:
            unwanted = {"openai", "anthropic", "tiktoken", "requests", "httpx",
                        "transformers", "sentence_transformers", "torch",
                        "alignmenter.config", "alignmenter.calibration", "alignmenter.scorers",
                        "alignmenter.providers.openai", "alignmenter.providers.anthropic"}
            assert not unwanted.intersection(sys.modules), unwanted.intersection(sys.modules)
        """,
        *args,
        **kwargs,
    )


def test_fast_public_imports():
    _python(
        """
        import sys
        import alignmenter.sdk as sdk
        from alignmenter import get_settings
        assert not {"typer", "pydantic", "pydantic_settings", "alignmenter.runner",
                    "alignmenter.config", "alignmenter.cli"}.intersection(sys.modules)
        from alignmenter.sdk import ChatResponse
        from alignmenter.providers.base import ChatResponse as Response
        assert ChatResponse is Response
        assert "alignmenter.runner" not in sys.modules
        from alignmenter.sdk import *
        assert all(globals()[name] is getattr(sdk, name) for name in sdk.__all__)
        from alignmenter import app
        from alignmenter.cli import app as cli_app
        from alignmenter.config import get_settings as settings
        assert app is cli_app
        assert get_settings is settings
        assert not {"openai", "anthropic", "tiktoken", "requests", "httpx"}.intersection(sys.modules)
        """
    )


def test_console_version_avoids_command_registration():
    output = _python(
        """
        import sys
        from alignmenter import _main
        _main()
        assert "alignmenter.cli" not in sys.modules
        """,
        "--version",
    )
    assert output.strip() == __version__


def test_version_and_help():
    assert _cli("--version").strip() == __version__
    assert "run-suite" in _cli("--help")
    assert "--dataset" in _cli("capture", "--help")


def test_shell_completion():
    output = _cli(
        _ALIGNMENTER_COMPLETE="complete_bash",
        COMP_WORDS="alignmenter boo",
        COMP_CWORD="1",
    )
    assert "bootstrap-dataset" in output


@pytest.mark.parametrize("args", [("--unknown-option",), ("run", "--unknown-option")])
def test_invalid_options(args):
    assert "unknown-option" in _cli(*args, expected=2)


def test_bootstrap_aliases(tmp_path):
    outputs = []
    for i, command in enumerate([("bootstrap-dataset",), ("dataset", "bootstrap")]):
        path = tmp_path / f"{i}.jsonl"
        _cli(*command, "--out", path, "--sessions", "1", "--turns-per-session", "2")
        outputs.append(path.read_bytes())
    assert outputs[0] == outputs[1]
    assert len(outputs[0].splitlines()) == 2


def test_offline_suite(tmp_path):
    suite = tmp_path / "example"
    _cli("init-suite", "--out", suite)
    _cli("run-suite", suite / "suite.yaml", "--out", tmp_path / "reports")


def test_without_optional_dependencies():
    _python(
        """
        import sys
        for name in ("openai", "anthropic", "tiktoken"):
            sys.modules[name] = None

        from alignmenter.providers import AnthropicProvider, OpenAICustomGPTProvider, OpenAIProvider
        from alignmenter.providers.embeddings import OpenAIEmbeddingProvider, load_embedding_provider
        from alignmenter.providers.judges import AnthropicJudge, LocalJudge, OpenAIJudge
        from alignmenter.utils import estimate_tokens

        def missing(extra, factory, *args):
            try:
                factory(*args)
            except RuntimeError as exc:
                assert f"alignmenter[{extra}]" in str(exc), str(exc)
            else:
                raise AssertionError(extra)

        assert load_embedding_provider("hashed").embed(["hello"])[0]
        for factory in (OpenAIProvider, OpenAICustomGPTProvider, OpenAIEmbeddingProvider, OpenAIJudge):
            factory("model", client=object())
            missing("openai", factory, "model")
        for factory in (AnthropicProvider, AnthropicJudge):
            factory("model", client=object())
            missing("anthropic", factory, "model")
        missing("openai", LocalJudge, "http://localhost", "model")
        assert estimate_tokens("") == 0
        missing("tokenizer", estimate_tokens, "hello")
        """
    )
