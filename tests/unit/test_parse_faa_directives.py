"""Tests for the reading of the FAA directives."""

from datetime import date
from pathlib import Path

import pytest
from conftest import PdfMaker

from arip.core.documents import Document
from arip.core.exceptions import ParsingError
from arip.parsing.faa_directives import parse_faa_directive

# The entry of the yearly list.
FACTS = {
    "document_number": "2015-00001",
    "title": "Airworthiness Directives; Airbus Airplanes",
    "action": "Final rule.",
    "publication_date": "2015-01-20",
    "effective_on": "2015-02-24",
    "citation": "80 FR 1234",
}

# The new form, with an explanation, the order and the rule.
NEW = """<RULE><PREAMB><SUBJECT>Airworthiness Directives; Airbus Airplanes</SUBJECT></PREAMB>
<SUPLINF><HD SOURCE="HD1">Discussion</HD><P>AD 2010-01-01 was not enough.</P></SUPLINF>
<REGTEXT><AMDPAR>2. The FAA amends § 39.13 by removing Airworthiness Directive (AD)
2012-14-06, Amendment 39-17126, and adding the following new AD:</AMDPAR>
<EXTRACT><FP><E T="04">2015-01-02 Airbus:</E> Amendment 39-18066; Docket No. FAA-2014-0575.</FP>
<HD SOURCE="HD1">(a) Effective Date</HD><P>This AD is effective February 24, 2015.</P>
<HD SOURCE="HD1">(b) Affected ADs</HD><P>This AD replaces AD 2012-14-06.</P>
<HD SOURCE="HD1">(c) Applicability</HD><P>Airbus Model A320-211 airplanes.</P>
<HD SOURCE="HD1">(d) Actions</HD><P>(1) Inspect.</P><P>(2) Repair.</P>
<GPOTABLE><BOXHD><CHED>Part</CHED><CHED>Hours</CHED></BOXHD>
<ROW><ENT>Bolt</ENT><ENT>500</ENT></ROW></GPOTABLE></EXTRACT></REGTEXT>
<SIG><P>Issued in Renton, Washington.</P></SIG></RULE>"""

# The old form is plain text.
OLD = """<html><body><pre>
[[Page 20300]]
[Docket No. 97-NM-1-AD; Amendment 39-10483; AD 98-09-04]

SUMMARY: This amendment is about AD 90-01-01.

    2. Section 39.13 is amended by adding the following new airworthiness directive:
98-09-04 Boeing: Amendment 39-10483. Docket 97-NM-1-AD.
    Applicability: Model 737-800 series air-
planes, certificated in any category.
    Compliance: Required as indicated.
    (a) Within 500 hours, inspect.
    (b) Repair.

    Issued in Renton, Washington, on April 20, 1998.
</pre></body></html>"""


def read(folder: Path, text: str, name: str, **facts: str) -> Document:
    """Save the text as a file and read it."""
    path = folder / name  # The end of the name decides how the file is read
    path.write_text(text, encoding="utf-8")
    return parse_faa_directive(path, FACTS | facts)  # The facts of the list are always needed


def test_the_new_form(tmp_path: Path) -> None:
    """The number, the dates and the aircraft decide if a directive applies."""
    document = read(tmp_path, NEW, "2015-00001.xml")  # The usual form since the year 2000
    assert (document.identifier, document.type) == ("AD 2015-01-02", "AD")
    assert (document.start_date, document.revision) == (date(2015, 2, 24), "80 FR 1234")
    assert "A320-211" in document.applicability
    assert document.replaces == ["AD 2012-14-06"]
    assert document.problems == []  # Equal to the original in both directions


def test_only_the_rule_is_binding_text(tmp_path: Path) -> None:
    """The explanation and the signature are not the rule."""
    sections = read(tmp_path, NEW, "2015-00001.xml").sections  # The same file
    rule = [section for section in sections if section.kind == "text"]  # Only this part is binding
    # Each paragraph has its full label and the title of its heading.
    assert [part.label for part in rule] == ["", "(a)", "(b)", "(c)", "(d)", "(d)(1)", "(d)(2)"]
    assert rule[4].title == "Actions"
    assert "Part | Hours\nBolt | 500" in rule[-1].text
    # "AD 2010-01-01 was not enough" is only an explanation.
    assert any("2010-01-01" in part.text for part in sections if part.kind == "preamble")
    assert sections[-1].kind == "note"


def test_the_old_form(tmp_path: Path) -> None:
    """The files before the year 2000 have no tags."""
    # The list gives the number of the document.
    document = read(tmp_path, OLD, "98-10000.txt", document_number="98-10000")
    assert document.identifier == "AD 98-09-04"
    # A word that is divided at the end of a line keeps its hyphen.
    assert document.applicability.startswith("Model 737-800 series air-planes")
    rule = [part for part in document.sections if part.kind == "text"]  # Only this part is binding
    assert [part.label for part in rule if part.label] == ["(a)", "(b)"]
    assert document.problems == []


def test_two_different_numbers_are_reported(tmp_path: Path) -> None:
    """A typing mistake of the source must be checked by a person."""
    # The head still has the number 98-09-04.
    text = OLD.replace("98-09-04 Boeing", "98-09-05 Boeing")
    assert any("Two AD numbers" in p for p in read(tmp_path, text, "98-1.txt").problems)


def test_a_missing_rule_is_reported(tmp_path: Path) -> None:
    """A document without a rule is not useful, unless it is a correction."""
    # There is no number and no order.
    text = "<RULE><P>Only an explanation about nothing.</P></RULE>"
    problems = read(tmp_path, text, "2015-00001.xml").problems  # The points for a person
    assert "The part with the rule was not found" in problems
    # A correction often has no rule.
    correction = read(tmp_path, text, "2015-00001.xml", action="Final rule; correction.")
    assert correction.type == "AD correction"
    assert "The part with the rule was not found" not in correction.problems


def test_an_affected_directive_stays_in_force(tmp_path: Path) -> None:
    """The word "affects" does not mean "replaces"."""
    # The rule itself no longer replaces it.
    text = NEW.replace("replaces AD 2012-14-06", "affects AD 2012-14-06")
    # The order to amend the rules does not remove it either.
    start, end = text.index("by removing"), text.index("and adding")
    text = f"{text[:start]}by {text[end + 4 :]}"  # Only "by adding the following new AD" is left
    assert read(tmp_path, text, "2015-00001.xml").replaces == []


def test_a_pdf_file(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """Three directives exist only in this form. A person must check them."""
    # The start of a real rule.
    path = make_pdf(tmp_path / "x.pdf", ["2015-01-02 Airbus: Amendment 39-18066; Docket No. 1"])
    document = parse_faa_directive(path, FACTS)  # The facts still come from the list
    assert document.identifier == "AD 2015-01-02"
    assert any("PDF" in problem for problem in document.problems)


def test_a_damaged_file_is_an_error(tmp_path: Path) -> None:
    """A part of a directive would be dangerous."""
    # The end of the file is missing.
    with pytest.raises(ParsingError, match="not a complete XML file"):
        read(tmp_path, "<RULE><P>One", "x.xml")
