"""Tests for the references between documents."""

import pytest

from arip.parsing.references import find_references


@pytest.mark.parametrize(
    ("text", "authority", "expected"),
    [
        ("See § 91.205(a) and AC 120-76D.", "FAA", ["14 CFR 91.205", "AC 120-76D"]),
        (
            "§§ 91.205, 91.207 and 91.209",
            "FAA",
            ["14 CFR 91.205", "14 CFR 91.207", "14 CFR 91.209"],
        ),
        ("as in 14 CFR 25.1309", "EASA", ["14 CFR 25.1309"]),
        ("49 CFR 830.5", "FAA", []),  # Another title is not a part of ARIP
        ("49 CFR part 830, § 830.5", "FAA", []),  # The title stands before the sign
        ("See § 5.1", "DGCA", []),  # The sign means 14 CFR only in a text of the FAA
        ("This replaces AD 2012-14-06.", "FAA", ["AD 2012-14-06"]),
        ("EASA AD 2019-0197R1, dated", "FAA", ["EASA AD 2019-0197R1"]),
        ("AMC1 ORO.GEN.200(a)(1) and M.A.301", "EASA", ["AMC1 ORO.GEN.200", "M.A.301"]),
        ("M.A.301", "DGCA", []),  # India uses the same numbers for its own rules
        ("CAR Section 2, Series 'B', Part l", "DGCA", ["CAR Section 2 Series B Part I"]),
        ("§ 91.205 and § 91.205", "FAA", ["14 CFR 91.205"]),  # Each one once
    ],
)
def test_find_references(text: str, authority: str, expected: list[str]) -> None:
    """The names must have the same form as the identifiers of the documents."""
    assert find_references(text, authority) == expected
