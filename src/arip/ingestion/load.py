"""Read the downloaded files of a source, check them and save them in the database.

One source:    python -m arip.ingestion.load dgca_cars
All sources:   python -m arip.ingestion.load all
"""

import argparse
import csv
import json
import logging
import re
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

from arip.core.documents import Document, SourceFile
from arip.core.exceptions import AripError, DownloadError, ParsingError
from arip.core.web_page import PageReader, clean
from arip.ingestion.faa_directives import FLEET, list_fleet_files
from arip.ingestion.progress import ProgressBar
from arip.ingestion.run import RAW_FOLDER, run_safely
from arip.monitoring.tracking import record_run
from arip.parsing.dgca_cars import parse_dgca_car, read_car_list
from arip.parsing.easa_directives import parse_easa_directive
from arip.parsing.easa_rules import parse_easa_rules
from arip.parsing.faa_aim import parse_faa_aim
from arip.parsing.faa_directives import parse_faa_directive
from arip.parsing.faa_guidance import parse_faa_circular, parse_faa_handbook
from arip.parsing.faa_regulations import parse_faa_regulations
from arip.parsing.references import find_references
from arip.storage.database import Database, Link, LoadedDocument, ReviewItem

# Messages of this file appear in the log under "arip.ingestion.load".
logger = logging.getLogger("arip.ingestion.load")

DATABASE = Path("data/arip.db")  # "data" is ignored by Git
EXPERIMENT = "document-loading"  # All loads stand together in MLflow

# These ACs are not for an airline with transport aircraft (decision of 2026-12-31):
# small airplanes (23), helicopters (27, 29), airports (150) and other equipment.
SKIPPED_CIRCULARS = ("23", "27", "29", "150", "450")
# The handbooks for maintenance, flying and weather. The others are for balloons,
# gliders, helicopters, parachutes and similar aircraft.
HANDBOOKS = {
    "FAA-H-8083-1B",  # Weight and balance
    "FAA-H-8083-2A",  # Risk management
    "FAA-H-8083-3C",  # Airplane flying
    "FAA-H-8083-15B",  # Instrument flying
    "FAA-H-8083-16B",  # Instrument procedures
    "FAA-H-8083-25C",  # Aeronautical knowledge
    "FAA-H-8083-28B",  # Aviation weather
    "FAA-H-8083-30B",  # Maintenance: general
    "FAA-H-8083-31B",  # Maintenance: airframe
    "FAA-H-8083-32B",  # Maintenance: powerplant
}

# A directive that names only these models of the Boeing 737 is not for a modern fleet.
OLD_737 = re.compile(r"-\s?[1-5]00[A-Z]{0,2}\b")
# The modern models: 737-600 to -900, and the 737 MAX (-7, -8, -9, -10 and -8200).
NEW_737 = re.compile(
    r"-\s?[6-9]00[A-Z]{0,2}\b|737[-–](?:7|8|9|10|8200)\b|737\s?MAX|737\s?NG|Next.Generation"
)
OTHER_FLEET = re.compile(FLEET.pattern.replace(r"\b737\b|", ""))  # Everything but the 737
SUPERSEDED_BY = re.compile(
    r"SUPERSEDED BY\s+(?:EASA\s+|DGAC\s+)?(?:AD\s+)?([\w-]+\d(?:R\d+)?)", re.I
)


class Job(NamedTuple):  # The work that waits for one file
    """One file that gives one or more documents."""

    file: Path  # The file that proves the origin
    read: Callable[[], list[Document]]  # Reads the file when the turn comes


def _jobs_faa_regulations(raw: Path) -> list[Job]:
    """Use the newest edition of Title 14."""
    path = _newest(raw / "ecfr", "ECFR-title14-*.xml")  # One file has all rules
    return [Job(path, partial(parse_faa_regulations, path))]


def _jobs_easa_rules(raw: Path) -> list[Job]:
    """Use both books. The PDF files next to them are only for the comparison."""
    paths = sorted((raw / "easa" / "rules").glob("*.zip"))  # One file for each book
    return [Job(path, partial(parse_easa_rules, path)) for path in paths]


def _jobs_faa_aim(raw: Path) -> list[Job]:
    """Use every page of the newest edition."""
    # The name of the folder is the date of the edition, for example "2026-12-24".
    folder = _newest(raw / "faa_guidance" / "aim", "20*")
    pages = sorted(folder.glob("*.html"))  # One page for each section
    # The edition is given to each page.
    return [Job(path, partial(parse_faa_aim, path, folder.name)) for path in pages]


def _jobs_faa_directives(raw: Path) -> list[Job]:
    """Use the directives that the newest lists name for the fleet."""
    # Files of an earlier and larger choice are not in this list.
    return [
        Job(path, partial(_single, parse_faa_directive, path, facts))
        for path, facts in list_fleet_files(raw / "faa_ad")
    ]


def _jobs_easa_directives(raw: Path) -> list[Job]:
    """Use every details page. Pages for other aircraft are left out later."""
    # The aircraft is known only after the page was read.
    paths = sorted((raw / "easa" / "directives").glob("*.html"))
    # One document for each page.
    return [Job(path, partial(_single, parse_easa_directive, path)) for path in paths]


def _jobs_dgca_cars(raw: Path) -> list[Job]:
    """Join each row of the newest lists with its PDF file."""
    folder = raw / "dgca"  # The lists and the files of DGCA
    # The code at the end of the address connects a file with its row in the list.
    files = {
        (record.path.split("/")[-2], record.url.split("attachId=")[-1]): raw / record.path
        for record in _records(raw, folder / "cars").values()
    }
    jobs: list[Job] = []  # One job for each file in the lists
    # DGCA has one list for each section, and every list was saved several times.
    sections = {path.name.split("-")[1] for path in (folder / "lists").glob("section-*")}
    for section in sorted(sections, key=int):  # In the order 1, 2, ... 11
        # Only the newest list says what is in force.
        listing = _newest(folder / "lists", f"section-{section}-*.html")
        # Each row with a link is one CAR.
        for entry in read_car_list(listing):
            path = files.get((f"section-{section}", entry.code)) if entry.code else None
            # Without a PDF file, the list itself is the origin.
            jobs.append(Job(path or listing, partial(_single, parse_dgca_car, entry, path)))
    return jobs  # In the order of the website


def _jobs_faa_acs(raw: Path) -> list[Job]:
    """Use the files of the current ACs, without those for other aircraft."""
    folder = raw / "faa_ac"  # The lists, pages and files of the ACs
    # The newest list says which ACs are current.
    with _newest(folder / "lists", "current-*.csv").open(encoding="utf-8-sig", newline="") as file:
        numbers = {row["DOCUMENTNUMBER"].strip() for row in csv.DictReader(file)}
    jobs: list[Job] = []  # One job for each PDF file
    without_page = set(numbers)  # Each AC whose page is found below is removed here
    # Each AC has one saved web page with its details.
    for record in _records(raw, folder / "pages").values():
        page = raw / record.path
        # The address ends with the number. The FAA writes "70/7460-1N" as "70_7460-1N" there.
        number = unquote(record.url.rsplit("/", 1)[-1]).replace("_", "/")
        without_page.discard(number)  # The page of this AC exists
        # The series stands before the first dash or dot, for example "150" in "150/5300-13B".
        if number not in numbers or re.split(r"[-./]", number)[0] in SKIPPED_CIRCULARS:
            continue
        # The folder has the same name as the page, but without the date.
        files = sorted((folder / "files" / page.stem.rsplit("_", 1)[0]).glob("*.pdf"))
        # An AC can have several files, for example its changes.
        jobs += [
            Job(path, partial(_single, parse_faa_circular, path, page, number, record.url))
            for path in files
        ]
        # An AC without a file must not disappear silently.
        if not files:
            logger.warning("AC %s has no PDF file", number)
    # A page that is missing, or a number in another form, must not hide an AC.
    if without_page:
        logger.warning("ACs without a saved page: %s", ", ".join(sorted(without_page)))
    return jobs  # The ACs for other aircraft are not among them


def _jobs_faa_handbooks(raw: Path) -> list[Job]:
    """Use the chosen handbooks with the titles and years of the FAA list."""
    folder = raw / "faa_guidance"  # The AIM and the handbooks
    # The saved list has one row for each handbook.
    reader = PageReader()
    reader.feed(_newest(folder / "lists", "handbooks-*.html").read_text(encoding="utf-8"))
    jobs: list[Job] = []  # One job for each PDF file
    for row in reader.rows:  # One handbook in each row
        cells = [clean(cell) for cell in row.cells]  # The visible words of each column
        # The first column has the number. Rows such as "Addendum" have none.
        if len(cells) != 3 or cells[0] not in HANDBOOKS:
            continue
        number, title, year = cells  # The three columns of the list
        # An addendum is a file of its own in the same folder.
        jobs += [
            Job(path, partial(_single, parse_faa_handbook, path, number, title, year))
            for path in sorted((folder / "handbooks" / number).glob("*.pdf"))
        ]
    # A changed list must not remove a whole handbook.
    if missing := HANDBOOKS - {job.file.parent.name for job in jobs}:
        raise DownloadError(f"Handbooks not found: {', '.join(sorted(missing))}")
    return jobs  # All chosen handbooks were found


def _single(read: Callable[..., Document], *values: object) -> list[Document]:
    """Put the only document of a file into a list, so that all jobs look the same."""
    return [read(*values)]  # Most files hold exactly one document


# A new source needs only one new line here.
SOURCES: dict[str, Callable[[Path], list[Job]]] = {
    "dgca_cars": _jobs_dgca_cars,
    "faa_regulations": _jobs_faa_regulations,
    "easa_rules": _jobs_easa_rules,
    "faa_directives": _jobs_faa_directives,
    "easa_directives": _jobs_easa_directives,
    "faa_aim": _jobs_faa_aim,
    "faa_handbooks": _jobs_faa_handbooks,
    "faa_acs": _jobs_faa_acs,
}


def load_source(source: str, raw: Path, database: Database) -> Counter[str]:
    """Read, check and save all documents of one source.

    A damaged file does not stop the others. It is reported and goes to the review list.

    Args:
        source: The name, for example "dgca_cars".
        raw: The folder with the downloaded files.
        database: The open database.

    Returns:
        How many documents are new, changed, unchanged, skipped and failed, and the size of
        the source.

    Raises:
        AripError: If the list of files cannot be read or nothing can be saved.
    """
    jobs = SOURCES[source](raw)  # Find the files of this source
    # An empty source means that its download is missing.
    if not jobs:
        raise DownloadError(f"No files for {source}. Download them first")
    logger.info("%s: reading %d files", source, len(jobs))
    records = _records(raw, *{job.file.parent for job in jobs})  # The origin of each file

    loaded: list[tuple[Document, SourceFile]] = []  # What was read
    problems: list[ReviewItem] = []  # Points for the review list
    failed = 0  # The number of files that could not be read
    with ProgressBar(len(jobs)) as bar:  # The bar shows the progress in the terminal
        for job in jobs:  # One file after another
            bar.start_file(job.file.name, None)
            # Only known problems of a file are caught. A mistake in the code stops here.
            try:
                name = job.file.relative_to(raw).as_posix()
                # Without its record, the origin of a file is unknown.
                if name not in records:
                    raise ParsingError(f"{name} has no download record")
                loaded += [(document, records[name]) for document in job.read()]
                bar.finish_file(success=True)
            except ParsingError as error:
                failed += 1
                logger.error("%s: %s", source, error)
                problems.append(ReviewItem(job.file.name, str(error)))
                bar.finish_file(success=False)

    documents = [document for document, _ in loaded]  # Without the origins
    kept = _choose(source, documents, problems)  # Leave out what the fleet does not need
    _mark_replaced(documents)
    kept = _make_unique(kept)  # Two documents with one key would replace each other
    # The origin of each document that is saved.
    ids = {id(document) for document in kept}
    # Save everything in one step, so that a stopped run leaves nothing half done.
    counts = database.save_source(
        source,
        [
            LoadedDocument(document, file, _links(document))
            for document, file in loaded
            if id(document) in ids
        ],
        problems,
    )
    counts["skipped"] = len(documents) - len(kept)  # The documents that were left out
    counts["failed files"] = failed  # The caller uses this number for the result of the program
    counts["files"] = len(jobs)  # The number of files that were chosen
    _report(source, kept, counts)
    return counts  # The caller records these numbers


def _choose(source: str, documents: list[Document], problems: list[ReviewItem]) -> list[Document]:
    """Leave out directives for aircraft that are not in the fleet."""
    if source not in ("faa_directives", "easa_directives"):
        return documents  # The other sources were already chosen by their files
    kept = []
    for document in documents:
        # The details page of EASA always names the types.
        if source == "easa_directives":
            reason = "" if FLEET.search(document.applicability) else "Not for the fleet"
        else:
            # The FAA list has also the ADs for older models of the 737.
            reason = "Only for the Boeing 737-100 to -500" if _only_old_737(document) else ""
        # The reason is saved, so that a person can check each choice.
        if reason:
            problems.append(ReviewItem(document.key, f"Left out: {reason}: {document.title}"))
        else:
            kept.append(document)
    return kept  # Only what the fleet needs


def _only_old_737(document: Document) -> bool:
    """Tell whether a directive is only for the older models of the Boeing 737.

    The full applicability is used. AD 2026-13206 shows why: its summary names only old
    models, but the directive is also for the 737-800.
    """
    text = document.applicability  # The words of the directive itself
    # Every doubt keeps the directive: no text, no model number, or another aircraft.
    return bool(
        "737" in text
        and OLD_737.search(text)
        and not NEW_737.search(text)
        and not OTHER_FLEET.search(text)
    )


def _mark_replaced(documents: list[Document]) -> None:
    """Mark the directives that a newer one replaces, with the day of the change."""
    # Several documents can have the same number, for example a correction.
    by_name: dict[str, list[Document]] = {}
    for document in documents:  # First collect all names
        by_name.setdefault(document.identifier, []).append(document)
        # Old rules name only the amendment, for example "Amendment 39-9117".
        if amendment := document.details.get("amendment"):
            number = amendment.replace("–", "-").replace(" ", "").rpartition("39-")[2]
            by_name.setdefault(f"Amendment 39-{number}", []).append(document)

    for document in documents:
        # EASA writes the new directive into the title of the old one.
        if found := SUPERSEDED_BY.search(document.details.get("state", "")):
            document.details["replaced_by"] = f"EASA AD {found[1]}"
            # The newer directive can be missing in ARIP.
            newer = by_name.get(f"EASA AD {found[1]}", [])
            # An unknown day is not guessed.
            document.end_date = newer[0].start_date if newer else None
        # The FAA writes the old directives into the new one.
        for name in document.replaces:
            for old in by_name.get(name, []):
                # A document cannot replace itself or its own correction.
                if old.identifier == document.identifier:
                    continue
                old.status = "superseded"  # The old directive no longer applies
                old.end_date = document.start_date  # From this day the new one applies
                # The answer can point to the new one.
                old.details["replaced_by"] = document.identifier


def _make_unique(documents: list[Document]) -> list[Document]:
    """Leave out exact repetitions, and give a number to a second document with one key."""
    seen: dict[str, list[Document]] = {}  # All documents with the same key
    unique = []  # The result
    for document in documents:  # Compare each document with the earlier ones
        same = seen.setdefault(document.key, [])  # The documents with this key until now
        same.append(document)
        # EASA prints a few texts at two places. One copy is enough for a search.
        if any(document.sections == other.sections for other in same[:-1]):
            continue
        # The texts differ, so both are kept and a person should find out why.
        if len(same) > 1:
            document.problems.append(f"The source has this document {len(same)} times")
            document.key = f"{document.key} #{len(same)}"  # The second one gets "#2"
        unique.append(document)
    return unique  # In the same order


def _links(document: Document) -> list[Link]:
    """Collect the references of a document."""
    # These concern the whole document.
    links = [Link(None, "replaces", name) for name in document.replaces]
    own = document.identifier  # Its own name is not a reference
    # All other references belong to one section.
    for place, section in enumerate(document.sections):
        links += [
            Link(place, "refers", name)
            for name in find_references(section.text, document.authority)
            if name != own  # A document names itself in its heading
        ]
    return links  # The storage saves them with the document


def _newest(folder: Path, pattern: str) -> Path:
    """Return the newest file or folder. The date in the name makes it the last one."""
    paths = sorted(folder.glob(pattern))  # The names sort by date
    # A missing download must be named, not guessed.
    if not paths:
        raise DownloadError(f"Nothing found: {folder / pattern}")
    return paths[-1]  # The last one is the newest


def _records(raw: Path, *folders: Path) -> dict[str, SourceFile]:
    """Read the download records of some folders and everything below them."""
    records: dict[str, SourceFile] = {}  # The path of a file finds its record
    for folder in folders:  # Several folders can be asked together
        for log in folder.rglob("downloads.jsonl"):  # Each downloader wrote one or more of these
            for line in log.read_text(encoding="utf-8").splitlines():  # One line for each file
                facts = json.loads(line)  # The facts of one download
                # The path as seen from "data/raw".
                path = (log.parent / facts["path"]).relative_to(raw).as_posix()
                # A later line belongs to a newer download of the same file.
                records[path] = SourceFile(
                    url=facts["url"],
                    path=path,
                    sha256=facts["sha256"],
                    retrieved_at=facts["retrieved_at"],
                )
    return records  # One record for each path


def _report(source: str, documents: list[Document], counts: Counter[str]) -> None:
    """Write the result into the log, and add the size of the source to the numbers."""
    # A sudden change of this number would show a problem.
    letters = sum(len(section.text) for document in documents for section in document.sections)
    sections = sum(len(document.sections) for document in documents)  # The parts that can be cited
    logger.info("%s: %s", source, ", ".join(f"{name} {n}" for name, n in counts.items() if n))
    logger.info(
        "%s: %d documents, %d sections, %.2f million characters",
        source,
        len(documents),
        sections,
        letters / 1e6,
    )
    # These documents exist in ARIP, but their text does not.
    incomplete = sum(not document.complete for document in documents)
    # Zero is the normal case and needs no message.
    if incomplete:
        logger.warning("%s: %d documents without their full text", source, incomplete)
    # A sudden change of these numbers between two loads would show a problem.
    counts["documents"] = len(documents)
    counts["sections"] = sections  # The parts that can be cited
    counts["characters"] = letters  # All words together
    counts["without full text"] = incomplete  # Such as scans, and the EASA directives


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the program from the terminal.

    Args:
        arguments: Only for tests. None means: read them from the terminal.

    Returns:
        0 after a success and 1 after a failure, as the terminal expects.
    """
    # Explains the program and checks what was typed.
    parser = argparse.ArgumentParser(description="Read the downloaded files and save them.")
    parser.add_argument("source", choices=["all", *SOURCES], help="what to load")
    options = parser.parse_args(arguments)  # A wrong name stops here with a clear message
    # "all" stands for every source.
    names = list(SOURCES) if options.source == "all" else [options.source]
    # The shared function writes the log and catches known errors.
    return run_safely(options.source, lambda: _load(names))


def _load(names: list[str]) -> bool:
    """Load the sources one after another. A problem in one does not stop the others."""
    good = True  # It becomes False after the first problem
    with Database(DATABASE) as database:  # The file is closed also after an error
        for name in names:
            started = datetime.now(UTC)  # Needed for the duration
            counts: Counter[str] = Counter()  # It stays empty if the source cannot be loaded
            # The other sources are independent, so they are still loaded.
            try:
                counts = load_source(name, RAW_FOLDER, database)
                # One damaged file already makes the load incomplete
                success = counts["failed files"] == 0
            except AripError as error:
                logger.error("%s: %s", name, error)
                success = False  # Nothing of this source was saved
            good = good and success  # One failure is enough for a warning at the end
            # A failed load is recorded as well, so that it can be found later.
            record_run(
                EXPERIMENT,
                name,
                started=started,
                settings={"source": name},
                results=counts,
                success=success,
            )
    return good  # True if every source was read without a failure


# True only when this file is started directly, not when another file imports it.
if __name__ == "__main__":
    sys.exit(main())
