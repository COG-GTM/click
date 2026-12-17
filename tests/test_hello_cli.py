from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import click
from click.testing import CliRunner

# Load hello_cli module from the repo root.
_spec = importlib.util.spec_from_file_location(
    "hello_cli", Path(__file__).resolve().parent.parent / "hello_cli.py"
)
assert _spec is not None and _spec.loader is not None
_hello_cli = importlib.util.module_from_spec(_spec)
sys.modules["hello_cli"] = _hello_cli
_spec.loader.exec_module(_hello_cli)
hello = _hello_cli.hello


class TestHelloCommand:
    def setup_method(self) -> None:
        self.runner = CliRunner()

    def test_output(self) -> None:
        result = self.runner.invoke(hello)
        assert result.exit_code == 0
        assert result.output == "hello mate\n"
        assert not result.exception

    def test_no_arguments_required(self) -> None:
        result = self.runner.invoke(hello, [])
        assert result.exit_code == 0

    def test_help_flag(self) -> None:
        result = self.runner.invoke(hello, ["--help"])
        assert result.exit_code == 0
        assert "A simple CLI that says hello." in result.output
        assert "Show this message and exit." in result.output
        assert "hello mate" not in result.output

    def test_unexpected_argument_fails(self) -> None:
        result = self.runner.invoke(hello, ["unexpected"])
        assert result.exit_code != 0
        assert "Got unexpected extra argument" in result.output

    def test_unexpected_option_fails(self) -> None:
        result = self.runner.invoke(hello, ["--verbose"])
        assert result.exit_code != 0
        assert "No such option: --verbose" in result.output

    def test_is_click_command(self) -> None:
        assert isinstance(hello, click.Command)

    def test_command_name(self) -> None:
        assert hello.name == "hello"

    def test_uses_echo(self) -> None:
        """Verify output goes through Click's echo (captured by CliRunner)."""
        result = self.runner.invoke(hello)
        assert result.output.strip() == "hello mate"

    def test_no_stderr_output(self) -> None:
        result = self.runner.invoke(hello)
        assert result.stderr_bytes == b""
