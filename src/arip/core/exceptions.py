"""Errors that ARIP raises for its own problems."""


# The family name of all ARIP errors. Every error below is a child of this one.
class AripError(Exception):
    """Parent of every ARIP error.

    Code that catches ``AripError`` handles any known ARIP problem, while
    unexpected errors, such as a programming mistake, stay visible.
    Raise a specific child error instead of this one.
    """


# Raised while ARIP starts, so that a wrong setting stops it before any work begins.
class ConfigurationError(AripError):
    """A setting is missing or has a value that is not allowed.

    The message must name the setting, but never show its value, because the
    value could be a secret such as an API key.

    Example:
        >>> raise ConfigurationError("LOG_LEVEL is not valid")
    """


# Raised before a request is sent, so that a wrong address never leaves this computer.
class AddressNotAllowedError(AripError):
    """An address must not be opened.

    It is outside the approved websites of its source, or robots.txt refuses it.

    Example:
        >>> raise AddressNotAllowedError("Address not allowed for ecfr: http://example.com")
    """


# Raised when a file could not be saved completely, so that it is never used by mistake.
class DownloadError(AripError):
    """A file could not be downloaded or saved.

    Example:
        >>> raise DownloadError("HTTP 404: https://www.faa.gov/missing.pdf")
    """


# Raised when a downloaded file does not have the expected form. Its text is then not
# used, because a missing or wrong rule is worse than an error message.
class ParsingError(AripError):
    """A downloaded file could not be read or understood.

    Example:
        >>> raise ParsingError("No section found in ECFR-title14.xml")
    """


# Raised instead of the error of the database, so that no other part needs to know SQLite.
class StorageError(AripError):
    """Documents could not be saved or read.

    Example:
        >>> raise StorageError("data/arip.db cannot be opened")
    """
