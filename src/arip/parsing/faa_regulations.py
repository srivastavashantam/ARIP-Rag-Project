"""Read Title 14 of the Code of Federal Regulations (CFR) from the eCFR file."""

import html
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

from arip.core.documents import Document, SectionKind, Status
from arip.core.exceptions import ParsingError
from arip.parsing.blocks import Block, build_sections, clean_lines, picture
from arip.parsing.compare import compare_text
from arip.parsing.labels import find_printed

# Messages of this file appear in the log under "arip.parsing.faa_regulations".
logger = logging.getLogger(__name__)

# The levels of the file, from the chapter down to the section and the appendix.
LEVELS = {
    "DIV3": "chapter",
    "DIV4": "subchapter",
    "DIV5": "part",
    "DIV6": "subpart",
    "DIV7": "subject_group",
}
SECTION, APPENDIX = "DIV8", "DIV9"  # Each of these is one document

# These tags hold no rule text. Everything else is read as text of the rule.
KINDS: dict[str, SectionKind] = {
    "CITA": "history",  # The amendments, for example "[Doc. No. 18334, 54 FR 34304, ...]"
    "SOURCE": "history",  # Where a part was published first
    "AUTH": "note",  # The law that allows the part
    "SECAUTH": "note",  # The law that allows the section
    "APPRO": "note",  # The approval of a form by another office
    "EDNOTE": "note",  # A note of the editor
    "EFFDNOT": "note",  # A note about a date
    "XREF": "note",  # "Link to an amendment published at 91 FR 72405, Nov. 10, 2026."
    "CROSSREF": "note",
}
HEADINGS = {"HD1", "HD2", "HD3", "HD5", "TCAP"}  # Headings inside a section
CONTAINERS = {"EXTRACT", "NOTE", "FTNT", "EXAMPLE", "EDNOTE", "EFFDNOT", "CROSSREF"}

ITALIC = "\ue000"  # Marks words in italics. This sign never appears in a real text
# "§ 91.213", "§§ 13.21-13.29", "Section 01" or "13.83-13.87"
NUMBER = re.compile(r"^(?:§§?|Sec\.?)?\s*(\d[\w.]*(?:\s*[-–]\s*\d[\w.]*)?)$")


def parse_faa_regulations(path: Path, chapter: str = "I") -> list[Document]:
    """Read every section and appendix of one chapter.

    Each section is one document, because each section changes on its own date. Each
    part is a document as well. It holds the headings, the legal basis and the notes.

    Args:
        path: The XML file of Title 14.
        chapter: The chapter. "I" is the Federal Aviation Administration.

    Returns:
        All documents of the chapter, in the order of the file.

    Raises:
        ParsingError: If the file is damaged or the chapter has no sections.
    """
    raw = path.read_text(encoding="utf-8")  # The file as it was received
    # A damaged file must not give a part of the rules.
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        # The caller reports the file.
        raise ParsingError(f"{path.name} is not a complete XML file: {error}") from error

    # The name has the date of the edition, for example "ECFR-title14-2026-12-14-2221.xml".
    edition = re.search(r"\d{4}-\d\d-\d\d", path.name)
    if not edition:  # Without the date, nobody knows which edition was read
        raise ParsingError(f"No date in the name {path.name}")

    # The same chapter appears once in each volume of the title.
    documents = [
        document
        for element in root.iter("DIV3")
        if element.get("N") == chapter
        for document in _read_chapter(element, edition[0])
    ]
    # An empty result is a changed file, not an empty law.
    if not any(document.type == "regulation" for document in documents):
        raise ParsingError(f"No section of chapter {chapter} in {path.name}")

    # Two documents with one key would replace each other in the storage.
    _make_unique(documents)
    _check(raw, documents)
    logger.info("%s: %d documents in chapter %s", path.name, len(documents), chapter)
    return documents  # In the order of the file


def _read_chapter(chapter: ET.Element, edition: str) -> Iterator[Document]:
    """Give one document for each part, section and appendix."""
    # Parts can stand directly in the chapter or inside a subchapter.
    above = {"chapter": _heading(chapter)}
    for element in chapter:
        if element.tag == "DIV4":  # A subchapter
            inside = above | {"subchapter": _heading(element)}
            for part in element.iter("DIV5"):  # All parts of this subchapter
                yield from _read_part(part, inside, edition)
        elif element.tag == "DIV5":  # A part without a subchapter
            yield from _read_part(element, above, edition)


def _read_part(part: ET.Element, above: dict[str, str], edition: str) -> Iterator[Document]:
    """Give the document of the part, and then everything inside it."""
    number = part.get("N", "")  # For example "91"
    facts = above | {"part": _heading(part)}  # The names of the levels above
    blocks: list[Block] = []  # Headings, legal basis and notes of the part
    inside: list[Document] = []

    # This helper calls itself for each deeper level, such as a subpart.
    def walk(element: ET.Element, place: dict[str, str]) -> None:
        """Read one level and everything below it."""
        for child in element:  # In the order of the file
            if child.tag in (SECTION, APPENDIX):  # One document of its own
                inside.append(_read_document(child, number, place, edition))
            elif child.tag in LEVELS:  # A subpart or a group of sections
                walk(child, place | {LEVELS[child.tag]: _heading(child)})
            elif child.tag == "HEAD":  # The heading of this level
                text = clean_lines(_text(child))
                blocks.append(Block(text, "note", heading=text))
            else:
                blocks.extend(_read_blocks(child, "note"))

    walk(part, facts)
    sections, _ = build_sections(blocks)  # These texts have no labels
    yield Document(
        key=f"14 CFR Part {number}",
        authority="FAA",
        type="regulation_part",
        identifier=f"14 CFR Part {number}",
        title=facts["part"],
        legal_status="information",  # The rules themselves are in the sections
        status=_status(facts["part"]),
        revision=edition,
        details=facts | {"link": f"https://www.ecfr.gov/current/title-14/part-{number}"},
        sections=sections,
    )
    yield from inside


def _read_document(element: ET.Element, part: str, place: dict[str, str], edition: str) -> Document:
    """Read one section or one appendix."""
    heading = _heading(element)  # The number and the title
    # Without a heading there is no number, and the text could not be cited.
    if not heading:
        raise ParsingError(f"A document of part {part} has no heading")

    is_section = element.tag == SECTION  # Everything else is an appendix
    name = " ".join(element.get("N", "").split())  # The number without needless spaces
    number = NUMBER.match(name)  # None for old special rules
    link = f"https://www.ecfr.gov/current/title-14/part-{part}"  # The address of the whole part
    # An ordinary section, for example "§ 91.213".
    if is_section and number:
        plain = re.sub(r"\s", "", number[1])
        identifier = f"14 CFR {plain}"  # For example "14 CFR 91.213"
        # The title without the number.
        title = heading.replace(name, "", 1).strip(" .–—-") or heading
        # The address of this section.
        link = f"https://www.ecfr.gov/current/title-14/section-{plain}"
    # Appendices and old special rules have a name instead of a number.
    else:
        first = re.split(r"—|\[", heading)[0].strip()  # The name stands before the dash
        # Most names already say the part, for example "Appendix B to Part 43".
        identifier = (
            f"14 CFR {first}" if f"Part {part}" in first else f"14 CFR Part {part}, {first}"
        )
        title = heading  # The whole heading, because it has no number

    # The heading is a block of its own, so that the comparison finds every word.
    blocks = [Block(heading, heading=title)]
    for child in element:  # In the order of the file
        if child.tag != "HEAD":
            # Only appendices use labels such as "a." and "1.".
            blocks.extend(_read_blocks(child, "text", dots=not is_section))
    sections, problems = build_sections(blocks)  # The parts that can be cited

    # A picture can hold a formula or a table. ARIP must say that it cannot read it.
    pictures = sum(1 for _ in element.iter("img"))
    details = place | {"link": link}  # Facts that help to filter and to cite
    if pictures:  # Only if there is one
        details["pictures"] = str(pictures)
    # A published amendment that is not in force yet changes the answer for a later date.
    if future := [clean_lines(_text(note)) for note in element.iter("XREF")]:
        details["future_amendments"] = " ".join(future)

    return Document(
        key=identifier,
        authority="FAA",
        type="regulation" if is_section else "appendix",
        identifier=identifier,
        title=title,
        legal_status="binding",
        status=_status(heading),
        revision=edition,  # The file does not give the start date of each section
        details=details,
        problems=problems,
        sections=sections,
    )


def _read_blocks(element: ET.Element, kind: SectionKind, *, dots: bool = False) -> list[Block]:
    """Turn one element into paragraphs, headings and tables."""
    kind = KINDS.get(element.tag, kind)  # The tag decides, or else the element around it
    # A table is kept together, row by row.
    if element.find(".//TABLE") is not None or element.tag == "TABLE":
        return [Block(_table(element), kind)]
    # A container has paragraphs inside. Its labels are quotations, not labels of the rule.
    if element.tag in CONTAINERS and len(element):
        blocks = [Block(clean_lines(element.text or ""), kind)]
        for child in element:  # Read everything inside
            inner = _read_blocks(child, kind)  # It can have further levels
            blocks.extend(Block(block.text, block.kind) for block in inner)
            blocks.append(Block(clean_lines(child.tail or ""), kind))
        return blocks  # In the order of the file

    marked = _text(element, italics=True)  # With a mark around words in italics
    text = clean_lines(marked.replace(ITALIC, ""))  # The words for the reader
    # A heading applies to the paragraphs below it.
    if element.tag in HEADINGS:
        return [Block(text, kind, heading=text)]
    # Only the text of the rule has labels.
    if kind != "text":
        return [Block(text, kind)]
    # A real "*" in the text must not look like italics.
    plain = " ".join(marked.replace("*", "•").replace(ITALIC, "*").split())
    # A paragraph "P" without a label can be a new definition or a closing sentence. The
    # file does not say to which label it belongs, so it gets none.
    printed = find_printed(plain, dots=dots)
    # The caller joins it with its section.
    return [Block(text, kind, printed=printed, detached=element.tag == "P" and not printed)]


def _text(element: ET.Element, *, italics: bool = False) -> str:
    """Collect the text of an element, with a mark for each picture."""
    # Pictures are often formulas, so their place is kept.
    if element.tag == "img":
        return f" {picture(element.get('src', ''))} "
    parts = [element.text or ""]  # The words before the first child
    for child in element:  # In the order of the file
        parts.append(_text(child, italics=italics))
        # Two lines of a cell must not become one word.
        if child.tag == "br":
            parts.append(" ")
        parts.append(child.tail or "")
    text = "".join(parts)  # In one text
    # The label reader needs to know that "(1)" in italics is another level than "(1)".
    return f"{ITALIC}{text}{ITALIC}" if italics and element.tag == "I" else text


def _table(element: ET.Element) -> str:
    """Write each row of a table in one line, with " | " between the columns."""
    lines: list[str] = []  # One line for each row

    # The table can have a title or a footnote next to it, so all parts are visited.
    def walk(part: ET.Element) -> None:
        """Read one part of the table in its original order."""
        if part.tag == "TR":  # One row
            cells = (" ".join(_text(cell).split()) for cell in part)  # The words of each column
            lines.append(" | ".join(cells))
            return  # A row has nothing else
        # A text without rows is written as an ordinary line.
        if part.find(".//TR") is None:
            lines.append(" ".join(_text(part).split()))
            return  # Nothing inside must be visited
        lines.append(" ".join((part.text or "").split()))
        for child in part:  # In the order of the file
            walk(child)
            lines.append(" ".join((child.tail or "").split()))

    walk(element)
    return "\n".join(line for line in lines if line)  # Without empty lines


def _heading(element: ET.Element) -> str:
    """Return the heading of a level in one line."""
    head = element.find("HEAD")  # The heading stands directly in the level
    # A level without a heading gives an empty text.
    return " ".join(_text(head).split()) if head is not None else ""


def _status(heading: str) -> Status:
    """A reserved number has no rule. It is kept free for later."""
    return "reserved" if "[Reserved]" in heading else "active"  # The source writes this word itself


def _make_unique(documents: list[Document]) -> None:
    """Give a number to a second document with the same name."""
    seen: dict[str, int] = {}  # How often each name was found
    for document in documents:  # In the order of the file
        seen[document.key] = seen.get(document.key, 0) + 1  # Count this one
        # The name in a citation stays the same, only the internal key changes.
        if seen[document.key] > 1:
            document.key = f"{document.key} #{seen[document.key]}"


def _check(raw: str, documents: list[Document]) -> None:
    """Compare each document with the file, which is read in a second way.

    This way uses only search patterns. A mistake of the first way is therefore found.
    """
    # The raw text of every section and appendix, in the order of the file.
    chapters = re.findall(r'<DIV3 N="I" .*?</DIV3>', raw, re.DOTALL)
    pattern = re.compile(r"<(DIV[89]) .*?</\1>", re.DOTALL)  # A whole section or appendix
    # The rules of all volumes.
    rules = [match[0] for chapter in chapters for match in pattern.finditer(chapter)]
    # The documents that must fit to them.
    single = [document for document in documents if document.type != "regulation_part"]
    # A different number means that a whole rule was lost.
    if len(rules) != len(single):
        raise ParsingError(f"{len(rules)} rules in the file, but {len(single)} were read")
    for rule, document in zip(rules, single, strict=True):  # One rule with its document
        parts = [section.text for section in document.sections]  # The text of the parser
        document.problems += compare_text(_plain(rule), parts)

    # What is left of each part must be in the document of the part.
    whole = [
        pattern.sub(" ", match[0])
        for chapter in chapters
        for match in re.finditer(r"<DIV5 .*?</DIV5>", chapter, re.DOTALL)
    ]
    # The documents of the parts.
    parts_only = [document for document in documents if document.type == "regulation_part"]
    # The same check for the number of parts.
    if len(whole) != len(parts_only):
        raise ParsingError(f"{len(whole)} parts in the file, but {len(parts_only)} were read")
    for text, document in zip(whole, parts_only, strict=True):  # One part with its document
        document.problems += compare_text(
            _plain(text), [section.text for section in document.sections]
        )


def _plain(raw: str) -> str:
    """Remove all tags from a piece of the file."""
    return html.unescape(re.sub(r"<[^>]*>", "", raw))  # "&amp;" becomes "&"
