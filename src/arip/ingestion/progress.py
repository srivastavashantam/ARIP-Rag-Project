"""Show the progress of a long download in the terminal."""

import logging
import shutil
import sys
import time
from types import TracebackType
from typing import Self, TextIO

BAR_LENGTH = 20  # The number of signs between "[" and "]"

# A real terminal can draw one line again and again. 10 times per second look smooth.
REDRAW_SECONDS = 0.1

# A log file cannot do that, so it gets a new line after 10 percent or 10 seconds.
LINE_PERCENT = 10
LINE_SECONDS = 10.0  # Shows that a slow download is still working


# A class is used because the numbers must be remembered between two calls.
class ProgressBar:
    """Count the finished files and draw a bar.

    While the bar is visible, the terminal shows only warnings and errors. The log
    file still gets every message.

    Example:
        >>> with ProgressBar(2) as bar:
        ...     bar.start_file("rules.xml", 16_142_409)
        ...     bar.update(8_000_000)
        ...     bar.finish_file(success=True)
    """

    def __init__(self, total_files: int, stream: TextIO | None = None) -> None:
        """Prepare the bar.

        Args:
            total_files: How many files will be downloaded. At least 1.
            stream: Only for tests: where to draw instead of the terminal.
        """
        # The log uses the same output, so the bar and the messages keep their order.
        self._stream = stream or sys.stderr
        self._one_line = self._stream.isatty()  # False if the output goes into a file

        # The whole download.
        self._total = total_files
        self._done = 0  # Finished files, with and without success
        self._failed = 0

        # The current file.
        self._name = ""
        self._size: int | None = None  # None means: the website did not say it
        self._bytes = 0

        # The drawing.
        self._started = time.monotonic()
        self._last_time = 0.0  # When the bar was drawn
        self._last_step = -1  # -1 makes sure that the first line is always written
        self._width = 0  # The length of the last text, needed to remove it

    def __enter__(self) -> Self:
        """Hide the normal log messages of the terminal."""
        # A message for each of many files would push the bar away.
        for handler in _terminal_handlers():
            handler.addFilter(self._allow_message)
        return self  # This is the name after "as" in "with ... as bar"

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Show the normal messages again, also after an error."""
        # Remove the same rule that was added at the start.
        for handler in _terminal_handlers():
            handler.removeFilter(self._allow_message)
        # The next message must not start behind the bar.
        if self._one_line:
            self._stream.write("\n")

    def start_file(self, name: str, size_bytes: int | None) -> None:
        """Show the name of the next file.

        Args:
            name: The file name.
            size_bytes: The expected size, or None if it is unknown.
        """
        # The bytes start at 0 again for each file.
        self._name, self._size, self._bytes = name, size_bytes, 0
        self._draw()

    def update(self, size_bytes: int) -> None:
        """Show how much of the current file has arrived.

        Args:
            size_bytes: All bytes of this file until now, not only the new ones.
        """
        # The old number is replaced. A repeated download therefore starts again at 0.
        self._bytes = size_bytes
        self._draw()

    def finish_file(self, *, success: bool) -> None:
        """Count the current file.

        Args:
            success: False if the file could not be downloaded.
        """
        self._done += 1
        self._failed += not success  # True counts as 1 and False as 0
        # The file is now part of "done", so its bytes must not count twice.
        self._size, self._bytes = None, 0
        self._draw()

    def _draw(self) -> None:
        """Draw the bar, but not more often than useful."""
        # A half finished file counts as half a file.
        part = min(self._bytes / self._size, 1.0) if self._size else 0.0
        # Every file counts the same, because the size is not always known.
        percent = 100 * (self._done + part) / self._total
        now = time.monotonic()  # In seconds
        finished = self._done == self._total  # The last state is always shown

        # All bytes can be here while the last file is still being checked and saved.
        if not finished:
            percent = min(percent, 99.9)
        step = int(percent // LINE_PERCENT)  # For example 4 for 40 to 49 percent

        # Drawing for every small part of a file would slow down the download.
        if self._one_line:
            if not finished and now - self._last_time < REDRAW_SECONDS:
                return  # Too early for the next drawing
        # Not a terminal: wait for the next 10 percent or 10 seconds.
        elif step == self._last_step and now - self._last_time < LINE_SECONDS:
            return  # Nothing new to report

        # Remember this drawing for the next decision.
        self._last_time, self._last_step = now, step
        # The second value is the time since the start.
        text = self._text(percent, now - self._started)

        # "\r" goes back to the start of the line, so the new text covers the old one.
        if self._one_line:
            # A text that is wider than the terminal would continue on a second line.
            text = text[: shutil.get_terminal_size().columns - 1]
            self._stream.write("\r" + text.ljust(self._width))
            self._width = len(text)  # The next text must cover this length
        else:
            self._stream.write(text + "\n")
        self._stream.flush()  # Show it now, not when the buffer is full

    def _text(self, percent: float, seconds: float) -> str:
        """Write all numbers in one line."""
        # For example 10 of 20 signs for 50 percent.
        filled = int(BAR_LENGTH * percent / 100)
        bar = "#" * filled + "-" * (BAR_LENGTH - filled)  # The rest of the bar is empty
        # "5.1f" keeps the same width for 5.0% and 100.0%.
        text = f"[{bar}] {percent:5.1f}% | {self._done} of {self._total} files"

        # Every line repeats this total, so "so far" shows that it is not a new failure.
        if self._failed:
            text += f" | failed so far: {self._failed}"

        # The time is only an estimate, so it is not shown at the very start.
        if 1 <= percent < 100:
            left = int(seconds * (100 - percent) / percent)
            text += f" | about {left // 60}:{left % 60:02} left"

        # The current file comes last, because a long name may be cut off.
        if self._size:
            text += f" | {self._bytes / 1e6:.1f} of {self._size / 1e6:.1f} MB"
        return f"{text} | {self._name}"  # The complete line

    def _allow_message(self, record: logging.LogRecord) -> bool:
        """Decide whether the terminal shows a log message."""
        # Normal messages go only into the log file.
        if record.levelno < logging.WARNING:
            return False
        # Remove the bar first. It is drawn again below the message.
        if self._one_line:
            self._stream.write("\r" + " " * self._width + "\r")
            self._stream.flush()
        return True  # Problems are always visible


def _terminal_handlers() -> list[logging.Handler]:
    """Find the part of the ARIP log that writes to the terminal."""
    # The log file handler is a child of StreamHandler, so the exact type is compared.
    handlers = logging.getLogger("arip").handlers
    # Usually this is exactly one handler. Without a log setup, it is none.
    return [handler for handler in handlers if type(handler) is logging.StreamHandler]
