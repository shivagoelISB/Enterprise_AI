"""Unit tests for the Promptfoo evaluation runner."""

from __future__ import annotations

from src.services.evaluation.promptfoo_runner import DEFAULT_PROMPTFOO_VERSION, _build_promptfoo_command


def test_promptfoo_command_omits_removed_ci_flag():
    command = _build_promptfoo_command(
        config_arg="promptfooconfig.yaml",
        output_arg="results/promptfoo/run.json",
    )

    assert "--ci" not in command
    assert command == [
        "npx",
        f"promptfoo@{DEFAULT_PROMPTFOO_VERSION}",
        "eval",
        "--config",
        "promptfooconfig.yaml",
        "--output",
        "results/promptfoo/run.json",
    ]
