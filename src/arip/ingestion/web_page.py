"""Read the links and the tables of a web page."""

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
