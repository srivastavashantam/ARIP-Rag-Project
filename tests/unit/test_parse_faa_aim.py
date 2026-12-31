"""Tests for the reading of the AIM."""

from pathlib import Path

import pytest

from arip.core.exceptions import ParsingError
from arip.parsing.faa_aim import parse_faa_aim

# The labels "a.", "1." and "(a)" are not in the page. A browser creates them.
PAGE = """<html><nav>Menu</nav><main><h1>Chapter 4. Air Traffic</h1><h2>Section 3. Airport</h2>
<article><h4>4-3-1. General</h4><p>Read this <b>first</b>.</p></article>
<article><h4>4-3-2. Airports with a Tower</h4>
<ol class="level-one"><li><p>Call the tower.</p>
<ol class="level-two"><li>Give the position.</li><li>Wait.</li></ol></li>
<li>Look at the sign <img src="im/sign.png">.</li></ol>
<ol class="level-one" start="3"><li>Leave.</li></ol>
<ul><li>A point without a label</li></ul>
<table><caption>TBL 4-3-1</caption><tr><th>Light</th><th>Meaning</th></tr>
<tr><td>Green</td><td>Go</td></tr></table></article></main></html>"""


def save(folder: Path, text: str, name: str = "chap4_section_3.html") -> Path:
    """Write one page of the AIM."""
    path = folder / name  # The name of the file is a part of the address
    path.write_text(text, encoding="utf-8")
    return path  # The parser reads this file


def test_the_labels_of_the_browser_are_rebuilt(tmp_path: Path) -> None:
    """Without the labels, a citation would be incomplete."""
    # One document for each paragraph.
    first, second = parse_faa_aim(save(tmp_path, PAGE), "2026-12-24")
    assert (first.identifier, second.identifier) == ("AIM 4-3-1", "AIM 4-3-2")
    labels = [section.label for section in second.sections]  # In the order of the page
    # The last part stands after the lists.
    assert labels == ["", "a.", "a.1.", "a.2.", "b.", "c.", ""]
    assert second.sections[2].text == "Give the position."
    assert "[Picture: sign.png]" in second.sections[4].text


def test_the_document_is_guidance(tmp_path: Path) -> None:
    """The AIM must never be shown as a rule."""
    document = parse_faa_aim(save(tmp_path, PAGE), "2026-12-24")[1]  # The paragraph with the table
    assert (document.legal_status, document.revision) == ("guidance", "2026-12-24")
    assert document.details["chapter"] == "Chapter 4. Air Traffic / Section 3. Airport"
    assert "TBL 4-3-1\nLight | Meaning\nGreen | Go" in document.sections[-1].text
    assert document.problems == []  # Equal to the original in both directions


def test_an_appendix_is_one_document(tmp_path: Path) -> None:
    """It has no numbered paragraphs."""
    # There is no "article" with a number.
    text = "<main><h1>Appendix 3. Abbreviations</h1><p>AIM: a manual</p></main>"
    # The name of the file gives the short name.
    documents = parse_faa_aim(save(tmp_path, text, "appendix_3.html"), "2026-12-24")
    assert [document.identifier for document in documents] == ["AIM Appendix 3"]


def test_a_page_without_text_is_an_error(tmp_path: Path) -> None:
    """An error page has no main text."""
    with pytest.raises(ParsingError, match="No main text"):  # There is no "main"
        parse_faa_aim(save(tmp_path, "<html>Not found</html>"), "2026-12-24")
