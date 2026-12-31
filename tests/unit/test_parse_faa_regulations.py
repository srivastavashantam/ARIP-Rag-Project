"""Tests for the reading of Title 14."""

from pathlib import Path

import pytest

from arip.core.documents import Document
from arip.core.exceptions import ParsingError
from arip.parsing.faa_regulations import parse_faa_regulations

# A small file with the same levels as the real one.
SECTION = """
<DIV8 N="§ 91.213" TYPE="SECTION"><HEAD>§ 91.213   Inoperative instruments.</HEAD>
<P>(a) Except as provided, no person may take off <I>unless</I>:
</P><P>(1) An approved list exists.
</P><P>(2) The aircraft has a letter &amp; a manual.
</P><P>(b) The following may not be used:
</P><TABLE><TR><TH>Item</TH><TH>Limit</TH></TR><TR><TD>Oil</TD><TD>5<br/>hours</TD></TR></TABLE>
<img src="/graphics/er26.gif"/>
<CITA>[Doc. No. 18334, 54 FR 34304]
</CITA></DIV8>"""


def book(inside: str) -> str:
    """Put sections into a part of chapter I."""
    # A second chapter shows that only chapter I is read.
    return (
        '<ECFR><DIV1 N="1"><DIV3 N="I" TYPE="CHAPTER"><HEAD>CHAPTER I</HEAD>'
        '<DIV5 N="91" TYPE="PART"><HEAD>PART 91—RULES</HEAD><AUTH><P>49 U.S.C. 106</P></AUTH>'
        f'<DIV6 N="C" TYPE="SUBPART"><HEAD>Subpart C—Equipment</HEAD>{inside}</DIV6>'
        '</DIV5></DIV3><DIV3 N="III" TYPE="CHAPTER"><HEAD>CHAPTER III</HEAD></DIV3></DIV1></ECFR>'
    )


def read(folder: Path, text: str, name: str = "ECFR-title14-2026-12-14-2221.xml") -> list[Document]:
    """Save the text as a file and read it."""
    path = folder / name  # The name has the date of the edition
    path.write_text(text, encoding="utf-8")
    return parse_faa_regulations(path)  # The function that is tested


def test_a_section_becomes_a_document(tmp_path: Path) -> None:
    """The number, the place and the labels are needed for a citation."""
    part, rule = read(tmp_path, book(SECTION))  # The part comes first
    assert (rule.identifier, rule.title) == ("14 CFR 91.213", "Inoperative instruments")
    assert (rule.legal_status, rule.revision) == ("binding", "2026-12-14")
    assert rule.details["subpart"] == "Subpart C—Equipment"
    assert rule.start_date is None  # The file does not give it, so it is not guessed
    # The heading joins "(a)", the table belongs to "(b)", and the history has no label.
    assert [s.label for s in rule.sections] == ["(a)", "(a)(1)", "(a)(2)", "(b)", ""]
    assert "letter & a manual" in rule.sections[2].text
    # The part has only headings and the legal basis.
    assert (part.identifier, part.legal_status) == ("14 CFR Part 91", "information")
    assert any("49 U.S.C. 106" in section.text for section in part.sections)


def test_tables_pictures_and_history(tmp_path: Path) -> None:
    """The columns stay apart, and the history is not a part of the rule."""
    rule = read(tmp_path, book(SECTION))[1]  # The first document is the part
    whole = "\n".join(section.text for section in rule.sections)  # The whole text of the section
    assert "Item | Limit\nOil | 5 hours" in whole
    assert rule.details["pictures"] == "1"  # The answer can say that a picture exists
    assert rule.sections[-1].kind == "history"
    assert rule.problems == []  # Equal to the original in both directions


def test_a_lost_text_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second reading must find a mistake of the parser."""
    # The parser loses each table on purpose.
    monkeypatch.setattr("arip.parsing.faa_regulations._table", lambda element: "")
    rule = read(tmp_path, book(SECTION))[1]  # The words of the table are missing now
    assert rule.problems == ["Missing after reading: ItemLimitOil5hours"]


def test_reserved_and_repeated_sections(tmp_path: Path) -> None:
    """A free number is no rule, and two texts with one number are both kept."""
    # A section without a text.
    free = '<DIV8 N="§ 91.5" TYPE="SECTION"><HEAD>§ 91.5   [Reserved]</HEAD></DIV8>'
    documents = read(tmp_path, book(free + SECTION + SECTION))  # The same section two times
    assert documents[1].status == "reserved"
    # The key differs, but the citation is the same.
    assert [d.key for d in documents[2:]] == ["14 CFR 91.213", "14 CFR 91.213 #2"]
    assert documents[3].identifier == "14 CFR 91.213"


def test_an_appendix_has_labels_with_dots(tmp_path: Path) -> None:
    """Its name says the part, and "a." is a label there."""
    # The start of an appendix.
    text = '<DIV9 N="Appendix A" TYPE="APPENDIX"><HEAD>Appendix A to Part 91—Limits</HEAD>'
    # It stands after the part and the section.
    document = read(tmp_path, book(SECTION + text + "<P>a. One.</P><P>b. Two.</P></DIV9>"))[2]
    assert (document.type, document.identifier) == ("appendix", "14 CFR Appendix A to Part 91")
    assert [section.label for section in document.sections] == ["a.", "b."]


def test_a_future_amendment_is_shown(tmp_path: Path) -> None:
    """The user must know that the rule will change."""
    # The source puts this note at the end of a section.
    note = "<XREF>Link to an amendment published at 91 FR 72405.</XREF></DIV8>"
    # The rest of the section is the same.
    rule = read(tmp_path, book(SECTION.replace("</DIV8>", note)))[1]
    assert rule.details["future_amendments"].endswith("91 FR 72405.")


@pytest.mark.parametrize(
    ("text", "name", "message"),
    [
        ("<ECFR><DIV1>", "ECFR-2026-12-14.xml", "not a complete XML file"),
        (book(""), "ECFR-2026-12-14.xml", "No section"),
        (book(SECTION), "ECFR.xml", "No date"),
    ],
)
def test_a_wrong_file_is_an_error(tmp_path: Path, text: str, name: str, message: str) -> None:
    """A damaged file must not give a part of the rules."""
    with pytest.raises(ParsingError, match=message):  # The message tells what is wrong
        read(tmp_path, text, name)
