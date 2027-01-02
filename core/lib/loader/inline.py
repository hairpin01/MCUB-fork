# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import io
import mimetypes
import os
import re
import sys
import time
import traceback
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.lib.rich_buttons import append_rich_buttons

_RICH_MEDIA_REF_RE = re.compile(
    r'tg://(photo|document|video|audio|media)\?id=([^"\'<>\s&]+)'
)
_RICH_THINKING_TAG_RE = re.compile(r"<\s*tg-thinking\b", re.IGNORECASE)

try:
    from telethon import Button, events
except ImportError:
    Button = events = None

try:
    from telethon.errors import BadRequestError, ChatSendInlineForbiddenError
except ImportError:
    BadRequestError = Exception
    ChatSendInlineForbiddenError = Exception

try:
    from telethon import utils as tg_utils
    from telethon.tl import functions as tg_functions
    from telethon.tl import types as tg_types
except ImportError:
    tg_utils = tg_functions = tg_types = None

try:
    from core_inline.api.inline import make_cb_button
except ImportError:

    def make_cb_button(*a, **kw):
        return {}


if TYPE_CHECKING:
    from kernel import Kernel
    from telethon.types import Message

from telethon import TelegramClient

try:
    from core.lib.loader.kernel_proxy import wrap_event_for_module
except ImportError:

    def wrap_event_for_module(e, *a, **kw):
        return e


InlineHandlers = None


def _get_inline_handlers_cls():
    global InlineHandlers
    if InlineHandlers is None:
        try:
            from core_inline.handlers import InlineHandlers as _InlineHandlers

            InlineHandlers = _InlineHandlers
        except ImportError:
            return None
    return InlineHandlers


try:
    from mcub_utils.utils import Strings
except ImportError:
    Strings = None


_INLINE_FORM_ONLY_KWARGS = {
    "media",
    "media_type",
    "photo",
    "gif",
    "file",
    "document",
    "video",
    "audio",
    "rich_text",
    "rich_parse_mode",
    "rich_message",
    "rich_rtl",
    "rich_noautolink",
    "rich_files",
}


@dataclass(slots=True)
class _Session:
    expires_at: float
    data: dict[str, Any]


def _validate_prebuilt_rich_blocks(rich_message: Any) -> None:
    """Reject rich page blocks that cannot be sent in an inline result."""
    seen: set[int] = set()

    def visit(value: Any) -> None:
        if value is None or id(value) in seen:
            return
        seen.add(id(value))
        if type(value).__name__ in {"PageBlockThinking", "PageBlockUnsupported"}:
            raise ValueError(
                f"{type(value).__name__} is unsupported in inline rich results"
            )
        if isinstance(value, Mapping):
            for item in value.values():
                visit(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                visit(item)
        else:
            visit(getattr(value, "blocks", None))

    visit(getattr(rich_message, "blocks", None))


class InlineManager:
    """Handles inline queries, callback handlers, and inline form creation."""

    def __init__(self, kernel: Kernel) -> None:
        self.k = kernel
        self.k.logger.debug("[InlineManager] __init__ start")
        # Temporary storage for callback-driven UI (gallery/list and one-off views).
        # Keys are strings (uuid or namespaced keys like "gallery:<uuid>").
        self._sessions: dict[str, _Session] = {}
        self._setup_temp_callback_handler()
        self.k.logger.debug("[InlineManager] __init__ done")
        self.s = Strings(self.k, {"name": "kernel"})
        # Periodic cleanup counter: purge at most once every N operations
        self._cleanup_counter = 0
        self._cleanup_interval = 10  # every 10th put/get

    @property
    def bot(self) -> TelegramClient | None:
        return self.k.bot_client

    def _purge_expired_sessions(self, force: bool = False) -> None:
        """Remove expired sessions.  Runs at most every *cleanup_interval*
        calls unless *force* is True."""
        if not force:
            self._cleanup_counter += 1
            if self._cleanup_counter < self._cleanup_interval:
                return
            self._cleanup_counter = 0
        now = time.monotonic()
        expired = [k for k, v in self._sessions.items() if v.expires_at <= now]
        for k in expired:
            self._sessions.pop(k, None)

    def _session_put(self, key: str, data: dict[str, Any], ttl: int) -> None:
        self.k.logger.debug("[InlineManager] _session_put key=%s ttl=%d", key, ttl)
        self._purge_expired_sessions()
        self._sessions[key] = _Session(
            expires_at=time.monotonic() + max(int(ttl), 1),
            data=data,
        )
        self.k.logger.debug("[InlineManager] _session_put done key=%s", key)

    def _session_get(self, key: str, *, pop: bool = False) -> dict[str, Any] | None:
        self.k.logger.debug("[InlineManager] _session_get key=%s pop=%s", key, pop)
        self._purge_expired_sessions()
        session = self._sessions.get(key)
        if not session:
            self.k.logger.debug("[InlineManager] _session_get miss key=%s", key)
            return None
        if pop:
            self._sessions.pop(key, None)
            self.k.logger.debug("[InlineManager] _session_get pop key=%s", key)
        return session.data

    @staticmethod
    def _as_bytes(data: Any) -> bytes:
        if data is None:
            return b""
        if isinstance(data, bytes):
            return data
        if isinstance(data, str):
            return data.encode("utf-8", errors="strict")
        return str(data).encode("utf-8", errors="replace")

    @staticmethod
    def _as_text(data: Any) -> str:
        if data is None:
            return ""
        if isinstance(data, str):
            return data
        if isinstance(data, bytes):
            return data.decode("utf-8", errors="replace")
        return str(data)

    @staticmethod
    def _safe_getattr(obj: Any, attr: str, default: Any = None) -> Any:
        try:
            return getattr(obj, attr, default)
        except Exception:
            return default

    @classmethod
    def _resolve_target_chat(cls, target: Any) -> tuple[Any, Any | None]:
        """Resolve chat/entity from a userbot event or message-like object.

        ``send_message`` and inline-result ``click`` accept chat IDs and peers
        directly, so plain values are returned unchanged.  When a module passes
        the whole event/message, prefer its ``chat_id`` and then ``peer_id``.
        The original object is returned as the second item so callers may reuse
        event helpers like ``edit()`` for status updates.
        """

        for source in (target, cls._safe_getattr(target, "message")):
            if source is None:
                continue

            for attr in ("chat_id", "peer_id"):
                value = cls._safe_getattr(source, attr)
                if value is not None:
                    return value, target

        return target, None

    @staticmethod
    def _normalize_reply_to(reply_to: Any) -> int | None:
        if reply_to is None or isinstance(reply_to, int):
            return reply_to
        if hasattr(reply_to, "reply_to_msg_id") and reply_to.reply_to_msg_id:
            return reply_to.reply_to_msg_id
        if hasattr(reply_to, "reply_to_top_id") and reply_to.reply_to_top_id:
            return reply_to.reply_to_top_id
        return None

    @staticmethod
    def _extract_top_msg_id(reply_to: Any) -> int | None:
        if reply_to is None or isinstance(reply_to, int):
            return None
        if hasattr(reply_to, "reply_to_top_id") and reply_to.reply_to_top_id:
            return reply_to.reply_to_top_id
        return None

    async def _edit_form_status(
        self,
        target_event: Any,
        text: str,
        *,
        parse_mode: str,
    ) -> Any | None:
        edit = self._safe_getattr(target_event, "edit")
        if not callable(edit):
            return None

        try:
            edited = await edit(text, parse_mode=parse_mode)
        except Exception as exc:
            self.k.logger.debug("[inline] form status edit failed: %s", exc)
            return None

        return edited if edited is not None else target_event

    @staticmethod
    def _gallery_session_key(gallery_uuid: str) -> str:
        return f"gallery:{gallery_uuid}"

    @staticmethod
    def _list_session_key(list_uuid: str) -> str:
        return f"list:{list_uuid}"

    @staticmethod
    def _text_session_key(text_uuid: str) -> str:
        return f"text:{text_uuid}"

    def _nav_buttons(
        self, kind: str, uid: str, *, ttl: int = 900, page: int = 0, total: int = 1
    ) -> list[list[Any]]:
        handler: Callable | None = None
        match kind:
            case "gallery":
                handler = self._gallery_nav_cb
            case "list":
                handler = self._list_nav_cb
            case "text":
                handler = self._text_nav_cb
        if handler is None:
            return []

        nav_row = [
            make_cb_button(self.k, "⏪", handler, args=[uid, "first"], ttl=ttl),
            make_cb_button(self.k, "◀️", handler, args=[uid, "prev"], ttl=ttl),
            make_cb_button(
                self.k, f" {page + 1}/{total} ", handler, args=[uid, "refresh"], ttl=ttl
            ),
            make_cb_button(self.k, "▶️", handler, args=[uid, "next"], ttl=ttl),
            make_cb_button(self.k, "⏩", handler, args=[uid, "last"], ttl=ttl),
        ]
        close_row = [
            make_cb_button(self.k, "✖️ Close", handler, args=[uid, "close"], ttl=ttl),
        ]
        return [nav_row, close_row]

    def _render_gallery(
        self,
        title: str,
        rows: Sequence[Mapping[str, Any]],
        index: int,
        *,
        escape_html: bool = False,
    ) -> tuple[str, Any, str]:
        total = len(rows)
        if total <= 0:
            return "❌ Empty gallery", None, "photo"

        index = max(0, min(int(index), total - 1))
        row = rows[index]
        media = row.get("photo") or row.get("gif") or row.get("video")
        media_type = "photo"
        if row.get("gif"):
            media_type = "gif"
        elif row.get("video"):
            media_type = "document"

        item_title = self._as_text(row.get("title", f"Item {index + 1}"))
        item_text = self._as_text(row.get("text", ""))
        header = self._as_text(title)
        if escape_html:
            item_title = html_escape(item_title)
            item_text = html_escape(item_text)
            header = html_escape(header)

        parts: list[str] = [
            f"<blockquote>📷 {header}</blockquote>",
            f"<blockquote>📌 {item_title}{'</blockquote>' if not item_text else ''}",
        ]
        if item_text:
            parts.append(f"<b>{item_text[:200]}</b></blockquote>")
        parts += [f"<u><b>🖼 {index + 1}/{total}</b></u>"]
        return "\n".join(parts), media, media_type

    def _render_list(
        self,
        title: str,
        items: Sequence[Any],
        page: int,
        per_page: int,
        *,
        escape_html: bool = False,
    ) -> tuple[str, int, int]:
        per_page = max(int(per_page), 1)
        total_pages = (len(items) + per_page - 1) // per_page
        total_pages = max(total_pages, 1)
        page = max(0, min(int(page), total_pages - 1))

        start_idx = page * per_page
        end_idx = start_idx + per_page
        page_items = items[start_idx:end_idx]

        header = self._as_text(title)
        if escape_html:
            header = html_escape(header)
        lines = [f"<blockquote>{header}</blockquote>", "<blockquote>"]
        for i, item in enumerate(page_items, start_idx + 1):
            v = self._as_text(item)
            if escape_html:
                v = html_escape(v)
            lines.append(f"{i}. {v}")
        lines.append("</blockquote>")
        lines.append(f"<blockquote>📄 {page + 1}/{total_pages}</blockquote>")
        return "\n".join(lines), page, total_pages

    def _render_text_page(
        self,
        full_text: str,
        page: int,
        chars_per_page: int,
    ) -> tuple[str, int, int]:
        """Split *full_text* into pages, strip tags, escape, wrap in ``<blockquote expandable>``.

        Returns:
            (safe_block, current_page, total_pages)
        """
        import re
        from html import escape as html_escape

        chars_per_page = max(int(chars_per_page), 1)

        if not full_text:
            return "", 0, 1

        lines = full_text.split("\n")
        pages: list[str] = []
        cur: list[str] = []
        cur_len = 0
        for line in lines:
            add = len(line) + (1 if cur else 0)
            if cur and cur_len + add > chars_per_page:
                pages.append("\n".join(cur))
                cur = [line]
                cur_len = len(line)
            else:
                cur.append(line)
                cur_len += add
        if cur:
            pages.append("\n".join(cur))

        total_pages = len(pages)
        page = max(0, min(int(page), total_pages - 1))

        clean = html_escape(re.sub(r"<[^>]*>", "", pages[page]))

        return (
            f"<blockquote expandable>{clean}</blockquote>",
            page,
            total_pages,
        )

    async def _gallery_nav_cb(self, event, gallery_uuid: str, action: str):
        k = self.k
        session_key = self._gallery_session_key(gallery_uuid)
        gallery_data = self._session_get(session_key)
        if not gallery_data:
            await event.answer("❌ Session expired", alert=True)
            return

        rows = gallery_data.get("rows", [])
        title = self._as_text(gallery_data.get("title", ""))
        current_index = int(gallery_data.get("current_index", 0) or 0)
        escape_html_flag = bool(gallery_data.get("escape_html", False))
        total = len(rows)
        if total <= 0:
            await event.answer("❌ Empty gallery", alert=True)
            return

        match action:
            case "prev":
                current_index = (current_index - 1) % total
            case "next":
                current_index = (current_index + 1) % total
            case "first":
                current_index = 0
            case "last":
                current_index = total - 1
            case "refresh":
                current_index = current_index % total
            case "close":
                try:
                    await event.delete()
                except Exception:
                    pass
                self._sessions.pop(session_key, None)
                return
            case _:
                current_index = 0

        gallery_data["current_index"] = current_index
        session = self._sessions.get(session_key)
        if session:
            self._sessions[session_key] = _Session(
                expires_at=session.expires_at, data=gallery_data
            )

        gallery_text, media, _media_type = self._render_gallery(
            title, rows, current_index, escape_html=escape_html_flag
        )
        nav_buttons = self._nav_buttons(
            "gallery", gallery_uuid, page=current_index, total=total
        )
        try:
            await event.edit(
                gallery_text,
                file=media,
                buttons=nav_buttons,
                parse_mode="html",
            )
            await event.answer()
        except Exception as e:
            k.logger.error(f"gallery nav error: {e}")
            await event.answer(f"❌ Error: {e}", alert=True)

    async def _list_nav_cb(self, event, list_uuid: str, action: str):
        k = self.k
        session_key = self._list_session_key(list_uuid)
        list_data = self._session_get(session_key)
        if not list_data:
            await event.answer("❌ Session expired", alert=True)
            return

        items = list_data.get("items", [])
        title = self._as_text(list_data.get("title", ""))
        page = int(list_data.get("page", 0) or 0)
        per_page = int(list_data.get("per_page", 5) or 5)
        escape_html_flag = bool(list_data.get("escape_html", False))

        total_pages = (len(items) + per_page - 1) // per_page
        total_pages = max(total_pages, 1)

        match action:
            case "prev":
                page = (page - 1) % total_pages
            case "next":
                page = (page + 1) % total_pages
            case "first":
                page = 0
            case "last":
                page = total_pages - 1
            case "refresh":
                page = page % total_pages
            case "close":
                try:
                    await event.delete()
                except Exception:
                    pass
                self._sessions.pop(session_key, None)
                return
            case _:
                page = 0

        list_text, page, _tp = self._render_list(
            title, items, page, per_page, escape_html=escape_html_flag
        )
        list_data["page"] = page
        session = self._sessions.get(session_key)
        if session:
            self._sessions[session_key] = _Session(
                expires_at=session.expires_at, data=list_data
            )

        nav_buttons = self._nav_buttons("list", list_uuid, page=page, total=total_pages)
        try:
            await event.edit(list_text, buttons=nav_buttons, parse_mode="html")
            await event.answer()
        except Exception as e:
            k.logger.error(f"list nav error: {e}")
            await event.answer(f"❌ Error: {e}", alert=True)

    async def _text_nav_cb(self, event, text_uuid: str, action: str):
        k = self.k
        session_key = self._text_session_key(text_uuid)
        text_data = self._session_get(session_key)
        if not text_data:
            await event.answer("❌ Session expired", alert=True)
            return

        full_text = text_data.get("text", "")
        page = int(text_data.get("page", 0) or 0)
        chars_per_page = int(text_data.get("chars_per_page", 1000) or 1000)

        total_pages = max((len(full_text) + chars_per_page - 1) // chars_per_page, 1)

        match action:
            case "prev":
                page = (page - 1) % total_pages
            case "next":
                page = (page + 1) % total_pages
            case "first":
                page = 0
            case "last":
                page = total_pages - 1
            case "refresh":
                page = page % total_pages
            case "close":
                try:
                    await event.delete()
                except Exception:
                    pass
                self._sessions.pop(session_key, None)
                return
            case _:
                page = 0

        page_text, page, _tp = self._render_text_page(full_text, page, chars_per_page)
        text_data["page"] = page
        session = self._sessions.get(session_key)
        if session:
            self._sessions[session_key] = _Session(
                expires_at=session.expires_at, data=text_data
            )

        nav_buttons = self._nav_buttons("text", text_uuid, page=page, total=total_pages)
        try:
            await event.edit(page_text, buttons=nav_buttons, parse_mode="html")
            await event.answer()
        except Exception as e:
            k.logger.error(f"text nav error: {e}")
            await event.answer(f"❌ Error: {e}", alert=True)

    def _setup_temp_callback_handler(self) -> None:
        """Setup temporary callback handler for gallery/list items."""
        k = self.k
        inline_self = self

        async def temp_callback_handler(event) -> None:
            data_bytes = inline_self._as_bytes(getattr(event, "data", None))
            if not data_bytes:
                return

            data = inline_self._as_text(data_bytes)

            # One-off views: temp_callback_<uuid>
            if data.startswith("temp_callback_"):
                uuid_key = data[len("temp_callback_") :]
                item_data = inline_self._session_get(uuid_key, pop=True)
                if not item_data:
                    await event.answer("❌ Session expired", alert=True)
                    return

                item_type = item_data.get("type", "gallery")
                try:
                    escape_html_flag = bool(item_data.get("escape_html", False))
                    if item_type == "list":
                        title = inline_self._as_text(item_data.get("title", "List"))
                        items = item_data.get("items", [])
                        buttons = item_data.get("buttons")

                        list_title = html_escape(title) if escape_html_flag else title
                        list_text = f"{list_title}\n"
                        for i, item in enumerate(items, 1):
                            v = inline_self._as_text(item)
                            if escape_html_flag:
                                v = html_escape(v)
                            list_text += f"{i}. {v}\n"
                        await event.edit(list_text, buttons=buttons, parse_mode="html")
                        await event.answer()
                        return

                    media = item_data.get("media")
                    text = inline_self._as_text(item_data.get("text", ""))
                    buttons = item_data.get("buttons")
                    title = inline_self._as_text(item_data.get("title", ""))

                    full_text = html_escape(title) if escape_html_flag else title
                    if text:
                        full_text += (
                            f"\n{html_escape(text) if escape_html_flag else text}"
                        )

                    await event.edit(
                        full_text, file=media, buttons=buttons, parse_mode="html"
                    )
                    await event.answer()
                except Exception as e:
                    k.logger.error(f"temp_callback error: {e}")
                    await event.answer(f"❌ Error: {e}", alert=True)
                return

        try:
            self.register_callback_handler("temp_callback_", temp_callback_handler)
        except Exception as e:
            # Inline UI is optional; don't crash loader init.
            k.logger.error(f"Failed to register inline callback handlers: {e}")

    def register_inline_handler(self, pattern: str, handler) -> None:
        """Register an inline query handler for the given pattern.

        Args:
            pattern: Inline query pattern string.
            handler: Async callable to handle matching queries.
        """
        k = self.k
        k.logger.debug(
            f"[InlineManager] register_inline_handler pattern={pattern} module={k.current_loading_module}"
        )
        k.inline_handlers[pattern] = handler
        if k.current_loading_module:
            k.inline_handlers_owners[pattern] = k.current_loading_module
        k.logger.debug(
            f"[InlineManager] register_inline_handler done total_handlers={len(k.inline_handlers)}"
        )

    def unregister_module_inline_handlers(self, module_name: str) -> None:
        """Remove all inline handlers registered by *module_name*.

        Args:
            module_name: Module whose handlers should be removed.
        """
        k = self.k
        to_remove = [
            p for p, owner in k.inline_handlers_owners.items() if owner == module_name
        ]
        for pattern in to_remove:
            k.inline_handlers.pop(pattern, None)
            k.inline_handlers_owners.pop(pattern, None)
            k.logger.debug(f"Removed inline handler: {pattern}")

    def register_callback_handler(self, pattern, handler) -> None:
        """Register a Telethon CallbackQuery handler for *pattern*.

        Attaches the handler to the client immediately if already connected.

        Args:
            pattern: Bytes or str pattern for callback data.
            handler: Async callable.
        """
        k = self.k
        k.logger.debug(f"[InlineManager] register_callback_handler pattern={pattern}")
        try:
            # Telethon: `data=` is exact bytes match; `pattern=` uses `re.match` against bytes.
            # Most callbacks here are prefix-based ("gallery_<id>_next"), so use `pattern=`.
            pattern_bytes = pattern.encode() if isinstance(pattern, str) else pattern
            module_name = k.current_loading_module or getattr(
                handler,
                "__module__",
                "callback",
            )
            try:
                handler.__mcub_module_name__ = module_name
            except AttributeError:
                handler_func = getattr(handler, "__func__", None)
                if handler_func is not None:
                    handler_func.__mcub_module_name__ = module_name
            k.callback_handlers[pattern_bytes] = handler
            k.logger.debug(
                f"[InlineManager] register_callback_handler added total={len(k.callback_handlers)}"
            )

            if k.client:

                @k.client.on(events.CallbackQuery(pattern=pattern_bytes))
                async def _wrapper(event):
                    try:
                        checker = getattr(k, "should_deliver_module_event", None)
                        if callable(checker) and not checker(
                            event,
                            module=module_name,
                            action="callback_handler",
                        ):
                            return
                        _pe = wrap_event_for_module(event, module_name, k)
                        await handler(_pe)
                    except Exception as e:
                        await k.handle_error(
                            e, message="Callback handler error", event=event
                        )

        except Exception as e:
            k.logger.error(f"Callback registration error: {e}")

    def _format_telethon_buttons(self, buttons: Any) -> list[list[Any]]:
        from telethon.tl.custom.button import Button as TelethonButton
        from telethon.tl.tlobject import TLObject

        if not buttons:
            return []

        def is_button_obj(x: Any) -> bool:
            return isinstance(x, (TLObject, TelethonButton))

        def to_button(spec: Any) -> Any:
            if is_button_obj(spec):
                return spec

            if isinstance(spec, Mapping):
                t = str(spec.get("type", "callback")).lower()
                text = self._as_text(spec.get("text", "Button"))
                icon = spec.get("icon")
                style = spec.get("style")
                if t == "callback":
                    return Button.inline(
                        text,
                        self._as_bytes(spec.get("data", b"")),
                        icon=icon,
                        style=style,
                    )
                if t == "url":
                    url = self._as_text(spec.get("url", spec.get("data", "")))
                    return Button.url(text, url, icon=icon, style=style)
                if t == "switch":
                    return Button.switch_inline(
                        text,
                        self._as_text(spec.get("query", "")),
                        self._as_text(spec.get("hint", "")),
                        icon=icon,
                        style=style,
                    )
                return Button.inline(
                    text, self._as_bytes(spec.get("data", b"")), icon=icon, style=style
                )

            if isinstance(spec, (list, tuple)) and len(spec) >= 2:
                text = self._as_text(spec[0])
                t = self._as_text(spec[1]).lower()
                if t == "callback":
                    data = spec[2] if len(spec) >= 3 else b""
                    return Button.inline(text, self._as_bytes(data))
                if t == "url":
                    url = spec[2] if len(spec) >= 3 else ""
                    return Button.url(text, self._as_text(url))
                if t == "switch":
                    query = spec[2] if len(spec) >= 3 else ""
                    hint = spec[3] if len(spec) >= 4 else ""
                    return Button.switch_inline(
                        text, self._as_text(query), self._as_text(hint)
                    )
                data = spec[2] if len(spec) >= 3 else b""
                return Button.inline(text, self._as_bytes(data))

            return Button.inline(self._as_text(spec), b"")

        rows: list[list[Any]] = []

        # Accept both [btn, btn] and [[btn, btn], [btn]] forms.
        if (
            isinstance(buttons, (list, tuple))
            and buttons
            and isinstance(buttons[0], (list, tuple))
        ):
            for row in buttons:
                rows.append([to_button(x) for x in row])
            return rows

        for btn in buttons:
            rows.append([to_button(btn)])
        return rows

    async def inline_query_and_click(
        self,
        chat_id: Any,
        query: str,
        bot_username: str | None = None,
        result_index: int = 0,
        buttons: list | None = None,
        silent: bool = False,
        reply_to: int | None = None,
        form_sms: Message | None = None,
        **kwargs,
    ):
        """Perform an inline query and automatically click the specified result.

        Args:
            chat_id: Target chat ID.
            query: Inline query text.
            bot_username: Bot to query (defaults to config ``inline_bot_username``).
            result_index: Which result to click (0-based).
            buttons: Optional list of buttons to attach.
            silent: Send the resulting message silently.
            reply_to: Reply-to message ID.

        Returns:
            (success: bool, InlineMessage | None)
        """
        k = self.k
        chat_id, _target_event = self._resolve_target_chat(chat_id)
        top_msg_id = kwargs.pop("top_msg_id", None) or self._extract_top_msg_id(
            reply_to
        )
        # Normalize reply_to in case it's called directly with a
        # MessageReplyHeader from event.message.reply_to
        reply_to = self._normalize_reply_to(reply_to)
        try:
            k.logger.debug(
                "[inline] inline_query_and_click start chat_id=%s query=%s bot=%s",
                chat_id,
                query,
                bot_username,
            )
            if not bot_username:
                bot_username = k.config.get("inline_bot_username")

            if (
                not bot_username
                and getattr(k, "is_bot_available", None)
                and k.is_bot_available()
            ):
                try:
                    bot_info = await k.bot_client.get_me()
                    if bot_info and getattr(bot_info, "username", None):
                        bot_username = bot_info.username
                        k.config["inline_bot_username"] = bot_username

                except Exception:
                    bot_username = None

            if not bot_username:
                k.logger.debug("[inline] inline_query_and_click abort: no bot username")
                raise ValueError("No inline bot configured")

            results = await k.client.inline_query(bot_username, query)
            k.logger.debug(
                "[inline] inline_query results=%d bot=%s",
                len(results) if results else 0,
                bot_username,
            )
            if not results:
                return False, None

            if result_index >= len(results):
                result_index = 0
                k.logger.debug("[inline] result_index reset to 0")

            from core_inline.handlers import (
                register_inline_id_waiter,
                wait_inline_id,
            )

            inline_id_waiter = register_inline_id_waiter(k, query)
            click_kwargs = {}
            if silent:
                click_kwargs["silent"] = silent
            if reply_to:
                click_kwargs["reply_to"] = reply_to
            click_kwargs.update(
                {
                    key: value
                    for key, value in kwargs.items()
                    if key not in _INLINE_FORM_ONLY_KWARGS
                }
            )
            try:
                message = await results[result_index].click(chat_id, **click_kwargs)
            except BadRequestError as e:
                err_upper = str(e).upper()
                if (
                    reply_to
                    and top_msg_id
                    and top_msg_id != reply_to
                    and any(
                        code in err_upper
                        for code in ("MESSAGE_ID_INVALID", "REPLY_MESSAGE_ID_INVALID")
                    )
                ):
                    click_kwargs["reply_to"] = top_msg_id
                    k.logger.warning(
                        "[inline] target message %s invalid, falling back to topic %s",
                        reply_to,
                        top_msg_id,
                    )
                    message = await results[result_index].click(chat_id, **click_kwargs)
                elif reply_to and "TOPIC_CLOSED" in err_upper:
                    click_kwargs.pop("reply_to", None)
                    k.logger.warning(
                        "[inline] target topic is closed, retrying inline result without reply_to"
                    )
                    message = await results[result_index].click(chat_id, **click_kwargs)
                else:
                    raise
            if form_sms:
                delete = self._safe_getattr(form_sms, "delete")
                if callable(delete):
                    await delete()

            if message:
                cache = getattr(k, "cache", None)
                form_data = (cache.get(query) if cache is not None else None) or {}
                inline_msg_id = getattr(message, "inline_message_id", None) or getattr(
                    message, "_inline_msg_id", None
                )
                if inline_msg_id:
                    form_data["inline_message_id"] = inline_msg_id
                    if cache:
                        cache.set(query, form_data, ttl=form_data.get("_ttl", 3600))
                else:
                    # Telethon's click() only sees the inline id when it is part
                    # of sendInlineBotResult's response updates, which is the
                    # bot's feedback and often has msg_id unset. Wait for the
                    # real UpdateBotInlineSend so the message can be edited.
                    inline_msg_id = await wait_inline_id(
                        k, query, waiter=inline_id_waiter
                    )
                    if inline_msg_id:
                        message.inline_message_id = inline_msg_id
                        message._inline_msg_id = inline_msg_id

            k.logger.debug(
                "[inline] clicked index=%d chat_id=%s silent=%s reply_to=%s",
                result_index,
                chat_id,
                silent,
                reply_to,
            )
            message.form_id = query
            from core.lib.types import InlineMessage as NativeInlineMessage

            inline_message = NativeInlineMessage(message, unit_id=query, kernel=k)
            from core.lib.types.inline_message import is_inline_message_id

            inline_msg_id = getattr(message, "inline_message_id", None) or getattr(
                message, "_inline_msg_id", None
            )
            if is_inline_message_id(inline_msg_id):
                inline_message.inline_message_id = inline_msg_id
            return True, inline_message

        except ChatSendInlineForbiddenError:
            if form_sms:
                await form_sms.edit(
                    f'<tg-emoji emoji-id="5767151002666929821">🚫</tg-emoji> {self.s("warning_not_allowed_inline")}',
                    parse_mode="html",
                )
            return False, None

        except BadRequestError as e:
            if "TOPIC_CLOSED" in str(e).upper():
                k.logger.warning(
                    "[inline] inline result could not be sent: topic closed"
                )
                if form_sms:
                    await form_sms.edit(
                        self.s("warning_not_allowed_inline"),
                        parse_mode="html",
                    )
                return False, None
            await k.handle_error(e, message="Inline query/click error")
            return False, None

        except Exception as e:
            await k.handle_error(e, message="Inline query/click error")
            raw_tb = "".join(traceback.format_exception(*sys.exc_info())).replace(
                "Traceback (most recent call last):\n", ""
            )
            if form_sms:
                await form_sms.edit(
                    f"<tg-emoji emoji-id='5465665476971471368'>❌</tg-emoji> {self.s('open_inline_form_error', raw_tb=raw_tb)}",
                    parse_mode="html",
                )
            return False, None

    async def query(
        self,
        chat_id: int,
        query: str,
        bot_username: str | None = None,
        result_index: int = 0,
        buttons: list | None = None,
        silent: bool = False,
        reply_to: int | None = None,
        form_sms: Message | None = None,
        **kwargs,
    ):
        """Alias inline_query_and_click()"""

        return await self.inline_query_and_click(
            chat_id,
            query,
            bot_username,
            result_index,
            buttons,
            silent,
            reply_to,
            form_sms,
            **kwargs,
        )

    async def inline_form(
        self,
        chat_id: Any,
        title: str,
        fields=None,
        buttons=None,
        auto_send: bool = True,
        ttl: int = 200,
        media: str | None = None,
        media_type: str = "photo",
        reply_to: int | None = None,
        parse_mode: str = "html",
        rich_text: str | None = None,
        rich_parse_mode: str = "html",
        rich_message: Any = None,
        rich_rtl: bool | None = None,
        rich_noautolink: bool | None = None,
        rich_files: Any = None,
        **kwargs,
    ):
        """Create and optionally send an inline form.

        Args:
            chat_id: Target chat, peer/entity, or an event/message with
                     ``chat_id``/``peer_id``.  When an event with ``edit()`` is
                     passed, the temporary "opening form" status is edited in
                     that event instead of sending a separate message.
            title: Form title / first line.
            fields: Dict or list of field values appended below the title.
            buttons: Buttons in any supported format.
            auto_send: If True, send immediately and return (success, message).
                       If False, return the form_id string.
            ttl: Cache TTL for the form (seconds).
            media: Public URL or file_id of a photo/document/gif to attach.
            media_type: One of "photo", "document", "gif" (default "photo").
            reply_to: Topic/thread message ID for supergroups with topics.
                      Can be an int, or a MessageReplyHeader object from
                      event.message.reply_to - will be normalized to int.
            parse_mode: Parse mode for the form message (default "html").
            rich_text: Optional HTML/Markdown source for a Telegram
                       ``rich_message`` inline form.
            rich_parse_mode: Format for rich_text ("html", "markdown" or "md").
            rich_message: Prebuilt Telethon InputRichMessage object.
            rich_rtl: Render rich message right-to-left.
            rich_noautolink: Disable automatic links in rich message.
            rich_files: Optional InputRichFile references used by rich_text.

        Returns:
            (success, InlineMessage) when auto_send=True, else form_id str.
        """
        chat_id, target_event = self._resolve_target_chat(chat_id)
        top_msg_id = kwargs.pop("top_msg_id", None) or self._extract_top_msg_id(
            reply_to
        )
        # Normalize reply_to: event.message.reply_to in newer Telegram API
        # gives MessageReplyHeader, not an int. Extract the actual ID.
        reply_to = self._normalize_reply_to(reply_to)
        k = self.k
        form_sms = None
        try:
            photo = kwargs.pop("photo", None)
            gif = kwargs.pop("gif", None)
            file = kwargs.pop("file", None)
            document = kwargs.pop("document", None)
            video = kwargs.pop("video", None)
            audio = kwargs.pop("audio", None)
            if media is None:
                if photo is not None:
                    media = photo
                    media_type = "photo"
                elif gif is not None:
                    media = gif
                    media_type = "gif"
                elif video is not None:
                    media = video
                    media_type = "video"
                elif document is not None:
                    media = document
                    media_type = "document"
                elif file is not None:
                    media = file
                    media_type = "document"
                elif audio is not None:
                    media = audio
                    media_type = "audio"

            lines = [title]
            if isinstance(fields, dict):
                lines += [f"{fk}: {fv}" for fk, fv in fields.items()]
            elif isinstance(fields, list):
                lines += [f"Field {i}: {v}" for i, v in enumerate(fields, 1)]

            handlers_cls = _get_inline_handlers_cls()
            if handlers_cls is None:
                raise RuntimeError("InlineHandlers unavailable")
            handlers = handlers_cls(k, k.bot_client)
            form_id = handlers.create_inline_form(
                "\n".join(lines),
                buttons,
                ttl,
                media=media,
                media_type=media_type,
                parse_mode=parse_mode,
                rich_text=rich_text,
                rich_parse_mode=rich_parse_mode,
                rich_message=rich_message,
                rich_rtl=rich_rtl,
                rich_noautolink=rich_noautolink,
                rich_files=rich_files,
            )

            if auto_send:
                status_text = (
                    '<tg-emoji emoji-id="5204110240752110921">🕳️</tg-emoji> '
                    f'{self.s("open_inline_form")}'
                )
                try:
                    form_sms = (
                        await self._edit_form_status(
                            target_event,
                            status_text,
                            parse_mode=parse_mode,
                        )
                        if target_event is not None
                        else None
                    )
                    send_kwargs = {"parse_mode": parse_mode}
                    if reply_to is not None:
                        send_kwargs["reply_to"] = reply_to
                    if form_sms is None:
                        try:
                            form_sms = await k.client.send_message(
                                chat_id,
                                status_text,
                                **send_kwargs,
                            )
                        except BadRequestError:
                            if top_msg_id and top_msg_id != reply_to:
                                send_kwargs["reply_to"] = top_msg_id
                                form_sms = await k.client.send_message(
                                    chat_id,
                                    status_text,
                                    **send_kwargs,
                                )
                            else:
                                raise
                except Exception:
                    form_sms = None
                return await self.inline_query_and_click(
                    chat_id=chat_id,
                    query=form_id,
                    form_sms=form_sms,
                    reply_to=reply_to,
                    top_msg_id=top_msg_id,
                    **kwargs,
                )
            return form_id

        except Exception as e:
            await k.handle_error(e, message="Inline form error")
            raw_tb = "".join(traceback.format_exception(*sys.exc_info())).replace(
                "Traceback (most recent call last):\n", ""
            )
            if auto_send:
                if form_sms:
                    await form_sms.edit(
                        f'<tg-emoji emoji-id="5465665476971471368">❌</tg-emoji> {self.s("open_inline_form_error", raw_tb=raw_tb)}',
                        parse_mode="html",
                    )
            return (False, None) if auto_send else None

    async def rich_form(
        self,
        chat_id: int,
        rich_text: str | None = None,
        *,
        buttons=None,
        rich_buttons=None,
        auto_send: bool = True,
        ttl: int = 200,
        reply_to: int | None = None,
        rich_parse_mode: str = "html",
        rich_message: Any = None,
        text: str | None = None,
        parse_mode: str | None = None,
        rtl: bool | None = None,
        noautolink: bool | None = None,
        files: Any = None,
        rich_media: Any = None,
        **kwargs,
    ):
        """Create and optionally send an inline form with rich formatting.

        ``rich_text`` is sent as Telegram ``rich_message`` content when the
        inline bot is answered through Telethon-MCUB. ``text`` is an optional
        fallback shown by clients/adapters that do not support rich messages.
        ``buttons`` remains normal reply markup; ``rich_buttons`` appends
        callback page-button rows to HTML rich text.
        """

        if rich_text is None and rich_message is None:
            raise ValueError("Either rich_text or rich_message must be provided")

        mode = rich_parse_mode.lower() if isinstance(rich_parse_mode, str) else "html"
        if (
            mode == "html"
            and isinstance(rich_text, str)
            and _RICH_THINKING_TAG_RE.search(rich_text)
        ):
            raise ValueError(
                "<tg-thinking> is draft-only and unsupported in inline results"
            )
        if rich_message is not None:
            _validate_prebuilt_rich_blocks(rich_message)
        if rich_buttons is not None:
            if rich_message is not None:
                raise ValueError(
                    "rich_buttons require HTML rich_text, not rich_message"
                )
            if mode != "html":
                raise ValueError("rich_buttons require rich_parse_mode='html'")
            rich_text = append_rich_buttons(rich_text, rich_buttons)

        if text is None:
            text = rich_text or ""

        if parse_mode is None:
            parse_mode = "markdown" if mode in {"markdown", "md"} else "html"

        rich_text, rich_files = await self._normalize_rich_media_for_form(
            rich_media, files, rich_text=rich_text
        )

        return await self.inline_form(
            chat_id=chat_id,
            title=text,
            fields=None,
            buttons=buttons,
            auto_send=auto_send,
            ttl=ttl,
            reply_to=reply_to,
            parse_mode=parse_mode,
            rich_text=rich_text,
            rich_parse_mode=rich_parse_mode,
            rich_message=rich_message,
            rich_rtl=rtl,
            rich_noautolink=noautolink,
            rich_files=rich_files,
            **kwargs,
        )

    async def _normalize_rich_media_for_form(
        self,
        rich_media: Any = None,
        files: Any = None,
        rich_text: str | None = None,
    ) -> tuple[str | None, list[Any] | None]:
        result = []
        refs = self._extract_rich_media_refs(rich_text)
        if files:
            if isinstance(files, (list, tuple)):
                result.extend(files)
            else:
                result.append(files)

        if rich_media:
            specs = self._iter_rich_media_specs(rich_media)
            for spec in specs:
                rich_file, resolved_type = await self._make_input_rich_file_for_form(
                    spec, refs.get(str(spec.get("id")))
                )
                result.append(rich_file)
                if refs.get(str(spec.get("id"))) == "media":
                    rich_text = self._replace_media_ref_type(
                        rich_text, str(spec.get("id")), resolved_type
                    )

        self._validate_rich_files_refs(result, self._extract_rich_media_refs(rich_text))
        return rich_text, result or None

    @staticmethod
    def _normalize_rich_media(
        rich_media: Any = None,
        files: Any = None,
        rich_text: str | None = None,
    ) -> list[Any] | None:
        result = []
        refs = InlineManager._extract_rich_media_refs(rich_text)
        if files:
            if isinstance(files, (list, tuple)):
                result.extend(files)
            else:
                result.append(files)

        if rich_media:
            specs = InlineManager._iter_rich_media_specs(rich_media)
            result.extend(
                InlineManager._make_input_rich_file(spec, refs.get(str(spec.get("id"))))
                for spec in specs
            )

        InlineManager._validate_rich_files_refs(result, refs)

        return result or None

    @staticmethod
    def _extract_rich_media_refs(rich_text: str | None) -> dict[str, str]:
        if not rich_text:
            return {}
        refs: dict[str, str] = {}
        for media_type, media_id in _RICH_MEDIA_REF_RE.findall(rich_text):
            refs.setdefault(media_id, media_type)
        return refs

    @staticmethod
    def _replace_media_ref_type(
        rich_text: str | None, media_id: str, media_type: str
    ) -> str | None:
        if not rich_text or media_type == "media":
            return rich_text
        return re.sub(
            rf"tg://media\?id={re.escape(media_id)}(?=\b|[\"'<>\s&])",
            f"tg://{media_type}?id={media_id}",
            rich_text,
        )

    @staticmethod
    def _iter_rich_media_specs(rich_media: Any):
        if isinstance(rich_media, Mapping):
            if "id" in rich_media:
                yield rich_media
            else:
                for media_id, media in rich_media.items():
                    yield {"id": media_id, "media": media}
            return

        if isinstance(rich_media, Sequence) and not isinstance(
            rich_media, (str, bytes, bytearray)
        ):
            for item in rich_media:
                if isinstance(item, Mapping):
                    yield item
                elif (
                    isinstance(item, Sequence)
                    and not isinstance(item, (str, bytes, bytearray))
                    and len(item) >= 2
                ):
                    yield {"id": item[0], "media": item[1]}
                else:
                    raise TypeError(
                        "rich_media items must be dicts or (id, media) pairs"
                    )
            return

        raise TypeError("rich_media must be a mapping, a spec dict, or a list of specs")

    @staticmethod
    def _make_input_rich_file(
        spec: Mapping[str, Any], referenced_type: str | None = None
    ) -> Any:
        if tg_utils is None or tg_types is None:
            raise RuntimeError("Telethon rich media helpers are not available")

        media_id = spec.get("id")
        if not media_id:
            raise ValueError("rich_media spec requires a non-empty 'id'")
        media_id = str(media_id)
        media = spec.get("media", spec.get("file"))
        media_type = spec.get("type") or referenced_type

        if spec.get("photo") is not None:
            media = spec["photo"]
            media_type = media_type or "photo"
        if spec.get("document") is not None:
            media = spec["document"]
            media_type = media_type or "document"
        if media is None:
            raise ValueError("rich_media spec requires 'media', 'photo' or 'document'")

        if media_type in {None, "photo"}:
            try:
                return tg_types.InputRichFilePhoto(
                    media_id, tg_utils.get_input_photo(media)
                )
            except TypeError as e:
                if media_type == "photo":
                    raise ValueError(
                        f"rich_media id {media_id!r} is referenced as photo but the value is not a photo"
                    ) from e

        if media_type in {None, "document", "doc", "file", "audio", "video"}:
            try:
                return tg_types.InputRichFileDocument(
                    media_id, tg_utils.get_input_document(media)
                )
            except TypeError as e:
                if media_type is not None:
                    raise ValueError(
                        f"rich_media id {media_id!r} is referenced as {media_type} but the value is not a document"
                    ) from e

        raise TypeError(
            "rich_media value must be a Telegram photo/document/message media object "
            "or an InputPhoto/InputDocument"
        )

    async def _make_input_rich_file_for_form(
        self,
        spec: Mapping[str, Any],
        referenced_type: str | None = None,
    ) -> tuple[Any, str]:
        media_id = spec.get("id")
        media = spec.get("media", spec.get("file"))
        if spec.get("photo") is not None:
            media = spec["photo"]
        if spec.get("document") is not None:
            media = spec["document"]

        media_type = referenced_type or spec.get("type")
        if isinstance(media, str) and re.match(r"https?://", media):
            resolved_type = self._infer_url_rich_media_type(media, media_type)
            return (
                await self._upload_url_as_rich_file(
                    str(media_id), media, resolved_type
                ),
                resolved_type,
            )

        local_source = None
        if isinstance(media, os.PathLike):
            local_source = media
            if not os.path.exists(local_source):
                raise FileNotFoundError(
                    f"rich_media path does not exist: {local_source}"
                )
        elif isinstance(media, str) and os.path.exists(media):
            local_source = media

        if local_source is not None:
            if os.path.isdir(local_source):
                raise IsADirectoryError(
                    f"rich_media path is a directory: {local_source}"
                )
            resolved_type = self._infer_url_rich_media_type(
                os.fspath(local_source), media_type
            )
            return (
                await self._upload_source_as_rich_file(
                    str(media_id), local_source, resolved_type
                ),
                resolved_type,
            )

        rich_file = self._make_input_rich_file(spec, referenced_type)
        if tg_types is not None and isinstance(rich_file, tg_types.InputRichFilePhoto):
            return rich_file, "photo"
        if media_type in {"video", "audio"}:
            return rich_file, media_type
        return rich_file, "document"

    @staticmethod
    def _infer_url_rich_media_type(url: str, media_type: str | None = None) -> str:
        if media_type and media_type != "media":
            return "document" if media_type in {"doc", "file"} else media_type

        clean = url.split("?", 1)[0].split("#", 1)[0].lower()
        if clean.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
            return "photo"
        if clean.endswith((".mp4", ".mov", ".m4v", ".webm", ".mkv")):
            return "video"
        if clean.endswith((".mp3", ".ogg", ".oga", ".m4a", ".wav", ".flac")):
            return "audio"
        return "document"

    async def _upload_url_as_rich_file(
        self, media_id: str, url: str, media_type: str
    ) -> Any:
        """Upload a remote URL as a rich file (kept for public/test callers)."""
        return await self._upload_source_as_rich_file(media_id, url, media_type)

    @staticmethod
    async def _download_url_bytes(url: str) -> io.BytesIO:
        """Download a remote URL locally so Telegram gets an uploaded file
        instead of an *External media reference it has to fetch itself
        (which fails with MediaInvalid on hosts that block Telegram)."""
        import aiohttp

        clean = url.split("?", 1)[0].split("#", 1)[0]
        name = os.path.basename(clean) or "media"
        async with aiohttp.ClientSession(
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as session:
            async with session.get(url, allow_redirects=True) as resp:
                resp.raise_for_status()
                data = await resp.read()
                content_type = (resp.content_type or "").lower()

        if not os.path.splitext(name)[1]:
            ext = mimetypes.guess_extension(content_type) if content_type else None
            name += ext or ""
        buf = io.BytesIO(data)
        buf.name = name
        return buf

    async def _upload_source_as_rich_file(
        self, media_id: str, source: str | os.PathLike[str], media_type: str
    ) -> Any:
        if tg_types is None or tg_functions is None or tg_utils is None:
            raise RuntimeError("Telethon rich media helpers are not available")

        if isinstance(source, str) and re.match(r"https?://", source, re.I):
            source = await self._download_url_bytes(source)

        # InputPhoto/InputDocument (access_hash + file_reference) are bound to the
        # account that uploaded them. The inline result is answered by the bot, so
        # the media must be uploaded by the bot client, not by the userbot,
        # otherwise SetInlineBotResults fails with RICH_MESSAGE_PHOTO_INVALID.
        client = getattr(self.k, "bot_client", None) or self.k.client

        _file_handle, media, _as_image = await client._file_to_media(
            source,
            force_document=media_type != "photo",
            supports_streaming=media_type == "video",
        )
        uploaded = await client(
            tg_functions.messages.UploadMediaRequest(tg_types.InputPeerSelf(), media)
        )

        if media_type == "photo":
            if getattr(uploaded, "photo", None) is None:
                raise ValueError("rich_media photo upload did not return a photo")
            return tg_types.InputRichFilePhoto(
                media_id, tg_utils.get_input_photo(uploaded.photo)
            )

        if getattr(uploaded, "document", None) is None:
            raise ValueError("rich_media upload did not return a document")
        return tg_types.InputRichFileDocument(
            media_id,
            tg_utils.get_input_document(uploaded.document),
        )

    @staticmethod
    def _validate_rich_files_refs(
        rich_files: list[Any], refs: Mapping[str, str]
    ) -> None:
        if not refs or tg_types is None:
            return

        by_id = {
            str(getattr(rich_file, "id", "")): rich_file for rich_file in rich_files
        }
        for media_id, media_type in refs.items():
            rich_file = by_id.get(media_id)
            if rich_file is None:
                continue

            if media_type == "photo" and not isinstance(
                rich_file, tg_types.InputRichFilePhoto
            ):
                raise ValueError(
                    f"rich_media id {media_id!r} is referenced as photo but resolved as document"
                )
            if media_type in {"document", "video", "audio"} and not isinstance(
                rich_file, tg_types.InputRichFileDocument
            ):
                raise ValueError(
                    f"rich_media id {media_id!r} is referenced as {media_type} but resolved as photo"
                )

    async def form(
        self,
        chat_id: int,
        title: str,
        fields=None,
        buttons=None,
        auto_send: bool = True,
        ttl: int = 200,
        media: str | None = None,
        media_type: str = "photo",
        reply_to: int | None = None,
        parse_mode: str = "html",
        **kwargs,
    ):
        return await self.inline_form(
            chat_id,
            title,
            fields,
            buttons,
            auto_send,
            ttl,
            media,
            media_type,
            reply_to,
            parse_mode,
            **kwargs,
        )

    async def gallery(
        self,
        chat_id: int,
        title: str,
        rows: list,
        ttl: int = 200,
        escape_html: bool = False,
        **kwargs,
    ):
        """Send an inline gallery with navigation.

        Creates a single gallery view with [<] [>] navigation buttons.
        Navigation data stored in cache with uuid.

        Args:
            chat_id: Target chat.
            title: Gallery header text.
            rows: List of items, each item is a dict with:
                - photo/gif/video: media URL
                - text: item description
                - title: item title
            ttl: Cache TTL for navigation data (seconds).

        Returns:
            (success, message) tuple.
        """
        k = self.k
        rows = rows[:10]

        if not rows:
            return False, None

        try:
            gallery_uuid = str(uuid.uuid4())[:8]
            session_key = self._gallery_session_key(gallery_uuid)
            self._session_put(
                session_key,
                {
                    "title": title,
                    "rows": rows,
                    "current_index": 0,
                    "escape_html": bool(escape_html),
                },
                ttl=ttl,
            )

            total_items = len(rows)
            gallery_text, media, media_type = self._render_gallery(
                title, rows, 0, escape_html=bool(escape_html)
            )
            nav_buttons = self._nav_buttons(
                "gallery", gallery_uuid, page=0, total=total_items
            )

            return await self.inline_form(
                chat_id=chat_id,
                title=gallery_text,
                fields=None,
                buttons=nav_buttons,
                auto_send=True,
                ttl=ttl,
                media=media,
                media_type=media_type,
                **kwargs,
            )

        except Exception as e:
            await k.handle_error(e, message="Inline gallery error")
            return (False, None)

    async def list(
        self,
        chat_id: int,
        title: str,
        items: list,
        ttl: int = 200,
        escape_html: bool = False,
        **kwargs,
    ):
        """Send an inline list with pagination.

        Creates a list view with [<] [>] navigation buttons.

        Args:
            chat_id: Target chat.
            title: List header.
            items: List of strings to display.
            ttl: Cache TTL.

        Returns:
            (success, message) tuple.
        """
        k = self.k

        if not items:
            return False, None

        try:
            list_uuid = str(uuid.uuid4())[:8]
            per_page = 5
            session_key = self._list_session_key(list_uuid)
            self._session_put(
                session_key,
                {
                    "title": title,
                    "items": items,
                    "per_page": per_page,
                    "page": 0,
                    "escape_html": bool(escape_html),
                },
                ttl=ttl,
            )

            list_text, _page, total_pages = self._render_list(
                title, items, page=0, per_page=per_page, escape_html=bool(escape_html)
            )
            nav_buttons = self._nav_buttons(
                "list", list_uuid, page=0, total=total_pages
            )

            return await self.inline_form(
                chat_id=chat_id,
                title=list_text,
                fields=None,
                buttons=nav_buttons,
                auto_send=True,
                ttl=ttl,
                **kwargs,
            )
        except Exception as e:
            k.logger.error(f"list error: {e}")
            await k.handle_error(e, message="Inline list error")
            return (False, None)

    async def text(
        self,
        chat_id: int,
        text: str,
        *,
        chars_per_page: int = 1000,
        ttl: int = 200,
        **kwargs,
    ):
        """Send long text split into pages with navigation.

        Args:
            chat_id: Target chat.
            text: The full text to split into pages.
            chars_per_page: Max characters per page (default 1000).
            ttl: Cache TTL for navigation data (seconds).

        Returns:
            (success, message) tuple.
        """
        k = self.k

        if not text:
            return False, None

        try:
            text_uuid = str(uuid.uuid4())[:8]
            session_key = self._text_session_key(text_uuid)
            self._session_put(
                session_key,
                {
                    "text": text,
                    "chars_per_page": chars_per_page,
                    "page": 0,
                },
                ttl=ttl,
            )

            page_text, _page, total_pages = self._render_text_page(
                text, page=0, chars_per_page=chars_per_page
            )
            nav_buttons = self._nav_buttons(
                "text", text_uuid, page=0, total=total_pages
            )

            return await self.inline_form(
                chat_id=chat_id,
                title=page_text,
                fields=None,
                buttons=nav_buttons,
                auto_send=True,
                ttl=ttl,
                **kwargs,
            )
        except Exception as e:
            k.logger.error(f"text pager error: {e}")
            await k.handle_error(e, message="Inline text pager error")
            return (False, None)

    def get_module_inline_commands(self, module_name: str) -> list:
        """Get inline commands registered by a module.

        Args:
            module_name: Name of the module.

        Returns:
            List of (command, description) tuples.
        """
        k = self.k
        commands = []

        for cmd, owner in k.inline_handlers_owners.items():
            if owner == module_name:
                handler = k.inline_handlers.get(cmd)
                doc = getattr(handler, "__doc__", None)
                commands.append((cmd, doc if doc else None))

        return commands


class InlineMessage:
    """Inline message wrapper for easy editing and deleting.

    Provides a clean API to manage inline messages without needing to store
    inline_message_id manually.

    Example:
        ```python
        # Create inline form
        success, msg = await kernel.inline_form(chat_id, "Hello!")

        # Later edit it
        msg.edit("New text!")

        # Or delete it
        msg.delete()

        # Or get existing message by form_id
        msg = InlineMessage.get(form_id, kernel)
        await msg.edit("Updated!")
        ```
    """

    def __init__(
        self,
        unit_id: str,
        kernel: Kernel,
    ) -> None:
        """Initialize InlineMessage.

        Args:
            unit_id: The form ID of the inline message (returned by inline_form).
            kernel: The kernel instance.
        """
        self.unit_id = unit_id
        self._kernel = kernel
        self._form_data: dict | None = None

    @classmethod
    def get(cls, unit_id: str, kernel: Kernel) -> InlineMessage | None:
        """Get an InlineMessage by unit/form ID or message ID.

        Args:
            unit_id: The form ID or message ID to look up.
            kernel: The kernel instance.

        Returns:
            InlineMessage instance if found, None otherwise.
        """
        msg = cls(unit_id, kernel)
        if msg._load_form_data():
            return msg
        return None

    def _load_form_data(self) -> bool:
        """Load form data from cache.

        Reads ``kernel.cache`` directly: constructing ``InlineHandlers`` just to
        call ``get_inline_form`` would open an aiohttp session and rebuild the
        inline manager on every access.
        """
        cache = getattr(self._kernel, "cache", None)
        if cache is None:
            return False

        form_data = cache.get(self.unit_id) or cache.get(f"msg_{self.unit_id}")
        if not form_data:
            return False

        self._form_data = form_data
        return True

    @property
    def text(self) -> str:
        """Get current message text."""
        if self._form_data:
            return self._form_data.get("text", "")
        return ""

    @property
    def buttons(self) -> list | None:
        """Get current message buttons."""
        if self._form_data:
            return self._form_data.get("buttons")
        return None

    async def edit(
        self,
        text: str | None = None,
        buttons: list | None = None,
        **kwargs,
    ) -> InlineMessage:
        """Edit the inline message.

        Args:
            text: New message text (optional).
            buttons: New buttons (optional).
            **kwargs: Additional arguments passed to edit_message.

        Returns:
            Self for chaining.

        Example:
            ```python
            msg = InlineMessage.get(form_id, kernel)
            await msg.edit("New text", buttons=[[Button.callback("Click", "data")]])
            ```
        """
        from core.lib.types.inline_message import build_inline_edit_request

        cache = getattr(self._kernel, "cache", None)
        form_data = None
        if cache is not None:
            form_data = cache.get(self.unit_id) or cache.get(f"msg_{self.unit_id}")
        if not form_data:
            return self

        update_data = dict(form_data)
        if text is not None:
            update_data["text"] = text
        if buttons is not None:
            update_data["buttons"] = self._normalize_buttons(buttons)

        if cache:
            cache.set(self.unit_id, update_data, ttl=3600)

        bot_client = getattr(self._kernel, "bot_client", None)
        user_client = getattr(self._kernel, "client", None)
        client = bot_client or user_client
        if client is None:
            return self

        inline_msg_id = form_data.get("inline_message_id")
        if inline_msg_id and bot_client:
            try:
                request = await build_inline_edit_request(
                    bot_client,
                    inline_msg_id,
                    text=text if text is not None else form_data.get("text", ""),
                    buttons=self._to_telethon_buttons(buttons) if buttons else None,
                    parse_mode="html",
                )
                if request is not None:
                    await bot_client(request)
            except Exception as e:
                self._kernel.logger.debug(f"InlineMessage.edit inline error: {e}")

        message = form_data.get("message")
        chat = form_data.get("chat")
        if message is not None and chat is not None and hasattr(client, "edit_message"):
            edit_kwargs = {"parse_mode": "html"}
            if buttons:
                edit_kwargs["buttons"] = self._to_telethon_buttons(buttons)
            edit_kwargs.update(kwargs)
            try:
                await client.edit_message(
                    chat,
                    message,
                    text or form_data.get("text", ""),
                    **edit_kwargs,
                )
            except Exception as e:
                self._kernel.logger.debug(f"InlineMessage.edit message error: {e}")

        self._form_data = update_data
        return self

    async def delete(self) -> bool:
        """Delete the inline message.

        Returns:
            True if deleted successfully, False otherwise.

        Example:
            ```python
            msg = InlineMessage.get(form_id, kernel)
            await msg.delete()
            ```
        """
        from telethon.tl.functions.messages import DeleteBotCallbackMessage

        bot_client = getattr(self._kernel, "bot_client", None)
        user_client = getattr(self._kernel, "client", None)
        client = bot_client or user_client
        if client is None:
            return False

        cache = getattr(self._kernel, "cache", None)
        form_data = None
        if cache is not None:
            form_data = cache.get(self.unit_id) or cache.get(f"msg_{self.unit_id}")
        if not form_data:
            return False

        inline_msg_id = form_data.get("inline_message_id")
        if inline_msg_id and bot_client:
            try:
                from core.lib.types.inline_message import (
                    _normalize_inline_message_id,
                )

                await bot_client(
                    DeleteBotCallbackMessage(
                        _normalize_inline_message_id(inline_msg_id)
                    )
                )
            except Exception as e:
                self._kernel.logger.debug(f"InlineMessage.delete inline error: {e}")

        message = form_data.get("message")
        chat = form_data.get("chat")
        if (
            message is not None
            and chat is not None
            and hasattr(client, "delete_messages")
        ):
            try:
                await client.delete_messages(chat, message)
            except Exception as e:
                self._kernel.logger.debug(f"InlineMessage.delete message error: {e}")

        cache = getattr(self._kernel, "cache", None)
        if cache:
            cache.delete(self.unit_id)
            cache.delete(f"msg_{self.unit_id}")

        return True

    async def unload(self) -> bool:
        """Unload the inline unit (remove from cache).

        Returns:
            True if unloaded successfully.

        Example:
            ```python
            msg = InlineMessage.get(form_id, kernel)
            await msg.unload()
            ```
        """
        cache = getattr(self._kernel, "cache", None)
        if cache:
            cache.delete(self.unit_id)
            cache.delete(f"msg_{self.unit_id}")
        return True

    def _normalize_buttons(self, buttons: list) -> list:
        """Normalize buttons to internal format."""
        if not buttons:
            return []

        normalized = []
        for row in buttons:
            if isinstance(row, list):
                normalized.append(row)
            elif isinstance(row, dict):
                normalized.append([row])
            else:
                normalized.append([row])
        return normalized

    def _to_telethon_buttons(self, buttons) -> list | None:
        """Convert buttons to Telethon format."""
        if not buttons:
            return None

        from telethon import Button

        prepared = []
        for row in buttons:
            out_row = []
            for btn in row:
                if isinstance(btn, Button):
                    out_row.append(btn)
                elif isinstance(btn, dict):
                    btn_text = btn.get("text", "")
                    btn_data = btn.get("data", b"").encode() if btn.get("data") else b""
                    out_row.append(Button.callback(btn_text, btn_data))
                elif isinstance(btn, (tuple, list)) and len(btn) >= 2:
                    btn_text, btn_data = btn[0], btn[1]
                    if isinstance(btn_data, str):
                        btn_data = btn_data.encode()
                    out_row.append(Button.callback(btn_text, btn_data))
            if out_row:
                prepared.append(out_row)
        return prepared if prepared else None
