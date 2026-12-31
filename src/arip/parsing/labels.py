"""Find the full paragraph label, for example "(a)(3)(ii)", from the printed "(ii)".

A regulation prints only the last part of a label. A citation needs all of it.
"""

import re
from dataclasses import dataclass

# The Roman numbers that regulations use for paragraphs.
ROMAN = (
    "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx "
    "xxi xxii xxiii xxiv xxv xxvi xxvii xxviii xxix xxx xxxi xxxii xxxiii xxxiv xxxv"
).split()

# After "(zz)" a very long section goes on with "(aaa)", "(bbb)" and so on.
TRIPLE = "|".join(3 * chr(97 + number) for number in range(26))
# "(a)", "(12)", "(iv)", or "(*1*)" for a label in italics.
IN_BRACKETS = (
    rf"\(\*?(?:\d{{1,3}}|[a-z]{{1,2}}|{TRIPLE}|[A-Z]{{1,2}}|[ivx]{{1,7}}|[IVX]{{1,6}})\*?\)"
)
# "a." or "12." at the start of a paragraph. A space must follow, so "3.5" is not one.
WITH_DOT = r"(?:\d{1,2}|[a-z]|[A-Z]|[ivx]{1,5}|[IVX]{1,5})\.(?=\s)"
# "2.4.1" already contains its parents. It is a complete label.
COMPLETE = re.compile(r"[A-Z]?\d{1,2}(?:\.\d{1,3})+\.?(?=\s)")

# One label or several together, such as "(a)(1)".
BRACKETS = re.compile(rf"\s*{IN_BRACKETS}(?:\s*{IN_BRACKETS})*")
DOT = re.compile(rf"\s*{WITH_DOT}")  # A label with a dot at the start of a paragraph
# "(a) *Heading.* (1) The text": the second label stands behind a heading in italics.
BEHIND_HEADING = re.compile(rf"\s*\*[^*]+\*[\s.:—–-]*({IN_BRACKETS})")
# "(b)-(d) [Reserved]" or "(b) through (d) [Reserved]" stands for several paragraphs.
RANGE = re.compile(rf"\s*(?:-|–|—|through|and|,)\s*({IN_BRACKETS})[\s\S]{{0,40}}\[Reserved")


@dataclass(frozen=True)
class _Level:  # The stack of these levels shows the place in the list
    """One open level of the list, for example the "(3)" in "(a)(3)(ii)"."""

    text: str  # As printed
    form: str  # The label without its value, for example "(#)" or "#."
    kind: str  # "1", "a", "A", "i" or "I"
    number: int  # The place in its list, starting at 1
    sure: bool  # False if the place in the document is not certain


def find_printed(text: str, *, dots: bool = False) -> list[str]:
    """Return the labels that are printed at the start of a paragraph.

    Args:
        text: The paragraph. Words in italics stand between two "*".
        dots: True if labels such as "a." and "1." are used as well.

    Returns:
        For example ["(a)", "(1)"], or an empty list.

    Example:
        >>> find_printed("(a)(1) The operator must")
        ['(a)', '(1)']
    """
    # Labels in brackets are the usual form.
    if start := BRACKETS.match(text):
        labels = re.findall(IN_BRACKETS, start[0])
        rest = text[start.end() :]  # The words after the labels
        # Headings in italics can stand between labels: "(a) *One.* (1) *Two.* (i) Text".
        while behind := BEHIND_HEADING.match(rest):
            labels.append(behind[1])
            rest = rest[behind.end() :]  # Go on behind this label
        # Only the last label of a range matters for the paragraph after it.
        if last := RANGE.match(rest):
            labels.append(f"to{last[1]}")
        return labels  # All labels of this paragraph
    # The other forms are used only where the source has them.
    if dots and (whole := COMPLETE.match(text.lstrip())):
        return [f"={whole[0].rstrip('.')}"]  # "=" marks a complete label
    # For example "a." or "12.".
    if dots and (start := DOT.match(text)):
        return [start[0].strip()]
    return []  # A paragraph without a label


def build_labels(printed: list[list[str]], restarts: set[int] | None = None) -> list[str]:
    """Add the parent labels to the printed labels of all paragraphs.

    Each label is either the next one of an open list, such as (b) after (a), or the
    first one of a new list inside it. "(i)" can be both, so the labels after it decide.
    If the place is not certain, the result starts with "?".

    Args:
        printed: The printed labels of each paragraph, in the order of the document.
        restarts: Places where a new heading stands. A list may start again there.

    Returns:
        The full label for each paragraph, or "" for a paragraph without a label.

    Example:
        >>> build_labels([["(a)"], ["(1)"], ["(2)"], ["(b)"]])
        ['(a)', '(a)(1)', '(a)(2)', '(b)']
    """
    # The labels in one row are needed to look ahead.
    row = [(place, label) for place, labels in enumerate(printed) for label in labels]
    result = [""] * len(printed)  # Empty for a paragraph without a label
    stack: list[_Level] = []  # The open levels, from the outer to the inner one
    headings = sorted(restarts or set())  # The places that are not used yet

    for number, (place, label) in enumerate(row):
        # A heading allows a new list. It is used only once.
        new_part = False
        while headings and headings[0] <= place:  # All headings until this paragraph
            headings.pop(0)
            new_part = True  # A list may start again here

        # A complete label needs no parents and closes all open lists.
        if label.startswith("="):
            stack = []
            result[place] = label[1:]  # Without the "=" sign
            continue
        # The end of a range moves the list forward, but the citation keeps its first label.
        if label.startswith("to"):
            stack = _move_to(stack, label[2:])
            continue
        # The labels after this one show whether "(i)" is a letter or a Roman number.
        following = [text for _, text in row[number + 1 : number + 60]]
        # The open levels after this label.
        stack = _place(stack, label, following, new_part=new_part)
        # Every open level belongs to the citation.
        path = "".join(level.text for level in stack)
        # The "?" warns the caller.
        result[place] = path if all(level.sure for level in stack) else f"?{label}"
    return [text.replace("*", "") for text in result]  # Italics are not needed any more


def starts_list(label: str) -> bool:
    """Tell whether a printed label can be the first one of a list.

    Args:
        label: One printed label, for example "(a)", "1." or "=(b)(1)".

    Returns:
        True for "(a)", "(1)", "(A)" and "(i)". False for a label such as "(b)".

    Example:
        >>> starts_list("(b)")
        False
    """
    # Only the last part counts, because "(b)(1)" is the first label below "(b)".
    parts = re.findall(r"[A-Za-z0-9]+", label)
    return bool(parts) and 1 in _values(parts[-1])[1].values()  # "(i)" counts as first


def _values(label: str) -> tuple[str, dict[str, int]]:
    """Return the form of a label, and its possible kinds with their numbers."""
    # "(*iv*)" has the value "iv" and the form "(*#*)".
    value = re.sub(r"[^A-Za-z0-9]", "", label)
    form = label.replace(value, "#", 1)  # The brackets or the dot around the value
    # A number has only one meaning.
    if value.isdigit():
        return form, {"1": int(value)}
    # Capital letters are a kind of their own.
    small = value.lower()
    # Small and capital letters are different lists.
    letter, roman = ("a", "i") if value == small else ("A", "I")
    kinds: dict[str, int] = {}  # The possible meanings
    # After "z" the lists continue with "aa", and after "zz" with "aaa".
    if len(set(small)) == 1 and len(small) <= 3:
        kinds[letter] = ord(small[0]) - 96 + 26 * (len(small) - 1)
    # "i", "v" and "x" are letters and Roman numbers at the same time.
    if small in ROMAN:
        kinds[roman] = ROMAN.index(small) + 1
    return form, kinds  # "(b)" has one meaning and "(i)" has two


def _place(
    stack: list[_Level], label: str, following: list[str], *, new_part: bool
) -> list[_Level]:
    """Find the level of a label and return the open levels after it."""
    form, kinds = _values(label)  # The possible meanings of this label

    # Case 1: the next label of an open list. The innermost list is preferred.
    next_depth = None
    for depth in reversed(range(len(stack))):  # From the inner to the outer level
        level = stack[depth]  # One open level
        # For example "(b)" after "(a)".
        if level.form == form and kinds.get(level.kind) == level.number + 1:
            next_depth = depth  # The list goes on at this level
            break  # The inner list was found
    # Case 2: the first label of a new list, for example (1), (a) or (i).
    first = next((kind for kind, value in kinds.items() if value == 1), None)

    # "(i)" after "(h)" can be both. The next labels decide.
    if next_depth is not None and first is not None:
        if _is_roman(form, following, stack):
            next_depth = None  # A new list with Roman numbers starts
        else:
            first = None  # It is only the next letter

    # The list goes on. All deeper levels are closed.
    if next_depth is not None:
        old = stack[next_depth]
        # The new label replaces the old one of this list.
        return [*stack[:next_depth], _Level(label, form, old.kind, old.number + 1, old.sure)]

    # A new list starts below the open levels.
    if first is not None:
        same = [d for d, level in enumerate(stack) if (level.form, level.kind) == (form, first)]
        # Without a list of the same kind, this is an ordinary deeper level.
        if not same:
            return [*stack, _Level(label, form, first, 1, sure=True)]
        # After a heading the numbering may start again. The heading tells both apart.
        if new_part:
            return [*stack[: same[0]], _Level(label, form, first, 1, sure=True)]
        # Otherwise it cannot be told whether the list is new or deeper.
        return [*stack[: same[-1]], _Level(label, form, first, 1, sure=False)]

    # Case 3: a label is missing in between, for example (c) directly after (a).
    for depth in reversed(range(len(stack))):
        level = stack[depth]
        # A later label of the same list.
        if level.form == form and kinds.get(level.kind, 0) > level.number:
            number = kinds[level.kind]  # Its place in the list
            # A person must check it.
            return [*stack[:depth], _Level(label, form, level.kind, number, sure=False)]
    # Case 4: a list that does not start with its first label.
    kind, number = next(iter(kinds.items()), ("?", 0))
    # The parents are unknown, so a person must check it.
    return [*stack, _Level(label, form, kind, number, sure=False)]


def _is_roman(form: str, following: list[str], stack: list[_Level]) -> bool:
    """Decide if "(i)" after "(h)" is a Roman number. The next label shows it."""
    # At the end of a document, the open list is continued.
    if not following:
        return False
    after = following[0].replace("*", "")  # The mark for italics is not needed here
    small = after.lower()  # To compare capital and small letters
    # "(ii)" goes on with Roman numbers, and "(A)" is always one level below them.
    if small == form.replace("*", "").replace("#", "ii") or after == "(A)":
        return True
    # "(j)" goes on with letters, and "(1)" is always one level below them.
    if small == form.replace("*", "").replace("#", "j") or after == "(1)":
        return False
    # In "(h)(2)(i)" and then "(3)", the numbers of the open list go on.
    _, kinds = _values(following[0])
    # True if the number belongs to a list outside.
    return any(kinds.get("1") == level.number + 1 for level in stack if level.kind == "1")


def _move_to(stack: list[_Level], label: str) -> list[_Level]:
    """Move the innermost list to the last label of a range such as (b)-(d)."""
    # A range without an open list cannot be used.
    if not stack:
        return stack
    form, kinds = _values(label)  # The last label of the range
    last = stack[-1]  # The list that is open now
    # Only a later label of the same list is a real range.
    if last.form == form and kinds.get(last.kind, 0) > last.number:
        return [*stack[:-1], _Level(label, form, last.kind, kinds[last.kind], last.sure)]
    return stack  # Something else, so nothing is changed
