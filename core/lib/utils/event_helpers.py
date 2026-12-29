# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any


def edit_with_send_fallback(
    kernel: Any,
    event: Any,
    chat_id: int,
    edit: Callable[..., Awaitable[Any]] | None,
) -> Callable[..., Awaitable[Any]]:
    """Retry an edit as a new message and update the event's message IDs."""

    async def send(text: str, *args: Any, **kwargs: Any) -> Any:
        sent = await kernel.client.send_message(chat_id, text, *args, **kwargs)
        message_id = getattr(sent, "id", None)
        if message_id is not None:
            event.id = message_id
            event.message_id = message_id
        return sent

    async def edit_or_send(text: str, *args: Any, **kwargs: Any) -> Any:
        if edit is not None:
            try:
                return await edit(text, *args, **kwargs)
            except Exception as edit_error:
                kernel.logger.debug("Message edit failed, falling back to send: %s", edit_error)
                try:
                    return await send(text, *args, **kwargs)
                except Exception as send_error:
                    raise send_error from edit_error
        return await send(text, *args, **kwargs)

    return edit_or_send


def make_simple_event(kernel: Any, msg: Any, text: str, chat_id: int) -> Any:
    """Build a lightweight event object wrapping a freshly sent message."""

    class _SimpleEvent:
        def __init__(self) -> None:
            self.id = getattr(msg, "id", None)
            self.message_id = self.id
            self.chat_id = chat_id
            self.text = text
            self.message = msg
            self.sender_id = getattr(msg, "sender_id", None)
            self.reply_to_msg_id = getattr(msg, "reply_to_msg_id", None)
            self._client = kernel.client
            self.pipe_input = None
            self.pipe_output = None
            self.pipe_exit_code = 0
            self.piped = False
            self.no_add_args_to_input = False
            self.edit = edit_with_send_fallback(kernel, self, chat_id, self._edit)

        async def delete(self) -> None:
            try:
                await self._client.delete_messages(self.chat_id, [self.id])
            except Exception:
                pass

        async def get_reply_message(self) -> Any:
            if not self.reply_to_msg_id:
                return None
            try:
                return await self._client.get_messages(
                    self.chat_id, ids=self.reply_to_msg_id
                )
            except Exception:
                return None

        async def _edit(self, new_text: str, *args: Any, **kwargs: Any) -> Any:
            return await self._client.edit_message(
                self.chat_id, self.id, new_text, *args, **kwargs
            )

        async def get_sender(self) -> Any:
            return await self._client.get_entity(self.sender_id)

        async def get_chat(self) -> Any:
            return await self._client.get_entity(self.chat_id)

    return _SimpleEvent()


async def run_and_capture(kernel: Any, ev: Any, depth: int) -> str | None:
    """Run ev through process_command and return captured edit text."""
    captured: list[str] = []
    orig_edit = getattr(ev, "edit", None)

    class _FakeMsg:
        async def edit(self, *args: Any, **kwargs: Any) -> Any:
            return self

    async def _cap(new_text: Any, *args: Any, **kwargs: Any) -> _FakeMsg:
        if isinstance(new_text, str):
            captured.append(new_text)
        return _FakeMsg()

    ev.edit = _cap
    try:
        await kernel.process_command(ev, depth=depth)
    finally:
        if orig_edit is not None:
            ev.edit = orig_edit
        else:
            try:
                del ev.edit
            except AttributeError:
                pass

    explicit = getattr(ev, "pipe_output", None)
    return explicit if explicit is not None else (captured[-1] if captured else None)
