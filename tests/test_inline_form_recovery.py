"""Regression tests for Hikka form metadata and inline Bot API reconnects."""

import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from core.lib.loader.hikka_compat.inline_types import (
    BotInlineCall,
    CompatCallbackQuery,
    InlineCall,
)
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


def _make_inline_handlers(owner_id: int) -> tuple[MagicMock, InlineHandlers]:
    kernel = MagicMock()
    kernel._hikka_compat_inline_state = {}
    kernel.inline_callback_map = {}
    kernel.callback_permissions = None
    kernel.cache = None
    kernel.handler_error = False
    kernel.should_deliver_module_event = MagicMock(return_value=True)

    async def fake_is_allow(
        call_type, call_target, user_id, context=None, *, allow_user=None
    ):
        if user_id == owner_id:
            return True
        if call_type == "button" and allow_user is not None:
            if allow_user == "all":
                return True
            if isinstance(allow_user, int):
                return user_id == allow_user
            if isinstance(allow_user, (list, tuple, set)):
                return user_id in allow_user
        return False

    kernel.is_allow = AsyncMock(side_effect=fake_is_allow)

    inline_handlers = InlineHandlers.__new__(InlineHandlers)
    inline_handlers.kernel = kernel
    inline_handlers._cb_lock = threading.Lock()
    inline_handlers._last_cleanup_time = 0.0
    inline_handlers._cleanup_interval = 300.0
    inline_handlers.lang = {"no_access": "No access", "form_expired": "Expired"}
    return kernel, inline_handlers


@pytest.mark.asyncio
async def test_disable_security_inherited_after_call_edit_for_second_player() -> None:
    """Reproduces TicTacToe: player 2 accepts and presses edited board buttons."""
    owner_id = 10001
    player2_id = 20002
    kernel, inline_handlers = _make_inline_handlers(owner_id)
    kernel._inline.inline_form = AsyncMock(
        return_value=(True, SimpleNamespace(id=777, inline_message_id="1:2:3"))
    )
    proxy = InlineProxy(kernel)
    moves: list[tuple[int, str, int, int]] = []
    board_token = ""

    async def on_cell_click(call: InlineCall, i: int, j: int, cell: str) -> None:
        moves.append((call.from_user.id, call.form["uid"], i, j))
        await call.edit(
            text=f"Moved {i},{j}",
            reply_markup=[[{"text": "❌", "callback": on_cell_click, "args": (i, j, "x")}]],
        )

    async def start_game(call: InlineCall) -> None:
        nonlocal board_token
        await call.edit(
            text="Your turn",
            reply_markup=[[{"text": " ", "callback": on_cell_click, "args": (0, 0, ".")}]],
        )
        board_token = next(
            k for k in kernel.inline_callback_map if k != "start_btn"
        )

    sent = await proxy.form(
        "Waiting for player 2",
        SimpleNamespace(chat_id=100, sender_id=owner_id),
        reply_markup={"text": "Play", "callback": start_game, "data": "start_btn"},
        ttl=15 * 60,
        disable_security=True,
    )
    # Simulate another form overwriting _current_form_ttl before player 2 clicks.
    proxy._current_form_ttl = 30

    start_event = SimpleNamespace(
        data=b"start_btn",
        inline_message_id="1:2:3",
        sender_id=player2_id,
        answer=AsyncMock(),
        edit=AsyncMock(),
    )
    await inline_handlers.process_callback_query(start_event)
    assert board_token
    board_entry = kernel.inline_callback_map[board_token]
    assert board_entry["allow_all"] is True
    assert board_entry["expires_at"] > time.time() + 600

    move_event = SimpleNamespace(
        data=board_token.encode(),
        inline_message_id="1:2:3",
        sender_id=player2_id,
        answer=AsyncMock(),
        edit=AsyncMock(),
    )
    await inline_handlers.process_callback_query(move_event)
    move_event.answer.assert_not_awaited()
    assert moves == [(player2_id, sent.form["uid"], 0, 0)]

    # Subsequent edited buttons keep allow_all=True too.
    next_tokens = [
        k for k in kernel.inline_callback_map if k not in {"start_btn", board_token}
    ]
    assert len(next_tokens) == 1
    assert kernel.inline_callback_map[next_tokens[0]]["allow_all"] is True


@pytest.mark.asyncio
async def test_always_allow_and_explicit_security_overrides_on_edit() -> None:
    owner_id = 10001
    friend_id = 20002
    stranger_id = 30003
    kernel, inline_handlers = _make_inline_handlers(owner_id)
    kernel._inline.inline_form = AsyncMock(
        return_value=(True, SimpleNamespace(id=888, inline_message_id="4:5:6"))
    )
    proxy = InlineProxy(kernel)
    clicked: list[int] = []
    next_token = ""

    async def step2(call: InlineCall) -> None:
        clicked.append(call.from_user.id)

    async def step1(call: InlineCall) -> None:
        nonlocal next_token
        await call.edit(
            text="Step 2",
            reply_markup=[[{"text": "Next", "callback": step2}]],
        )
        next_token = next(k for k in kernel.inline_callback_map if k != "step1")

    await proxy.form(
        "Step 1",
        SimpleNamespace(chat_id=100, sender_id=owner_id),
        reply_markup=[[{"text": "Go", "callback": step1, "data": "step1"}]],
        always_allow=[friend_id],
    )

    ev1 = SimpleNamespace(
        data=b"step1",
        inline_message_id="4:5:6",
        sender_id=friend_id,
        answer=AsyncMock(),
        edit=AsyncMock(),
    )
    await inline_handlers.process_callback_query(ev1)
    assert next_token

    stranger_ev = SimpleNamespace(
        data=next_token.encode(),
        inline_message_id="4:5:6",
        sender_id=stranger_id,
        answer=AsyncMock(),
        edit=AsyncMock(),
    )
    await inline_handlers.process_callback_query(stranger_ev)
    stranger_ev.answer.assert_awaited_once_with("No access", alert=False)
    assert clicked == []

    friend_ev = SimpleNamespace(
        data=next_token.encode(),
        inline_message_id="4:5:6",
        sender_id=friend_id,
        answer=AsyncMock(),
        edit=AsyncMock(),
    )
    await inline_handlers.process_callback_query(friend_ev)
    assert clicked == [friend_id]

    # Explicit disable_security=False on button or edit overrides inherited True.
    proxy._register_unit("open-unit", {"disable_security": True, "allow_user": owner_id})
    proxy._prepare_markup(
        [[{"text": "Restricted", "callback": step2, "data": "btn_closed", "disable_security": False}]],
        unit_id="open-unit",
    )
    assert kernel.inline_callback_map["btn_closed"]["allow_all"] is False

    proxy._prepare_markup(
        [[{"text": "ClosedForm", "callback": step2, "data": "call_closed"}]],
        unit_id="open-unit",
        disable_security=False,
    )
    assert kernel.inline_callback_map["call_closed"]["allow_all"] is False

    # CompatCallbackQuery.edit() inherits unit disable_security via _prepare_markup.
    proxy._custom_map["open_trigger"] = {"unit_id": "open-unit"}
    raw_cb = SimpleNamespace(data=b"open_trigger", edit=AsyncMock())
    compat_cb = CompatCallbackQuery(raw_cb, inline_proxy=proxy)
    await compat_cb.edit(
        "Updated",
        reply_markup=[[{"text": "Still open", "callback": step2, "data": "compat_btn"}]],
    )
    assert kernel.inline_callback_map["compat_btn"]["allow_all"] is True
    assert kernel.inline_callback_map["compat_btn"]["unit_id"] == "open-unit"
