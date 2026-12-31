"""Helpers that several test files share. pytest finds this file by its name."""

from collections.abc import Callable
from pathlib import Path

import pytest

# Saves a PDF file with one text for each page, and with an optional list of bookmarks.
PdfMaker = Callable[..., Path]


@pytest.fixture
def make_pdf() -> PdfMaker:
    """Return a function that writes a small but real PDF file."""

    def write(path: Path, pages: list[str], bookmarks: dict[int, str] | None = None) -> Path:
        """Write one page for each text. A bookmark belongs to a page, counted from 0."""
        parts: list[str] = []  # Every object of the file
        marks = bookmarks or {}
        first_mark = 10 + 2 * len(pages)  # The pages use the numbers from 10
        kids = " ".join(f"{10 + 2 * n} 0 R" for n in range(len(pages)))
        # The start of the file points to the pages and to the bookmarks.
        outline = f"/Outlines {first_mark} 0 R" if marks else ""
        parts.append(f"1 0 obj <</Type /Catalog /Pages 2 0 R {outline}>> endobj")
        parts.append(f"2 0 obj <</Type /Pages /Kids [{kids}] /Count {len(pages)}>> endobj")
        parts.append("3 0 obj <</Type /Font /Subtype /Type1 /BaseFont /Helvetica>> endobj")
        for number, text in enumerate(pages):
            # "Tj" draws a line, and "T*" goes to the next one.
            lines = " ".join(f"({line}) Tj T*" for line in text.splitlines())
            drawing = f"BT /F1 10 Tf 12 TL 50 700 Td {lines} ET"  # The commands that draw the text
            page = 10 + 2 * number  # The number of this page object
            parts.append(
                f"{page} 0 obj <</Type /Page /Parent 2 0 R /MediaBox [0 0 600 800]"
                f" /Resources <</Font <</F1 3 0 R>>>> /Contents {page + 1} 0 R>> endobj"
            )
            parts.append(
                f"{page + 1} 0 obj <</Length {len(drawing)}>> stream\n{drawing}\nendstream endobj"
            )
        # The bookmarks form a chain: each one names the next.
        if marks:
            last = first_mark + len(marks)
            parts.append(
                f"{first_mark} 0 obj <</Type /Outlines /First {first_mark + 1} 0 R"
                f" /Last {last} 0 R /Count {len(marks)}>> endobj"
            )
            # One object for each bookmark.
            for place, (page, title) in enumerate(marks.items(), start=first_mark + 1):
                # The last bookmark has no next one.
                after = f"/Next {place + 1} 0 R" if place < last else ""
                parts.append(
                    f"{place} 0 obj <</Title ({title}) /Parent {first_mark} 0 R {after}"
                    f" /Dest [{10 + 2 * page} 0 R /Fit]>> endobj"
                )
        # The reader repairs the missing table of addresses, which keeps this helper short.
        text = "%PDF-1.4\n" + "\n".join(parts) + "\ntrailer <</Root 1 0 R>>\n%%EOF\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="latin-1", newline="\n")
        return path  # The test can read this file

    return write  # The test calls this function
