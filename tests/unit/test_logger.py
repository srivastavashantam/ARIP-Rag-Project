"""Tests for the shared logging setup."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from arip.core.logger import configure_logging


@pytest.fixture(autouse=True)
def clean_logger() -> Iterator[None]:
    """Remove the ARIP handlers after each test, so tests do not affect each other."""
    yield  # The test runs here
    logger = logging.getLogger("arip")
    for handler in list(logger.handlers):
        # Close the file, because Windows cannot delete a file that is open.
        handler.close()
        logger.removeHandler(handler)


def test_message_goes_to_terminal_and_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One message appears in both places."""
    # tmp_path is a temporary folder, so the real logs folder is not used.
    configure_logging("INFO", log_dir=tmp_path)
    logging.getLogger("arip.demo").info("Loaded 25 documents")

    # Logging writes to the error stream of the terminal, which capsys records.
    assert "Loaded 25 documents" in capsys.readouterr().err
    assert "Loaded 25 documents" in (tmp_path / "arip.log").read_text(encoding="utf-8")


def test_message_below_the_level_is_hidden(tmp_path: Path) -> None:
    """A DEBUG message is not written when the level is INFO."""
    configure_logging("INFO", log_dir=tmp_path)
    logging.getLogger("arip.demo").debug("Hidden detail")

    assert "Hidden detail" not in (tmp_path / "arip.log").read_text(encoding="utf-8")


def test_second_call_does_not_repeat_messages(tmp_path: Path) -> None:
    """Calling the setup twice still writes each message once."""
    configure_logging("INFO", log_dir=tmp_path)
    configure_logging("INFO", log_dir=tmp_path)
    logging.getLogger("arip.demo").info("Only once")

    assert (tmp_path / "arip.log").read_text(encoding="utf-8").count("Only once") == 1


def test_program_continues_without_a_log_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blocked log folder gives a warning, and messages still reach the terminal."""
    # A file with the same name prevents the folder from being created.
    blocked = tmp_path / "blocked"
    blocked.write_text("This is a file, not a folder.", encoding="utf-8")

    configure_logging("INFO", log_dir=blocked)
    logging.getLogger("arip.demo").info("Still running")

    terminal = capsys.readouterr().err
    assert "Cannot write logs" in terminal
    assert "Still running" in terminal


def test_wrong_level_is_rejected(tmp_path: Path) -> None:
    """A wrong level name raises a clear error instead of being ignored."""
    with pytest.raises(ValueError, match="LOUD"):
        configure_logging("LOUD", log_dir=tmp_path)
