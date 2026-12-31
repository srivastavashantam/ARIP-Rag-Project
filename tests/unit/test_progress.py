"""Tests for the progress bar."""

import io
import logging

import pytest

from arip.ingestion.progress import ProgressBar


# StringIO keeps the text in memory. isatty() tells the bar what it is writing to.
class FakeTerminal(io.StringIO):
    """A terminal that remembers everything that was drawn."""

    def isatty(self) -> bool:
        """Say that this is a real terminal."""
        return True  # The bar then draws one line again and again


def test_bar_counts_files_and_bytes() -> None:
    """Half of the second file means 75 percent of two files."""
    output = io.StringIO()  # Not a terminal, so each state gets its own line

    # The first file fails, and the second one is half finished.
    with ProgressBar(2, output) as bar:
        bar.start_file("a.xml", 10)
        bar.finish_file(success=False)
        bar.start_file("b.xml", 4_000_000)
        bar.update(2_000_000)
        bar.finish_file(success=True)

    lines = output.getvalue().splitlines()  # Every line that was written
    # Nothing is finished at the start.
    assert lines[0].startswith("[--------------------]   0.0% | 0 of 2 files")
    # Half of the second file has arrived.
    assert lines[-2].startswith("[###############-----]  75.0% | 1 of 2 files | failed so far: 1")
    assert "2.0 of 4.0 MB | b.xml" in lines[-2]
    # A failed file is finished, but it stays visible as failed.
    assert lines[-1].startswith("[####################] 100.0% | 2 of 2 files | failed so far: 1")


def test_log_file_does_not_get_too_many_lines() -> None:
    """A thousand small files give a few lines, not a thousand."""
    output = io.StringIO()  # Acts like a log file

    # The size is unknown, as on some websites.
    with ProgressBar(1000, output) as bar:
        for number in range(1000):
            bar.start_file(f"{number}.pdf", None)
            bar.finish_file(success=True)

    # One line for 0, 10, 20 ... and 100 percent.
    assert len(output.getvalue().splitlines()) == 11


def test_last_line_counts_every_file() -> None:
    """100 percent is shown only when the last file is really finished."""
    output = io.StringIO()  # Acts like a log file

    # All bytes have arrived, but the file is still being checked and saved.
    with ProgressBar(1, output) as bar:
        bar.start_file("a.xml", 10)
        bar.update(10)
        assert "100.0%" not in output.getvalue()
        bar.finish_file(success=True)

    # The number of files agrees with the percentage.
    assert "100.0% | 1 of 1 files" in output.getvalue().splitlines()[-1]


def test_terminal_uses_one_line() -> None:
    """In a real terminal, the bar covers itself."""
    output = FakeTerminal()  # isatty() is True here

    # One complete download.
    with ProgressBar(1, output) as bar:
        bar.start_file("a.xml", 10)
        bar.finish_file(success=True)

    # Each drawing goes back to the start of the line. Only the end starts a new line.
    assert output.getvalue().startswith("\r[")
    assert output.getvalue().count("\n") == 1


def test_problems_stay_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bar hides normal messages, but never a warning."""
    # A log that writes into the memory, with the same type as the real terminal log.
    terminal = io.StringIO()
    logger = logging.getLogger("arip")  # The parent of all ARIP loggers
    monkeypatch.setattr(logger, "handlers", [logging.StreamHandler(terminal)])
    monkeypatch.setattr(logger, "level", logging.INFO)

    # Both messages are sent while the bar is visible.
    with ProgressBar(1, io.StringIO()):
        logger.info("normal")
        logger.warning("problem")
    logger.info("after the bar")  # Normal messages are back

    assert terminal.getvalue().splitlines() == ["problem", "after the bar"]
