"""Tests for the reading of the Easy Access Rules."""

import zipfile
from datetime import date
from pathlib import Path

import pytest

from arip.core.documents import Document
from arip.core.exceptions import ParsingError
from arip.parsing.easa_rules import parse_easa_rules

NAME = "2026-03-27_EAR-for-Air-Operations.zip"  # The name has the date of the edition
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'  # The tags of Word


def line(text: str, style: str = "") -> str:
    """Write one paragraph with its style."""
    # An ordinary paragraph has no style.
    look = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{look}<w:r>{text}</w:r></w:p>"  # The form of Word


def words(text: str) -> str:
    """Write ordinary words."""
    return f"<w:t>{text}</w:t>"  # The form of Word


def block(number: int, *lines: str) -> str:
    """Write one block of text with its number."""
    inside = "".join(lines)  # All paragraphs and tables
    # A topic finds the block by its number.
    return (
        f'<w:sdt><w:sdtPr><w:id w:val="{number}"/></w:sdtPr>'
        f"<w:sdtContent>{inside}</w:sdtContent></w:sdt>"
    )


def topic(number: int, title: str, kind: str, start: str = "28 October, 2012") -> str:
    """Write the legal details of one topic."""
    # The names of the real file.
    return (
        f'<er:topic sdt-id="{number}" source-title="{title}" TypeOfContent="{kind}"'
        f' ERulesId="ERULES-{number}" ApplicabilityDate="{start}"/>'
    )


# One rule with a list, a table and a special sign.
RULE = block(
    1,
    line(words("ORO.GEN.200 Management system"), "Heading3IR"),
    line(words("(a)") + "<w:tab/>" + words("The operator shall:"), "ListLevel0"),
    line(words("(1)") + "<w:tab/>" + words("keep records"), "ListLevel1"),
    line(words("(b)") + "<w:tab/>" + words("limit") + '<w:sym w:char="F0B1"/>' + words("5")),
    "<w:tbl><w:tr><w:tc>" + line(words("Oil")) + "</w:tc><w:tc>" + line(words("5")),
    "</w:tc></w:tr></w:tbl>",
)
IR = topic(1, "ORO.GEN.200 Management system", "IR (Implementing rule);")  # The topic of this block


def read(folder: Path, topics: str, body: str, name: str = NAME) -> list[Document]:
    """Save a book as a ZIP file and read it."""
    # The list of topics stands before the text.
    text = (
        f'<book {W} xmlns:er="http://easa"><er:toc>{topics}</er:toc><w:body>{body}</w:body></book>'
    )
    path = folder / name  # The name has the date of the edition
    # The real download has one XML file inside.
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("book.xml", text)
    return parse_easa_rules(path)  # The function that is tested


def test_a_topic_becomes_a_document(tmp_path: Path) -> None:
    """The type, the start date and the labels are needed for a correct answer."""
    # The heading stands outside of the topic.
    rule = read(tmp_path, IR, line(words("SUBPART GEN")) + RULE)[0]
    assert (rule.identifier, rule.type) == ("ORO.GEN.200", "IR")
    assert (rule.legal_status, rule.start_date) == ("binding", date(2012, 10, 28))
    assert rule.revision == "2026-03-27"
    # The last label has no style, so its depth is not certain.
    assert [section.label for section in rule.sections] == ["(a)", "(a)(1)", "?(b)"]
    assert "limit±5" in rule.sections[-1].text  # The sign changes the meaning
    assert "Oil | 5" in rule.sections[-1].text


def test_only_the_uncertain_label_is_reported(tmp_path: Path) -> None:
    """The heading "SUBPART GEN" between two topics is no difference."""
    # Everything else is equal to the original.
    problems = read(tmp_path, IR, line(words("SUBPART GEN")) + RULE)[0].problems
    assert problems == ["The parents of these labels are not certain: (b)"]


def test_a_lost_text_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second reading must find a mistake of the parser."""
    # The parser loses each table on purpose.
    monkeypatch.setattr("arip.parsing.easa_rules._table", lambda table: "")
    problems = read(tmp_path, IR, RULE)[0].problems  # The words of the table are missing now
    assert "Missing after reading: Oil5" in problems


@pytest.mark.parametrize(
    ("title", "kind", "expected"),
    [
        ("AMC1 ORO.GEN.200(a)", "AMC to IR;", ("AMC", "means_of_compliance")),
        ("GM1 ORO.GEN.200", "GM to IR;", ("GM", "guidance")),
        ("Cover page", "Cover;", ("EASA information", "information")),
        # The source has no type. The title of an AMC says it, and that of a rule does not.
        ("AMC1 145.A.42(c)", "", ("AMC", "means_of_compliance")),
        ("ORO.FTL.105", "", ("EASA information", "unknown")),
    ],
)
def test_the_legal_status(tmp_path: Path, title: str, kind: str, expected: tuple[str, str]) -> None:
    """Guidance must never be shown as a rule."""
    # A block with one word is enough.
    document = read(tmp_path, topic(1, title, kind), block(1, line(words("One"))))[0]
    assert (document.type, document.legal_status) == expected
    # A missing type must be checked by a person.
    assert any("gives no type" in text for text in document.problems) == (kind == "")


def test_an_unclear_date_is_not_guessed(tmp_path: Path) -> None:
    """Two dates in one field must be read by a person."""
    # The rest of the rule is good.
    rule = read(tmp_path, topic(1, "ORO.GEN.200", "IR (Implementing rule)", "1 or 2 May"), RULE)[0]
    assert rule.start_date is None
    assert "Start date not understood: 1 or 2 May" in rule.problems


def test_a_rule_points_to_its_parts(tmp_path: Path) -> None:
    """EASA gives each paragraph of 145.A.30 a topic of its own."""
    kind = "IR (Implementing rule)"  # Both topics are rules
    # The first topic has only the title.
    topics = topic(1, "145.A.30 Personnel", kind) + topic(2, "145.A.30(a) Personnel", kind)
    # The text stands in the second topic.
    body = block(1, line(words("145.A.30 Personnel"))) + block(2, line(words("(a) The manager")))
    assert read(tmp_path, topics, body)[0].details["parts"] == "145.A.30(a)"


def test_a_table_inside_a_table_is_not_repeated(tmp_path: Path) -> None:
    """The words of the inner table stay in the cell of the outer one."""
    # A table with one cell.
    inner = f"<w:tbl><w:tr><w:tc>{line(words('inner'))}</w:tc></w:tr></w:tbl>"
    # A cell with a word and the inner table.
    outer = f"<w:tbl><w:tr><w:tc>{line(words('outer'))}{inner}</w:tc></w:tr></w:tbl>"
    # The first line of a block is its title.
    rule = read(tmp_path, IR, block(1, line(words("Title")), outer))[0]
    assert rule.sections[0].text.count("inner") == 1
    assert rule.problems == []  # Equal to the original


def test_a_missing_text_is_an_error(tmp_path: Path) -> None:
    """A topic without its block would be a missing rule."""
    with pytest.raises(ParsingError, match="No text for the topic"):  # The block 9 does not exist
        read(tmp_path, IR + topic(9, "ORO.GEN.205", "IR"), RULE)


def test_a_damaged_file_is_an_error(tmp_path: Path) -> None:
    """An error page with the name of a ZIP file must be refused."""
    path = tmp_path / NAME  # The name is right, but the content is not
    path.write_text("Not found", encoding="utf-8")
    # The message tells what is wrong.
    with pytest.raises(ParsingError, match="not a complete ZIP file"):
        parse_easa_rules(path)
