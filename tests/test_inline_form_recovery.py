"""Regression tests for Hikka form metadata and inline Bot API reconnects."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from core.lib.loader.hikka_compat.inline_types import BotInlineCall, InlineCall
from core.lib.loader.hikka_compat.runtime import InlineProxy
from core_inline.handlers import InlineHandlers


@pytest.mark.asyncio
async def test_game_callback_has_original_form() -> None:
    kernel = MagicMock()
    kernel._hikka_compat_inline_state = {}
    kernel.inline_callback_map = {}
    kernel._inline.inline_form = AsyncMock(
        return_value=(True, SimpleNamespace(id=777, inline_message_id="1:2:3"))
    )
    proxy = InlineProxy(kernel)
    seen = []

    async def start_game(call: InlineCall) -> None:
        seen.append(call.form["uid"])
        assert call.form["message_id"] == 777
        assert call.form["chat"] == 100
        assert call._units is proxy._units
        call.form["text"] = "changed"

    sent = await proxy.form(
        "Play",
        SimpleNamespace(chat_id=100, sender_id=12345),
        reply_markup=[
            [{"text": "Start", "callback": start_game, "data": "start_game"}]
        ],
    )
    event = SimpleNamespace(
        data=b"start_game", inline_message_id="1:2:3", sender_id=12345
    )
    await kernel.inline_callback_map["start_game"]["handler"](event)
    assert seen == [sent.form["uid"]]
    assert proxy._units[seen[0]]["text"] == "Play"


def test_bot_callback_preserves_explicit_uid() -> None:
    proxy = SimpleNamespace(_units={"form1": {"uid": "game1", "text": "Play"}})
    call = BotInlineCall(
        SimpleNamespace(data=b"move", chat_id=1, message_id=2),
        inline_proxy=proxy,
        unit_id="form1",
    )
    assert call.form["uid"] == "game1"
    assert call.form["id"] == "form1"
    assert InlineCall("expired", "missing", proxy).form == {}


@pytest.fixture
def handler(monkeypatch):
    inline = object.__new__(InlineHandlers)
    inline.kernel = MagicMock()
    monkeypatch.setattr(inline, "_get_bot_token", lambda: "test")
    monkeypatch.setattr(
        "core_inline.handlers.bot_api_base", lambda *_: "https://example.invalid"
    )
    monkeypatch.setattr("core_inline.handlers.asyncio.sleep", AsyncMock())
    return inline


def response(payload):
    request = MagicMock()
    request.__aenter__.return_value.json = AsyncMock(return_value=payload)
    return request


@pytest.mark.asyncio
async def test_reset_then_parse_error(handler):
    post = handler.kernel.session.post
    post.side_effect = [
        aiohttp.ClientConnectorError(None, ConnectionResetError()),
        response({"ok": False, "description": "Can't parse entities"}),
        response({"ok": True}),
    ]
    results = [{"input_message_content": {"parse_mode": "HTML", "message_text": "Hi"}}]
    result = await handler.answer_inline_query_custom("42", results, next_offset="abc")
    assert result["ok"]
    first, second, third = post.call_args_list
    assert first == second
    assert third.kwargs["json"]["next_offset"] == "abc"
    assert (
        "parse_mode" not in third.kwargs["json"]["results"][0]["input_message_content"]
    )
    assert results[0]["input_message_content"]["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_connector_retry_is_bounded(handler):
    post = handler.kernel.session.post
    post.side_effect = aiohttp.ClientConnectorError(None, ConnectionResetError())
    result = await handler.answer_inline_query_custom("42", [])
    assert not result["ok"]
    assert post.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [aiohttp.ClientSSLError(None, OSError()), aiohttp.ServerDisconnectedError()],
)
async def test_no_retry_after_tls_validation_or_ambiguous_request(handler, error):
    post = handler.kernel.session.post
    post.side_effect = error
    with pytest.raises(type(error)):
        await handler.answer_inline_query_custom("42", [])
    assert post.call_count == 1
