"""Turn the paragraphs of a document into sections with full labels."""

import re
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import PurePosixPath

from arip.core.documents import Section, SectionKind
from arip.parsing.labels import build_labels, starts_list

# "Figure 1 to Paragraph (h)(1)" or "Table 2". "Table of Contents" is an ordinary heading.
CAPTION = re.compile(r"(?:Figure|Fig\.|Table)\s+(?:[A-Z]-?)?\d", re.IGNORECASE)


@dataclass(frozen=True)
class Block:  # The common form that every parser creates first
    """One paragraph, heading or table in the order of the source."""

    text: str  # The words as they are printed
    kind: SectionKind = "text"  # What it contains
    heading: str | None = None  # The words of the heading, if this is one
    printed: list[str] = field(default_factory=list)  # Its printed labels
    # True if a paragraph without a label must not be cited with the label above it.
    detached: bool = False


def clean_lines(text: str) -> str:
    """Remove needless spaces inside each line, and remove empty lines.

    Args:
        text: A text with the line breaks and spaces of a file.

    Returns:
        The same words. A line break is kept, because it can divide two texts.
    """
    # "split" also removes the special spaces of web pages and Word files.
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)  # Without the empty lines


def picture(name: str) -> str:
    """Return the mark for a picture, because its content cannot be read.

    Args:
        name: The address or the name of the picture.

    Returns:
        For example "[Picture: er26no02.001.gif]".
    """
    # Only the name is kept. A bracket inside it would end the mark too early.
    return f"[Picture: {PurePosixPath(name).name.replace(']', '') or 'without a name'}]"


def build_sections(blocks: list[Block]) -> tuple[list[Section], list[str]]:
    """Join the blocks to sections. A label or a heading starts a new section.

    Args:
        blocks: The paragraphs of one document in their order.

    Returns:
        The sections, and the problems that a person should check.
    """
    used = [block for block in blocks if block.text]  # An empty paragraph says nothing
    figures = _figures(used)  # The captions of figures and tables
    # After a heading without a label, the numbering may start again. A figure stands
    # inside a list, so the numbering goes on after it.
    headings = {
        place
        for place, block in enumerate(used)
        if block.heading is not None and not block.printed and place not in figures
    }
    # One full label for each block.
    labels = build_labels([block.printed for block in used], headings)

    sections: list[Section] = []  # The result
    texts: list[str] = []  # The paragraphs of the section that is open now
    label = title = ""  # Its label, and the last heading
    # The last heading of each kind of text, without the captions of figures. The rule goes
    # on below its own heading after a footnote or a figure.
    outer: dict[SectionKind, str] = {}
    kind: SectionKind = "text"  # The kind of the open section
    waiting = False  # True while the section waits for its first label

    # This small helper is used at three places below.
    def close() -> None:
        """Save the open section and start with an empty one."""
        # Two headings directly after each other are one section, so nothing is lost.
        if texts:
            sections.append(Section(label=label, title=title, text="\n".join(texts), kind=kind))
            texts.clear()

    for place, (block, full) in enumerate(zip(used, labels, strict=True)):
        # A heading always starts a new section, and it stays for the paragraphs below.
        if block.heading is not None:
            close()
            label, title, kind = full, block.heading, block.kind  # These belong to the new section
            # "(c) Applicability" is complete, "Applicability" is not. A figure never waits.
            waiting = not full and place not in figures
            # The caption is the title of the figure only, not of the paragraphs after it.
            if place not in figures:
                outer[kind] = title
        # The first paragraph with a label joins the heading above it.
        elif full and waiting and block.kind == kind and _joins(block, texts, sections):
            label, waiting = full, False
        # Every other label starts a new section, and so does another kind of text.
        elif full or block.kind != kind or (block.detached and label):
            close()
            # A heading of the explanation does not belong to the rule after it.
            title = outer.get(block.kind, "")
            label, kind, waiting = full, block.kind, False  # These belong to the new section
        texts.append(block.text)
    close()  # The last section

    # A label without a certain parent cannot be cited safely.
    unsure = [section.label[1:] for section in sections if section.label.startswith("?")]
    # One problem for the whole document, because a person checks it at once.
    problems = (
        [f"The parents of these labels are not certain: {', '.join(unsure)}"] if unsure else []
    )
    return sections, problems  # The caller adds further problems


def _figures(blocks: list[Block]) -> set[int]:
    """Return the places of captions with a figure or a table below them."""
    # A label directly below the caption means that the list itself is the content.
    return {
        place
        for place, (block, below) in enumerate(pairwise(blocks))
        if block.heading is not None
        and not block.printed
        and CAPTION.match(block.heading)
        and below.heading is None
        and not below.printed
    }


def _joins(block: Block, texts: list[str], sections: list[Section]) -> bool:
    """Tell whether the first label below a heading belongs to the text above it.

    In 14 CFR 93.123, a heading and a table stand between (a) and (b). They belong to
    (a), so a citation of (b) must not contain them.
    """
    # Only a heading, or the start of a list: the words above lead to this label.
    if len(texts) == 1 or starts_list(block.printed[0]):
        return True
    # Without an earlier label, there is no list that could go on.
    return not any(section.label for section in sections)
