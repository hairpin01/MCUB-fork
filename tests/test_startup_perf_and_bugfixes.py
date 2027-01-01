# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import asyncio
import importlib
import importlib.metadata
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.lib.mixin.dependency_manager_mixin import DependencyManagerMixin
from core.lib.mixin.module_detector_mixin import ModuleDetectorMixin
from core.version import VersionManager


def test_core_inline_and_kernel_imports_do_not_eagerly_load_aiogram():
    """Importing core_inline and core.lib.loader.inline must not import aiogram."""
    prefixes = ("aiogram", "core_inline", "core.lib.loader.inline")
    saved = {
        name: mod
        for name, mod in list(sys.modules.items())
        if name == "aiogram"
        or name.startswith("aiogram.")
        or name == "core_inline"
        or name.startswith("core_inline.")
        or name == "core.lib.loader.inline"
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

        # Exercise the Telethon query path without aiogram.
        handlers_mod = sys.modules["core_inline.handlers"]
        handler = object.__new__(handlers_mod.InlineHandlers)
        event = SimpleNamespace(query=SimpleNamespace(query_id=123))
        assert handler._inline_query_dedup_key(event, "test") == "123"
        assert "aiogram" not in sys.modules
    finally:
        for name in list(sys.modules):
            if any(name == p or name.startswith(f"{p}.") for p in prefixes):
                sys.modules.pop(name, None)
        sys.modules.update(saved)


def test_is_dep_installed_recognizes_distribution_names():
    """_is_dep_installed must recognize installed distributions whose pip name differs from import name."""

    class _DummyDeps(DependencyManagerMixin):
        def __init__(self) -> None:
            self.k = SimpleNamespace(logger=MagicMock())
            super().__init__()

    mgr = _DummyDeps()

    fake_dist = MagicMock()
    fake_dist.read_text.return_value = "custom_import_mod\n"

    def _fake_find_spec(name: str):
        return object() if name in {"PIL", "custom_import_mod"} else None

    with (
        patch("importlib.util.find_spec", side_effect=_fake_find_spec),
        patch(
            "importlib.metadata.distribution",
            side_effect=lambda name: (
                fake_dist
                if name == "some-custom-dist"
                else (_ for _ in ()).throw(
                    importlib.metadata.PackageNotFoundError(name)
                )
            ),
        ),
    ):
        assert mgr._is_dep_installed("Pillow") is True
        assert mgr._is_dep_installed("some-custom-dist") is True
        assert mgr._is_dep_installed("definitely-not-installed-pkg-xyz") is False


@pytest.mark.asyncio
async def test_save_persistent_type_cache_creates_parent_and_preserves_mtime(tmp_path):
    """save_persistent_type_cache must create parent dir and keep real file mtimes."""

    class _DummyDetector(ModuleDetectorMixin):
        def __init__(self, cache_path: Path) -> None:
            self.k = SimpleNamespace(logger=MagicMock())
            self._persistent_cache_path = str(cache_path)
            super().__init__()

    mod_file = tmp_path / "sample_mod.py"
    mod_file.write_text("# sample\n", encoding="utf-8")
    expected_mtime = os.path.getmtime(mod_file)

    cache_file = tmp_path / "nested" / "cache" / "module_type_cache.json"
    detector = _DummyDetector(cache_file)

    fake_mod = SimpleNamespace(__name__="sample_mod", __file__=str(mod_file))
    detector._cache_detection_result(fake_mod, "class")
    detector.save_persistent_type_cache()

    assert cache_file.exists()
    saved = json.loads(cache_file.read_text(encoding="utf-8"))
    assert saved["sample_mod"]["type"] == "class"
    assert saved["sample_mod"]["mtime"] == pytest.approx(expected_mtime)


@pytest.mark.asyncio
async def test_is_update_package_with_external_session_does_not_crash_or_close():
    """Passing an external aiohttp session must not raise UnboundLocalError or close it."""

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return None

        async def json(self) -> dict:
            return {"info": {"version": "2.0.0"}}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    fake_session = MagicMock()
    fake_session.get = MagicMock(return_value=_FakeResponse())
    fake_session.close = AsyncMock()

    yes, latest = await VersionManager.is_update_package(
        "Telethon-MCUB", "1.0.0", session=fake_session
    )
    assert yes is True
    assert str(latest) == "2.0.0"
    fake_session.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_log_bot_on_load_does_not_block_on_network_or_git():
    """LogBot.on_load must schedule setup_log_chat/send_startup_message in background."""
    import importlib.util

    repo_root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        "_test_log_bot_mod", repo_root / "core" / "modules" / "log_bot.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    started = asyncio.Event()
    gate = asyncio.Event()

    async def _slow_setup():
        started.set()
        await gate.wait()

    kernel = SimpleNamespace(
        config={"log_chat_id": -100123456},
        log_chat_id=None,
        logger=MagicMock(),
        Colors=MagicMock(),
    )
    inst = mod.LogBot.__new__(mod.LogBot)
    inst.kernel = kernel
    inst.log = MagicMock()
    inst.strings = MagicMock()
    inst.setup_log_chat = AsyncMock(side_effect=_slow_setup)
    inst.send_startup_message = AsyncMock()

    with patch.object(mod.ModuleBase, "on_load", new=AsyncMock()):
        await asyncio.wait_for(inst.on_load(), timeout=1.0)

    assert kernel.log_chat_id == -100123456
    await asyncio.wait_for(started.wait(), timeout=1.0)
    gate.set()
    await inst._startup_task
    inst.send_startup_message.assert_awaited_once()


def test_might_be_hikka_module_skips_native_and_detects_hikka():
    """Native MCUB modules should skip importing hikka_compat, Hikka modules should not."""
    from core.lib.mixin.user_loader_mixin import _might_be_hikka_module

    native_code = (
        "import core.lib.loader.module_base as loader\n"
        "class MyMod(loader.ModuleBase):\n"
        "    name = 'MyMod'\n"
    )
    hikka_code = (
        "from .. import loader, utils\n"
        "@loader.tds\n"
        "class HikkaMod(loader.Module):\n"
        "    pass\n"
    )
    assert _might_be_hikka_module(native_code) is False
    assert _might_be_hikka_module(hikka_code) is True


@pytest.mark.asyncio
async def test_package_timeout_retries_once_and_recovers():
    session = MagicMock()
    response = MagicMock()
    response.json = AsyncMock(return_value={"info": {"version": "2.0"}})
    request = MagicMock()
    request.__aenter__.return_value = response
    session.get.side_effect = [TimeoutError(), request]
    available, version = await VersionManager.is_update_package(
        "Telethon-MCUB", "1.0", session=session
    )
    assert available and str(version) == "2.0"
    assert session.get.call_count == 2
    session.close.assert_not_called()


@pytest.mark.asyncio
async def test_package_timeout_returns_last_error():
    session = MagicMock()
    last_error = TimeoutError("still offline")
    session.get.side_effect = [TimeoutError(), last_error]
    assert await VersionManager.is_update_package(
        "Telethon-MCUB", "1.0", session=session
    ) == (False, last_error)
    assert session.get.call_count == 2


@pytest.mark.asyncio
async def test_package_check_cancellation_is_immediate():
    session = MagicMock()
    session.get.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await VersionManager.is_update_package("Telethon-MCUB", "1.0", session=session)
    session.get.assert_called_once()
