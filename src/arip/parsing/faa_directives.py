"""Read the Airworthiness Directives (ADs) of the FAA from the Federal Register files."""

import html
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from arip.core.documents import Document, Section, SectionKind
from arip.core.exceptions import ParsingError
from arip.parsing.blocks import Block, build_sections, picture
from arip.parsing.compare import compare_text
from arip.parsing.labels import find_printed
from arip.parsing.pdf import read_pages

# Messages of this file appear in the log under "arip.parsing.faa_directives".
logger = logging.getLogger(__name__)

# "2015-01-02", "98-09-04" or "2010-05-13 R1". Some files use a longer dash.
AD_NUMBER = r"(?:(?:19|20)\d\d|\d\d)[-–]\d\d[-–]\d\d(?!\d)(?: ?R\d+)?"
# "Amendment 39-18066" or "Amendment No. 39-18066".
AMENDMENT = re.compile(r"Amendment\s+(?:No\.\s+)?39[-–]\s?\d+", re.IGNORECASE)
# The rule starts with "2015-01-02 Airbus: Amendment 39-18066; Docket No. FAA-2014-0575".
RULE_LINE = re.compile(rf"{AMENDMENT.pattern}[.;,]*\s*Docket", re.IGNORECASE)
# The number at the start of a rule.
RULE_NUMBER = re.compile(rf"^\W*(?:AD\s+)?({AD_NUMBER})", re.IGNORECASE)
# "2. Section 39.13 is amended by adding" or "The FAA amends § 39.13 by adding".
AMENDS = re.compile(r"39\.13\b.{0,40}\b(?:amended|by)\b|amends?\b.{0,20}39\.13", re.IGNORECASE)
# The order to remove an older directive.
REMOVES = re.compile(r"39\.13 is amended by[^.]{0,80}remov", re.IGNORECASE)
# The head of the document has "Amendment 39-10483; AD 98-09-04]".
HEAD_NUMBER = re.compile(rf"\bAD\s+({AD_NUMBER})\s*\]")
# "This AD replaces AD 2012-14-06" or "supersedes AD 98-09-04, Amendment 39-10483".
REPLACES = re.compile(
    r"(?<!not )\b(?:supersed(?:es?|ing)|replac(?:es?|ing)|remov(?:es?|ing)|revis(?:es|ing))\s+"
    r"(?:the\s+existing\s+)?(?:airworthiness\s+directives?\s*)?(?:\(ADs?\)\s*)?(?:ADs?\s*)?"
    rf"({AD_NUMBER}(?:[^.;]{{0,80}}?\band\s+(?:AD\s*)?{AD_NUMBER})?)",
    re.IGNORECASE,
)
# In the old form, the applicability is one paragraph before the word "Compliance".
OLD_APPLICABILITY = re.compile(
    r"Applicability\s*[:.]\s*(.+?)(?=\n(?:Note\b|Compliance\b|NOTE\b)|\Z)", re.DOTALL
)

# Sometimes the heading "(c) Applicability" is written as an ordinary paragraph.
IS_APPLICABILITY = re.compile(r"\([a-z]\)\s*Applicability\b")

# These tags stand inside a line. All others start a new paragraph.
INLINE = {"E", "SU", "FR", "AC", "FTREF", "PRTPAGE", "LI", "URL", "I"}
# These parts are not a part of the rule, although they stand after it.
AFTER_RULE = {"SIG", "FRDOC", "BILCOD", "FTNT", "EDNOTE"}
PICTURES = {"GPH", "MATH"}  # Their content is only the name of a picture

# About 2003 to 2005: "Applicability: (c) This AD applies to". The label stands second.
NAMED = re.compile(r"^(?:Applicability|Compliance|Unsafe Condition):\s*(?=\([a-z]\))")

LINE = re.compile(r"(?m)^\s*[-=_]{5,}\s*$")  # A line that only divides two parts
PAGE_MARK = re.compile(r"\[\[Page [^\]]*\]\]")  # "[[Page 20300]]" is not a part of the text
MAX_HEADING = 120  # A longer line without a full stop is a normal paragraph


def parse_faa_directive(path: Path, facts: Mapping[str, Any]) -> Document:
    """Read one document of the Federal Register about an AD.

    Args:
        path: The XML, text or PDF file.
        facts: Its entry in the yearly list, for example title and effective date.

    Returns:
        The document. Its rule has the kind "text" and the explanation "preamble".

    Raises:
        ParsingError: If the file cannot be read or has no text.
    """
    # The Federal Register gives another form for each time.
    if path.suffix == ".pdf":
        sections, problems = _read_pdf(path)
    else:
        raw = path.read_text(encoding="utf-8")  # The file as it was received
        # Files before the year 2000 are plain text.
        blocks = _read_xml(raw, path) if path.suffix == ".xml" else _read_plain(raw)
        sections, problems = build_sections(_mark_rule(blocks))  # Only the rule gets labels
        # The original is read a second time without any knowledge of its parts.
        problems += compare_text(_visible_text(raw, path), [part.text for part in sections])

    # A file without a single word cannot be a directive.
    if not sections:
        raise ParsingError(f"No text in {path.name}")
    whole = "\n".join(section.text for section in sections)  # The rule and its explanation
    # The rule alone.
    rule = "\n".join(section.text for section in sections if section.kind == "text")

    # The number stands in the head and at the start of the rule.
    start, head = RULE_NUMBER.search(rule), HEAD_NUMBER.search(whole)
    in_rule = _tidy(start[1]) if start else ""  # Empty if the rule has no number
    number = _tidy(head[1]) if head else in_rule  # The head has fewer typing mistakes
    # Some files have a typing mistake in one of the two. A person must check it.
    if head and start and number != in_rule:
        problems.append(f"Two AD numbers: {number} in the head, {in_rule} in the rule")
    # The number of the Federal Register, not of the directive.
    document_number = str(facts["document_number"])
    title = " ".join(str(facts.get("title") or "").split())  # The title in one line
    # A correction changes an earlier document, for example "Final rule; correction."
    action = str(facts.get("action") or "").lower()
    # The numbers of old corrections start with "C" or "R".
    is_correction = document_number[:1] in "CR" or "correct" in action or "confirm" in action
    # The rule removes an older directive, but its number was not understood.
    replaces = _replaced(sections, number)
    # The user must learn that an older directive no longer applies.
    if not replaces and REMOVES.search(whole):
        problems.append("An older directive is removed, but its number was not found")
    # Without the rule, a reader sees only an explanation.
    if not rule and not is_correction:
        problems.append("The part with the rule was not found")
    if not number:  # Without its number, the directive is hard to cite
        problems.append("No AD number was found")

    return Document(
        key=document_number,
        authority="FAA",
        type="AD correction" if is_correction else "AD",
        identifier=f"AD {number}" if number else f"FR Doc. {document_number}",
        title=title,
        legal_status="binding",
        revision=str(facts.get("citation") or ""),  # For example "80 FR 1234"
        issue_date=_day(facts.get("publication_date")),
        start_date=_day(facts.get("effective_on")),  # Empty if the list does not give it
        applicability=_applicability(sections),
        details=_details(facts, whole),
        replaces=replaces,
        problems=problems,
        sections=sections,
    )


def _read_xml(raw: str, path: Path) -> list[Block]:
    """Read an XML file of the year 2000 or later."""
    # A damaged file must not give a part of a directive.
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        # The caller reports the file.
        raise ParsingError(f"{path.name} is not a complete XML file: {error}") from error
    blocks: list[Block] = []  # The result

    # This helper calls itself for each deeper level.
    def walk(element: ET.Element, kind: SectionKind) -> None:
        """Read one element and everything inside it in the original order."""
        # Everything inside a signature or a footnote is a note.
        kind = "note" if element.tag in AFTER_RULE else kind
        # A table is kept together, row by row.
        if element.tag == "GPOTABLE":
            blocks.append(Block(_table(element), kind))
            return  # The rows were read already
        # Of a picture, only the name is known.
        if element.tag in PICTURES:
            blocks.append(Block(picture(" ".join("".join(element.itertext()).split())), kind))
            return  # A picture has no paragraphs
        # Words of a line are collected until a new paragraph starts.
        words = [element.text or ""]
        for child in element:  # In the order of the file
            if child.tag in INLINE:  # This element is a part of the line
                words.append("".join(child.itertext()))
            else:
                save(element.tag, "".join(words), kind)
                walk(child, kind)
                words = []  # Start a new line
            words.append(child.tail or "")
        save(element.tag, "".join(words), kind)

    # Each paragraph is saved with the kind of its element.
    def save(tag: str, words: str, kind: SectionKind) -> None:
        """Add one paragraph or heading."""
        text = " ".join(words.split())  # In one line
        # Many elements have only spaces between their children.
        if text:
            blocks.append(Block(text, kind, heading=text if tag == "HD" else None))

    walk(root, "preamble")  # "_mark_rule" finds the rule later
    return blocks


def _table(table: ET.Element) -> str:
    """Write the title, the headings and each row of a table in one line each."""
    lines: list[str] = []  # One line for each row
    for part in table:
        # "BOXHD" has the headings of the columns, and "ROW" has the cells.
        if part.tag in ("BOXHD", "ROW"):
            cells = (" ".join("".join(cell.itertext()).split()) for cell in part)
            lines.append(" | ".join(cells))
        else:  # The title or a note below the table
            lines.append(" ".join("".join(part.itertext()).split()))
    return "\n".join(line for line in lines if line)  # Without empty lines


def _read_plain(raw: str) -> list[Block]:
    """Read a text file of the years 1994 to 2000."""
    # Without page numbers and lines that only divide.
    text = PAGE_MARK.sub("", LINE.sub("", _inside_pre(raw)))
    # The rule can follow this sentence directly in the next line, without a free line.
    text = re.sub(r"(?i)(airworthiness\s+directive(?:\s+\(AD\))?:)[ \t]*\n", r"\1\n\n", text)
    blocks: list[Block] = []  # The result
    # A paragraph starts after an empty line or with a line that is moved to the right.
    for piece in re.split(r"\n[ \t]*\n+|\n(?= {2,}\S)", text):
        # A word that is divided at the end of a line has no space after its hyphen.
        words = " ".join(re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "-", piece).split())
        if not words:
            continue  # Several empty lines
        # A heading is short, starts at the left side and has no full stop at its end.
        is_heading = (
            not piece.lstrip("\n").startswith(" ")
            and len(words) <= MAX_HEADING
            and words[-1] not in ".;:,"
            and words[0].isupper()
        )
        blocks.append(Block(words, "preamble", heading=words if is_heading else None))
    return blocks  # The rule is marked later


def _read_pdf(path: Path) -> tuple[list[Section], list[str]]:
    """Read one of the few documents that exist only as a PDF file."""
    pages, problems = read_pages(path)  # One section for each page
    # The start of the rule was not looked for, so a person must check these files.
    problems.append("Read from a PDF file: the paragraphs have no labels")
    return pages, problems  # The caller adds the details


def _mark_rule(blocks: list[Block]) -> list[Block]:
    """Find the rule in the document and give its paragraphs their labels.

    Everything before the rule only explains it. This difference is important, because
    only the rule itself is binding.
    """
    # All places that look like the start of a rule.
    starts = [place for place in range(len(blocks)) if _is_rule_start(blocks, place)]
    if not starts:
        return blocks  # The caller reports the missing rule
    # The rule follows the sentence "The FAA amends § 39.13 by adding ...". The explanation
    # before it and the rule itself can both quote other directives.
    order = max((n for n, block in enumerate(blocks) if AMENDS.search(block.text)), default=0)
    # The first one after the order to amend the rules.
    start = next((place for place in starts if place >= order), starts[-1])
    # In some files the number is a paragraph of its own above this line.
    if start and not RULE_NUMBER.match(blocks[start].text):
        start -= bool(RULE_NUMBER.match(blocks[start - 1].text))

    result = blocks[:start]  # The explanation stays as it is
    ended = False  # It becomes True at the signature
    for block in blocks[start:]:
        # "Issued in Renton, Washington, on ..." is the signature.
        ended = ended or block.text.startswith("Issued in ")
        if ended or block.kind == "note":  # Signatures and footnotes are not a part of the rule
            result.append(Block(block.text, "note"))
            continue
        # A heading such as "(c) Applicability" has a label as well.
        printed = find_printed(NAMED.sub("", block.text))
        # "Note 1:" explains the paragraph above it. It is not a heading for the next ones.
        heading = None if block.text.startswith("Note") else block.heading
        if heading is not None and printed:  # A heading with a label, such as "(c) Applicability"
            # Only the words of the heading.
            heading = re.sub(r"^\s*(?:\([^)]*\)\s*)+", "", heading) or heading
        result.append(Block(block.text, "text", heading=heading, printed=printed))
    return result  # The same number of blocks as before


def _is_rule_start(blocks: list[Block], place: int) -> bool:
    """Tell whether the rule starts here, with its number, manufacturer and amendment."""
    text = blocks[place].text  # The first paragraph of this place
    # The usual line. The number can be missing or have a typing mistake.
    if RULE_LINE.search(text):
        return True
    # The line can be divided, so the next two paragraphs are read as well. One directive
    # has only a docket number and no amendment.
    near = " ".join(block.text for block in blocks[place : place + 3])[:600]
    # A number alone could be a quotation of another directive.
    return bool(RULE_NUMBER.match(text) and re.search(r"Amendment\s+39|Docket", near))


def _visible_text(raw: str, path: Path) -> str:
    """Remove the tags of a file with search patterns only."""
    # The old files have the text between "<pre>" and "</pre>".
    if path.suffix != ".xml":
        return PAGE_MARK.sub("", LINE.sub("", _inside_pre(raw)))
    # The parser shows only the name of a picture, so the name is left out here.
    raw = re.sub(r"<(GPH|MATH)\b.*?</\1>", "", raw, flags=re.DOTALL)
    return html.unescape(re.sub(r"<[^>]*>", "", raw))  # Remove all other tags


def _inside_pre(raw: str) -> str:
    """Return the text of an old file without its links."""
    # The text without the frame of the web page.
    found = re.search(r"<pre>(.*)</pre>", raw, re.DOTALL)
    # Some files have no such tag. Then the whole file is the text.
    return html.unescape(
        re.sub(r"</?(?:a|html|head|body|title|pre)\b[^>]*>", "", found[1] if found else raw)
    )


def _applicability(sections: list[Section]) -> str:
    """Return the words that say which aircraft or engines are affected."""
    # The explanation can name other aircraft.
    rule = [section for section in sections if section.kind == "text"]
    # The newer form has a heading "(c) Applicability".
    new = [
        part.text
        for part in rule
        if part.title.lower().startswith("applicability") or IS_APPLICABILITY.match(part.text)
    ]
    if new:  # The newer form was found
        return "\n".join(new)  # With all its paragraphs
    # The older form has a paragraph "Applicability: Model ...".
    old = OLD_APPLICABILITY.search("\n".join(part.text for part in rule))
    return " ".join(old[1].split()) if old else ""  # Empty if the rule does not say it


def _replaced(sections: list[Section], own_number: str) -> list[str]:
    """Return the directives that this one replaces, for example ["AD 2012-14-06"].

    Old rules sometimes give only "Amendment 39-9117" of the replaced directive.
    """
    numbers: list[str] = []  # The numbers in the rule
    amendments: list[str] = []  # Many old rules name only the amendment of the old one
    is_list = False  # True after "This AD replaces the ADs identified in ..."
    for part in sections:
        # Only the rule counts, and the sentence that puts it into the regulations.
        if part.kind != "text" and not AMENDS.search(part.text):
            continue
        # "This AD replaces AD 2012-14-06" can stand anywhere in the rule.
        for match in REPLACES.finditer(part.text):
            numbers += re.findall(AD_NUMBER, match[1])
        # Several directives are listed below the heading "(b) Affected ADs".
        if part.title.lower().startswith("affected ad"):
            is_list = is_list or bool(re.search(r"replaces|supersedes", part.text))
            # A directive that is only "affected" stays in force.
            if is_list and not re.search(r"\baffects\b|not (?:replace|supersede)", part.text):
                numbers += re.findall(AD_NUMBER, part.text)
        # "Removing AD 2013-10-52 ...; and AD 2012-01-05 ...; and b. Adding the new AD".
        elif part.kind != "text":
            order = re.split(r"\badding\b", AMENDS.split(part.text)[-1], flags=re.IGNORECASE)[0]
            numbers += re.findall(AD_NUMBER, order)
            amendments += re.findall(r"\b39[-–](\d{3,5})\b", order)
    # "dict" removes repeated numbers and keeps the order.
    tidy = dict.fromkeys(_tidy(number) for number in numbers)
    # The rule names itself as well.
    found = [f"AD {number}" for number in tidy if number != own_number]
    # An amendment number is used only if no AD number was found.
    return found or [f"Amendment 39-{number}" for number in dict.fromkeys(amendments)]


def _details(facts: Mapping[str, Any], whole: str) -> dict[str, str]:
    """Collect facts that help to find and to cite the directive."""
    amendment = AMENDMENT.search(whole)  # For example "Amendment 39-18066"
    # Facts of the Federal Register.
    details = {
        "link": str(facts.get("html_url") or ""),
        "docket": ", ".join(facts.get("docket_ids") or []),
        "amendment": " ".join(amendment[0].split()) if amendment else "",
        "dates": " ".join(str(facts.get("dates") or "").split()),
        "summary": " ".join(str(facts.get("abstract") or "").split()),
    }
    return {name: value for name, value in details.items() if value}  # Without empty facts


def _day(value: object) -> date | None:
    """Turn "2015-02-24" into a date. A missing date stays empty."""
    # The list uses this form for all dates.
    return date.fromisoformat(str(value)) if value else None


def _tidy(number: str) -> str:
    """Write each AD number in the same way, for example "2010-05-13R1"."""
    # The same form is needed to connect two directives.
    return number.replace(" ", "").replace("–", "-").upper()
