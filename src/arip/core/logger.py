"""Logging setup shared by every part of ARIP."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Layout of one log line: time | level | module name | message.
# Example: 2026-12-29 17:30:00 | INFO     | arip.ingestion | Loaded 25 documents
# "-8s" pads the level to 8 characters, so the columns line up.
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# A relative path: the folder is created where the program is started.
DEFAULT_LOG_DIR = Path("logs")

# Together these limit the logs to about 30 MB: one current file and five old ones.
MAX_FILE_BYTES = 5_000_000  # Start a new file at about 5 MB
OLD_FILES_TO_KEEP = 5  # The oldest file is deleted after this


def configure_logging(level: str = "INFO", log_dir: Path = DEFAULT_LOG_DIR) -> None:
    """Send ARIP log messages to the terminal and to a file.

    Call this once when a program starts, for example the API or a script.
    Other modules only need ``logging.getLogger(__name__)``. If the file cannot
    be opened, ARIP logs a warning and continues with the terminal only.

    Args:
        level: The lowest level to show: DEBUG, INFO, WARNING, ERROR or CRITICAL.
        log_dir: The folder for ``arip.log``. It is created if it is missing.

    Raises:
        ValueError: If the level name is not valid.

    Example:
        >>> configure_logging("DEBUG")
    """
    # Configure only the "arip" logger, so other libraries keep their own settings.
    # Loggers such as "arip.core" are its children and use the same setup.
    logger = logging.getLogger("arip")

    # Messages below this level are ignored. upper() also accepts "info".
    # A wrong name raises ValueError, so a mistake in the settings is not hidden.
    logger.setLevel(level.upper())

    # A handler decides where messages go. If the handlers already exist, stop here,
    # because adding them again would repeat every message.
    if logger.handlers:
        return

    # Both handlers use the same layout.
    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    # Handler 1: the terminal. It is added first, so that it can show a warning
    # if the log file below cannot be opened.
    terminal = logging.StreamHandler()
    terminal.setFormatter(formatter)
    logger.addHandler(terminal)

    # Handler 2: the file. A full disk or a missing permission must not stop ARIP,
    # so only file system errors (OSError) are caught here.
    try:
        # Create the folder, and its parents, if they are missing.
        log_dir.mkdir(parents=True, exist_ok=True)
        # When the file is full, it is renamed to arip.log.1 and a new one starts.
        file = RotatingFileHandler(
            log_dir / "arip.log",
            maxBytes=MAX_FILE_BYTES,
            backupCount=OLD_FILES_TO_KEEP,
            encoding="utf-8",  # Saves every language correctly, not only English
        )
    except OSError as error:
        # Report the problem and continue with the terminal only.
        logger.warning("Cannot write logs to %s: %s", log_dir, error)
        return

    file.setFormatter(formatter)
    logger.addHandler(file)
