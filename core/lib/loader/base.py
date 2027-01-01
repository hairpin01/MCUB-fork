# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin00

from __future__ import annotations

import asyncio
import copy
import logging
import time
import uuid
from abc import ABC
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from core.lib.rich_buttons import (
    RichButtonRow,
    RichCallbackButton,
    RichPageButton,
    render_rich_button,
    render_rich_page_button,
    validate_rich_button,
    validate_rich_page_button,
)
from core.lib.types.event import Event

try:
    from core.lib.loader.kernel_proxy import get_allmodules_proxy, wrap_event_for_module
except ImportError:

    def wrap_event_for_module(e: Any, *a: Any, **kw: Any) -> Any:
        return e

    def get_allmodules_proxy(kernel: Any, owner_name: str) -> Any:
        return None


if TYPE_CHECKING:
    from core.lib.types import Kernel
    from core.lib.types.client import Client


try:
    from mcub_utils.utils.strings import Strings
except ImportError:
    Strings = None


class _ModuleLoggerAdapter(logging.LoggerAdapter):
    def process(self, msg: str, kwargs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        module_name = self.extra.get("module_name", "Unnamed")
        return f"[{module_name}] {msg}", kwargs


class ModuleBase(ABC):
    """
    Base class for class-style MCUB modules.
    """

    name: str = "Unnamed"
    version: str = "1.0.0"
    author: str = "unknown"
    description: dict = {}
    dependencies: list = []
    banner_url: str | None = None

    strings: dict = {}

    config: Any = None

    _cmd_registry: list = []
    _inline_registry: list = []
    _callback_registry: list = []
    _watcher_registry: list = []
    _loop_registry: list = []
    _event_registry: list = []
    _method_registry: list = []
    _on_install_registry: list = []
    _uninstall_registry: list = []
    _bot_cmd_registry: list = []
    _guest_cmd_registry: list = []
    _owner_registry: list = []
    _permission_registry: list = []
    _error_handler_registry: list = []
    _inline_temp_registry: list = []

    def __getattribute__(self, name: str) -> Any:
        if name == "allmodules":
            try:
                proxy = object.__getattribute__(self, "_allmodules_proxy")
            except AttributeError:
                proxy = get_allmodules_proxy(
                    object.__getattribute__(self, "kernel"),
                    object.__getattribute__(self, "name"),
                )
                object.__setattr__(self, "_allmodules_proxy", proxy)
            return proxy
        if name == "config":
            try:
                return object.__getattribute__(self, "_get_config")()
            except AttributeError:
                pass
        if name == "strings":
            try:
                return object.__getattribute__(self, "_get_strings")()
            except AttributeError:
                pass
        return object.__getattribute__(self, name)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls._cmd_registry = []
        cls._inline_registry = []
        cls._callback_registry = []
        cls._watcher_registry = []
        cls._loop_registry = []
        cls._event_registry = []
        cls._method_registry = []
        cls._on_install_registry = []
        cls._uninstall_registry = []
        cls._bot_cmd_registry = []
        cls._guest_cmd_registry = []
        cls._owner_registry = []
        cls._permission_registry = []
        cls._error_handler_registry = []
        cls._inline_temp_registry = []

        for _name_attr, attr in cls.__dict__.items():
            if not callable(attr):
                continue
            if hasattr(attr, "_mcub_commands"):
                for pattern, kwargs_cmd in attr._mcub_commands:
                    cls._cmd_registry.append((pattern, attr, kwargs_cmd))
            if hasattr(attr, "_mcub_inline"):
                for pattern in attr._mcub_inline:
                    cls._inline_registry.append((pattern, attr))
            if hasattr(attr, "_mcub_callbacks"):
                for cb_info in attr._mcub_callbacks:
                    cls._callback_registry.append((attr, cb_info["ttl"]))
            if hasattr(attr, "_mcub_watchers"):
                for watcher_info in attr._mcub_watchers:
                    cls._watcher_registry.append(
                        (attr, watcher_info["bot_client"], watcher_info["tags"])
                    )
            if hasattr(attr, "_mcub_loops"):
                for loop_info in attr._mcub_loops:
                    cls._loop_registry.append(
                        (
                            attr,
                            loop_info["interval"],
                            loop_info["autostart"],
                            loop_info["wait_before"],
                        )
                    )
            if hasattr(attr, "_mcub_events"):
                for event_info in attr._mcub_events:
                    cls._event_registry.append(
                        (
                            attr,
                            event_info["event_type"],
                            event_info["args"],
                            event_info["bot_client"],
                            event_info["kwargs"],
                        )
                    )
            if hasattr(attr, "_mcub_methods"):
                cls._method_registry.append(attr)
            if hasattr(attr, "_mcub_inline_temp"):
                for temp_info in attr._mcub_inline_temp:
                    cls._inline_temp_registry.append(
                        (
                            attr,
                            temp_info["ttl"],
                            temp_info.get("allow_user"),
                            temp_info.get("allow_ttl"),
                            temp_info["article"],
                            temp_info["data"],
                        )
                    )
            if hasattr(attr, "_mcub_on_install"):
                cls._on_install_registry.append(attr)
            if hasattr(attr, "_mcub_uninstall"):
                cls._uninstall_registry.append(attr)
            if hasattr(attr, "_mcub_bot_commands"):
                for cmd_info in attr._mcub_bot_commands:
                    cls._bot_cmd_registry.append((attr, cmd_info))
            if hasattr(attr, "_mcub_guest_commands"):
                for pattern, kwargs_cmd in attr._mcub_guest_commands:
                    cls._guest_cmd_registry.append((pattern, attr, kwargs_cmd))
            if hasattr(attr, "_mcub_owner"):
                for owner_info in attr._mcub_owner:
                    cls._owner_registry.append((attr, owner_info))
            if hasattr(attr, "_mcub_permissions"):
                for permission_info in attr._mcub_permissions:
                    cls._permission_registry.append((attr, permission_info))
            if hasattr(attr, "_mcub_error_handler"):
                for handler_info in attr._mcub_error_handler:
                    cls._error_handler_registry.append((attr, handler_info))

    def _register_event(
        self,
        func: Callable,
        event_type: str,
        *args: Any,
        bot_client: bool = False,
        permission_tags: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Register a custom event handler via register.py."""
        user_module = self._get_user_module()
        if user_module and not hasattr(user_module, "register"):
            user_module.register = type("RegisterObject", (), {})()

        async def bound_wrapper(event: Event) -> None:
            if permission_tags and not self._passes_permission_tags(
                event, permission_tags
            ):
                return
            _pe = wrap_event_for_module(event, self.name, self.kernel)
            return await func(self, _pe)

        bound_wrapper.__original__ = func
        bound_wrapper.__bound_instance__ = self

        self._register.event(
            event_type, *args, bot_client=bot_client, module=user_module, **kwargs
        )(bound_wrapper)

    def _register_loop(
        self, func: Callable, interval: int, autostart: bool, wait_before: bool
    ) -> Any:
        """Register a background loop via register.py."""
        user_module = self._get_user_module()
        if user_module and not hasattr(user_module, "register"):
            user_module.register = type("RegisterObject", (), {})()

        async def bound_wrapper() -> None:
            return await func(self)

        bound_wrapper.__original__ = func
        bound_wrapper.__bound_instance__ = self

        loop = self._register.loop(
            interval, autostart, wait_before, module=user_module
        )(bound_wrapper)
        self._loops.append(loop)
        setattr(self, func.__name__, loop)
        return loop

    def _register_inline_temp(
        self,
        func: Callable,
        ttl: int,
        allow_user: Any,
        allow_ttl: int,
        article: Any,
        data: Any,
    ) -> str:
        """Register a temporary inline handler via register.py."""
        user_module = self._get_user_module()
        if user_module and not hasattr(user_module, "register"):
            user_module.register = type("RegisterObject", (), {})()

        async def bound_wrapper(event: Event, args: str, data: Any = None) -> None:
            _pe = wrap_event_for_module(event, self.name, self.kernel)
            return await func(self, _pe, args, data)

        bound_wrapper.__original__ = func
        bound_wrapper.__bound_instance__ = self

        form_id = self.kernel.register.inline_temp(
            bound_wrapper,
            ttl=ttl,
            article=article,
            data=data,
        )
        return form_id

    def _register_watcher(
        self,
        func: Callable,
        bot_client: bool = False,
        permission_tags: dict[str, Any] | None = None,
        **tags: Any,
    ) -> None:
        """Register a message watcher via register.py."""
        user_module = self._get_user_module()
        if user_module and not hasattr(user_module, "register"):
            user_module.register = type("RegisterObject", (), {})()

        async def bound_wrapper(event: Any) -> None:
            if permission_tags and not self._passes_permission_tags(
                event, permission_tags
            ):
                return
            return await func(self, event)

        bound_wrapper.__original__ = func
        bound_wrapper.__bound_instance__ = self

        self._watchers.append(bound_wrapper)

        self._register.watcher(
            bound_wrapper, bot_client=bot_client, module=user_module, **tags
        )

    def _get_user_module(self) -> Any:
        """Get the user's module that contains this class."""
        import sys

        return sys.modules.get(type(self).__module__)

    def _passes_permission_tags(self, event: Event, tags: dict[str, Any]) -> bool:
        from .register import _watcher_passes_filters

        try:
            return _watcher_passes_filters(event, tags)
        except Exception as e:
            self.log.warning(f"permission filter failed for {tags}: {e}")
            return False

    async def _run_with_error_handler(
        self,
        func: Callable,
        instance: Any,
        event: Event,
        handler_config: dict[str, Any],
    ) -> None:
        """Run a function with error handling based on decorator config."""
        try:
            return await func(instance, event)
        except Exception as e:
            log_level = handler_config.get("log_level", "error")
            reraise = handler_config.get("reraise", False)
            message_template = handler_config.get("message")

            log_msg = (
                message_template.format(
                    exc=str(e),
                    func=func.__name__,
                    module=self.name,
                )
                if message_template
                else f"Error in {func.__name__}: {e}"
            )

            log_func = getattr(self.log, log_level, self.log.error)
            log_func(log_msg)

            if reraise:
                raise

    def get_prefix(self, event: Event | None = None) -> str:
        from mcub_utils.utils.helpers import get_prefix

        if event is not None:
            sender_id = getattr(event, "sender_id", None)
            resolver = getattr(self.kernel, "get_prefix_for_sender", None)
            if callable(resolver):
                prefix = resolver(sender_id)
                if isinstance(prefix, str) and prefix:
                    return prefix

        return get_prefix(self.kernel)

    def get_lang(self) -> str:
        config = getattr(self.kernel, "config", {})
        getter = getattr(config, "get", None)
        if callable(getter):
            return getter("language", "ru") or "ru"
        return "ru"

    def args(self, event: Event) -> Any:
        from mcub_utils.utils import parse_arguments
        from mcub_utils.utils.helpers import get_command_text

        prefix = self.get_prefix(event)
        return parse_arguments(get_command_text(event), prefix=prefix)

    def args_raw(self, event: Event) -> str:
        import mcub_utils.utils as utils

        return utils.get_args_raw(event)

    def args_html(self, event: Event) -> str:
        import mcub_utils.utils as utils

        return utils.get_args_html(event)

    async def answer(self, event: Event, text: str, **kwargs: Any) -> Any:
        import mcub_utils.utils as utils

        return await utils.answer(event, text, **kwargs)

    async def edit(self, event: Event, text: str, **kwargs: Any) -> Any:
        reply_markup = kwargs.pop("reply_markup", None)
        as_html = kwargs.pop("as_html", False)
        if reply_markup is not None:
            kwargs["buttons"] = reply_markup
        if hasattr(event, "edit") and callable(event.edit):
            if as_html:
                return await event.edit(text, parse_mode="html", **kwargs)
            return await event.edit(text, **kwargs)
        return await self.answer(
            event, text, reply_markup=reply_markup, as_html=as_html, **kwargs
        )

    async def reply(self, event: Event, text: str, **kwargs: Any) -> Any:
        reply_markup = kwargs.pop("reply_markup", None)
        as_html = kwargs.pop("as_html", False)
        if reply_markup is not None:
            kwargs["buttons"] = reply_markup
        if as_html and hasattr(self.kernel, "reply_with_html"):
            return await self.kernel.reply_with_html(event, text, **kwargs)
        if hasattr(event, "reply") and callable(event.reply):
            if as_html:
                kwargs["parse_mode"] = "html"
            return await event.reply(text, **kwargs)
        return await self.answer(
            event, text, reply_markup=reply_markup, as_html=as_html, **kwargs
        )

    async def invoke(
        self,
        command: str,
        args: str | None = None,
        chat_id: int | None = None,
        reply_to: int | None = None,
    ) -> None:
        return await self._register.invoke(
            command, args=args, chat_id=chat_id, reply_to=reply_to
        )

    async def inline(
        self,
        chat_id: int | Any,
        title: str,
        fields: list[dict[str, Any]] | None = None,
        buttons: list[Any] | None = None,
        auto_send: bool = True,
        ttl: int = 200,
        reply_to: int | None = None,
        **kwargs,
    ) -> tuple[bool, Any]:
        """Send an inline form message.

        Args:
            chat_id: Target chat ID.
            title: Form title / first line.
            fields: Dict or list of field values appended below the title.
            buttons: Buttons in any supported format.
            auto_send: If True, send immediately and return (success, message).
            ttl: Cache TTL for the form (seconds).
            reply_to: Topic/thread message ID for supergroups with topics.

        Returns:
            ``(success, InlineMessage)`` when *auto_send* is ``True``,
            else ``(form_id,)``.
        """
        result = await self.kernel.inline_form(
            chat_id,
            title,
            fields=fields,
            buttons=buttons,
            auto_send=auto_send,
            ttl=ttl,
            reply_to=reply_to,
            **kwargs,
        )
        if auto_send and result and result[0]:
            success, raw = result
            from core.lib.types import InlineMessage

            if isinstance(raw, InlineMessage):
                return (success, raw)

            ws_form_id = getattr(raw, "form_id", None)
            if ws_form_id:
                from core_inline.handlers import InlineHandlers

                handlers = InlineHandlers(
                    self.kernel, getattr(self.kernel, "bot_client", None)
                )
                fd = handlers.get_inline_form(ws_form_id)
                if fd:
                    msg = InlineMessage(
                        raw,
                        unit_id=ws_form_id,
                        kernel=self.kernel,
                    )
                    return (True, msg)
            return (True, InlineMessage(raw, kernel=self.kernel))
        return result

    def inline_temp(
        self,
        func: Callable,
        ttl: int = 300,
        allow_user: int | list[int] | str | None = None,
        allow_ttl: int = 100,
        article: Callable | None = None,
        data: Any | None = None,
    ) -> str:
        """Register a temporary inline command handler."""

        async def bound_wrapper(event: Event, *a: Any, **kw: Any) -> None:
            return await func(self, event, *a, **kw)

        bound_wrapper.__original__ = func
        bound_wrapper.__bound_instance__ = self

        return self.kernel.register.inline_temp(
            bound_wrapper,
            ttl=ttl,
            article=article,
            data=data,
        )

    def get_inline_temp_id(
        self, method_name: str, module_name: str | None = None
    ) -> str | None:
        """Get the form_id for a decorated inline_temp method."""
        key = f"{module_name or self.name}:{method_name}"
        return getattr(self, "_inline_temp_ids", {}).get(key)

    def lookup_module(self, module_name: str, *, all_loaded: bool = False) -> Any:
        """Find a module by name.

        When ``all_loaded`` is true, return only modules already registered in
        the fully loaded module maps and ignore in-progress class instances.
        """
        kernel_lookup = getattr(self.kernel, "lookup_module", None)
        if type(self.kernel).__name__ == "ModuleKernelProxy" and callable(
            kernel_lookup
        ):
            return kernel_lookup(module_name, all_loaded=all_loaded)

        needle = str(module_name).lower()

        if not all_loaded:
            class_instances = getattr(self.kernel, "_class_module_instances", {}) or {}
            for name, instance in class_instances.items():
                if (
                    str(name).lower() == needle
                    or str(getattr(instance, "name", "")).lower() == needle
                ):
                    return instance

        for collection_name in ("loaded_modules", "system_modules"):
            collection = getattr(self.kernel, collection_name, {}) or {}
            for name, module in collection.items():
                instance = getattr(module, "_class_instance", None)
                target = instance or module
                names = {
                    str(name).lower(),
                    str(getattr(target, "name", "")).lower(),
                    str(getattr(module, "__name__", "")).lower(),
                }
                if needle in names:
                    return target

        compat_allmodules = getattr(self.kernel, "_hikka_compat_allmodules_proxy", None)
        if (
            not all_loaded
            and compat_allmodules is not None
            and hasattr(compat_allmodules, "lookup")
        ):
            return compat_allmodules.lookup(module_name)

        return None

    def require_module(self, module_name: str, *, all_loaded: bool = False) -> Any:
        module = self.lookup_module(module_name, all_loaded=all_loaded)
        if module is None:
            raise LookupError(f"Required module '{module_name}' is not loaded")
        return module

    def _cleanup_callback_tokens(self) -> None:
        tokens = getattr(self, "_callback_tokens", None) or []
        if not tokens:
            return

        is_kernel_proxy = type(self.kernel).__name__ == "ModuleKernelProxy"
        remove_tokens = getattr(self.kernel, "remove_inline_callback_tokens", None)
        if is_kernel_proxy and callable(remove_tokens):
            remove_tokens(tokens)
            self._callback_tokens = []
            return

        cb_map = getattr(self.kernel, "inline_callback_map", None)
        lock = getattr(self.kernel, "_inline_cb_lock", None)
        if not tokens or cb_map is None or lock is None:
            return

        with lock:
            for tok in tokens:
                cb_map.pop(tok, None)
        self._callback_tokens = []

    def _get_callback_store(self) -> tuple[bool, Callable | None]:
        is_kernel_proxy = type(self.kernel).__name__ == "ModuleKernelProxy"
        store_callback = getattr(self.kernel, "store_inline_callback", None)
        return is_kernel_proxy, store_callback if callable(store_callback) else None

    def _ensure_inline_callback_storage(
        self, is_kernel_proxy: bool, store_callback: Callable | None
    ) -> None:
        if not (is_kernel_proxy and callable(store_callback)) and not hasattr(
            self.kernel, "inline_callback_map"
        ):
            import threading

            self.kernel._inline_cb_lock = threading.Lock()
            self.kernel.inline_callback_map = {}

    def _make_class_callback_wrapper(self, func: Callable, ttl: int) -> Callable:
        raw_func = getattr(func, "__original__", func)
        instance = self

        async def wrapper(event: Event, *args: Any, **kwargs: Any) -> None:
            bound_to = getattr(raw_func, "__self__", None)
            if bound_to is not None:
                return await raw_func(event, *args, **kwargs)
            return await raw_func(instance, event, *args, **kwargs)

        wrapper.__original__ = func
        wrapper._ttl = ttl
        wrapper._is_class_callback = True
        wrapper._bound_instance = self

        return wrapper

    def _store_callback_data(
        self,
        token: str,
        callback_data: dict[str, Any],
        is_kernel_proxy: bool,
        store_callback: Callable | None,
    ) -> None:
        if is_kernel_proxy and callable(store_callback):
            store_callback(token, callback_data)
            return

        lock = self.kernel._inline_cb_lock
        cb_map = self.kernel.inline_callback_map

        with lock:
            now = time.time()
            expired = [
                k
                for k, v in list(cb_map.items())
                if v.get("expires_at") and v["expires_at"] < now
            ]
            for k in expired:
                cb_map.pop(k, None)

            cb_map[token] = callback_data

    def _track_callback_token(self, token: str) -> None:
        self._callback_tokens = getattr(self, "_callback_tokens", [])
        self._callback_tokens.append(token)

    def _register_callback(self, func: Callable, ttl: int) -> None:
        """Register a callback handler with auto-generated uuid."""
        is_kernel_proxy, store_callback = self._get_callback_store()
        self._ensure_inline_callback_storage(is_kernel_proxy, store_callback)

        tok = uuid.uuid4().hex
        callback_data = {
            "handler": self._make_class_callback_wrapper(func, ttl),
            "args": [],
            "kwargs": {},
            "module_name": self.name,
            "expires_at": time.time() + ttl if ttl else None,
        }

        self._store_callback_data(tok, callback_data, is_kernel_proxy, store_callback)
        self._track_callback_token(tok)

    def __init__(self, kernel: Kernel, client: Client, register: Register) -> None:
        self.kernel = kernel
        self.subinline = self.kernel.inline
        self.client = client
        self._register = register

        self._loaded = False
        self._loops = []
        self._watchers = []
        self._uninstall_funcs = []
        self._on_install_funcs = []
        self._method_funcs = []

        self._config = None
        self.name = type(self).name
        self.log = _ModuleLoggerAdapter(kernel.logger, {"module_name": self.name})

        # Wrap client and db in security proxies
        try:
            from .kernel_proxy import get_module_client, get_module_db

            is_system = getattr(kernel, "_is_system", False)
            self.client = get_module_client(kernel, self.name, is_system)
            self.db = get_module_db(kernel, self.name, is_system)
        except Exception:
            self.client = client
            self.db = getattr(kernel, "db_manager", None)

        self.cache = getattr(kernel, "cache", None)

        module_class = type(self)
        for klass in module_class.__mro__:
            if "config" in klass.__dict__:
                val = klass.__dict__["config"]
                if not isinstance(val, property):
                    self._config = val
                    bind_owner = getattr(self._config, "bind_owner", None)
                    if callable(bind_owner):
                        bind_owner(self)  # pylint: disable=not-callable
                    break

        self._strings = None
        module_class = type(self)
        strings_dict = None
        for klass in module_class.__mro__:
            if "strings" in klass.__dict__:
                val = klass.__dict__["strings"]
                if not isinstance(val, property):
                    strings_dict = val
                    break

        if strings_dict and len(strings_dict) > 0:
            try:
                kernel.logger.debug(
                    f"[strings] Found strings_dict keys: {list(strings_dict.keys())}"
                )

                is_langpacks_format = "name" in strings_dict
                if not is_langpacks_format and all(
                    isinstance(v, dict) for v in strings_dict.values()
                ):
                    problems = Strings.validate(strings_dict)
                    for problem in problems:
                        self.log.warning(f"strings validation: {problem}")

                self._strings = Strings(
                    self.kernel,
                    copy.deepcopy(strings_dict),
                )
                kernel.logger.debug(
                    f"[strings] Init OK for {self.name}: locale={self._strings.locale}, keys={list(self._strings.keys())}"
                )
            except Exception as e:
                import traceback

                kernel.logger.error(
                    f"[strings] FAIL to init {self.name}: {e}\n{traceback.format_exc()}"
                )
                self._strings = None
        else:
            kernel.logger.debug(
                f"[strings] NO strings_dict for {self.name} MRO={[k.__name__ for k in module_class.__mro__]}"
            )
            self._strings = None

        owner_map = {}
        for func, owner_info in type(self)._owner_registry:
            owner_map[func.__name__] = owner_info

        permission_map: dict[str, dict[str, Any]] = {}
        for func, permission_info in type(self)._permission_registry:
            permission_map.setdefault(func.__name__, {}).update(permission_info)

        error_handler_map: dict[str, dict[str, Any]] = {}
        for func, handler_info in type(self)._error_handler_registry:
            error_handler_map[func.__name__] = handler_info

        for pattern, func, kwargs_cmd in type(self)._cmd_registry:
            method_name = func.__name__

            async def wrapper(
                event: Event,
                f=func,
                instance=self,
                permission_tags=permission_map.get(method_name),
                error_handler=error_handler_map.get(method_name),
            ) -> None:
                if permission_tags and not instance._passes_permission_tags(
                    event, permission_tags
                ):
                    return
                if error_handler:
                    return await instance._run_with_error_handler(
                        f, instance, event, error_handler
                    )
                return await f(instance, event)

            wrapper.__original__ = func

            if method_name in owner_map:
                only_admin = owner_map[method_name].get("only_admin", False)

                async def owner_wrapper(
                    event: Event, f=wrapper, only_admin=only_admin
                ) -> None:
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
                        if no_owner_method is not None and no_owner_method():
                            return
                        if not is_admin:
                            return

                    return await f(event)

                owner_wrapper.__original__ = func
                self._register.command(pattern, **kwargs_cmd)(owner_wrapper)
            else:
                self._register.command(pattern, **kwargs_cmd)(wrapper)

        # Guest-mode commands: registered exactly like regular commands,
        # but into ``kernel.guest_handler`` (see Register.guest_command).
        for pattern, func, kwargs_cmd in type(self)._guest_cmd_registry:
            method_name = func.__name__

            async def guest_wrapper(
                event: Event,
                f=func,
                instance=self,
                permission_tags=permission_map.get(method_name),
                error_handler=error_handler_map.get(method_name),
            ) -> None:
                if permission_tags and not instance._passes_permission_tags(
                    event, permission_tags
                ):
                    return
                if error_handler:
                    return await instance._run_with_error_handler(
                        f, instance, event, error_handler
                    )
                return await f(instance, event)

            guest_wrapper.__original__ = func
            self._register.guest_command(pattern, **kwargs_cmd)(guest_wrapper)

        for pattern, func in type(self)._inline_registry:

            async def inline_wrapper(event: Event, f=func) -> None:
                return await f(self, event)

            inline_wrapper.__original__ = func
            self.kernel.register_inline_handler(pattern, inline_wrapper)

        for func, ttl in type(self)._callback_registry:
            self._register_callback(func, ttl)

        for func, interval, autostart, wait_before in type(self)._loop_registry:
            self._register_loop(func, interval, autostart, wait_before)

        for func, bot_client, tags in type(self)._watcher_registry:
            self._register_watcher(
                func,
                bot_client,
                permission_tags=permission_map.get(func.__name__),
                **tags,
            )

        for func, event_type, args, bot_client, kwargs in type(self)._event_registry:
            self._register_event(
                func,
                event_type,
                *args,
                bot_client=bot_client,
                permission_tags=permission_map.get(func.__name__),
                **kwargs,
            )

        for func in type(self)._method_registry:
            self._method_funcs.append(func)

        self._inline_temp_ids = {}
        module_name = self.name
        for func, ttl, allow_user, allow_ttl, article, data in type(
            self
        )._inline_temp_registry:
            form_id = self._register_inline_temp(
                func, ttl, allow_user, allow_ttl, article, data
            )
            self._inline_temp_ids[f"{module_name}:{func.__name__}"] = form_id

        for func in type(self)._on_install_registry:
            self._on_install_funcs.append(func)

        for func in type(self)._uninstall_registry:
            self._uninstall_funcs.append(func)

        for func, cmd_info in type(self)._bot_cmd_registry:
            if isinstance(cmd_info, tuple) and len(cmd_info) == 2:
                pattern, cmd_meta = cmd_info
            elif isinstance(cmd_info, dict):
                pattern = cmd_info.get("pattern")
                cmd_meta = cmd_info
            else:
                continue

            if not pattern:
                continue

            kwargs_cmd = {
                key: value
                for key, value in cmd_meta.items()
                if key == "alias" or key == "doc" or key.startswith("doc_")
            }
            kwargs_cmd = {k: v for k, v in kwargs_cmd.items() if v is not None}

            async def wrapper(
                event: Event,
                f=func,
                permission_tags=permission_map.get(func.__name__),
            ) -> None:
                if permission_tags and not self._passes_permission_tags(
                    event, permission_tags
                ):
                    return
                return await f(self, event)

            wrapper.__original__ = func
            self._register.bot_command(pattern, **kwargs_cmd)(wrapper)

    def _make_callback_button(
        self,
        text: str,
        callback_func: Callable,
        *,
        ttl: int = 900,
        allow_user: int | list[int] | str | None = None,
        allow_ttl: int = 100,
        args: tuple = (),
        kwargs: dict | None = None,
        data: dict | None = None,
        pass_event: bool = True,
        auto_answer: bool | None = None,
        style: Any = None,
        icon: int | None = None,
        _return_token: bool = False,
        **button_kwargs,
    ) -> Any:
        """Internal method to create callback button."""
        from telethon import Button

        is_kernel_proxy, store_callback = self._get_callback_store()
        self._ensure_inline_callback_storage(is_kernel_proxy, store_callback)

        tok = uuid.uuid4().hex

        callback_data = {
            "handler": self._make_class_callback_wrapper(callback_func, ttl),
            "args": args,
            "kwargs": kwargs or {},
            "data": data,
            "module_name": self.name,
            "expires_at": time.time() + ttl if ttl else None,
        }

        self._store_callback_data(tok, callback_data, is_kernel_proxy, store_callback)
        self._track_callback_token(tok)

        if allow_user is not None:
            allow_callback_user = getattr(
                self.kernel, "allow_inline_callback_user", None
            )
            if not (is_kernel_proxy and callable(allow_callback_user)) and not hasattr(
                self.kernel, "callback_permissions"
            ):
                from ..base.permissions import CallbackPermissionManager

                self.kernel.callback_permissions = CallbackPermissionManager()

            if allow_user == "all":
                callback_data["allow_all"] = True
            elif isinstance(allow_user, int):
                if is_kernel_proxy and callable(allow_callback_user):
                    allow_callback_user(allow_user, tok, allow_ttl)
                else:
                    self.kernel.callback_permissions.allow(allow_user, tok, allow_ttl)
            elif isinstance(allow_user, list):
                for uid in allow_user:
                    if is_kernel_proxy and callable(allow_callback_user):
                        allow_callback_user(uid, tok, allow_ttl)
                    else:
                        self.kernel.callback_permissions.allow(uid, tok, allow_ttl)

            if allow_user == "all" and is_kernel_proxy and callable(store_callback):
                store_callback(tok, callback_data)

        if _return_token:
            return tok
        return Button.inline(
            text, tok.encode(), style=style, icon=icon, **button_kwargs
        )

    @property
    def Button(self) -> ModuleBase.ButtonFactory:
        """Access button factory for creating various button types."""
        if not hasattr(self, "_button_factory"):
            button_class = getattr(type(self), "ButtonFactory", None)
            if isinstance(button_class, type) and issubclass(
                button_class, ModuleBase.ButtonFactory
            ):
                self._button_factory = button_class(self)
            else:
                self._button_factory = ModuleBase.ButtonFactory(self)
        return self._button_factory

    class ButtonFactory:
        """Button factory for creating various button types."""

        def __init__(self, outer: Any) -> None:
            self._outer = outer
            self._telethon_button = __import__("telethon", fromlist=["Button"]).Button
            self._strings_base = Strings(self._outer.kernel, {"name": "null"})

        @property
        def rich(self) -> ModuleBase.RichButtonFactory:
            """Create callback specifications for ``InlineManager.rich_form``."""
            if not hasattr(self, "_rich_button_factory"):
                self._rich_button_factory = ModuleBase.RichButtonFactory(self._outer)
            return self._rich_button_factory

        def inline(
            self,
            text: str,
            callback_func: Callable,
            *,
            ttl: int = 900,
            allow_user: int | list[int] | str | None = None,
            allow_ttl: int = 100,
            args: tuple = (),
            kwargs: dict | None = None,
            data: Any | None = None,
            pass_event: bool = True,
            auto_answer: bool | None = None,
            icon: int | None = None,
            style: Any = None,
            **btn_kwargs,
        ) -> Any:
            """Create an inline/callback button."""
            btn = self._outer._make_callback_button(
                text,
                callback_func,
                ttl=ttl,
                allow_user=allow_user,
                allow_ttl=allow_ttl,
                args=args,
                kwargs=kwargs,
                data=data,
                pass_event=pass_event,
                auto_answer=auto_answer,
                style=style,
                icon=icon,
            )
            return btn

        def url(
            self,
            text: str,
            url: str,
            *,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create a URL button."""
            return self._telethon_button.url(text, url, style=style, icon=icon)

        def text(
            self,
            text: str,
            *,
            resize: bool = True,
            selective: bool = False,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create a text button."""
            return self._telethon_button.text(
                text, resize=resize, selective=selective, style=style, icon=icon
            )

        def switch(
            self,
            text: str,
            query: str = "",
            *,
            same_peer: bool = True,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create a switch button."""
            return self._telethon_button.switch_inline(
                text, query=query, same_peer=same_peer, style=style, icon=icon
            )

        def input(
            self,
            text: str,
            handler: Callable,
            *,
            placeholder: str = "",
            ttl: int = 900,
            allow_user: int | list[int] | str | None = None,
            allow_ttl: int = 100,
            article: Callable | None = None,
            data: Any | None = None,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create an "input" button.

            Tapping the button opens the bot's inline mode in the current
            chat (``same_peer=True``). The user types whatever they want and
            sends the offered result; the typed text is then delivered to
            ``handler`` as ``(event, text, data)``, similar to
            :meth:`ModuleBase.inline_temp`.

            Args:
                text: Button label.
                handler: Async callable invoked with ``(event, typed_text,
                    data)`` (or fewer args, based on its signature) once the
                    user submits the inline result.
                placeholder: Optional default text pre-filled in the inline
                    query, which the user can edit before sending.
                ttl: How long (seconds) the input handler stays registered.
                allow_user: User ID, list of IDs, or "all" allowed to submit.
                    Defaults to the user who pressed the button.
                allow_ttl: TTL (seconds) for the permission grant.
                article: Optional callable returning a custom article builder
                    shown while the user types.
                data: Optional arbitrary data passed through to ``handler``.
                icon, style: Passed through to the underlying Telethon button.

            Returns:
                A ``KeyboardButtonSwitchInline`` button (``same_peer=True``).
            """
            user_module = self._outer._get_user_module()
            if user_module and not hasattr(user_module, "register"):
                user_module.register = type("RegisterObject", (), {})()

            async def bound_wrapper(
                event: Event, args: str, cb_data: Any = None
            ) -> None:
                _pe = wrap_event_for_module(event, self._outer.name, self._outer.kernel)
                return await handler(_pe, args, cb_data)

            bound_wrapper.__original__ = handler
            bound_wrapper.__bound_instance__ = self._outer

            temp_uuid = self._outer.kernel.register.inline_temp(
                bound_wrapper,
                ttl=ttl,
                article=article,
                data=data,
                allow_user=allow_user,
                allow_ttl=allow_ttl,
            )

            query = f"{temp_uuid} {placeholder}" if placeholder else f"{temp_uuid} "
            return self._telethon_button.switch_inline(
                text, query=query, same_peer=True, style=style, icon=icon
            )

        def close(
            self,
            event: Event,
            text: str | None = None,
            handler: Callable | None = None,
            *,
            icon: int | None = None,
            style: str | None = None,
            allow_user: int | list[int] | str | None = None,
            allow_ttl: int = 100,
        ) -> Any:

            if not text:
                text = self._strings_base("buttons").get("close")

            async def on_close(self, cb_event) -> None:
                if hasattr(cb_event, "_kernel"):
                    kernel = cb_event._kernel
                    try:
                        peer = cb_event.input_chat
                        result = await kernel.client.delete_messages(
                            peer, cb_event.message_id
                        )
                        affected = sum(r.pts_count for r in result)
                        if affected == 0:
                            kernel.logger.error(
                                'delete message "%s", "%s" failed!',
                                cb_event.chat_id,
                                cb_event.message_id,
                            )
                        kernel.logger.debug("Delete (pts_count=%s)", affected)
                    except Exception as e:
                        kernel.handle_error(
                            e, message="Failed delete message!", cb_event=event
                        )
                        await event.edit(self._strings_base("buttons").get("close"))

                    await cb_event.answer()

            return self.inline(
                text,
                on_close if not handler else handler,
                icon=icon,
                style=style,
                allow_ttl=allow_ttl,
                allow_user=allow_user,
            )

        def copy(
            self,
            text: str = "Copy",
            copy_text: str | None = None,
            *,
            icon: int | None = None,
            style: str | None = None,
        ) -> Any:
            """Create a copy button."""
            return self._telethon_button.copy(
                text, copy_text=copy_text, style=style, icon=icon
            )

        def request_phone(
            self,
            text: str = "Share Phone",
            *,
            request_title: str | None = None,
            icon: int | None = None,
            style: str | None = None,
        ) -> Any:
            """Create a request phone button."""
            return self._telethon_button.request_phone(
                text, request_title=request_title, style=style, icon=icon
            )

        def request_location(
            self,
            text: str = "Share Location",
            *,
            request_title: str | None = None,
            live_period: int | None = None,
            icon: int | None = None,
            style: str | None = None,
        ) -> Any:
            """Create a request location button."""
            return self._telethon_button.request_location(
                text,
                request_title=request_title,
                live_period=live_period,
                style=style,
                icon=icon,
            )

        def request_poll(
            self,
            text: str = "Create Poll",
            *,
            request_title: str | None = None,
            quiz: bool = False,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create a request poll button."""
            return self._telethon_button.request_poll(
                text, request_title=request_title, quiz=quiz, style=style, icon=icon
            )

        def game(
            self,
            text: str,
            *,
            game: Any = None,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create a game button."""
            return (
                self._telethon_button.game(text, game=game, style=style, icon=icon)
                if game
                else self._telethon_button.game(text, style=style, icon=icon)
            )

        def unknown(
            self,
            data: bytes,
            text: str = "Button",
            *,
            icon: int | None = None,
            style: Any = None,
        ) -> Any:
            """Create an unknown/custom button."""
            return self._telethon_button.unknown(text, data, style=style, icon=icon)

        def with_icon(self, btn: Any, icon: int) -> Any:
            """Add icon to an existing button - DEPRECATED: use icon parameter directly."""
            return btn

        def style(self, btn: Any, style: Any) -> Any:
            """Apply style to an existing button - DEPRECATED: use style parameter directly."""
            return btn

    async def on_load(self) -> None:
        """Called after the module is fully loaded."""
        if self._config is not None:
            try:
                get_config = getattr(self.kernel, "get_module_config", None)
                if get_config:
                    saved = await get_config(self.name)
                    if saved:
                        self._config.from_dict(saved)
                is_kernel_proxy = type(self.kernel).__name__ == "ModuleKernelProxy"
                set_live_config = getattr(self.kernel, "set_live_module_config", None)
                if is_kernel_proxy and callable(set_live_config):
                    set_live_config(self.name, self._config)
                elif not hasattr(self.kernel, "_live_module_configs"):
                    self.kernel._live_module_configs = {}
                    self.kernel._live_module_configs[self.name] = self._config
                else:
                    self.kernel._live_module_configs[self.name] = self._config
            except Exception as e:
                self.log.warning(f"Failed to load config for {self.name}: {e}")

        for func in self._method_funcs:
            try:
                result = func(self)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                self.log.error(
                    f"@method error in {type(self).__name__}.{func.__name__}: {e}"
                )

    async def on_install(self) -> None:
        """Called only on first install (not on reload)."""
        for func in self._on_install_funcs:
            try:
                result = func(self)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                self.log.error(
                    f"@on_install error in {type(self).__name__}.{func.__name__}: {e}"
                )

    class RichButtonFactory:
        """Factory for callback buttons embedded in Telegram rich pages."""

        _STYLES = frozenset({"primary", "danger", "success", "link"})
        _ALIGNMENTS = frozenset({"left", "center", "right"})

        def __init__(self, outer: Any) -> None:
            self._outer = outer

        def inline(
            self,
            text: str,
            handler: Callable,
            *,
            args: tuple | list = (),
            kwargs: Mapping[str, Any] | None = None,
            ttl: int = 900,
            allow_user: int | list[int] | str | None = None,
            allow_ttl: int = 100,
            data: Any | None = None,
            pass_event: bool = True,
            auto_answer: bool | None = None,
            icon: int | None = None,
            style: str | None = None,
            html_tag: bool = False,
            **button_kwargs: Any,
        ) -> RichCallbackButton | str:
            """Register a reusable rich-page callback and return its spec.

            The callback uses the normal MCUB inline callback map, so it keeps
            normal permissions, TTL expiry and module-unload cleanup semantics.
            Rich callbacks are reusable until their TTL expires.
            """
            if not isinstance(text, str) or not text:
                raise ValueError("rich button text must be a non-empty string")
            if not callable(handler):
                raise TypeError("handler must be callable")
            if not isinstance(args, (tuple, list)):
                raise TypeError("args must be a tuple or list")
            if kwargs is not None and not isinstance(kwargs, Mapping):
                raise TypeError("kwargs must be a mapping or None")
            if not isinstance(html_tag, bool):
                raise TypeError("html_tag must be a bool")
            validate_rich_button(text, "x", style)
            if icon is not None:
                raise ValueError("rich page buttons do not support icon")

            token = self._outer._make_callback_button(
                text,
                handler,
                ttl=ttl,
                allow_user=allow_user,
                allow_ttl=allow_ttl,
                args=args,
                kwargs=dict(kwargs) if kwargs is not None else None,
                data=data,
                pass_event=pass_event,
                auto_answer=auto_answer,
                style=style,
                icon=icon,
                _return_token=True,
                **button_kwargs,
            )
            if not isinstance(token, str):
                raise TypeError("registered callback button has no callback token")
            validate_rich_button(text, token, style)
            spec = RichCallbackButton(text=text, token=token, style=style)
            return render_rich_button(spec) if html_tag else spec

        def row(
            self, *buttons: RichCallbackButton | RichPageButton, align: str = "center"
        ) -> RichButtonRow:
            """Group rich callback specs into an aligned rich-page row."""
            if align not in self._ALIGNMENTS:
                raise ValueError("rich button row align must be left, center or right")
            if not buttons:
                raise ValueError("rich button row cannot be empty")
            if len(buttons) > 8:
                raise ValueError("rich button rows support at most 8 buttons")
            if not all(
                isinstance(button, (RichCallbackButton, RichPageButton))
                for button in buttons
            ):
                raise TypeError("rich button rows accept only Button.rich.inline specs")
            return RichButtonRow(tuple(buttons), align=align)

        @staticmethod
        def _page(text: str, type_: str, attrs=None, style=None, html_tag=False):
            if not isinstance(html_tag, bool):
                raise TypeError("html_tag must be a bool")
            button = RichPageButton(text, type_, attrs, style)
            validate_rich_page_button(button)
            return render_rich_page_button(button) if html_tag else button

        def url(self, text, url, *, style=None, html_tag=False):
            return self._page(text, "url", {"url": url}, style, html_tag)

        def text(
            self, text, *, resize=True, selective=False, style=None, html_tag=False
        ):
            if resize is not True or selective is not False:
                raise ValueError(
                    "rich text buttons are display-only; use normal buttons= for resize/selective"
                )
            return self._page(text, "disabled", None, style, html_tag)

        def switch(self, text, query="", *, same_peer=True, style=None, html_tag=False):
            type_ = (
                "switch_inline_query_current_chat"
                if same_peer
                else "switch_inline_query"
            )
            return self._page(text, type_, {"query": str(query)}, style, html_tag)

        def copy(self, text="Copy", copy_text=None, *, style=None, html_tag=False):
            return self._page(
                text,
                "copy_text",
                {"text": text if copy_text is None else str(copy_text)},
                style,
                html_tag,
            )

        def game(self, text="Play Game", *, style=None, html_tag=False):
            return self._page(text, "game", None, style, html_tag)

        def unknown(self, text="Unsupported", *, style=None, html_tag=False):
            return self._page(text, "disabled", None, style, html_tag)

        def input(
            self,
            text,
            handler,
            *,
            placeholder="",
            ttl=900,
            allow_user=None,
            allow_ttl=100,
            article=None,
            data=None,
            style=None,
            html_tag=False,
        ):
            button = ModuleBase.ButtonFactory(self._outer).input(
                text,
                handler,
                placeholder=placeholder,
                ttl=ttl,
                allow_user=allow_user,
                allow_ttl=allow_ttl,
                article=article,
                data=data,
                style=style,
            )
            payload = button.type
            return self.switch(
                text,
                payload.query,
                same_peer=payload.same_peer,
                style=style,
                html_tag=html_tag,
            )

        def close(
            self,
            event,
            text=None,
            handler=None,
            *,
            style=None,
            allow_user=None,
            allow_ttl=100,
            html_tag=False,
        ):
            async def default(call):
                delete = getattr(call, "delete", None)
                if callable(delete):
                    return await delete()

            label = text or "Close"
            return self.inline(
                label,
                handler or default,
                style=style,
                allow_user=allow_user,
                allow_ttl=allow_ttl,
                html_tag=html_tag,
            )

        def request_phone(self, *args, **kwargs):
            raise NotImplementedError(
                "Rich PageButtons cannot request phone; use normal buttons=[self.Button.request_phone(...)]"
            )

        def request_location(self, *args, **kwargs):
            raise NotImplementedError(
                "Rich PageButtons cannot request location; use normal buttons=[self.Button.request_location(...)]"
            )

        def request_poll(self, *args, **kwargs):
            raise NotImplementedError(
                "Rich PageButtons cannot request polls; use normal buttons=[self.Button.request_poll(...)]"
            )

        def with_icon(self, *args, **kwargs):
            raise NotImplementedError("Rich PageButtons do not support icons")

        def style(self, button, style):
            if isinstance(button, RichCallbackButton):
                result = RichCallbackButton(button.text, button.token, style)
                validate_rich_button(result.text, result.token, result.style)
                return result
            if isinstance(button, RichPageButton):
                result = RichPageButton(button.text, button.type, button.attrs, style)
                validate_rich_page_button(result)
                return result
            raise TypeError(
                "style accepts a rich button spec, not HTML or another object"
            )

    async def on_reload(self) -> None:
        """Called after the module is reloaded via the loader flow."""

    async def on_config_update(self, key: str, old_value: Any, new_value: Any) -> None:
        """Called when kernel config is updated."""
        pass

    async def on_language_change(self, new_lang: str) -> None:
        """Called when the bot language changes."""
        pass

    async def on_unload(self) -> None:
        """Called before the module is unloaded."""
        for func in self._uninstall_funcs:
            try:
                result = func(self)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                self.log.error(
                    f"@uninstall error in {type(self).__name__}.{func.__name__}: {e}"
                )

    @property
    def config(self) -> Any:
        """Expose config object to module methods."""
        return self._get_config()

    def _get_config(self) -> Any:
        return self._config

    @property
    def strings(self) -> Strings:
        """Expose strings object to module methods."""
        return self._get_strings()

    def _get_strings(self) -> Strings:
        if isinstance(self._strings, dict):
            try:
                strings_dict = copy.deepcopy(self._strings)

                flat_keys = {k for k, v in strings_dict.items() if isinstance(v, str)}
                if flat_keys:
                    self.log.debug(
                        f"[strings] Flat mode detected for {self.name}, expanding to all locales"
                    )
                    expanded = {}
                    for lang in ("ru", "en", "uk", "de", "es", "fr", "it", "pt"):
                        expanded[lang] = dict(strings_dict.items())
                    strings_dict = expanded

                self._strings = Strings(self.kernel, strings_dict)

                self.kernel.logger.debug(
                    f"[strings] Init OK for {self.name}: locale={self._strings.locale}, keys={list(self._strings.keys())}"
                )
            except Exception as e:
                import traceback

                self.kernel.logger.error(
                    f"[strings] FAIL to init {self.name}: {e}\n{traceback.format_exc()}"
                )
                self._strings = None

        if self._strings is None:
            raise AttributeError(
                f"strings is not initialized for {self.name}. "
                "Make sure the module defines 'strings' as a class dict attribute."
            )
        self.kernel.logger.debug(
            f"[strings] Access {self.name}.strings: type={type(self._strings).__name__} loc={getattr(self._strings, 'locale', 'N/A')}"
        )
        return self._strings

    async def save_config(self) -> None:
        """Save config to database when it changes."""
        if self._config is not None:
            try:
                save_config = getattr(self.kernel, "save_module_config", None)
                if save_config:
                    await save_config(self.name, self._config.to_dict())
                is_kernel_proxy = type(self.kernel).__name__ == "ModuleKernelProxy"
                set_live_config = getattr(self.kernel, "set_live_module_config", None)
                if is_kernel_proxy and callable(set_live_config):
                    set_live_config(self.name, self._config)
                elif hasattr(self.kernel, "_live_module_configs"):
                    self.kernel._live_module_configs[self.name] = self._config
            except Exception as e:
                self.log.warning(f"Failed to save config for {self.name}: {e}")

    async def import_lib(self, url: str, *, name: str | None = None) -> Any:
        """
        Download and import external library from URL.

        Downloads Python code from URL and imports it as a module.
        Useful for importing shared libraries like xlib.

        Args:
            url: URL to download the library from.
            name: Optional module name (defaults to last path component).

        Returns:
            Imported module.
        """
        import sys
        import types
        import urllib.request

        from .repository import validate_remote_url

        if name is None:
            name = url.split("/")[-1]
            if name.endswith(".py"):
                name = name[:-3]
            elif not name:
                return None

        try:
            valid, error = validate_remote_url(url)
            if not valid:
                raise ValueError(error)

            with urllib.request.urlopen(url) as response:
                code = response.read().decode("utf-8")

            module = types.ModuleType(name)
            sys.modules[name] = module

            exec(code, module.__dict__)
            self.log.info(f"Imported library: {name} from {url}")
            return module

        except Exception as e:
            self.log.error(f"Failed to import lib {name}: {e}")
            raise
