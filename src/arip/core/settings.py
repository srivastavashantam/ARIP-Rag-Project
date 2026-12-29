"""Settings of ARIP, read from the environment and the ``.env`` file."""

from pathlib import Path
from typing import Literal

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from arip.core.exceptions import ConfigurationError
from arip.core.logger import DEFAULT_LOG_DIR


# BaseSettings fills each field from the environment or .env and checks its type.
class Settings(BaseSettings):
    """Every setting that ARIP uses, with its type and default value.

    A value in the environment has priority over the same value in ``.env``.
    Use ``load_settings`` instead of creating this class directly.

    Attributes:
        log_level: The lowest level to show. Set with ``ARIP_LOG_LEVEL``.
        log_dir: The folder for the log file. Set with ``ARIP_LOG_DIR``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",  # Read from the folder where the program is started
        env_file_encoding="utf-8",
        env_prefix="ARIP_",  # Avoids a clash with settings of other programs
        extra="ignore",  # .env can also hold keys for other tools
        frozen=True,  # Settings cannot change while ARIP is running
    )

    # Only these names are accepted, so a spelling mistake is found at the start.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    # The text from .env is changed into a Path, which works on every system.
    log_dir: Path = DEFAULT_LOG_DIR


def load_settings() -> Settings:
    """Read and check the settings.

    Call this once when a program starts, before ``configure_logging``.

    Returns:
        The checked settings.

    Raises:
        ConfigurationError: If a setting is missing or not valid.

    Example:
        >>> settings = load_settings()
        >>> configure_logging(settings.log_level, settings.log_dir)
    """
    # Reading and checking happen together, when the object is created.
    try:
        return Settings()  # All values are correct
    except ValidationError as error:
        # Give the names as they are written in .env, for example ARIP_LOG_LEVEL.
        names = ", ".join(f"ARIP_{item['loc'][0]}".upper() for item in error.errors())
        # "from None" hides the pydantic error, because it shows the wrong value,
        # and that value could be a secret.
        raise ConfigurationError(f"Missing or wrong settings: {names}. See .env.example") from None
