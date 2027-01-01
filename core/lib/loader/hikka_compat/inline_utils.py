# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import functools
import random
import re
import string
import time
import types
import typing

# Telegram uses integer document IDs, while inline markup carries strings.
# Use the Unicode alternatives from MCUB's built-in module buttons.
_EMOJI_ALTS = {
    5118861066981344121: "✅",
    5388785832956016892: "❌",
    5409235172979672859: "⚠️",
    5426958067763804056: "⏳",
    5332600281970517875: "🔄",
    5334673106202010226: "✏️",
    5411527152212411235: "🔗",
    5465300082628763143: "💬",
}
EMOJI_ALT_MAP: dict[int | str, str] = {
    key: alt
    for document_id, alt in _EMOJI_ALTS.items()
    for key in (document_id, str(document_id))
}

VALID_BUTTON_STYLES = {"danger", "primary", "success"}
_SUPPORTED_OBJECT_BUTTON_FIELDS = {
    "text",
    "url",
    "data",
    "callback_data",
    "switch_inline_query",
    "switch_inline_query_current_chat",
    "web_app",
    "copy",
    "copy_text",
    "style",
    "emoji_id",
}


def _drop_none_values(data: dict) -> dict:
    return {key: value for key, value in data.items() if value is not None}


def _filter_supported_object_button_fields(data: dict) -> dict:
    return {
        key: value
        for key, value in _drop_none_values(data).items()
        if key in _SUPPORTED_OBJECT_BUTTON_FIELDS
    }


def _object_to_dict(obj) -> dict | None:
    """Best-effort conversion for aiogram/pydantic inline button objects."""

    if isinstance(obj, dict):
        return dict(obj)

    for method_name in ("model_dump", "dict", "to_python", "to_dict"):
        method = getattr(obj, method_name, None)
        if not callable(method):
            continue
        try:
            if method_name in {"model_dump", "dict"}:
                data = method(exclude_none=True)
            else:
                data = method()
        except TypeError:
            try:
                data = method()
            except Exception:
                continue
        except Exception:
            continue
        if isinstance(data, dict) and data.get("text") is not None:
            return _filter_supported_object_button_fields(data)

    text = getattr(obj, "text", None)
    if text is None:
        return None

    data = {"text": text}
    for attr in (
        "url",
        "data",
        "callback_data",
        "switch_inline_query",
        "switch_inline_query_current_chat",
        "web_app",
        "copy_text",
    ):
        value = getattr(obj, attr, None)
        if value is not None:
            data[attr] = value
    return data


def _extract_markup_rows(markup):
    if isinstance(markup, dict):
        if "inline_keyboard" in markup:
            return markup.get("inline_keyboard") or []
        if "buttons" in markup:
            return markup.get("buttons") or []
        return None

    for attr in ("inline_keyboard", "buttons"):
        value = getattr(markup, attr, None)
        if value is not None:
            return value

    data = _object_to_dict(markup)
    if data:
        if "inline_keyboard" in data:
            return data.get("inline_keyboard") or []
        if "buttons" in data:
            return data.get("buttons") or []

    return None


def _normalize_button(button):
    return _object_to_dict(button) or button


class InlineMarkupBuilder:
    """Helper class to build inline markups for hikka compat"""

    def __init__(self):
        self._buttons: list[list[dict]] = []

    def add(
        self,
        text: str,
        callback: str | typing.Callable | None = None,
        url: str | None = None,
        input: str | None = None,
        **kwargs,
    ) -> "InlineMarkupBuilder":
        button: dict = {"text": text}

        if callback:
            if isinstance(callback, str):
                button["callback"] = callback
            else:
                button["callback"] = callback
        if url:
            button["url"] = url
        if input:
            button["input"] = input

        button.update(kwargs)

        if not self._buttons:
            self._buttons.append([])

        self._buttons[-1].append(button)
        return self

    def row(self) -> "InlineMarkupBuilder":
        self._buttons.append([])
        return self

    def build(self) -> list[list[dict]]:
        return [row for row in self._buttons if row]

    def __iter__(self):
        return iter(self.build())

    def __repr__(self):
        return f"<InlineMarkupBuilder buttons={len(self._buttons)}>"


def generate_markup(
    markup: list[list[dict]] | list[dict] | dict | str | None,
    custom_map: dict[str, dict] | None = None,
    inline_proxy=None,
    unit_id: str | None = None,
) -> list[list[dict]] | None:
    if not markup:
        return None

    normalized = _normalize_markup(markup, inline_proxy=inline_proxy)
    if not normalized:
        return None

    ttl = getattr(inline_proxy, "_current_form_ttl", 3600) if inline_proxy else 3600

    return process_buttons(
        normalized,
        custom_map=custom_map,
        inline_proxy=inline_proxy,
        unit_id=unit_id,
        ttl=ttl,
    )


def process_buttons(
    buttons: list[list[dict]],
    custom_map: dict[str, dict] | None = None,
    inline_proxy=None,
    unit_id: str | None = None,
    ttl: int = 3600,
) -> list[list[dict]]:
    if custom_map is None:
        custom_map = getattr(inline_proxy, "_custom_map", None)

    result: list[list[dict]] = []

    for row in _normalize_markup(buttons):
        processed_row: list[dict] = []
        for button in row:
            if not isinstance(button, dict):
                continue

            btn_copy = dict(button)
            _apply_action_button(btn_copy, inline_proxy)

            register_callback = getattr(
                inline_proxy,
                "_register_hikka_callback_button",
                None,
            )
            callback_registered_by_proxy = False
            if "callback" in btn_copy and callable(register_callback):
                register_callback(btn_copy, unit_id=unit_id)
                callback_registered_by_proxy = True
            elif "callback" in btn_copy and "_callback_data" not in btn_copy:
                btn_copy["_callback_data"] = _generate_id(30)

            if "input" in btn_copy and "_switch_query" not in btn_copy:
                btn_copy["_switch_query"] = _register_input_button(
                    btn_copy,
                    inline_proxy=inline_proxy,
                    unit_id=unit_id,
                    ttl=ttl,
                )

            if (
                custom_map is not None
                and "callback" in btn_copy
                and "_callback_data" in btn_copy
                and not callback_registered_by_proxy
            ):
                custom_map[btn_copy["_callback_data"]] = {
                    "handler": btn_copy["callback"],
                    "always_allow": btn_copy.get("always_allow", []),
                    "args": btn_copy.get("args", ()),
                    "kwargs": btn_copy.get("kwargs", {}),
                    "force_me": bool(btn_copy.get("force_me", False)),
                    "disable_security": bool(btn_copy.get("disable_security", False)),
                    "unit_id": unit_id or btn_copy.get("unit_id"),
                }

                if inline_proxy is not None and not callable(register_callback):
                    kernel = getattr(inline_proxy, "_kernel", None)
                    if kernel is not None:
                        cb_map = getattr(kernel, "inline_callback_map", None)
                        if cb_map is None:
                            cb_map = {}
                            kernel.inline_callback_map = cb_map

                        from .inline_types import InlineCall

                        cb_id = btn_copy["_callback_data"]
                        cb_handler = btn_copy["callback"]
                        cb_args = btn_copy.get("args", ())
                        cb_kwargs = btn_copy.get("kwargs", {})

                        async def _hikka_callback_wrapper(
                            event,
                            _id=cb_id,
                            _h=cb_handler,
                            _a=cb_args,
                            _k=cb_kwargs,
                            _proxy=inline_proxy,
                        ):
                            from_user_id = getattr(
                                getattr(event, "from_user", None), "id", None
                            )
                            inline_message_id = getattr(
                                event, "inline_message_id", None
                            )
                            message = getattr(event, "message", None)
                            chat_id = getattr(event, "chat_id", None) or getattr(
                                message, "chat_id", None
                            )
                            message_id = getattr(event, "message_id", None) or getattr(
                                message, "id", None
                            )
                            data_raw = getattr(event, "data", b"") or b""
                            data_str = (
                                data_raw.decode(errors="replace")
                                if isinstance(data_raw, (bytes, bytearray))
                                else str(data_raw)
                            )
                            payload = getattr(_proxy, "_custom_map", {}).get(
                                data_str,
                                {},
                            )
                            unit_id = (
                                payload.get("unit_id", "")
                                if isinstance(payload, dict)
                                else ""
                            )

                            call_obj = InlineCall(
                                data_str,
                                unit_id=unit_id,
                                inline_proxy=_proxy,
                                original_call=event,
                                inline_message_id=inline_message_id,
                                chat_id=chat_id,
                                message_id=message_id,
                                from_user_id=from_user_id,
                            )
                            return await _h(call_obj, *_a, **_k)

                        cb_map[btn_copy["_callback_data"]] = {
                            "handler": _hikka_callback_wrapper,
                            "args": (),
                            "kwargs": {},
                            "expires_at": time.time() + ttl,
                        }

            result_button = _build_button(btn_copy)
            if result_button:
                processed_row.append(result_button)

        if processed_row:
            result.append(processed_row)

    return result


def _generate_id(length: int) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=length))


def _register_input_button(
    button: dict,
    inline_proxy=None,
    unit_id: str | None = None,
    ttl: int = 3600,
) -> str:
    """Register a hikka-style "input" button handler.

    Hikka modules build buttons like::

        {"text": "...", "input": "placeholder", "handler": cb, "args": (...)}

    Tapping the button opens the bot's inline mode in the current chat
    (switch_inline_query_current_chat). Whatever the user types and sends is
    delivered back to ``handler(call, typed_text, *args, **kwargs)``, where
    ``call`` is an :class:`InlineCall` bound to the newly sent inline
    message (so ``call.edit(...)`` works as expected).

    Returns the switch-query token (used as the inline_temp uuid). Falls
    back to a plain random id (non-functional, but visually identical) if
    the handler can't be wired up (e.g. no kernel/register available).
    """
    handler = button.get("handler")
    kernel = getattr(inline_proxy, "_kernel", None)
    if handler is None or kernel is None or not hasattr(kernel, "register"):
        return _generate_id(10)

    from .inline_types import InlineCall

    from core.lib.types.inline_message import (
        _serialize_inline_message_id,
        is_inline_message_id,
    )

    args = button.get("args", ())
    kwargs = button.get("kwargs", {})

    async def _hikka_input_wrapper(event, query_args, _data=None):
        msg_id = getattr(event, "msg_id", None)
        inline_message_id = None
        if is_inline_message_id(msg_id):
            inline_message_id = _serialize_inline_message_id(msg_id)
        elif msg_id is not None:
            inline_message_id = str(msg_id)

        call_obj = InlineCall(
            query_args,
            unit_id=unit_id or "",
            inline_proxy=inline_proxy,
            original_call=event,
            inline_message_id=inline_message_id,
            from_user_id=getattr(event, "user_id", None),
        )
        return await handler(call_obj, query_args, *args, **kwargs)

    return kernel.register.inline_temp(
        _hikka_input_wrapper,
        ttl=ttl,
        allow_user=button.get("allow_user"),
        allow_ttl=int(button.get("allow_ttl", 100)),
    )


def _normalize_markup(markup, inline_proxy=None) -> list[list[dict]]:
    if not markup:
        return []

    if isinstance(markup, str):
        units = getattr(inline_proxy, "_units", {}) if inline_proxy is not None else {}
        unit = units.get(markup, {})
        markup = unit.get("buttons", [])

    extracted_rows = _extract_markup_rows(markup)
    if extracted_rows is not None:
        markup = extracted_rows
    elif isinstance(markup, dict):
        return [[dict(markup)]]
    else:
        button = _object_to_dict(markup)
        if button is not None:
            return [[button]]

    if not isinstance(markup, (list, tuple)):
        return []

    if not markup:
        return []

    if any(_object_to_dict(i) is not None for i in markup):
        return [[_normalize_button(btn) for btn in markup]]

    normalized: list[list] = []
    for row in markup:
        row_button = _object_to_dict(row)
        if row_button is not None:
            normalized.append([row_button])
            continue
        if isinstance(row, (list, tuple)):
            normalized.append([_normalize_button(btn) for btn in row])

    return [row for row in normalized if row]


def _apply_action_button(button: dict, inline_proxy=None) -> None:
    if "callback" in button:
        return

    action = str(button.get("action", "")).lower()
    if not action:
        return

    if action == "close":
        callback = getattr(inline_proxy, "_close_unit_handler", None)
        if callback:
            button["callback"] = callback
        return

    if action == "unload":
        callback = getattr(inline_proxy, "_unload_unit_handler", None)
        if callback:
            button["callback"] = callback
        return

    if action == "answer":
        text = str(button.get("message", ""))
        if not text:
            return

        callback = getattr(inline_proxy, "_answer_unit_handler", None)
        if callback:
            button["callback"] = functools.partial(
                callback,
                show_alert=bool(button.get("show_alert", False)),
                text=text,
            )


def _build_button(button: dict) -> dict | None:
    result: dict = {"text": str(button.get("text", ""))}

    style = button.get("style")
    if style and style in VALID_BUTTON_STYLES:
        result["style"] = style

    emoji_id = button.get("emoji_id")
    if emoji_id:
        result["emoji_id"] = str(emoji_id)

    if "url" in button:
        result["url"] = button["url"]
    elif "callback" in button:
        result["callback_data"] = button.get("_callback_data", "")
    elif "callback_data" in button:
        result["callback_data"] = str(button.get("callback_data", ""))
    elif "data" in button:
        result["callback_data"] = str(button.get("data", ""))
    elif "switch_inline_query_current_chat" in button:
        result["switch_inline_query_current_chat"] = str(
            button.get("switch_inline_query_current_chat", "")
        )
    elif "input" in button:
        hint = str(button.get("input") or "").strip()
        token = str(button.get("_switch_query") or "")
        result["switch_inline_query_current_chat"] = (
            f"{token} {hint}" if token and hint else f"{token} "
        )
    elif "switch_inline_query" in button:
        result["switch_inline_query"] = str(button.get("switch_inline_query", ""))
    elif "copy" in button or "copy_text" in button:
        copy_value = button.get("copy")
        if copy_value is None:
            copy_value = button.get("copy_text")
        if isinstance(copy_value, dict):
            copy_value = copy_value.get("text", "")
        result["copy_text"] = str(copy_value or "")
    elif "web_app" in button:
        result["web_app"] = button["web_app"]

    return result


class InlineUnit:
    """Base class for inline units"""

    pass


def sanitise_text(text: str | None) -> str:
    if not text:
        return ""

    text = str(text)
    text = text.replace("\x00", "")
    text = re.sub(r"</?emoji[^>]*>", "", text, flags=re.I)
    return text.strip()


def _build_inline_results(
    results: list[dict],
) -> list[dict]:
    processed: list[dict] = []

    for result in results:
        processed_result = _process_single_result(result)
        if processed_result:
            processed.append(processed_result)

    return processed


def _process_single_result(result: dict) -> dict | None:
    if not isinstance(result, dict):
        return None

    mandatory_fields = ["message", "photo", "gif", "video", "file"]
    if not any(field in result for field in mandatory_fields):
        return None

    return {
        "title": result.get("title", ""),
        "description": result.get("description", ""),
        "message": result.get("message", ""),
        "thumb": result.get("thumb"),
        "reply_markup": generate_markup(result.get("reply_markup")),
    }


_inline_utils_mod = types.ModuleType("__hikka_mcub_compat_inline_utils__")
for _name, _val in {
    "InlineMarkupBuilder": InlineMarkupBuilder,
    "generate_markup": generate_markup,
    "process_buttons": process_buttons,
    "sanitise_text": sanitise_text,
    "InlineUnit": InlineUnit,
    "VALID_BUTTON_STYLES": VALID_BUTTON_STYLES,
}.items():
    setattr(_inline_utils_mod, _name, _val)
