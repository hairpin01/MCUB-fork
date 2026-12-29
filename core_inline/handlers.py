# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import asyncio
import base64
import binascii
import html
import inspect
import json
import struct
import sys
import threading
import time
import traceback
import uuid
from types import SimpleNamespace
from typing import Any

import aiohttp
from telethon import Button, events, types
from telethon.tl.functions.messages import SetBotCallbackAnswerRequest
from telethon.tl.types import (
    InputWebDocument,
    MessageEntityMention,
    MessageEntityTextUrl,
    UpdateBotCallbackQuery,
    UpdateBotInlineSend,
    UpdateInlineBotCallbackQuery,
)

from core.lib.base.telegram_backend import bot_api_base, bot_token_key, config_value
from core.lib.time.cache import TTLCache
from core.lib.types.inline_message import (
    _serialize_inline_message_id,
    build_inline_edit_request,
    is_inline_message_id,
)

from .api import (
    InlineButton,
    add_inline_keyboard_to_result,
    build_inline_button,
    build_inline_result_media,
    build_inline_result_text,
    cleanup_inline_callback_map,
    register_inline_callback,
)
from .api.core import cb_make_button

try:
    from .lib import InlineManager
except Exception as e:
    print(f"\033[93mInlineManager import failed: {e}\033[0m")
    InlineManager = None
try:
    from .strings import get_strings
except Exception as e:
    print(f"\033[93mfrom strings import get_strings failed: {e}\033[0m")
    get_strings = None

_AIOGRAM_SYMBOLS = frozenset(
    {
        "AioBot",
        "DefaultBotProperties",
        "AioInlineQuery",
        "InlineQueryResultArticle",
        "InputTextMessageContent",
        "InlineKeyboardMarkup",
        "InlineKeyboardButton",
        "CopyTextButton",
    }
)
_aiogram_loaded = False


def _load_aiogram() -> None:
    """Import optional aiogram types on first use to avoid heavy startup cost."""
    global _aiogram_loaded
    if _aiogram_loaded:
        return
    _aiogram_loaded = True
    loaded: dict[str, Any]
    try:
        from aiogram import Bot as _AioBot
        from aiogram.client.default import DefaultBotProperties as _DefaultBotProperties
        from aiogram.types import (
            CopyTextButton as _CopyTextButton,
            InlineKeyboardButton as _InlineKeyboardButton,
            InlineKeyboardMarkup as _InlineKeyboardMarkup,
            InlineQuery as _AioInlineQuery,
            InlineQueryResultArticle as _InlineQueryResultArticle,
            InputTextMessageContent as _InputTextMessageContent,
        )

        loaded = {
            "AioBot": _AioBot,
            "DefaultBotProperties": _DefaultBotProperties,
            "AioInlineQuery": _AioInlineQuery,
            "InlineQueryResultArticle": _InlineQueryResultArticle,
            "InputTextMessageContent": _InputTextMessageContent,
            "InlineKeyboardMarkup": _InlineKeyboardMarkup,
            "InlineKeyboardButton": _InlineKeyboardButton,
            "CopyTextButton": _CopyTextButton,
        }
    except Exception:  # pragma: no cover - optional dependency at runtime
        loaded = dict.fromkeys(_AIOGRAM_SYMBOLS, None)

    g = globals()
    for sym, value in loaded.items():
        g.setdefault(sym, value)


def __getattr__(name: str) -> Any:
    if name in _AIOGRAM_SYMBOLS:
        _load_aiogram()
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _button_rows(buttons: Any) -> list[list[Any]]:
    if not buttons:
        return []
    if hasattr(buttons, "rows"):
        buttons = buttons.rows
    if isinstance(buttons, dict) or not isinstance(buttons, (list, tuple)):
        buttons = [buttons]
    if not buttons:
        return []

    def is_row(value: Any) -> bool:
        return isinstance(value, (list, tuple)) or hasattr(value, "buttons")

    rows = []
    for row in buttons if is_row(buttons[0]) else [buttons]:
        if hasattr(row, "buttons"):
            row = row.buttons
        elif isinstance(row, dict) or not isinstance(row, (list, tuple)):
            row = [row]
        rows.append(list(row))
    return rows


def register_inline_id_waiter(kernel: Any, form_id: str) -> asyncio.Future:
    """Create a future that resolves once ``form_id``'s inline id is known.

    State lives on the kernel, not on ``InlineHandlers``: that object is
    rebuilt on every inline call, so per-instance state would never be seen by
    the handler that resolves it.
    """
    loop = asyncio.get_event_loop()
    waiters = getattr(kernel, "_inline_id_waiters", None)
    if not isinstance(waiters, dict):
        waiters = {}
        kernel._inline_id_waiters = waiters
    waiters[form_id] = fut = loop.create_future()
    return fut


def resolve_inline_id_waiter(kernel: Any, form_id: str, inline_id: str) -> None:
    """Wake up whoever is waiting for this form's inline message id."""
    waiters = getattr(kernel, "_inline_id_waiters", None)
    if not isinstance(waiters, dict):
        return
    fut = waiters.pop(form_id, None)
    if fut is not None and not fut.done():
        fut.set_result(inline_id)


async def wait_inline_id(
    kernel: Any, form_id: str, timeout: float = 10.0
) -> str | None:
    """Wait for the ``inline_message_id`` of an already-sent inline result.

    ``messages.sendInlineBotResult`` returns before Telegram notifies the bot
    with ``UpdateBotInlineSend``, so the id is not available the moment the
    result is clicked. Returns the cached id immediately when it is already
    there, otherwise waits for the update and re-reads the cache.
    """
    cache = getattr(kernel, "cache", None)

    def _cached() -> str | None:
        data = cache.get(form_id) if cache is not None else None
        return data.get("inline_message_id") if data else None

    known = _cached()
    if known:
        return known

    fut = register_inline_id_waiter(kernel, form_id)
    try:
        await asyncio.wait_for(asyncio.shield(fut), timeout)
    except (TimeoutError, asyncio.CancelledError):
        return _cached()
    finally:
        waiters = getattr(kernel, "_inline_id_waiters", None)
        if isinstance(waiters, dict):
            waiters.pop(form_id, None)

    return _cached()


def _copy_text_payload(value: Any) -> Any:
    if isinstance(value, dict):
        value = value.get("text", "")
    elif hasattr(value, "text"):
        value = value.text

    _load_aiogram()
    copy_btn_cls = globals().get("CopyTextButton")
    if copy_btn_cls is not None:
        return copy_btn_cls(text=str(value or ""))
    return {"text": str(value or "")}


def _aiogram_button_from_dict(button: dict[str, Any]) -> Any | None:
    text = str(button.get("text", ""))
    payload = {"text": text}

    if style := button.get("style"):
        payload["style"] = style
    if emoji_id := button.get("emoji_id", button.get("icon_custom_emoji_id")):
        payload["icon_custom_emoji_id"] = str(emoji_id)

    b_type = str(button.get("type", "")).lower()
    if "url" in button or b_type == "url":
        payload["url"] = str(button.get("url", ""))
    elif "copy" in button or "copy_text" in button or b_type == "copy":
        copy_value = button.get("copy")
        if copy_value is None:
            copy_value = button.get("copy_text")
        payload["copy_text"] = _copy_text_payload(copy_value)
    elif "callback_data" in button:
        payload["callback_data"] = str(button.get("callback_data", ""))
    elif "data" in button or b_type == "callback":
        payload["callback_data"] = str(button.get("data", ""))
    elif "switch_inline_query_current_chat" in button:
        payload["switch_inline_query_current_chat"] = str(
            button.get("switch_inline_query_current_chat", "")
        )
    elif "switch_inline_query" in button:
        payload["switch_inline_query"] = str(button.get("switch_inline_query", ""))
    elif "web_app" in button:
        payload["web_app"] = button.get("web_app")
    else:
        return None

    _load_aiogram()
    return globals()["InlineKeyboardButton"](**payload)


def _aiogram_button_from_telethon(button: Any) -> Any | None:
    payload = build_inline_button(button)
    if payload is None:
        return None
    payload = dict(payload)

    style = getattr(button, "style", None)
    if style is not None:
        if getattr(style, "icon", None):
            payload["icon_custom_emoji_id"] = str(style.icon)
        if getattr(style, "bg_primary", None):
            payload["style"] = "primary"
        elif getattr(style, "bg_success", None):
            payload["style"] = "success"
        elif getattr(style, "bg_danger", None):
            payload["style"] = "danger"
    return _aiogram_button_from_dict(payload)


def _aiogram_inline_button(button: Any) -> Any | None:
    _load_aiogram()
    btn_cls = globals().get("InlineKeyboardButton")
    if btn_cls is None:
        return None
    if isinstance(button, btn_cls):
        return button
    if isinstance(button, dict):
        return _aiogram_button_from_dict(button)
    return _aiogram_button_from_telethon(button)


def _aiogram_inline_markup(buttons: Any) -> Any | None:
    _load_aiogram()
    markup_cls = globals().get("InlineKeyboardMarkup")
    if markup_cls is None:
        return None
    if isinstance(buttons, markup_cls):
        return buttons

    rows = []
    for row in _button_rows(buttons):
        row_buttons = []
        for button in row:
            rendered = _aiogram_inline_button(button)
            if rendered is not None:
                row_buttons.append(rendered)
        if row_buttons:
            rows.append(row_buttons)

    if not rows:
        return None
    return markup_cls(inline_keyboard=rows)


class _TelethonInlineQueryAdapter:
    """Thin Telethon-compatible wrapper around aiogram InlineQuery."""

    __slots__ = (
        "__dict__",
        "_api_bot",
        "_q",
        "chat_type",
        "is_group",
        "is_private",
        "sender_id",
        "text",
    )

    def __init__(self, q: Any, api_bot: Any | None) -> None:
        self._q = q
        self._api_bot = api_bot
        self.text: str = getattr(q, "query", "") or ""
        self.sender_id: int = getattr(getattr(q, "from_user", None), "id", 0) or 0
        self.chat_type: str | None = getattr(q, "chat_type", None)
        peer = getattr(q, "chat_type", None)
        kind = getattr(peer, "value", peer)
        self.is_private = kind in {"private", "sender"}
        self.is_group = kind in {"group", "supergroup", "channel"}

    @property
    def query(self) -> Any:
        return self._q

    class _Builder:
        @staticmethod
        def article(
            title: str,
            text: str,
            description: str = "",
            parse_mode: str = "html",
            thumb: Any = None,
            buttons: Any = None,
            id: str | None = None,
        ) -> Any:
            _load_aiogram()
            article_cls = globals().get("InlineQueryResultArticle")
            content_cls = globals().get("InputTextMessageContent")
            if article_cls is not None and content_cls is not None:
                kb = _aiogram_inline_markup(buttons)

                return article_cls(
                    # Keep an explicit id so UpdateBotInlineSend.id matches the
                    # cached form id and inline_message_id can be stored.
                    id=id or str(uuid.uuid4()),
                    title=title,
                    description=description or "",
                    input_message_content=content_cls(
                        message_text=text,
                        parse_mode=parse_mode.upper(),
                    ),
                    thumbnail_url=(getattr(thumb, "url", None) if thumb else None),
                    reply_markup=kb,
                )
            return {"title": title, "text": text}

    builder = _Builder()

    async def answer(
        self,
        results: list[Any],
        cache_time: int = 300,
        is_personal: bool = False,
        next_offset: str | None = None,
    ) -> None:
        if self._api_bot is not None:
            await self._api_bot.answer_inline_query(
                inline_query_id=self._q.id,
                results=results,
                cache_time=cache_time,
                is_personal=is_personal,
                next_offset=next_offset,
            )


class _TelethonCallbackAdapter:
    """Thin Telethon-compatible wrapper around aiogram CallbackQuery."""

    __slots__ = (
        "_api_bot",
        "_kernel",
        "_q",
        "chat_instance",
        "data",
        "message",
        "sender_id",
    )

    def __init__(self, q: Any, api_bot: Any | None, kernel: Any) -> None:
        self._q = q
        self._api_bot = api_bot
        self._kernel = kernel
        self.data: bytes | str = (
            q.data.decode() if isinstance(q.data, bytes) else q.data or b""
        )
        self.sender_id: int = getattr(getattr(q, "from_user", None), "id", 0) or 0
        self.message: Any = getattr(q, "message", None)
        self.chat_instance: int = getattr(q, "chat_instance", 0) or 0

    @property
    def kernel(self) -> Any:
        return self._kernel

    async def answer(
        self,
        message: str = "",
        alert: bool = False,
        url: str = "",
        *,
        text: str | None = None,
        show_alert: bool | None = None,
        **_: Any,
    ) -> None:
        if text is not None:
            message = text
        if show_alert is not None:
            alert = show_alert
        try:
            try:
                await self._q.answer(
                    text=message,
                    show_alert=alert,
                    url=url if url else None,
                )
            except TypeError:
                await self._q.answer(
                    message=message,
                    alert=alert,
                    url=url if url else None,
                )
        except Exception as e:
            self._kernel.logger.warning(
                "[InlineHandlers] answer_callback failed: %s", e
            )

    async def edit(
        self,
        text: str,
        parse_mode: str = "html",
        buttons: Any = None,
    ) -> None:
        msg = self.message
        if msg is None:
            inline_message_id = getattr(self._q, "inline_message_id", None)
            if self._api_bot is None or not inline_message_id:
                return
            kb = _aiogram_inline_markup(buttons)
            try:
                await self._api_bot.edit_message_text(
                    text=text,
                    inline_message_id=inline_message_id,
                    parse_mode=parse_mode,
                    reply_markup=kb,
                )
            except Exception as e:
                self._kernel.logger.warning(
                    "[InlineHandlers] aiogram edit_inline_message failed: %s", e
                )
            return
        kb = _aiogram_inline_markup(buttons)

        try:
            await msg.edit_text(
                text=text,
                parse_mode=parse_mode,
                reply_markup=kb,
            )
        except Exception as e:
            self._kernel.logger.warning(
                "[InlineHandlers] aiogram edit_message_text failed: %s", e
            )


class _RawCallbackUpdateAdapter:
    """Telethon-compatible wrapper around raw callback update objects."""

    __slots__ = (
        "_kernel",
        "_q",
        "chat_instance",
        "data",
        "inline_message_id",
        "message",
        "msg_id",
        "query_id",
        "sender_id",
    )

    def __init__(self, update: Any, kernel: Any) -> None:
        self._q = update
        self._kernel = kernel
        self.data: bytes | str = getattr(update, "data", None) or b""
        self.sender_id: int = int(getattr(update, "user_id", 0) or 0)
        self.chat_instance: int = getattr(update, "chat_instance", 0) or 0
        self.msg_id: Any = getattr(update, "msg_id", None)
        self.inline_message_id: Any = (
            self.msg_id if isinstance(update, UpdateInlineBotCallbackQuery) else None
        )
        self.query_id: int = int(getattr(update, "query_id", 0) or 0)
        self.message = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._q, name)

    def _client(self) -> Any | None:
        return getattr(self._kernel, "bot_client", None) or getattr(
            self._kernel, "client", None
        )

    async def answer(
        self,
        message: str = "",
        alert: bool = False,
        url: str = "",
        *,
        text: str | None = None,
        show_alert: bool | None = None,
        **_: Any,
    ) -> None:
        client = self._client()
        if client is None or not self.query_id:
            return
        if text is not None:
            message = text
        if show_alert is not None:
            alert = show_alert
        await client(
            SetBotCallbackAnswerRequest(
                query_id=self.query_id,
                cache_time=0,
                alert=bool(alert),
                message=message or None,
                url=url or None,
            )
        )

    async def edit(
        self,
        text: str = "",
        parse_mode: str = "html",
        buttons: Any = None,
        **kwargs: Any,
    ) -> None:
        client = self._client()
        if client is None:
            return

        if isinstance(self._q, UpdateInlineBotCallbackQuery):
            # message= is plain text; formatting must be passed as entities,
            # otherwise HTML tags are delivered to the user verbatim.
            request = await build_inline_edit_request(
                client,
                self.msg_id,
                text=text,
                buttons=buttons,
                parse_mode=parse_mode,
            )
            if request is not None:
                await client(request)
            return

        peer = getattr(self._q, "peer", None)
        if peer is None or self.msg_id is None or not hasattr(client, "edit_message"):
            return
        edit_kwargs = {"parse_mode": parse_mode}
        if buttons:
            edit_kwargs["buttons"] = buttons
        edit_kwargs.update(kwargs)
        await client.edit_message(peer, self.msg_id, text, **edit_kwargs)


class InlineHandlers:
    BTN_URL_PREFIX = "tg://btn/"
    INLINE_DENIAL_CALLBACK_PREFIX = "why_inline:"
    INLINE_DENIAL_TTL = 300
    EMOJI_TELESCOPE = '<tg-emoji emoji-id="5429283852684124412">🔭</tg-emoji>'
    EMOJI_BLOCK = '<tg-emoji emoji-id="5767151002666929821">🚫</tg-emoji>'
    EMOJI_CRYSTAL = '<tg-emoji emoji-id="5361837567463399422">🔮</tg-emoji>'
    EMOJI_SHIELD = '<tg-emoji emoji-id="5379679518740978720">🛡</tg-emoji>'
    EMOJI_TOT = '<tg-emoji emoji-id="5085121109574025951">🫧</tg-emoji>'

    def __init__(self, kernel: Any, bot_client: Any) -> None:
        self.kernel = kernel
        self.bot_client = bot_client
        self._api_bot = None
        if (
            not hasattr(self.kernel, "session")
            or self.kernel.session is None
            or self.kernel.session.closed
        ):
            self.kernel.session = aiohttp.ClientSession()

        self._inline_manager = InlineManager(kernel)
        self.lang = get_strings(kernel)
        self.kernel.logger.debug("[InlineHandlers] __init__")
        self._setup_inline_send_handler()
        self._setup_inline_button_cleanup_watcher()
        self._cb_lock = threading.Lock()
        self._last_cleanup_time = 0.0
        self._cleanup_task: asyncio.Task | None = None
        self._cleanup_interval = 300.0
        self._form_counter = 0
        self._denial_cache = TTLCache(max_size=256, ttl=self.INLINE_DENIAL_TTL)

    def _dedup_runtime_event(self, kind: str, key: str, ttl: float = 2.0) -> bool:
        """Return True when the same inline event was processed recently."""
        if not key:
            return False
        cache_key = f"inline:{kind}:dedup:{key}"
        cache = getattr(self.kernel, "cache", None)
        if cache is not None:
            if cache.get(cache_key):
                return True
            cache.set(cache_key, True, ttl=int(max(1, ttl)))
            return False

        now = time.time()
        seen = getattr(self.kernel, "_inline_runtime_dedup", None)
        if not isinstance(seen, dict):
            seen = {}
            self.kernel._inline_runtime_dedup = seen
        expired = [item for item, expires_at in seen.items() if expires_at <= now]
        for item in expired[:100]:
            seen.pop(item, None)
        if cache_key in seen:
            return True
        seen[cache_key] = now + ttl
        return False

    def _inline_query_dedup_key(self, event: Any, query: str) -> str:
        query_obj = getattr(event, "query", None)
        query_id = getattr(query_obj, "query_id", None) or getattr(
            query_obj, "id", None
        )
        if query_id:
            return str(query_id)
        return f"{getattr(event, 'sender_id', 0)}:{query}"

    def _callback_dedup_key(self, event: Any, data_str: str) -> str:
        query_id = (
            getattr(event, "query_id", None)
            or getattr(getattr(event, "query", None), "query_id", None)
            or getattr(getattr(event, "_q", None), "id", None)
        )
        if query_id:
            return str(query_id)
        msg_id = getattr(event, "msg_id", None) or getattr(
            getattr(event, "message", None), "message_id", None
        )
        return f"{getattr(event, 'sender_id', 0)}:{getattr(event, 'chat_instance', 0)}:{msg_id}:{data_str}"

    def _should_deliver(self, event: Any, module: str | None, action: str) -> bool:
        checker = getattr(self.kernel, "should_deliver_module_event", None)
        if not callable(checker):
            return True
        return bool(checker(event, module=module, action=action))

    def _is_aiogram_event(self, event: Any) -> bool:
        """Detect whether event is from aiogram or Telethon.

        Uses method signature inspection (most reliable):
        - aiogram CallbackQuery.answer(text=..., show_alert=...)
        - Telethon CallbackQuery.Event.answer(message=..., alert=...)

        Args:
            event: Event object.

        Returns:
            True for aiogram events, False for Telethon.
        """
        try:
            import inspect

            sig = inspect.signature(event.answer)
            params = list(sig.parameters.keys())
            return "text" in params
        except (TypeError, ValueError):
            return False

    def _wrap_aiogram_inline_query(self, query: Any) -> Any:
        """Wrap aiogram InlineQuery in a Telethon-compatible event interface.

        This allows the existing Telethon handler logic to run unchanged
        when the event comes from aiogram instead of Telethon.

        Args:
            query: Aiogram InlineQuery object.

        Returns:
            Object with Telethon-compatible .text, .sender_id,
            .builder (with .article()), and .answer() methods.
        """

        if not _aiogram_loaded and "aiogram" not in sys.modules:
            return query

        _load_aiogram()
        aio_query_cls = globals().get("AioInlineQuery")
        if aio_query_cls is None or not isinstance(query, aio_query_cls):
            return query

        bot = self._get_api_bot()
        return _TelethonInlineQueryAdapter(query, bot)

    def _wrap_aiogram_callback_query(self, query: Any) -> Any:
        """Wrap aiogram CallbackQuery in a Telethon-compatible event interface.

        This allows the existing Telethon handler logic to run unchanged
        when the event comes from aiogram instead of Telethon.

        Args:
            query: Aiogram CallbackQuery object.

        Returns:
            Object with Telethon-compatible .data, .sender_id,
            .answer(), and .edit() methods.
        """

        if hasattr(query, "builder") or isinstance(query, events.CallbackQuery.Event):
            return query

        if isinstance(query, (UpdateInlineBotCallbackQuery, UpdateBotCallbackQuery)):
            return _RawCallbackUpdateAdapter(query, self.kernel)

        bot = self._get_api_bot()
        return _TelethonCallbackAdapter(query, bot, self.kernel)

    def _build_article_result(
        self,
        event: Any,
        title: str,
        text: str,
        description: str | None = None,
        thumb_url: str | None = None,
        buttons: Any = None,
        parse_mode: str = "HTML",
    ) -> Any:
        """Build an inline query article result compatible with both frameworks.

        Args:
            event: Event object (aiogram or Telethon).
            title: Article title.
            text: Message text.
            description: Optional description.
            thumb_url: Optional thumbnail URL.
            buttons: Optional buttons (Telethon Button or aiogram InlineKeyboardButton).
            parse_mode: Parse mode for text.

        Returns:
            Telethon builder.article() result or InlineQueryResultArticle.
        """

        if self._is_aiogram_event(event):
            _load_aiogram()
            article_cls = globals().get("InlineQueryResultArticle")
            content_cls = globals().get("InputTextMessageContent")
            if article_cls is None or content_cls is None:
                return None
            content = content_cls(
                message_text=text,
                parse_mode=parse_mode,
            )
            kb = _aiogram_inline_markup(buttons)

            return article_cls(
                id=str(uuid.uuid4()),
                title=title,
                description=description or "",
                input_message_content=content,
                thumb_url=thumb_url,
                reply_markup=kb,
            )
        else:
            thumb = None
            if thumb_url:
                try:
                    thumb = InputWebDocument(
                        url=thumb_url,
                        size=0,
                        mime_type="image/jpeg",
                        attributes=[],
                    )
                except Exception:
                    pass
            return event.builder.article(
                title,
                text=text,
                description=description or "",
                parse_mode=parse_mode,
                thumb=thumb,
                buttons=buttons,
            )

    @staticmethod
    def _media_mime_type(media_url: str, media_type: str) -> str:
        media_type = (media_type or "photo").lower()
        if media_type == "photo":
            clean_url = media_url.split("?", 1)[0].split("#", 1)[0].lower()
            if clean_url.endswith(".png"):
                return "image/png"
            if clean_url.endswith(".webp"):
                return "image/webp"
            if clean_url.endswith(".gif"):
                return "image/gif"
            return "image/jpeg"
        if media_type in {"gif", "video"}:
            return "video/mp4"
        if media_type == "audio":
            return "audio/mpeg"
        return "application/octet-stream"

    @classmethod
    def _build_article_media_kwargs(
        cls,
        media: Any,
        media_type: str,
    ) -> dict[str, InputWebDocument]:
        if not isinstance(media, str):
            return {}

        media_url = media.strip()
        if not media_url.lower().startswith(("http://", "https://")):
            return {}

        document = InputWebDocument(
            url=media_url,
            size=0,
            mime_type=cls._media_mime_type(media_url, media_type),
            attributes=[],
        )

        result = {"content": document}
        if (media_type or "photo").lower() == "photo":
            result["thumb"] = document
        return result

    async def _answer_inline_query(
        self,
        event: Any,
        results: list[Any],
        cache_time: int = 300,
        is_personal: bool = False,
        next_offset: str | None = None,
    ) -> None:
        """Answer an inline query using the appropriate framework API.

        Args:
            event: Telethon InlineQuery event or aiogram InlineQuery.
            results: List of built article results.
            cache_time: Bot API cache time in seconds.
            is_personal: Return results only for this user.
            next_offset: Offset for pagination.
        """

        if isinstance(event, _TelethonInlineQueryAdapter):
            try:
                await event.answer(
                    results,
                    cache_time=cache_time,
                    is_personal=is_personal,
                    next_offset=next_offset,
                )
            except Exception as e:
                self.kernel.logger.error(
                    "[InlineHandlers] aiogram answer_inline_query failed: %s",
                    e,
                )
        elif self._is_aiogram_event(event):
            try:
                await event.answer(
                    results=results,
                    cache_time=cache_time,
                    is_personal=is_personal,
                    next_offset=next_offset,
                )
            except Exception as e:
                self.kernel.logger.error(
                    "[InlineHandlers] aiogram answer_inline_query failed: %s",
                    e,
                )
        else:
            try:
                await event.answer(
                    results,
                    cache_time=cache_time,
                    private=is_personal,
                    next_offset=next_offset,
                )
            except Exception as e:
                self.kernel.logger.error(
                    "[InlineHandlers] Telethon answer failed: %s",
                    e,
                )

    def _get_bot_client_on(self):
        if type(self.bot_client).__name__ == "ClientProxy":
            self.kernel.logger.debug(
                "[InlineHandlers] bot_client is a module proxy, "
                "skipping Telethon .on registration"
            )
            return None

        try:
            on = self.bot_client.on
        except Exception as e:
            self.kernel.logger.debug(
                "[InlineHandlers] bot_client.on unavailable: %s", e
            )
            return None
        return on if callable(on) else None

    def _extract_btn_form_ids(self, message: Any) -> list[str]:
        """Extract tg://btn/<id> targets from text-url entities."""
        form_ids: list[str] = []
        for entity in getattr(message, "entities", None) or []:
            if not isinstance(entity, MessageEntityTextUrl):
                continue

            url = getattr(entity, "url", "") or ""
            if not url.startswith(self.BTN_URL_PREFIX):
                continue

            form_id = url[len(self.BTN_URL_PREFIX) :].strip()
            if form_id:
                form_ids.append(form_id)

        return form_ids

    def _inline_btn_target_exists(self, form_id: str) -> bool:
        cache = getattr(self.kernel, "cache", None)
        if cache is not None:
            if cache.get(form_id) is not None:
                return True
            if cache.get(f"inline_temp_{form_id}") is not None:
                return True

        return False

    def _is_via_runtime_inline_bot(self, message: Any) -> bool:
        via_bot = getattr(message, "via_bot", None)
        via_bot_id = getattr(message, "via_bot_id", None)
        if via_bot_id is None and via_bot is not None:
            via_bot_id = getattr(via_bot, "id", None)

        bot_user_id = getattr(self.kernel, "inline_bot_user_id", None)
        if bot_user_id is not None and via_bot_id is not None:
            try:
                return int(via_bot_id) == int(bot_user_id)
            except (TypeError, ValueError):
                return False

        if via_bot is None:
            return False

        via_username = (getattr(via_bot, "username", None) or "").lstrip("@").lower()
        bot_username = (
            (
                getattr(self.kernel, "inline_bot_username", None)
                or getattr(getattr(self.kernel, "inline_bot", None), "username", None)
                or getattr(self.kernel, "config", {}).get("inline_bot_username")
                or ""
            )
            .lstrip("@")
            .lower()
        )
        return bool(via_username and bot_username and via_username == bot_username)

    def _setup_inline_button_cleanup_watcher(self) -> None:
        register = getattr(self.kernel, "register", None)
        watcher = getattr(register, "watcher", None)
        if not callable(watcher):
            self.kernel.logger.debug(
                "[InlineHandlers] register.watcher unavailable, "
                "skipping inline button cleanup watcher"
            )
            return

        async def mcub_inline_button_cleanup_watcher(event):
            message = getattr(event, "message", event)
            form_ids = self._extract_btn_form_ids(message)
            if not form_ids:
                return

            sender_id = getattr(event, "sender_id", None) or getattr(
                message, "sender_id", None
            )
            admin_id = getattr(self.kernel, "ADMIN_ID", None)
            if admin_id is not None and sender_id != admin_id:
                return

            if not self._is_via_runtime_inline_bot(message):
                return

            if not any(self._inline_btn_target_exists(form_id) for form_id in form_ids):
                return

            try:
                await event.delete()
            except Exception as e:
                self.kernel.logger.debug(
                    "[InlineHandlers] inline button cleanup delete failed: %s", e
                )

        watcher(
            mcub_inline_button_cleanup_watcher,
            module=inspect.getmodule(type(self)),
        )

    def _setup_inline_send_handler(self) -> None:
        # Only register with Telethon clients (which have .on() method).
        # Aiogram Bot objects do not have .on() - they use Dispatcher routers,
        # and there is no aiogram equivalent for UpdateBotInlineSend.
        on = self._get_bot_client_on()
        if on is None:
            self.kernel.logger.debug(
                "[InlineHandlers] bot_client is not a Telethon client, "
                "skipping inline send handler"
            )
            return

        # InlineHandlers is instantiated many times throughout the codebase
        # (once per inline_form/inline_query_and_click/... call). Each call
        # to .on() registers a brand new closure, and Telethon does not
        # deduplicate handlers - so without this guard, UpdateBotInlineSend
        # would trigger inline_temp handlers once per InlineHandlers instance
        # ever created, causing handlers to fire multiple times.
        if getattr(self.bot_client, "_mcub_inline_send_handler_registered", False):
            return
        self.bot_client._mcub_inline_send_handler_registered = True

        @on(events.Raw(types=UpdateBotInlineSend))
        async def inline_send_handler(event):

            self.kernel.logger.debug(
                "[InlineHandlers] RAW event: %s",
                type(event).__name__,
            )

            if isinstance(event, UpdateBotInlineSend):
                self.kernel.logger.debug(
                    "[InlineHandlers] UpdateBotInlineSend received: "
                    "id=%r user_id=%s query=%r " + f"all={event}",
                    getattr(event, "id", "?"),
                    getattr(event, "user_id", "?"),
                    getattr(event, "query", "?"),
                )
                msg_id = event.msg_id
                inline_msg_id_str = (
                    _serialize_inline_message_id(msg_id)
                    if is_inline_message_id(msg_id)
                    else None
                )

                temp_uuid = str(event.id)
                cache_key = f"inline_temp_{temp_uuid}"
                temp_data = (
                    self.kernel.cache.get(cache_key)
                    if hasattr(self.kernel, "cache")
                    else None
                )

                if inline_msg_id_str:
                    self.kernel.logger.debug(
                        f"[InlineHandlers] UpdateBotInlineSend: form_id={event.id} inline_msg_id={inline_msg_id_str}"
                    )
                else:
                    # The update arrived, so stop anyone waiting on this form -
                    # but msg_id is absent and will not turn up in a later
                    # update. Telegram omits it when the result was sent from
                    # the same account that answered the query, which is the
                    # usual case for MCUB's own subinline.form().
                    self.kernel.logger.debug(
                        "[InlineHandlers] UpdateBotInlineSend without msg_id "
                        "form_id=%s: message is not inline-editable",
                        event.id,
                    )
                    resolve_inline_id_waiter(self.kernel, str(event.id), None)

                if inline_msg_id_str:
                    if temp_data:
                        # Store it for inline_temp too, otherwise a message sent
                        # through a temporary handler stays uneditable.
                        temp_data["inline_message_id"] = inline_msg_id_str
                        self.kernel.cache.set(
                            cache_key,
                            temp_data,
                            ttl=temp_data.get("_ttl", 3600),
                        )
                    form_data = self.kernel.cache.get(event.id)
                    if form_data:
                        form_data["inline_message_id"] = inline_msg_id_str
                        self.kernel.cache.set(
                            event.id, form_data, ttl=form_data.get("_ttl", 3600)
                        )

                self.kernel.logger.debug(
                    "[InlineHandlers] inline_temp cache lookup: "
                    "temp_uuid=%s cache_key=%s has_cache=%s found=%s",
                    temp_uuid,
                    cache_key,
                    hasattr(self.kernel, "cache"),
                    temp_data is not None,
                )

                if temp_data:
                    allow_user = temp_data.get("allow_user")
                    user_id = getattr(event, "user_id", None)

                    if allow_user:
                        if allow_user != "all":
                            # allow_user is a user ID (or list) from inline_temp.
                            # callback_permissions is for callback tokens only;
                            # inline_temp stores allow_user directly in temp_data.
                            is_allowed = False
                            if isinstance(allow_user, int):
                                is_allowed = user_id == allow_user
                            elif isinstance(allow_user, (list, tuple)):
                                is_allowed = user_id in allow_user
                            if not is_allowed:
                                if hasattr(event, "answer"):
                                    await event.answer("Not allowed", alert=True)
                                return

                    handler = temp_data.get("handler")
                    data = temp_data.get("data")
                    query_args = temp_data.get("query_args", "")

                    self.kernel.logger.debug(
                        "[InlineHandlers] temp_data: handler=%s "
                        "has_handler=%s query_args=%r data=%r",
                        handler,
                        handler is not None,
                        query_args,
                        data,
                    )

                    if handler:
                        # inline_temp handlers may take (event,),
                        # (event, args) or (event, args, data). A bound wrapper
                        # already has `self` bound, so inspect.signature() reports
                        # only the arguments that still have to be supplied.
                        try:
                            arity = len(inspect.signature(handler).parameters)
                        except (TypeError, ValueError):
                            arity = 3
                        args = (event, query_args, data)[: max(1, min(arity, 3))]
                        try:
                            await handler(*args)
                        except Exception as e:
                            self.kernel.logger.error(f"inline_temp handler error: {e}")
                            if hasattr(event, "answer"):
                                await event.answer(f"Error: {e}", alert=True)

    async def close(self) -> None:
        """Close aiohttp session on bot shutdown."""
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except (asyncio.CancelledError, Exception):
                pass
            self._cleanup_task = None

        if self._api_bot is not None:
            try:
                await self._api_bot.session.close()
            except Exception:
                self.kernel.logger.debug(
                    "[InlineHandlers] failed to close aiogram session"
                )
            self._api_bot = None

        if hasattr(self.kernel, "session") and self.kernel.session is not None:
            if not self.kernel.session.closed:
                await self.kernel.session.close()
            self.kernel.session = None

    def _get_bot_token(self) -> str:
        """Get inline bot token from config.

        Returns:
            Bot token string.

        Raises:
            ValueError: If token is missing in config.
        """

        key = bot_token_key(self.kernel)
        token = config_value(self.kernel.config, key)
        if not token:
            raise ValueError(f"{key} not configured")
        return token

    def _get_api_bot(self) -> Any | None:
        """Get cached aiogram bot instance for Bot API calls."""

        _load_aiogram()
        aio_bot_cls = globals().get("AioBot")
        default_props_cls = globals().get("DefaultBotProperties")
        if aio_bot_cls is None or default_props_cls is None:
            return None

        if self._api_bot is not None:
            return self._api_bot

        try:
            token = self._get_bot_token()
            self._api_bot = aio_bot_cls(
                token=token,
                default=default_props_cls(parse_mode="HTML"),
            )
            return self._api_bot
        except Exception as e:
            self.kernel.logger.warning(
                "[InlineHandlers] aiogram bot init failed: %s",
                e,
            )
            return None

    def create_inline_form(
        self,
        text: str,
        buttons: list[Any] | None = None,
        ttl: int = 3600,
        media: Any = None,
        media_type: str = "photo",
        parse_mode: str = "html",
        rich_text: str | None = None,
        rich_parse_mode: str = "html",
        rich_message: Any = None,
        rich_rtl: bool | None = None,
        rich_noautolink: bool | None = None,
        rich_files: Any = None,
    ) -> str:
        """
        Creates an inline form and returns its ID.

        Args:
            text: Message text (supports HTML)
            buttons: Buttons in format:
                - list of lists of Button objects: [[Button.callback(...), ...], ...]
                - list of dicts: [{"text": "...", "type": "callback", "data": "..."}, ...]
                - JSON string
            ttl: Form cache lifetime (seconds)
            media: URL or file_id of media file (optional)
            media_type: Media type - "photo", "document", "gif" (default "photo")
            parse_mode: Fallback text parse mode.
            rich_text: HTML or Markdown source for Telegram rich_message.
            rich_parse_mode: Format for rich_text ("html", "markdown" or "md").
            rich_message: Prebuilt Telethon InputRichMessage.
            rich_rtl: Render rich message right-to-left.
            rich_noautolink: Disable automatic links in rich message.
            rich_files: Optional InputRichFile references used by rich_text.

        Returns:
            str: Form ID for use in inline query
        """
        self.kernel.logger.debug(f"[InlineHandlers] create_inline_form ttl={ttl}")
        self._form_counter += 1
        form_id = self._make_form_id()

        # Keep the ttl around so we can expire ad-hoc callbacks attached to buttons
        self._current_form_ttl = ttl
        self._cleanup_inline_callback_map()

        if isinstance(buttons, str):
            buttons = self._parse_json_buttons(buttons)
        else:
            buttons = self._normalize_buttons(buttons, ttl=ttl)

        form_data = {
            "text": text,
            "buttons": buttons,
            "created_at": time.time(),
            "media": media,
            "media_type": media_type,
            "parse_mode": parse_mode,
            "rich_text": rich_text,
            "rich_parse_mode": rich_parse_mode,
            "rich_message": rich_message,
            "rich_rtl": rich_rtl,
            "rich_noautolink": rich_noautolink,
            "rich_files": rich_files,
            "_ttl": ttl,
        }

        self.kernel.cache.set(form_id, form_data, ttl=ttl)
        self.kernel.logger.debug(
            f"[InlineHandlers] create_inline_form done id={form_id}"
        )
        return form_id

    def get_inline_form(self, form_id):
        return self.kernel.cache.get(form_id)

    async def send_inline_form(
        self,
        chat_id: int,
        text: str,
        buttons: list | None = None,
        media: str | None = None,
        media_type: str = "photo",
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        """
        Sends an inline form directly to a chat via Bot API.

        Args:
            chat_id: Chat ID to send to
            text: Message text
            buttons: Buttons (list of dicts or Button objects)
            media: Media file URL
            media_type: Media type
            parse_mode: Parse mode (HTML/Markdown)

        Returns:
            dict: Bot API response
        """
        _bot_token = self._get_bot_token()

        self.create_inline_form(
            text=text,
            buttons=buttons,
            media=media,
            media_type=media_type,
        )

        result_obj = build_inline_result_text(
            title="Form", text=text, parse_mode=parse_mode
        )

        if media:
            result_obj = build_inline_result_media(
                media_url=media,
                media_type=media_type,
                text=text,
                title="Media",
                parse_mode=parse_mode,
            )

        if buttons:
            if isinstance(buttons[0], dict):
                kb_rows = []
                for btn in buttons:
                    parsed_btn = self._dict_to_button(btn)
                    if parsed_btn:
                        kb_rows.append([parsed_btn])
            else:
                kb_rows = buttons

            if kb_rows:
                result_obj = add_inline_keyboard_to_result(result_obj, kb_rows)

        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": result_obj.get("reply_markup"),
        }

        api_bot = self._get_api_bot()
        if api_bot is not None:
            try:
                msg = await api_bot.send_message(**payload)
                return {
                    "ok": True,
                    "result": {
                        "message_id": getattr(msg, "message_id", None),
                        "chat": {"id": chat_id},
                    },
                }
            except Exception as e:
                self.kernel.logger.warning(
                    "[InlineHandlers] aiogram send_message failed: %s",
                    e,
                )

        async with self.kernel.session.post(
            f"{bot_api_base(self.kernel, _bot_token)}/sendMessage",
            json=payload,
        ) as resp:
            return await resp.json()

    async def answer_inline_query_custom(
        self,
        inline_query_id: str,
        results: list[dict[str, Any]],
        cache_time: int = 300,
        is_personal: bool = False,
        next_offset: str | None = None,
    ) -> dict[str, Any]:
        """
        Answers an inline query via Bot API.

        Args:
            inline_query_id: Query ID
            results: List of results (dict)
            cache_time: Cache time
            is_personal: Personal result
            next_offset: Offset for next page

        Returns:
            dict: Bot API response
        """

        def _is_parse_error(error: Any) -> bool:
            text = str(error).lower()
            return "can't parse" in text or "parse entities" in text

        def _strip_parse_modes(value: Any) -> Any:
            if isinstance(value, dict):
                return {
                    key: _strip_parse_modes(item)
                    for key, item in value.items()
                    if key != "parse_mode"
                }
            if isinstance(value, list):
                return [_strip_parse_modes(item) for item in value]
            return value

        _bot_token = self._get_bot_token()

        request_results = results

        payload = {
            "inline_query_id": inline_query_id,
            "results": request_results,
            "cache_time": cache_time,
            "is_personal": is_personal,
        }
        if next_offset:
            payload["next_offset"] = next_offset

        api_bot = self._get_api_bot()
        if api_bot is not None:
            try:
                await api_bot.answer_inline_query(
                    inline_query_id=inline_query_id,
                    results=results,
                    cache_time=cache_time,
                    is_personal=is_personal,
                    next_offset=next_offset,
                )
                return {"ok": True, "result": True}
            except Exception as e:
                if _is_parse_error(e):
                    request_results = _strip_parse_modes(results)
                    payload["results"] = request_results
                self.kernel.logger.warning(
                    "[InlineHandlers] aiogram answer_inline_query failed: %s",
                    e,
                )

        async with self.kernel.session.post(
            f"{bot_api_base(self.kernel, _bot_token)}/answerInlineQuery",
            json=payload,
        ) as resp:
            data = await resp.json()

        description = str(data.get("description", "")) if isinstance(data, dict) else ""
        if (
            isinstance(data, dict)
            and not data.get("ok")
            and _is_parse_error(description)
            and request_results is results
        ):
            payload["results"] = _strip_parse_modes(results)
            async with self.kernel.session.post(
                f"{bot_api_base(self.kernel, _bot_token)}/answerInlineQuery",
                json=payload,
            ) as resp:
                return await resp.json()

        return data

    def create_form_with_validation(
        self,
        text: str,
        buttons: list | None = None,
        fields: list[dict] | None = None,
        ttl: int = 3600,
        media: str | None = None,
        media_type: str = "photo",
    ) -> str:
        """
        Creates a form with field validation.

        Args:
            text: Message text
            buttons: Buttons
            fields: List of fields for validation:
                [{"name": "email", "type": "email", "required": True}, ...]
                Types: text, email, phone, number, url
            ttl: Cache lifetime
            media: Media URL
            media_type: Media type

        Returns:
            str: Form ID
        """
        form_id = self.create_inline_form(
            text=text,
            buttons=buttons,
            media=media,
            media_type=media_type,
            ttl=ttl,
        )

        if fields:
            form_data = self.get_inline_form(form_id)
            form_data["validation_fields"] = fields
            self.kernel.cache.set(form_id, form_data, ttl=ttl)

        return form_id

    def validate_form_data(self, form_id: str, data: dict) -> dict[str, Any]:
        """
        Validates form data.

        Args:
            form_id: Form ID
            data: Data to validate

        Returns:
            dict: {"valid": bool, "errors": list}
        """
        form = self.get_inline_form(form_id)
        if not form:
            return {"valid": False, "errors": ["Form not found or expired"]}

        errors = []
        fields = form.get("validation_fields", [])

        for field in fields:
            name = field.get("name")
            f_type = field.get("type", "text")
            required = field.get("required", False)

            value = data.get(name)
            if required and not value:
                errors.append(f"Field '{name}' is required")
                continue

            if value:
                if f_type == "email" and "@" not in value:
                    errors.append(f"Invalid email format for '{name}'")
                elif f_type == "phone" and not value.replace("+", "").isdigit():
                    errors.append(f"Invalid phone format for '{name}'")
                elif (
                    f_type == "number"
                    and not value.replace(".", "").replace("-", "").isdigit()
                ):
                    errors.append(f"Invalid number format for '{name}'")
                elif f_type == "url" and not value.startswith(("http://", "https://")):
                    errors.append(f"Invalid URL format for '{name}'")

        return {"valid": len(errors) == 0, "errors": errors}

    def build_buttons_dict(
        self,
        buttons: list[dict | list],
    ) -> list[list[dict]]:
        """
        Converts buttons from dict format to inline keyboard format.

        Args:
            buttons: [{"text": "...", "type": "callback", "data": "..."}, ...]

        Returns:
            list: [[{"text": ..., "callback_data": ...}, ...], ...]
        """
        result = []
        for row in buttons:
            if not isinstance(row, list):
                row = [row]
            kb_row = []
            for btn in row:
                source = (
                    self._dict_to_button(btn)
                    if isinstance(btn, dict) and callable(btn.get("callback"))
                    else btn
                )
                rendered = build_inline_button(source) if source else None
                if rendered:
                    kb_row.append(rendered)
            if kb_row:
                result.append(kb_row)
        return result

    def _make_form_id(self):
        return f"form_{uuid.uuid4().hex[:16]}"

    def _normalize_buttons(self, buttons, ttl: int | None = None):
        """Converts buttons to unified format (list of rows)."""
        if hasattr(buttons, "rows"):
            buttons = buttons.rows

        # Consolidate the three redundant falsy checks into one
        if not buttons or not isinstance(buttons, list):
            return None

        # Single-level list → each item in a separate row.
        if not isinstance(buttons[0], list):
            parsed = []
            for item in buttons:
                btn = self._button_to_telethon(item, ttl=ttl)
                if btn:
                    parsed.append([btn])
            return parsed or None

        # List of rows
        if isinstance(buttons[0], list):
            parsed = []
            for row in buttons:
                if not isinstance(row, list):
                    row = [row]
                parsed_row = []
                for item in row:
                    btn = self._button_to_telethon(item, ttl=ttl)
                    if btn:
                        parsed_row.append(btn)
                if parsed_row:
                    parsed.append(parsed_row)
            return parsed or None

        return None

    def _button_to_telethon(self, button, ttl: int | None = None):
        if isinstance(button, InlineButton):
            return self._dict_to_button(button.to_dict(), ttl=ttl)
        if isinstance(button, dict):
            return self._dict_to_button(button, ttl=ttl)
        return button

    def _dict_to_button(self, btn_dict, ttl: int | None = None):
        if not isinstance(btn_dict, dict):
            return None

        default_text = getattr(self, "lang", {}).get("btn_default", "Button")
        text = btn_dict.get("text", default_text)
        b_type = btn_dict.get("type", "callback").lower()

        # If no explicit type, detect from keys (hikka style)
        if (
            b_type == "callback"
            and not btn_dict.get("callback")
            and not btn_dict.get("data")
            and not btn_dict.get("callback_data")
        ):
            if "url" in btn_dict:
                b_type = "url"
            elif (
                "switch" in btn_dict
                or "input" in btn_dict
                or "switch_inline_query" in btn_dict
                or "switch_inline_query_current_chat" in btn_dict
            ):
                b_type = "switch"
            elif "phone" in btn_dict:
                b_type = "phone"
            elif "location" in btn_dict:
                b_type = "location"
            elif "game" in btn_dict:
                b_type = "game"

        icon = btn_dict.get("icon")
        style = btn_dict.get("style")

        if b_type == "callback":
            # Support both traditional byte data and callable callbacks with
            # auto-generated callback tokens.
            data = btn_dict.get("data", btn_dict.get("callback_data", ""))
            callback = btn_dict.get("callback")

            if callable(callback):
                data = register_inline_callback(
                    self.kernel,
                    callback,
                    args=btn_dict.get("args", []),
                    kwargs=btn_dict.get("kwargs", {}),
                    ttl=ttl or 3600,
                    token=btn_dict.get("token"),
                )

            if isinstance(data, str):
                data = data.encode()
            return Button.inline(text, data, icon=icon, style=style)
        if b_type == "url":
            url = btn_dict.get("url", btn_dict.get("data", ""))
            return Button.url(text, url, icon=icon, style=style)
        if b_type == "switch":
            # Canonical MCUB dictionaries (produced by InlineButton.switch and
            # hikka_compat) carry the ready switch query directly. Honour it
            # before falling back to hikka-style query/hint/input fields.
            if "switch_inline_query_current_chat" in btn_dict:
                query = str(btn_dict.get("switch_inline_query_current_chat") or "")
                same_peer = True
            elif "switch_inline_query" in btn_dict:
                query = str(btn_dict.get("switch_inline_query") or "")
                same_peer = False
            else:
                switch_value = btn_dict.get("switch")
                query = str(
                    btn_dict.get("hint")
                    or btn_dict.get("query")
                    or (switch_value if isinstance(switch_value, str) else "")
                    or btn_dict.get("input")
                    or ""
                )
                same_peer = bool(btn_dict.get("same_peer", False)) or bool(
                    btn_dict.get("hint") or btn_dict.get("input")
                )
            return Button.switch_inline(
                text, query, same_peer=same_peer, icon=icon, style=style
            )
        if b_type == "phone":
            return Button.request_phone(text, icon=icon, style=style)
        if b_type == "location":
            return Button.request_location(text, icon=icon, style=style)
        if b_type == "game":
            return Button.game(text, icon=icon, style=style)
        return None

    def _parse_json_buttons(self, json_str):
        """Пapcит JSON cтpoкy c oпиcaниeм кнoпoк."""
        try:
            data = json.loads(json_str)
            markup = []

            def make_btn(btn_dict):
                if not isinstance(btn_dict, dict):
                    return None
                return self._dict_to_button(btn_dict)

            if isinstance(data, list):
                for row in data:
                    if isinstance(row, list):
                        current_row = [make_btn(b) for b in row if isinstance(b, dict)]
                        markup.append([b for b in current_row if b])
                    elif isinstance(row, dict):
                        btn = make_btn(row)
                        if btn:
                            markup.append([btn])
            elif isinstance(data, dict):
                btn = make_btn(data)
                if btn:
                    markup.append([btn])
            return markup
        except Exception as e:
            # json.JSONDecodeError is a subclass of ValueError which is a
            # subclass of Exception - no need to list it separately
            self.kernel.logger.warning(f"{self.lang['json_parsing_error']}: {e}")
            return []

    def _cleanup_inline_callback_map(self, force: bool = False) -> None:
        """Drop expired auto-generated callback tokens to keep the map small.

        Args:
            force: If True, cleanup regardless of interval. Otherwise, cleanup
                   only if enough time has passed since last cleanup.
        """
        now = time.time()
        if not force and (now - self._last_cleanup_time) < self._cleanup_interval:
            return

        self._last_cleanup_time = now
        cb_map = getattr(self.kernel, "inline_callback_map", None)
        before = len(cb_map) if cb_map else 0
        cleanup_inline_callback_map(self.kernel)
        cb_map = getattr(self.kernel, "inline_callback_map", None)
        removed = before - (len(cb_map) if cb_map else 0)
        if removed:
            self.kernel.logger.debug(
                f"[InlineHandlers] cleaned {removed} expired callbacks"
            )

    @staticmethod
    def _callback_entry_allows_user(entry: dict | None, sender_id: int | None) -> bool:
        if not isinstance(entry, dict):
            return False
        if entry.get("allow_all"):
            return True

        allow_user = entry.get("allow_user")
        if allow_user == "all":
            return True
        if allow_user is None:
            return False
        if isinstance(allow_user, int):
            return sender_id == allow_user
        if isinstance(allow_user, (list, tuple, set)):
            return sender_id in allow_user
        return False

    def _cache_inline_denial(
        self,
        sender_id: int,
        query: str,
        *,
        command: str | None = None,
        trusted: bool = False,
    ) -> bytes | None:
        """Cache an inline denial and return compact callback data."""
        cache = getattr(self, "_denial_cache", None)
        if cache is None:
            cache = TTLCache(max_size=256, ttl=self.INLINE_DENIAL_TTL)
            self._denial_cache = cache

        token = uuid.uuid4().hex
        cache.set(
            f"inline:denial:{token}",
            {
                "sender_id": sender_id,
                "query": query,
                "command": command,
                "trusted": trusted,
            },
            ttl=self.INLINE_DENIAL_TTL,
        )
        return f"{self.INLINE_DENIAL_CALLBACK_PREFIX}{token}".encode()

    def _get_inline_denial(self, data_str: str, sender_id: int) -> dict | None:
        """Resolve cached denial data only for the user who made the query."""
        if not data_str.startswith(self.INLINE_DENIAL_CALLBACK_PREFIX):
            return None
        token = data_str.removeprefix(self.INLINE_DENIAL_CALLBACK_PREFIX)
        if len(token) != 32 or not token.isascii() or not token.isalnum():
            return None

        cache = getattr(self, "_denial_cache", None)
        entry = cache.get(f"inline:denial:{token}") if cache is not None else None
        if not isinstance(entry, dict) or entry.get("sender_id") != sender_id:
            return None
        return entry

    async def _handle_inline_denial_reason(self, event: Any, data_str: str) -> None:
        entry = self._get_inline_denial(data_str, event.sender_id)
        if entry is None:
            await event.answer(self.lang["form_expired"], alert=True)
            return

        command = entry.get("command")
        if entry.get("trusted") and command:
            reason = self.lang(
                "no_access_reason_trusted", cmd=html.escape(str(command))
            )
        else:
            reason = self.lang["no_access_reason"]

        await event.edit(
            f"{self.EMOJI_BLOCK} <b>{reason}</b>\n"
            f"<blockquote>{self.EMOJI_SHIELD} "
            f"{self.lang['no_access_id']}: {event.sender_id}</blockquote>",
            parse_mode="html",
            buttons=[[Button.inline(" ", b"null", style="success")]],
        )

    async def _save_inline_temp_data(
        self, temp_uuid: str, query_args: str, entry: dict
    ) -> None:
        """Save inline_temp data to cache for later retrieval on UpdateBotInlineSend."""
        if not hasattr(self.kernel, "cache"):
            return
        temp_data = {
            "handler": entry.get("handler"),
            "data": entry.get("data"),
            "query_args": query_args,
            "module_name": entry.get("module_name"),
            "allow_user": entry.get("allow_user"),
            "allow_ttl": entry.get("allow_ttl", 100),
        }
        self.kernel.cache.set(
            f"inline_temp_{temp_uuid}", temp_data, ttl=entry.get("expires_at", 300)
        )

    def _cleanup_inline_temp(self, force: bool = False) -> int:
        """Clean up expired temporary inline handlers."""
        if not hasattr(self.kernel, "_inline_temp_map"):
            return 0

        now = time.time()
        removed = 0

        for temp_uuid in list(self.kernel._inline_temp_map.keys()):
            entry = self.kernel._inline_temp_map.get(temp_uuid)
            if not entry:
                continue
            expires_at = entry.get("expires_at")
            if force or (expires_at and expires_at < now):
                del self.kernel._inline_temp_map[temp_uuid]
                self.kernel.cache.pop(f"inline_temp_{temp_uuid}", None)
                removed += 1

        if removed:
            self.kernel.logger.debug(
                f"[InlineHandlers] cleaned {removed} expired inline_temp handlers"
            )
        return removed

    async def _start_cleanup_task(self) -> None:
        """Start background task for periodic cleanup."""

        async def _periodic_cleanup():
            while True:
                await asyncio.sleep(60)
                self._cleanup_inline_callback_map(force=True)
                self._cleanup_inline_temp(force=False)

        self._cleanup_task = asyncio.create_task(_periodic_cleanup())

    async def check_admin(self, event):
        try:
            user_id = int(event.sender_id)
            if getattr(self, "_inline_manager", False):
                result = await self._inline_manager.is_allowed(user_id, context=event)
            else:
                result = False

            return result
        except (ValueError, TypeError) as e:
            self.kernel.logger.error(f"Oшибкa в check_admin: {e}")
            return False

    async def register_handlers(self):
        """Registers all handlers for the bot.

        Registers Telethon event handlers that delegate to adapter methods.
        These methods can also be called directly from aiogram handlers.
        """
        if getattr(self.bot_client, "_mcub_inline_handlers_registered", False):
            self.kernel.logger.debug(
                "[InlineHandlers] handlers already registered, skipping"
            )
            return
        self.bot_client._mcub_inline_handlers_registered = True

        await self._start_cleanup_task()

        @self.bot_client.on(events.InlineQuery)
        async def inline_query_handler(event):
            await self.process_inline_query(event)

        @self.bot_client.on(events.CallbackQuery)
        async def callback_query_handler(event):
            await self.process_callback_query(event)

    async def _guest_inline_article(
        self, event: Any, query: str, *, has_inline: bool = False
    ) -> Any | None:
        parts = query.split(maxsplit=1)
        handlers = getattr(self.kernel, "guest_handler", None)
        dispatcher = getattr(self.kernel, "dispatcher", None)
        if (
            not parts
            or not isinstance(handlers, dict)
            or not handlers
            or dispatcher is None
        ):
            return None

        cmd = dispatcher.resolve_guest_command(parts[0])
        if cmd is None or not callable(handlers.get(cmd)):
            return None
        owner = (getattr(self.kernel, "guest_handler_owners", None) or {}).get(cmd)
        if not dispatcher._guest_owner_alive(owner) or not self._should_deliver(
            event, owner, "command"
        ):
            return None
        if not await dispatcher._guest_sender_allowed(event, cmd):
            return None
        invocation = f"{cmd} {parts[1]}".rstrip() if len(parts) > 1 else cmd
        title = "guest_inline_also" if has_inline else "guest_inline_only"
        button = cb_make_button(
            self.kernel,
            self.lang["execute"],
            self._execute_guest_callback,
            args=[event.sender_id, cmd, invocation],
        )
        article = self._build_article_result(
            event,
            self.lang[title],
            html.escape(f"executive: {invocation}"),
            description=self.lang("guest_inline_send", command=invocation),
            buttons=[[button]],
            parse_mode="html",
        )
        return await article if inspect.isawaitable(article) else article

    async def _guest_callback_form(self, event: Any, client: Any, user_id: int) -> Any:
        message = getattr(event, "message", None)
        if isinstance(message, types.Message):
            return message
        if message is not None and getattr(message, "chat", None) is not None:
            return await client.get_messages(message.chat.id, ids=message.message_id)

        query = getattr(event, "query", None) or getattr(event, "_q", event)
        if isinstance(query, UpdateBotCallbackQuery):
            return await client.get_messages(query.peer, ids=query.msg_id)
        if isinstance(query, UpdateInlineBotCallbackQuery):
            inline_id = query.msg_id
        else:
            encoded = getattr(query, "inline_message_id", None)
            if not encoded:
                return None
            try:
                raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            except (ValueError, binascii.Error):
                return None
            if len(raw) == struct.calcsize("<iqiq"):
                inline_id = types.InputBotInlineMessageID64(
                    *struct.unpack("<iqiq", raw)
                )
            elif len(raw) == struct.calcsize("<iqq"):
                inline_id = types.InputBotInlineMessageID(*struct.unpack("<iqq", raw))
            else:
                return None

        if hasattr(inline_id, "owner_id"):
            message_id, owner_id = inline_id.id, inline_id.owner_id
        else:
            message_id, owner_id = struct.unpack("<ii", struct.pack("<q", inline_id.id))

        if owner_id < 0:
            peer = types.PeerChannel(-owner_id)
        elif owner_id == user_id:
            # In private chats and basic groups the id belongs to the sender.
            peer = None
        else:
            return None
        return await client.get_messages(peer, ids=message_id)

    async def _execute_guest_callback(
        self, call: Any, sender_id: int, cmd: str, invocation: str
    ) -> None:
        client = self.kernel.client
        if (
            call.sender_id != sender_id
            or sender_id != self.kernel.ADMIN_ID
            or await client.is_bot()
        ):
            await call.answer(self.lang["no_access"], alert=True)
            return

        event = await self._guest_callback_form(call, client, sender_id)
        if event is None or event.raw_text != f"executive: {invocation}":
            await call.answer(self.lang["form_expired"], alert=True)
            return

        dispatcher = self.kernel.dispatcher
        owner = (getattr(self.kernel, "guest_handler_owners", None) or {}).get(cmd)
        context = SimpleNamespace(
            sender_id=sender_id,
            chat_id=event.chat_id,
            is_private=event.is_private,
            is_group=event.is_group,
            is_channel=event.is_channel,
            message=event,
        )
        if (
            not callable((getattr(self.kernel, "guest_handler", None) or {}).get(cmd))
            or not dispatcher._guest_owner_alive(owner)
            or not self._should_deliver(context, owner, "command")
            or not await dispatcher._guest_sender_allowed(context, cmd)
        ):
            await call.answer(self.lang["no_access"], alert=True)
            return

        username = await dispatcher._guest_bot_username(None)
        if not username:
            await call.answer(self.lang["critical_error"], alert=True)
            return
        mention = f"@{username}"
        await self.kernel.client.send_message(
            event.chat_id,
            f"{mention} {invocation}",
            reply_to=event.reply_to_msg_id,
            topic=getattr(event.reply_to, "reply_to_top_id", None),
            parse_mode=None,
            formatting_entities=[MessageEntityMention(offset=0, length=len(mention))],
        )
        await call.answer()

    async def _answer_guest_inline(
        self, event: Any, query: str, *, has_inline: bool = False
    ) -> bool:
        article = await self._guest_inline_article(event, query, has_inline=has_inline)
        if article is None:
            return False
        await self._answer_inline_query(
            event, [article], cache_time=0, is_personal=True
        )
        return True

    async def process_inline_query(self, event: Any) -> None:
        """Process an inline query event.

        Extracted into a separate method so it can be called from both
        Telethon and aiogram event handlers without duplication.
        Aiogram events are wrapped in a Telethon-compatible adapter.

        Args:
            event: Telethon InlineQuery event or aiogram InlineQuery.
        """

        event = self._wrap_aiogram_inline_query(event)

        try:
            query = event.text or ""
            if self._dedup_runtime_event(
                "query", self._inline_query_dedup_key(event, query)
            ):
                self.kernel.logger.debug(
                    "[InlineHandlers] duplicate inline query ignored"
                )
                return

            if not await self.check_admin(event):
                # A named command grant does not imply access to the inline menu.
                parts = query.split(maxsplit=1)
                cmd = parts[0].lower() if parts else ""
                if cmd in self.kernel.inline_handlers and cmd not in (
                    getattr(self.kernel, "_inline_temp_map", None) or {}
                ):
                    handled = await self._dispatch_inline_handler(cmd, query, event)
                    if not handled:
                        await self._answer_guest_inline(event, query, has_inline=True)
                    return
                if await self._answer_guest_inline(event, query):
                    return
                denial_callback = self._cache_inline_denial(
                    event.sender_id,
                    query,
                )
                denial_buttons = (
                    [
                        [
                            Button.inline(
                                self.lang["no_access_why"],
                                denial_callback,
                                style="danger",
                            )
                        ]
                    ]
                    if denial_callback is not None
                    else None
                )
                await self._answer_inline_query(
                    event,
                    [
                        event.builder.article(
                            self.lang["no_access"],
                            text=(
                                f"{self.EMOJI_BLOCK} {self.lang['no_access']}\n"
                                f"<blockquote>{self.EMOJI_SHIELD} {self.lang['no_access_id']}: {event.sender_id}</blockquote>"
                            ),
                            parse_mode="html",
                            buttons=denial_buttons,
                        )
                    ],
                    cache_time=0,
                    is_personal=True,
                )
                return

            if not query.strip():
                results = []
                modules_count = len(self.kernel.loaded_modules) + len(
                    self.kernel.system_modules
                )

                info_text = (
                    f"{self.EMOJI_CRYSTAL} <b>{self.lang['mcub_bot_title']}</b>\n"
                    f"<blockquote>{self.EMOJI_SHIELD} {self.lang['version']}: {self.kernel.VERSION}</blockquote>\n"
                    f"<blockquote>{self.EMOJI_TOT} {self.lang['modules']}: {modules_count}</blockquote>\n"
                )

                thumb = InputWebDocument(
                    url="https://x0.at/Bz-z.png",
                    size=0,
                    mime_type="image/png",
                    attributes=[],
                )

                results.append(
                    event.builder.article(
                        "MCUB Info",
                        text=info_text,
                        description=self.lang["info_description"],
                        parse_mode="html",
                        thumb=thumb,
                    )
                )

                for pattern, handler in self.kernel.inline_handlers.items():
                    if callable(self._inline_manager):
                        self._inline_manager.is_allowed(event.sender_id, pattern)
                        continue

                    if len(results) >= 50:
                        break
                    docstring = getattr(handler, "__doc__", None) or "кoмaндa"
                    cmd_text = (
                        f"{self.EMOJI_TELESCOPE} <b>{self.lang['command']}:</b>"
                        f" <code>{html.escape(pattern)}</code>\n\n"
                    )
                    thumb_cmd = InputWebDocument(
                        url="https://x0.at/PVWT.png",
                        size=0,
                        mime_type="image/png",
                        attributes=[],
                    )
                    results.append(
                        event.builder.article(
                            f"{self.lang['command']}: {pattern[:20]}",
                            text=cmd_text,
                            parse_mode="html",
                            thumb=thumb_cmd,
                            description=html.escape(docstring.strip()),
                            buttons=[
                                [
                                    Button.switch_inline(
                                        f"🏄 {self.lang['execute']}: {pattern}",
                                        query=pattern,
                                        same_peer=True,
                                    )
                                ]
                            ],
                        )
                    )

                if len(results) == 1:
                    no_cmds_text = (
                        f"{self.EMOJI_CRYSTAL} <b>{self.lang['mcub_bot_title']}</b>\n\n"
                        f"{self.EMOJI_BLOCK} <i>{self.lang['no_commands']}</i>\n\n"
                    )
                    thumb_not_found = InputWebDocument(
                        url="https://x0.at/Eusf.png",
                        size=0,
                        mime_type="image/png",
                        attributes=[],
                    )
                    results.append(
                        event.builder.article(
                            self.lang["no_commands"],
                            text=no_cmds_text,
                            parse_mode="html",
                            thumb=thumb_not_found,
                        )
                    )

                await event.answer(results)
                return

            query_cmd = query.lower().split()[0] if query.strip() else ""
            query_args = ""
            if query.strip() and " " in query:
                query_args = query.split(" ", 1)[1]
            self.kernel.logger.debug(
                f"[InlineHandlers] query_cmd={query_cmd}, query={query}"
            )

            temp_map = getattr(self.kernel, "_inline_temp_map", None)
            if temp_map and query_cmd in temp_map:
                entry = temp_map[query_cmd]
                if not self._should_deliver(
                    event,
                    entry.get("module_name"),
                    "inline_temp",
                ):
                    no_access_text = (
                        f"{self.EMOJI_BLOCK} <b>{self.lang['no_access']}</b>"
                    )
                    await self._answer_inline_query(
                        event,
                        [
                            self._build_article_result(
                                event,
                                self.lang["no_access"],
                                no_access_text,
                            )
                        ],
                        cache_time=0,
                    )
                    return
                article_callable = entry.get("article")
                try:
                    if article_callable:
                        builder = article_callable(event)
                        if hasattr(builder, "id"):
                            builder.id = query_cmd
                    else:
                        thumb_paper = InputWebDocument(
                            url="https://x0.at/GNEy.png",
                            size=0,
                            mime_type="image/png",
                            attributes=[],
                        )
                        if not getattr(event, "sender_id", False) == getattr(
                            self.kernel, "ADMIN_ID", False
                        ):
                            tip = "\n🗿 <em>The message will not be deleted on its own....</em>"
                        else:
                            tip = "\n⏳ <em>This message will be deleted!</em>"

                        builder = event.builder.article(
                            id=query_cmd,
                            title="💣 Do not delete ID!",
                            description="✏️ Write the meaning...",
                            text=(
                                f"🎲 <strong><a href='tg://btn/{html.escape(query_cmd, quote=True)}'>"
                                "I send a request to the module...​</a></strong>"
                            )
                            + tip,
                            parse_mode="html",
                            thumb=thumb_paper,
                        )

                    self.kernel.logger.debug(
                        "[InlineHandlers] inline_temp found: "
                        "query_cmd=%s query_args=%r "
                        "handler=%s data=%r allow_user=%r",
                        query_cmd,
                        query_args,
                        entry.get("handler"),
                        entry.get("data"),
                        entry.get("allow_user"),
                    )

                    entry["user_id"] = event.sender_id
                    await self._save_inline_temp_data(query_cmd, query_args, entry)
                    await event.answer([builder])
                    return
                except Exception as e:
                    self.kernel.logger.error(f"inline_temp article error: {e}")
                    await event.answer(
                        [event.builder.article("Error", text=f"Error: {e}")]
                    )
                    return

            if await self._dispatch_inline_handler(query_cmd, query, event):
                return

            if query.startswith("form_"):
                form_data = self.get_inline_form(query)
                if form_data:
                    media = form_data.get("media")
                    mtype = (form_data.get("media_type") or "photo").lower()
                    buttons = form_data.get("buttons")
                    text = form_data["text"]
                    parse_mode = form_data.get("parse_mode") or "html"
                    rich_text = form_data.get("rich_text")
                    rich_message = form_data.get("rich_message")

                    if rich_text is not None or rich_message is not None:
                        media_kwargs = self._build_article_media_kwargs(media, mtype)
                        article_kwargs = {
                            "id": query,
                            "buttons": buttons,
                            "rich_text": rich_text,
                            "rich_parse_mode": form_data.get("rich_parse_mode")
                            or "html",
                            "rich_message": rich_message,
                            "rich_rtl": form_data.get("rich_rtl"),
                            "rich_noautolink": form_data.get("rich_noautolink"),
                            "rich_files": form_data.get("rich_files"),
                        }
                        article_kwargs.update(media_kwargs)
                        try:
                            builder = event.builder.article(
                                "Inline Form",
                                **article_kwargs,
                            )
                        except TypeError:
                            # Older adapters/Bot API fall back to a normal
                            # formatted article instead of failing the form.
                            try:
                                builder = event.builder.article(
                                    "Inline Form",
                                    id=query,
                                    text=text,
                                    buttons=buttons,
                                    parse_mode=parse_mode,
                                    **media_kwargs,
                                )
                            except TypeError:
                                builder = event.builder.article(
                                    "Inline Form",
                                    id=query,
                                    text=text,
                                    buttons=buttons,
                                    parse_mode=parse_mode,
                                )
                        await event.answer([builder])
                        return

                    _bot_token = self.kernel.config.get(bot_token_key(self.kernel))

                    if not _bot_token:
                        builder = event.builder.article(
                            "Inline Form",
                            id=query,
                            text=text,
                            buttons=buttons,
                            parse_mode=parse_mode,
                        )
                        await event.answer([builder])
                        return

                    if media:
                        _result_obj = build_inline_result_media(
                            media_url=media,
                            media_type=mtype,
                            text=text,
                            title="Media",
                            result_id=query,
                        )
                    else:
                        _result_obj = build_inline_result_text(
                            title="Inline Form",
                            text=text,
                            result_id=query,
                        )

                    if buttons:
                        _result_obj = add_inline_keyboard_to_result(
                            _result_obj, buttons
                        )

                    _data = await self.answer_inline_query_custom(
                        inline_query_id=str(event.query.query_id),
                        results=[_result_obj],
                        cache_time=0,
                        is_personal=False,
                    )
                    if not _data.get("ok"):
                        self.kernel.logger.error(
                            f"Bot API answerInlineQuery error: {_data}"
                        )
                    return
                else:
                    await event.answer(
                        [
                            event.builder.article(
                                self.lang["form_not_found"],
                                text=(
                                    f"{self.EMOJI_BLOCK} <b>{self.lang['form_expired']}</b>\n"
                                    f"<i>{self.lang['form_id']}: <code>{html.escape(query)}</code></i>"
                                ),
                                parse_mode="html",
                            )
                        ]
                    )
                return

            if await self._answer_guest_inline(
                event, query, has_inline=query_cmd in self.kernel.inline_handlers
            ):
                return
            try:
                await event.answer()
            except Exception as answer_error:
                await self.error_article(event, answer_error)

        except Exception as e:
            error_traceback = "".join(
                traceback.format_exception(type(e), e, e.__traceback__)
            )
            self.kernel.logger.error(f"{self.lang['error']}: {e}")
            self.kernel.logger.error(f"Full traceback: {error_traceback}")
            await self.error_article(event, e)

    async def error_article(self, event, error) -> None:
        e = error
        error_traceback = "".join(
            traceback.format_exception(type(e), e, e.__traceback__)
        )
        thumb = InputWebDocument(
            url="https://kappa.lol/qNFKBT",
            size=0,
            mime_type="image/jpeg",
            attributes=[],
        )
        try:
            await event.answer(
                [
                    event.builder.article(
                        "Error",
                        text=f"🃏 {self.lang['error']}:\n <pre>{html.escape(error_traceback)}</pre>",
                        description=f"{self.lang['error_description']}: {str(e)[:50]}",
                        parse_mode="html",
                        thumb=thumb,
                    )
                ]
            )
        except Exception as answer_error:
            self.kernel.logger.error(
                f"Inline query error answer failed: {answer_error}"
            )
            if getattr(self.kernel, "handler_error", False):
                await self.kernel.handle_error(
                    answer_error,
                    message="Inline query error answer failed",
                    event=event,
                )

    async def process_callback_query(self, event: Any) -> None:
        """Process a callback query event.

        Extracted into a separate method so it can be called from both
        Telethon and aiogram event handlers without duplication.
        Aiogram events are wrapped in a Telethon-compatible adapter.

        Args:
            event: Telethon CallbackQuery event or aiogram CallbackQuery.
        """

        event = self._wrap_aiogram_callback_query(event)

        try:
            if not event.data:
                return

            data_str = (
                event.data.decode("utf-8")
                if isinstance(event.data, bytes)
                else str(event.data)
            )
            if self._dedup_runtime_event(
                "callback", self._callback_dedup_key(event, data_str)
            ):
                self.kernel.logger.debug("[InlineHandlers] duplicate callback ignored")
                return

            if data_str.startswith(self.INLINE_DENIAL_CALLBACK_PREFIX):
                await self._handle_inline_denial_reason(event, data_str)
                return

            # Resolve the per-button user grant, then let centralized security
            # rules (especially explicit blocks) make the final decision.
            self._cleanup_inline_callback_map()
            with self._cb_lock:
                cb_map = getattr(self.kernel, "inline_callback_map", None) or {}
            entry = cb_map.get(data_str)
            if hasattr(self.kernel, "is_allow"):
                callback_user_allowed = self._callback_entry_allows_user(
                    entry, event.sender_id
                )
                callback_permissions = getattr(
                    self.kernel, "callback_permissions", None
                )
                if (
                    callback_permissions is not None
                    and callback_permissions.is_allowed(event.sender_id, data_str)
                ):
                    callback_user_allowed = True
                is_allowed = await self.kernel.is_allow(
                    "button",
                    "callback",
                    event.sender_id,
                    context=event,
                    allow_user=event.sender_id if callback_user_allowed else None,
                )
            else:
                is_allowed = self._callback_entry_allows_user(entry, event.sender_id)
                callback_permissions = getattr(
                    self.kernel, "callback_permissions", None
                )
                if not is_allowed:
                    is_allowed = await self.check_admin(event)
                if not is_allowed and callback_permissions is not None:
                    is_allowed = callback_permissions.is_allowed(
                        event.sender_id, data_str
                    )
            if not is_allowed:
                return await event.answer(self.lang["no_access"], alert=False)
            # 1. Built-in service callbacks
            if data_str.startswith("show_tb:"):
                await self._handle_show_traceback(event, data_str)
            elif data_str.startswith("find_similar:"):
                await self._handle_find_similar(event, data_str)
            elif data_str.startswith("mute_err:"):
                await self._handle_mute_error(event, data_str)

            if entry is None:
                entry = cb_map.get(data_str)

            if entry:
                if entry.get("expires_at") and entry["expires_at"] < time.time():
                    with self._cb_lock:
                        cb_map.pop(data_str, None)
                    return await event.answer(self.lang["form_expired"], alert=False)

                handler = entry.get("handler")
                if callable(handler):
                    if not self._should_deliver(
                        event,
                        entry.get("module_name"),
                        "callback",
                    ):
                        return await event.answer(self.lang["no_access"], alert=False)
                    try:
                        from core.lib.types import InlineMessage

                        call_args = list(entry.get("args", []))
                        call_kwargs = dict(entry.get("kwargs", {}))
                        if "data" not in call_kwargs and entry.get("data") is not None:
                            call_kwargs["data"] = entry.get("data")
                        await handler(
                            InlineMessage(event, kernel=self.kernel),
                            *call_args,
                            **call_kwargs,
                        )
                    except Exception:
                        self.kernel.logger.error(
                            "Inline callback handler error: %s",
                            traceback.format_exc(),
                        )
                        await event.answer(self.lang["critical_error"], alert=True)
                    return
                elif entry.get("kwargs", {}).get("url"):
                    return

            # 3. Legacy prefix/pattern handlers
            for pattern, handler in list(self.kernel.callback_handlers.items()):
                p_str = pattern.decode() if isinstance(pattern, bytes) else str(pattern)
                if data_str.startswith(p_str):
                    handler_func = getattr(handler, "__func__", handler)
                    module_name = getattr(
                        handler,
                        "__mcub_module_name__",
                        None,
                    ) or getattr(handler_func, "__mcub_module_name__", None)
                    if module_name is None:
                        module_name = getattr(handler, "__module__", None)
                    if not self._should_deliver(event, module_name, "callback_handler"):
                        return await event.answer(self.lang["no_access"], alert=False)
                    await handler(event)

        except Exception as e:
            error_traceback = "".join(
                traceback.format_exception(type(e), e, e.__traceback__)
            )
            self.kernel.logger.error(f"Error callback_handlers: {error_traceback}")
            if getattr(self.kernel, "handler_error", False):
                await self.kernel.handle_error(
                    e, message="Error callback_handlers", event=event
                )
            await event.answer(f"error: {e}")

    async def _handle_show_traceback(self, event, data_str: str) -> None:
        """Show the stored traceback for a given error ID."""
        try:
            # Format is always "show_tb:{error_id}"
            parts = data_str.split(":", 1)
            if len(parts) < 2 or not parts[1]:
                return await event.answer(
                    f"⚠️ {self.lang['traceback_invalid_id']}", alert=True
                )

            error_id = parts[1]
            traceback_text = self.kernel.cache.get(f"tb_{error_id}")

            if not traceback_text:
                return await event.answer(
                    f"⚠️ {self.lang['traceback_expired']}", alert=True
                )

            # traceback_text is already HTML-formatted by ErrorFormatter
            if len(traceback_text) > 3800:
                traceback_text = (
                    traceback_text[:3800] + "\n<code>... [truncated]</code>"
                )

            await event.edit(
                f"<b>{self.lang['full_traceback']}:</b>\n{traceback_text}",
                parse_mode="html",
                buttons=None,
            )
        except Exception as e:
            self.kernel.logger.error(
                "Error _handle_show_traceback: %s",
                "".join(traceback.format_exception(type(e), e, e.__traceback__)),
            )
            await event.answer(f"{self.lang['critical_error']}: {e}", alert=True)

    async def _handle_find_similar(self, event, data_str: str) -> None:
        """Show inline buttons for all recorded errors from the same source function."""
        try:
            parts = data_str.split(":", 1)
            if len(parts) < 2 or not parts[1]:
                return await event.answer(
                    f"⚠️ {self.lang['invalid_request']}", alert=True
                )

            func_hash = parts[1]

            # KernelLogger may be exposed under various attribute names
            klogger = getattr(self.kernel, "klogger", None) or getattr(
                self.kernel, "kernel_logger", None
            )
            if klogger is not None:
                similar_ids = klogger.get_similar_errors_by_hash(func_hash)
            else:
                # Fallback: access cache directly
                raw = self.kernel.cache.get(f"similar:{func_hash}")
                similar_ids = list(raw) if raw else []

            if not similar_ids:
                return await event.answer(
                    f"📋 {self.lang['no_similar_errors']}", alert=True
                )

            buttons = [
                [Button.inline(f"🔍 {eid}", data=f"show_tb:{eid}")]
                for eid in similar_ids
            ]
            await event.edit(
                f"📋 <b>{self.lang['similar_errors']} ({len(similar_ids)}):</b>",
                parse_mode="html",
                buttons=buttons,
            )
        except Exception as e:
            self.kernel.logger.error(f"Error _handle_find_similar: {e}")
            await event.answer(f"{self.lang['critical_error']}: {e}", alert=True)

    async def _handle_mute_error(self, event, data_str: str) -> None:
        """Mute a specific error type+source for one hour."""
        try:
            # New format: "mute_err:{token}". The full source is stored in cache.
            # Old format "mute_err:{error_type}:{source}" is kept as a fallback.
            parts = data_str.split(":", 2)
            if len(parts) < 2 or not parts[1]:
                return await event.answer(
                    f"⚠️ {self.lang['invalid_format']}", alert=True
                )

            klogger = getattr(self.kernel, "klogger", None) or getattr(
                self.kernel, "kernel_logger", None
            )
            error_type = ""
            source = ""
            if len(parts) == 2 and klogger is not None:
                target = klogger.get_mute_target(parts[1])
                if target:
                    error_type = target["error_type"]
                    source = target["source"]
            elif len(parts) >= 3:
                error_type, source = parts[1], parts[2]

            if not error_type or not source:
                return await event.answer(
                    f"⚠️ {self.lang['invalid_request']}", alert=True
                )

            if klogger is not None:
                klogger.mute_error(error_type, source)
            else:
                # Fallback: write directly to cache
                self.kernel.cache.set(f"mute:{error_type}:{source}", True, ttl=3600)

            await event.answer(
                f"🔕 {self.lang('muted_for_hour', error_type=html.escape(error_type), source=html.escape(source))}",
                alert=True,
            )
        except Exception as e:
            self.kernel.logger.error(f"Error _handle_mute_error: {e}")
            await event.answer(f"{self.lang['critical_error']}: {e}", alert=True)

    async def _dispatch_inline_handler(self, cmd: str, raw_query: str, event) -> bool:
        """Route to a user inline handler once, supporting hikka proxy if needed."""
        self.kernel.logger.debug(f"[InlineHandlers] _dispatch_inline_handler cmd={cmd}")
        if not cmd or cmd not in self.kernel.inline_handlers:
            self.kernel.logger.debug("[InlineHandlers] cmd not in inline_handlers")
            return False

        guest_article = await self._guest_inline_article(
            event, raw_query, has_inline=True
        )

        if not await self._inline_manager.is_allowed(
            event.sender_id,
            command=cmd,
            context=event,
        ):
            trusted = await self._inline_manager.is_trusted(event.sender_id)
            denial_callback = self._cache_inline_denial(
                event.sender_id,
                raw_query,
                command=cmd,
                trusted=trusted,
            )
            denial_buttons = (
                [
                    [
                        Button.inline(
                            self.lang["no_access_why"],
                            denial_callback,
                            style="danger",
                        )
                    ]
                ]
                if denial_callback is not None
                else None
            )
            no_access_text = (
                f"{self.EMOJI_BLOCK} <b>{self.lang['no_access']}</b>\n"
                f"<blockquote>{self.EMOJI_SHIELD} "
                f"<b>{self.lang('inline_command_no_access', cmd=html.escape(cmd))}</b></blockquote>"
            )
            await self._answer_inline_query(
                event,
                [
                    self._build_article_result(
                        event,
                        self.lang["no_access"],
                        no_access_text,
                        buttons=denial_buttons,
                    )
                ]
                + ([guest_article] if guest_article is not None else []),
                cache_time=0,
                is_personal=guest_article is not None,
            )
            return True

        handler = self.kernel.inline_handlers[cmd]
        module_name = getattr(self.kernel, "inline_handlers_owners", {}).get(cmd)
        if not self._should_deliver(event, module_name, "inline"):
            denial_callback = self._cache_inline_denial(
                event.sender_id,
                raw_query,
                command=cmd,
            )
            denial_buttons = (
                [
                    [
                        Button.inline(
                            self.lang["no_access_why"],
                            denial_callback,
                            style="danger",
                        )
                    ]
                ]
                if denial_callback is not None
                else None
            )
            no_access_text = f"{self.EMOJI_BLOCK} <b>{self.lang['no_access']}</b>"
            await self._answer_inline_query(
                event,
                [
                    self._build_article_result(
                        event,
                        self.lang["no_access"],
                        no_access_text,
                        buttons=denial_buttons,
                    )
                ]
                + ([guest_article] if guest_article is not None else []),
                cache_time=0,
                is_personal=guest_article is not None,
            )
            return True
        self.kernel.logger.debug(
            f"[InlineHandlers] handler found: {handler}, cmd={cmd}"
        )

        answered = False
        event_attrs = vars(event) if guest_article is not None else None
        if event_attrs is not None:
            original_answer = event.answer
            original_override = event_attrs.get("answer")

            async def answer_with_guest(results=None, *args, **kwargs):
                nonlocal answered
                if answered:
                    return None
                results = [
                    await _article_from_dict(item) if isinstance(item, dict) else item
                    for item in list(results or ())[:49]
                ] + [guest_article]
                if isinstance(event, _TelethonInlineQueryAdapter):
                    if len(args) > 1:
                        args = (args[0], True, *args[2:])
                        kwargs.pop("is_personal", None)
                    else:
                        kwargs["is_personal"] = True
                else:
                    kwargs["private"] = True
                response = await original_answer(results, *args, **kwargs)
                answered = True
                return response

            event_attrs["answer"] = answer_with_guest
        try:
            # Check if this is a hikka-compat handler by explicit markers only.
            # Hikka/Heroku convention-based handlers are marked by the compat
            # registration layer; never infer this from arbitrary function names.
            handler_func = getattr(handler, "__func__", handler)
            is_hikka_handler = (
                getattr(handler, "__hikka_inline_handler__", False)
                or getattr(handler, "is_inline_handler", False)
                or getattr(handler_func, "__hikka_inline_handler__", False)
                or getattr(handler_func, "is_inline_handler", False)
            )

            inline_proxy = None

            def _result_thumb(item: dict):
                thumb_ref = (
                    item.get("thumb")
                    or item.get("thumb_url")
                    or item.get("thumbnail_url", "")
                )
                if not thumb_ref:
                    return None
                if not isinstance(thumb_ref, str):
                    return thumb_ref
                try:
                    return InputWebDocument(
                        url=thumb_ref,
                        size=0,
                        mime_type="image/jpeg",
                        attributes=[],
                    )
                except Exception:
                    return None

            def _result_buttons(item: dict):
                buttons = item.get("reply_markup")
                if buttons is None:
                    buttons = item.get("buttons")
                if not buttons:
                    return None

                converter = getattr(inline_proxy, "_to_telethon_buttons", None)
                if callable(converter):
                    try:
                        converted = converter(buttons)
                        if converted:
                            return converted
                    except Exception as e:
                        self.kernel.logger.debug(
                            "[InlineHandlers] inline result buttons conversion failed: %s",
                            e,
                        )

                return buttons

            async def _article_from_dict(item: dict):
                article_kwargs = {
                    "title": item.get("title", ""),
                    "description": item.get("description", ""),
                    "text": item.get("message", item.get("text", "")),
                }
                thumb = _result_thumb(item)
                if thumb is not None:
                    article_kwargs["thumb"] = thumb
                buttons = _result_buttons(item)
                if buttons:
                    article_kwargs["buttons"] = buttons
                article = event.builder.article(**article_kwargs)
                if asyncio.iscoroutine(article):
                    article = await article
                return article

            if is_hikka_handler:
                from core.lib.loader.hikka_compat.inline_types import (
                    InlineQuery as _HikkaInlineQuery,
                )

                inline_proxy = getattr(self.kernel, "_hikka_compat_inline_proxy", None)
                iq_obj = _HikkaInlineQuery(
                    query_id=getattr(event.query, "query_id", None) or event.query.id,
                    query=raw_query,
                    offset=event.query.offset or "",
                    user_id=event.sender_id,
                    inline_proxy=inline_proxy,
                    original_event=event,
                )
                try:
                    result = handler(iq_obj)
                except Exception as handler_error:
                    await self.error_article(event, handler_error)
                    result = None
                self.kernel.logger.debug(
                    f"[InlineHandlers] handler result type: {type(result)}"
                )
            else:
                try:
                    result = handler(event)
                except Exception as handler_error:
                    await self.error_article(event, handler_error)
                    result = None
                self.kernel.logger.debug(
                    f"[InlineHandlers] handler result type: {type(result)}"
                )

            if asyncio.iscoroutine(result):
                try:
                    result = await result
                except Exception as await_error:
                    await self.error_article(event, await_error)
                    result = None
                self.kernel.logger.debug(
                    f"[InlineHandlers] awaited result: {type(result)}"
                )

            self.kernel.logger.debug(f"[InlineHandlers] final result: {result}")

            if result:
                if isinstance(result, dict):
                    result = [await _article_from_dict(result)]
                elif isinstance(result, list):
                    converted = []
                    for item in result:
                        # Skip if already a Telethon-compatible object (has _bytes method)
                        if hasattr(item, "_bytes"):
                            converted.append(item)
                        # Check for aiogram types (they have 'id' and 'title' but no '_bytes')
                        elif hasattr(item, "id") and hasattr(item, "title"):
                            converted.append(item)
                        elif isinstance(item, dict):
                            converted.append(await _article_from_dict(item))
                        else:
                            converted.append(item)
                    result = converted
                self.kernel.logger.debug(
                    f"[InlineHandlers] converted result: {result}, len={len(result) if result else 0}"
                )
                try:
                    await event.answer(result)
                except Exception as answer_error:
                    await self.error_article(event, answer_error)
                return True
        except Exception:
            self.kernel.logger.error(
                f"User inline handler error for {cmd}: {traceback.format_exc()}"
            )
        finally:
            if event_attrs is not None:
                if original_override is None:
                    event_attrs.pop("answer", None)
                else:
                    event_attrs["answer"] = original_override
        return answered
