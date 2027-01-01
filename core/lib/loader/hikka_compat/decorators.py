# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import asyncio
import contextlib
import inspect
import logging
import time
from functools import wraps

from .types import StopLoop, get_commands, get_inline_handlers

logger = logging.getLogger(__name__)


def get_translatable_doc(cls, marker: str) -> dict[str, str]:
    docs = {}
    for owner in reversed(cls.__mro__):
        strings = vars(owner).get("strings", {})
        value = strings.get(marker) if isinstance(strings, dict) else None
        if isinstance(value, str) and value:
            docs.setdefault("en", value)
        elif isinstance(value, dict):
            for locale, text in value.items():
                if isinstance(locale, str) and isinstance(text, str) and text:
                    docs[locale.lower()] = text

        for name, locale_strings in vars(owner).items():
            if not name.startswith("strings_") or not isinstance(locale_strings, dict):
                continue
            locale = name[len("strings_") :].lower()
            text = locale_strings.get(marker)
            if locale and isinstance(text, str) and text:
                docs[locale] = text
    return docs


def tds(cls):
    cls.__hikka_module__ = True

    def class_members(ending, attribute):
        members = {}
        for method_name in dir(cls):
            method = getattr(cls, method_name, None)
            if isinstance(method, property) or not callable(method):
                continue
            matches_ending = method_name.endswith(ending)
            if not matches_ending and not getattr(method, attribute, False):
                continue
            key = method_name.rsplit(ending, maxsplit=1)[0] if matches_ending else method_name
            members[key.lower() or method_name.lower()] = method
        return members

    strings = cls.__dict__.get("strings")
    if not isinstance(strings, dict):
        inherited_strings = getattr(cls, "strings", {})
        strings = dict(inherited_strings) if isinstance(inherited_strings, dict) else {}
        cls.strings = strings

    def add_method_docs(members, marker_prefix):
        for name, method in members.items():
            marker = f"{marker_prefix}{name}"
            method_doc = inspect.getdoc(method)
            if method_doc and marker not in strings:
                strings[marker] = method_doc

            for attr_name in dir(method):
                if not attr_name.endswith("_doc") or attr_name.count("_") != 1:
                    continue
                value = getattr(method, attr_name, None)
                if not isinstance(value, str):
                    continue
                if attr_name.startswith("doc_"):
                    locale = attr_name[4:]
                else:
                    locale = attr_name.split("_", maxsplit=1)[0]
                locale = locale.strip().lower()
                if not locale:
                    continue
                strings_name = f"strings_{locale}"
                locale_strings = cls.__dict__.get(strings_name)
                if not isinstance(locale_strings, dict):
                    inherited = getattr(cls, strings_name, {})
                    locale_strings = (
                        dict(inherited) if isinstance(inherited, dict) else {}
                    )
                    setattr(cls, strings_name, locale_strings)
                locale_strings.setdefault(marker, value)

    add_method_docs(class_members("cmd", "is_command"), "_cmd_doc_")
    add_method_docs(
        class_members("_inline_handler", "is_inline_handler"), "_ihandle_doc_"
    )
    class_doc = inspect.getdoc(cls)
    if class_doc and "_cls_doc" not in strings:
        strings["_cls_doc"] = class_doc

    original_config_complete = getattr(cls, "config_complete", None)
    if callable(original_config_complete) and not cls.__dict__.get(
        "__hikka_tds_wrapped__", False
    ):

        def apply_docs(instance):
            instance_strings = getattr(instance, "strings", None)
            if instance_strings is None:
                return

            for name, method in get_commands(instance).items():
                try:
                    doc = instance_strings[f"_cmd_doc_{name}"]
                except (KeyError, TypeError):
                    continue
                if not isinstance(doc, str) or doc.startswith("Unknown strings:"):
                    continue
                try:
                    method.__doc__ = doc
                except (AttributeError, TypeError):
                    method.__func__.__doc__ = doc

            for name, method in get_inline_handlers(instance).items():
                try:
                    doc = instance_strings[f"_ihandle_doc_{name}"]
                except (KeyError, TypeError):
                    continue
                if not isinstance(doc, str) or doc.startswith("Unknown strings:"):
                    continue
                try:
                    method.__doc__ = doc
                except (AttributeError, TypeError):
                    method.__func__.__doc__ = doc

            try:
                doc = instance_strings["_cls_doc"]
            except (KeyError, TypeError):
                return
            if isinstance(doc, str) and not doc.startswith("Unknown strings:"):
                instance.__doc__ = doc

        if inspect.iscoroutinefunction(original_config_complete):

            @wraps(original_config_complete)
            async def config_complete(instance, *args, **kwargs):
                apply_docs(instance)
                if kwargs.pop("reload_dynamic_translate", None):
                    return True
                return await original_config_complete(instance, *args, **kwargs)

        else:

            @wraps(original_config_complete)
            def config_complete(instance, *args, **kwargs):
                apply_docs(instance)
                if kwargs.pop("reload_dynamic_translate", None):
                    return True
                return original_config_complete(instance, *args, **kwargs)

        cls.config_complete = config_complete
        cls.__hikka_tds_wrapped__ = True

    return cls


translatable_docstring = tds


def ratelimit(func):
    """Mark handler as ratelimited (Heroku/Hikka compatibility)."""
    func.ratelimit = True
    return func


def tag(*tags, **kwarg_tags):
    """
    Tag function (esp. watchers) with some tags.
    Available tags:
        • no_commands - Ignore all userbot commands in watcher
        • only_commands - Capture only userbot commands in watcher
        • out - Capture only outgoing events
        • in - Capture only incoming events
        • only_messages - Capture only messages (not join events)
        • editable - Capture only messages which can be edited
        • no_media - Capture only messages without media
        • only_media - Capture only messages with media
        • only_photos, only_videos, only_audios, only_docs, only_stickers
        • only_inline, only_channels, only_groups, only_pm, only_reply, only_forwards
        • no_pm, no_channels, no_groups, no_inline, no_stickers, no_docs
        • no_audios, no_videos, no_photos, no_forwards, no_reply, no_mention
        • mention, only_reply
        • startswith, endswith, contains, regex, filter
        • from_id, chat_id, thumb_url, alias, aliases
    """

    def inner(func):
        for _tag in tags:
            setattr(func, _tag, True)
        for _tag, value in kwarg_tags.items():
            setattr(func, _tag, value)
        return func

    return inner


def command(*args, **kwargs):
    def decorator(func):
        func.__hikka_command__ = True
        func.is_command = True
        func.__command_kwargs__ = dict(kwargs)
        if "ru_doc" in kwargs:
            func.__doc_ru__ = kwargs["ru_doc"]
            func.doc_ru = kwargs["ru_doc"]
        if "en_doc" in kwargs:
            func.__doc__ = func.__doc__ or kwargs["en_doc"]
            func.doc_en = kwargs["en_doc"]
        if "alias" in kwargs:
            func.alias = kwargs["alias"]
        if "aliases" in kwargs:
            func.aliases = kwargs["aliases"]
        for k, v in kwargs.items():
            try:
                setattr(func, k, v)
            except (AttributeError, TypeError):
                pass
        return func

    if args and callable(args[0]):
        return decorator(args[0])
    return decorator


def inline_handler(*args, **kwargs):
    def decorator(func):
        func.__hikka_inline_handler__ = True
        func.is_inline_handler = True
        func.__inline_handler_kwargs__ = dict(kwargs)
        for k, v in kwargs.items():
            if k.endswith("_doc"):
                setattr(func, k, v)
            else:
                try:
                    setattr(func, k, v)
                except (AttributeError, TypeError):
                    pass
        return func

    if args and callable(args[0]):
        return decorator(args[0])
    return decorator


def callback_handler(*args, **kwargs):
    def decorator(func):
        func.__hikka_callback_handler__ = True
        func.is_callback_handler = True
        func.__callback_handler_kwargs__ = dict(kwargs)
        for k, v in kwargs.items():
            if k.endswith("_doc"):
                setattr(func, k, v)
            else:
                try:
                    setattr(func, k, v)
                except (AttributeError, TypeError):
                    pass
        return func

    if args and callable(args[0]):
        return decorator(args[0])
    return decorator


def watcher(*args, **kwargs):
    positional_tags = []
    if args and not callable(args[0]):
        positional_tags = list(args)
        args = ()

    def decorator(func):
        func.__hikka_watcher__ = True
        func.is_watcher = True
        merged_kwargs = dict(kwargs)
        for tag_name in positional_tags:
            if isinstance(tag_name, str):
                merged_kwargs.setdefault(tag_name, True)
        func.__watcher_tags__ = tuple(t for t in positional_tags if isinstance(t, str))
        func.__watcher_kwargs__ = merged_kwargs
        for k, v in merged_kwargs.items():
            try:
                setattr(func, k, v)
            except (AttributeError, TypeError):
                pass
        return func

    if args and callable(args[0]):
        return decorator(args[0])
    return decorator


def on(event_type):
    def decorator(func):
        func.__hikka_on_event__ = event_type
        return func

    return decorator


def debug_method(*args, **kwargs):
    """Decorator that marks function as IDM (Internal Debug Method)."""

    def decorator(func):
        func.is_debug_method = True
        for k, v in kwargs.items():
            setattr(func, k, v)
        return func

    if args and callable(args[0]):
        return decorator(args[0])
    return decorator


def raw_handler(*updates):
    """Decorator that marks function as raw telethon events handler."""

    def decorator(func):
        func.is_raw_handler = True
        func.__raw_handler__ = True
        func.updates = updates
        return func

    return decorator


class InfiniteLoop:
    """Class for creating infinite loops in modules."""

    MIN_INTERVAL = 0.1
    MODULE_WAIT_INTERVAL = 0.1
    EXCEPTION_LOG_INTERVAL = 60.0

    _task = None
    status = False
    module_instance = None

    def __init__(
        self,
        func,
        interval: int = 5,
        autostart: bool = False,
        wait_before: bool = False,
        stop_clause: str | None = None,
    ):
        self.func = func
        self.interval = self._normalize_interval(interval)
        self._wait_before = wait_before
        self._stop_clause = stop_clause
        self.autostart = autostart
        self._last_exception_log = 0.0

    @classmethod
    def _normalize_interval(cls, interval):
        try:
            value = float(interval)
        except (TypeError, ValueError):
            return cls.MIN_INTERVAL
        if value < cls.MIN_INTERVAL:
            return cls.MIN_INTERVAL
        return value

    def _on_task_done(self, task: asyncio.Task, stop_event: asyncio.Event | None = None):
        if stop_event is not None:
            stop_event.set()
        if getattr(self, "_wait_for_stop", None) is not None:
            self._wait_for_stop.set()
        if self._task is task:
            self._task = None
            self.status = False

    def _create_task(self, coro):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return None
        if loop.is_closed():
            coro.close()
            return None
        return loop.create_task(coro)

    def stop(self, *args, **kwargs):
        task = self._task
        if task is not None and not task.done():
            stop_event = getattr(self, "_wait_for_stop", None)
            if stop_event is None or stop_event.is_set():
                stop_event = asyncio.Event()
                self._wait_for_stop = stop_event
                task.add_done_callback(
                    lambda finished, _ev=stop_event: self._on_task_done(finished, _ev)
                )
            self.status = False
            task.cancel()
            return self._create_task(stop_event.wait())
        self._task = None
        self.status = False
        return self._create_task(self._stop_placeholder())

    async def _stop_placeholder(self):
        return True

    def start(self, *args, **kwargs):
        if self._task is not None and self._task.done():
            self._task = None
        if not self._task:
            self._wait_for_stop = None
            task = asyncio.ensure_future(self.actual_loop(*args, **kwargs))
            self._task = task
            task.add_done_callback(self._on_task_done)

    async def actual_loop(self, *args, **kwargs):
        try:
            while not self.module_instance:
                await asyncio.sleep(self.MODULE_WAIT_INTERVAL)

            if isinstance(self._stop_clause, str) and self._stop_clause:
                self.module_instance.set(self._stop_clause, True)

            self.status = True

            while self.status:
                if self._wait_before:
                    await asyncio.sleep(self.interval)

                if (
                    isinstance(self._stop_clause, str)
                    and self._stop_clause
                    and not self.module_instance.get(self._stop_clause, False)
                ):
                    break

                try:
                    await self.func(self.module_instance, *args, **kwargs)
                except StopLoop:
                    break
                except Exception:
                    now = time.monotonic()
                    if now - self._last_exception_log >= self.EXCEPTION_LOG_INTERVAL:
                        self._last_exception_log = now
                        logger.exception(
                            "Hikka loop %s failed; continuing after %.3fs throttle",
                            getattr(self.func, "__name__", repr(self.func)),
                            self.interval,
                        )

                if not self._wait_before:
                    await asyncio.sleep(self.interval)
        finally:
            if getattr(self, "_wait_for_stop", None) is not None:
                self._wait_for_stop.set()
            self.status = False

    def __del__(self):
        with contextlib.suppress(Exception):
            self.stop()


def loop(
    interval: int = 5,
    autostart: bool = False,
    wait_before: bool = False,
    stop_clause: str | None = None,
):
    """
    Create new infinite loop from class method.
    :param interval: Loop iterations delay
    :param autostart: Start loop once module is loaded
    :param wait_before: Insert delay before actual iteration, rather than after
    :param stop_clause: Database key, based on which the loop will run
    """

    def wrapped(func):
        return InfiniteLoop(func, interval, autostart, wait_before, stop_clause)

    return wrapped


class Placeholder:
    """Decorator that marks a method as a placeholder provider.

    The method name becomes the placeholder key, callable as ``{name}``
    in message text.  The decorated method is auto-registered with the
    native placeholders system when the module loads.
    """

    def __call__(self, func):
        meta = list(getattr(func, "__custom_placeholders__", []))
        meta.append({"key": func.__name__})
        func.__custom_placeholders__ = meta
        return func


placeholder = Placeholder()


async def stop_placeholder() -> bool:
    """Stop placeholder function."""
    return True
