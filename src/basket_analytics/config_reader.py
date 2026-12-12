"""Reading the configuration file: the TOML document and the typed keys of its tables.

:func:`read_toml` turns every way the file can fail to be read into a
:class:`~basket_analytics.exceptions.ConfigError`, and :class:`SectionReader` checks the type
and range of each key of one table, naming the key in every error.
:mod:`basket_analytics.config` builds the settings from them.
"""

import math
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from basket_analytics.exceptions import ConfigError, InvalidInputError
from basket_analytics.validation import check_date_format

NUL = "\x00"
"""A character TOML can hold (as ``\\u0000``) but no file system accepts in a path."""


def read_toml(source: Path) -> dict[str, object]:
    """Read the configuration file as a TOML document.

    TOML files are UTF-8. :mod:`tomllib` raises :class:`UnicodeDecodeError` for any other
    encoding, such as the UTF-16 that Windows Notepad writes when "Unicode" is chosen.

    Raises:
        ConfigError: If the file cannot be read, is not UTF-8 or is not valid TOML.
    """
    try:
        with source.open("rb") as handle:
            return tomllib.load(handle)
    except OSError as error:
        raise ConfigError(f"Cannot read configuration file {source}: {error.strerror}") from error
    except UnicodeDecodeError as error:
        raise ConfigError(
            f"Configuration file {source} is not valid text: it must be saved as UTF-8 "
            f"({error.reason} at byte {error.start})."
        ) from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"Configuration file {source} is not valid TOML: {error}") from error


class SectionReader:
    """Reads and type-checks the keys of one TOML table, naming the key in every error."""

    def __init__(self, document: Mapping[str, object], name: str, source: Path) -> None:
        """Take the table ``name`` of ``document``, read from ``source``.

        Raises:
            ConfigError: If the table is missing or is not a table.
        """
        table = document.get(name)
        if table is None:
            raise ConfigError(f"Missing required section '{name}' in {source}")
        if not isinstance(table, dict):
            raise ConfigError(f"Setting '{name}' in {source} must be a table")
        self._table = cast("dict[str, object]", table)
        self._name = name
        self._source = source

    def _value(self, key: str) -> object:
        if key not in self._table:
            raise ConfigError(f"Missing required key '{self._name}.{key}' in {self._source}")
        return self._table[key]

    def _invalid(self, key: str, expected: str) -> ConfigError:
        found = self._table[key]
        return ConfigError(
            f"Setting '{self._name}.{key}' in {self._source} must be {expected}, got {found!r}"
        )

    def read_string(self, key: str) -> str:
        """Return a non-empty string setting."""
        value = self._value(key)
        if not isinstance(value, str) or not value:
            raise self._invalid(key, "a non-empty string")
        return value

    def read_path(self, key: str) -> Path:
        """Return a path setting, resolved against the configuration file's directory.

        A path holding a NUL character is refused here, rather than failing with
        ``ValueError`` wherever the file is first opened.
        """
        value = self.read_string(key)
        if NUL in value:
            raise self._invalid(key, "a file path without a NUL character")
        return self._source.parent / value

    def read_string_list(self, key: str) -> tuple[str, ...]:
        """Return a non-empty list of non-empty strings."""
        value = self._value(key)
        if not isinstance(value, list) or not value:
            raise self._invalid(key, "a non-empty list of strings")
        items = cast("list[object]", value)
        if not all(isinstance(item, str) and item for item in items):
            raise self._invalid(key, "a non-empty list of strings")
        return tuple(cast("list[str]", items))

    def read_positive_int(self, key: str) -> int:
        """Return a whole number greater than zero."""
        value = self._value(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise self._invalid(key, "a whole number greater than zero")
        return value

    def read_bounded_int(self, key: str, maximum: int, minimum: int = 1) -> int:
        """Return a whole number from ``minimum`` to ``maximum``."""
        value = self._value(key)
        if not _whole_number_in(value, minimum, maximum):
            raise self._invalid(key, f"a whole number from {minimum:,} to {maximum:,}")
        return cast("int", value)

    def read_bounded_int_list(self, key: str, maximum: int) -> tuple[int, ...]:
        """Return a non-empty list of whole numbers from 1 to ``maximum``."""
        value = self._value(key)
        expected = f"a non-empty list of whole numbers from 1 to {maximum:,}"
        if not isinstance(value, list) or not value:
            raise self._invalid(key, expected)
        items = cast("list[object]", value)
        if not all(_whole_number_in(item, 1, maximum) for item in items):
            raise self._invalid(key, expected)
        return tuple(cast("list[int]", items))

    def read_non_negative_int(self, key: str) -> int:
        """Return a whole number of zero or more."""
        value = self._value(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise self._invalid(key, "a whole number of zero or more")
        return value

    def read_positive_number(self, key: str) -> float:
        """Return a finite number (whole or fractional) greater than zero.

        TOML allows ``nan`` and ``inf``; both are rejected.
        """
        value = self._value(key)
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
            or value <= 0
        ):
            raise self._invalid(key, "a finite number greater than zero")
        return float(value)

    def read_date_format(self, key: str) -> str:
        """Return a ``strptime`` format that writes and reads back a whole calendar date."""
        value = self.read_string(key)
        try:
            check_date_format(value)
        except InvalidInputError as error:
            expected = "a date format with day, month and year, such as %d-%m-%Y"
            raise self._invalid(key, expected) from error
        return value

    def read_column_names(self, key: str, required: tuple[str, ...]) -> tuple[str, ...]:
        """Return a list of column names that includes every name in ``required``."""
        value = self.read_string_list(key)
        if not set(required) <= set(value):
            names = ", ".join(repr(name) for name in required[:-1])
            raise self._invalid(key, f"a list that includes {names} and {required[-1]!r}")
        return value

    def read_choice(self, key: str, choices: tuple[str, ...]) -> str:
        """Return a string setting that must be one of ``choices``."""
        value = self.read_string(key)
        if value not in choices:
            raise self._invalid(key, "one of " + ", ".join(choices))
        return value


def _whole_number_in(value: object, minimum: int, maximum: int) -> bool:
    """Whether ``value`` is a whole number (not a boolean) from ``minimum`` to ``maximum``."""
    return isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum
