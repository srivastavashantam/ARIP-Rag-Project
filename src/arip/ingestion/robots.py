"""Read the text of a robots.txt file and decide whether ARIP may open an address."""

import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlsplit

# ARIP obeys the rules for its own name and for well-known AI programs, because the
# documents are used in an AI system. One refusal for any of these names is enough.
CHECKED_NAMES = (
    "regulation-downloader",
    "claudebot",
    "claude-user",
    "anthropic-ai",
    "gptbot",
    "chatgpt-user",
)

# Some websites also say how AI systems may use the content. These values refuse the
# way ARIP works: it saves the full text and gives parts of it to a model.
REFUSING_SIGNALS = {
    "ai-input": {"no"},  # The text must not be given to a model
    "use": {"immediate", "reference"},  # Only "full" would allow the full text
}

# Characters with a meaning in an address or in a rule. They must stay as they are.
KEEP_CHARACTERS = "/*$?&=:@!'(),;+[]~"


# One "Allow" or "Disallow" line.
@dataclass(frozen=True)
class _Rule:
    """A path pattern, and whether it is allowed."""

    pattern: str  # For example "/search" or "/*.pdf$"
    allowed: bool  # True for "Allow", False for "Disallow"

    def matches(self, path: str) -> bool:
        """Compare the pattern with the start of a path."""
        # "$" at the end means that the path must end there.
        ends_here = self.pattern.endswith("$")
        # "*" means "any characters". re.escape keeps all other characters literal.
        parts = [re.escape(part) for part in self.pattern.removesuffix("$").split("*")]
        # Join the parts again. "\Z" is the end of the text.
        expression = ".*".join(parts) + (r"\Z" if ends_here else "")
        # re.match starts at the first character, as robots.txt requires.
        return re.match(expression, path, re.DOTALL) is not None


# Everything that the file says to one program name.
@dataclass
class _Group:
    """The rules and the content signals for one program name."""

    # default_factory gives each group its own empty list and dictionary.
    rules: list[_Rule] = field(default_factory=list)
    signals: dict[str, str] = field(default_factory=dict)  # For example {"ai-train": "no"}


# The text is read once. After that, any number of addresses can be checked.
class RobotsRules:
    r"""The rules of one website.

    Python has its own reader (``urllib.robotparser``), but it ignores every rule of
    the eCFR file, because that file has an empty line after ``User-agent``.

    Example:
        >>> rules = RobotsRules("User-agent: *\nDisallow: /search")
        >>> rules.refusal("https://www.ecfr.gov/search?q=MEL")
        "robots.txt refuses /search?q=MEL for '*' (rule: /search)"
    """

    def __init__(self, text: str) -> None:
        """Read the lines of the file.

        Args:
            text: The content of robots.txt. An empty text means: no rules.
        """
        self._groups: dict[str, _Group] = {}  # Program name -> its rules
        names: list[str] = []  # The programs to which the next rules belong
        reading_names = False  # True while "User-agent" lines follow each other

        # Some files start with an invisible mark (BOM), which would hide the first line.
        for line in text.removeprefix("\ufeff").splitlines():
            # Remove a comment, then split "Disallow: /search" at the first colon.
            key, _, value = line.split("#", 1)[0].partition(":")
            # Spaces and capital letters in the key have no meaning.
            key, value = key.strip().lower(), value.strip()

            # Several names can share one set of rules, so names are collected first.
            if key == "user-agent":
                # A name that comes after a rule starts a new set.
                if not reading_names:
                    names = []
                reading_names = True  # The next name belongs to the same set
                # "GPTBot/1.0" and "gptbot" are the same program.
                name = value.split("/")[0].strip().lower()
                names.append(name)
                # A name can appear twice in a file. Its rules are then added together.
                self._groups.setdefault(name, _Group())

            # "Disallow:" without a path refuses nothing, so an empty value is skipped.
            elif key in ("allow", "disallow"):
                reading_names = False
                # Give the rule to every program of this set.
                for name in names if value else []:
                    self._groups[name].rules.append(_Rule(_same_form(value), key == "allow"))

            # For example "Content-Signal: search=yes,ai-train=no".
            elif key == "content-signal":
                reading_names = False
                # Every program of this set gets the same signals.
                for name in names:
                    self._groups[name].signals.update(_read_signals(value))

            # Empty lines, "Sitemap" and unknown lines do not change anything.

    def refusal(self, url: str) -> str | None:
        """Say why an address must not be opened.

        Args:
            url: The full address.

        Returns:
            The reason for the log, or None if the address is allowed.
        """
        parts = urlsplit(url)  # Separates the website name from the path
        # Rules can also look at the part after "?", so it belongs to the path.
        path = _same_form((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))

        # Check each name. A name without its own rules follows the rules for "*".
        for name in CHECKED_NAMES:
            found = name if name in self._groups else "*"
            group = self._groups.get(found)  # None if "*" is missing too
            # The file has no rules for this name and none for everybody.
            if group is None:
                continue

            # The longest matching pattern wins. With the same length, "Allow" wins.
            matching = [rule for rule in group.rules if rule.matches(path)]
            # True counts as more than False, so "Allow" is the larger one of two equals.
            best = max(matching, key=lambda rule: (len(rule.pattern), rule.allowed), default=None)
            # No matching rule means that the address is allowed.
            if best is not None and not best.allowed:
                return f"robots.txt refuses {path} for '{found}' (rule: {best.pattern})"

            # The path is allowed, but the way of using the content may be refused.
            for signal, refused in REFUSING_SIGNALS.items():
                # A missing signal gives no permission and no refusal.
                if group.signals.get(signal) in refused:
                    value = group.signals[signal]
                    # Name the signal, so that a person can check it on the website.
                    return f"robots.txt limits AI use for '{found}' ({signal}={value})"

        # None of the names is refused.
        return None


def _same_form(path: str) -> str:
    """Write a path in one form, so that "%7E" and "~" are equal."""
    # First undo every "%" code, then write all of them again in the same way.
    return quote(unquote(path), safe=KEEP_CHARACTERS)


def _read_signals(value: str) -> dict[str, str]:
    """Change "search=yes, ai-train=no" into names with values."""
    signals = {}  # For example {"search": "yes"}
    # Each part between two commas is one signal.
    for part in value.lower().split(","):
        name, equals, answer = part.partition("=")
        # A part without "=" cannot be understood, so it is skipped.
        if equals:
            signals[name.strip()] = answer.strip()
    return signals  # Empty if the line had no readable signal
