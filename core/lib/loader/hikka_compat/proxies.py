# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01
"""Safe proxies and pointer types for Heroku API compat."""

from __future__ import annotations

import logging
import time
import typing

logger = logging.getLogger(__name__)


def _wrap_nested(
    value: typing.Any, save: typing.Callable[[], None]
) -> typing.Any:
    """Recursively wrap nested dict/list values in live persistent containers."""
    if isinstance(value, NestedPointerDict):
        value._save = save
        return value
    if isinstance(value, NestedPointerList):
        value._save = save
        return value
    if isinstance(value, dict):
        return NestedPointerDict(value, save)
    if isinstance(value, list):
        return NestedPointerList(value, save)
    return value


def _unwrap_nested(value: typing.Any) -> typing.Any:
    """Recursively convert nested pointer containers into plain dict/list snapshots."""
    if isinstance(value, dict):
        return {k: _unwrap_nested(v) for k, v in dict.items(value)}
    if isinstance(value, list):
        return [_unwrap_nested(v) for v in list.__iter__(value)]
    if hasattr(value, "_asdict"):
        return _unwrap_nested(value._asdict())
    return value


class NestedPointerDict(dict):
    """Dict subclass storing real data in ``dict`` while persisting every mutation."""

    def __init__(self, data: dict, save: typing.Callable[[], None]):
        self._save = save
        super().__init__({k: _wrap_nested(v, save) for k, v in data.items()})

    def __setitem__(self, key, value):
        super().__setitem__(key, _wrap_nested(value, self._save))
        self._save()

    def __delitem__(self, key):
        super().__delitem__(key)
        self._save()

    def __ior__(self, other):
        if isinstance(other, dict):
            other = {k: _wrap_nested(v, self._save) for k, v in other.items()}
        else:
            other = [(k, _wrap_nested(v, self._save)) for k, v in other]
        result = super().__ior__(other)
        self._save()
        return result

    def setdefault(self, key, default=None):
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

    def update(self, *args, **kwargs):
        merged = dict(*args, **kwargs)
        super().update({k: _wrap_nested(v, self._save) for k, v in merged.items()})
        self._save()

    def clear(self):
        super().clear()
        self._save()

    def copy(self):
        return _unwrap_nested(self)


class NestedPointerList(list):
    """List subclass storing real data in ``list`` while persisting every mutation."""

    def __init__(self, data: list, save: typing.Callable[[], None]):
        self._save = save
        super().__init__(_wrap_nested(v, save) for v in data)

    def __setitem__(self, index, value):
        if isinstance(index, slice):
            wrapped = [_wrap_nested(v, self._save) for v in value]
            super().__setitem__(index, wrapped)
        else:
            super().__setitem__(index, _wrap_nested(value, self._save))
        self._save()

    def __delitem__(self, index):
        super().__delitem__(index)
        self._save()

    def __iadd__(self, values):
        result = super().__iadd__(_wrap_nested(v, self._save) for v in values)
        self._save()
        return result

    def __imul__(self, count):
        result = super().__imul__(count)
        self._save()
        return result

    def append(self, value):
        super().append(_wrap_nested(value, self._save))
        self._save()

    def extend(self, values):
        super().extend(_wrap_nested(v, self._save) for v in values)
        self._save()

    def insert(self, index, value):
        super().insert(index, _wrap_nested(value, self._save))
        self._save()

    def remove(self, value):
        super().remove(value)
        self._save()

    def pop(self, index=-1):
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

    def copy(self):
        return _unwrap_nested(self)


class PointerList(list):
    """Pointer to list saved in database - persists every mutation."""

    def __init__(
        self,
        db,
        module: str,
        key: str,
        default: typing.Any | None = None,
    ):
        self._db = db
        self._module = module
        self._key = key
        self._default = default
        initial = db.get(module, key, default) or []
        super().__init__(_wrap_nested(v, self._save) for v in initial)

    @property
    def data(self) -> list:
        return _unwrap_nested(self)

    @data.setter
    def data(self, value: list):
        super().clear()
        super().extend(_wrap_nested(v, self._save) for v in value)
        self._save()

    def __repr__(self):
        return f"PointerList({_unwrap_nested(self)})"

    def __str__(self):
        return f"PointerList({_unwrap_nested(self)})"

    def __delitem__(self, __i):
        a = super().__delitem__(__i)
        self._save()
        return a

    def __setitem__(self, __i, __v):
        if isinstance(__i, slice):
            wrapped = [_wrap_nested(v, self._save) for v in __v]
            a = super().__setitem__(__i, wrapped)
        else:
            a = super().__setitem__(__i, _wrap_nested(__v, self._save))
        self._save()
        return a

    def __iadd__(self, __x):
        a = super().__iadd__(_wrap_nested(v, self._save) for v in __x)
        self._save()
        return a

    def __imul__(self, __x):
        a = super().__imul__(__x)
        self._save()
        return a

    def append(self, value):
        super().append(_wrap_nested(value, self._save))
        self._save()

    def extend(self, value):
        super().extend(_wrap_nested(v, self._save) for v in value)
        self._save()

    def insert(self, index, value):
        super().insert(index, _wrap_nested(value, self._save))
        self._save()

    def remove(self, value):
        super().remove(value)
        self._save()

    def pop(self, index=-1):
        a = super().pop(index)
        self._save()
        return a

    def clear(self):
        super().clear()
        self._save()

    def sort(self, *args, **kwargs):
        super().sort(*args, **kwargs)
        self._save()

    def reverse(self):
        super().reverse()
        self._save()

    def tolist(self) -> list:
        return _unwrap_nested(self)

    def _save(self):
        self._db.set(self._module, self._key, _unwrap_nested(self))


class PointerDict(dict):
    """Pointer to dict saved in database - persists every mutation."""

    def __init__(
        self,
        db,
        module: str,
        key: str,
        default: typing.Any | None = None,
    ):
        self._db = db
        self._module = module
        self._key = key
        self._default = default
        saved = db.get(module, key, None)
        initial = saved if isinstance(saved, dict) else (default or {})
        super().__init__({k: _wrap_nested(v, self._save) for k, v in initial.items()})

    @property
    def data(self) -> dict:
        return _unwrap_nested(self)

    @data.setter
    def data(self, value: dict):
        super().clear()
        super().update({k: _wrap_nested(v, self._save) for k, v in value.items()})
        self._save()

    def __repr__(self):
        return f"PointerDict({_unwrap_nested(self)})"

    def __str__(self):
        return f"PointerDict({_unwrap_nested(self)})"

    def __delitem__(self, __i):
        a = super().__delitem__(__i)
        self._save()
        return a

    def __setitem__(self, __i, __v):
        a = super().__setitem__(__i, _wrap_nested(__v, self._save))
        self._save()
        return a

    def __ior__(self, __x):
        if isinstance(__x, dict):
            wrapped = {k: _wrap_nested(v, self._save) for k, v in __x.items()}
        else:
            wrapped = [(k, _wrap_nested(v, self._save)) for k, v in __x]
        a = super().__ior__(wrapped)
        self._save()
        return a

    def pop(self, __i, *args):
        existed = __i in self
        a = super().pop(__i, *args)
        if existed:
            self._save()
        return a

    def popitem(self):
        a = super().popitem()
        self._save()
        return a

    def clear(self):
        super().clear()
        self._save()

    def update(self, *args, **kwargs):
        merged = dict(*args, **kwargs)
        super().update({k: _wrap_nested(v, self._save) for k, v in merged.items()})
        self._save()

    def setdefault(self, __key, __default=None):
        existed = __key in self
        wrapped = _wrap_nested(__default, self._save) if not existed else None
        result = super().setdefault(__key, wrapped)
        if not existed:
            self._save()
        return result

    def todict(self) -> dict:
        return _unwrap_nested(self)

    def _save(self):
        self._db.set(self._module, self._key, _unwrap_nested(self))


class SafeClientProxy:
    """
    Wraps Telethon client with restricted API for hikka modules.

    Only exposes safe methods; blocks sensitive operations (call,
    invite, promote, delete_account, etc.).
    """

    _ALLOWED = frozenset(
        {
            "send_message",
            "send_file",
            "edit_message",
            "delete_messages",
            "get_entity",
            "get_me",
            "get_dialogs",
            "get_messages",
            "get_permissions",
            "get_full_user",
            "get_full_channel",
            "get_fulluser",
            "get_fullchannel",
            "force_get_entity",
            "get_perms_cached",
            "resolve_entity",
            "forward_messages",
            "get_common_chats",
            "is_bot",
            "parse_mode",
        }
    )

    _ALLOWED_CALLS = frozenset(
        {
            "GetHistoryRequest",
            "GetDialogsRequest",
            "CheckUsernameRequest",
            "UpdateUsernameRequest",
            "GetFullUserRequest",
            "GetFullChannelRequest",
            "GetCommonChatsRequest",
        }
    )

    def __init__(self, client, owner_id: int | None = None):
        self._client = client
        self._owner_id = owner_id or getattr(client, "tg_id", None)
        self._compat_cache: dict[tuple, tuple[float, typing.Any]] = {}

    def _cache_get(self, key: tuple):
        entry = self._compat_cache.get(key)
        if entry is None:
            return _MISSING
        expires_at, value = entry
        if expires_at > time.monotonic():
            return value
        self._compat_cache.pop(key, None)
        return _MISSING

    def _cache_set(self, key: tuple, value: typing.Any, exp: float) -> None:
        if exp <= 0:
            return
        now = time.monotonic()
        if len(self._compat_cache) >= 256:
            for k in [k for k, (e, _) in self._compat_cache.items() if e <= now]:
                self._compat_cache.pop(k, None)
            if len(self._compat_cache) >= 256:
                self._compat_cache.pop(next(iter(self._compat_cache)), None)
        self._compat_cache[key] = (now + exp, value)

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(f"Access denied: {name}")

        target = getattr(self._client, name, None)
        if target is None or name not in self._ALLOWED:
            raise AttributeError(
                f"SafeClientProxy: '{name}' is not allowed for modules"
            )
        return target

    async def __call__(self, request, *args, **kwargs):
        """Block MTProto calls except whitelisted ones."""
        req_name = type(request).__name__
        if req_name not in self._ALLOWED_CALLS:
            raise RuntimeError(
                f"SafeClientProxy: MTProto call '{req_name}' is not allowed "
                f"for modules"
            )
        return await self._client(request, *args, **kwargs)

    @property
    def tg_id(self) -> int | None:
        return self._owner_id

    @property
    def _bot(self) -> typing.Any:
        """Aiogram bot reference (compat stub)."""
        return None

    # passthrough properties
    @property
    def parse_mode(self):
        return getattr(self._client, "parse_mode", "html")

    async def force_get_entity(self, entity):
        if hasattr(self._client, "force_get_entity"):
            return await self._client.force_get_entity(entity)
        return await self._client.get_entity(entity)

    async def get_perms_cached(
        self,
        entity,
        user=None,
        exp: int = 300,
        force: bool = False,
    ):
        if hasattr(self._client, "get_perms_cached"):
            return await self._client.get_perms_cached(
                entity, user=user, exp=exp, force=force
            )
        key = ("perms", getattr(entity, "id", entity), getattr(user, "id", user))
        if not force:
            cached = self._cache_get(key)
            if cached is not _MISSING:
                return cached
        result = await self._client.get_permissions(entity, user)
        self._cache_set(key, result, exp)
        return result

    async def get_fullchannel(
        self,
        channel,
        exp: int = 300,
        force: bool = False,
    ):
        if hasattr(self._client, "get_fullchannel"):
            return await self._client.get_fullchannel(channel, exp=exp, force=force)
        key = ("fullchannel", getattr(channel, "id", channel))
        if not force:
            cached = self._cache_get(key)
            if cached is not _MISSING:
                return cached
        from telethon.tl.functions.channels import GetFullChannelRequest

        result = await self._client(GetFullChannelRequest(channel))
        self._cache_set(key, result, exp)
        return result

    async def get_fulluser(
        self,
        user,
        exp: int = 300,
        force: bool = False,
    ):
        if hasattr(self._client, "get_fulluser"):
            return await self._client.get_fulluser(user, exp=exp, force=force)
        key = ("fulluser", getattr(user, "id", user))
        if not force:
            cached = self._cache_get(key)
            if cached is not _MISSING:
                return cached
        from telethon.tl.functions.users import GetFullUserRequest

        result = await self._client(GetFullUserRequest(user))
        self._cache_set(key, result, exp)
        return result


class SafeDatabaseProxy:
    """Wraps database access for modules - restricts to own namespace."""

    def __init__(self, db, module_name: str):
        self._db = db
        self._module_name = module_name

    def get(self, key: str, default: typing.Any = None) -> typing.Any:
        return self._db.get(self._module_name, key, default)

    def set(self, key: str, value: typing.Any) -> bool:
        return self._db.set(self._module_name, key, value)

    def __getitem__(self, key: str) -> typing.Any:
        return self.get(key)

    def __setitem__(self, key: str, value: typing.Any):
        self.set(key, value)

    def __contains__(self, key: str) -> bool:
        return self.get(key, _MISSING) is not _MISSING

    def keys(self):
        return self._db.keys(self._module_name)

    def values(self):
        return self._db.values(self._module_name)

    def items(self):
        return self._db.items(self._module_name)

    def get_key(self, key: str, default: typing.Any = None) -> typing.Any:
        return self.get(key, default)

    def PointerList(self, key: str, default: list | None = None) -> PointerList:
        return PointerList(self._db, self._module_name, key, default)

    def PointerDict(self, key: str, default: dict | None = None) -> PointerDict:
        return PointerDict(self._db, self._module_name, key, default)


class SafeInlineProxy:
    """Wraps inline manager for modules with restricted access."""

    def __init__(self, inline_proxy, module_name: str):
        self._inline = inline_proxy
        self._module_name = module_name

    @property
    def _bot(self) -> typing.Any:
        """Aiogram bot reference (compat stub)."""
        return getattr(self._inline, "_bot", None)

    @property
    def bot(self) -> typing.Any:
        return self._bot

    @property
    def bot_username(self) -> str:
        return getattr(self._inline, "bot_username", "")

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(f"SafeInlineProxy: access denied: {name}")
        return getattr(self._inline, name)

    async def form(self, *args, **kwargs):
        if hasattr(self._inline, "form"):
            return await self._inline.form(*args, **kwargs)
        logger.warning("InlineProxy.form not implemented")
        return False

    async def gallery(self, *args, **kwargs):
        if hasattr(self._inline, "gallery"):
            return await self._inline.gallery(*args, **kwargs)
        logger.warning("InlineProxy.gallery not implemented")
        return False

    async def list(self, *args, **kwargs):
        if hasattr(self._inline, "list"):
            return await self._inline.list(*args, **kwargs)
        logger.warning("InlineProxy.list not implemented")
        return False

    async def query_gallery(self, *args, **kwargs):
        if hasattr(self._inline, "query_gallery"):
            return await self._inline.query_gallery(*args, **kwargs)
        logger.warning("InlineProxy.query_gallery not implemented")
        return False


class SafeAllModulesProxy:
    """Wrapper that provides safe .client, .db, .inline to every module."""

    def __init__(
        self,
        real_allmodules,
        safe_client: SafeClientProxy | None = None,
        safe_allclients=None,
        safe_db: SafeDatabaseProxy | None = None,
        safe_inline: SafeInlineProxy | None = None,
    ):
        self._target = real_allmodules
        self.client = safe_client or real_allmodules.client
        self.allclients = safe_allclients or getattr(
            real_allmodules, "allclients", None
        )
        self.db = safe_db or real_allmodules.db
        self.inline = safe_inline or getattr(real_allmodules, "inline", None)

    def __getattr__(self, name: str):
        return getattr(self._target, name)

    def __call__(self, *args, **kwargs):
        return self._target(*args, **kwargs)

    def _get_real_allmodules(self):
        return self._target


_MISSING = object()
