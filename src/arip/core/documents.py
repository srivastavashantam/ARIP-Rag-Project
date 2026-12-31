"""The shared form of every document, whatever its source is."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# What a document means for an airline. Guidance must never be shown as mandatory.
LegalStatus = Literal[
    "binding",  # A rule that must be followed, such as 14 CFR, a CAR or an AD
    "means_of_compliance",  # One accepted way to follow a rule (AMC of EASA)
    "guidance",  # Explanations and advice, such as an AC, a GM or a handbook
    "information",  # Tables of contents, notes of the editor and similar texts
    "unknown",  # The source does not say it. A person must check it
]

# The state that the source itself reports. A future rule is still "active" here,
# because "future" is calculated from its start date and changes with every day.
Status = Literal["active", "superseded", "cancelled", "reserved"]

# What a part of a document contains.
SectionKind = Literal[
    "text",  # The rule or the main text
    "preamble",  # The explanation before a rule. It is not a part of the rule
    "note",  # A note of the editor, a signature or a similar text
    "history",  # The list of earlier amendments
]


class Section(BaseModel):  # One part that an answer can cite
    """One part of a document that can be cited.

    Attributes:
        label: The full paragraph, for example "(a)(3)(ii)". It is empty if there is none.
            A "?" at the start means that only the printed label is known, not its parents.
        title: The heading above this part.
        text: The words of the source in their original order. A picture is shown as
            "[Picture: name]", and the columns of a table are divided by " | ".
        kind: What this part contains.
        page: The page of the PDF file, counted from 1. Other files have no pages.
    """

    model_config = ConfigDict(frozen=True)  # A section never changes after it was read

    # Only the text is required, because many parts have no label or heading.
    label: str = ""
    title: str = ""  # The heading above the text
    text: str = Field(min_length=1)  # An empty part would be a mistake of the parser
    kind: SectionKind = "text"
    page: int | None = Field(default=None, ge=1)  # Only PDF files have pages


class Document(BaseModel):  # The common form of all eight sources
    """One rule or publication with its details and its text.

    Attributes:
        key: A name that is unique within the source. It finds the same document again.
        authority: Who published it, for example "FAA". Authorities are never mixed.
        type: The kind of publication, for example "regulation" or "AD".
        identifier: The name that is used in a citation, for example "14 CFR 91.213".
        title: The title in the words of the source.
        legal_status: What the document means for an airline.
        status: The state that the source reports.
        revision: The edition, revision or amendment in the words of the source.
        issue_date: The day of publication. It is None if the source does not give it.
        start_date: The first day on which the document applies. None means unknown.
        end_date: The first day on which it no longer applies.
        applicability: The aircraft or engines, in the original words.
        complete: False if ARIP has only the details or not the whole text.
        details: Further facts, such as the part and subpart.
        replaces: Identifiers of documents that this one replaces.
        problems: Points that a person must check. They go to the review list.
        sections: The text in its original order.
    """

    # A wrong field name in the code is an error instead of a lost value.
    model_config = ConfigDict(extra="forbid")

    # These fields identify the document. An empty one could not be cited.
    key: str = Field(min_length=1)
    authority: str = Field(min_length=1)  # For example "DGCA"
    type: str = Field(min_length=1)  # For example "CAR"
    identifier: str = Field(min_length=1)  # For example "14 CFR 91.213"
    title: str  # It can be empty, because a few sources have a text without a title
    legal_status: LegalStatus  # It decides how an answer may describe the text
    # Everything below can be missing in a source. A missing date is never guessed.
    status: Status = "active"
    revision: str = ""  # For example "Rev 7"
    issue_date: date | None = None  # The day of publication
    start_date: date | None = None  # The first day on which it applies
    end_date: date | None = None  # The first day on which it no longer applies
    applicability: str = ""  # The aircraft or engines
    complete: bool = True  # False if the text itself is missing
    details: dict[str, str] = Field(default_factory=dict)  # Facts that only one source has
    replaces: list[str] = Field(default_factory=list)  # The older documents
    problems: list[str] = Field(default_factory=list)  # Points for the review list
    sections: list[Section] = Field(default_factory=list)  # The text itself


class SourceFile(BaseModel):  # The proof of the origin
    """The downloaded file that a document comes from. It proves the origin.

    Attributes:
        url: The address of the download.
        path: The place inside the folder "data/raw".
        sha256: The fingerprint of the file.
        retrieved_at: The time of the download.
    """

    model_config = ConfigDict(frozen=True)  # The origin of a file never changes

    # All four facts were saved by the downloader.
    url: str
    path: str  # The place on this computer
    sha256: str  # The fingerprint shows every change of the file
    retrieved_at: str  # The time of the download
