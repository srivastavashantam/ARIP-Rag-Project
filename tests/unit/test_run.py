"""Tests for the program that shows the plan and downloads the files."""

import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion import run
from arip.ingestion.downloader import Downloader, PlannedFile


# Takes the place of the real downloader. No request is sent.
class FakeDownloader(Downloader):
    """Save four bytes for each file, or fail for the chosen names."""

    def __init__(self, *broken: str) -> None:
        """Remember which files shall fail."""
        self.broken = broken  # For example ("1.pdf",)
        self.asked: list[str] = []  # The names of all requested files

    def fetch(  # type: ignore[override]  # The proof is not needed in these tests
        self, plan: PlannedFile, on_bytes: Callable[[int], None] | None = None
    ) -> None:
        """Act like the real function."""
        self.asked.append(plan.path.name)
        # A real failure also ends with this error.
        if plan.path.name in self.broken:
            raise DownloadError("HTTP 404")
        plan.path.write_bytes(b"data")


def planned(folder: Path, count: int) -> list[PlannedFile]:
    """Create a plan with the files 0.pdf, 1.pdf and so on."""
    # Every file has the size that FakeDownloader writes.
    return [
        PlannedFile(url=f"https://www.faa.gov/{n}.pdf", path=folder / f"{n}.pdf", size_bytes=4)
        for n in range(count)
    ]


def test_numbers_are_shown_before_the_start(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The log says how many files exist, are here and are missing."""
    caplog.set_level(logging.INFO)  # Normal messages are needed here
    files = planned(tmp_path, 3)
    files[0].path.write_bytes(b"data")  # The first file was downloaded before

    # Only the two other files are missing.
    assert run.find_missing(files) == files[1:]
    # The numbers are at the end of the first three messages.
    text = " ".join(caplog.text.split())
    assert "Files in the source list: 3" in text
    assert "Already here: 1" in text
    assert "To download: 2 (0.0 MB)" in text


def test_wrong_plan_is_refused(tmp_path: Path) -> None:
    """An empty list, a repeated name and a damaged file stop the program."""
    # A source without files is more likely a mistake in the list.
    with pytest.raises(DownloadError, match="empty"):
        run.find_missing([])

    # Two documents with one name would lose one of them.
    with pytest.raises(DownloadError, match="same name"):
        run.find_missing(planned(tmp_path, 1) * 2)

    # The list says 4 bytes, but this file has 2.
    (tmp_path / "0.pdf").write_bytes(b"da")
    # The error names the file, so that a person can find it.
    with pytest.raises(DownloadError, match="0.pdf"):
        run.find_missing(planned(tmp_path, 1))


def test_one_failure_does_not_stop_the_others(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The remaining files are downloaded, and the log names the missing file."""
    downloader = FakeDownloader("1.pdf")  # Only the second file fails

    # False, because one file is missing.
    assert run.download_all(downloader, planned(tmp_path, 3)) is False
    assert downloader.asked == ["0.pdf", "1.pdf", "2.pdf"]
    # The last message names only the file that is missing.
    assert caplog.messages[-1] == "Failed files: 1.pdf"


def test_many_failures_in_a_row_stop_the_download(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A website that refuses everything is left alone."""
    caplog.set_level(logging.INFO)  # The summary is a normal message
    # The first file works, and all others fail.
    downloader = FakeDownloader(*(f"{n}.pdf" for n in range(1, 100)))

    assert run.download_all(downloader, planned(tmp_path, 100)) is False
    # One success and five failures. The other 94 files are not requested.
    assert len(downloader.asked) == 1 + run.MAX_FAILURES_IN_A_ROW
    assert "1 of 100 downloaded, 5 failed, 94 not started" in caplog.text


@pytest.fixture
def program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeDownloader:
    """Prepare the whole program with two files, without internet and log file."""
    downloader = FakeDownloader()  # Every file works

    def connect(source: object) -> Downloader:
        """Give the fake downloader instead of a real connection."""
        return downloader  # The same object each time, so it remembers all requests

    # __exit__ would close a connection that does not exist.
    monkeypatch.setattr(FakeDownloader, "__exit__", lambda *details: None)
    monkeypatch.setattr(run, "Downloader", connect)
    # The tests must not write into the real log or the real data folder.
    monkeypatch.setattr(run, "configure_logging", lambda level, folder: None)
    monkeypatch.setitem(
        run.PLANS, "faa_regulations", ("ecfr", lambda downloader, folder: planned(tmp_path, 2))
    )
    return downloader  # The test can see which files were requested


def test_download_needs_the_word_start(program: FakeDownloader) -> None:
    """Without --start, the program only shows the numbers."""
    # 0 means success. No file was requested.
    assert run.main(["faa_regulations"]) == 0
    assert program.asked == []

    # Now the user has decided to start.
    assert run.main(["faa_regulations", "--start"]) == 0
    assert program.asked == ["0.pdf", "1.pdf"]

    # Everything is here, so a second start has nothing to do.
    assert run.main(["faa_regulations", "--start"]) == 0
    assert len(program.asked) == 2


# Each error ends the program in a different way.
@pytest.mark.parametrize(
    ("error", "message"),
    [
        (DownloadError("no list"), "no list"),  # A known problem
        (KeyboardInterrupt(), "Stopped by the user"),  # Ctrl + C
        (ZeroDivisionError("mistake"), "Unexpected error"),  # A programming mistake
    ],
)
def test_every_error_reaches_the_log(
    program: FakeDownloader,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: BaseException,
    message: str,
) -> None:
    """No error ends the program without a message."""

    def broken_plan(downloader: Downloader, folder: Path) -> list[PlannedFile]:
        """Fail while the plan is made."""
        raise error  # The error from the list above

    # 1 tells the terminal that something went wrong.
    monkeypatch.setitem(run.PLANS, "faa_regulations", ("ecfr", broken_plan))
    assert run.main(["faa_regulations"]) == 1
    assert message in caplog.text
