"""Tests for the shared logging setup."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from arip.core.logger import configure_logging


def remove_handlers() -> None:
    """Return the ARIP logger to its state before a program starts."""
    logger = logging.getLogger("arip")  # The same logger that the setup changes
    # list() makes a copy, because the original list becomes shorter inside the loop.
    for handler in list(logger.handlers):
        # Close the file, because Windows cannot delete a file that is open.
        handler.close()
        logger.removeHandler(handler)


@pytest.fixture(autouse=True)
def clean_logger() -> Iterator[None]:
    """Remove the ARIP handlers after each test, so tests do not affect each other."""
    yield  # The test runs here
    remove_handlers()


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
    # DEBUG is lower than INFO, so this message must be ignored.
    configure_logging("INFO", log_dir=tmp_path)
    logging.getLogger("arip.demo").debug("Hidden detail")

    # The file exists, but the message is not in it.
    assert "Hidden detail" not in (tmp_path / "arip.log").read_text(encoding="utf-8")


def test_second_call_does_not_repeat_messages(tmp_path: Path) -> None:
    """Calling the setup twice still writes each message once."""
    # The second call must not add the terminal and the file again.
    configure_logging("INFO", log_dir=tmp_path)
    configure_logging("INFO", log_dir=tmp_path)
    logging.getLogger("arip.demo").info("Only once")

    # Two handlers of the same kind would write the message twice.
    assert (tmp_path / "arip.log").read_text(encoding="utf-8").count("Only once") == 1


def test_each_run_has_its_own_id(tmp_path: Path) -> None:
    """Two runs get different IDs, and each message carries the ID of its run."""
    # Each loop acts like one start of the program.
    for message in ("First run", "Second run"):
        configure_logging("INFO", log_dir=tmp_path)
        logging.getLogger("arip.demo").info(message)
        remove_handlers()  # The next loop then behaves like a new program

    # Both runs write to the same file, so all lines are read together.
    lines = (tmp_path / "arip.log").read_text(encoding="utf-8").splitlines()
    # A header line is " RUN 4f2a9c1b", so the ID is its last word.
    first_id, second_id = [line.split()[-1] for line in lines if line.startswith(" RUN ")]
    assert first_id != second_id

    # Each message is found once, and its line contains the ID of the same run.
    [first_line] = [line for line in lines if line.endswith("First run")]
    [second_line] = [line for line in lines if line.endswith("Second run")]  # Exactly one line
    assert f"| {first_id} |" in first_line
    assert f"| {second_id} |" in second_line


def test_program_continues_without_a_log_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blocked log folder gives a warning, and messages still reach the terminal."""
    # A file with the same name prevents the folder from being created.
    blocked = tmp_path / "blocked"
    blocked.write_text("This is a file, not a folder.", encoding="utf-8")

    # This must not stop the program, although the file cannot be written.
    configure_logging("INFO", log_dir=blocked)
    logging.getLogger("arip.demo").info("Still running")

    # The terminal shows the problem and also the normal message.
    terminal = capsys.readouterr().err
    assert "Cannot write logs" in terminal
    assert "Still running" in terminal


def test_wrong_level_is_rejected(tmp_path: Path) -> None:
    """A wrong level name raises a clear error instead of being ignored."""
    # The test passes only if the error appears and names the wrong level.
    with pytest.raises(ValueError, match="LOUD"):
        configure_logging("LOUD", log_dir=tmp_path)
