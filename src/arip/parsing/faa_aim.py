"""Read the Aeronautical Information Manual (AIM) of the FAA from its web pages.

The labels "a.", "1." and "(a)" are not in the file. A web browser creates them from
the lists, so they are rebuilt here. Without them a citation would be incomplete.
"""

import html
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from arip.core.documents import Document, Section, SectionKind
from arip.core.exceptions import ParsingError
from arip.core.web_page import read_tree
from arip.parsing.blocks import picture
from arip.parsing.compare import compare_text

# Messages of this file appear in the log under "arip.parsing.faa_aim".
logger = logging.getLogger(__name__)

# The style of the label for each depth of the lists: a. then 1. then (a) then (1).
STYLES = ("a.", "1.", "(a)", "(1)", "[a]", "[1]")
LIST_CLASS = re.compile(r"level-(one|two|three|four|five|six)")  # The class gives the depth
NUMBER = re.compile(r"^(\d+-\d+-\d+)\.?\s*(.*)", re.DOTALL)  # "4-3-2. Airports with ..."
# These tags start a new paragraph. All others stand inside a line.
BLOCK_TAGS = {
    "p",
    "div",
    "ol",
    "ul",
    "li",
    "table",
    "aside",
    "figure",
    "article",
    "section",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "dl",
    "dt",
    "dd",
    "figcaption",
    "hr",
}


def parse_faa_aim(path: Path, edition: str) -> list[Document]:
    """Read one page of the AIM.

    Args:
        path: The saved web page of one section or appendix.
        edition: The date of the edition, for example "2026-12-24".

    Returns:
        One document for each paragraph, such as "AIM 4-3-2", or one for an appendix.

    Raises:
        ParsingError: If the page has no text.
    """
    page = path.read_text(encoding="utf-8")  # The saved page
    main = read_tree(page).find(".//main")  # The page without its menus
    # Without this part, the page is an error page or has a new form.
    if main is None:
        raise ParsingError(f"No main text in {path.name}")

    # The chapter and the section.
    heads = [_line(head) for tag in ("h1", "h2") for head in main.iter(tag)]
    # The numbered paragraphs.
    paragraphs = [item for item in main.iter("article") if _own_heading(item) is not None]
    # The address for a citation.
    link = f"https://www.faa.gov/air_traffic/publications/atpubs/aim_html/{path.name}"
    documents: list[Document] = []  # The result
    # An ordinary section has several numbered paragraphs.
    for item in paragraphs:
        heading = _own_heading(item)
        # For example "4-3-2. Airports with ...".
        text = _line(heading) if heading is not None else ""
        number = NUMBER.match(text)  # The number for the citation
        # A few paragraphs have only a title.
        identifier = f"AIM {number[1]}" if number else f"AIM {text}"
        documents.append(_document(item, identifier, number[2] if number else text, edition, link))
    # An appendix or a list of changes is one document.
    if not paragraphs:
        name = " ".join(heads) or path.stem
        short = path.stem.replace("_", " ").capitalize()  # For example "Appendix 1"
        documents.append(_document(main, f"AIM {short}", name, edition, link))

    # The headings of the chapter stand above the paragraphs and belong to all of them.
    for document in documents:
        document.details["chapter"] = " / ".join(heads)
    _check(page, heads if paragraphs else [], documents, path.name)
    return documents  # In the order of the page


def _document(
    element: ET.Element, identifier: str, title: str, edition: str, link: str
) -> Document:
    """Read one paragraph of the AIM with all its lists and notes."""
    sections = _Reader(title).read(element)  # The parts that can be cited
    # A paragraph without any word would be a mistake.
    if not sections:
        raise ParsingError(f"No text in {identifier}")
    # A picture cannot be read, so the number is saved.
    pictures = sum(1 for _ in element.iter("img"))
    return Document(
        key=identifier,
        authority="FAA",
        type="AIM",
        identifier=identifier,
        title=title,
        legal_status="guidance",  # The AIM explains rules. It is not a rule itself
        revision=edition,
        start_date=None,  # The page does not say when each paragraph was changed
        details={"link": link} | ({"pictures": str(pictures)} if pictures else {}),
        sections=sections,
    )


class _Reader:  # It remembers the open line and the open section
    """Walk through one paragraph and collect its sections."""

    def __init__(self, title: str) -> None:
        """Start with the text above the first list."""
        self.title = title  # The title of each section
        self.sections: list[Section] = []  # The result
        self.lines: list[str] = []  # The lines of the open section
        self.words: list[str] = []  # The words of the open line
        self.label = ""  # The label of the open section
        self.kind: SectionKind = "text"

    def read(self, element: ET.Element) -> list[Section]:
        """Return all sections of the element."""
        self.walk(element, [])
        self.close()
        return self.sections  # In the order of the page

    def walk(self, element: ET.Element, parents: list[str]) -> None:
        """Read everything inside one element in its original order."""
        self.words.append(element.text or "")
        position = _start(element)  # Used only if this element is a list
        for child in element:
            if child.tag == "table":  # A table is kept together
                self.end_line()
                self.lines += _table(child)
            elif child.tag == "img":  # Only the name of a picture is known
                self.words.append(f" {picture(child.get('src', ''))} ")
            elif child.tag == "li" and (depth := _depth(element)):
                # The label of this list item is created by the browser.
                self.open_item([*parents[: depth - 1], _label(position, depth)])
                self.walk(child, [*parents[: depth - 1], _label(position, depth)])
                position += 1
                self.back_to(parents)
            else:
                # False for words in bold, links and similar parts.
                is_block = child.tag in BLOCK_TAGS
                # A paragraph ends the line before it, but a word in bold does not.
                if is_block:
                    self.end_line()
                self.walk(child, parents)
                if is_block or child.tag == "br":  # The next words start a new line
                    self.end_line()
            self.words.append(child.tail or "")
        # Words after the last child belong to this element.
        if element.tag in BLOCK_TAGS:
            self.end_line()

    def open_item(self, labels: list[str]) -> None:
        """Start the section of a list item."""
        self.close()
        self.label = "".join(labels)  # For example "a.1."

    def back_to(self, parents: list[str]) -> None:
        """Go back to the text of the parent after a list item."""
        self.close()
        self.label = "".join(parents)  # The text after the inner list belongs to the parent

    def end_line(self) -> None:
        """Finish the open line."""
        line = " ".join("".join(self.words).split())  # In one line
        self.words = []  # Start the next line
        # Empty lines between two tags are left out.
        if line:
            self.lines.append(line)

    def close(self) -> None:
        """Save the open section."""
        self.end_line()
        # A list item can have only another list inside it.
        if self.lines:
            text = "\n".join(self.lines)
            self.sections.append(
                Section(label=self.label, title=self.title, text=text, kind=self.kind)
            )
        self.lines = []  # Start the next section


def _start(element: ET.Element) -> int:
    """Return the first number of a list. It is 1 if the page gives no other number."""
    value = element.get("start", "1")  # A list can go on after a picture or a note
    return int(value) if value.isdigit() else 1  # Other values are not used by a browser either


def _depth(element: ET.Element) -> int:
    """Return the depth of a numbered list, or 0 for all other lists."""
    found = LIST_CLASS.search(element.get("class", ""))  # Only numbered lists have this class
    # The page names the depth in words.
    words = ("one", "two", "three", "four", "five", "six")
    return words.index(found[1]) + 1 if found else 0  # 0 means that the list has no labels


def _label(position: int, depth: int) -> str:
    """Create the label as a browser does, for example "b." for the second item."""
    style = STYLES[depth - 1]  # The form of the label for this depth
    # After "z" the labels go on with "aa", "ab" and so on.
    if "a" in style:
        first, last = divmod(position - 1, 26)
        letters = (chr(96 + first) if first else "") + chr(97 + last)  # The 27th label is "aa"
        return style.replace("a", letters)  # The letter stands in the style
    return style.replace("1", str(position))  # The number stands in the style


def _own_heading(article: ET.Element) -> ET.Element | None:
    """Return the heading "4-3-2. ..." of an article, if it has one."""
    return article.find("h4")  # Lists and notes inside a paragraph have no such heading


def _table(table: ET.Element) -> list[str]:
    """Write each row in one line, with " | " between the columns."""
    lines = []  # The caption and one line for each row
    for part in table.iter():  # All levels, because rows can stand inside "tbody"
        if part.tag == "tr":  # One row
            # The words of each column.
            cells = (_line(cell) for cell in part if cell.tag in ("td", "th"))
            lines.append(" | ".join(cells))
        elif part.tag == "caption":  # The number and the title of the table
            lines.append(_line(part))
    return [line for line in lines if line.strip(" |")]  # Without empty rows


def _line(element: ET.Element) -> str:
    """Return all words of an element in one line, with a mark for each picture."""
    parts = [element.text or ""]  # The words before the first child
    for child in element:
        # A picture inside a line is often a sign of a chart.
        parts.append(f" {picture(child.get('src', ''))} " if child.tag == "img" else _line(child))
        # Two paragraphs of a cell must not become one word.
        parts.append(" " if child.tag in BLOCK_TAGS or child.tag == "br" else "")
        parts.append(child.tail or "")
    # Spaces are removed only at the end of a block, because "a <b>word</b>" needs them.
    return (
        " ".join("".join(parts).split())
        if element.tag in BLOCK_TAGS | {"td", "th", "caption"}
        else "".join(parts)
    )


def _check(page: str, heads: list[str], documents: list[Document], name: str) -> None:
    """Compare the page with a second reading that only removes the tags."""
    main = page[page.index("<main") : page.rindex("</main>")]  # The same part that the parser reads
    # A visitor does not see code and comments.
    main = re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", "", main, flags=re.DOTALL)
    original = html.unescape(re.sub(r"<[^>]*>", "", main))  # Remove all tags
    # Everything that the parser found.
    parts = heads + [section.text for document in documents for section in document.sections]
    problems = compare_text(original, parts)  # Both must be equal
    # A difference can concern every paragraph of the page.
    documents[0].problems += [f"{name}: {problem}" for problem in problems]
