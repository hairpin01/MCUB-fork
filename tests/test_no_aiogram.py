# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import importlib
import sys
from pathlib import Path


def test_no_aiogram_imports_in_core_or_core_inline():
    """Core and core_inline must not import aiogram anywhere."""
    repo_root = Path(__file__).resolve().parent.parent
    offenders: list[str] = []
    for folder in ("core", "core_inline"):
        for py_file in (repo_root / folder).rglob("*.py"):
            text = py_file.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith(("import aiogram", "from aiogram")):
                    offenders.append(
                        f"{py_file.relative_to(repo_root)}:{lineno}: {stripped}"
                    )
    assert not offenders, f"Unexpected aiogram imports found: {offenders}"


def test_core_inline_loads_without_aiogram():
    """Importing core_inline and core.lib.loader.inline must not pull in aiogram."""
    prefixes = ("aiogram", "core_inline", "core.lib.loader.inline")
    saved = {
        name: mod
        for name, mod in list(sys.modules.items())
        if any(name == p or name.startswith(f"{p}.") for p in prefixes)
    }
    for name in saved:
        sys.modules.pop(name, None)

    try:
        for mod_name in (
            "core.lib.loader.inline",
            "core_inline",
            "core_inline.bot",
            "core_inline.handlers",
        ):
            importlib.import_module(mod_name)
        assert "aiogram" not in sys.modules
    finally:
        for name in list(sys.modules):
            if any(name == p or name.startswith(f"{p}.") for p in prefixes):
                sys.modules.pop(name, None)
        sys.modules.update(saved)
