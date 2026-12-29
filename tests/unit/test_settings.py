"""Tests for reading and checking the settings."""

import traceback
from pathlib import Path

import pytest

from arip.core.exceptions import AripError, ConfigurationError
from arip.core.settings import load_settings


@pytest.fixture(autouse=True)
def empty_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test without a ``.env`` file or ARIP settings.

    The real ``.env`` file is never read, so its values cannot change a result.
    monkeypatch undoes every change after the test.
    """
    monkeypatch.chdir(tmp_path)  # An empty folder, so there is no .env file
    # Settings of this computer are hidden. raising=False accepts a missing one.
    for name in ("ARIP_LOG_LEVEL", "ARIP_LOG_DIR"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_are_used_when_nothing_is_set() -> None:
    """ARIP can start without any configuration."""
    settings = load_settings()  # No .env file and no environment values

    # These are the default values written in the Settings class.
    assert settings.log_level == "INFO"
    assert settings.log_dir == Path("logs")


def test_values_come_from_the_env_file() -> None:
    """Values in .env replace the defaults, and keys of other tools are ignored."""
    # Two ARIP values, and one key that belongs to another tool.
    Path(".env").write_text(
        "ARIP_LOG_LEVEL=DEBUG\nARIP_LOG_DIR=my-logs\nOTHER_TOOL_KEY=example\n", encoding="utf-8"
    )

    settings = load_settings()  # The unknown key must not cause an error

    # Both values come from the file, not from the defaults.
    assert settings.log_level == "DEBUG"
    assert settings.log_dir == Path("my-logs")


def test_environment_wins_over_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """A server can replace a value without changing the file."""
    # The same setting has two different values.
    Path(".env").write_text("ARIP_LOG_LEVEL=DEBUG\n", encoding="utf-8")
    monkeypatch.setenv("ARIP_LOG_LEVEL", "ERROR")

    # The value of the environment is used.
    assert load_settings().log_level == "ERROR"


def test_wrong_value_is_rejected_without_showing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The error names the setting, but the value could be a secret, so it stays hidden."""
    # Imagine that a key was written into the wrong setting by mistake.
    monkeypatch.setenv("ARIP_LOG_LEVEL", "private-value")

    # The error must name the setting. "caught" keeps the error for the checks below.
    with pytest.raises(ConfigurationError, match="ARIP_LOG_LEVEL") as caught:
        load_settings()

    # The full error text, as the terminal or a log file would show it.
    shown = "".join(traceback.format_exception(caught.value))
    assert "private-value" not in shown
    # Code that handles every ARIP problem must also catch this one.
    assert isinstance(caught.value, AripError)
