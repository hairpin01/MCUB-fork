# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import logging
import types
import typing
from collections.abc import Awaitable, Callable

if typing.TYPE_CHECKING:
    from .runtime import _InlineProxy

logger = logging.getLogger(__name__)


def _normalize_edit_reply_markup(
    kwargs: dict,
    inline_proxy=None,
    *,
    unit_id: str | None = None,
) -> dict:
    """Translate Hikka-style reply_markup= to Telethon buttons= in-place."""
    if "reply_markup" not in kwargs:
        return kwargs

    reply_markup = kwargs.pop("reply_markup", None)
    if "buttons" in kwargs:
        return kwargs

    buttons = reply_markup
    if inline_proxy is not None:
        if hasattr(inline_proxy, "_prepare_markup"):
            try:
                reply_markup = inline_proxy._prepare_markup(
                    reply_markup,
                    unit_id=unit_id,
                )
            except Exception:
                pass
        if hasattr(inline_proxy, "_to_telethon_buttons"):
            try:
                converted = inline_proxy._to_telethon_buttons(reply_markup)
                if converted is not None:
                    buttons = converted
            except Exception:
                pass

    kwargs["buttons"] = buttons
    return kwargs


def _event_message_ids(event):
    message = getattr(event, "message", None)
    chat_id = getattr(event, "chat_id", None)
    message_id = getattr(event, "message_id", None)

    if message is not None:
        chat_id = chat_id or getattr(message, "chat_id", None)
        message_id = message_id or getattr(message, "id", None)
        chat = getattr(message, "chat", None)
        if chat_id is None and chat is not None:
            chat_id = getattr(chat, "id", None)

    return chat_id, message_id


def _callback_data(event) -> str:
    data = getattr(event, "data", b"") or b""
    if isinstance(data, bytes):
        return data.decode(errors="replace")
    return str(data)


def _unwrap_original_event(event):
    """Return the raw callback event hidden behind MCUB wrapper objects.

    Native MCUB auto-callback dispatch passes ``core.lib.types.InlineMessage``
    to stored handlers.  Hikka-compatible calls need the original Telethon
    callback event so methods like ``answer(show_alert=...)`` keep Hikka's
    signature instead of hitting the native wrapper's narrower API.
    """
    seen: set[int] = set()
    current = event
    while current is not None:
        marker = id(current)
        if marker in seen:
            break
        seen.add(marker)
        try:
            raw = object.__getattribute__(current, "_event")
        except AttributeError:
            break
        if raw is None or raw is current:
            break
        current = raw
    return current


class CompatCallbackQuery:
    """Telethon CallbackQuery adapter accepting Hikka reply_markup= on edit()."""

    def __init__(self, event, inline_proxy=None):
        self._event = event
        self._inline_proxy = inline_proxy
        self.data = getattr(event, "data", b"")
        self.inline_message_id = getattr(event, "inline_message_id", None)
        self.unit_id = ""

        custom_map = getattr(inline_proxy, "_custom_map", {}) if inline_proxy else {}
        payload = custom_map.get(_callback_data(event), {})
        if isinstance(payload, dict):
            self.unit_id = payload.get("unit_id") or ""

        self.chat_id, self.message_id = _event_message_ids(event)

    def __getattr__(self, name: str):
        return getattr(self._event, name)

    async def edit(self, *args, **kwargs):
        if "parse_mode" not in kwargs:
            kwargs["parse_mode"] = "html"

        _normalize_edit_reply_markup(
            kwargs,
            self._inline_proxy,
            unit_id=self.unit_id or None,
        )
        # Use the raw Telethon event.edit() - it carries the already-resolved
        # InputPeer from the callback update, bypassing entity-resolution
        # failures that affect bot_client.edit_message(chat_id, msg_id).
        return await self._event.edit(*args, **kwargs)


class CompatMessage:
    """Wrapper for Telethon Message to add HTML formatting support for hikka modules."""

    def __init__(
        self,
        message,
        kernel=None,
        inline_proxy=None,
        unit_id: str | None = None,
        inline_message_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
    ):
        self._message = message
        self._kernel = kernel
        self._inline_proxy = inline_proxy
        self.unit_id = unit_id or getattr(message, "unit_id", "") or ""
        self.inline_message_id = inline_message_id or getattr(
            message, "inline_message_id", None
        )
        self.chat_id = (
            chat_id if chat_id is not None else getattr(message, "chat_id", None)
        )
        self.message_id = (
            message_id
            if message_id is not None
            else getattr(message, "message_id", None)
        )
        if self.message_id is None:
            self.message_id = getattr(message, "id", None)

    @property
    def query(self):
        """Return command arguments (text after the first word), or full raw_text."""
        raw = getattr(self._message, "raw_text", None)
        if raw is None:
            msg = getattr(self._message, "message", None)
            if msg is not None:
                raw = getattr(msg, "raw_text", None)
            if raw is None:
                raw = getattr(self._message, "text", "") or ""
        if raw:
            parts = raw.strip().split(maxsplit=1)
            return parts[1] if len(parts) > 1 else ""
        return ""

    def __getattr__(self, name: str):
        return getattr(self._message, name)

    @property
    def text(self):
        raw_text = getattr(self._message, "raw_text", None) or ""
        entities = getattr(self._message, "entities", None) or []
        try:
            import html

            from telethon.extensions import html as telethon_html

            text = telethon_html.parse(raw_text, entities)
            return html.unescape(text)
        except Exception:
            return raw_text

    async def edit(self, *args, **kwargs):
        if "parse_mode" not in kwargs:
            kwargs["parse_mode"] = "html"

        _normalize_edit_reply_markup(
            kwargs,
            self._inline_proxy or getattr(self._message, "_inline_proxy", None),
            unit_id=self.unit_id or None,
        )

        inline_proxy = self._inline_proxy or getattr(
            self._message, "_inline_proxy", None
        )
        edit_unit = getattr(inline_proxy, "_edit_unit", None)
        if callable(edit_unit) and (self.unit_id or self.inline_message_id):
            edit_reply_markup = kwargs.pop("buttons", None)
            result = await typing.cast(Callable[..., Awaitable[typing.Any]], edit_unit)(
                *args,
                unit_id=self.unit_id or None,
                inline_message_id=self.inline_message_id,
                chat_id=self.chat_id,
                message_id=self.message_id,
                reply_markup=edit_reply_markup,
                **kwargs,
            )
            if result:
                return result

        return await self._message.edit(*args, **kwargs)

    async def respond(self, *args, **kwargs):
        if "parse_mode" not in kwargs:
            kwargs["parse_mode"] = "html"
        return await self._message.respond(*args, **kwargs)

    async def reply(self, *args, **kwargs):
        if "parse_mode" not in kwargs:
            kwargs["parse_mode"] = "html"
        return await self._message.reply(*args, **kwargs)


def _resolve_inline_manager(inline_proxy):
    if inline_proxy is None:
        return None

    candidates = [
        inline_proxy,
        getattr(inline_proxy, "_inline_manager", None),
    ]

    kernel = getattr(inline_proxy, "_kernel", None)
    if kernel is not None:
        candidates.append(getattr(kernel, "_inline", None))

    for candidate in candidates:
        if candidate is not None:
            return candidate

    return inline_proxy


def _form_snapshot(units: dict, unit_id: str, message_id: int | None) -> dict:
    """Expose the same form metadata on messages and button callbacks."""
    if not unit_id or unit_id not in units:
        return {}
    form = dict(units[unit_id])
    form.setdefault("uid", unit_id)
    form.setdefault("id", unit_id)
    if message_id is None:
        message_id = form.get("message_id")
    form.setdefault("message", message_id)
    form.setdefault("top_msg_id", message_id)
    return form


class InlineMessage:
    """Inline message adapter for Heroku-compatible modules."""

    def __init__(
        self,
        inline_message_id: str,
        unit_id: str,
        inline_proxy: _InlineProxy,
        chat_id: int | None = None,
        message_id: int | None = None,
        *,
        event=None,
    ):
        self.inline_message_id = inline_message_id
        self.unit_id = unit_id
        self._inline_proxy = inline_proxy
        self._event = event
        self.chat_id = chat_id
        self.message_id = message_id
        self.inline_manager = _resolve_inline_manager(inline_proxy)
        self._units = getattr(self.inline_manager, "_units", {})
        self.form = _form_snapshot(self._units, unit_id, message_id)
        self._default_parse_mode: str | None = "html"

    @property
    def default_parse_mode(self) -> str | None:
        return self._default_parse_mode

    @default_parse_mode.setter
    def default_parse_mode(self, value: str | None) -> None:
        self._default_parse_mode = value

    async def edit(self, *args, **kwargs) -> InlineMessage:
        kwargs.pop("unit_id", None)
        kwargs.pop("inline_message_id", None)
        kwargs.pop("chat_id", None)
        kwargs.pop("message_id", None)

        if "parse_mode" not in kwargs and self._default_parse_mode is not None:
            kwargs["parse_mode"] = self._default_parse_mode

        reply_markup = kwargs.pop("reply_markup", None)
        force_me = kwargs.pop("force_me", None)
        always_allow = kwargs.pop("always_allow", None)
        disable_security = kwargs.pop("disable_security", None)

        unit = self._units.get(self.unit_id) if self.unit_id and self._units else None
        if isinstance(unit, dict):
            if force_me is not None:
                unit["force_me"] = bool(force_me)
            if always_allow is not None:
                unit["always_allow"] = always_allow or []
            if disable_security is not None:
                unit["disable_security"] = bool(disable_security)

        # Resolve {placeholders} in the message text via the native system.
        try:
            from mcub_utils.utils.custom_placeholders import resolve_placeholders as _res

            if args:
                resolved = await _res("any", str(args[0]))
                args = (resolved, *args[1:])
            if "text" in kwargs:
                kwargs["text"] = await _res("any", str(kwargs["text"]))
        except ImportError:
            pass

        # If we have a stored callback event, use event.edit() directly.
        # The event carries an already-resolved InputPeer, bypassing the
        # entity-resolution issue that affects bot_client.edit_message().
        prepared_markup = None
        if self._event is not None and hasattr(self._event, "edit"):
            if reply_markup is not None:
                proxy = self._inline_proxy
                if proxy is not None and hasattr(proxy, "_prepare_markup"):
                    try:
                        prepare_kwargs: dict[str, typing.Any] = {
                            "unit_id": self.unit_id,
                        }
                        if force_me is not None:
                            prepare_kwargs["force_me"] = bool(force_me)
                        if always_allow is not None:
                            prepare_kwargs["always_allow"] = always_allow
                        if disable_security is not None:
                            prepare_kwargs["disable_security"] = bool(disable_security)
                        prepared_markup = proxy._prepare_markup(
                            reply_markup,
                            **prepare_kwargs,
                        )
                        converted = proxy._to_telethon_buttons(prepared_markup)
                        if converted is not None:
                            kwargs["buttons"] = converted
                    except Exception as e:
                        logger.debug("InlineMessage markup prep failed: %s", e)

            # Normalize media kwargs (photo/gif/video/file/audio) into
            # a single ``file=`` that Telethon's edit_message accepts.
            file_kwarg = (
                kwargs.pop("photo", None)
                or kwargs.pop("gif", None)
                or kwargs.pop("video", None)
                or kwargs.pop("file", None)
            )
            if not file_kwarg:
                audio = kwargs.pop("audio", None)
                if isinstance(audio, dict):
                    file_kwarg = audio.get("url")
            if file_kwarg:
                kwargs["file"] = file_kwarg

            try:
                await self._event.edit(*args, **kwargs)
                if self.unit_id and self._units:
                    unit = self._units.get(self.unit_id)
                    if unit is not None:
                        text = kwargs.get("text")
                        if text is None:
                            for a in args:
                                if isinstance(a, str):
                                    text = a
                                    break
                        if text is not None:
                            unit["text"] = text
                        if prepared_markup is not None:
                            unit["buttons"] = prepared_markup
                return self
            except Exception as e:
                logger.error("InlineMessage event.edit failed: %s", e)
                return self

        # Fallback path - used when no stored event is available
        # (e.g. InlineMessage created outside a callback handler).
        manager = self.inline_manager
        edit_unit = getattr(manager, "_edit_unit", None) if manager else None
        if callable(edit_unit):
            try:
                if force_me is not None:
                    kwargs["force_me"] = bool(force_me)
                if always_allow is not None:
                    kwargs["always_allow"] = always_allow
                if disable_security is not None:
                    kwargs["disable_security"] = bool(disable_security)
                result = await edit_unit(
                    *args,
                    unit_id=self.unit_id,
                    inline_message_id=self.inline_message_id or None,
                    chat_id=self.chat_id,
                    message_id=self.message_id,
                    reply_markup=reply_markup,
                    **kwargs,
                )
                if isinstance(result, InlineMessage):
                    return result
            except Exception as e:
                logger.error("InlineMessage edit_unit failed: %s", e)

        return self

    async def delete(self) -> bool:
        manager = self.inline_manager
        delete_message = (
            getattr(manager, "_delete_unit_message", None) if manager else None
        )
        if callable(delete_message):
            try:
                return bool(
                    await delete_message(
                        self,
                        unit_id=self.unit_id,
                        chat_id=self.chat_id,
                        message_id=self.message_id,
                    )
                )
            except Exception as e:
                logger.debug("InlineMessage.delete fallback due to error: %s", e)

        return False

    async def unload(self) -> bool:
        manager = self.inline_manager
        unload_unit = getattr(manager, "_unload_unit", None) if manager else None
        if callable(unload_unit):
            try:
                return bool(await unload_unit(unit_id=self.unit_id))
            except Exception as e:
                logger.debug("InlineMessage.unload fallback due to error: %s", e)

        return False


class BotMessage:
    """Adapter for bot-sent messages."""

    def __init__(
        self,
        chat_id: int,
        message_id: int,
        inline_proxy: _InlineProxy | None = None,
        unit_id: str = "",
    ):
        self.chat_id = chat_id
        self.message_id = message_id
        self.unit_id = unit_id
        self._inline_proxy = inline_proxy
        self.inline_manager = _resolve_inline_manager(inline_proxy)
        self._units = getattr(self.inline_manager, "_units", {})
        self.form = _form_snapshot(self._units, unit_id, message_id)
        self._default_parse_mode: str | None = "html"

    @property
    def default_parse_mode(self) -> str | None:
        return self._default_parse_mode

    @default_parse_mode.setter
    def default_parse_mode(self, value: str | None) -> None:
        self._default_parse_mode = value

    async def answer(self, text: str, **kwargs):
        manager = self.inline_manager
        bot = getattr(manager, "bot", None) if manager is not None else None
        if bot is not None and hasattr(bot, "send_message"):
            return await bot.send_message(self.chat_id, text, **kwargs)
        return None

    async def answer_photo(
        self,
        photo,
        *,
        caption: str | None = None,
        reply_markup=None,
        **kwargs,
    ):
        manager = self.inline_manager
        bot = getattr(manager, "bot", None) if manager is not None else None
        if bot is not None and hasattr(bot, "send_photo"):
            return await bot.send_photo(
                self.chat_id,
                photo,
                caption=caption,
                reply_markup=reply_markup,
                **kwargs,
            )
        return None

    async def edit(self, *args, **kwargs) -> BotMessage:
        kwargs.pop("unit_id", None)
        kwargs.pop("chat_id", None)
        kwargs.pop("message_id", None)

        if "parse_mode" not in kwargs and self._default_parse_mode is not None:
            kwargs["parse_mode"] = self._default_parse_mode

        _normalize_edit_reply_markup(
            kwargs,
            getattr(self, "_inline_proxy", None),
            unit_id=self.unit_id or None,
        )

        manager = self.inline_manager
        edit_unit = getattr(manager, "_edit_unit", None) if manager else None
        if callable(edit_unit):
            try:
                await edit_unit(
                    *args,
                    unit_id=self.unit_id or None,
                    chat_id=self.chat_id,
                    message_id=self.message_id,
                    **kwargs,
                )
            except Exception as e:
                logger.debug("BotMessage.edit fallback due to error: %s", e)

        return self

    async def delete(self) -> bool:
        manager = self.inline_manager
        delete_message = (
            getattr(manager, "_delete_unit_message", None) if manager else None
        )
        if callable(delete_message):
            try:
                return bool(
                    await delete_message(
                        self,
                        unit_id=self.unit_id or None,
                        chat_id=self.chat_id,
                        message_id=self.message_id,
                    )
                )
            except Exception as e:
                logger.debug("BotMessage.delete fallback due to error: %s", e)

        return False

    async def unload(self) -> bool:
        manager = self.inline_manager
        unload_unit = getattr(manager, "_unload_unit", None) if manager else None
        if callable(unload_unit) and self.unit_id:
            try:
                return bool(await unload_unit(unit_id=self.unit_id))
            except Exception as e:
                logger.debug("BotMessage.unload fallback due to error: %s", e)

        return False


class InlineCall:
    """Inline callback adapter compatible with Heroku callback handlers."""

    def __init__(
        self,
        call_data: str,
        unit_id: str,
        inline_proxy: _InlineProxy,
        *,
        original_call=None,
        inline_message_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
        from_user_id: int | None = None,
    ):
        original_call = _unwrap_original_event(original_call)
        self.data = call_data
        self.unit_id = unit_id
        self._inline_proxy = inline_proxy
        self.inline_manager = _resolve_inline_manager(inline_proxy)
        self.original_call = original_call
        self._answered = False
        self.inline_message_id = inline_message_id
        if (chat_id is None or message_id is None) and original_call is not None:
            event_chat_id, event_message_id = _event_message_ids(original_call)
            chat_id = chat_id if chat_id is not None else event_chat_id
            message_id = message_id if message_id is not None else event_message_id
        self._units = getattr(self.inline_manager, "_units", {})
        self.form = _form_snapshot(self._units, unit_id, message_id)
        self.message = (
            BotMessage(chat_id, message_id, inline_proxy=inline_proxy, unit_id=unit_id)
            if chat_id is not None and message_id is not None
            else None
        )
        self.from_user = (
            types.SimpleNamespace(id=from_user_id)
            if from_user_id
            else types.SimpleNamespace(id=0)
        )

    async def answer(
        self,
        text: str = "",
        show_alert: bool = False,
        url: str | None = None,
        **kwargs,
    ) -> None:
        show_alert = kwargs.get("show_alert", show_alert) or kwargs.get(
            "alert", show_alert
        )

        if self.original_call is not None and hasattr(self.original_call, "answer"):
            answer = self.original_call.answer
            attempts = [
                {"text": text, "show_alert": show_alert, "url": url},
                {"text": text, "alert": show_alert, "url": url},
                {"message": text, "alert": show_alert, "url": url},
                {"text": text, "alert": show_alert},
                {"message": text, "alert": show_alert},
            ]
            for call_kwargs in attempts:
                try:
                    await answer(**call_kwargs)
                    self._answered = True
                    return
                except TypeError:
                    continue
                except Exception as e:
                    logger.error("InlineCall.answer failed: %s", e)
                    break

        self._answered = True

    async def edit(
        self,
        text: str | None = None,
        *args,
        **kwargs,
    ) -> InlineMessage:
        msg = InlineMessage(
            inline_message_id=self.inline_message_id or "",
            unit_id=self.unit_id,
            inline_proxy=self._inline_proxy,
            chat_id=getattr(self.message, "chat_id", None),
            message_id=getattr(self.message, "message_id", None),
            event=self.original_call,
        )
        if text is not None:
            kwargs["text"] = text
        await msg.edit(*args, **kwargs)
        return msg

    async def delete(self) -> bool:
        if self.message:
            return await self.message.delete()
        return False

    async def unload(self) -> bool:
        msg = InlineMessage(
            inline_message_id=self.inline_message_id or "",
            unit_id=self.unit_id,
            inline_proxy=self._inline_proxy,
            chat_id=getattr(self.message, "chat_id", None),
            message_id=getattr(self.message, "message_id", None),
        )
        return await msg.unload()

    @property
    def answer_callback(self) -> typing.Callable[..., typing.Awaitable[None]]:
        return self.answer


class BotInlineCall(InlineCall):
    """Stub for bot callback queries"""

    def __init__(
        self,
        event,
        *,
        inline_proxy: _InlineProxy,
        unit_id: str,
    ):
        self._event = event
        chat = getattr(getattr(event, "message", None), "chat", None)
        message = getattr(event, "message", None)

        super().__init__(
            call_data=(
                getattr(event, "data", b"").decode(errors="replace")
                if isinstance(getattr(event, "data", b""), (bytes, bytearray))
                else str(getattr(event, "data", "") or "")
            ),
            unit_id=unit_id,
            inline_proxy=inline_proxy,
            original_call=event,
            inline_message_id=getattr(event, "inline_message_id", None),
            chat_id=getattr(chat, "id", None) if chat else None,
            message_id=getattr(message, "id", None) if message else None,
            from_user_id=getattr(getattr(event, "from_user", None), "id", None),
        )


class BotInlineMessage(BotMessage):
    """Alias used by Heroku inline modules."""

    pass


class InlineUnit:
    """Base class for inline units"""

    pass


class InlineQuery:
    """Stub for inline queries"""

    def __init__(
        self,
        query_id: str | None = None,
        query: str = "",
        offset: str = "",
        user_id: int | None = None,
        inline_proxy: _InlineProxy = None,
        original_event=None,
        inline_query=None,
    ):
        if inline_query is not None:
            self.query_id = getattr(inline_query, "query_id", None) or getattr(
                inline_query, "id", None
            )
            raw_query = getattr(inline_query, "query", "") or getattr(
                inline_query, "text", ""
            )
            self.query = raw_query.strip()
            parts = self.query.split(maxsplit=1)
            self.args: str = parts[1] if len(parts) > 1 else ""
            self.offset = getattr(inline_query, "offset", "") or ""
            from_user = getattr(inline_query, "from_user", None)
            self.from_user = (
                from_user
                if from_user
                else types.SimpleNamespace(id=user_id or 0, username="")
            )
            self._original_event = inline_query
            self._inline_proxy = inline_proxy
        else:
            self.query_id = query_id
            raw_query = query or ""
            self.query = raw_query.strip()
            parts = self.query.split(maxsplit=1)
            self.args: str = parts[1] if len(parts) > 1 else ""
            self.offset = offset
            self.from_user = (
                types.SimpleNamespace(id=user_id, username="")
                if user_id
                else types.SimpleNamespace(id=0, username="")
            )
            self._original_event = original_event
            self._inline_proxy = inline_proxy

        class _CompatInlineQuery:
            """Compatibility wrapper for inline_query to support answer() calls."""

            def __init__(inner_self, parent: InlineQuery):
                inner_self._parent = parent
                inner_self.query_id = parent.query_id
                inner_self.query = parent.query
                inner_self.offset = parent.offset
                inner_self.from_user = parent.from_user

            async def answer(inner_self, results=None, cache_time=300):
                return await inner_self._parent.answer(results, cache_time)

        self.inline_query = _CompatInlineQuery(self)

    @property
    def id(self) -> str:
        return self.query_id

    @property
    def text(self) -> str:
        return self.query

    @text.setter
    def text(self, value: str) -> None:
        self.query = value

    @property
    def builder(self):
        return _InlineQueryBuilder(self)

    async def rich_article(
        self,
        title: str,
        html: str | None = None,
        *,
        markdown: str | None = None,
        rich_message=None,
        description: str | None = None,
        id: str | None = None,
        buttons=None,
    ) -> dict:
        if rich_message is None and html is None and markdown is None:
            raise ValueError("One of html, markdown or rich_message is required")

        if rich_message is not None:
            text = str(getattr(rich_message, "html", None) or getattr(rich_message, "markdown", None) or rich_message)
            parse_mode = "markdown" if hasattr(rich_message, "markdown") and not hasattr(rich_message, "html") else "html"
        elif html is not None:
            text = str(html)
            parse_mode = "html"
        else:
            text = str(markdown)
            parse_mode = "markdown"

        result: dict[str, typing.Any] = {
            "title": title,
            "message": text,
            "parse_mode": parse_mode,
        }
        if id is not None:
            result["id"] = id
        if description is not None:
            result["description"] = description
        if buttons is not None:
            proxy = self._inline_proxy
            if proxy is not None and hasattr(proxy, "_prepare_markup"):
                prepared = proxy._prepare_markup(buttons)
                converted = (
                    proxy._to_telethon_buttons(prepared)
                    if hasattr(proxy, "_to_telethon_buttons")
                    else prepared
                )
                result["buttons"] = converted if converted is not None else prepared
            else:
                result["buttons"] = buttons
        return result

    async def answer(
        self,
        results: list[dict] | None = None,
        cache_time: int = 300,
    ) -> None:
        if results is None:
            results = []

        processed_results = []
        for result in results:
            if result is None:
                continue
            if isinstance(result, dict):
                processed_results.append(result)
            elif hasattr(result, "to_dict"):
                processed_results.append(result.to_dict())
            elif hasattr(result, "__iter__"):
                processed_results.extend(result)

        if not processed_results:
            return

        if self._original_event is not None:
            try:
                await self._original_event.answer(
                    processed_results, cache_time=cache_time
                )
            except Exception:
                pass

    @staticmethod
    def _get_error_result(
        title: str,
        description: str,
        thumbnail_url: str,
    ) -> list[dict]:
        """Build a Hikka/Heroku-style inline error article."""

        return [
            {
                "title": title,
                "description": description,
                "message": "😶‍🌫️ <i>There is nothing here...</i>",
                "thumbnail_url": thumbnail_url,
            }
        ]

    async def e400(self) -> None:
        await self.answer(
            self._get_error_result(
                title="🚫 400",
                description=(
                    "Bad request. You need to pass right arguments, follow module's "
                    "documentation"
                ),
                thumbnail_url=(
                    "https://img.icons8.com/color/344/swearing-male--v1.png"
                ),
            ),
            cache_time=0,
        )

    async def e403(self) -> None:
        await self.answer(
            self._get_error_result(
                title="🚫 403",
                description="You have no permissions to access this result",
                thumbnail_url=(
                    "https://img.icons8.com/external-wanicon-flat-wanicon/344/"
                    "external-forbidden-new-normal-wanicon-flat-wanicon.png"
                ),
            ),
            cache_time=0,
        )

    async def e404(self) -> None:
        await self.answer(
            self._get_error_result(
                title="🚫 404",
                description="No results found",
                thumbnail_url=(
                    "https://img.icons8.com/external-justicon-flat-justicon/344/"
                    "external-404-error-responsive-web-design-justicon-flat-justicon.png"
                ),
            ),
            cache_time=0,
        )

    async def e426(self) -> None:
        await self.answer(
            self._get_error_result(
                title="🚫 426",
                description="You need to update Heroku before sending this request",
                thumbnail_url=(
                    "https://img.icons8.com/fluency/344/approve-and-update.png"
                ),
            ),
            cache_time=0,
        )

    async def e500(self) -> None:
        await self.answer(
            self._get_error_result(
                title="🚫 500",
                description=(
                    "Internal userbot error while processing request. More info in logs"
                ),
                thumbnail_url=(
                    "https://img.icons8.com/external-vitaliy-gorbachev-flat-vitaly-"
                    "gorbachev/344/external-error-internet-security-vitaliy-"
                    "gorbachev-flat-vitaly-gorbachev.png"
                ),
            ),
            cache_time=0,
        )


class _InlineQueryBuilder:
    def __init__(self, inline_query: InlineQuery):
        self._inline_query = inline_query

    def article(
        self,
        title: str,
        text: str = "",
        description: str | None = None,
        thumb: str | None = None,
        **kwargs,
    ):
        result = {
            "title": title,
            "message": text,
        }
        if description:
            result["description"] = description
        if thumb:
            result["thumbnail_url"] = thumb
        result.update(kwargs)
        return result

    async def answer(self, *args, **kwargs) -> None:
        return await self._inline_query.answer(*args, **kwargs)

    async def e400(self) -> None:
        await self._inline_query.e400()

    async def e403(self) -> None:
        await self._inline_query.e403()

    async def e404(self) -> None:
        await self._inline_query.e404()

    async def e426(self) -> None:
        await self._inline_query.e426()

    async def e500(self) -> None:
        await self._inline_query.e500()


class InlineResults:
    """Stub for inline query results"""

    def __init__(self):
        self._results: list[dict] = []

    def __len__(self) -> int:
        return len(self._results)

    def add_article(
        self,
        title: str,
        description: str = "",
        text: str = "",
        parse_mode: str = "html",
        **kwargs,
    ) -> dict:
        result = {
            "title": title,
            "description": description,
            "text": text,
            "parse_mode": parse_mode,
            **kwargs,
        }
        self._results.append(result)
        return result


_inline_types_mod = types.ModuleType("__hikka_mcub_compat_inline_types__")
for _name, _val in {
    "InlineMessage": InlineMessage,
    "BotMessage": BotMessage,
    "BotInlineMessage": BotInlineMessage,
    "CompatCallbackQuery": CompatCallbackQuery,
    "InlineCall": InlineCall,
    "BotInlineCall": BotInlineCall,
    "InlineUnit": InlineUnit,
    "InlineQuery": InlineQuery,
    "InlineResults": InlineResults,
}.items():
    setattr(_inline_types_mod, _name, _val)
