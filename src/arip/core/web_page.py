"""Read the links, the tables and the full structure of a web page."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser


# A small container for two values. @dataclass writes the __init__ function.
@dataclass
class Link:
    """One link of a page."""

    address: str  # As written on the page, so it can be short
    text: str = ""  # The words that a visitor sees


# For example one handbook: number, title with its link, and year.
@dataclass
class Row:
    """One row of a table."""

    table: int  # Counts the tables on the page, starting at 1
    cells: list[str] = field(default_factory=list)  # The text of each column
    links: list[Link] = field(default_factory=list)  # The links in all columns


# HTMLParser reads the page and calls the handle_... functions for every tag and text.
class PageReader(HTMLParser):
    """Collect the links and the table rows of one page."""

    def __init__(self) -> None:
        """Start with empty lists."""
        super().__init__()
        self.links: list[Link] = []  # All links of the page
        self.rows: list[Row] = []  # The rows of all tables
        self._tables = 0  # How many tables were opened so far
        self._in_cell = False  # True between <td> and </td>
        self._in_link = False  # True between <a> and </a>

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a table, a row, a column or a link."""
        # Only these five tags are needed. Column titles use "th", so they are left out.
        if tag == "table":
            self._tables += 1
        elif tag == "tr":  # A new row
            self.rows.append(Row(self._tables))
        elif tag == "td" and self.rows:  # A new column in the last row
            self.rows[-1].cells.append("")
            self._in_cell = True  # The next text belongs to this column
        elif tag == "br":
            self.handle_data(" ")  # Without it, "Issue 2" and "28.05.2005" would be joined
        elif tag == "a":
            details = dict(attrs)
            # Some websites keep the address in "data-url". No address gives an empty text.
            link = Link(details.get("href") or details.get("data-url") or "")
            self.links.append(link)
            self._in_link = True  # The next text belongs to this link
            # The same link also belongs to its row.
            if self._in_cell:
                self.rows[-1].links.append(link)

    def handle_data(self, data: str) -> None:
        """Add the text to the open link and to the open column."""
        # A text can arrive in several parts, so each part is added.
        if self._in_link:
            self.links[-1].text += data
        # A text inside a link in a column belongs to both.
        if self._in_cell:
            self.rows[-1].cells[-1] += data

    def handle_endtag(self, tag: str) -> None:
        """Close a column or a link."""
        # The text after this tag belongs to something else.
        if tag == "td":
            self._in_cell = False
        elif tag == "a":
            self._in_link = False  # The link is complete


def clean(text: str) -> str:
    """Change line breaks and repeated spaces into single spaces.

    Args:
        text: A text from a web page.

    Returns:
        The same words in one line.
    """
    return " ".join(text.split())  # Also removes the special space of web pages


# These tags never have an end tag, so nothing can stand inside them.
VOID_TAGS = {"area", "base", "br", "col", "hr", "img", "input", "link", "meta", "source", "wbr"}
# The text of these tags is program code. A visitor never sees it.
CODE_TAGS = {"script", "style"}


# A web page may contain small mistakes that an XML reader refuses. This class accepts them.
class _TreeReader(HTMLParser):
    """Turn a web page into a tree of elements."""

    def __init__(self) -> None:
        """Start with one empty element that will hold the whole page."""
        super().__init__()
        self.root = ET.Element("page")  # Everything goes into this element
        self._open = [self.root]  # The elements that are open at the moment

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Add an element inside the element that is open now."""
        # An attribute without a value, such as "hidden", gets an empty text.
        element = ET.SubElement(self._open[-1], tag, {name: value or "" for name, value in attrs})
        # A void tag has no content, so it is complete already.
        if tag not in VOID_TAGS:
            self._open.append(element)

    def handle_endtag(self, tag: str) -> None:
        """Close the element, and everything that is still open inside it."""
        # An end tag without a start tag is a small mistake of the page and is left out.
        if tag not in [element.tag for element in self._open[1:]]:
            return  # Nothing to close
        # An element that was never closed ends together with its parent.
        while self._open.pop().tag != tag:
            pass

    def handle_data(self, data: str) -> None:
        """Add the text at the right place of the tree."""
        parent = self._open[-1]  # The element that is open now
        # Program code is not text of the page.
        if parent.tag in CODE_TAGS:
            return  # A visitor does not see it
        # ElementTree keeps the text after an element in the "tail" of that element.
        if len(parent):
            parent[-1].tail = (parent[-1].tail or "") + data
        else:
            parent.text = (parent.text or "") + data  # Text before the first child


def read_tree(page: str) -> ET.Element:
    """Read a web page into a tree, so that the place of each text is known.

    Args:
        page: The text of the page.

    Returns:
        An element "page" with the whole content inside it.

    Example:
        >>> read_tree("<p>One<br>Two</p>").find("p").text
        'One'
    """
    # The reader accepts pages that are not perfect, as a browser does.
    reader = _TreeReader()
    reader.feed(page)
    reader.close()  # Also hands over the last piece of text
    return reader.root
