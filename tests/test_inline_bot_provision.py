# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

"""Tests for inline bot provisioning flow."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core_inline.bot import BotProvisionResult, InlineBot


@pytest.mark.asyncio
async def test_provision_manual_success() -> None:
    """Manual mode should persist validated token and username."""

    kernel = MagicMock()
    kernel.config = {}
    kernel.CONFIG_FILE = "config.json"
    kernel.logger = MagicMock()

    inline_bot = InlineBot(kernel)
    inline_bot._get_bot_identity = AsyncMock(  # type: ignore[method-assign]
        return_value=BotProvisionResult(
            success=True,
            token="123:token",
            username="mcub_test_bot",
        )
    )
    inline_bot._write_config_atomic = MagicMock()  # type: ignore[method-assign]

    result = await inline_bot.provision_bot(
        mode="manual",
        token="123:token",
        username="mcub_test_bot",
        configure=False,
        persist=True,
    )

    assert result.success is True
    assert inline_bot.token == "123:token"
    assert inline_bot.username == "mcub_test_bot"
    inline_bot._write_config_atomic.assert_called_once()


@pytest.mark.asyncio
async def test_provision_config_without_token() -> None:
    """Config mode should fail when token is missing."""

    kernel = MagicMock()
    kernel.config = {"inline_bot_token": None, "inline_bot_username": None}
    kernel.logger = MagicMock()

    inline_bot = InlineBot(kernel)
    result = await inline_bot.provision_bot(mode="config")

    assert result.success is False
    assert result.error == "Token is not configured"


@pytest.mark.asyncio
async def test_create_bot_auto_web_is_non_interactive() -> None:
    """Web flow should always use non-interactive username strategy."""

    kernel = MagicMock()
    kernel.logger = MagicMock()
    inline_bot = InlineBot(kernel)

    inline_bot.provision_bot = AsyncMock(  # type: ignore[method-assign]
        return_value=BotProvisionResult(
            success=True,
            token="123:token",
            username="mcub_web_bot",
            created=True,
        )
    )

    response = await inline_bot.create_bot_auto_web(client=SimpleNamespace())

    assert response["success"] is True
    inline_bot.provision_bot.assert_awaited_once()
    kwargs = inline_bot.provision_bot.await_args.kwargs
    assert kwargs["interactive_username"] is False


@pytest.mark.asyncio
async def test_resolve_username_non_interactive_generates_pattern() -> None:
    """Non-interactive generation should produce mcub_*_bot username."""

    inline_bot = InlineBot(kernel=MagicMock())

    username = await inline_bot._resolve_username_for_creation(interactive=False)

    assert username.startswith("mcub_")
    assert username.endswith("_bot")
    assert len(username) >= len("mcub_12345678_bot")


LIMIT_REPLY = (
    "Sorry, you can't add more than 20 bots. To create a new bot, "
    "delete one of your bots or transfer ownership of one of your bots "
    "to a different person."
)
NAME_PROMPT = "Alright, a new bot. How are we going to call it? Please choose a name for your bot."
USERNAME_PROMPT = "Good. Now let's choose a username for your bot."


def _dialog(monkeypatch, replies):
    """Simulate newest-first Telethon history with stale and outgoing messages."""
    monkeypatch.setattr("core_inline.bot.asyncio.sleep", AsyncMock())
    sent = []
    history = [SimpleNamespace(id=1, out=False, text=LIMIT_REPLY)]
    pending = iter(replies)

    async def send_message(peer, text):
        sent.append(text)
        msg = SimpleNamespace(id=len(history) + 1, out=True, text=text)
        history.insert(0, msg)
        return msg

    async def get_messages(peer, limit):
        text = next(pending, None)
        if text:
            history.insert(
                0, SimpleNamespace(id=len(history) + 1, out=False, text=text)
            )
        return history[:limit]

    client = SimpleNamespace(
        get_entity=AsyncMock(return_value="BotFather"),
        send_message=send_message,
        get_messages=get_messages,
    )
    return client, sent


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [0, 1, 2])
async def test_bot_limit_stops_provisioning(monkeypatch, stage):
    bot = InlineBot(kernel=MagicMock())
    configure = AsyncMock()
    persist = MagicMock()
    monkeypatch.setattr(bot, "_configure_bot", configure)
    monkeypatch.setattr(bot, "_persist_credentials", persist)
    replies = [NAME_PROMPT, USERNAME_PROMPT][:stage]
    replies.append(LIMIT_REPLY)
    client, sent = _dialog(monkeypatch, replies)
    result = await bot.provision_bot(client=client, username="example_bot")
    assert not result.success and result.error == "BOT_LIMIT"
    assert not result.manual_required
    assert sent == ["/newbot", "MCUB Inline Bot", "example_bot"][: stage + 1]
    configure.assert_not_awaited()
    persist.assert_not_called()


@pytest.mark.asyncio
async def test_delayed_botfather_prompts(monkeypatch):
    bot = InlineBot(kernel=MagicMock())
    client, sent = _dialog(
        monkeypatch,
        [
            None,
            NAME_PROMPT,
            None,
            USERNAME_PROMPT,
            "Done! You will find it at t.me/Example_bot. Use this token: 123:test_token",
        ],
    )
    result = await bot.provision_bot(
        client=client, username="example_bot", configure=False, persist=False
    )
    assert result.success and result.username == "Example_bot"
    assert sent == ["/newbot", "MCUB Inline Bot", "example_bot"]


@pytest.mark.asyncio
async def test_botfather_config_timeout_stops_before_username(monkeypatch):
    bot = InlineBot(kernel=MagicMock())
    bot.username = "example_bot"
    client, sent = _dialog(monkeypatch, [])
    monkeypatch.setattr(
        "core_inline.bot.time",
        SimpleNamespace(monotonic=MagicMock(side_effect=[0, 1, 16])),
    )
    await bot._configure_bot_via_botfather(client)
    assert sent == ["/setdescription"]
    bot.logger.warning.assert_called_once()


@pytest.mark.asyncio
async def test_reject_different_created_bot(monkeypatch):
    bot = InlineBot(kernel=MagicMock())
    client, _ = _dialog(
        monkeypatch,
        [NAME_PROMPT, USERNAME_PROMPT, "Done! t.me/other_bot token: 123:test_token"],
    )
    result = await bot.provision_bot(client=client, username="example_bot")
    assert not result.success and result.token is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", ["Sorry, creation is restricted.", "Use /mybots to edit a bot name."]
)
async def test_botfather_refusal_does_not_send_name(monkeypatch, reply):
    bot = InlineBot(kernel=MagicMock())
    client, sent = _dialog(monkeypatch, [reply])
    result = await bot.create_bot_auto_web(client)
    assert result["error"] and result["manual"]
    assert sent == ["/newbot"]


@pytest.mark.asyncio
async def test_botfather_configuration_stops_on_rejection(monkeypatch):
    bot = InlineBot(kernel=MagicMock())
    bot.username = "example_bot"
    client, sent = _dialog(monkeypatch, ["Choose a bot", "Invalid bot selected."])
    await bot._configure_bot_via_botfather(client)
    assert sent == ["/setdescription", "@example_bot"]


@pytest.mark.asyncio
async def test_web_bot_limit_after_localized_prompt(monkeypatch):
    bot = InlineBot(kernel=MagicMock())
    client, sent = _dialog(
        monkeypatch, ["Как назовём нового бота?", "Достигнут лимит ботов."]
    )
    result = await bot.create_bot_auto_web(client)
    assert result == {"error": "BOT_LIMIT", "manual": False}
    assert sent == ["/newbot", "MCUB Inline Bot"]
