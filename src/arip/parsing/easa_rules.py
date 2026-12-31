"""Read the Easy Access Rules of EASA from their Word file in XML form.

The file has a list of all topics with their legal details. Each topic points to one
block of text. A topic is one rule (IR), one AMC, one GM or one specification (CS).
"""

import html
import io
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

from arip.core.documents import Document, LegalStatus, Section
from arip.core.exceptions import ParsingError
from arip.parsing.blocks import Block, build_sections, picture
from arip.parsing.compare import compare_text, visible

# Messages of this file appear in the log under "arip.parsing.easa_rules".
logger = logging.getLogger(__name__)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"  # The tags of Word
MAX_SIZE = 300_000_000  # The largest file has 65 MB. More would be a damaged ZIP file

# The words of the source, the short type, and what it means for an airline.
TYPES: tuple[tuple[str, str, LegalStatus], ...] = (
    ("IR (Implementing rule)", "IR", "binding"),
    ("AMC to IR", "AMC", "means_of_compliance"),
    ("Acceptable means of compliance", "AMC", "means_of_compliance"),
    ("GM to", "GM", "guidance"),
    ("Guidance material", "GM", "guidance"),
    # These flight time specifications are followed through the rules that name them.
    ("CS (Certification specification)", "CS", "means_of_compliance"),
)

PICTURES = {f"{W}drawing", f"{W}pict", f"{W}object"}  # Three ways to insert a picture
LIST_STYLE = re.compile(r"ListLevel(\d)")  # The style of Word gives the depth of a label
# "(a)", "(1a)", "(a1)", "1.", "a)" or "2.4.1." at the start of a paragraph.
LABEL = re.compile(
    r"\s*(\((?:\d{1,3}[a-z]?|[a-z]{1,2}\d?|[A-Z]{1,2}|[ivx]{1,7})\)"
    r"|\d{1,2}(?:\.\d{1,2})+\.?|(?:\d{1,2}[a-z]?|[A-Za-z]|[ivx]{1,5})[.)])(?=[\s\t])"
)
# The identifier stands at the start of the title, for example "AMC1 ORO.GEN.200(a)(1)".
IDENTIFIER = re.compile(
    r"^((?:(?:AMC|GM|CS)\d*\s+)?(?:Appendix\s+\w+\s+to\s+)?(?:(?:AMC|GM)\d*\s+)?"
    r"(?:[A-Z]{1,4}\.)?(?:[A-Z]{1,4}|\d{1,3})\.[A-Z0-9][\w./-]*(?:[;,]?\([^)\s]{1,12}\))*|(?:(?:AMC|GM)\d*\s+)?M\.1(?:\([^)\s]{1,6}\))*)"
)
# Signs that Word takes from the font "Symbol". The code of each sign stands on the left.
SYMBOLS = {
    "F03E": ">",
    "F03C": "<",
    "F0B0": "°",
    "F0B1": "±",
    "F0A3": "≤",
    "F0B3": "≥",
    "F0D6": "√",
}
NO_DATE = {"", "n/a"}  # The source uses these values for "no date"


def parse_easa_rules(path: Path) -> list[Document]:
    """Read all topics of one book.

    Args:
        path: The ZIP file with the XML file inside.

    Returns:
        One document for each topic, in the order of the book.

    Raises:
        ParsingError: If the file is damaged or a topic has no text.
    """
    raw = _unzip(path)  # The XML file as it was published
    # Without a complete file, some rules would be missing.
    try:
        root = ET.parse(io.BytesIO(raw)).getroot()
    except ET.ParseError as error:
        # The caller reports the file.
        raise ParsingError(f"{path.name} is not a complete XML file: {error}") from error

    # Each block of text has a number. A topic names the number of its block.
    blocks: dict[str, ET.Element] = {}
    for block in root.iter(f"{W}sdt"):  # Word calls such a block "sdt"
        mark = block.find(f"{W}sdtPr/{W}id")  # The number of the block
        # A block without a number belongs to another block.
        if mark is not None:
            blocks[mark.get(f"{W}val", "")] = block
    # The list of all topics.
    topics = [element for element in root.iter() if element.tag.rpartition("}")[2] == "topic"]
    # A changed form of the file must not give an empty book.
    if not topics:
        raise ParsingError(f"No topics in {path.name}")

    # The name of the book without the date, so that it stays the same in the next edition.
    book = path.stem[max(path.stem.find("EAR"), 0) :]
    # The name of the file has the date of the edition, for example "_2026-03-27_".
    edition = re.search(r"\d{4}-\d\d-\d\d", path.name)
    # The footnotes stand in another part of the file.
    notes = {
        note.get(f"{W}id", ""): " ".join(_text(note).split()) for note in root.iter(f"{W}footnote")
    }
    documents: list[Document] = []  # The result
    for topic in topics:  # In the order of the book
        body = blocks.get(topic.get("sdt-id", ""))  # The block with the text of this topic
        # A topic without text would be a missing rule.
        if body is None:
            raise ParsingError(f"No text for the topic {topic.get('source-title')} in {path.name}")
        document = _read_topic(topic, body, edition[0] if edition else "", book)  # The rule itself
        # The footnotes of a topic are added at its end.
        document.sections += [
            Section(title="Footnote", text=notes[number], kind="note")
            for mark in body.iter(f"{W}footnoteReference")
            if notes.get(number := mark.get(f"{W}id", ""))
        ]
        # Some topics have only an empty block, for example a cover page.
        if document.sections:
            documents.append(document)

    _name_parts(documents)
    _check(raw, documents, _outside(root, topics, blocks))
    logger.info("%s: %d of %d topics have text", path.name, len(documents), len(topics))
    return documents  # Without empty topics


def _name_parts(documents: list[Document]) -> None:
    """Point from a rule that has only a title to the topics with its text.

    EASA gives each paragraph of a few long rules, such as 145.A.30, a topic of its own.
    """
    names = [document.identifier for document in documents]  # All rules of this book
    for document in documents:  # Look at each rule
        words = " ".join(section.text for section in document.sections)  # All words of the rule
        # Such a rule has nothing but its title.
        if document.type == "IR" and words == document.title:
            parts = [name for name in names if name.startswith(f"{document.identifier}(")]
            # Without any part, the text would really be missing.
            if parts:
                document.details["parts"] = ", ".join(parts)
            else:
                document.problems.append("The topic has only a title")


def _unzip(path: Path) -> bytes:
    """Return the only file inside the ZIP file."""
    # A damaged ZIP file, or one with other content, cannot be used.
    try:
        with zipfile.ZipFile(path) as archive:
            # The book is one XML file.
            names = [item for item in archive.infolist() if item.filename.endswith(".xml")]
            # A very large size inside a small file would fill the memory.
            if len(names) != 1 or names[0].file_size > MAX_SIZE:
                raise ParsingError(f"{path.name} does not have one XML file of a normal size")
            return archive.read(names[0])  # The size was checked above
    except zipfile.BadZipFile as error:
        # The caller reports the file.
        raise ParsingError(f"{path.name} is not a complete ZIP file") from error


def _read_topic(topic: ET.Element, body: ET.Element, edition: str, book: str) -> Document:
    """Read the details and the text of one topic."""
    title = " ".join(topic.get("source-title", "").split())  # The title without needless spaces
    kinds = topic.get("TypeOfContent", "")  # For example "IR (Implementing rule);"
    # Tables of contents and notes of the editor have no legal meaning.
    kind, status = next(
        ((short, status) for words, short, status in TYPES if kinds.startswith(words)),
        ("EASA information", "information"),
    )
    blocks = _read_blocks(body, title)  # The paragraphs and tables
    sections, problems = build_sections(blocks)  # The parts that can be cited

    # Facts of EASA that help to filter and to cite.
    details = {
        "book": book,
        "source_id": topic.get("ERulesId", ""),
        "part": topic.get("RegulatorySubject", "").strip("; "),
        "regulation": topic.get("RegulatorySource", ""),
        "aircraft": topic.get("AircraftCategory", "").strip("; "),
        "parent_rule": topic.get("ParentIR", "").strip("; "),
        "content": kinds.strip("; "),
        "pictures": str(sum(part.tag in PICTURES for part in body.iter()) or ""),
    }
    # The source gives no type for a few topics. A real rule could be among them.
    found = IDENTIFIER.match(title)
    if kind == "EASA information" and found:
        # "AMC1 ..." and "GM1 ..." say themselves what they are. A plain rule number does not.
        own = {"AMC": TYPES[1], "GM": TYPES[3]}.get(re.split(r"[\d ]", title)[0])
        # A plain rule number stays "unknown" until a person has checked it.
        kind, status = own[1:] if own else ("EASA information", "unknown")
        problems.append(
            f"The source gives no type. Used from the title: {own[1] if own else 'none'}"
        )

    # The first day on which the rule applies.
    start, note = _day(topic.get("ApplicabilityDate", ""))
    problems += [f"Start date not understood: {note}"] if note else []
    force, _ = _day(topic.get("EntryIntoForceDate", ""))  # The day on which the law itself started
    # Both dates can differ. The start date decides if a rule can be used.
    if force:
        details["entry_into_force"] = force.isoformat()

    # The common form of all sources.
    return Document(
        key=f"{book} {topic.get('ERulesId') or title}",
        authority="EASA",
        type=kind,
        identifier=found[1] if found else title or "Without a title",
        title=title,
        legal_status=status,
        revision=edition,
        start_date=start,
        details={name: " ".join(value.split()) for name, value in details.items() if value},
        problems=problems,
        sections=sections,
    )


def _read_blocks(body: ET.Element, title: str) -> list[Block]:
    """Turn the paragraphs and tables of one block into the common form."""
    blocks: list[Block] = []  # The result
    parents: list[str] = []  # The open labels, one for each depth

    # Word can put paragraphs into further blocks, so all levels are visited.
    def walk(element: ET.Element) -> None:
        """Read one level in the order of the file."""
        for child in element:  # In the order of the file
            if child.tag == f"{W}p":  # An ordinary paragraph
                add(child)
            elif child.tag == f"{W}tbl":  # A table is kept together
                blocks.append(Block(_table(child)))
            else:
                walk(child)

    # Each paragraph gets its label from its words and its depth from its style.
    def add(paragraph: ET.Element) -> None:
        """Read one paragraph."""
        text = _text(paragraph)  # The words with their tabs
        style = _style(paragraph)  # The style shows headings and lists
        words = " ".join(text.split())  # In one line
        if not words:
            return  # An empty line
        depth = LIST_STYLE.match(style)
        label = LABEL.match(text)  # The printed label, if there is one
        # The first line is the title itself. It has no label.
        if style.startswith("Heading") or not blocks:
            parents.clear()
            blocks.append(Block(words, heading=title if not blocks else words))
        elif depth and label:  # A label with a certain depth
            blocks.append(Block(words, printed=[_full_label(label[1], int(depth[1]), parents)]))
        # A label in another style has no certain depth.
        elif label and not style.startswith("TOC"):
            blocks.append(Block(words, printed=[f"=?{label[1]}"]))
        else:
            blocks.append(Block(words))

    walk(body)
    return blocks  # The caller builds the sections


def _full_label(label: str, depth: int, parents: list[str]) -> str:
    """Add the labels of the higher levels. "=" tells the reader that it is complete."""
    del parents[depth:]  # Labels of the same and deeper levels are closed
    known = len(parents) == depth  # False if a higher level has no label
    # An empty place keeps the depth of the labels below it.
    parents.extend([""] * (depth - len(parents)))
    # "2.4.1" already contains its parents.
    if re.match(r"\d+\.\d", label):
        parents.append(label)
        return f"={label.rstrip('.')}"  # It is complete without its parents
    path = "".join([*parents, label])  # For example "(a)(1)"
    parents.append(label)
    # A list can start at a deeper level only for its look. Then the path is not certain.
    return f"={path}" if known and "" not in parents else f"=?{label}"


def _style(paragraph: ET.Element) -> str:
    """Return the name of the Word style, for example "ListLevel1"."""
    style = paragraph.find(f"{W}pPr/{W}pStyle")  # Many paragraphs have no style
    # An empty name means ordinary text.
    return style.get(f"{W}val", "") if style is not None else ""


def _text(element: ET.Element) -> str:
    """Collect the visible words of an element."""
    parts: list[str] = []  # The words in their order
    for part in element.iter():
        if part.tag == f"{W}t":  # Ordinary words
            parts.append(part.text or "")
        elif part.tag in (f"{W}tab", f"{W}br", f"{W}cr"):  # A gap between two words
            parts.append("\t")
        elif part.tag == f"{W}noBreakHyphen":  # A hyphen that never ends a line
            parts.append("-")
        elif part.tag == f"{W}sym":  # A sign such as "±" changes the meaning of a number
            code = part.get(f"{W}char", "").upper()
            parts.append(SYMBOLS.get(code, picture(f"sign {code}")))
        elif part.tag in PICTURES:  # The content cannot be read
            parts.append(" [Picture: in the original file] ")
    return "".join(parts)  # The caller removes needless spaces


def _table(table: ET.Element) -> str:
    """Write each row in one line, with " | " between the columns."""
    lines = []  # One line for each row
    for row in _inside(table, "tr"):
        # The words of a table inside a cell are kept in this cell.
        cells = (" ".join(_text(cell).split()) for cell in _inside(row, "tc"))
        lines.append(" | ".join(cells))
    # A row without any word has no meaning.
    return "\n".join(line for line in lines if line.strip(" |"))


def _inside(element: ET.Element, name: str) -> Iterator[ET.Element]:
    """Find the rows of a table, or the cells of a row, but not those of an inner table."""
    for child in element:  # In the order of the file
        if child.tag == f"{W}{name}":  # A row or a cell of this table
            yield child
        # Word can put a row or a cell into a further block.
        elif child.tag != f"{W}tbl":
            yield from _inside(child, name)


def _day(value: str) -> tuple[date | None, str]:
    """Turn "28 October, 2012" into a date, and return the words if this fails."""
    words = " ".join(value.replace(",", " ").split())  # The comma is not always there
    # A missing date is normal for notes and covers.
    if words.lower() in NO_DATE:
        return None, ""
    # Several dates or a sentence must be read by a person.
    try:
        return datetime.strptime(words, "%d %B %Y").date(), ""
    except ValueError:
        return None, value  # The caller reports these words


def _outside(root: ET.Element, topics: list[ET.Element], blocks: dict[str, ET.Element]) -> str:
    """Return the text that belongs to no topic, such as "SUBPART GEN"."""
    # All paragraphs that belong to a topic.
    inside = {
        id(paragraph)
        for topic in topics
        for paragraph in blocks[topic.get("sdt-id", "")].iter(f"{W}p")
    }
    body = root.find(f".//{W}body")  # The part of the file with the text
    # The caller has already found topics, so the file has a body.
    paragraphs = body.iter(f"{W}p") if body is not None else iter(())
    # All other paragraphs.
    return visible(" ".join(_text(item) for item in paragraphs if id(item) not in inside))


def _check(raw: bytes, documents: list[Document], outside: str) -> None:
    """Compare the book with a second reading that uses only search patterns."""
    text = raw.decode("utf-8")  # The file as one text
    # Without the footnotes and the styles.
    body = text[text.index("<w:body") : text.rindex("</w:body>")]
    # Words, hyphens and special signs in the order of the file.
    pieces = re.findall(
        r'<w:t(?: [^>]*)?>([^<]*)</w:t>|(<w:noBreakHyphen ?/>)|<w:sym [^>]*w:char="(\w+)"', body
    )
    # The same signs as the parser uses, so that only real differences are found.
    original = html.unescape(
        "".join(
            words + ("-" if hyphen else SYMBOLS.get(sign, "")) for words, hyphen, sign in pieces
        )
    )
    # The topics follow each other in the file, so one walk is enough.
    parts = [
        section.text
        for document in documents
        for section in document.sections
        if section.kind != "note"  # The footnotes are not a part of this text
    ]
    # The headings between the topics, such as "SUBPART GEN", are the only allowed difference.
    for problem in compare_text(original, parts):
        if not (problem.startswith("Missing") and problem.partition(": ")[2] in outside):
            documents[0].problems.append(problem)
