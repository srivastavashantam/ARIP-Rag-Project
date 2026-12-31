"""Show what a source would download, and start the download on request.

Show the number of files:  python -m arip.ingestion.run faa_regulations
Start the download:        python -m arip.ingestion.run faa_regulations --start
"""

import argparse
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from arip.core.exceptions import AripError, ConfigurationError, DownloadError
from arip.core.logger import configure_logging
from arip.core.settings import load_settings
from arip.ingestion.dgca_cars import plan_dgca_cars
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.easa_directives import plan_easa_directives, plan_easa_searches
from arip.ingestion.easa_fleet import plan_easa_fleet
from arip.ingestion.easa_rules import plan_easa_rules
from arip.ingestion.faa_aim import plan_faa_aim
from arip.ingestion.faa_circulars import plan_faa_ac_pages, plan_faa_acs
from arip.ingestion.faa_directives import plan_faa_directives
from arip.ingestion.faa_handbooks import plan_faa_handbooks
from arip.ingestion.faa_regulations import plan_faa_regulations
from arip.ingestion.progress import ProgressBar
from arip.ingestion.sources import SOURCES

# Messages of this file appear in the log under "arip.ingestion.run".
logger = logging.getLogger("arip.ingestion.run")

# "data" is ignored by Git, so downloaded files never reach GitHub.
RAW_FOLDER = Path("data/raw")

# So many failures in a row mean that the website has a problem or refuses ARIP.
# Asking for thousands of further files would then be useless and impolite.
MAX_FAILURES_IN_A_ROW = 5

# Each data set: its source, and the function that lists its files.
# A new data set needs only one new line here.
PLANS: dict[str, tuple[str, Callable[[Downloader, Path], list[PlannedFile]]]] = {
    "faa_regulations": ("ecfr", plan_faa_regulations),  # Title 14 of the CFR
    "easa_rules": ("easa", plan_easa_rules),  # Air operations and maintenance
    "faa_aim": ("faa_guidance", plan_faa_aim),  # Official guide for pilots
    "faa_handbooks": ("faa_guidance", plan_faa_handbooks),  # Training books, only guidance
    "faa_ac_pages": ("faa_ac", plan_faa_ac_pages),  # Step 1 of the ACs: links to the files
    "faa_acs": ("faa_ac", plan_faa_acs),  # Step 2: Advisory Circulars, not mandatory
    "dgca_cars": ("dgca", plan_dgca_cars),  # Civil Aviation Requirements of India
    "faa_directives": ("faa_ad", plan_faa_directives),  # Mandatory work on aircraft
    # Step 1 of the EASA ADs: search the numbers that the FAA ADs name.
    "easa_searches": ("easa", plan_easa_searches),
    "easa_directives": ("easa", plan_easa_directives),  # Step 2: details, no PDF files
    "easa_fleet": ("easa", plan_easa_fleet),  # Details of all European ADs for the fleet
}


def find_missing(files: Sequence[PlannedFile]) -> list[PlannedFile]:
    """Compare the plan with the folder and log the numbers.

    Args:
        files: Every file that the source offers.

    Returns:
        The files that are not here yet.

    Raises:
        DownloadError: If the plan is empty, two files have the same name, or a file
            on this computer has a wrong size.
    """
    # An empty list is more likely a mistake than a source without documents.
    if not files:
        raise DownloadError("The source list is empty")
    # The second file would never be saved, and nobody would notice it.
    if len({file.path for file in files}) != len(files):
        raise DownloadError("Two files in the plan have the same name")

    # A file that exists was completed earlier, because incomplete files are removed.
    missing = [file for file in files if not file.path.exists()]
    # Without a known size, a file that is already here cannot be compared.
    damaged = [
        file.path.name
        for file in files
        if file.path.exists() and file.size_bytes not in (None, file.path.stat().st_size)
    ]

    # Some websites do not give the size. The sum would then be too small.
    known = sum(file.size_bytes or 0 for file in missing)
    unknown = sum(file.size_bytes is None for file in missing)  # True counts as 1

    # These lines answer the question "how many files" before anything starts.
    logger.info("Files in the source list: %d", len(files))
    logger.info("Already here:             %d", len(files) - len(missing))
    logger.info("To download:              %d (%.1f MB)", len(missing), known / 1e6)
    # The warning is needed only when the sum is not complete.
    if unknown:
        logger.warning("The size of %d files is unknown", unknown)

    # A person must look at a damaged file. ARIP never deletes or replaces it.
    if damaged:
        raise DownloadError(f"Wrong size, please check these files: {', '.join(damaged)}")
    return missing  # Only these files will be downloaded


def download_all(downloader: Downloader, files: Sequence[PlannedFile]) -> bool:
    """Download the files one after another and show the progress.

    A failed file does not stop the others. The next run tries it again, because
    only files that are already here are left out.

    Args:
        downloader: The open connection to the source.
        files: The files that are not here yet.

    Returns:
        True if every file was downloaded.
    """
    done = in_a_row = 0  # Two counters, both starting at 0
    failed: list[str] = []  # The names of the files that could not be downloaded

    # The bar disappears at the end of this block, also after an error.
    with ProgressBar(len(files)) as bar:
        for file in files:
            bar.start_file(file.path.name, file.size_bytes)
            # "fetch" writes the start, the end and every error into the log.
            try:
                downloader.fetch(file, bar.update)
            except AripError:
                failed.append(file.path.name)
                in_a_row += 1
                bar.finish_file(success=False)
                # Stop here, so that the website is left alone.
                if in_a_row == MAX_FAILURES_IN_A_ROW:
                    logger.error("Stopped after %d failures in a row", in_a_row)
                    break
            else:
                done += 1
                in_a_row = 0  # The website works, so the count starts again
                bar.finish_file(success=True)

    # The four numbers always add up to the number of files.
    not_started = len(files) - done - len(failed)
    logger.info(
        "Finished: %d of %d downloaded, %d failed, %d not started",
        done,
        len(files),
        len(failed),
        not_started,
    )
    # One line at the end, so that nobody has to search the log for these names.
    if failed:
        logger.error("Failed files: %s", ", ".join(failed))
    return done == len(files)  # False if a file failed or was not started


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the program from the terminal.

    Args:
        arguments: Only for tests. None means: read them from the terminal.

    Returns:
        0 after a success and 1 after a failure, as the terminal expects.
    """
    # argparse explains the command and refuses an unknown name.
    parser = argparse.ArgumentParser(description="Download the documents of one source.")
    parser.add_argument("data_set", choices=sorted(PLANS), help="what to download")
    # Without this word, only the numbers are shown.
    parser.add_argument("--start", action="store_true", help="start the download")
    options = parser.parse_args(arguments)  # Ends the program if a word is wrong

    # The shared function writes the log and catches known errors.
    return run_safely(options.data_set, lambda: _run(options.data_set, start=options.start))


def run_safely(name: str, work: Callable[[], bool]) -> int:
    """Prepare the log, do the work and turn every error into a message.

    Args:
        name: What is done, for example "dgca_cars". It appears in the error messages.
        work: The function that does the work. It returns True after a success.

    Returns:
        0 after a success and 1 after a failure, as the terminal expects.
    """
    # The log needs these settings, so this error can only go to the terminal.
    try:
        settings = load_settings()
    except ConfigurationError as error:
        print(error, file=sys.stderr)
        return 1  # The message names the wrong setting, never its value
    configure_logging(settings.log_level, settings.log_dir)
    # A misspelt name in .env gives no error, so the values in use are shown here.
    logger.info("Log level %s, log folder %s", settings.log_level, settings.log_dir)

    # Every way to end the program leaves a message in the log.
    try:
        return 0 if work() else 1
    except AripError as error:
        logger.error("%s: %s", name, error)
    # Ctrl + C. Finished files stay, and an incomplete file is removed.
    except KeyboardInterrupt:
        logger.warning("Stopped by the user. The next start continues with the missing files")
    # A programming mistake. "exception" also logs the place in the code.
    except Exception:
        logger.exception("Unexpected error in %s", name)
    return 1  # All three cases are failures


def _run(data_set: str, *, start: bool) -> bool:
    """Show the plan, and download the missing files if this was requested."""
    source_name, make_plan = PLANS[data_set]  # For example "ecfr" and its function
    logger.info("Data set: %s", data_set)

    # The plan and the files use one connection and keep the pause between them.
    with Downloader(SOURCES[source_name]) as downloader:
        missing = find_missing(make_plan(downloader, RAW_FOLDER / source_name))

        # Nothing to do is a success, not an error.
        if not missing:
            logger.info("Everything is already here")
            return True  # No download is needed
        # The user sees the numbers first and decides then.
        if not start:
            logger.info("Nothing was downloaded. Add --start to begin")
            return True  # Showing the numbers was successful
        return download_all(downloader, missing)  # The user asked for the download


# True only when this file is started directly, not when another file imports it.
if __name__ == "__main__":
    sys.exit(main())
