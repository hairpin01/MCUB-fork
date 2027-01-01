# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

# author: @Hairpin00
# version: 1.0.3
# description: Registration system for Telegram bot handlers

from __future__ import annotations

import asyncio
import inspect
import re
import sys
import time
import uuid
from collections.abc import Callable
from types import ModuleType
from typing import TYPE_CHECKING, Any

from core.lib.types.event import Event

try:
    from telethon import events
except ImportError:
    events = None
    print("\033[93m⚠  Degraded: telethon.events not available in register.py\033[0m")

try:
    from core.lib.loader.kernel_proxy import wrap_event_for_module
except ImportError:

    def wrap_event_for_module(e: Any, *a: Any, **kw: Any) -> Any:
        return e


if TYPE_CHECKING:
    from core.lib.types import Kernel, Message


def _doc_locale_from_kwarg(name: str | None) -> str | None:
    """Return locale suffix for ``doc_<locale>`` keyword names."""
    if not isinstance(name, str) or not name.startswith("doc_"):
        return None
    locale = name[4:].strip().lower()
    return locale or None


def _collect_command_docs(kwargs: dict[str, Any]) -> dict[str, str]:
    """Collect command docs from ``doc={...}`` and arbitrary ``doc_<locale>`` kwargs."""
    docs: dict[str, str] = {}

    doc = kwargs.get("doc")
    if isinstance(doc, dict):
        for key, value in doc.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            locale = key.strip().lower()
            value = value.strip()
            if locale and value:
                docs[locale] = value

    for key, value in kwargs.items():
        locale = _doc_locale_from_kwarg(key)
        if not locale or not isinstance(value, str):
            continue
        value = value.strip()
        if value:
            docs[locale] = value

    return docs


try:
    from core.lib.utils.exceptions import CommandConflictError
except ImportError:

    class CommandConflictError(Exception):
        pass


class InfiniteLoop:
    """
    Managed background loop tied to a module's lifecycle.

    Created by @kernel.register.loop(). The kernel starts it after the module
    loads (if autostart=True) and stops it automatically on unload.

    Attributes:
        status (bool): True while the loop is running.
    """

    def __init__(
        self,
        func: Callable,
        interval: int,
        autostart: bool,
        wait_before: bool,
    ) -> None:
        self.func = func
        self.interval = interval
        self.autostart = autostart
        self._wait_before = wait_before
        self._task: asyncio.Task | None = None
        self._kernel: Kernel | None = None
        self.status: bool = False
        self.last_run: float | None = None
        self.last_error: Exception | None = None
        self.fail_count: int = 0

    @property
    def is_running(self) -> bool:
        return bool(self._task and not self._task.done() and self.status)

    def start(self) -> None:
        """Start the loop. No-op if already running."""
        if self._task and not self._task.done():
            return
        self._task = asyncio.ensure_future(self._run())

    def restart(self) -> None:
        """Restart the loop regardless of its current state."""
        self.stop()
        self.start()

    def stop(self) -> None:
        """Stop the loop gracefully."""
        self.status = False
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _run(self) -> None:
        self.status = True
        try:
            while self.status:
                if self._wait_before:
                    await asyncio.sleep(self.interval)
                if not self.status:
                    break
                try:
                    self.last_run = time.time()
                    await self.func(self._kernel)
                    self.last_error = None
                    self.fail_count = 0
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.last_error = exc
                    self.fail_count += 1
                    if self._kernel:
                        self._kernel.logger.error(
                            f"InfiniteLoop error in '{self.func.__name__}': {exc}"
                        )
                        if hasattr(self._kernel, "handle_error"):
                            try:
                                await self._kernel.handle_error(
                                    exc, source="infinite_loop"
                                )
                            except Exception:
                                pass
                if not self._wait_before:
                    await asyncio.sleep(self.interval)
        finally:
            self.status = False

    def __repr__(self) -> str:
        return (
            f"<InfiniteLoop func={self.func.__name__!r} "
            f"interval={self.interval} running={self.status}>"
        )


def _watcher_passes_filters(event: Event, tags: dict[str, Any]) -> bool:
    """Return True if *event* satisfies all tag filters."""
    msg = getattr(event, "message", event)

    # outgoing / incoming
    if tags.get("out") and not getattr(msg, "out", False):
        return False
    if tags.get("incoming") and getattr(msg, "out", False):
        return False

    # chat type
    chat = getattr(event, "chat", None)
    is_pm = (
        bool(chat)
        and not getattr(chat, "megagroup", False)
        and not getattr(chat, "broadcast", False)
        and not getattr(chat, "gigagroup", False)
    )
    is_group = getattr(chat, "megagroup", False) or getattr(chat, "gigagroup", False)
    is_channel = getattr(chat, "broadcast", False)

    if tags.get("only_pm") and not is_pm:
        return False
    if tags.get("no_pm") and is_pm:
        return False
    if tags.get("only_groups") and not is_group:
        return False
    if tags.get("no_groups") and is_group:
        return False
    if tags.get("only_channels") and not is_channel:
        return False
    if tags.get("no_channels") and is_channel:
        return False

    # media
    media = getattr(msg, "media", None)
    photo = media and hasattr(media, "photo")
    video = media and hasattr(media, "video")
    doc = media and hasattr(media, "document")
    audio = doc and getattr(
        getattr(media, "document", None), "mime_type", ""
    ).startswith("audio")
    sticker = doc and any(
        type(a).__name__ == "DocumentAttributeSticker"
        for a in getattr(getattr(media, "document", None), "attributes", [])
    )

    if tags.get("only_media") and not media:
        return False
    if tags.get("no_media") and media:
        return False
    if tags.get("only_photos") and not photo:
        return False
    if tags.get("no_photos") and photo:
        return False
    if tags.get("only_videos") and not video:
        return False
    if tags.get("no_videos") and video:
        return False
    if tags.get("only_audios") and not audio:
        return False
    if tags.get("no_audios") and audio:
        return False
    if tags.get("only_docs") and not doc:
        return False
    if tags.get("no_docs") and doc:
        return False
    if tags.get("only_stickers") and not sticker:
        return False
    if tags.get("no_stickers") and sticker:
        return False

    # forwards / replies
    fwd = getattr(msg, "fwd_from", None)
    reply = getattr(msg, "reply_to", None)
    if tags.get("only_forwards") and not fwd:
        return False
    if tags.get("no_forwards") and fwd:
        return False
    if tags.get("only_reply") and not reply:
        return False
    if tags.get("no_reply") and reply:
        return False

    # text filters
    text = getattr(msg, "text", "") or ""
    if "regex" in tags and not re.search(tags["regex"], text):
        return False
    if "startswith" in tags and not text.startswith(tags["startswith"]):
        return False
    if "endswith" in tags and not text.endswith(tags["endswith"]):
        return False
    if "contains" in tags and tags["contains"] not in text:
        return False

    # sender / chat id filters
    if "from_id" in tags and getattr(event, "sender_id", None) != tags["from_id"]:
        return False
    if "chat_id" in tags and getattr(event, "chat_id", None) != tags["chat_id"]:
        return False

    return True


def _registration_module() -> ModuleType | None:
    """Resolve the registering module without reading source for every stack frame."""
    frame = sys._getframe(2)
    # A bare @register.method passes through the decorator factory as well.
    if frame.f_globals is globals() and frame.f_back is not None:
        frame = frame.f_back
    module = sys.modules.get(frame.f_globals.get("__name__"))
    if module is not None and vars(module) is frame.f_globals:
        return module
    return inspect.getmodule(frame)


class Register:
    """Central command / watcher / inline / callback / loop registration.

    System and user modules register their behaviour through the single
    ``kernel.register`` object so the kernel can track ownership, enforce
    conflict rules, and clean up on module unload.
    """

    # Soft cap - modules with more loops get a warning; loop still works.
    MAX_LOOPS_PER_MODULE = 5

    def __init__(self, kernel: Kernel) -> None:
        self.kernel = kernel
        self._methods: dict[str, Callable] = {}
        self._method_modules: dict[str, Any] = {}
        self._all_watchers: list[tuple] = []
        self._all_event_handlers: list[tuple] = []

    def _should_deliver(
        self,
        event: Event,
        module_name: str | None,
        action: str,
    ) -> bool:
        checker = getattr(self.kernel, "should_deliver_module_event", None)
        if not callable(checker):
            return True
        return bool(checker(event, module=module_name, action=action))

    def _get_disabled_watchers(self) -> set:
        disabled = getattr(self.kernel, "_disabled_watchers", None)
        if not isinstance(disabled, set):
            disabled = set()
            self.kernel._disabled_watchers = disabled
        return disabled

    @staticmethod
    def _watcher_key(module_name: str, watcher_name: str) -> tuple[str, str]:
        return (module_name, watcher_name)

    @staticmethod
    def _get_or_create_register(module: Any) -> Any:
        if not hasattr(module, "register"):
            module.register = type("RegisterObject", (), {})()
        return module.register

    @staticmethod
    def _ensure_list(reg: Any, attr: str) -> list:
        if not hasattr(reg, attr):
            setattr(reg, attr, [])
        return getattr(reg, attr)

    def method(self, func: Callable | None = None) -> Callable:
        """
        Register a setup function on the module's register object.

        Called during module loading with the kernel as argument.
        The function name is arbitrary.

        Example:
            >>> @kernel.register.method
            >>> async def setup(kernel):
            >>>     kernel.logger.info("module ready")
        """

        def decorator(f: Callable) -> Callable:
            module = _registration_module()
            if module:
                reg = self._get_or_create_register(module)
                setattr(reg, f.__name__, f)
                self._methods[f.__name__] = f
                self._method_modules[f.__name__] = module
            return f

        if func is None:
            return decorator
        return decorator(func)

    def event(
        self,
        event_type: str,
        *args: Any,
        bot_client: bool = False,
        module: Any = None,
        **kwargs: Any,
    ) -> Callable:
        """
        Register a Telegram event handler tracked by the kernel.

        Handlers are stored in ``module.register.__event_handlers__`` and
        removed automatically when the module is unloaded - no zombie
        handlers left behind after ``um`` or ``reload``.

        Args:
            event_type: ``newmessage`` | ``messageedited`` | ``messagedeleted``
                        | ``messageread`` | ``userupdate`` | ``chataction``
                        | ``joinrequest`` | ``album`` | ``inlinequery``
                        | ``callbackquery`` | ``raw`` (and short aliases like
                        ``message``, ``edited``, ``read``, ``action``,
                        ``request``, ``callback`` …).
            bot_client: If True, register on bot_client instead of client.
            module: Target module for registration (auto-detected).
            *args / **kwargs: Forwarded to the Telethon event constructor.

        Example:
            >>> @kernel.register.event("newmessage", pattern=r"hello")
            >>> async def hello(event):
            >>>     await event.reply("Hi!")

            >>> @kernel.register.event("messageread", inbox=True)
            >>> async def on_read(event):
            >>>     pass

            >>> @kernel.register.event("chataction", incoming=True)
            >>> async def on_join(event):
            >>>     pass

            >>> @kernel.register.event("newmessage", bot_client=True, pattern=r"/start")
            >>> async def start(event):
            >>>     await event.reply("Hello from bot!")
        """
        EVENT_TYPE_MAP: dict[str, Any] = {
            "newmessage": events.NewMessage,
            "message": events.NewMessage,
            "messageedited": events.MessageEdited,
            "edited": events.MessageEdited,
            "messagedeleted": events.MessageDeleted,
            "deleted": events.MessageDeleted,
            "messageread": events.MessageRead,
            "read": events.MessageRead,
            "userupdate": events.UserUpdate,
            "user": events.UserUpdate,
            "chataction": events.ChatAction,
            "action": events.ChatAction,
            "joinrequest": events.JoinRequest,
            "request": events.JoinRequest,
            "album": events.Album,
            "inlinequery": events.InlineQuery,
            "inline": events.InlineQuery,
            "callbackquery": events.CallbackQuery,
            "callback": events.CallbackQuery,
            "raw": events.Raw,
            "custom": events.Raw,
        }

        _passed_module = module
        if _passed_module is None:
            _passed_module = _registration_module()
        _mod_name = (
            getattr(_passed_module, "__name__", "unknown")
            if _passed_module
            else "unknown"
        )

        _key = event_type.lower()

        _BOT_ONLY_EVENTS = {"inlinequery", "inline", "callbackquery", "callback"}
        if _key in _BOT_ONLY_EVENTS and not bot_client:
            self.kernel.logger.warning(
                f"[{_mod_name}] register.event('{event_type}') called without "
                "bot_client=True - InlineQuery / CallbackQuery events are delivered "
                "only to bot accounts, not to userbots. "
                "The handler will be registered on the userbot client but will "
                "likely never fire. Add bot_client=True to fix this."
            )

        if _key in _BOT_ONLY_EVENTS:
            _has_filter = "pattern" in kwargs or "data" in kwargs
            if not _has_filter:
                raise ValueError(
                    f"[{_mod_name}] Refusing to register '{event_type}' event "
                    "handler without a pattern/data filter - it would fire on "
                    "EVERY incoming update. "
                    "Add pattern=r'...' (or data=... for callbackquery)."
                )

        def decorator(handler: Callable) -> Callable:
            key = event_type.lower()
            if key not in EVENT_TYPE_MAP:
                raise ValueError(
                    f"Unknown event type: '{event_type}'. "
                    f"Valid: {', '.join(EVENT_TYPE_MAP)}"
                )
            event_obj = EVENT_TYPE_MAP[key](*args, **kwargs)
            handler_name = getattr(handler, "__name__", repr(handler))

            if (
                bot_client
                and hasattr(self.kernel, "bot_client")
                and self.kernel.bot_client is not None
            ):
                tg_client = self.kernel.bot_client
            else:
                tg_client = self.kernel.client

            # Check for duplicate event handler before binding to Telethon, otherwise
            # the skipped duplicate still leaves a live client handler behind.
            for existing in self._all_event_handlers:
                existing_meta = existing[3] if len(existing) > 3 else {}
                existing_event = existing[1] if len(existing) > 1 else None
                if (
                    existing_meta.get("module") == _mod_name
                    and existing_meta.get("handler") == handler_name
                    and type(existing_event) is type(event_obj)
                ):
                    self.kernel.logger.debug(
                        "[register.event] skip duplicate event_type=%r handler=%r",
                        event_type,
                        handler_name,
                    )
                    return handler

            async def _security_wrapper(event: Event) -> None:
                if not self._should_deliver(event, _mod_name, f"event:{key}"):
                    self.kernel.logger.debug(
                        "[register.event] skipped-security module=%r handler=%r",
                        _mod_name,
                        handler_name,
                    )
                    return

                result = handler(event)
                if inspect.isawaitable(result):
                    await result

            _security_wrapper.__name__ = f"event:{_mod_name}:{handler_name}"
            _security_wrapper.__module__ = _mod_name
            _security_wrapper.__event_original__ = handler
            _security_wrapper.__event_module__ = _mod_name
            _security_wrapper.__event_name__ = handler_name

            tg_client.add_event_handler(_security_wrapper, event_obj)

            if _passed_module:
                reg = self._get_or_create_register(_passed_module)
                event_handlers = self._ensure_list(reg, "__event_handlers__")
                # Keep per-module bindings for unload/reload/debug utilities.
                event_handlers.append((_security_wrapper, event_obj, tg_client))
                self._all_event_handlers.append(
                    (
                        _security_wrapper,
                        event_obj,
                        tg_client,
                        {
                            "module": _mod_name,
                            "handler": handler_name,
                            "event_type": type(event_obj).__name__,
                        },
                    )
                )

            return handler

        return decorator

    def _update_module_commands_index(self, cmd: str, owner: str | None) -> None:
        """Update the reverse module→commands index when a command is registered."""
        index = getattr(self.kernel, "_module_commands_index", None)
        if index is None:
            index = {}
            self.kernel._module_commands_index = index
        if owner is None:
            return
        if cmd not in index.get(owner, []):
            index.setdefault(owner, []).append(cmd)

    def _remove_from_module_commands_index(self, cmd: str) -> None:
        """Remove *cmd* from the reverse module→commands index."""
        index = getattr(self.kernel, "_module_commands_index", None)
        if index is None:
            return
        for owner, cmds in list(index.items()):
            if cmd in cmds:
                cmds.remove(cmd)
                if not cmds:
                    del index[owner]
                return

    def command(self, pattern: str, **kwargs: Any) -> Callable:
        """
        Register a userbot command triggered by the custom prefix.

        Args:
            pattern: Command name. Regex anchors and the prefix are
                     stripped automatically.
            alias:   str or list[str] - alternative trigger names.
            more:    Arbitrary metadata stored in kernel.command_metadata.

        Example:
            >>> @kernel.register.command("ping", alias=["p"])
            >>> async def ping(event):
            >>>     await event.edit("Pong!")
        """

        def decorator(func: Callable) -> Callable:
            import re

            escaped_prefix = re.escape(self.kernel.custom_prefix)
            cmd = re.sub(rf"^(\^|\\)?{escaped_prefix}", "", pattern)
            if cmd.endswith("$"):
                cmd = cmd[:-1]

            self.kernel.logger.debug(
                "[register.command] pattern=%r normalized=%r module=%r aliases=%r",
                pattern,
                cmd,
                self.kernel.current_loading_module,
                kwargs.get("alias"),
            )

            if self.kernel.current_loading_module is None:
                raise ValueError(
                    "No current module set for command registration. "
                    "Commands must be registered from within a module."
                )

            if cmd in self.kernel.command_handlers:
                owner = self.kernel.command_owners.get(cmd)
                kind = "system" if owner in self.kernel.system_modules else "user"
                raise CommandConflictError(
                    f"Command '{cmd}' already registered by '{owner}'",
                    conflict_type=kind,
                    command=cmd,
                )

            self.kernel.command_handlers[cmd] = func
            self.kernel.command_owners[cmd] = self.kernel.current_loading_module
            self._update_module_commands_index(cmd, self.kernel.current_loading_module)
            self.kernel.logger.debug(
                "[register.command] registered cmd=%r owner=%r handler=%r total=%d",
                cmd,
                self.kernel.current_loading_module,
                getattr(func, "__name__", repr(func)),
                len(self.kernel.command_handlers),
            )

            alias = kwargs.get("alias")
            if alias:
                if isinstance(alias, str):
                    if alias in self.kernel.command_handlers:
                        raise CommandConflictError(
                            f"Alias '{alias}' already registered as command",
                            conflict_type="alias",
                            command=alias,
                        )
                    self.kernel.aliases[alias] = cmd
                    self.kernel.logger.debug(
                        "[register.command] alias=%r -> %r owner=%r total_aliases=%d",
                        alias,
                        cmd,
                        self.kernel.current_loading_module,
                        len(self.kernel.aliases),
                    )
                elif isinstance(alias, list):
                    for a in alias:
                        if a in self.kernel.command_handlers:
                            raise CommandConflictError(
                                f"Alias '{a}' already registered as command",
                                conflict_type="alias",
                                command=a,
                            )
                        self.kernel.aliases[a] = cmd
                        self.kernel.logger.debug(
                            "[register.command] alias=%r -> %r owner=%r total_aliases=%d",
                            a,
                            cmd,
                            self.kernel.current_loading_module,
                            len(self.kernel.aliases),
                        )

            more = kwargs.get("more")
            if more:
                if not hasattr(self.kernel, "command_metadata"):
                    self.kernel.command_metadata = {}
                self.kernel.command_metadata[cmd] = more

            docs = _collect_command_docs(kwargs)
            if not docs:
                raw_doc = (getattr(func, "__doc__", None) or "").strip()
                if raw_doc:
                    first_line = raw_doc.splitlines()[0].strip()
                    if first_line:
                        # Fallback: same doc for RU/EN when localized docs are absent.
                        docs = {"ru": first_line, "en": first_line}
            if docs:
                if not hasattr(self.kernel, "command_docs"):
                    self.kernel.command_docs = {}
                self.kernel.command_docs[cmd] = docs

            return func

        return decorator

    def bot_command(self, pattern: str, **kwargs: Any) -> Callable:
        """
        Register a Telegram native /command (requires inline bot client).

        Example:
            >>> @kernel.register.bot_command("start")
            >>> async def start(event):
            >>>     await event.respond("Hello!")
        """

        def decorator(func: Callable) -> Callable:
            cmd_pattern = ("/" + pattern) if not pattern.startswith("/") else pattern
            cmd = (
                cmd_pattern.lstrip("/").split()[0]
                if " " in cmd_pattern
                else cmd_pattern.lstrip("/")
            )

            if self.kernel.current_loading_module is None:
                raise ValueError("No current module set for bot command registration.")

            if cmd in self.kernel.bot_command_handlers:
                raise CommandConflictError(
                    f"Bot command '/{cmd}' already registered by "
                    f"'{self.kernel.bot_command_owners.get(cmd)}'",
                    conflict_type="bot",
                    command=cmd,
                )

            self.kernel.bot_command_handlers[cmd] = (pattern, func)
            self.kernel.bot_command_owners[cmd] = self.kernel.current_loading_module

            docs = _collect_command_docs(kwargs)
            if docs:
                if not hasattr(self.kernel, "bot_command_docs"):
                    self.kernel.bot_command_docs = {}
                self.kernel.bot_command_docs[cmd] = docs

            return func

        return decorator

    def _guest_store(self) -> tuple[dict, dict, dict, dict]:
        """Return ``(guest_handler, guest_handler_owners, guest_handler_docs,
        guest_handler_aliases)``.

        The dicts live on the kernel and are created lazily, so kernels that
        predate guest mode keep working.  ``guest_handler_aliases`` maps an
        alias to its primary guest command.
        """
        k = self.kernel
        for attr in (
            "guest_handler",
            "guest_handler_owners",
            "guest_handler_docs",
            "guest_handler_aliases",
        ):
            if not isinstance(getattr(k, attr, None), dict):
                setattr(k, attr, {})
        return (
            k.guest_handler,
            k.guest_handler_owners,
            k.guest_handler_docs,
            k.guest_handler_aliases,
        )

    def guest_command(self, pattern: str, **kwargs: Any) -> Callable:
        """
        Register a guest-mode command (``@bot_username <cmd> args``).

        Works like :meth:`command`, but the handler is stored in
        ``kernel.guest_handler``.  The dispatcher catches a guest query,
        removes the bot ``@username`` from the arguments, takes the first
        argument as the command name and calls its handler.

        Args:
            pattern: Command name. Regex anchors and the prefix are
                     stripped automatically.
            alias:   str or list[str] - alternative trigger names.
            doc_*:   Command docs, same as for :meth:`command`.

        Example:
            >>> @kernel.register.guest_command("hello", alias=["hi"])
            >>> async def hello(event):
            >>>     await event.reply("Hello!")
        """

        def decorator(func: Callable) -> Callable:
            import re

            handlers, owners, docs_store, alias_map = self._guest_store()

            escaped_prefix = re.escape(self.kernel.custom_prefix)
            cmd = re.sub(rf"^(\^|\\)?{escaped_prefix}", "", pattern)
            if cmd.endswith("$"):
                cmd = cmd[:-1]
            cmd = cmd.strip()

            owner = self.kernel.current_loading_module
            if owner is None:
                raise ValueError(
                    "No current module set for guest command registration. "
                    "Guest commands must be registered from within a module."
                )
            if not cmd:
                raise ValueError("Guest command name must not be empty")

            self.kernel.logger.debug(
                "[register.guest_command] pattern=%r normalized=%r module=%r aliases=%r",
                pattern,
                cmd,
                owner,
                kwargs.get("alias"),
            )

            alias = kwargs.get("alias")
            if not alias:
                aliases: list[str] = []
            elif isinstance(alias, str):
                aliases = [alias]
            else:
                aliases = list(alias)

            for name in (cmd, *aliases):
                if name in handlers:
                    prev = owners.get(name)
                    kind = "system" if prev in self.kernel.system_modules else "user"
                    raise CommandConflictError(
                        f"Guest command '{name}' already registered by '{prev}'",
                        conflict_type=kind if name == cmd else "alias",
                        command=name,
                    )

            handlers[cmd] = func
            owners[cmd] = owner
            alias_map.pop(cmd, None)
            for name in aliases:
                handlers[name] = func
                owners[name] = owner
                alias_map[name] = cmd

            docs = _collect_command_docs(kwargs)
            if not docs:
                raw_doc = (getattr(func, "__doc__", None) or "").strip()
                if raw_doc:
                    first_line = raw_doc.splitlines()[0].strip()
                    if first_line:
                        docs = {"ru": first_line, "en": first_line}
            if docs:
                docs_store[cmd] = docs

            self.kernel.logger.debug(
                "[register.guest_command] registered cmd=%r owner=%r total=%d",
                cmd,
                owner,
                len(handlers),
            )
            return func

        return decorator

    def watcher(
        self,
        func: Callable | None = None,
        bot_client: bool = False,
        module: Any = None,
        **tags: Any,
    ) -> Callable:
        """
        Register a passive message watcher.

        Watchers are called for every new message (in/out) and cleaned up
        automatically on module unload. Filter events declaratively with
        tag kwargs - no ``if`` boilerplate inside the handler.

        Args:
            bot_client: If True, register on bot_client instead of client.
            module: Target module for registration (auto-detected via
                inspect.getmodule, but can be overridden for class-style).

        Available tags:
            out, incoming
            only_pm, no_pm
            only_groups, no_groups
            only_channels, no_channels
            only_media, no_media
            only_photos, no_photos
            only_videos, no_videos
            only_audios, no_audios
            only_docs, no_docs
            only_stickers, no_stickers
            only_forwards, no_forwards
            only_reply, no_reply
            regex="pattern"
            startswith="text", endswith="text", contains="text"
            from_id=<int>, chat_id=<int>

        Example:
            >>> @kernel.register.watcher(only_pm=True, no_media=True)
            >>> async def pm_watcher(event):
            >>>     await event.reply("Got it!")

            >>> # Register on bot_client:
            >>> @kernel.register.watcher(bot_client=True, incoming=True)
            >>> async def bot_watcher(event):
            >>>     ...

            >>> # No filters - fires on every message:
            >>> @kernel.register.watcher
            >>> async def all_messages(event):
            >>>     ...
        """
        _use_bot_client = bot_client
        _passed_module = module

        def decorator(f: Callable) -> Callable:
            nonlocal _passed_module
            _tags = dict(tags)
            if _passed_module is None:
                _passed_module = _registration_module()
            module_name = getattr(
                _passed_module,
                "__name__",
                self.kernel.current_loading_module or "unknown",
            )
            watcher_name = f.__name__
            watcher_key = self._watcher_key(module_name, watcher_name)
            self.kernel.logger.debug(
                "[register.watcher] module=%r watcher=%r bot_client=%s tags=%r",
                module_name,
                watcher_name,
                _use_bot_client,
                _tags,
            )

            bound_instance = getattr(f, "__bound_instance__", None)
            raw_func = getattr(f, "__original__", f)

            async def _wrapper(event: Event) -> None:
                event_text = getattr(getattr(event, "message", event), "text", None)
                self.kernel.logger.debug(
                    "[watcher] enter module=%r watcher=%r chat_id=%r sender_id=%r text=%r",
                    module_name,
                    watcher_name,
                    getattr(event, "chat_id", None),
                    getattr(event, "sender_id", None),
                    event_text,
                )
                if watcher_key in self._get_disabled_watchers():
                    self.kernel.logger.debug(
                        "[watcher] skipped-disabled module=%r watcher=%r",
                        module_name,
                        watcher_name,
                    )
                    return
                if not self._should_deliver(event, module_name, "watcher"):
                    self.kernel.logger.debug(
                        "[watcher] skipped-security module=%r watcher=%r",
                        module_name,
                        watcher_name,
                    )
                    return
                if not _watcher_passes_filters(event, _tags):
                    self.kernel.logger.debug(
                        "[watcher] skipped-filters module=%r watcher=%r tags=%r",
                        module_name,
                        watcher_name,
                        _tags,
                    )
                    return
                try:
                    self.kernel.logger.debug(
                        "[watcher] dispatch module=%r watcher=%r",
                        module_name,
                        watcher_name,
                    )
                    _proxy_event = wrap_event_for_module(
                        event, module_name, self.kernel
                    )
                    if bound_instance is not None:
                        await raw_func(bound_instance, _proxy_event)
                    else:
                        await f(_proxy_event)
                    self.kernel.logger.debug(
                        "[watcher] done module=%r watcher=%r",
                        module_name,
                        watcher_name,
                    )
                except Exception as exc:
                    self.kernel.logger.error(f"Watcher '{watcher_name}' raised: {exc}")
                    if hasattr(self.kernel, "handle_error"):
                        await self.kernel.handle_error(
                            exc, message="Module watcher error"
                        )

            _wrapper.__name__ = f"watcher:{module_name}:{watcher_name}"
            _wrapper.__module__ = module_name
            _wrapper.__watcher_original__ = f
            _wrapper.__watcher_module__ = module_name
            _wrapper.__watcher_name__ = watcher_name
            _wrapper.__watcher_key__ = watcher_key

            event_obj = events.NewMessage()

            if (
                _use_bot_client
                and hasattr(self.kernel, "bot_client")
                and self.kernel.bot_client is not None
            ):
                tg_client = self.kernel.bot_client
            else:
                tg_client = self.kernel.client

            # Check for duplicate watcher registration
            for existing in self._all_watchers:
                existing_meta = existing[3] if len(existing) > 3 else {}
                existing_key = self._watcher_key(
                    existing_meta.get("module", ""),
                    existing_meta.get("method", ""),
                )
                if existing_key == watcher_key:
                    self.kernel.logger.debug(
                        "[register.watcher] skip duplicate module=%r watcher=%r",
                        module_name,
                        watcher_name,
                    )
                    return f

            tg_client.add_event_handler(_wrapper, event_obj)
            self.kernel.logger.debug(
                "[register.watcher] bound module=%r watcher=%r client=%r event=%r",
                module_name,
                watcher_name,
                type(tg_client).__name__,
                type(event_obj).__name__,
            )

            self._all_watchers.append(
                (
                    _wrapper,
                    event_obj,
                    tg_client,
                    {
                        "module": module_name,
                        "method": watcher_name,
                        "tags": dict(_tags),
                        "bot_client": _use_bot_client,
                    },
                )
            )
            if _passed_module is not None:
                reg = self._get_or_create_register(_passed_module)
                watchers = self._ensure_list(reg, "__watchers__")
                # Keep per-module bindings for unload/reload/debug utilities.
                watchers.append((_wrapper, event_obj, tg_client))
            target_module = None
            if _passed_module is not None:
                target_module = _passed_module
            else:
                for mod in {
                    **self.kernel.loaded_modules,
                    **self.kernel.system_modules,
                }.values():
                    reg = getattr(mod, "register", None)
                    # Only use existing Register if it's THE central one (self)
                    # Don't use empty RegisterObject or other instances
                    if reg is self:
                        target_module = mod
                        break
            # Only assign if target has no register OR we found central one
            if target_module is not None and not hasattr(target_module, "register"):
                target_module.register = self

            return f

        if func is not None and callable(func):
            return decorator(func)
        return decorator

    def loop(
        self,
        interval: int = 60,
        autostart: bool = True,
        wait_before: bool = False,
        module: Any = None,
    ) -> Callable:
        """
        Declare a managed background loop on the module.

        The loop is started automatically after the module loads (when
        ``autostart=True``) and stopped on unload - no ``on_load`` /
        ``uninstall`` boilerplate needed.

        The decorated function receives the kernel as its only argument (or
        the class instance for class-style modules via ``@loop`` decorator).

        Args:
            interval:    Seconds between iterations.
            autostart:   Start the loop right after the module loads.
            wait_before: Sleep *before* the first iteration instead of after.
            module:      Target module for registration (auto-detected via
                inspect.getmodule, but can be overridden for class-style).

        Returns:
            InfiniteLoop - can be used for manual ``start()`` / ``stop()``.

        Example:
            >>> @kernel.register.loop(interval=300)
            >>> async def heartbeat(kernel):
            >>>     await kernel.client.send_message("me", "alive")

            >>> # Manual start/stop:
            >>> @kernel.register.loop(interval=60, autostart=False)
            >>> async def checker(kernel):
            >>>     ...
            >>>
            >>> @kernel.register.command("startcheck")
            >>> async def start_cmd(event):
            >>>     checker.start()
            >>>
            >>> @kernel.register.command("stopcheck")
            >>> async def stop_cmd(event):
            >>>     checker.stop()
        """

        def decorator(f: Callable) -> InfiniteLoop:
            nonlocal module
            bound_instance = getattr(f, "__bound_instance__", None)
            raw_func = getattr(f, "__original__", f)

            async def loop_caller(kernel: Any) -> None:
                if bound_instance is not None:
                    return await raw_func(bound_instance)
                return await raw_func(kernel)

            il = InfiniteLoop(loop_caller, interval, autostart, wait_before)

            if module is None:
                module = _registration_module()

            if module:
                reg = self._get_or_create_register(module)
                loops: list[InfiniteLoop] = self._ensure_list(reg, "__loops__")
                if len(loops) >= self.MAX_LOOPS_PER_MODULE:
                    self.kernel.logger.warning(
                        "[register.loop] max loops (%d) reached for module, "
                        "skipping %r",
                        self.MAX_LOOPS_PER_MODULE,
                        getattr(raw_func, "__name__", repr(raw_func)),
                    )
                    return il
                # Check for duplicate loop by checking function identity
                for existing_loop in loops:
                    if getattr(existing_loop, "func", None) is loop_caller:
                        self.kernel.logger.debug(
                            "[register.loop] skip duplicate interval=%r func=%r",
                            interval,
                            getattr(loop_caller, "__name__", repr(loop_caller)),
                        )
                        return il
                loops.append(il)

            return il

        return decorator

    def on_load(self, func: Callable | None = None) -> Callable:
        """
        Register a callback invoked after the module is fully loaded.

        Called on initial startup and on every ``reload``.
        Receives the kernel as its only argument. Supports async.

        Example:
            >>> @kernel.register.on_load()
            >>> async def setup(kernel):
            >>>     await some_service.connect()
        """

        def decorator(f: Callable) -> Callable:
            module = _registration_module()
            if module:
                reg = self._get_or_create_register(module)
                reg.__on_load__ = f
            return f

        if func is None:
            return decorator
        return decorator(func)

    def on_install(self, func: Callable | None = None) -> Callable:
        """
        Register a callback invoked **only the first time** the module is installed.

        Unlike ``on_load``, this is NOT called on ``reload`` - only when the
        module is freshly installed via ``dlm`` / ``loadera``. The kernel stores
        a persistent flag in the module config so subsequent loads skip it.

        Use it for welcome messages, first-run DB migrations, etc.

        Example:
            >>> @kernel.register.on_install()
            >>> async def first_time(kernel):
            >>>     await kernel.client.send_message("me", "Module installed!")
        """

        def decorator(f: Callable) -> Callable:
            module = _registration_module()
            if module:
                reg = self._get_or_create_register(module)
                reg.__on_install__ = f
            return f

        if func is None:
            return decorator
        return decorator(func)

    def uninstall(self, func: Callable | None = None) -> Callable:
        """
        Register a cleanup callback invoked when the module is unloaded.

        Triggered by ``um``, ``reload``, or any loader operation that calls
        ``unregister_module_commands``. Use to close connections, cancel
        external tasks, free resources.

        Example:
            >>> @kernel.register.uninstall()
            >>> async def on_unload(kernel):
            >>>     await some_client.close()
        """

        def decorator(f: Callable) -> Callable:
            module = _registration_module()
            if module:
                reg = self._get_or_create_register(module)
                reg.__uninstall__ = f
            return f

        if func is None:
            return decorator
        return decorator(func)

    def get_registered_methods(self) -> dict[str, Callable]:
        """Return a copy of all functions registered via @method."""
        return self._methods.copy()

    def get_commands(self) -> dict[str, Callable]:
        return self.kernel.command_handlers.copy()

    def get_command(self, command: str) -> dict[str, Any]:
        result = {
            "handler": self.kernel.command_handlers.get(command),
            "owner": self.kernel.command_owners.get(command),
            "docs": getattr(self.kernel, "command_docs", {}).get(command, {}),
        }
        return result

    def get_bot_commands(self) -> dict[str, tuple[str, Callable]]:
        """
        Get all registered Telegram bot commands.

        Returns:
            Dict mapping command names to (pattern, handler) tuples.
        """
        return self.kernel.bot_command_handlers.copy()

    def _watcher_info_from_entry(
        self, entry: tuple, module_name: str, disabled: set
    ) -> dict[str, Any]:
        wrapper, event_obj = entry[0], entry[1]
        client = entry[2] if len(entry) > 2 else self.kernel.client
        meta = entry[3] if len(entry) > 3 and isinstance(entry[3], dict) else {}
        watcher_module = meta.get(
            "module",
            getattr(wrapper, "__watcher_module__", module_name),
        )
        watcher_name = meta.get(
            "method",
            getattr(
                wrapper,
                "__watcher_name__",
                getattr(wrapper, "__name__", "unknown"),
            ),
        )
        watcher_key = self._watcher_key(watcher_module, watcher_name)
        return {
            "module": watcher_module,
            "method": watcher_name,
            "enabled": watcher_key not in disabled,
            "tags": dict(meta.get("tags", {})),
            "bot_client": bool(meta.get("bot_client", False)),
            "wrapper": wrapper,
            "event": event_obj,
            "client": client,
        }

    def get_watchers(self) -> list[dict[str, Any]]:
        """
        Get all registered watchers from all modules.

        Returns:
            List of watcher metadata dictionaries.
        """
        watchers = []
        disabled = self._get_disabled_watchers()
        for module_name, module in {
            **self.kernel.loaded_modules,
            **self.kernel.system_modules,
        }.items():
            reg = getattr(module, "register", None)
            if reg is self:
                if hasattr(self, "_all_watchers"):
                    for entry in self._all_watchers:
                        watchers.append(
                            self._watcher_info_from_entry(entry, module_name, disabled)
                        )
            elif reg and hasattr(reg, "_all_watchers"):
                for entry in reg._all_watchers:
                    watchers.append(
                        self._watcher_info_from_entry(entry, module_name, disabled)
                    )
            elif reg and hasattr(reg, "__watchers__"):
                for entry in reg.__watchers__:
                    wrapper, event_obj = entry[0], entry[1]
                    client = entry[2] if len(entry) > 2 else self.kernel.client
                    watcher_module = getattr(wrapper, "__watcher_module__", module_name)
                    watcher_name = getattr(
                        wrapper,
                        "__watcher_name__",
                        getattr(wrapper, "__name__", "unknown"),
                    )
                    watcher_key = self._watcher_key(watcher_module, watcher_name)
                    watchers.append(
                        {
                            "module": watcher_module,
                            "method": watcher_name,
                            "enabled": watcher_key not in disabled,
                            "tags": {},
                            "bot_client": bool(
                                client is getattr(self.kernel, "bot_client", None)
                            ),
                            "wrapper": wrapper,
                            "event": event_obj,
                            "client": client,
                        }
                    )
        return watchers

    def disable_watcher(self, module_name: str, watcher_name: str) -> bool:
        for watcher in self.get_watchers():
            if watcher["module"] == module_name and watcher["method"] == watcher_name:
                self._get_disabled_watchers().add(
                    self._watcher_key(module_name, watcher_name)
                )
                self.kernel.logger.debug(
                    "[watcher.toggle] disabled module=%r watcher=%r",
                    module_name,
                    watcher_name,
                )
                return True
        return False

    def enable_watcher(self, module_name: str, watcher_name: str) -> bool:
        key = self._watcher_key(module_name, watcher_name)
        if key in self._get_disabled_watchers():
            self._get_disabled_watchers().discard(key)
            self.kernel.logger.debug(
                "[watcher.toggle] enabled module=%r watcher=%r",
                module_name,
                watcher_name,
            )
            return True

        for watcher in self.get_watchers():
            if watcher["module"] == module_name and watcher["method"] == watcher_name:
                self.kernel.logger.debug(
                    "[watcher.toggle] already-enabled module=%r watcher=%r",
                    module_name,
                    watcher_name,
                )
                return True
        return False

    def get_events(self) -> list[tuple[Callable, Any, Any]]:
        """
        Get all registered event handlers from all modules.

        Returns:
            List of (handler, event_obj, client) tuples.
        """
        events = []
        for _module_name, module in {
            **self.kernel.loaded_modules,
            **self.kernel.system_modules,
        }.items():
            reg = getattr(module, "register", None)
            if reg and hasattr(reg, "__event_handlers__"):
                events.extend(reg.__event_handlers__)
        return events

    def get_loops(self) -> list[InfiniteLoop]:
        """
        Get all registered InfiniteLoop objects from all modules.

        Returns:
            List of InfiniteLoop instances.
        """
        loops = []
        for _module_name, module in {
            **self.kernel.loaded_modules,
            **self.kernel.system_modules,
        }.items():
            reg = getattr(module, "register", None)
            if reg and hasattr(reg, "__loops__"):
                loops.extend(reg.__loops__)
        return loops

    def unregister_command(self, cmd: str) -> bool:
        """
        Unregister a userbot command by name.

        Args:
            cmd: Command name to unregister.

        Returns:
            True if command was removed, False if not found.
        """
        if cmd in self.kernel.command_handlers:
            del self.kernel.command_handlers[cmd]
            self.kernel.command_owners.pop(cmd, None)
            self.kernel.command_metadata.pop(cmd, None)
            self._remove_from_module_commands_index(cmd)

            for alias, target in list(self.kernel.aliases.items()):
                if target == cmd:
                    del self.kernel.aliases[alias]
            return True
        return False

    def unregister_bot_command(self, cmd: str) -> bool:
        """
        Unregister a Telegram bot command by name.

        Args:
            cmd: Command name to unregister (without /).

        Returns:
            True if command was removed, False if not found.
        """
        if cmd in self.kernel.bot_command_handlers:
            del self.kernel.bot_command_handlers[cmd]
            self.kernel.bot_command_owners.pop(cmd, None)
            return True
        return False

    def get_guest_commands(self) -> dict[str, Callable]:
        """Return a copy of all registered guest-mode commands (incl. aliases)."""
        handlers, _, _, _ = self._guest_store()
        return handlers.copy()

    def unregister_guest_command(self, cmd: str) -> bool:
        """
        Unregister a guest-mode command (or alias) by name.

        Returns:
            True if the command was removed, False if not found.
        """
        handlers, owners, docs_store, alias_map = self._guest_store()
        if cmd not in handlers:
            return False
        handlers.pop(cmd, None)
        owners.pop(cmd, None)
        docs_store.pop(cmd, None)
        for alias, target in list(alias_map.items()):
            if alias == cmd or target == cmd:
                alias_map.pop(alias, None)
        return True

    def unregister_module_guest_commands(self, module_name: str) -> list[str]:
        """Remove every guest command (and alias) owned by *module_name*."""
        handlers, owners, docs_store, alias_map = self._guest_store()
        removed = [c for c, o in owners.items() if o == module_name]
        for cmd in removed:
            handlers.pop(cmd, None)
            owners.pop(cmd, None)
            docs_store.pop(cmd, None)
            for alias, target in list(alias_map.items()):
                if alias == cmd or target == cmd:
                    alias_map.pop(alias, None)
        return removed

    def get_module_guest_commands(
        self, module_name: str, lang: str | None = None
    ) -> list[tuple[str, str, list[str]]]:
        """
        Return ``(command, description, aliases)`` for a module's guest commands.

        Aliases are folded into their primary command instead of being listed
        as separate entries.  Only primary commands are returned, so a module
        with aliases is listed once.
        """
        handlers, owners, docs_store, alias_map = self._guest_store()
        wanted = str(module_name).lower()
        docs_for: list[tuple[str, str]] = []

        for cmd in handlers:
            owner = owners.get(cmd)
            owner_name = getattr(owner, "name", owner)
            if str(owner_name).lower() != wanted:
                continue
            if alias_map.get(cmd):
                continue  # alias, listed under its primary command
            docs = docs_store.get(cmd)
            if isinstance(docs, str):
                docs_for.append((cmd, docs.strip()))
            elif isinstance(docs, dict):
                docs_for.append((cmd, self._pick_guest_doc(docs, lang)))
            else:
                docs_for.append((cmd, ""))

        result: list[tuple[str, str, list[str]]] = []
        for cmd, desc in docs_for:
            aliases = sorted(a for a, target in alias_map.items() if target == cmd)
            result.append((cmd, desc, aliases))
        result.sort(key=lambda item: item[0])
        return result

    @staticmethod
    def _pick_guest_doc(docs: dict[str, str], lang: str | None) -> str:
        """Pick a localized guest-command doc, mirroring ``get_module_commands``."""
        wanted = str(lang or "en").lower()
        locales = [wanted]
        base = wanted.replace("-", "_").split("_", 1)[0]
        if base and base not in locales:
            locales.append(base)
        for fallback in ("ru", "en"):
            if fallback not in locales:
                locales.append(fallback)

        for locale in locales:
            value = docs.get(locale)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for value in docs.values():
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def get_all_aliases(self) -> dict[str, str]:
        """
        Get all registered command aliases.

        Returns:
            Dict mapping alias names to command names.
        """
        return self.kernel.aliases.copy()

    def get_command_alias(self, command: str) -> str | None:
        """
        Get the alias for a specific command.

        Args:
            command: Command name to find alias for.

        Returns:
            The alias if found, None otherwise.
        """
        for alias, cmd in self.kernel.aliases.items():
            if cmd == command:
                return alias
        return None

    def get_use_bot(self) -> dict[str, Any]:
        """
        Get information about inline bot usage.

        Returns:
            Dict with bot availability and connection status.
        """
        has_bot = (
            hasattr(self.kernel, "bot_client") and self.kernel.bot_client is not None
        )
        is_connected = False
        bot_username = None

        if has_bot:
            try:
                is_connected = self.kernel.bot_client.is_connected()
                if is_connected:
                    bot_username = self.kernel.bot_client.session.username
            except Exception:
                pass

        return {
            "available": has_bot,
            "connected": is_connected,
            "username": bot_username,
        }

    def owner(self, func: Callable | None = None, only_admin: bool = False) -> Callable:
        """
        Decorator to restrict a handler to the bot owner (admin) or trusted users.

        Args:
            only_admin: If True, only admin can use the command (ignores no_owner).
                       If False (default), trusted users with no_owner=False can also use it.

        The handler will only execute if:
        - The message is sent by the admin (ADMIN_ID), OR
        - (only_admin=False) The message has a `no_owner()` method that returns False (trusted user)

        If `no_owner()` returns True, the message is from a non-owner user and
        the handler will NOT execute.

        Example:
            >>> @kernel.register.owner()
            >>> async def owner_only_cmd(event):
            >>>     await event.reply("Hello, owner!")

            >>> @kernel.register.owner(only_admin=True)
            >>> async def admin_only_cmd(event):
            >>>     await event.reply("Admin only!")
        """

        def decorator(f: Callable) -> Callable:
            async def wrapper(event: Any) -> None:
                admin_id = getattr(self.kernel, "ADMIN_ID", None)
                sender_id = getattr(event, "sender_id", None)

                if admin_id is None or sender_id is None:
                    return

                is_admin = int(sender_id) == int(admin_id)

                if only_admin:
                    if not is_admin:
                        return
                else:
                    no_owner_method = getattr(event, "no_owner", None)
                    if no_owner_method is not None:
                        is_no_owner = no_owner_method()
                        if is_no_owner:
                            return

                    if not is_admin:
                        return

                _pe_owner = wrap_event_for_module(event, "owner", self.kernel)
                await f(_pe_owner)

            wrapper.__name__ = f"owner:{f.__name__}"
            return wrapper

        if func is not None and callable(func):
            return decorator(func)
        return decorator

    def inline_temp(
        self,
        func: Callable,
        ttl: int = 300,
        article: Callable | None = None,
        data: Any | None = None,
        allow_user: Any | None = None,
        allow_ttl: int = 100,
    ) -> str:
        """Register a temporary inline command handler.

        When a user enters @bot <uuid> <args>, the article is shown. When they
        send it, the handler is called with (event, args, data).

        Args:
            func: Async callable to handle the inline. Signature is inspected
                  to determine which args to pass: (event,), (event, args),
                  or (event, args, data).
            ttl: Time-to-live in seconds before the handler expires.
            article: Optional callable that returns an article builder.
            data: Optional arbitrary data to pass to the handler.
            allow_user: User ID, list of IDs, or "all" to restrict access.
            allow_ttl: TTL for user permission (default: 100).

        Returns:
            8-character uuid string that can be used as inline command.

        Example:
            >>> form_id = kernel.register.inline_temp(
            ...     self.handle_search,
            ...     ttl=600,
            ...     article=lambda e: e.builder.article("Search", text="..."),
            ...     data={"timeout": 30}
            ... )
            >>> # User: @bot a1b2c3d4 query
            >>> # On send: handle_search(event, "query", {"timeout": 30})
        """
        if not hasattr(self.kernel, "_inline_temp_map"):
            self.kernel._inline_temp_map = {}

        if not hasattr(self.kernel, "_inline_temp_uuids"):
            self.kernel._inline_temp_uuids = []

        temp_uuid = uuid.uuid4().hex[:8]
        now = time.time()

        module_name = self.kernel.current_loading_module

        self.kernel._inline_temp_map[temp_uuid] = {
            "handler": func,
            "article": article,
            "data": data,
            "expires_at": now + ttl if ttl else None,
            "module_name": module_name,
            "allow_user": allow_user,
            "allow_ttl": allow_ttl,
        }
        self.kernel._inline_temp_uuids.append(temp_uuid)

        self.kernel.logger.debug(
            f"[register.inline_temp] uuid={temp_uuid} ttl={ttl} module={module_name}"
        )
        return temp_uuid

    def cleanup_inline_temp(self, force: bool = False) -> int:
        """Clean up expired temporary inline handlers.

        Args:
            force: If True, remove all. If False, only expired.

        Returns:
            Number of handlers removed.
        """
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
                removed += 1

                if hasattr(self.kernel, "_inline_temp_uuids"):
                    try:
                        self.kernel._inline_temp_uuids.remove(temp_uuid)
                    except ValueError:
                        pass

        if removed:
            self.kernel.logger.debug(
                f"[register.cleanup_inline_temp] removed={removed}"
            )
        return removed

    async def invoke(
        self,
        command: str,
        args: str | None = None,
        chat_id: int | None = None,
        reply_to: int | None = None,
        *,
        prefix: str | None = None,
        original_event: Event | None = None,
    ) -> Any:
        """Execute a registered command in a specified chat.

        Sends a prefixed command message to the target chat and dispatches it
        through ``kernel.process_command()`` so aliases, middleware, and
        pipeline processing are applied as normal.

        Args:
            command:  Command name (without prefix), e.g. ``"ping"``.
            args:     Optional space-separated arguments appended to the
                      command text.
            chat_id:  Target chat ID. If ``None``, uses an arbitrary safe
                      chat (e.g. the kernel's own saved peer).
            reply_to: Optional message ID to reply to.
            prefix:   Optional override for the userbot account prefix.
            original_event:
                      Optional original event passed through to the proxy's
                      ``get_reply_message()`` fallback.

        Returns:
            The sent :class:`telethon.tl.custom.Message` instance (usable
            for manual error handling).

        Example:
            >>> await kernel.register.invoke("ping", chat_id=-1001234567890)
            >>> await kernel.register.invoke(
            ...     "eval", args="print(1+1)", chat_id=event.chat_id
            ... )
        """
        account_id = getattr(self.kernel, "ADMIN_ID", None)
        if not account_id and (chat_id is None or prefix is None):
            account_id = (await self.kernel.client.get_me()).id

        if prefix is None:
            from mcub_utils.utils.helpers import get_prefix

            prefix = get_prefix(self.kernel, sender_id=account_id)
        cmd_text = f"{prefix}{command}"
        if args:
            cmd_text = f"{cmd_text} {args}"

        if chat_id is None:
            chat_id = account_id

        sent = await self.kernel.client.send_message(
            chat_id, cmd_text, reply_to=reply_to, parse_mode=None  # не парсерим текст
        )

        proxy = _MessageEventProxy(sent, original_event=original_event)
        await self.kernel.process_command(proxy)
        return sent

    def message_proxy(
        self,
        msg: Message,
        original_event: Event | None = None,
    ) -> _MessageEventProxy:
        """Wrap a raw Telegram ``Message`` as an event-like proxy.

        The returned object quacks like a userbot event and can be fed to
        ``kernel.process_command()``.  Handy when you want to invoke a
        command handler with a message you constructed yourself.
        """
        return _MessageEventProxy(msg, original_event=original_event)


class _MessageEventProxy:
    """Wrap a raw Telegram message so it quacks like a userbot event.

    Used internally by :meth:`Register.invoke` to feed a self-sent message
    through ``kernel.process_command()``.
    """

    def __init__(self, msg, original_event=None):
        self._msg = msg
        self._original_event = original_event

    @property
    def message(self):
        return self._msg

    @property
    def is_reply(self):
        if self._msg is None:
            return False
        return bool(getattr(self._msg, "reply_to", None))

    @property
    def reply_to_msg_id(self):
        if self._msg is None:
            return None
        rt = getattr(self._msg, "reply_to", None)
        return getattr(rt, "reply_to_msg_id", None) if rt else None

    @property
    def document(self):
        if self._msg is None:
            return None
        return getattr(self._msg, "document", None)

    def __getattr__(self, name):
        if self._msg is None:
            return None
        return getattr(self._msg, name, None)

    async def edit(self, *args, **kwargs):
        return await self._msg.edit(*args, **kwargs)

    async def reply(self, *args, **kwargs):
        return await self._msg.reply(*args, **kwargs)

    async def get_reply_message(self):
        if self._original_event is not None:
            return await self._original_event.get_reply_message()
        return await self._msg.get_reply_message()

    def no_owner(self):
        return True
