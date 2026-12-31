"""Compare the text that a parser found with the original file, in both directions."""

import re
from collections.abc import Iterable

# The parser adds these marks. They are not words of the source.
MARKS = re.compile(r"\[Picture: [^\]]*\]|[|\s\u00ad\u200b]")
SHOWN = 80  # So many signs of a difference are shown in the review list


def visible(text: str) -> str:
    """Keep only the signs that a reader sees, without spaces and marks of the parser.

    Args:
        text: A text of the source or of the parser.

    Returns:
        All visible signs in one row.
    """
    # Spaces differ between the two ways of reading a file, but words must not.
    return MARKS.sub("", text)


def compare_text(original: str, parts: Iterable[str]) -> list[str]:
    """Walk through the original and find every part of the parser in the same order.

    The walk finds three mistakes: words that the parser lost, words that are not in the
    source, and parts in a wrong order.

    Args:
        original: The text of the source, read in a second and simpler way.
        parts: The texts of the parser in their order.

    Returns:
        One sentence for each difference. An empty list means that both are equal.

    Example:
        >>> compare_text("One rule. Two rules.", ["One rule.", "Two rules."])
        []
    """
    whole = visible(original)  # The words of the source in one row
    problems: list[str] = []  # One sentence for each difference
    place = 0  # Everything before this place was already found

    for part in parts:  # In the order of the parser
        words = visible(part)  # The words of this part in one row
        found = whole.find(words, place)  # Look only behind the last part
        # These words are not in the source, or they stand at another place.
        if found < 0:
            problems.append(f"Not in the original at this place: {words[:SHOWN]}")
            continue
        # The parser jumped over these words of the source.
        if found > place:
            problems.append(f"Missing after reading: {whole[place:found][:SHOWN]}")
        place = found + len(words)  # Go on behind this part

    # Words after the last part are missing as well.
    if place < len(whole):
        problems.append(f"Missing after reading: {whole[place:][:SHOWN]}")
    return problems  # Empty if both are equal
