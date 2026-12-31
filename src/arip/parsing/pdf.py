"""Read the text of PDF files, page by page."""

import logging
import re
from pathlib import Path

import pypdfium2 as pdfium

from arip.core.documents import Section
from arip.core.exceptions import ParsingError

# Messages of this file appear in the log under "arip.parsing.pdf".
logger = logging.getLogger(__name__)
# The library warns about bookmarks below level 15. Only the first two levels are used here.
logging.getLogger("pypdfium2").setLevel(logging.ERROR)

# The reader puts one of these signs where a word is divided at the end of a line.
LINE_HYPHEN = re.compile("[\ufffe\x02]\r?\n?")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")  # Signs that nobody can see
MIN_LETTERS = 30  # A page with fewer letters is probably a scan, a picture or empty
MAX_LEVEL = 1  # The first two levels of the bookmarks are chapters and their parts
SHOWN_PAGES = 15  # So many page numbers are listed in one problem


def read_pages(path: Path) -> tuple[list[Section], list[str]]:
    """Read each page as one section, with its page number and its chapter.

    A page is not divided further here. The text stays complete and can be compared
    with the file. Smaller pieces are made and tested when the search is built.

    Args:
        path: The PDF file.

    Returns:
        The pages with text, and the problems that a person should check.

    Raises:
        ParsingError: If the file is damaged or needs a password.
    """
    # The library reads the whole file only when it is needed.
    try:
        document = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as error:
        # The caller reports the file.
        raise ParsingError(f"{path.name} cannot be opened: {error}") from error

    # "try" closes the file also after an error. Windows keeps an open file locked.
    try:
        chapters = _chapters(document)
        sections: list[Section] = []  # One section for each page
        empty: list[int] = []  # Pages with little text
        title = ""
        for number in range(1, len(document) + 1):
            title = chapters.get(number, title)  # A chapter lasts until the next one
            text = _read_page(document, number)
            # Such a page is reported, because its content may be inside a picture.
            if sum(sign.isalnum() for sign in text) < MIN_LETTERS:
                empty.append(number)
            if text:  # An empty page has nothing to cite
                sections.append(Section(title=title, text=text, page=number))
        count = len(document)  # The number is needed after the file is closed
    finally:
        document.close()

    problems = []  # Points for the review list
    if empty:  # A person or a text recognition must look at these pages
        shown = ", ".join(map(str, empty[:SHOWN_PAGES]))  # The first page numbers
        more = " and more" if len(empty) > SHOWN_PAGES else ""  # A scan can have hundreds of them
        problems.append(f"{len(empty)} of {count} pages have little or no text: {shown}{more}")
    return sections, problems  # The caller adds the details of the document


def _read_page(document: pdfium.PdfDocument, number: int) -> str:
    """Return the text of one page in the order of the file."""
    page = document[number - 1]  # The library counts from 0
    text_page = page.get_textpage()
    text = str(text_page.get_text_range())  # The words of the page
    # Large books need a lot of memory if their pages stay open.
    text_page.close()
    page.close()
    # The divided word is joined, but its hyphen stays, because it may belong to the
    # word, as in "FAA-H-8083".
    text = CONTROL.sub("", LINE_HYPHEN.sub("-", text))
    lines = (" ".join(line.split()) for line in text.splitlines())  # Remove needless spaces
    return "\n".join(line for line in lines if line)  # Without empty lines


def _chapters(document: pdfium.PdfDocument) -> dict[int, str]:
    """Return the title of each chapter with its first page, from the bookmarks."""
    chapters: dict[int, str] = {}  # The first page of each chapter
    for bookmark in document.get_toc():
        # Deeper levels are single paragraphs. Some books have thousands of them.
        if bookmark.level > MAX_LEVEL:
            continue
        target = bookmark.get_dest()  # The page of the bookmark
        title = " ".join(bookmark.get_title().split())  # The title in one line
        # Some bookmarks have no page or no title.
        if target is not None and title and (page := target.get_index()) is not None:
            chapters.setdefault(page + 1, title)  # The first title of a page counts
    return chapters  # Empty if the file has no bookmarks
