# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

from typing import Any

from .api import CodeInline, InlineButton, InlineKeyboard, code_inline

__all__ = [
    "CodeInline",
    "InlineBot",
    "InlineButton",
    "InlineHandlers",
    "InlineKeyboard",
    "code_inline",
]


def __getattr__(name: str) -> Any:
    if name == "InlineBot":
        from .bot import InlineBot

        globals()["InlineBot"] = InlineBot
        return InlineBot
    if name == "InlineHandlers":
        from .handlers import InlineHandlers

        globals()["InlineHandlers"] = InlineHandlers
        return InlineHandlers
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
