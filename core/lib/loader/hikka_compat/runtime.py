# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import ast
import asyncio
import contextlib
import html
import importlib.machinery
import importlib.util
import inspect
import json
import logging
import os
import re
import sqlite3
import sys
import time
import types
import uuid
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiohttp

from core.lib.base.database import DatabaseManager

from .types import get_callback_handlers, get_inline_handlers, get_watchers

logger = logging.getLogger(__name__)
_RAW_KERNELS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _remember_raw_kernel(owner: Any, kernel: Any) -> None:
    with contextlib.suppress(Exception):
        _RAW_KERNELS[owner] = kernel


def _get_raw_kernel(owner: Any) -> Any | None:
    with contextlib.suppress(Exception):
        return _RAW_KERNELS.get(owner)
    return None


def _make_compat_kernel_proxy():
    """Create a safe kernel facade for Hikka/Heroku compatibility modules."""

    import weakref

    kernel_map = weakref.WeakKeyDictionary()
    module_map = weakref.WeakKeyDictionary()

    blocked = frozenset(
        {
            "__dict__",
            "__getattribute__",
            "__setattr__",
            "__reduce__",
            "__reduce_ex__",
            "__getstate__",
            "__setstate__",
            "__weakref__",
            "_kernel",
            "kernel",
        }
    )

    class CompatKernelProxy:
        __slots__ = ("__weakref__",)

        def __init__(self, kernel, module_name: str = "hikka_compat"):
            kernel_map[self] = kernel
            module_map[self] = module_name

        @property
        def module_name(self) -> str:
            return module_map.get(self, "<unknown>")

        @property
        def client(self):
            kernel = kernel_map[self]
            return _make_hikka_client_proxy(kernel, self.module_name)

        @property
        def bot_client(self):
            from ..kernel_proxy import ClientProxy

            bot_client = getattr(kernel_map[self], "bot_client", None)
            if bot_client is None:
                return None
            return ClientProxy(bot_client, self.module_name)

        @property
        def inline_bot(self):
            return self.bot_client

        @property
        def config(self):
            cfg = dict(getattr(kernel_map[self], "config", {}) or {})
            for key in ("api_id", "api_hash", "phone", "session"):
                cfg.pop(key, None)
            return cfg

        def __getattribute__(self, name: str):
            if name in blocked:
                from core.lib.utils.exceptions import CallInsecure

                raise CallInsecure(name, module_map.get(self, "<unknown>"))
            if name in {
                "module_name",
                "client",
                "bot_client",
                "inline_bot",
                "config",
                "__class__",
                "__repr__",
                "__dir__",
            }:
                return object.__getattribute__(self, name)
            if name == "_loader":
                kernel = kernel_map[self]
                if getattr(kernel, "_loader", None) is None:
                    return None
                return _CompatLoaderProxy(kernel)
            if name == "_module_sources":
                return getattr(kernel_map[self], name)
            if name in {"loaded_modules", "system_modules"}:
                registry = getattr(kernel_map[self], name, {}) or {}
                return {str(module_name): str(module_name) for module_name in registry}
            if name.startswith("__") and name.endswith("__"):
                raise AttributeError(name)
            if name.startswith("_"):
                from core.lib.utils.exceptions import CallInsecure

                raise CallInsecure(name, module_map.get(self, "<unknown>"))
            return getattr(kernel_map[self], name)

        def __setattr__(self, name: str, value) -> None:
            from core.lib.utils.exceptions import CallInsecure

            raise CallInsecure(name, module_map.get(self, "<unknown>"))

        def __delattr__(self, name: str) -> None:
            from core.lib.utils.exceptions import CallInsecure

            raise CallInsecure(name, module_map.get(self, "<unknown>"))

        def __dir__(self):
            names = {
                name
                for name in dir(kernel_map[self])
                if not name.startswith("_") and name not in {"client", "bot_client"}
            }
            names.update({"client", "bot_client", "inline_bot", "config"})
            return sorted(names)

        def __repr__(self) -> str:
            return f"<CompatKernelProxy module={self.module_name!r}>"

    return CompatKernelProxy


CompatKernelProxy = _make_compat_kernel_proxy()


_CACHE_MISS = object()


class _HikkaClientProxy:
    """Small Hikka-only facade that adds Heroku/Hikka client helpers to MCUB ClientProxy."""

    __slots__ = ("_compat_cache", "_hikka_me", "_proxy", "_tg_id", "tg_id")

    def __init__(self, proxy, tg_id: int | None, hikka_me=None):
        self._proxy = proxy
        self.tg_id = tg_id
        self._tg_id = tg_id
        self._hikka_me = hikka_me
        self._compat_cache: dict[tuple, tuple[float, Any]] = {}

    @property
    def hikka_me(self):
        return self._hikka_me

    def _cache_get(self, key: tuple):
        entry = self._compat_cache.get(key)
        if entry is None:
            return _CACHE_MISS
        expires_at, value = entry
        if expires_at > time.monotonic():
            return value
        self._compat_cache.pop(key, None)
        return _CACHE_MISS

    def _cache_set(self, key: tuple, value: Any, exp: float) -> None:
        if exp <= 0:
            return
        now = time.monotonic()
        if len(self._compat_cache) >= 256:
            for k in [k for k, (e, _) in self._compat_cache.items() if e <= now]:
                self._compat_cache.pop(k, None)
            if len(self._compat_cache) >= 256:
                self._compat_cache.pop(next(iter(self._compat_cache)), None)
        self._compat_cache[key] = (now + exp, value)

    async def force_get_entity(self, entity):
        if hasattr(self._proxy, "force_get_entity"):
            return await self._proxy.force_get_entity(entity)
        return await self._proxy.get_entity(entity)

    async def get_perms_cached(
        self,
        entity,
        user=None,
        exp: int = 300,
        force: bool = False,
    ):
        if hasattr(self._proxy, "get_perms_cached"):
            return await self._proxy.get_perms_cached(
                entity, user=user, exp=exp, force=force
            )
        key = ("perms", getattr(entity, "id", entity), getattr(user, "id", user))
        if not force:
            cached = self._cache_get(key)
            if cached is not _CACHE_MISS:
                return cached
        result = await self._proxy.get_permissions(entity, user)
        self._cache_set(key, result, exp)
        return result

    async def get_fullchannel(
        self,
        channel,
        exp: int = 300,
        force: bool = False,
    ):
        if hasattr(self._proxy, "get_fullchannel"):
            return await self._proxy.get_fullchannel(channel, exp=exp, force=force)
        key = ("fullchannel", getattr(channel, "id", channel))
        if not force:
            cached = self._cache_get(key)
            if cached is not _CACHE_MISS:
                return cached
        from telethon.tl.functions.channels import GetFullChannelRequest

        result = await self._proxy(GetFullChannelRequest(channel))
        self._cache_set(key, result, exp)
        return result

    async def get_fulluser(
        self,
        user,
        exp: int = 300,
        force: bool = False,
    ):
        if hasattr(self._proxy, "get_fulluser"):
            return await self._proxy.get_fulluser(user, exp=exp, force=force)
        key = ("fulluser", getattr(user, "id", user))
        if not force:
            cached = self._cache_get(key)
            if cached is not _CACHE_MISS:
                return cached
        from telethon.tl.functions.users import GetFullUserRequest

        result = await self._proxy(GetFullUserRequest(user))
        self._cache_set(key, result, exp)
        return result

    def __getattr__(self, name: str):
        return getattr(self._proxy, name)

    async def __call__(self, *args, **kwargs):
        return await self._proxy(*args, **kwargs)

    def __repr__(self) -> str:
        return repr(self._proxy)


def _make_hikka_client_proxy(kernel, module_name: str, client=None):
    from ..kernel_proxy import ClientProxy

    raw_client = client if client is not None else kernel.client
    proxy = ClientProxy(raw_client, module_name)
    tg_id = getattr(raw_client, "tg_id", None)
    if tg_id is None:
        tg_id = getattr(kernel, "ADMIN_ID", None)
    hikka_me = getattr(raw_client, "hikka_me", None)
    if hikka_me is None:
        hikka_me = getattr(raw_client, "_me", None)
    if tg_id is None and hikka_me is None:
        return proxy
    return _HikkaClientProxy(proxy, tg_id, hikka_me=hikka_me)


class _CompatUI:
    """Small fallback UI facade for Heroku modules expecting ``self.ui``."""

    def __init__(self, module):
        self.main = module

    def emoji(self, key: str) -> str:
        themes = getattr(self.main, "THEMES", None)
        config = getattr(self.main, "config", {}) or {}
        theme = None
        if hasattr(config, "get"):
            theme = config.get("theme")
        if isinstance(themes, dict):
            theme_map = themes.get(theme) or themes.get("default") or {}
            if isinstance(theme_map, dict) and key in theme_map:
                return str(theme_map[key])

        strings = getattr(self.main, "strings", {})
        with contextlib.suppress(Exception):
            value = strings[key]
            if isinstance(value, str) and "emoji" in value:
                return value
        return ""


def _build_module_ui(module):
    """Build a module-local UI helper before client_ready can run.

    Modules like FHeta define a sibling ``<ModuleName>UI`` class and then assign
    ``self.ui`` inside ``client_ready``.  If ``client_ready`` fails early, command
    handlers may still expect ``self.ui`` to exist.  Prefer the module-provided
    UI class to preserve full helpers (format/buttons/pagination), and fall back
    to a minimal emoji facade.
    """

    module_obj = sys.modules.get(type(module).__module__)
    ui_cls = getattr(module_obj, f"{type(module).__name__}UI", None)
    if callable(ui_cls):
        with contextlib.suppress(Exception):
            return ui_cls(module)
    return _CompatUI(module)


class _TranslatorStub:
    def __init__(self, lang: str = "en"):
        self._lang = lang
        self._data: dict = {}

    def getkey(self, key: str) -> Any:
        return self._data.get(key, False)

    def gettext(self, text: str) -> str:
        return _unescape(self._data.get(text, text))

    def get(self, key: str, lang: str = "en") -> str:
        return self._data.get(key, key)

    def getdict(self, key: str, **kwargs) -> dict:
        base = self._data.get(key, key)
        return {"en": _fmt(base, kwargs)}

    @property
    def raw_data(self) -> dict:
        return {"en": self._data}


def _fmt(text: str, kwargs: dict) -> str:
    for k, v in kwargs.items():
        text = text.replace(f"{{{k}}}", str(v))
    return text


def _unescape(value: Any) -> Any:
    """Replace literal '\\n' escapes with real newlines in string values."""
    if isinstance(value, str):
        return value.replace("\\n", "\n")
    return value


_translator_stub = _TranslatorStub()


class _CallableStringsDict(dict):
    def __call__(self, key: str, _=None) -> str:
        return _unescape(self.get(key, key))


class _StringsShim:
    def __init__(self, mod, translator=None):
        self._mod = mod
        self._translator = translator
        self._base = getattr(mod, "strings", {})
        self.external_strings: dict = {}

    def get(self, key: str, lang: str | None = None) -> str:
        return self[key]

    def _raw_value(self, key: str):
        if key in self.external_strings:
            return self.external_strings[key]
        if self._translator is not None:
            try:
                lang = getattr(self._translator, "_lang", "en")
                lang_dict = getattr(self._mod, f"strings_{lang}", {})
                if isinstance(lang_dict, dict) and key in lang_dict:
                    return lang_dict[key]
            except Exception:
                pass
        return self._base.get(key)

    def _group_value(self, key: str):
        direct = self._raw_value(key)
        if isinstance(direct, dict):
            return direct

        out: dict[str, str] = {}
        sources: list[dict] = []
        if isinstance(self.external_strings, dict):
            sources.append(self.external_strings)

        if self._translator is not None:
            try:
                lang = getattr(self._translator, "_lang", "en")
                lang_dict = getattr(self._mod, f"strings_{lang}", {})
                if isinstance(lang_dict, dict):
                    sources.append(lang_dict)
                if "-" in lang:
                    short_lang = lang.split("-", 1)[0]
                    short_dict = getattr(self._mod, f"strings_{short_lang}", {})
                    if isinstance(short_dict, dict):
                        sources.append(short_dict)
            except Exception:
                pass

        if isinstance(self._base, dict):
            sources.append(self._base)

        prefix = f"{key}_"
        for src in sources:
            if key in src and isinstance(src[key], dict):
                return src[key]
            for src_key, src_val in src.items():
                if (
                    isinstance(src_key, str)
                    and src_key.startswith(prefix)
                    and isinstance(src_val, str)
                ):
                    out[src_key[len(prefix) :]] = src_val

        return out or None

    def __getitem__(self, key: str) -> str:
        value = self._raw_value(key)
        if isinstance(value, str):
            return _unescape(value)
        if isinstance(value, dict):
            lang = (
                getattr(self._translator, "_lang", "en") if self._translator else "en"
            )
            preferred = [lang]
            if "-" in lang:
                preferred.append(lang.split("-", 1)[0])
            preferred.extend(["en", "ru"])
            for candidate in preferred:
                v = value.get(candidate)
                if isinstance(v, str) and v:
                    return _unescape(v)
            for v in value.values():
                if isinstance(v, str) and v:
                    return _unescape(v)
        grouped = self._group_value(key)
        if grouped is not None:
            return grouped
        return f"Unknown strings: {key}"

    def __call__(self, key: str, _=None):
        value = self._raw_value(key)
        if value is not None:
            return _unescape(value)
        grouped = self._group_value(key)
        if grouped is not None:
            return grouped
        return f"Unknown strings: {key}"

    def __iter__(self):
        return iter(self._base)


def _serialize_pointer_item(item: Any) -> Any:
    if hasattr(item, "_asdict"):
        return item._asdict()
    return item


class _PointerList(list):
    def __init__(self, setter: Callable[[list], None], initial=None):
        from .proxies import _wrap_nested

        self._setter = setter
        super().__init__(_wrap_nested(item, self._save) for item in (initial or []))

    @property
    def data(self) -> list:
        from .proxies import _unwrap_nested

        return _unwrap_nested(self)

    @data.setter
    def data(self, value: list):
        from .proxies import _wrap_nested

        list.clear(self)
        list.extend(self, (_wrap_nested(item, self._save) for item in value))
        self._save()

    def _save(self) -> None:
        from .proxies import _unwrap_nested

        self._setter([_serialize_pointer_item(_unwrap_nested(item)) for item in self])

    def append(self, value: Any):
        from .proxies import _wrap_nested

        super().append(_wrap_nested(value, self._save))
        self._save()

    def extend(self, value):
        from .proxies import _wrap_nested

        super().extend(_wrap_nested(item, self._save) for item in value)
        self._save()

    def insert(self, index: int, value: Any):
        from .proxies import _wrap_nested

        super().insert(index, _wrap_nested(value, self._save))
        self._save()

    def remove(self, value: Any):
        super().remove(value)
        self._save()

    def pop(self, index: int = -1):
        value = super().pop(index)
        self._save()
        return value

    def clear(self):
        super().clear()
        self._save()

    def sort(self, *args, **kwargs):
        super().sort(*args, **kwargs)
        self._save()

    def reverse(self):
        super().reverse()
        self._save()

    def __setitem__(self, index, value):
        from .proxies import _wrap_nested

        if isinstance(index, slice):
            super().__setitem__(index, [_wrap_nested(item, self._save) for item in value])
        else:
            super().__setitem__(index, _wrap_nested(value, self._save))
        self._save()

    def __delitem__(self, index):
        super().__delitem__(index)
        self._save()

    def __iadd__(self, other):
        from .proxies import _wrap_nested

        result = super().__iadd__(_wrap_nested(item, self._save) for item in other)
        self._save()
        return result

    def __imul__(self, count):
        result = super().__imul__(count)
        self._save()
        return result

    def tolist(self) -> list:
        from .proxies import _unwrap_nested

        return _unwrap_nested(self)


class _PointerDict(dict):
    def __init__(self, setter: Callable[[dict], None], initial=None):
        from .proxies import _wrap_nested

        self._setter = setter
        super().__init__(
            {k: _wrap_nested(v, self._save) for k, v in (initial or {}).items()}
        )

    @property
    def data(self) -> dict:
        from .proxies import _unwrap_nested

        return _unwrap_nested(self)

    @data.setter
    def data(self, value: dict):
        from .proxies import _wrap_nested

        dict.clear(self)
        dict.update(self, {k: _wrap_nested(v, self._save) for k, v in value.items()})
        self._save()

    def _save(self) -> None:
        from .proxies import _unwrap_nested

        self._setter(
            {
                key: _serialize_pointer_item(_unwrap_nested(value))
                for key, value in dict.items(self)
            }
        )

    def __setitem__(self, key, value):
        from .proxies import _wrap_nested

        super().__setitem__(key, _wrap_nested(value, self._save))
        self._save()

    def __delitem__(self, key):
        super().__delitem__(key)
        self._save()

    def __ior__(self, other):
        from .proxies import _wrap_nested

        if isinstance(other, dict):
            wrapped = {k: _wrap_nested(v, self._save) for k, v in other.items()}
        else:
            wrapped = [(k, _wrap_nested(v, self._save)) for k, v in other]
        result = super().__ior__(wrapped)
        self._save()
        return result

    def update(self, *args, **kwargs):
        from .proxies import _wrap_nested

        merged = dict(*args, **kwargs)
        super().update({k: _wrap_nested(v, self._save) for k, v in merged.items()})
        self._save()

    def setdefault(self, key, default=None):
        from .proxies import _wrap_nested

        existed = key in self
        wrapped = _wrap_nested(default, self._save) if not existed else None
        value = super().setdefault(key, wrapped)
        if not existed:
            self._save()
        return value

    def pop(self, key, *args):
        existed = key in self
        value = super().pop(key, *args)
        if existed:
            self._save()
        return value

    def popitem(self):
        value = super().popitem()
        self._save()
        return value

    def clear(self):
        super().clear()
        self._save()

    def todict(self) -> dict:
        from .proxies import _unwrap_nested

        return _unwrap_nested(self)


class _NamedTupleMiddlewareList:
    def __init__(self, pointer: _PointerList, item_type):
        self._pointer = pointer
        self._item_type = item_type

    def _serialize(self, item: Any) -> Any:
        return _serialize_pointer_item(item)

    def _deserialize(self, item: Any) -> Any:
        if isinstance(item, self._item_type):
            return item
        if isinstance(item, dict):
            return self._item_type(**item)
        return item

    @property
    def data(self) -> list:
        return [self._deserialize(item) for item in self._pointer.data]

    @data.setter
    def data(self, value: list):
        self._pointer.data = [self._serialize(item) for item in value]

    def append(self, item: Any):
        self._pointer.append(self._serialize(item))

    def extend(self, items):
        self._pointer.extend([self._serialize(item) for item in items])

    def remove(self, item: Any):
        self._pointer.remove(self._serialize(item))

    def pop(self, index: int = -1):
        return self._deserialize(self._pointer.pop(index))

    def clear(self):
        self._pointer.clear()

    def tolist(self) -> list:
        return [self._deserialize(item) for item in self._pointer]

    def __iter__(self):
        return (self._deserialize(item) for item in self._pointer)

    def __len__(self) -> int:
        return len(self._pointer)

    def __contains__(self, item: Any) -> bool:
        return self._serialize(item) in self._pointer

    def __getitem__(self, index):
        return self._deserialize(self._pointer[index])

    def __setitem__(self, index, value):
        self._pointer[index] = self._serialize(value)


class _NamedTupleMiddlewareDict:
    def __init__(self, pointer: _PointerDict, item_type):
        self._pointer = pointer
        self._item_type = item_type

    def _serialize(self, item: Any) -> Any:
        return _serialize_pointer_item(item)

    def _deserialize(self, item: Any) -> Any:
        if isinstance(item, self._item_type):
            return item
        if isinstance(item, dict):
            return self._item_type(**item)
        return item

    @property
    def data(self) -> dict:
        return {
            key: self._deserialize(value) for key, value in self._pointer.data.items()
        }

    @data.setter
    def data(self, value: dict):
        self._pointer.data = {key: self._serialize(item) for key, item in value.items()}

    def todict(self) -> dict:
        return {key: self._deserialize(value) for key, value in self._pointer.items()}

    def get(self, key, default=None):
        if key not in self._pointer:
            return default
        return self._deserialize(self._pointer[key])

    def setdefault(self, key, default=None):
        if key in self._pointer:
            return self._deserialize(self._pointer[key])
        self._pointer[key] = self._serialize(default)
        return default

    def pop(self, key, default=None):
        if key not in self._pointer:
            return default
        return self._deserialize(self._pointer.pop(key))

    def clear(self):
        self._pointer.clear()

    def items(self):
        return ((key, self._deserialize(value)) for key, value in self._pointer.items())

    def keys(self):
        return self._pointer.keys()

    def values(self):
        return (self._deserialize(value) for value in self._pointer.values())

    def __iter__(self):
        return iter(self._pointer)

    def __len__(self) -> int:
        return len(self._pointer)

    def __contains__(self, item: Any) -> bool:
        return item in self._pointer

    def __getitem__(self, key):
        return self._deserialize(self._pointer[key])

    def __setitem__(self, key, value):
        self._pointer[key] = self._serialize(value)

    def __delitem__(self, key):
        del self._pointer[key]


class _ModuleDbBucket(dict):
    def __init__(self, facade: _KernelDbFacade, owner: str, initial=None):
        self._facade = facade
        self._owner = owner
        super().__init__(initial or {})

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self._facade.set(self._owner, key, value)

    def __delitem__(self, key):
        super().__delitem__(key)
        self._facade.delete(self._owner, key)

    def clear(self):
        for key in list(self):
            del self[key]

    def update(self, *args, **kwargs):
        for key, value in dict(*args, **kwargs).items():
            self[key] = value

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]

    def pop(self, key, default=None):
        if key in self:
            value = super().pop(key)
            self._facade.delete(self._owner, key)
            return value
        return default


class _KernelDbFacade:
    def __init__(self, kernel):
        self._kernel = kernel
        self._mem: dict[str, Any] = {}

    def _mem_key(self, owner: str, key: str) -> str:
        return f"{owner}:{key}"

    def _read_owner_values(self, owner: str) -> dict:
        result = {
            key.split(":", maxsplit=1)[1]: value
            for key, value in self._mem.items()
            if key.startswith(f"{owner}:")
        }

        db_manager = getattr(self._kernel, "db_manager", None)
        if db_manager is None or not hasattr(db_manager, "_resolve_db_file"):
            return result

        proxy = DbProxy(self._kernel, owner)
        try:
            conn = sqlite3.connect(db_manager._resolve_db_file())
            try:
                rows = conn.execute(
                    "SELECT key, value FROM module_data WHERE module = ?",
                    (owner,),
                ).fetchall()
            finally:
                conn.close()
        except Exception:
            return result

        for key, raw_value in rows:
            if key not in result:
                result[key] = proxy._coerce_value(raw_value)
        return result

    def get(self, owner: str, key: str, default=None):
        mk = self._mem_key(owner, key)
        if mk in self._mem:
            return self._mem[mk]
        proxy = DbProxy(self._kernel, owner)
        result = proxy._read_persistent(owner, key, default)
        if result is not default:
            self._mem[mk] = result
        return result

    def set(self, owner: str, key: str, value) -> bool:
        self._mem[self._mem_key(owner, key)] = value
        if hasattr(self._kernel, "db_set"):
            try:
                asyncio.get_event_loop().create_task(
                    self._kernel.db_set(owner, key, value)
                )
            except Exception:
                pass
        return True

    def delete(self, owner: str, key: str) -> bool:
        self._mem.pop(self._mem_key(owner, key), None)
        if hasattr(self._kernel, "db_delete"):
            try:
                asyncio.get_event_loop().create_task(self._kernel.db_delete(owner, key))
            except Exception:
                pass
        return True

    def __getitem__(self, owner: str):
        return _ModuleDbBucket(self, owner, self._read_owner_values(owner))

    def __setitem__(self, owner: str, value):
        if not isinstance(value, dict):
            raise TypeError("module database bucket must be a dict")
        bucket = self[owner]
        bucket.clear()
        bucket.update(value)

    def setdefault(self, owner: str, default=None):
        values = self._read_owner_values(owner)
        if not values and isinstance(default, dict):
            for key, value in default.items():
                self.set(owner, key, value)
            values = dict(default)
        return _ModuleDbBucket(self, owner, values)

    def pointer(self, owner: str, key: str, default=None, item_type=None):
        value = self.get(owner, key, default)
        if isinstance(value, list):
            pointer = _PointerList(lambda saved: self.set(owner, key, saved), value)
            return (
                _NamedTupleMiddlewareList(pointer, item_type) if item_type else pointer
            )
        if isinstance(value, dict):
            pointer = _PointerDict(lambda saved: self.set(owner, key, saved), value)
            return (
                _NamedTupleMiddlewareDict(pointer, item_type) if item_type else pointer
            )
        self.set(owner, key, value)
        return value

    def save(self) -> bool:
        return True

    def keys(self):
        values = set(DbProxy(self._kernel, "__kernel__")._read_all_modules())
        values.update(key.split(":", maxsplit=1)[0] for key in self._mem)
        return list(values)


class _CompatTranslatorFacade:
    async def load_module_translations(self, pack_url: str):
        del pack_url
        return {}


class _CompatSecurityManager:
    def __init__(self, client):
        self._client = client
        self.any_admin = False
        self.default = 1
        self.owner = (
            [getattr(client, "tg_id", 0)] if getattr(client, "tg_id", None) else []
        )
        self.sudo = []
        self.support = []
        self.tsec_chat = []
        self.tsec_user = []
        self.all_users = list(self.owner)
        self._sgroups = {}

    def apply_sgroups(self, sgroups: dict):
        self._sgroups = dict(sgroups or {})

    async def check(self, **kwargs) -> bool:
        del kwargs
        return True

    def get_flags(self, obj) -> int:
        return getattr(obj, "security", 0)

    def add_rule(
        self, target_type: str, target, rule: str, duration: int | None = None
    ):
        store = self.tsec_user if target_type == "user" else self.tsec_chat
        store.append(
            {
                "target_type": target_type,
                "target": getattr(target, "id", target),
                "rule": rule,
                "expires": time.time() + duration if duration else 0,
            }
        )
        return True

    def remove_rule(self, target_type: str, target, rule: str | None = None):
        store = self.tsec_user if target_type == "user" else self.tsec_chat
        target_id = getattr(target, "id", target)
        for item in list(store):
            if item.get("target") != target_id:
                continue
            if rule is not None and item.get("rule") != rule:
                continue
            store.remove(item)
        return True

    def remove_rules(self, target_type: str, target):
        return self.remove_rule(target_type, target)


class DbProxy:
    def __init__(self, kernel, module_name: str):
        self._kernel = kernel
        self._module_name = module_name
        self._mem: dict[str, Any] = {}

    def _mem_key(self, module: str, key: str) -> str:
        return f"{module}:{key}"

    def _schedule_write(self, module: str, key: str, value: Any) -> None:
        if not getattr(self._kernel, "db_manager", None):
            return

        async def _write():
            try:
                await self._kernel.db_set(module, key, value)
            except Exception as e:
                self._kernel.logger.warning(
                    f"[hikka_compat] DbProxy write failed "
                    f"({module}.{DatabaseManager.mask_key(key)}): {e}"
                )

        try:
            asyncio.get_event_loop().create_task(_write())
        except RuntimeError:
            pass

    def _coerce_value(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if not stripped:
            return value
        with contextlib.suppress(json.JSONDecodeError, TypeError, ValueError):
            return json.loads(stripped)
        with contextlib.suppress(SyntaxError, TypeError, ValueError):
            return ast.literal_eval(stripped)
        return value

    def _coerce_to_default_shape(self, value: Any, default: Any) -> Any:
        if default is None:
            return value
        if isinstance(default, list):
            if isinstance(value, list):
                return value
            if isinstance(value, (tuple, set)):
                return list(value)
            if value in (None, "", {}):
                return list(default)
            return [value]
        if isinstance(default, dict):
            if isinstance(value, dict):
                return value
            return dict(default)
        return value

    def _read_persistent(self, module: str, key: str, default: Any = None) -> Any:
        db_manager = getattr(self._kernel, "db_manager", None)
        if db_manager is None or not hasattr(db_manager, "_resolve_db_file"):
            return default

        try:
            conn = sqlite3.connect(db_manager._resolve_db_file())
            try:
                size_row = conn.execute(
                    "SELECT LENGTH(value) FROM module_data WHERE module = ? AND key = ?",
                    (module, key),
                ).fetchone()
                if not size_row:
                    return default
                value_size = size_row[0] or 0
                if value_size > DatabaseManager._MAX_VALUE_BYTES:
                    self._kernel.logger.warning(
                        "[hikka_compat] DbProxy oversized value skipped on read: "
                        "%s.%s size=%d",
                        module,
                        DatabaseManager.mask_key(key),
                        value_size,
                    )
                    return default
                row = conn.execute(
                    "SELECT value FROM module_data WHERE module = ? AND key = ?",
                    (module, key),
                ).fetchone()
            finally:
                conn.close()
        except Exception as e:
            self._kernel.logger.warning(
                f"[hikka_compat] DbProxy read failed "
                f"({module}.{DatabaseManager.mask_key(key)}): {e}"
            )
            return default

        return self._coerce_value(row[0]) if row else default

    def _read_all_modules(self) -> list[str]:
        db_manager = getattr(self._kernel, "db_manager", None)
        if db_manager is None or not hasattr(db_manager, "_resolve_db_file"):
            return []

        try:
            conn = sqlite3.connect(db_manager._resolve_db_file())
            try:
                rows = conn.execute(
                    "SELECT DISTINCT module FROM module_data ORDER BY module"
                ).fetchall()
            finally:
                conn.close()
        except Exception:
            return []

        return [row[0] for row in rows if row and row[0]]

    def _resolve_get_args(self, args, default=None):
        if len(args) == 1:
            return self._module_name, args[0], default
        if len(args) == 2:
            return self._module_name, args[0], args[1]
        if len(args) >= 3:
            return args[0], args[1], args[2]
        raise TypeError("get() missing required arguments")

    def _resolve_set_args(self, args):
        if len(args) == 2:
            return self._module_name, args[0], args[1]
        if len(args) >= 3:
            return args[0], args[1], args[2]
        raise TypeError("set() missing required arguments")

    def set(self, *args) -> None:
        module, key, value = self._resolve_set_args(args)
        try:
            value_size = len(str(value).encode("utf-8", errors="replace"))
        except Exception:
            value_size = 0
        if value_size > DatabaseManager._MAX_VALUE_BYTES:
            self._kernel.logger.warning(
                "[hikka_compat] DbProxy oversized value skipped: %s.%s size=%d",
                module,
                DatabaseManager.mask_key(key),
                value_size,
            )
            return
        self._mem[self._mem_key(module, key)] = value
        self._schedule_write(module, key, value)

    def delete(self, module: str, key: str) -> bool:
        self._mem.pop(self._mem_key(module, key), None)
        if hasattr(self._kernel, "db_delete"):
            try:
                asyncio.get_event_loop().create_task(
                    self._kernel.db_delete(module, key)
                )
            except Exception:
                pass
        return True

    def get(self, *args, default: Any = None) -> Any:
        module, key, default = self._resolve_get_args(args, default)
        mk = self._mem_key(module, key)
        if mk in self._mem:
            return self._coerce_to_default_shape(self._mem[mk], default)
        result = self._read_persistent(module, key, default)
        if result is not default:
            self._mem[mk] = result
        return self._coerce_to_default_shape(result, default)

    def __getitem__(self, module: str):
        return _ModuleDbBucket(self, module, self._read_module_values(module))

    def __setitem__(self, module: str, value):
        if not isinstance(value, dict):
            raise TypeError("module database bucket must be a dict")
        bucket = self[module]
        bucket.clear()
        bucket.update(value)

    def setdefault(self, module: str, default=None):
        values = self._read_module_values(module)
        if not values and isinstance(default, dict):
            for key, value in default.items():
                self.set(module, key, value)
            values = dict(default)
        return _ModuleDbBucket(self, module, values)

    def _read_module_values(self, module: str) -> dict:
        result = {
            key.split(":", maxsplit=1)[1]: value
            for key, value in self._mem.items()
            if key.startswith(f"{module}:")
        }

        db_manager = getattr(self._kernel, "db_manager", None)
        if db_manager is None or not hasattr(db_manager, "_resolve_db_file"):
            return result

        try:
            conn = sqlite3.connect(db_manager._resolve_db_file())
            try:
                rows = conn.execute(
                    "SELECT key, value FROM module_data WHERE module = ?",
                    (module,),
                ).fetchall()
            finally:
                conn.close()
        except Exception:
            return result

        for key, raw_value in rows:
            if key not in result:
                result[key] = self._coerce_value(raw_value)
        return result

    def keys(self):
        values = set(self._read_all_modules())
        values.update(key.split(":", maxsplit=1)[0] for key in self._mem)
        return list(values)

    def clear(self, module: str | None = None) -> bool:
        if module is None:
            prefix = f"{self._module_name}:"
            for key in list(self._mem):
                if key.startswith(prefix):
                    self._mem.pop(key, None)
            return True

        if ":" in str(module):
            self._mem.pop(module, None)
            return True

        prefix = f"{module}:"
        for key in list(self._mem):
            if key.startswith(prefix):
                self._mem.pop(key, None)
        return True

    def update(self, *args, **kwargs) -> bool:
        if len(args) == 2 and isinstance(args[1], dict):
            module, values = args
            for key, value in (values or {}).items():
                self.set(module, key, value)
            return True

        if len(args) == 1 and isinstance(args[0], dict):
            for module, values in args[0].items():
                if isinstance(values, dict):
                    self.update(module, values)
                else:
                    self.set(module, "__value__", values)
            return True

        for module, values in kwargs.items():
            if isinstance(values, dict):
                self.update(module, values)
            else:
                self.set(module, "__value__", values)
        return True

    def save(self) -> bool:
        return True

    def process_db_autofix(self, db_data=None) -> Any:
        return db_data if db_data is not None else True

    def __contains__(self, key: str) -> bool:
        return self._mem_key(self._module_name, key) in self._mem or key in self.keys()

    def __getitem__(self, key: str) -> Any:
        value = self.get(key)
        if value is not None:
            return value
        return _ModuleDbBucket(self, key, self._read_module_values(key))

    def __setitem__(self, key: str, value: Any) -> None:
        if isinstance(value, dict):
            bucket = _ModuleDbBucket(self, key, self._read_module_values(key))
            bucket.clear()
            bucket.update(value)
            return
        self.set(key, value)

    def __delitem__(self, key: str) -> None:
        if self._mem_key(self._module_name, key) in self._mem:
            self._mem.pop(self._mem_key(self._module_name, key), None)
            return
        bucket = _ModuleDbBucket(self, key, self._read_module_values(key))
        bucket.clear()

    async def async_get(self, module: str, key: str, default: Any = None) -> Any:
        mk = self._mem_key(module, key)
        if mk in self._mem:
            return self._mem[mk]
        try:
            result = await self._kernel.db_get(module, key)
            if result is not None:
                result = self._coerce_value(result)
                self._mem[mk] = result
                return result
        except Exception as e:
            self._kernel.logger.warning(
                f"[hikka_compat] DbProxy async_get failed ({module}.{key}): {e}"
            )
        return default

    async def async_set(self, module: str, key: str, value: Any) -> None:
        self._mem[self._mem_key(module, key)] = value
        try:
            await self._kernel.db_set(module, key, value)
        except Exception as e:
            self._kernel.logger.warning(
                f"[hikka_compat] DbProxy async_set failed ({module}.{key}): {e}"
            )

    async def preload(self, module: str, *keys: str) -> None:
        for key in keys:
            await self.async_get(module, key)

    def pointer(self, *args, item_type=None, default=None):
        module, key, default = self._resolve_get_args(args, default)
        value = self.get(module, key, default)
        if isinstance(value, list):
            pointer = _PointerList(lambda saved: self.set(module, key, saved), value)
            return (
                _NamedTupleMiddlewareList(pointer, item_type) if item_type else pointer
            )
        if isinstance(value, dict):
            pointer = _PointerDict(lambda saved: self.set(module, key, saved), value)
            return (
                _NamedTupleMiddlewareDict(pointer, item_type) if item_type else pointer
            )
        self.set(module, key, value)
        return value


async def _maybe_await(result):
    if asyncio.iscoroutine(result):
        return await result
    return result


def _rand_token(length: int = 30) -> str:
    return uuid.uuid4().hex[: max(8, int(length))]


def _normalize_source_url(url: str) -> str:
    if not isinstance(url, str):
        return url
    return re.sub(
        r"(https://raw\.githubusercontent\.com/[^/]+/[^/]+)/refs/heads/([^/]+)/",
        r"\1/\2/",
        url,
    )


def _ensure_heroku_libraries_package() -> str:
    """Return the fake Heroku libraries package name, creating it if needed."""

    pkg_name = "heroku"
    with contextlib.suppress(Exception):
        from .fake_package import _ensure_fake_package

        pkg_name = _ensure_fake_package()

    libraries_pkg_name = f"{pkg_name}.libraries"
    libraries_pkg = sys.modules.get(libraries_pkg_name)
    if libraries_pkg is None:
        libraries_pkg = types.ModuleType(libraries_pkg_name)
        libraries_pkg.__path__ = []
        libraries_pkg.__package__ = libraries_pkg_name
        libraries_pkg.__spec__ = importlib.util.spec_from_loader(
            libraries_pkg_name,
            loader=None,
        )
        sys.modules[libraries_pkg_name] = libraries_pkg

    parent = sys.modules.get(pkg_name)
    if parent is not None:
        parent.libraries = libraries_pkg

    return libraries_pkg_name


def _coerce_config_dict(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    if isinstance(raw, str):
        with contextlib.suppress(json.JSONDecodeError, TypeError, ValueError):
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        with contextlib.suppress(SyntaxError, ValueError):
            parsed = ast.literal_eval(raw)
            if isinstance(parsed, dict):
                return parsed
    return {}


def _library_version(lib_obj: Any) -> tuple | None:
    version = getattr(lib_obj, "version", None)
    return version if isinstance(version, tuple) else None


def _replace_library_references(
    kernel, old_lib: Any, new_lib: Any, libraries: list
) -> None:
    for index, item in enumerate(list(libraries)):
        if item is old_lib:
            libraries[index] = new_lib

    holders = [inst for _, inst in _iter_kernel_module_items(kernel)]
    holders.extend(lib for lib in libraries if lib is not new_lib)
    for holder in holders:
        with contextlib.suppress(Exception):
            attrs = vars(holder)
        if not isinstance(attrs, dict):
            continue
        for attr_name, value in list(attrs.items()):
            if value is old_lib:
                with contextlib.suppress(Exception):
                    setattr(holder, attr_name, new_lib)


def _ensure_library_registry(kernel, allmodules) -> list:
    libraries = getattr(kernel, "_hikka_compat_libraries", None)
    if not isinstance(libraries, list):
        libraries = []
        kernel._hikka_compat_libraries = libraries
    if hasattr(allmodules, "_libraries"):
        allmodules._libraries = libraries
    return libraries


def _prepare_library_object(lib_obj: Any, allmodules, source_url: str) -> None:
    lib_obj.source_url = str(source_url).strip("/")
    lib_obj.allmodules = allmodules
    lib_obj.internal_init()


def _find_existing_library(libraries: list, lib_obj: Any) -> Any | None:
    return next(
        (lib for lib in libraries if getattr(lib, "name", None) == lib_obj.name),
        None,
    )


def _should_keep_existing_library(existing: Any, lib_obj: Any) -> bool:
    old_version = _library_version(existing)
    new_version = _library_version(lib_obj)
    return (old_version is None and new_version is None) or (
        old_version is not None
        and new_version is not None
        and old_version >= new_version
    )


async def _run_library_init(lib_obj: Any) -> None:
    init_method = getattr(lib_obj, "init", None)
    if not hasattr(lib_obj, "init"):
        return
    if not callable(init_method):
        raise ValueError("Library init() must be callable")
    try:
        await _maybe_await(init_method())
    except Exception as e:
        raise RuntimeError("Library init() failed") from e


def _hydrate_library_config(lib_obj: Any, allmodules) -> None:
    if not hasattr(lib_obj, "config"):
        return

    from .config import LibraryConfig

    if not isinstance(lib_obj.config, LibraryConfig):
        raise RuntimeError("Library config must be a `LibraryConfig` instance")

    saved = _coerce_config_dict(
        allmodules.db.get(lib_obj.__class__.__name__, "__config__", {})
    )
    for option in lib_obj.config:
        value = (
            saved[option]
            if option in saved
            else os.environ.get(f"{lib_obj.__class__.__name__}.{option}")
            or lib_obj.config.getdef(option)
        )
        with contextlib.suppress(Exception):
            lib_obj.config.set_no_raise(option, value, mark=False)


def _install_library_compat_shims(lib_obj: Any) -> None:
    if hasattr(lib_obj, "strings"):
        lib_obj.strings = _StringsShim(lib_obj, _translator_stub)
    lib_obj.translator = _translator_stub


async def _finalize_library_registration(
    kernel, libraries: list, existing: Any | None, lib_obj: Any
) -> Any:
    if existing is not None:
        on_update = getattr(existing, "on_lib_update", None)
        if callable(on_update):
            await _maybe_await(on_update(lib_obj))
        _replace_library_references(kernel, existing, lib_obj, libraries)
        return lib_obj

    libraries.append(lib_obj)
    return lib_obj


async def _register_library_object(
    kernel,
    allmodules,
    lib_obj: Any,
    source_url: str,
    *,
    require_lib_suffix: bool = True,
) -> Any:
    """Register a Heroku/Hikka loader.Library instance in the compat registry."""

    class_name = lib_obj.__class__.__name__
    if require_lib_suffix and not class_name.endswith("Lib"):
        raise ImportError(
            f"Invalid library. Classname {class_name} does not end with 'Lib'"
        )

    libraries = _ensure_library_registry(kernel, allmodules)
    _prepare_library_object(lib_obj, allmodules, source_url)

    existing = _find_existing_library(libraries, lib_obj)
    if existing is not None and _should_keep_existing_library(existing, lib_obj):
        return existing

    await _run_library_init(lib_obj)
    _hydrate_library_config(lib_obj, allmodules)
    _install_library_compat_shims(lib_obj)
    return await _finalize_library_registration(kernel, libraries, existing, lib_obj)


def _iter_kernel_module_items(kernel):
    seen: set[int] = set()
    for mapping_name in ("loaded_modules", "system_modules"):
        mapping = getattr(kernel, mapping_name, {}) or {}
        for key, inst in mapping.items():
            marker = id(inst)
            if marker in seen:
                continue
            seen.add(marker)
            yield key, inst


def _module_matches_name(key: str, inst, lowered: str) -> bool:
    if str(key).lower() == lowered:
        return True

    for candidate in (
        getattr(inst, "name", None),
        getattr(getattr(inst, "__class__", None), "name", None),
    ):
        if candidate is not None and str(candidate).lower() == lowered:
            return True

    raw_strings = {}
    with contextlib.suppress(Exception):
        attrs = vars(inst)
        if isinstance(attrs, dict):
            raw_strings = attrs.get("strings", raw_strings)
    if not raw_strings:
        raw_strings = getattr(type(inst), "__dict__", {}).get("strings", {})
    if callable(raw_strings):
        raw_name = str(raw_strings("name", None) or "").lower()
    elif isinstance(raw_strings, dict):
        raw_name = str(raw_strings.get("name", "")).lower()
    else:
        raw_name = ""
    if raw_name == lowered:
        return True

    class_name = getattr(getattr(inst, "__class__", None), "__name__", "")
    return str(class_name).lower() == lowered


def _instance_owner_names(instance, module_name: str | None = None) -> list[str]:
    names = []
    raw_strings = getattr(type(instance), "__dict__", {}).get("strings", {})
    display_name = raw_strings.get("name") if isinstance(raw_strings, dict) else None
    for candidate in (
        getattr(instance, "_db_owner", None),
        getattr(getattr(instance, "__class__", None), "__name__", None),
        module_name,
        display_name,
    ):
        if candidate is None:
            continue
        candidate = str(candidate).strip()
        if candidate and candidate not in names:
            names.append(candidate)
    return names


def _find_kernel_module(kernel, name: str):
    lowered = str(name).lower()
    for key, inst in _iter_kernel_module_items(kernel):
        if _module_matches_name(key, inst, lowered):
            return key, inst
    return None, None


class _CompatRemoteStorage:
    def __init__(self, kernel):
        _remember_raw_kernel(self, kernel)
        self._kernel = CompatKernelProxy(kernel, module_name="loader")

    async def fetch(self, url: str, auth: str | None = None) -> str:
        url = _normalize_source_url(str(url))
        kernel = _get_raw_kernel(self)
        session = getattr(kernel, "session", None)
        own_session = session is None or getattr(session, "closed", False)
        if own_session:
            session = aiohttp.ClientSession()

        kwargs = {}
        if auth and ":" in auth:
            user, password = auth.split(":", 1)
            kwargs["auth"] = aiohttp.BasicAuth(user, password)

        try:
            async with session.get(url, **kwargs) as response:
                response.raise_for_status()
                return await response.text()
        finally:
            if own_session:
                await session.close()

    async def preload(self, *_args, **_kwargs):
        return None


def _call_compat_loader(proxy, method_name: str, *args, **kwargs):
    kernel = _get_raw_kernel(proxy)
    loader = getattr(kernel, "_loader", None)
    method = getattr(loader, method_name, None)
    if not callable(method):
        raise AttributeError(method_name)
    return method(*args, **kwargs)


class _CompatLoaderProxy:
    def __init__(self, kernel, module=None):
        _remember_raw_kernel(self, kernel)
        self._kernel = CompatKernelProxy(kernel, module_name="loader")
        self._module = module
        self._storage = getattr(module, "_storage", None) or _CompatRemoteStorage(
            kernel
        )
        existing_config = getattr(module, "config", None)
        if isinstance(existing_config, dict):
            self.config = existing_config
        else:
            self.config = {
                "basic_auth": getattr(kernel, "config", {}).get("basic_auth", "")
            }
        self.fully_loaded = True
        self.allmodules = getattr(kernel, "_hikka_compat_allmodules_proxy", None)
        if self.allmodules is None:
            self.allmodules = _AllModulesStub(kernel)
            kernel._hikka_compat_allmodules_proxy = self.allmodules

    def __getattr__(self, name: str):
        if self._module is not None and hasattr(self._module, name):
            return getattr(self._module, name)
        raise AttributeError(name)

    def _sanitize_module_name(self, module_name):
        return _call_compat_loader(self, "_sanitize_module_name", module_name)

    def _parse_module_name_from_code(self, code: str):
        return _call_compat_loader(self, "_parse_module_name_from_code", code)

    def get_module_path(self, module_name: str) -> str:
        return _call_compat_loader(self, "get_module_path", module_name)

    def get_user_module_install_path(self, module_name: str) -> str:
        return _call_compat_loader(self, "get_user_module_install_path", module_name)

    def parse_requires(self, code: str) -> list:
        return _call_compat_loader(self, "parse_requires", code)

    def remove_module_aliases(self, module_name: str, commands_removed=None) -> None:
        return _call_compat_loader(
            self, "remove_module_aliases", module_name, commands_removed
        )

    async def pre_install_requirements(self, code: str, module_name: str) -> None:
        return await _call_compat_loader(
            self, "pre_install_requirements", code, module_name
        )

    async def load_module_from_file(
        self,
        file_path: str,
        module_name: str | None,
        is_system: bool = False,
        is_reload: bool = False,
        **kwargs,
    ):
        if is_system or kwargs.get("system_token") is not None:
            logger.warning(
                "[hikka_compat] denied system trust request for module %s",
                module_name,
            )
        return await _call_compat_loader(
            self, "load_module_from_file", file_path, module_name, False, is_reload
        )

    async def load_module(
        self,
        path: str,
        module_name: str,
        *args,
        origin: str = "",
        save_fs: bool = True,
        is_system: bool = False,
        **kwargs,
    ):
        kernel = _get_raw_kernel(self)
        loader = getattr(kernel, "_loader", None)
        if loader is not None and hasattr(loader, "load_module_from_file"):
            if is_system:
                logger.warning(
                    "[hikka_compat] denied system trust request for module %s",
                    module_name,
                )
            return await loader.load_module_from_file(path, module_name, False)
        return (False, "Loader not available")

    async def install_packages(self, packages) -> bool:
        logger.warning(
            "[hikka_compat] install_packages() is not supported on this platform: %s",
            packages,
        )
        return False

    def update_modules_in_db(self):
        return False


class _BotProxy:
    def __init__(self, inline_proxy: InlineProxy):
        self._inline_proxy = inline_proxy

    @property
    def _client(self):
        from ..kernel_proxy import ClientProxy

        k = self._inline_proxy._kernel
        bc = getattr(k, "bot_client", None)
        if bc:
            return ClientProxy(bc, module_name="inline_bot")
            return _make_hikka_client_proxy(k, "inline_bot")

    @property
    def id(self) -> int | None:
        return self._inline_proxy.bot_id

    @property
    def username(self) -> str | None:
        return self._inline_proxy.bot_username

    async def __call__(self, value):
        return await _maybe_await(value)

    def __getattr__(self, name: str):
        client = self._client
        if client is None:
            raise AttributeError(name)
        return getattr(client, name)

    async def get_me(self):
        kernel = self._inline_proxy._kernel
        bot_client = getattr(kernel, "bot_client", None)
        if bot_client and hasattr(bot_client, "get_me"):
            with contextlib.suppress(Exception):
                return await bot_client.get_me()

        username = self.username
        bot_id = self.id
        if username or bot_id:
            return types.SimpleNamespace(
                id=bot_id,
                username=username,
                first_name=username or "inline_bot",
                bot=True,
            )

        return types.SimpleNamespace(
            id=bot_id,
            username=username,
            first_name="inline_bot",
            bot=True,
        )

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup=None,
        disable_web_page_preview: bool = False,
        **kwargs,
    ):
        client = self._client
        if client is None or not hasattr(client, "send_message"):
            return False

        send_kwargs = {}
        buttons = self._inline_proxy._to_telethon_buttons(reply_markup)
        if buttons:
            send_kwargs["buttons"] = buttons

        # Telethon uses "link_preview"; keep "disable_web_page_preview" API for compat.
        send_kwargs["link_preview"] = not bool(disable_web_page_preview)
        send_kwargs.update(kwargs)
        return await client.send_message(chat_id, text, **send_kwargs)

    async def send_photo(self, chat_id: int, photo, caption: str = "", **kwargs):
        return await self.send_message(chat_id, caption, file=photo, **kwargs)

    async def send_document(self, chat_id: int, document, caption: str = "", **kwargs):
        return await self.send_message(chat_id, caption, file=document, **kwargs)

    def _resolve_message_target(
        self,
        *,
        chat_id: int | None = None,
        message_id: int | None = None,
        inline_message_id: str | None = None,
    ) -> tuple[int | None, int | None]:
        if chat_id is not None and message_id is not None:
            return chat_id, message_id

        if inline_message_id:
            _, unit = self._inline_proxy._find_unit(
                inline_message_id=str(inline_message_id)
            )
            if unit:
                return unit.get("chat"), unit.get("message_id")

        return chat_id, message_id

    async def edit_message_text(
        self,
        chat_id: int | None = None,
        message_id: int | None = None,
        text: str = "",
        reply_markup=None,
        inline_message_id: str | None = None,
        **kwargs,
    ):
        client = self._client
        if client is None or not hasattr(client, "edit_message"):
            return False

        chat_id, message_id = self._resolve_message_target(
            chat_id=chat_id,
            message_id=message_id,
            inline_message_id=inline_message_id,
        )
        if chat_id is None or message_id is None:
            return False
        edit_kwargs = {"parse_mode": "html"}
        buttons = self._inline_proxy._to_telethon_buttons(reply_markup)
        if buttons:
            edit_kwargs["buttons"] = buttons
        edit_kwargs.update(kwargs)
        return await client.edit_message(chat_id, message_id, text, **edit_kwargs)

    async def edit_message_reply_markup(
        self,
        chat_id: int | None = None,
        message_id: int | None = None,
        reply_markup=None,
        inline_message_id: str | None = None,
        **kwargs,
    ):
        client = self._client
        if client is None or not hasattr(client, "edit_message"):
            return False
        chat_id, message_id = self._resolve_message_target(
            chat_id=chat_id,
            message_id=message_id,
            inline_message_id=inline_message_id,
        )
        if chat_id is None or message_id is None:
            return False
        edit_kwargs = {}
        buttons = self._inline_proxy._to_telethon_buttons(reply_markup)
        if buttons:
            edit_kwargs["buttons"] = buttons
        edit_kwargs.update(kwargs)
        return await client.edit_message(chat_id, message_id, **edit_kwargs)


class InlineProxy:
    MAX_UNITS = 2048  # Soft cap; oldest entry evicted once exceeded.
    MAX_CUSTOM_MAP = 4096

    def __init__(self, kernel):
        self._kernel = kernel
        state = getattr(kernel, "_hikka_compat_inline_state", None)
        if not isinstance(state, dict):
            state = {}
            kernel._hikka_compat_inline_state = state

        state.setdefault("units", {})
        state.setdefault("custom_map", {})
        self._units: dict = state["units"]
        self._custom_map: dict = state["custom_map"]

        # Expose global storages for bridge code in other runtime layers.
        kernel._hikka_compat_inline_units = self._units
        kernel._hikka_compat_inline_custom_map = self._custom_map

        self._module = None
        self._module_name = "hikka_compat"
        self._bot_wrapper = _BotProxy(self)
        self.init_complete = bool(getattr(kernel, "bot_client", None))

        self._register_callback_handler()

    def _register_callback_handler(self):
        pass

    def _bind_module(self, module) -> None:
        self._module = module
        raw = type(module).__dict__.get("strings", {})
        self._module_name = raw.get("name", type(module).__name__)

    @property
    def bot(self):
        return self._bot_wrapper

    @property
    def _bot(self):
        return self.bot

    @property
    def bot_id(self) -> int | None:
        inline = getattr(self._kernel, "_inline", None)
        if inline is not None:
            bid = getattr(inline, "bot_id", None)
            if bid:
                return bid
        return None

    @property
    def bot_username(self) -> str | None:
        inline = getattr(self._kernel, "_inline", None)
        if inline is not None:
            uname = getattr(inline, "bot_username", None)
            if uname:
                return uname
        cfg = getattr(self._kernel, "config", None)
        if isinstance(cfg, dict):
            return cfg.get("inline_bot_username")
        if cfg is not None and hasattr(cfg, "get"):
            try:
                val = cfg.get("inline_bot_username")
                if isinstance(val, str):
                    return val
            except Exception:
                pass
        return None

    async def check_bot(self, username: str) -> bool:
        current = (self.bot_username or "").strip("@").lower()
        return bool(current and current == str(username).strip("@").lower())

    def _derive_chat_id(self, message) -> int | None:
        if message is None:
            return None
        if hasattr(message, "chat_id"):
            return getattr(message, "chat_id", None)
        if isinstance(message, int):
            return message
        return None

    def _derive_sender_id(self, message) -> int | None:
        if message is None or isinstance(message, int):
            return None

        for attr in ("sender_id", "from_id", "user_id"):
            value = getattr(message, attr, None)
            if isinstance(value, int):
                return value
            nested = getattr(value, "user_id", None)
            if isinstance(nested, int):
                return nested

        sender = getattr(message, "sender", None) or getattr(message, "from_user", None)
        sender_id = getattr(sender, "id", None)
        return sender_id if isinstance(sender_id, int) else None

    def _resolve_allow_user(
        self,
        *,
        unit_id: str | None = None,
        allow_user=None,
        always_allow=None,
    ):
        allowed: list = []

        def add(value) -> None:
            if value in (None, False):
                return
            if isinstance(value, (list, tuple, set)):
                for item in value:
                    add(item)
                return
            if value not in allowed:
                allowed.append(value)

        if unit_id and allow_user is None:
            unit = self._units.get(unit_id)
            if isinstance(unit, dict):
                add(unit.get("allow_user"))
                if always_allow is None:
                    add(unit.get("always_allow"))

        add(allow_user)
        add(always_allow)

        if not allowed:
            return None
        return allowed[0] if len(allowed) == 1 else allowed

    def _unit_id(self, kind: str = "unit") -> str:
        return f"{kind}_{_rand_token(12)}"

    def _normalize_markup(self, markup):
        from .inline_utils import _normalize_markup as _normalize_inline_markup

        return _normalize_inline_markup(markup, inline_proxy=self)

    def _register_hikka_callback_button(
        self,
        btn: dict,
        *,
        unit_id: str | None = None,
        force_me: bool | None = None,
        always_allow=None,
        allow_user=None,
        disable_security: bool | None = None,
    ) -> str | None:
        cb = btn.get("callback")
        if not callable(cb):
            return None

        cb_data = str(
            btn.get("_callback_data")
            or btn.get("callback_data")
            or btn.get("data")
            or _rand_token(30)
        )
        btn["_callback_data"] = cb_data
        btn["callback_data"] = cb_data

        raw_args = btn.get("args", ())
        if raw_args is None:
            raw_args = ()
        if not isinstance(raw_args, (list, tuple)):
            raw_args = (raw_args,)
        raw_kwargs = btn.get("kwargs", {})
        if not isinstance(raw_kwargs, dict):
            raw_kwargs = {}

        effective_unit_id = unit_id or btn.get("unit_id")
        unit = self._units.get(effective_unit_id) if effective_unit_id else None
        if isinstance(unit, dict):
            if force_me is None:
                force_me = bool(unit.get("force_me", False))
            if disable_security is None:
                disable_security = bool(unit.get("disable_security", False))
            if always_allow is None:
                always_allow = unit.get("always_allow")

        effective_force_me = bool(
            btn.get("force_me", False if force_me is None else force_me)
        )
        effective_disable_security = bool(
            btn.get(
                "disable_security",
                False if disable_security is None else disable_security,
            )
        )
        effective_allow_user = btn.get("allow_user", allow_user)
        effective_always_allow = btn.get("always_allow", always_allow)
        if effective_allow_user is None:
            effective_allow_user = self._resolve_allow_user(
                unit_id=effective_unit_id,
                allow_user=None,
                always_allow=effective_always_allow,
            )

        self._custom_map[cb_data] = {
            "handler": cb,
            "args": tuple(raw_args),
            "kwargs": dict(raw_kwargs),
            "always_allow": effective_always_allow or [],
            "allow_user": effective_allow_user,
            "force_me": effective_force_me,
            "disable_security": effective_disable_security,
            "unit_id": effective_unit_id,
            "module_name": self._module_name,
        }

        cb_map = getattr(self._kernel, "inline_callback_map", None)
        if cb_map is None:
            cb_map = {}
            self._kernel.inline_callback_map = cb_map

        unit_ttl = unit.get("ttl") if isinstance(unit, dict) else None
        ttl = (
            unit_ttl
            if unit_ttl is not None
            else getattr(self, "_current_form_ttl", 3600)
        )
        from .inline_types import InlineCall

        cb_handler = cb
        cb_args = tuple(raw_args)
        cb_kwargs = dict(raw_kwargs)

        async def _hikka_callback_wrapper(
            event,
            _h=cb_handler,
            _a=cb_args,
            _k=cb_kwargs,
            _proxy=self,
            _unit_id=effective_unit_id,
        ):
            from .inline_types import _unwrap_original_event

            raw_event = _unwrap_original_event(event)
            from_user_id = getattr(getattr(raw_event, "from_user", None), "id", None)
            if from_user_id is None:
                from_user_id = getattr(raw_event, "sender_id", None)
            inline_message_id = getattr(raw_event, "inline_message_id", None)
            message = getattr(raw_event, "message", None)
            chat_id = getattr(raw_event, "chat_id", None) or getattr(
                message, "chat_id", None
            )
            message_id = getattr(raw_event, "message_id", None) or getattr(
                message, "id", None
            )
            data_raw = getattr(raw_event, "data", b"") or b""
            data_str = (
                data_raw.decode(errors="replace")
                if isinstance(data_raw, (bytes, bytearray))
                else str(data_raw)
            )
            call_obj = InlineCall(
                data_str,
                unit_id=_unit_id or "",
                inline_proxy=_proxy,
                original_call=raw_event,
                inline_message_id=inline_message_id,
                chat_id=chat_id,
                message_id=message_id,
                from_user_id=from_user_id,
            )
            return await _h(call_obj, *_a, **_k)

        cb_map[cb_data] = {
            "handler": _hikka_callback_wrapper,
            "args": (),
            "kwargs": {},
            "expires_at": time.time() + ttl if ttl else None,
            "unit_id": effective_unit_id,
            "module_name": self._module_name,
            "allow_user": effective_allow_user,
            "allow_all": effective_disable_security,
        }
        return cb_data

    def _prepare_markup(
        self,
        markup,
        *,
        unit_id: str | None = None,
        force_me: bool | None = None,
        always_allow=None,
        allow_user=None,
        disable_security: bool | None = None,
    ):
        rows = self._normalize_markup(markup)
        unit = self._units.get(unit_id) if unit_id else None
        if isinstance(unit, dict):
            if force_me is None:
                force_me = bool(unit.get("force_me", False))
            if disable_security is None:
                disable_security = bool(unit.get("disable_security", False))
            if always_allow is None:
                always_allow = unit.get("always_allow")
        if force_me is None:
            force_me = False
        if disable_security is None:
            disable_security = False
        if always_allow is None:
            always_allow = []
        allow_user = self._resolve_allow_user(
            unit_id=unit_id,
            allow_user=allow_user,
            always_allow=always_allow,
        )

        try:
            from telethon.tl.custom.button import Button as TelethonButton
            from telethon.tl.tlobject import TLObject
        except Exception:
            TLObject = TelethonButton = ()

        prepared_rows = []
        for row in rows:
            prepared_row = []
            for button in row:
                if isinstance(button, (TLObject, TelethonButton)):
                    prepared_row.append(button)
                    continue

                if not isinstance(button, dict):
                    continue
                btn = dict(button)

                # Handle non-callback buttons (URL, switch, phone, location, game)
                if "url" in btn and "callback" not in btn:
                    prepared_row.append(btn)
                    continue
                if ("switch" in btn or "input" in btn) and "callback" not in btn:
                    # Hikka "input" buttons use the "handler" key (not "callback").
                    # Register via inline_temp so ::inline_send_handler dispatches
                    # the user's typed text back to handler(call, text, *args),
                    # then rewrite the hikka spec into MCUB's canonical switch
                    # dict (same token format as ModuleBase.Button.input()).
                    if "input" in btn and "handler" in btn:
                        try:
                            from .inline_utils import _register_input_button

                            _ttl = getattr(self, "_current_form_ttl", 3600)
                            switch_query = _register_input_button(
                                btn,
                                inline_proxy=self,
                                unit_id=unit_id,
                                ttl=_ttl,
                            )
                            if switch_query:
                                hint = str(btn.get("input") or "").strip()
                                for key in ("input", "handler", "args", "kwargs"):
                                    btn.pop(key, None)
                                btn["switch_inline_query_current_chat"] = (
                                    f"{switch_query} {hint}"
                                    if hint
                                    else f"{switch_query} "
                                )
                        except Exception:
                            pass  # fallback: button visually works, no dispatch
                    prepared_row.append(btn)
                    continue
                if "phone" in btn and "callback" not in btn:
                    prepared_row.append(btn)
                    continue
                if "location" in btn and "callback" not in btn:
                    prepared_row.append(btn)
                    continue
                if "game" in btn and "callback" not in btn:
                    prepared_row.append(btn)
                    continue

                if "callback" not in btn:
                    action = str(btn.get("action", "")).lower()
                    if action == "close":
                        btn["callback"] = self._close_unit_handler
                    elif action == "unload":
                        btn["callback"] = self._unload_unit_handler
                    elif action == "answer" and btn.get("message"):

                        async def _answer(
                            call,
                            _text=btn.get("message", ""),
                            _show=bool(
                                btn.get("alert") or btn.get("show_alert", False)
                            ),
                        ):
                            return await self._answer_unit_handler(
                                call, text=_text, show_alert=_show
                            )

                        btn["callback"] = _answer

                # Handle URL and other non-callback buttons - just add them without callback processing
                if "url" in btn and "callback" not in btn:
                    prepared_row.append(btn)
                    continue

                cb = btn.get("callback")
                if callable(cb):
                    self._register_hikka_callback_button(
                        btn,
                        unit_id=unit_id,
                        force_me=force_me,
                        always_allow=always_allow,
                        allow_user=allow_user,
                        disable_security=disable_security,
                    )
                elif isinstance(cb, str):
                    btn["callback_data"] = cb

                if "data" in btn and "callback_data" not in btn:
                    btn["callback_data"] = str(btn["data"])

                if "input" in btn and "switch_inline_query_current_chat" not in btn:
                    _input_q = btn.get("_switch_query")
                    if not _input_q and "handler" in btn:
                        try:
                            from .inline_utils import _register_input_button

                            _input_q = _register_input_button(
                                btn,
                                inline_proxy=self,
                                unit_id=unit_id,
                                ttl=getattr(self, "_current_form_ttl", 3600),
                            )
                        except Exception:
                            _input_q = None
                    hint = str(btn.get("input") or "").strip()
                    _input_q = _input_q or _rand_token(10)
                    btn["_switch_query"] = _input_q
                    btn["switch_inline_query_current_chat"] = (
                        f"{_input_q} {hint}" if hint else f"{_input_q} "
                    )

                if "copy" in btn and "copy_text" not in btn:
                    btn["copy_text"] = {"text": str(btn.get("copy", ""))}

                prepared_row.append(btn)

            if prepared_row:
                prepared_rows.append(prepared_row)
        return prepared_rows

    def _strip_callbacks_for_mcub(self, markup) -> list:
        """Return a copy of prepared markup safe to pass to MCUB inline_form.

        Two transforms are applied to each callback button:

        1. Remove the callable ``callback`` key - MCUB's inline_form re-generates
           its own random token for any button that carries a callable, overwriting
           hikka_compat tokens already registered in ``inline_callback_map``.

        2. Rename ``callback_data`` → ``data`` - MCUB's button-building helpers
           (e.g. InlineManager._format_telethon_buttons) read spec.get("data"),
           not ``callback_data``.  Without this rename the token is silently
           dropped and Telethon-MCUB falls back to using the button text as
           callback data.
        """
        if not markup:
            return markup
        result = []
        for row in markup:
            new_row = []
            for btn in row:
                if not isinstance(btn, dict):
                    new_row.append(btn)
                    continue
                cb_data = btn.get("callback_data") or btn.get("_callback_data")
                if cb_data:
                    new_btn = {}
                    for k, v in btn.items():
                        if k == "callback" and callable(v):
                            continue  # strip callable
                        if k == "callback_data":
                            new_btn["data"] = v
                            continue
                        if k == "_callback_data":
                            continue
                        new_btn[k] = v
                    btn = new_btn
                new_row.append(btn)
            result.append(new_row)
        return result

    def _to_telethon_buttons(self, markup, *, unit_id: str | None = None):
        if not markup:
            return None
        try:
            from telethon import Button
            from telethon.tl import types as tl_types
            from telethon.tl.custom.button import Button as TelethonButton
            from telethon.tl.tlobject import TLObject
        except Exception:
            return None

        rows = self._normalize_markup(markup)
        if not rows:
            return None

        result = []
        for row in rows:
            out_row = []
            for button in row:
                if isinstance(button, (TLObject, TelethonButton)):
                    out_row.append(button)
                    continue
                if not isinstance(button, dict):
                    continue

                text = str(button.get("text", "Button"))
                if "url" in button:
                    out_row.append(Button.url(text, str(button["url"])))
                elif "copy" in button or "copy_text" in button:
                    copy_value = button.get("copy")
                    if copy_value is None:
                        copy_value = button.get("copy_text")
                    if isinstance(copy_value, dict):
                        copy_value = copy_value.get("text", "")
                    out_row.append(
                        Button.copy(
                            text,
                            str(copy_value or ""),
                            style=button.get("style"),
                        )
                    )
                elif "web_app" in button:
                    web_url = button.get("web_app")
                    if isinstance(web_url, dict):
                        web_url = web_url.get("url")
                    if web_url:
                        out_row.append(
                            tl_types.KeyboardInlineButton(
                                text, tl_types.InlineButtonTypeWebView(str(web_url))
                            )
                        )
                elif "input" in button:
                    # Hikka "input" button: register handler, build switch_inline.
                    _switch_q = button.get("_switch_query")
                    if not _switch_q and "handler" in button:
                        try:
                            from .inline_utils import _register_input_button

                            _ttl = getattr(self, "_current_form_ttl", 3600)
                            _switch_q = _register_input_button(
                                button,
                                inline_proxy=self,
                                ttl=_ttl,
                            )
                            if _switch_q:
                                button["_switch_query"] = _switch_q
                        except Exception:
                            _switch_q = None
                    hint = str(button.get("input") or "").strip()
                    query = str(button.get("switch_inline_query_current_chat") or "")
                    if not query:
                        query = (
                            f"{_switch_q} {hint}"
                            if _switch_q and hint
                            else f"{_switch_q or ''} "
                        )
                    out_row.append(Button.switch_inline(text, query, same_peer=True))
                elif "switch_inline_query_current_chat" in button:
                    query = str(button.get("switch_inline_query_current_chat", ""))
                    out_row.append(Button.switch_inline(text, query, same_peer=True))
                elif "switch_inline_query" in button:
                    query = str(button.get("switch_inline_query", "")).strip()
                    out_row.append(Button.switch_inline(text, query, same_peer=False))
                elif "phone" in button:
                    out_row.append(Button.request_phone(text))
                elif "location" in button:
                    out_row.append(Button.request_location(text))
                elif "game" in button:
                    out_row.append(Button.game(text))
                else:
                    data = button.get(
                        "callback_data",
                        button.get("data", button.get("callback", "")),
                    )
                    if callable(data):
                        cb_key = self._register_hikka_callback_button(
                            button,
                            unit_id=unit_id,
                        )
                        if not cb_key:
                            cb_key = _rand_token(12)
                            self._custom_map[cb_key] = {
                                "handler": data,
                                "args": [],
                                "kwargs": {},
                            }
                        cb_data = cb_key.encode("utf-8", errors="replace")
                    elif not data:
                        cb_key = _rand_token(12)
                        self._custom_map[cb_key] = {
                            "handler": None,
                            "args": [],
                            "kwargs": {},
                        }
                        cb_data = cb_key.encode("utf-8", errors="replace")
                    elif isinstance(data, bytes):
                        cb_data = data
                    else:
                        cb_data = str(data).encode("utf-8", errors="replace")
                    out_row.append(Button.inline(text, cb_data))
            if out_row:
                result.append(out_row)
        return result or None

    def _register_unit(self, unit_id: str, payload: dict) -> None:
        self._cleanup_expired_units()
        payload["module_name"] = self._module_name
        if unit_id not in self._units and len(self._units) >= self.MAX_UNITS:
            oldest = next(iter(self._units))
            self._unload_unit_sync(oldest)
        self._units[unit_id] = payload
        self._cleanup_custom_map()

    def _cleanup_expired_units(self) -> int:
        now = time.time()
        removed = 0
        for uid, unit in list(self._units.items()):
            expires_at = unit.get("expires_at")
            if expires_at and expires_at <= now:
                if self._unload_unit_sync(uid):
                    removed += 1
        if removed:
            self._kernel.logger.debug(
                "[hikka_compat] inline expired units removed=%d", removed
            )
        return removed

    def _cleanup_custom_map(self) -> int:
        removed = 0
        live_units = set(self._units)

        cb_map = getattr(self._kernel, "inline_callback_map", None)
        if isinstance(cb_map, dict):
            now = time.time()
            for key, payload in list(cb_map.items()):
                if not isinstance(payload, dict):
                    continue
                unit_id = payload.get("unit_id")
                expires_at = payload.get("expires_at")
                if (unit_id and unit_id not in live_units) or (
                    expires_at and expires_at <= now
                ):
                    cb_map.pop(key, None)

        for key, payload in list(self._custom_map.items()):
            unit_id = payload.get("unit_id") if isinstance(payload, dict) else None
            if unit_id and unit_id not in live_units:
                self._custom_map.pop(key, None)
                removed += 1

        while len(self._custom_map) > self.MAX_CUSTOM_MAP:
            oldest = next(iter(self._custom_map))
            self._custom_map.pop(oldest, None)
            removed += 1

        return removed

    def _unload_unit_sync(self, unit_id: str) -> bool:
        """Synchronous version of _unload_unit - no await, no callback."""
        unit = self._units.pop(unit_id, None)
        if not unit:
            return False
        for key in list(self._custom_map):
            payload = self._custom_map.get(key) or {}
            if payload.get("unit_id") == unit_id:
                self._custom_map.pop(key, None)
        cb_map = getattr(self._kernel, "inline_callback_map", None)
        if isinstance(cb_map, dict):
            for key in list(cb_map):
                payload = cb_map.get(key) or {}
                if isinstance(payload, dict) and payload.get("unit_id") == unit_id:
                    cb_map.pop(key, None)
        return True

    def _find_unit(
        self, *, unit_id=None, chat_id=None, message_id=None, inline_message_id=None
    ):
        if unit_id and unit_id in self._units:
            return unit_id, self._units[unit_id]

        for uid, unit in self._units.items():
            if inline_message_id and unit.get("inline_message_id") == inline_message_id:
                return uid, unit
            if (
                chat_id is not None
                and message_id is not None
                and unit.get("chat") == chat_id
                and unit.get("message_id") == message_id
            ):
                return uid, unit
        return None, None

    def _bind_unit_message(self, unit_id: str, sent_msg) -> None:
        unit = self._units.get(unit_id)
        if not unit:
            return
        if not sent_msg:
            return

        message_id = getattr(sent_msg, "id", None)
        if message_id is not None:
            unit["message_id"] = message_id
            unit["inline_message_id"] = str(message_id)

        chat_id = getattr(sent_msg, "chat_id", None)
        if chat_id is not None:
            unit["chat"] = chat_id

    async def _send_fallback(
        self,
        message,
        text: str,
        *,
        reply_markup=None,
        media=None,
        silent: bool = False,
    ):
        buttons = self._to_telethon_buttons(reply_markup)
        kwargs = {"parse_mode": "html"}
        if buttons:
            kwargs["buttons"] = buttons
        if media:
            kwargs["file"] = media
        if silent:
            kwargs["silent"] = True

        if hasattr(message, "edit"):
            try:
                return await message.edit(text, **kwargs)
            except Exception:
                pass

        if hasattr(message, "respond"):
            try:
                return await message.respond(text, **kwargs)
            except Exception:
                pass

        if isinstance(message, int) and getattr(self._kernel, "client", None):
            try:
                return await self._kernel.client.send_message(message, text, **kwargs)
            except Exception:
                pass
        return None

    async def dispatch_callback(
        self, call_data: str, call=None, unit_id: str | None = None
    ) -> bool:
        payload = self._custom_map.get(str(call_data))
        if not payload:
            return False

        if unit_id and payload.get("unit_id") is None:
            payload["unit_id"] = unit_id

        handler = payload.get("handler")
        if not callable(handler):
            return False

        args = payload.get("args", ())
        kwargs = payload.get("kwargs", {})
        if not isinstance(args, (list, tuple)):
            args = (args,)
        if not isinstance(kwargs, dict):
            kwargs = {}

        await _maybe_await(handler(call, *args, **kwargs))
        return True

    async def form(
        self,
        text: str,
        message=None,
        reply_markup=None,
        *,
        force_me: bool = False,
        always_allow: list | None = None,
        manual_security: bool = False,
        disable_security: bool = False,
        ttl: int | None = None,
        on_unload: Callable | None = None,
        photo: str | None = None,
        gif: str | None = None,
        file: str | None = None,
        mime_type: str | None = None,
        video: str | None = None,
        location: tuple | None = None,
        audio: dict | None = None,
        silent: bool = False,
        **kwargs,
    ):
        """Send inline form to chat (Hikka/Heroku compatible).

        Args:
            text: Content of inline form. HTML markdown supported.
            message: Message object or chat_id to send to.
            reply_markup: List of buttons to insert in markup.
            force_me: Either this form buttons must be pressed only by owner scope.
            always_allow: Users, that are allowed to press buttons in addition to previous rules.
            ttl: Time, when the form is going to be unloaded.
            photo: Attach a photo to the form. URL must be supplied.
            gif: Attach a gif to the form. URL must be supplied.
            file: Attach a file to the form. URL must be supplied.
            video: Attach a video to the form. URL must be supplied.
            location: Attach a map point (latitude, longitude).
            audio: Attach an audio. Dict or URL must be supplied.
            silent: Whether the form must be sent silently.

        Returns:
            InlineMessage on success, False otherwise.
        """
        from .inline_types import InlineMessage as _InlineMessage
        from .inline_utils import sanitise_text as _sanitise_text

        if message is None:
            return False

        if always_allow is None:
            always_allow = []

        text = _sanitise_text(text) if text else ""
        chat_id = self._derive_chat_id(message)
        if chat_id is None:
            return False
        allow_user = self._resolve_allow_user(
            allow_user=self._derive_sender_id(message),
            always_allow=always_allow,
        )

        self._current_form_ttl = ttl or 3600
        created_at = time.time()
        expires_at = created_at + self._current_form_ttl

        unit_type = str(kwargs.pop("_unit_type", "form"))
        unit_id = str(kwargs.pop("unit_id", self._unit_id(unit_type)))
        markup = self._prepare_markup(
            reply_markup,
            unit_id=unit_id,
            force_me=force_me,
            always_allow=always_allow,
            allow_user=allow_user,
            disable_security=disable_security,
        )

        media = photo or gif or video or file
        media_type = "photo"
        if gif:
            media_type = "gif"
        elif video:
            media_type = "document"
        elif file:
            media_type = "document"

        self._register_unit(
            unit_id,
            {
                "id": unit_id,
                "type": unit_type,
                "text": text,
                "buttons": markup,
                "chat": chat_id,
                "message_id": None,
                "inline_message_id": None,
                "ttl": ttl,
                "created_at": created_at,
                "expires_at": expires_at,
                "force_me": force_me,
                "always_allow": always_allow,
                "allow_user": allow_user,
                "disable_security": disable_security,
                "manual_security": manual_security,
                "on_unload": on_unload,
                "media": media,
                "media_type": media_type,
                "audio": audio,
                "location": location,
            },
        )

        inline_form = (
            getattr(self._kernel._inline, "inline_form", None)
            if self._kernel._inline
            else None
        )
        if inline_form:
            try:
                result = await inline_form(
                    chat_id=chat_id,
                    title=text,
                    fields=None,
                    buttons=self._strip_callbacks_for_mcub(markup),
                    auto_send=True,
                    ttl=ttl or 200,
                    media=media,
                    media_type=media_type,
                )

                if isinstance(result, tuple) and len(result) == 2:
                    success, sent_msg = result
                    if success and sent_msg:
                        self._bind_unit_message(unit_id, sent_msg)
                        inline_msg_id = getattr(sent_msg, "inline_message_id", None)
                        if inline_msg_id:
                            if hasattr(inline_msg_id, "dc_id"):
                                inline_msg_id = f"{inline_msg_id.dc_id}:{inline_msg_id.id}:{inline_msg_id.access_hash}"
                            else:
                                inline_msg_id = str(inline_msg_id)
                        else:
                            inline_msg_id = ""
                        return _InlineMessage(
                            inline_message_id=inline_msg_id,
                            unit_id=unit_id,
                            inline_proxy=self,
                            chat_id=chat_id,
                            message_id=getattr(sent_msg, "id", None),
                        )
                return False
            except Exception as e:
                self._kernel.logger.debug(
                    f"[hikka_compat] InlineProxy.form() via inline_form failed: {e}"
                )

        sent = await self._send_fallback(
            message,
            text,
            reply_markup=markup,
            media=media,
            silent=silent,
        )
        if not sent:
            self._units.pop(unit_id, None)
            return False
        self._bind_unit_message(unit_id, sent)
        inline_msg_id = getattr(sent, "inline_message_id", None)
        if inline_msg_id:
            if hasattr(inline_msg_id, "dc_id"):
                inline_msg_id = f"{inline_msg_id.dc_id}:{inline_msg_id.id}:{inline_msg_id.access_hash}"
            else:
                inline_msg_id = str(inline_msg_id)
        else:
            inline_msg_id = ""
        return _InlineMessage(
            inline_message_id=inline_msg_id,
            unit_id=unit_id,
            inline_proxy=self,
            chat_id=chat_id,
            message_id=getattr(sent, "id", None),
        )

    async def list(
        self,
        *args,
        **kwargs,
    ):
        """Send inline list to chat.

        Args:
            text: List header text.
            message: Message object or chat_id.
            strings: List of strings to display.
            reply_markup: Inline buttons.
            ttl: Time to live.

        Returns:
            InlineMessage on success, False otherwise.
        """
        message = kwargs.pop("message", None)
        strings = kwargs.pop("strings", None)
        reply_markup = kwargs.pop("reply_markup", None)
        ttl = kwargs.pop("ttl", None)
        text = kwargs.pop("text", None)

        if args:
            first = args[0]
            if hasattr(first, "chat_id") or isinstance(first, int):
                message = first
                if len(args) > 1:
                    strings = args[1]
                if len(args) > 2:
                    text = args[2]
            else:
                text = first
                if len(args) > 1:
                    message = args[1]
                if len(args) > 2:
                    strings = args[2]

        if message is None:
            return False

        body = text or ""
        if strings:
            lines = [str(item) for item in strings]
            body = (
                body + ("\n" if body else "") + "\n".join(f"• {line}" for line in lines)
            )
        return await self.form(
            text=body,
            message=message,
            reply_markup=reply_markup,
            ttl=ttl,
            _unit_type="list",
            **kwargs,
        )

    async def gallery(
        self,
        message,
        text: str,
        rows: list | None = None,
        force_me: bool = False,
        always_allow: list | None = None,
        disable_security: bool = False,
        ttl: int | None = None,
        silent: bool = False,
        **kwargs,
    ):
        """Send inline gallery to chat.

        Args:
            message: Message object or chat_id to send to.
            text: Gallery header text.
            rows: List of items (dicts with photo/gif/video and text).
            force_me: Either this gallery must be controlled only by owner.
            always_allow: Additional users allowed to interact.
            disable_security: Disable all security checks.
            ttl: Time to live for the gallery.
            silent: Send silently.

        Returns:
            List of InlineMessages on success, False otherwise.
        """
        from .inline_types import InlineMessage as _InlineMessage

        if message is None:
            return False

        next_handler = kwargs.get("next_handler")
        caption = kwargs.get("caption")
        custom_buttons = kwargs.get("custom_buttons")
        preload = kwargs.get("preload", False)

        if always_allow is None:
            always_allow = []

        chat_id = self._derive_chat_id(message)
        if chat_id is None:
            return False

        unit_id = self._unit_id("gallery")
        self._register_unit(
            unit_id,
            {
                "id": unit_id,
                "type": "gallery",
                "text": text,
                "rows": rows or [],
                "chat": chat_id,
                "message_id": None,
                "inline_message_id": None,
                "ttl": ttl,
                "force_me": force_me,
                "always_allow": always_allow,
                "disable_security": disable_security,
                "caption": caption,
                "custom_buttons": custom_buttons or [],
                "next_handler": next_handler,
                "preload": preload,
                "current_index": 0,
            },
        )

        inline_gallery = (
            getattr(self._kernel._inline, "gallery", None)
            if self._kernel._inline
            else None
        )
        if inline_gallery and rows:
            try:
                results = await inline_gallery(
                    chat_id=chat_id,
                    title=text,
                    rows=rows[:10],
                    force_me=force_me,
                    always_allow=always_allow,
                    disable_security=disable_security,
                    ttl=ttl or 200,
                    silent=silent,
                )

                if isinstance(results, tuple) and len(results) == 2:
                    success, sent_msg = results
                    if success and sent_msg:
                        self._bind_unit_message(unit_id, sent_msg)
                        return _InlineMessage(
                            inline_message_id=str(getattr(sent_msg, "id", "") or ""),
                            unit_id=unit_id,
                            inline_proxy=self,
                        )

                messages = []
                if isinstance(results, list):
                    for i, result in enumerate(results):
                        if not (isinstance(result, tuple) and len(result) == 2):
                            continue
                        success, sent_msg = result
                        if not (success and sent_msg):
                            continue
                        msg_unit = f"{unit_id}_{i}"
                        self._register_unit(msg_unit, dict(self._units[unit_id]))
                        self._bind_unit_message(msg_unit, sent_msg)
                        messages.append(
                            _InlineMessage(
                                inline_message_id=str(
                                    getattr(sent_msg, "id", "") or ""
                                ),
                                unit_id=msg_unit,
                                inline_proxy=self,
                            )
                        )
                if messages:
                    return messages
            except Exception as e:
                self._kernel.logger.debug(
                    f"[hikka_compat] InlineProxy.gallery() via inline gallery failed: {e}"
                )

        first_row = (rows or [{}])[0] if rows else {}
        item_text = str(first_row.get("text") or first_row.get("title") or text)
        item_markup = custom_buttons or first_row.get("buttons", [])
        media = first_row.get("photo") or first_row.get("gif") or first_row.get("video")
        sent = await self._send_fallback(
            message,
            item_text,
            reply_markup=item_markup,
            media=media,
            silent=silent,
        )
        if not sent:
            self._units.pop(unit_id, None)
            return False

        self._bind_unit_message(unit_id, sent)
        return _InlineMessage(
            inline_message_id=str(getattr(sent, "id", "") or ""),
            unit_id=unit_id,
            inline_proxy=self,
        )

    def build_pagination(
        self,
        callback: Callable[[int], Any],
        total_pages: int,
        *,
        unit_id: str | None = None,
        current_page: int | None = None,
    ):
        if not callable(callback) or total_pages <= 1:
            return []

        if current_page is None:
            current_page = 1
            if unit_id:
                unit = self._units.get(unit_id, {})
                idx = unit.get("current_index")
                if isinstance(idx, int):
                    current_page = idx + 1

        current_page = max(1, min(total_pages, current_page))
        buttons = []
        for number in range(1, total_pages + 1):
            text = f". {number} ." if number == current_page else str(number)
            buttons.append(
                {
                    "text": text,
                    "args": (number - 1,),
                    "callback": callback,
                }
            )
        return [buttons]

    def sanitise_text(self, text: str | None) -> str:
        from .inline_utils import sanitise_text as _sanitise_text

        return _sanitise_text(text or "")

    async def check_inline_security(
        self,
        *,
        func: Callable,
        user: int | None = None,
    ) -> bool:
        dispatcher = getattr(getattr(self._kernel, "client", None), "dispatcher", None)
        security = getattr(dispatcher, "security", None)
        if security and hasattr(security, "check"):
            try:
                return bool(
                    await security.check(
                        message=None,
                        func=func,
                        user_id=user,
                        inline_cmd=getattr(func, "__name__", None),
                    )
                )
            except Exception:
                pass
        return bool(func)

    async def query(
        self,
        query: str,
        user_id: int,
        offset: str = "",
        cache_time: int = 300,
    ):
        if self._kernel._inline and hasattr(self._kernel._inline, "query"):
            try:
                return await self._kernel._inline.query(
                    query,
                    user_id,
                    offset=offset,
                    cache_time=cache_time,
                )
            except Exception as e:
                self._kernel.logger.debug(
                    f"[hikka_compat] InlineProxy.query() failed: {e}"
                )
        return []

    def generate_markup(self, reply_markup):
        prepared = self._prepare_markup(reply_markup)
        if not prepared:
            return None
        return {"inline_keyboard": prepared}

    async def _edit_unit(
        self,
        text: str | None = None,
        *,
        unit_id: str | None = None,
        inline_message_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
        reply_markup=None,
        photo: str | None = None,
        gif: str | None = None,
        file: str | None = None,
        video: str | None = None,
        audio: dict | None = None,
        **kwargs,
    ):
        from .inline_types import InlineMessage as _InlineMessage

        # Hikka-compatible edit callers often normalize ``reply_markup=`` into
        # Telethon's ``buttons=`` before reaching this lower-level helper.  Keep
        # accepting that alias here, but consume it as source markup so the
        # stored unit is updated and the converted Telethon buttons below are
        # not overwritten by raw Hikka button dicts.
        buttons_markup = kwargs.pop("buttons", None)
        if reply_markup is None and buttons_markup is not None:
            reply_markup = buttons_markup

        found_id, unit = self._find_unit(
            unit_id=unit_id,
            chat_id=chat_id,
            message_id=message_id,
            inline_message_id=inline_message_id,
        )
        if not unit:
            return False

        unit_id = found_id
        if "force_me" in kwargs:
            unit["force_me"] = bool(kwargs.pop("force_me"))
        if "always_allow" in kwargs:
            unit["always_allow"] = kwargs.pop("always_allow") or []
        if "disable_security" in kwargs:
            unit["disable_security"] = bool(kwargs.pop("disable_security"))
        if text is not None:
            unit["text"] = text
        if reply_markup is not None:
            unit["buttons"] = self._prepare_markup(
                reply_markup,
                unit_id=unit_id,
                force_me=bool(unit.get("force_me", False)),
                always_allow=unit.get("always_allow", []),
                allow_user=unit.get("allow_user"),
                disable_security=bool(unit.get("disable_security", False)),
            )

        media = photo or gif or video or file
        if not media and isinstance(audio, dict):
            media = audio.get("url")

        target_chat = chat_id if chat_id is not None else unit.get("chat")
        target_msg = message_id if message_id is not None else unit.get("message_id")
        if target_chat is None or target_msg is None:
            inline_id = inline_message_id or unit.get("inline_message_id")
            if inline_id:
                try:
                    from core.lib.types.inline_message import (
                        build_inline_edit_request,
                    )

                    buttons = self._to_telethon_buttons(unit.get("buttons"))
                    if text is not None or buttons:
                        client = getattr(self._kernel, "bot_client", None) or getattr(
                            self._kernel, "client", None
                        )
                        if client is not None:
                            request = await build_inline_edit_request(
                                client,
                                inline_id,
                                text=text,
                                buttons=buttons,
                            )
                            if request is not None:
                                await client(request)
                except Exception as e:
                    self._kernel.logger.debug(
                        f"[hikka_compat] _edit_unit inline edit failed: {e}"
                    )
            return _InlineMessage(
                inline_message_id=str(unit.get("inline_message_id", "") or ""),
                unit_id=unit_id,
                inline_proxy=self,
            )

        edit_kwargs = {"parse_mode": "html"}
        buttons = self._to_telethon_buttons(unit.get("buttons"))
        if buttons:
            edit_kwargs["buttons"] = buttons
        if media:
            edit_kwargs["file"] = media
        edit_kwargs.update(kwargs)

        # Snapshot new callback tokens so we can roll back if edit fails.
        # _prepare_markup already registered new tokens in inline_callback_map;
        # if the actual Telegram edit fails the old buttons are still shown, so
        # those new tokens would never be triggered - leaving the map poisoned.
        cb_map = getattr(self._kernel, "inline_callback_map", None) or {}
        if reply_markup is not None:
            # Keys registered during this _prepare_markup call all share the
            # current unit_id.  Snapshot them so we can remove on failure.
            new_cb_keys = [
                k
                for k, v in cb_map.items()
                if isinstance(v, dict) and v.get("unit_id") == unit_id
            ]
        else:
            new_cb_keys = []

        # The message was sent by the inline bot, so prefer bot_client for
        # editing. Userbot cannot edit messages sent by another user/bot.
        bot_client = getattr(self._kernel, "bot_client", None)
        result = None
        edited = False

        if bot_client and hasattr(bot_client, "edit_message"):
            try:
                result = await bot_client.edit_message(
                    target_chat,
                    target_msg,
                    unit.get("text", ""),
                    **edit_kwargs,
                )
                if result:
                    self._bind_unit_message(unit_id, result)
                edited = True
            except Exception as e:
                self._kernel.logger.debug(
                    f"[hikka_compat] _edit_unit bot_client failed, trying userbot: {e}"
                )

        if not edited:
            client = getattr(self._kernel, "client", None)
            if client is None or not hasattr(client, "edit_message"):
                # Both clients unavailable - roll back new token registrations
                # so the existing buttons still work.
                for k in new_cb_keys:
                    cb_map.pop(k, None)
                return False
            try:
                result = await client.edit_message(
                    target_chat,
                    target_msg,
                    unit.get("text", ""),
                    **edit_kwargs,
                )
                if result:
                    self._bind_unit_message(unit_id, result)
                edited = True
            except Exception as e:
                self._kernel.logger.debug(f"[hikka_compat] _edit_unit failed: {e}")
                # Roll back new token registrations - edit failed, old buttons
                # are still shown in Telegram with the previous callback_data.
                for k in new_cb_keys:
                    cb_map.pop(k, None)
                return False

        return _InlineMessage(
            inline_message_id=str(unit.get("inline_message_id", "") or ""),
            unit_id=unit_id,
            inline_proxy=self,
        )

    async def _delete_unit_message(
        self,
        call=None,
        *,
        unit_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
        keep_unit: bool = False,
    ) -> bool:
        found_id, unit = self._find_unit(
            unit_id=unit_id, chat_id=chat_id, message_id=message_id
        )
        if not unit:
            return False

        target_chat = chat_id if chat_id is not None else unit.get("chat")
        target_msg = message_id if message_id is not None else unit.get("message_id")
        if target_chat is None or target_msg is None:
            return False
        try:
            target_msg = int(target_msg)
        except (TypeError, ValueError):
            return False
        if not -(2**31) <= target_msg <= 2**31 - 1:
            self._kernel.logger.debug(
                "[hikka_compat] skip delete for non-mtproto message id: %r",
                target_msg,
            )
            return False

        client = getattr(self._kernel, "client", None)
        if client is None or not hasattr(client, "delete_messages"):
            return False

        try:
            await client.delete_messages(target_chat, [target_msg])
        except Exception as e:
            self._kernel.logger.debug(
                f"[hikka_compat] _delete_unit_message failed: {e}"
            )
            return False

        if not keep_unit:
            self._units.pop(found_id, None)
        if call and hasattr(call, "answer"):
            try:
                await call.answer("")
            except Exception:
                pass
        return True

    async def _unload_unit(self, unit_id: str) -> bool:
        unit = self._units.pop(unit_id, None)
        if not unit:
            return False

        for key in list(self._custom_map):
            payload = self._custom_map.get(key) or {}
            if payload.get("unit_id") == unit_id:
                self._custom_map.pop(key, None)

        cb_map = getattr(self._kernel, "inline_callback_map", None)
        if isinstance(cb_map, dict):
            for key in list(cb_map):
                payload = cb_map.get(key) or {}
                if isinstance(payload, dict) and payload.get("unit_id") == unit_id:
                    cb_map.pop(key, None)

        on_unload = unit.get("on_unload")
        if callable(on_unload):
            try:
                await _maybe_await(on_unload())
            except Exception as e:
                self._kernel.logger.debug(f"[hikka_compat] unit on_unload failed: {e}")
        return True

    async def _close_unit_handler(self, call):
        unit_id = getattr(call, "unit_id", None)
        return await self._delete_unit_message(call, unit_id=unit_id)

    async def _unload_unit_handler(self, call):
        unit_id = getattr(call, "unit_id", None)
        if not unit_id:
            return False
        deleted = await self._delete_unit_message(call, unit_id=unit_id, keep_unit=True)
        await self._unload_unit(unit_id)
        return deleted

    async def _answer_unit_handler(
        self, call, *, text: str = "", show_alert: bool = False
    ):
        if hasattr(call, "answer"):
            try:
                return await call.answer(text, show_alert=show_alert)
            except TypeError:
                return await call.answer(text, alert=show_alert)
            except Exception:
                return False
        return False

    @staticmethod
    async def _plain_send(message, text: str, **kwargs):
        try:
            return await message.edit(text, parse_mode="html")
        except Exception:
            try:
                return await message.respond(text, parse_mode="html")
            except Exception:
                return None

    async def query_gallery(
        self,
        query,
        items,
        *,
        force_me: bool = False,
        disable_security: bool = False,
        always_allow=None,
    ) -> bool:
        logger.warning("[hikka_compat] query_gallery not implemented")
        return False

    # ── FSM (Finite State Machine) ──────────────────────────────────

    fsm: dict[str, str] = {}

    def set_fsm_state(self, user, state) -> bool:
        if not isinstance(user, (str, int)):
            logger.error("Invalid type for `user` in `set_fsm_state`")
            return False
        if not isinstance(state, (str, bool)):
            logger.error("Invalid type for `state` in `set_fsm_state`")
            return False
        if state:
            self.fsm[str(user)] = state
        elif str(user) in self.fsm:
            del self.fsm[str(user)]
        return True

    def get_fsm_state(self, user):
        if not isinstance(user, (str, int)):
            logger.error("Invalid type for `user` in `get_fsm_state`")
            return False
        return self.fsm.get(str(user), False)

    ss = set_fsm_state
    gs = get_fsm_state


def _get_members(
    mod, ending: str, attribute: str | None = None, strict: bool = False
) -> dict:
    result = {}
    for method_name in dir(type(mod)):
        if isinstance(getattr(type(mod), method_name, None), property):
            continue
        method = getattr(mod, method_name, None)
        if not callable(method):
            continue
        matches_ending = (
            (method_name == ending) if strict else method_name.endswith(ending)
        )
        matches_attr = bool(attribute and getattr(method, attribute, False))
        if not matches_ending and not matches_attr:
            continue
        key = (
            method_name.rsplit(ending, maxsplit=1)[0] if matches_ending else method_name
        ).lower()
        if not key:
            key = method_name.lower()
        result[key] = method
    return result


class _AllModulesStub:
    def __init__(self, kernel):

        _remember_raw_kernel(self, kernel)
        self._kernel = CompatKernelProxy(kernel, module_name="allmodules")
        self._client_proxy = _make_hikka_client_proxy(kernel, "allmodules")
        self.db = getattr(kernel, "_hikka_compat_db_facade", None)
        if self.db is None:
            self.db = _KernelDbFacade(kernel)
            kernel._hikka_compat_db_facade = self.db
        self.inline = None
        self.translator = getattr(kernel, "_hikka_compat_translator", None)
        if self.translator is None:
            self.translator = _CompatTranslatorFacade()
            kernel._hikka_compat_translator = self.translator
        libraries = getattr(kernel, "_hikka_compat_libraries", None)
        if not isinstance(libraries, list):
            libraries = []
            kernel._hikka_compat_libraries = libraries
        self._libraries = libraries
        self.aliases = getattr(kernel, "aliases", {})
        self.secure_boot = bool(getattr(kernel, "secure_boot", False))
        self._patched_register = None

    @property
    def client(self):
        return self._client_proxy

    @property
    def allclients(self) -> list:
        clients = [self._client_proxy]
        bot_proxy = self.bot_client
        if bot_proxy is not None:
            clients.append(bot_proxy)
        return clients

    @property
    def bot_client(self):
        bc = getattr(self._kernel, "bot_client", None)
        if bc is None:
            return None
        from ..kernel_proxy import ClientProxy

        return ClientProxy(bc, module_name="allmodules")

    def lookup(self, name: str):
        kernel = _get_raw_kernel(self) or self._kernel
        _, inst = _find_kernel_module(kernel, name)
        if inst is not None:
            lowered = str(name).lower()
            if lowered in {"loader", "Loader".lower()}:
                raw_kernel = _get_raw_kernel(self) or self._kernel
                return _CompatLoaderProxy(raw_kernel, inst)
            return inst
        if str(name).lower() == "loader":
            raw_kernel = _get_raw_kernel(self) or self._kernel
            return _CompatLoaderProxy(raw_kernel)
        lowered = str(name).lower()
        for lib in self.libraries:
            names = {
                str(getattr(lib, "name", "") or "").lower(),
                lib.__class__.__name__.lower(),
            }
            if lib.__class__.__name__.endswith("Lib"):
                names.add(lib.__class__.__name__[:-3].lower())
            if lowered in names:
                return lib
        return None

    def get_prefix(self, *_args, **_kwargs) -> str:
        return getattr(self._kernel, "custom_prefix", ".")

    def get_prefixes(self, *_args, **_kwargs) -> list:
        return [self.get_prefix()]

    @property
    def commands(self) -> dict:
        raw_kernel = _get_raw_kernel(self) or self._kernel
        handlers = getattr(raw_kernel, "command_handlers", {}) or {}
        result = dict(handlers)
        aliases = getattr(raw_kernel, "aliases", self.aliases) or {}
        for alias, target in aliases.items():
            target_cmd = str(target).split(maxsplit=1)[0]
            if target_cmd in handlers and alias not in result:
                result[str(alias)] = handlers[target_cmd]
        return result

    @property
    def inline_handlers(self) -> dict:
        return getattr(self._kernel, "inline_handlers", {})

    @property
    def callback_handlers(self) -> dict:
        result = {}
        for inst in self.modules:
            result.update(get_callback_handlers(inst))
        return result

    @property
    def watchers(self) -> dict:
        result = {}
        for inst in self.modules:
            result.update(get_watchers(inst))
        return result

    @property
    def modules(self) -> list:
        kernel = _get_raw_kernel(self) or self._kernel
        return [inst for _, inst in _iter_kernel_module_items(kernel)]

    @property
    def libraries(self) -> list:
        return self._libraries

    def add_alias(self, alias: str, command: str, *_args) -> bool:
        alias = str(alias).strip()
        command = str(command).strip()
        if not alias or not command:
            return False
        self.aliases[alias] = command
        return True

    def add_aliases(self, aliases: dict) -> int:
        count = 0
        for alias, command in (aliases or {}).items():
            count += int(self.add_alias(alias, command))
        return count

    def remove_alias(self, alias: str) -> bool:
        if alias not in self.aliases:
            return False
        self.aliases.pop(alias, None)
        return True

    def get_classname(self, module) -> str:
        if isinstance(module, str):
            found = self.lookup(module)
            return found.__class__.__name__ if found else module
        return module.__class__.__name__

    def dispatch(self, command: str):
        command = str(command).strip()
        if command in self.commands:
            return command, self.commands[command]
        target = self.aliases.get(command)
        if target and target in self.commands:
            return target, self.commands[target]
        return command, None

    @property
    def register_module(self):
        if self._patched_register is not None:
            return self._patched_register
        return self._register_module

    @register_module.setter
    def register_module(self, value):
        self._patched_register = value

    async def _register_module(self, spec, *args, **kwargs):
        del args
        origin = (
            kwargs.get("origin") or getattr(spec, "origin", "")
            if spec is not None
            else ""
        )
        if spec is None:
            return self.lookup(Path(origin).stem) if origin else None

        source = None
        loader_obj = getattr(spec, "loader", None)
        with contextlib.suppress(Exception):
            if loader_obj is not None and hasattr(loader_obj, "get_source"):
                source = loader_obj.get_source(getattr(spec, "name", None))
        with contextlib.suppress(Exception):
            if (
                source is None
                and loader_obj is not None
                and hasattr(loader_obj, "get_data")
            ):
                source = loader_obj.get_data(
                    getattr(spec, "origin", getattr(spec, "name", ""))
                )
        if isinstance(source, bytes):
            source = source.decode("utf-8", errors="replace")
        if not source:
            return self.lookup(Path(origin).stem) if origin else None

        stem = str(
            kwargs.get("module_name")
            or getattr(spec, "name", "")
            or Path(origin or "compat_module").stem
        ).split(".")[-1]
        stem = (
            re.sub(r"[^0-9A-Za-z_]+", "_", stem).strip("_")
            or f"extmod_{_rand_token(8)}"
        )
        tmp_dir = Path(self._kernel.MODULES_LOADED_DIR)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = tmp_dir / f"{stem}.py"
        await asyncio.to_thread(tmp_path.write_text, source, encoding="utf-8")

        from .fake_package import load_hikka_module
        from .types import LoadError

        kernel = _get_raw_kernel(self) or self._kernel
        ok, err, _ = await load_hikka_module(kernel, str(tmp_path), stem)
        if not ok:
            raise LoadError(err or f"Failed to register module {stem}")
        return self.lookup(stem)

    async def unload_module(self, module_name: str) -> bool:
        try:
            from .fake_package import unload_hikka_module

            kernel = _get_raw_kernel(self) or self._kernel
            return await unload_hikka_module(kernel, module_name)
        except Exception:
            return False

    async def register_all(self, no_external: bool = False):
        del no_external
        return self.modules

    def register_commands(self, instance) -> int:
        count = 0
        for name, method in getattr(instance, "commands", {}).items():
            self._kernel.command_handlers[name] = method
            self._kernel.command_owners[name] = instance.__class__.__name__
            count += 1
        return count

    def unregister_commands(self, instance, *_args) -> int:
        removed = 0
        for name in list(getattr(instance, "commands", {})):
            self._kernel.command_handlers.pop(name, None)
            self._kernel.command_owners.pop(name, None)
            removed += 1
        return removed

    def register_inline_stuff(self, instance) -> int:
        from .fake_package import mark_hikka_inline_handler

        count = 0
        for name, method in get_inline_handlers(instance).items():
            self._kernel.inline_handlers[name] = mark_hikka_inline_handler(method)
            self._kernel.inline_handlers_owners[name] = instance.__class__.__name__
            count += 1
        return count

    def unregister_inline_stuff(self, instance, *_args) -> int:
        removed = 0
        for name in list(get_inline_handlers(instance)):
            self._kernel.inline_handlers.pop(name, None)
            self._kernel.inline_handlers_owners.pop(name, None)
            removed += 1
        return removed

    def register_watchers(self, instance) -> int:
        watchers = getattr(self._kernel, "_hikka_compat_watchers", [])
        watchers.append(instance)
        self._kernel._hikka_compat_watchers = watchers
        return len(get_watchers(instance))

    def unregister_watchers(self, instance, *_args) -> int:
        watchers = getattr(self._kernel, "_hikka_compat_watchers", [])
        if instance in watchers:
            watchers.remove(instance)
        self._kernel._hikka_compat_watchers = watchers
        return len(get_watchers(instance))

    def register_raw_handlers(self, instance) -> int:
        handlers = getattr(self._kernel, "_hikka_compat_raw_handlers", [])
        handlers.append(instance)
        self._kernel._hikka_compat_raw_handlers = handlers
        return len(
            [
                getattr(instance, name)
                for name in dir(instance)
                if callable(getattr(instance, name, None))
                and getattr(getattr(instance, name), "is_raw_handler", False)
            ]
        )

    def unregister_raw_handlers(self, instance, *_args) -> int:
        handlers = getattr(self._kernel, "_hikka_compat_raw_handlers", [])
        if instance in handlers:
            handlers.remove(instance)
        self._kernel._hikka_compat_raw_handlers = handlers
        return True

    def send_config_one(self, instance) -> bool:
        config = getattr(instance, "config", None)
        if not config:
            return False
        saved_data = {}
        for owner in _instance_owner_names(instance):
            saved = self.db.pointer(owner, "__config__", {})
            data = saved.todict() if hasattr(saved, "todict") else dict(saved)
            saved_data.update(data)
        for option in getattr(config, "_config", {}):
            env_key = f"{instance.__class__.__name__}.{option}"
            if env_key in os.environ:
                saved_data[option] = os.environ[env_key]
        for option, value in saved_data.items():
            try:
                config[option] = value
            except Exception:
                continue
        return True

    async def send_ready_one(self, instance, *args, **kwargs) -> bool:
        if getattr(instance, "_hikka_compat_ready", False):
            return True
        try:
            await _maybe_await(instance.client_ready(self.client, self.db))
        except TypeError:
            await _maybe_await(instance.client_ready())
        except Exception:
            return False
        return True

    async def check_security(self, message, func) -> bool:
        dispatcher = getattr(self.client, "dispatcher", None)
        security = getattr(dispatcher, "security", None)
        if security and hasattr(security, "check"):
            try:
                return bool(await security.check(message=message, func=func))
            except Exception:
                pass
        return True

    async def reload_translations(self) -> bool:
        return True


class Module:
    strings: dict = {"name": "UnknownHikkaModule"}
    strings_ru: dict = {}
    strings_en: dict = {}

    def __init__(self):
        pass

    def _mcub_bind(
        self, kernel, module_type: str = "native", *, module_name: str | None = None
    ) -> None:

        module_key = module_name or type(self).__name__
        _remember_raw_kernel(self, kernel)
        self._kernel = CompatKernelProxy(kernel, module_name=module_key)
        self._module_type = module_type

        inline_proxy = InlineProxy(kernel)
        inline_proxy._module_name = module_key
        if getattr(kernel, "_hikka_compat_inline_proxy", None) is None:
            kernel._hikka_compat_inline_proxy = inline_proxy

        self.client = _make_hikka_client_proxy(kernel, type(self).__name__)
        self._client = self.client

        if getattr(kernel.client, "dispatcher", None) is None:
            kernel.client.dispatcher = types.SimpleNamespace()
        if getattr(kernel.client.dispatcher, "security", None) is None:
            kernel.client.dispatcher.security = _CompatSecurityManager(self.client)

        # Store the kernel module key so that register_placeholder can
        # use it as the native scope - matching what .man looks up.
        self._module_name = module_key

        # Auto-register methods decorated with @loader.placeholder.
        try:
            from mcub_utils.utils.custom_placeholders import (
                register_decorated_placeholders as _rdp,
            )

            _rdp(self._module_name, self)
        except ImportError:
            pass
        _raw_strings = type(self).__dict__.get("strings", {"name": type(self).__name__})
        self._db_owner = _raw_strings.get("name") or type(self).__name__
        self.name = _raw_strings.get("name", self._db_owner)
        self.db = DbProxy(kernel, self._db_owner)
        self._db = self.db
        self.inline = inline_proxy
        self.tg_id = getattr(kernel, "ADMIN_ID", None)
        self._tg_id = self.tg_id
        self.allmodules = getattr(kernel, "_hikka_compat_allmodules_proxy", None)
        if self.allmodules is None:
            self.allmodules = _AllModulesStub(kernel)
            kernel._hikka_compat_allmodules_proxy = self.allmodules
        self.allmodules.inline = self.inline
        self.strings = _StringsShim(self, _translator_stub)
        self.translator = _translator_stub
        if not hasattr(self, "ui"):
            self.ui = _build_module_ui(self)

    def get(self, key: str, default=None):
        return self._db.get(self._db_owner, key, default)

    def set(self, key: str, value) -> None:
        self._db.set(self._db_owner, key, value)

    def pointer(self, key: str, default=None, item_type=None):
        return self._db.pointer(self._db_owner, key, default, item_type)

    @property
    def commands(self) -> dict:
        return _get_members(self, "cmd", "is_command")

    @property
    def heroku_commands(self) -> dict:
        return self.commands

    @property
    def inline_handlers(self) -> dict:
        return _get_members(self, "_inline_handler", "is_inline_handler")

    @property
    def heroku_inline_handlers(self) -> dict:
        return self.inline_handlers

    @property
    def callback_handlers(self) -> dict:
        return _get_members(self, "_callback_handler", "is_callback_handler")

    @property
    def heroku_callback_handlers(self) -> dict:
        return self.callback_handlers

    @property
    def watchers(self) -> dict:
        return _get_members(self, "watcher", "is_watcher", strict=True)

    @property
    def heroku_watchers(self) -> dict:
        return self.watchers

    @property
    def aiogram_watchers(self) -> dict:
        return _get_members(self, "aiogram_watcher")

    @commands.setter
    def commands(self, _):
        pass

    @heroku_commands.setter
    def heroku_commands(self, _):
        pass

    @inline_handlers.setter
    def inline_handlers(self, _):
        pass

    @heroku_inline_handlers.setter
    def heroku_inline_handlers(self, _):
        pass

    @callback_handlers.setter
    def callback_handlers(self, _):
        pass

    @heroku_callback_handlers.setter
    def heroku_callback_handlers(self, _):
        pass

    @watchers.setter
    def watchers(self, _):
        pass

    @heroku_watchers.setter
    def heroku_watchers(self, _):
        pass

    def get_prefix(self, *_args, **_kwargs) -> str:
        return getattr(self._kernel, "custom_prefix", ".")

    def get_prefixes(self, *_args, **_kwargs) -> list:
        return [self.get_prefix()]

    def lookup(self, module_name: str) -> Module | None:
        kernel = _get_raw_kernel(self) or self._kernel
        _, inst = _find_kernel_module(kernel, module_name)
        if inst is not None:
            if str(module_name).lower() == "loader":
                raw_kernel = _get_raw_kernel(self) or self._kernel
                return _CompatLoaderProxy(raw_kernel, inst)
            return inst
        if str(module_name).lower() == "loader":
            raw_kernel = _get_raw_kernel(self) or self._kernel
            return _CompatLoaderProxy(raw_kernel)
        return None

    def get_string(self, key: str) -> str:
        return self.strings.get(key) or key

    async def animate(
        self, message, frames: list, interval: float, *, inline: bool = False
    ):
        import asyncio as _asyncio

        if interval < 0.1:
            interval = 0.1
        for frame in frames:
            try:
                if inline and hasattr(message, "edit"):
                    await message.edit(frame)
                else:
                    message = await _Utils.answer(message, frame)
            except Exception:
                pass
            await _asyncio.sleep(interval)
        return message

    async def invoke(
        self,
        command: str,
        args: str | None = None,
        peer=None,
        message=None,
        edit: bool = False,
    ):
        all_cmds = self.allmodules.commands if hasattr(self, "allmodules") else {}
        if command not in all_cmds:
            raise ValueError(f"Command {command!r} not found")
        raw_kernel = _get_raw_kernel(self) or self._kernel
        register = getattr(raw_kernel, "register", None)
        register_invoke = getattr(register, "invoke", None)
        if callable(register_invoke) and not edit:
            chat_id = peer
            if chat_id is None and message is not None:
                chat_id = getattr(message, "chat_id", None) or getattr(
                    message, "peer_id", None
                )
            reply_to = getattr(message, "id", None) if message is not None else None
            return await register_invoke(
                command,
                args=args,
                chat_id=chat_id,
                reply_to=reply_to,
                original_event=message,
            )

        from mcub_utils.utils.helpers import get_prefix

        prefix = get_prefix(raw_kernel, sender_id=getattr(raw_kernel, "ADMIN_ID", None))
        cmd_text = f"{prefix}{command} {args or ''}".strip()
        if peer:
            message = await self._client.send_message(peer, cmd_text)
        elif message:
            message = await (message.edit if edit else message.respond)(cmd_text)
        await all_cmds[command](message)
        return message

    def config_complete(self):
        pass

    def internal_init(self):
        pass

    def create_task(self, coroutine, *, name: str | None = None):
        if getattr(self, "_unloading", False):
            coroutine.close()
            raise RuntimeError("Module is unloading")
        if "_managed_tasks" not in self.__dict__:
            self._managed_tasks: set[asyncio.Task] = set()
        task = asyncio.create_task(coroutine, name=name)
        self._managed_tasks.add(task)
        task.add_done_callback(self._managed_tasks.discard)
        return task

    async def on_load(self) -> None:
        pass

    async def on_unload(self) -> None:
        pass

    async def on_dlmod(self) -> None:
        pass

    async def client_ready(self, client=None, db=None) -> None:
        pass

    async def inline_ready(self) -> None:
        pass

    async def request_join(self, *args, **kwargs) -> bool:
        return True

    async def import_lib(
        self,
        url: str,
        *,
        suspend_on_error: bool = False,
        _did_requirements: bool = False,
    ):
        from .loader import USER_INSTALL
        from .types import StringLoader

        async def _raise(exc: Exception):
            if suspend_on_error:
                from .types import SelfSuspend

                raise SelfSuspend(
                    "Required library is not available or is corrupted."
                ) from exc
            raise exc

        try:
            normalized_url = _normalize_source_url(str(url).strip())
            timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(normalized_url) as response:
                    response.raise_for_status()
                    code = await response.text()
        except Exception as e:
            await _raise(e)

        libraries_pkg_name = _ensure_heroku_libraries_package()
        module_name = (
            f"{libraries_pkg_name}.{uuid.uuid5(uuid.NAMESPACE_URL, normalized_url).hex}"
        )
        origin = f"<hikka_compat library {normalized_url}>"
        spec = importlib.machinery.ModuleSpec(
            module_name,
            StringLoader(code, origin),
            origin=origin,
        )

        try:
            lib_module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = lib_module
            spec.loader.exec_module(lib_module)
        except ImportError as e:
            if _did_requirements:
                sys.modules.pop(module_name, None)
                await _raise(e)

            from .dependencies import is_safe_pip_requirement, parse_pip_requirements

            requirements = parse_pip_requirements(code)
            if not requirements and getattr(e, "name", None):
                missing_requirement = str(e.name).split(".", 1)[0]
                if is_safe_pip_requirement(missing_requirement):
                    requirements = [missing_requirement]

            if not requirements:
                sys.modules.pop(module_name, None)
                await _raise(e)

            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "pip",
                "install",
                "--upgrade",
                "-q",
                "--disable-pip-version-check",
                "--no-warn-script-location",
                *["--user"] if USER_INSTALL else [],
                *requirements,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            rc = await proc.wait()
            sys.modules.pop(module_name, None)
            importlib.invalidate_caches()
            if rc != 0:
                await _raise(e)
            return await self.import_lib(
                normalized_url,
                suspend_on_error=suspend_on_error,
                _did_requirements=True,
            )
        except Exception as e:
            sys.modules.pop(module_name, None)
            await _raise(e)

        lib_obj = next(
            (
                value()
                for value in vars(lib_module).values()
                if inspect.isclass(value)
                and issubclass(value, Library)
                and value is not Library
            ),
            None,
        )

        if lib_obj is None:
            sys.modules.pop(module_name, None)
            await _raise(ImportError("Invalid library. No Library subclass found"))

        try:
            raw_kernel = _get_raw_kernel(self) or _get_raw_kernel(
                getattr(self, "allmodules", None)
            )
            if raw_kernel is None:
                raise RuntimeError("Raw kernel binding is not available")
            return await _register_library_object(
                raw_kernel,
                self.allmodules,
                lib_obj,
                normalized_url,
            )
        except Exception as e:
            sys.modules.pop(module_name, None)
            await _raise(e)


class _Utils:
    @staticmethod
    async def answer(message, text: str, **kwargs) -> None:
        parse_mode = kwargs.pop("parse_mode", "html")
        try:
            from mcub_utils.utils.custom_placeholders import resolve_placeholders as _res

            text = await _res("any", text)
        except ImportError:
            pass
        try:
            await message.edit(text, parse_mode=parse_mode, **kwargs)
        except Exception:
            try:
                await message.respond(text, parse_mode=parse_mode, **kwargs)
            except Exception:
                pass

    @staticmethod
    def get_args(message) -> str:
        text = getattr(message, "text", "") or ""
        parts = text.split(maxsplit=1)
        return parts[1].strip() if len(parts) > 1 else ""

    @staticmethod
    def get_args_raw(message) -> str:
        return _Utils.get_args(message)

    @staticmethod
    def get_args_split_by(message, separator: str) -> list[str]:
        raw = _Utils.get_args(message)
        return [p.strip() for p in raw.split(separator) if p.strip()]

    @staticmethod
    def get_args_html(message) -> str:
        return html.escape(_Utils.get_args(message))

    @staticmethod
    def get_chat_id(message) -> int:
        return getattr(message, "chat_id", 0)

    @staticmethod
    def escape_html(text: str) -> str:
        return html.escape(str(text))

    @staticmethod
    def remove_html(text: str) -> str:
        import re

        return re.sub(r"<[^>]+>", "", str(text))

    @staticmethod
    def get_link(user) -> str:
        if hasattr(user, "username") and user.username:
            return f"https://t.me/{user.username}"
        uid = getattr(user, "id", user) if not isinstance(user, int) else user
        return f"tg://user?id={uid}"

    @staticmethod
    def mention(user, name: str | None = None) -> str:
        uid = getattr(user, "id", None)
        display = name or getattr(user, "first_name", None) or str(uid or "?")
        if uid:
            return f'<a href="tg://user?id={uid}">{html.escape(display)}</a>'
        return html.escape(display)

    @staticmethod
    async def get_user(message):
        try:
            return await message.get_sender()
        except Exception:
            return None

    @staticmethod
    async def get_target(message, args: str | None = None):
        try:
            reply = await message.get_reply_message()
            if reply:
                return await reply.get_sender()
        except Exception:
            pass

        raw = args or _Utils.get_args(message)
        if raw:
            try:
                client = message.client
                return await client.get_entity(raw)
            except Exception:
                pass
        return None


utils = _Utils()


class Library:
    def internal_init(self):
        self.name = self.__class__.__name__
        self.db = self.allmodules.db
        self._db = self.allmodules.db
        self.client = self.allmodules.client
        self._client = self.allmodules.client
        self.tg_id = getattr(self._client, "tg_id", None)
        self._tg_id = self.tg_id
        self.lookup = self.allmodules.lookup
        self.get_prefix = self.allmodules.get_prefix
        self.get_prefixes = self.allmodules.get_prefixes
        self.inline = self.allmodules.inline
        self._allmodules_ref = self.allmodules

    @property
    def allclients(self) -> list:
        return self._allmodules_ref.allclients

    def _lib_get(self, key: str, default=None):
        return self._db.get(self.__class__.__name__, key, default)

    def _lib_set(self, key: str, value) -> None:
        self._db.set(self.__class__.__name__, key, value)

    def _lib_pointer(self, key: str, default=None, item_type=None):
        return self._db.pointer(self.__class__.__name__, key, default, item_type)
