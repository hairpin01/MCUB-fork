# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import random
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse

ConfigAllowedTypes = tuple | list | str | int | float | bool | None

try:
    import emoji as _emoji_pkg

    ALLOWED_EMOJIS: set[str] = set(getattr(_emoji_pkg, "EMOJI_DATA", {}).keys())
except ImportError:
    ALLOWED_EMOJIS = set()

try:
    import grapheme as _grapheme_pkg
except ImportError:
    _grapheme_pkg = None


def _split_graphemes(text: str) -> list[str]:
    if _grapheme_pkg is not None:
        return list(_grapheme_pkg.graphemes(text))
    # Fallback cluster splitter handling regional flags, skin-tone modifiers, VS16, and ZWJ.
    clusters: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        end = i + 1
        if 0x1F1E6 <= ord(ch) <= 0x1F1FF and end < n and 0x1F1E6 <= ord(text[end]) <= 0x1F1FF:
            end += 1
        while end < n:
            nxt = ord(text[end])
            if nxt in (0xFE0E, 0xFE0F, 0x20E3) or 0x1F3FB <= nxt <= 0x1F3FF:
                end += 1
            elif nxt == 0x200D and end + 1 < n:
                end += 2
            else:
                break
        clusters.append(text[i:end])
        i = end
    return clusters


def _is_emoji_cluster(cluster: str) -> bool:
    if ALLOWED_EMOJIS:
        return cluster in ALLOWED_EMOJIS
    if not cluster:
        return False
    first = ord(cluster[0])
    return (
        first >= 0x2600
        and not (0x2800 <= first <= 0x28FF)
    ) or ("\ufe0f" in cluster) or ("\u200d" in cluster)


class ValidationError(Exception):
    pass


class LocalizedText(str):
    """English text that can also carry localized translations."""

    translations: dict[str, str]


class Validator:
    secret = False

    def __init__(self, doc: Any = None, internal_id: str | None = None):
        self.doc = doc or {"en": ""}
        self.internal_id = internal_id or type(self).__name__

    def validate(self, value: Any) -> Any:
        return value


class Boolean(Validator):
    _TRUE_VALUES = frozenset(
        ("True", "true", "1", 1, True, "yes", "Yes", "on", "On", "y", "Y")
    )
    _FALSE_VALUES = frozenset(
        ("False", "false", "0", 0, False, "no", "No", "off", "Off", "n", "N")
    )
    _ALL_VALUES = _TRUE_VALUES | _FALSE_VALUES

    def __init__(self):
        super().__init__({"en": "boolean value"}, "Boolean")

    def validate(self, value: Any) -> bool:
        if value not in self._ALL_VALUES:
            raise ValidationError("Passed value must be a boolean")
        return value in self._TRUE_VALUES


class Integer(Validator):
    def __init__(self, *, digits=None, minimum=None, maximum=None):
        super().__init__({"en": "integer value"}, "Integer")
        self.digits = digits
        self.minimum = minimum
        self.maximum = maximum

    def validate(self, value: Any) -> int:
        try:
            value = int(str(value).strip())
        except (TypeError, ValueError):
            raise ValidationError(f"Passed value ({value}) must be a number")

        if self.minimum is not None and value < self.minimum:
            raise ValidationError(f"Passed value ({value}) is lower than minimum one")
        if self.maximum is not None and value > self.maximum:
            raise ValidationError(f"Passed value ({value}) is greater than maximum one")
        if self.digits is not None and len(str(abs(value))) != self.digits:
            raise ValidationError(f"The length of passed value ({value}) is incorrect")

        return value


class Float(Validator):
    def __init__(self, minimum: float | None = None, maximum: float | None = None):
        super().__init__({"en": "float value"}, "Float")
        self.minimum = minimum
        self.maximum = maximum

    def validate(self, value: Any) -> float:
        try:
            value = float(str(value).strip().replace(",", "."))
        except (TypeError, ValueError):
            raise ValidationError(f"Passed value ({value}) must be a float")

        if self.minimum is not None and value < self.minimum:
            raise ValidationError(f"Passed value ({value}) is lower than minimum one")
        if self.maximum is not None and value > self.maximum:
            raise ValidationError(f"Passed value ({value}) is greater than maximum one")

        return value


class String(Validator):
    def __init__(
        self,
        length: int | None = None,
        min_len: int | None = None,
        max_len: int | None = None,
    ):
        super().__init__({"en": "string value"}, "String")
        self.length = length
        self.min_len = min_len
        self.max_len = max_len

    def validate(self, value: Any) -> str:
        value = "" if value is None else str(value)
        cluster_len = len(_split_graphemes(value))
        if self.length is not None and cluster_len != self.length:
            raise ValidationError(
                f"Passed value length must be exactly {self.length}"
            )
        if self.min_len is not None and cluster_len < self.min_len:
            raise ValidationError(
                f"Passed value is shorter than minimum length {self.min_len}"
            )
        if self.max_len is not None and cluster_len > self.max_len:
            raise ValidationError(
                f"Passed value is longer than maximum length {self.max_len}"
            )
        return value


class Choice(Validator):
    def __init__(self, possible_values: list, /):
        super().__init__({"en": "one of allowed values"}, "Choice")
        self.possible_values = list(possible_values)
        self.choices = self.possible_values

        def _choice_validator(value: Any) -> Any:
            if value not in self.possible_values:
                for possible in self.possible_values:
                    if str(possible) == str(value):
                        return possible
                raise ValidationError(
                    f"Passed value ({value}) is not one of the following: "
                    f"{' / '.join(map(str, self.possible_values))}"
                )
            return value

        _choice_validator.keywords = {"possible_values": self.possible_values}
        self.validate = _choice_validator


class MultiChoice(Validator):
    def __init__(self, possible_values: list, /):
        super().__init__({"en": "multiple allowed values"}, "MultiChoice")
        self.possible_values = list(possible_values)
        self.choices = self.possible_values

        def _multichoice_validator(value: Any) -> list:
            if not isinstance(value, (list, tuple, set)):
                value = [value]

            result = []
            for item in value:
                matched = item
                if item not in self.possible_values:
                    matches = [
                        possible
                        for possible in self.possible_values
                        if str(possible) == str(item)
                    ]
                    if not matches:
                        raise ValidationError(
                            f"One of passed values ({item}) is not one of the following: "
                            f"{' / '.join(map(str, self.possible_values))}"
                        )
                    matched = matches[0]
                if matched not in result:
                    result.append(matched)
            return result

        _multichoice_validator.keywords = {"possible_values": self.possible_values}
        self.validate = _multichoice_validator


class Series(Validator):
    def __init__(
        self,
        first: Validator | str | None = None,
        min_len: int | None = None,
        max_len: int | None = None,
        fixed_len: int | None = None,
        *,
        separator: str = ",",
        validator: Validator | None = None,
    ):
        super().__init__({"en": "series value"}, "Series")
        # Support Heroku's positional ``Series(validator, min_len, max_len, fixed_len)``
        # as well as legacy ``Series(";", validator=...)`` and ``Series(separator=";")``.
        if isinstance(first, str):
            separator = first
        elif first is not None:
            validator = first
        self.separator = separator
        self.min_len = min_len
        self.max_len = max_len
        self.fixed_len = fixed_len
        self.validator = validator

    def validate(self, value: Any) -> list:
        if isinstance(value, str):
            result = [item.strip() for item in value.split(self.separator)]
            result = [item for item in result if item]
        elif isinstance(value, Iterable) and not isinstance(value, (bytes, dict)):
            result = list(value)
        else:
            raise ValidationError("Passed value must be list-like")

        if self.min_len is not None and len(result) < self.min_len:
            raise ValidationError("Passed value contains less items than required")
        if self.max_len is not None and len(result) > self.max_len:
            raise ValidationError("Passed value contains more items than allowed")
        if self.fixed_len is not None and len(result) != self.fixed_len:
            raise ValidationError(
                f"Passed value must contain exactly {self.fixed_len} items"
            )

        if self.validator:
            validated = []
            for item in result:
                validated.append(self.validator.validate(item))
            result = validated

        return result


class RegExp(Validator):
    def __init__(self, pattern: str, flags: int = 0, description: Any = None):
        super().__init__(description or {"en": "regexp value"}, "RegExp")
        self.pattern = pattern
        self._compiled = re.compile(pattern, flags)

    def validate(self, value: Any) -> str:
        value = "" if value is None else str(value)
        if not self._compiled.match(value):
            raise ValidationError(
                f"Passed value ({value}) must follow pattern {self.pattern}"
            )
        return value


class Link(Validator):
    def __init__(self):
        super().__init__({"en": "url value"}, "Link")

    def validate(self, value: Any) -> str:
        value = "" if value is None else str(value).strip()
        try:
            parsed = urlparse(value)
        except Exception:
            parsed = None

        if not parsed or not parsed.scheme or not parsed.netloc:
            raise ValidationError(f"Passed value ({value}) is not a valid URL")
        return value


class Hidden(Validator):
    secret = True

    def __init__(self, validator: Validator | None = None):
        super().__init__({"en": "hidden value"}, "Hidden")
        self.validator = validator

    def validate(self, value: Any) -> Any:
        if self.validator:
            return self.validator.validate(value)
        return value


class TelegramID(Integer):
    def __init__(self, *, allow_zero: bool = False):
        super().__init__()
        self.internal_id = "TelegramID"
        self.allow_zero = allow_zero

    def validate(self, value: Any) -> int:
        raw = str(value).strip()
        if raw.startswith("-100") and len(raw) > 4 and raw[4:].isdigit():
            raw = raw[4:]
        value = super().validate(raw)
        if value == 0 and not self.allow_zero:
            raise ValidationError("Telegram ID cannot be zero")
        if value < 0 or value > 2**64 - 1:
            raise ValidationError(f"Passed value ({value}) is not a valid Telegram ID")
        return value


class EntityLike(RegExp):
    _ENTITY_PATTERN = (
        r"^(?:-?\d+|(?:@|https?://t\.me/)?"
        r"(?:[a-zA-Z0-9_]{5,32}|[a-zA-Z0-9_]{1,32}\?[a-zA-Z0-9_]{1,32}))$"
    )

    def __init__(self):
        super().__init__(self._ENTITY_PATTERN, description={"en": "entity-like value"})
        self.internal_id = "EntityLike"

    def validate(self, value: Any) -> str | int:
        raw = super().validate(value).strip()
        if raw.lstrip("-").isdigit():
            if raw.startswith("-100") and len(raw) > 4:
                raw = raw[4:]
            return int(raw)
        raw = re.sub(r"^https?://t\.me/", "", raw)
        if not raw.startswith("@"):
            raw = f"@{raw}"
        return raw


class NoneType(Validator):
    def __init__(self):
        super().__init__({"en": "null value"}, "NoneType")

    def validate(self, value: Any) -> None:
        if value not in (None, "", "None", "none", "null"):
            raise ValidationError(f"Passed value ({value}) is not None")
        return None


class Union(Validator):
    def __init__(self, *validators: Validator):
        super().__init__({"en": "union value"}, "Union")
        self.validators = validators

    def validate(self, value: Any) -> Any:
        for validator in self.validators:
            try:
                return validator.validate(value)
            except ValidationError:
                continue
        raise ValidationError(f"Passed value ({value}) is not valid")


class Emoji(Validator):
    def __init__(
        self,
        length: int | None = None,
        min_len: int | None = None,
        max_len: int | None = None,
    ):
        super().__init__({"en": "emoji value"}, "Emoji")
        self.length = length
        self.min_len = min_len
        self.max_len = max_len

    def validate(self, value: Any) -> str:
        value = "" if value is None else str(value)
        clusters = _split_graphemes(value)
        count = len(clusters)
        if count == 0:
            raise ValidationError("Passed value must contain at least one emoji")
        if self.length is not None and count != self.length:
            raise ValidationError(
                f"Passed value ({value}) is not {self.length} emojis long"
            )
        if self.min_len is not None and count < self.min_len:
            raise ValidationError(
                f"Passed value ({value}) has fewer than {self.min_len} emojis"
            )
        if self.max_len is not None and count > self.max_len:
            raise ValidationError(
                f"Passed value ({value}) has more than {self.max_len} emojis"
            )
        if any(not _is_emoji_cluster(cluster) for cluster in clusters):
            raise ValidationError(f"Passed value ({value}) is not a valid emoji")
        return value


class RandomLinkList(list):
    def random(self) -> str | None:
        return random.choice(self) if self else None  # nosec B311

    def __str__(self) -> str:
        return str(random.choice(self)) if self else ""  # nosec B311

    def __bytes__(self) -> bytes:
        return str(self).encode("utf-8")


class RandomLink(Series):
    def __init__(self):
        super().__init__(validator=Link(), min_len=1)
        self.internal_id = "RandomLink"

    def validate(self, value: Any) -> RandomLinkList:
        return RandomLinkList(super().validate(value))


class validators:
    ALLOWED_EMOJIS = ALLOWED_EMOJIS
    ConfigAllowedTypes = ConfigAllowedTypes
    LocalizedText = LocalizedText
    ValidationError = ValidationError
    Validator = Validator
    Boolean = Boolean
    Integer = Integer
    Float = Float
    String = String
    Choice = Choice
    MultiChoice = MultiChoice
    Series = Series
    RegExp = RegExp
    Link = Link
    Hidden = Hidden
    TelegramID = TelegramID
    EntityLike = EntityLike
    NoneType = NoneType
    Union = Union
    Emoji = Emoji
    RandomLinkList = RandomLinkList
    RandomLink = RandomLink
