# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.lib.base import client as client_module
from core.lib.base.client import ClientManager
from core_inline.bot import InlineBot


class FakeBotClient:
    def __init__(self, *args, fail_start: bool = False, **kwargs):
        self.connected = False
        self.fail_start = fail_start
        self.run_event = asyncio.Event()
        self.start = AsyncMock(side_effect=self._start)
        self.get_me = AsyncMock(
            return_value=SimpleNamespace(id=42, username="managed_test_bot")
        )
        self.disconnect = AsyncMock(side_effect=self._disconnect)
        self.run_until_disconnected = AsyncMock(side_effect=self.run_event.wait)
        self.add_event_handler = MagicMock()

    async def _start(self, *, bot_token: str):
        if self.fail_start:
            raise RuntimeError("authorization failed")
        self.connected = True

    async def _disconnect(self):
        self.connected = False
        self.run_event.set()

    def is_connected(self) -> bool:
        return self.connected

    def on(self, event_filter):
        def decorator(handler):
            self.add_event_handler(handler, event_filter)
            return handler

        return decorator


class FakeInlineHandlers:
    fail_register = False

    def __init__(self, kernel, bot_client):
        self.kernel = kernel
        self.bot_client = bot_client
        self.register_handlers = AsyncMock(side_effect=self._register)
        self.close = AsyncMock()

    async def _register(self):
        if self.fail_register:
            raise RuntimeError("handler registration failed")


def make_manager(monkeypatch, *, fail_start: bool = False):
    clients = []

    def make_client(*args, **kwargs):
        client = FakeBotClient(*args, fail_start=fail_start, **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(client_module, "TelegramClient", make_client)
    monkeypatch.setattr(client_module, "open_test_session", lambda path: path)
    monkeypatch.setattr(
        "mcub_utils.utils.security.ensure_locked_after_write", lambda *args: None
    )
    monkeypatch.setattr("core_inline.handlers.InlineHandlers", FakeInlineHandlers)

    kernel = SimpleNamespace(
        test_backend=True,
        config={"test_bot_token": "123:test-token"},
        API_ID=12345,
        API_HASH="test-hash",
        logger=MagicMock(),
        bot_client=None,
        bot_command_handlers={},
        premium_user=True,
        dispatcher=None,
        handle_error=AsyncMock(),
    )
    manager = ClientManager(kernel)
    monkeypatch.setattr(manager, "_get_session_path", lambda name: "inline-test")
    monkeypatch.setattr(manager, "_invalidate_session_on_token_change", AsyncMock())
    return kernel, manager, clients


@pytest.mark.asyncio
async def test_concurrent_inline_starts_share_one_client(monkeypatch):
    kernel, manager, clients = make_manager(monkeypatch)

    first, second = await asyncio.gather(
        manager.start_inline_bot(), manager.start_inline_bot()
    )

    assert first is second
    assert first is kernel.bot_client
    assert len(clients) == 1
    clients[0].start.assert_awaited_once_with(bot_token="123:test-token")

    await manager.stop_inline_bot()
    assert kernel.bot_client is None
    clients[0].disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_inline_start_failure_disconnects_partial_client(monkeypatch):
    kernel, manager, clients = make_manager(monkeypatch, fail_start=True)

    assert await manager.start_inline_bot() is None

    assert len(clients) == 1
    clients[0].disconnect.assert_awaited_once()
    assert kernel.bot_client is None
    assert manager._inline_bot_client is None


@pytest.mark.asyncio
async def test_inline_start_without_token_does_not_create_client(monkeypatch):
    kernel, manager, clients = make_manager(monkeypatch)
    kernel.config.clear()

    assert await manager.start_inline_bot() is None
    assert clients == []


@pytest.mark.asyncio
async def test_handler_registration_failure_disconnects_partial_client(monkeypatch):
    kernel, manager, clients = make_manager(monkeypatch)
    FakeInlineHandlers.fail_register = True
    try:
        assert await manager.start_inline_bot() is None
    finally:
        FakeInlineHandlers.fail_register = False

    assert len(clients) == 1
    clients[0].disconnect.assert_awaited_once()
    assert kernel.bot_client is None
    assert manager._inline_handlers is None


@pytest.mark.asyncio
async def test_inline_bot_delegates_start_and_stop_to_kernel_manager():
    bot_client = SimpleNamespace()
    kernel = SimpleNamespace(
        config={"inline_bot_token": "123:token"},
        inline_bot_username="managed_test_bot",
        start_inline_bot=AsyncMock(return_value=bot_client),
        stop_inline_bot=AsyncMock(),
        logger=MagicMock(),
    )
    inline_bot = InlineBot(kernel)

    assert await inline_bot.start_bot() is bot_client
    assert inline_bot.bot_client is bot_client
    assert inline_bot.username == "managed_test_bot"
    kernel.start_inline_bot.assert_awaited_once_with()

    await inline_bot.stop_bot()
    kernel.stop_inline_bot.assert_awaited_once_with()
