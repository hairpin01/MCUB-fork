# SPDX-License-Identifier: MIT
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telethon.tl.types import InputBotInlineMessageID64, UpdateBotInlineSend

from core.lib.loader.hikka_compat.runtime import InlineProxy
from core.lib.time.cache import TTLCache
from core.lib.utils.cache_purger import purge_caches
from core_inline.handlers import InlineHandlers


@pytest.fixture
def kernel():
    return SimpleNamespace(
        logger=MagicMock(),
        inline_callback_map={},
        _inline_cb_lock=threading.Lock(),
        bot_client=SimpleNamespace(edit_message=AsyncMock(return_value=True)),
        client=None,
        cache=TTLCache(),
    )


@pytest.mark.asyncio
async def test_inline_send_stores_raw_message_id_and_resolves_waiter(kernel):
    from telethon import events

    from core_inline.handlers import InlineHandlers, register_inline_id_waiter

    handlers = []
    client = AsyncMock()

    def on(event_builder):
        def register(handler):
            handlers.append((event_builder, handler))
            return handler

        return register

    client.on = on
    kernel.bot_client = client
    kernel.cache.set(
        "form_test", {"_ttl": 30, "_inline_placeholder": True}, ttl=30
    )
    inline_handlers = InlineHandlers.__new__(InlineHandlers)
    inline_handlers.kernel = kernel
    inline_handlers.bot_client = client
    inline_handlers._setup_inline_send_handler()

    event = events.InlineSend.Event(
        UpdateBotInlineSend(
            user_id=123,
            query="form_test",
            id="result_1",
            msg_id=InputBotInlineMessageID64(2, 3, 4, 5),
        )
    )
    handler = handlers[0][1]
    waiter = register_inline_id_waiter(kernel, "form_test")
    await handler(event)

    assert kernel.cache.get("form_test")["inline_message_id"] is event.msg_id
    assert await waiter is event.msg_id
    request = client.await_args.args[0]
    assert request.id is event.msg_id
    assert request.reply_markup.rows == []


@pytest.mark.asyncio
async def test_clear_inline_form_placeholder_sends_empty_markup(kernel):
    from core_inline.handlers import clear_inline_form_placeholder

    client = AsyncMock()
    kernel.bot_client = client
    inline_message_id = InputBotInlineMessageID64(2, 3, 4, 5)

    await clear_inline_form_placeholder(kernel, inline_message_id)

    request = client.await_args.args[0]
    assert request.id is inline_message_id
    assert request.reply_markup.rows == []


@pytest.mark.asyncio
async def test_input_edits_original_panel_after_callback(kernel):
    proxy = InlineProxy(kernel)
    proxy._register_unit("panel", {"chat": 1, "message_id": 2, "ttl": 600})
    proxy._current_form_ttl = 5
    captured = {}

    def register(func, **kwargs):
        captured["submit"] = func
        captured["ttl"] = kwargs["ttl"]
        return "input"

    kernel.register = SimpleNamespace(inline_temp=register)

    async def submit(call, text):
        await call.inline_manager._edit_unit(
            text, unit_id=call.unit_id, inline_message_id=call.inline_message_id
        )

    async def open_panel(call):
        await proxy._edit_unit(
            "prompt",
            unit_id=call.unit_id,
            reply_markup=[[{"text": "Edit", "input": "hint", "handler": submit}]],
        )

    token = proxy._register_hikka_callback_button(
        {"callback": open_panel}, unit_id="panel"
    )
    address = InputBotInlineMessageID64(2, 3, 4, 5)
    event = SimpleNamespace(
        query=SimpleNamespace(msg_id=address, query_id=123), answer=AsyncMock()
    )
    await kernel.inline_callback_map[token]["handler"](event)
    event.answer.assert_awaited_once()
    button = kernel.bot_client.edit_message.await_args.kwargs["buttons"][0][0]
    assert button.type.query == "input "
    assert captured["ttl"] == 600
    await captured["submit"](SimpleNamespace(msg_id=None, user_id=1), "changed")
    assert kernel.bot_client.edit_message.await_args.args == (address, "changed")


@pytest.mark.asyncio
async def test_failed_edit_preserves_visible_buttons(kernel):
    proxy = InlineProxy(kernel)
    proxy._register_unit("panel", {"chat": 1, "message_id": 2, "text": "old"})
    old = proxy._register_hikka_callback_button(
        {"callback": AsyncMock()}, unit_id="panel"
    )
    kernel.bot_client.edit_message.side_effect = RuntimeError()
    assert not await proxy._edit_unit(
        "new",
        unit_id="panel",
        reply_markup=[[{"text": "Next", "callback": AsyncMock()}]],
    )
    assert proxy._units["panel"]["text"] == "old"
    assert list(kernel.inline_callback_map) == [old]
    assert list(proxy._custom_map) == [old]


def test_cache_purge_keeps_live_forms_and_expires_old_ones(kernel, monkeypatch):
    proxy = InlineProxy(kernel)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    kernel.cache.set("inline_temp_input", True, ttl=90)
    kernel.cache.set("form_abc", True, ttl=90)
    kernel.cache.set("unrelated", True)
    proxy._register_unit("panel", {"ttl": 90, "expires_at": now + 90})
    token = proxy._register_hikka_callback_button(
        {"callback": AsyncMock()}, unit_id="panel"
    )
    now += 60
    purge_caches(kernel)
    assert kernel.cache.get("unrelated") is None
    assert kernel.cache.get("inline_temp_input")
    assert kernel.cache.get("form_abc")
    assert token in kernel.inline_callback_map
    assert "panel" in proxy._units
    now += 31
    purge_caches(kernel)
    assert token not in kernel.inline_callback_map
    assert "panel" not in proxy._units
    assert not kernel.cache.get("inline_temp_input")


@pytest.mark.asyncio
async def test_cleanup_of_expired_input_keeps_later_handlers(kernel):
    handlers = InlineHandlers.__new__(InlineHandlers)
    handlers.kernel = kernel
    kernel._inline_temp_map = {
        "old": {"expires_at": time.time() - 10},
        "live": {"expires_at": time.time() + 60},
    }
    kernel._inline_temp_uuids = ["old", "live"]
    kernel.cache.set("inline_temp_old", True)
    assert handlers._cleanup_inline_temp() == 1
    assert kernel._inline_temp_uuids == ["live"]
    assert kernel.cache.get("inline_temp_old") is None
