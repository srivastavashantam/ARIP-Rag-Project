"""Errors that ARIP raises for its own problems."""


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
