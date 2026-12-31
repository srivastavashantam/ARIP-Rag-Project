"""Turn the paragraphs of a document into sections with full labels."""

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from arip.core.documents import Section, SectionKind
from arip.parsing.labels import build_labels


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
    # After a heading without a label, the numbering may start again.
    headings = {
        place for place, block in enumerate(used) if block.heading is not None and not block.printed
    }
    # One full label for each block.
    labels = build_labels([block.printed for block in used], headings)

    sections: list[Section] = []  # The result
    texts: list[str] = []  # The paragraphs of the section that is open now
    label = title = ""  # Its label, and the last heading
    kind: SectionKind = "text"
    waiting = False  # True while the section has only a heading

    # This small helper is used at three places below.
    def close() -> None:
        """Save the open section and start with an empty one."""
        # Two headings directly after each other are one section, so nothing is lost.
        if texts:
            sections.append(Section(label=label, title=title, text="\n".join(texts), kind=kind))
            texts.clear()

    for block, full in zip(used, labels, strict=True):
        # A heading always starts a new section, and it stays for the paragraphs below.
        if block.heading is not None:
            close()
            label, title, kind = full, block.heading, block.kind  # These belong to the new section
            waiting = not full  # "(c) Applicability" is complete, "Applicability" is not
        # The first paragraph with a label joins the heading above it.
        elif full and waiting and block.kind == kind:
            label, waiting = full, False
        # Every other label starts a new section, and so does another kind of text.
        elif full or block.kind != kind or (block.detached and label):
            close()
            # A heading of the explanation does not belong to the rule after it.
            title = title if block.kind == kind else ""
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
