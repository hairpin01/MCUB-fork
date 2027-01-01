# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import asyncio
import inspect
import logging
import time
import types
from typing import NamedTuple

logger = logging.getLogger(__name__)

OWNER = 1 << 0
SUDO = 1 << 1
SUPPORT = 1 << 2
GROUP_OWNER = 1 << 3
GROUP_ADMIN_ADD_ADMINS = 1 << 4
GROUP_ADMIN_CHANGE_INFO = 1 << 5
GROUP_ADMIN_BAN_USERS = 1 << 6
GROUP_ADMIN_DELETE_MESSAGES = 1 << 7
GROUP_ADMIN_PIN_MESSAGES = 1 << 8
GROUP_ADMIN_INVITE_USERS = 1 << 9
GROUP_ADMIN = 1 << 10
GROUP_MEMBER = 1 << 11
PM = 1 << 12
EVERYONE = 1 << 13

GROUP_ADMIN_ANY = (
    GROUP_ADMIN_ADD_ADMINS
    | GROUP_ADMIN_CHANGE_INFO
    | GROUP_ADMIN_BAN_USERS
    | GROUP_ADMIN_DELETE_MESSAGES
    | GROUP_ADMIN_PIN_MESSAGES
    | GROUP_ADMIN_INVITE_USERS
    | GROUP_ADMIN
)

DEFAULT_PERMISSIONS = OWNER
PUBLIC_PERMISSIONS = GROUP_OWNER | GROUP_ADMIN_ANY | GROUP_MEMBER | PM
ALL = (1 << 13) - 1

BITMAP: dict[str, int] = {
    "OWNER": OWNER,
    "GROUP_OWNER": GROUP_OWNER,
    "GROUP_ADMIN_ADD_ADMINS": GROUP_ADMIN_ADD_ADMINS,
    "GROUP_ADMIN_CHANGE_INFO": GROUP_ADMIN_CHANGE_INFO,
    "GROUP_ADMIN_BAN_USERS": GROUP_ADMIN_BAN_USERS,
    "GROUP_ADMIN_DELETE_MESSAGES": GROUP_ADMIN_DELETE_MESSAGES,
    "GROUP_ADMIN_PIN_MESSAGES": GROUP_ADMIN_PIN_MESSAGES,
    "GROUP_ADMIN_INVITE_USERS": GROUP_ADMIN_INVITE_USERS,
    "GROUP_ADMIN": GROUP_ADMIN,
    "GROUP_MEMBER": GROUP_MEMBER,
    "PM": PM,
    "EVERYONE": EVERYONE,
}


def _sec(func, flags: int):
    prev = getattr(func, "security", 0)
    func.security = prev | OWNER | flags
    return func


def _deprecated_sec(name: str):
    def decorator(func):
        return func

    return decorator


def owner(func):
    return _sec(func, OWNER)


def group_owner(func):
    return _sec(func, GROUP_OWNER)


def group_admin(func):
    return _sec(func, GROUP_ADMIN)


def group_admin_add_admins(func):
    return _sec(func, GROUP_ADMIN_ADD_ADMINS)


def group_admin_change_info(func):
    return _sec(func, GROUP_ADMIN_CHANGE_INFO)


def group_admin_ban_users(func):
    return _sec(func, GROUP_ADMIN_BAN_USERS)


def group_admin_delete_messages(func):
    return _sec(func, GROUP_ADMIN_DELETE_MESSAGES)


def group_admin_pin_messages(func):
    return _sec(func, GROUP_ADMIN_PIN_MESSAGES)


def group_admin_invite_users(func):
    return _sec(func, GROUP_ADMIN_INVITE_USERS)


def group_member(func):
    return _sec(func, GROUP_MEMBER)


def pm(func):
    return _sec(func, PM)


def unrestricted(func):
    return _sec(func, ALL)


def inline_everyone(func):
    return _sec(func, EVERYONE)


class SecurityGroup(NamedTuple):
    name: str
    users: list[int]
    permissions: list[dict]

    def todict(self) -> dict:
        return {
            "name": self.name,
            "users": list(self.users),
            "permissions": list(self.permissions),
        }


class SecurityChecker:
    """
    Runtime permission checker for Hikka/Heroku modules.
    Validates user permissions against command security bitmaps.
    """

    MAX_CACHE_SIZE = 512
    CACHE_TTL = 60.0

    def __init__(self, client=None, db=None, owner_id: int | None = None):
        self._client = client
        self._db = db
        self._owner_id = owner_id
        self._cache: dict[str, tuple[float, int]] = {}
        self._inflight: dict[str, asyncio.Task[int]] = {}

        self.owner: int | None = owner_id
        self.sudo: list[int] = []
        self.support: list[int] = []
        self.groups: list[SecurityGroup] = []

        if db is not None:
            self._load_from_db()

    def _load_from_db(self):
        try:
            sec = self._db.get("heroku.security", "config", {})
            self.owner = sec.get("owner", self._owner_id)
            self.sudo = sec.get("sudo", [])
            self.support = sec.get("support", [])
            self.groups = [SecurityGroup(**g) for g in sec.get("groups", [])]
        except Exception:
            pass

    @property
    def all_users(self) -> list[int]:
        users = set()
        if self.owner:
            users.add(self.owner)
        users.update(self.sudo)
        users.update(self.support)
        return list(users)

    def get_flags(self, target) -> int:
        if callable(target):
            return getattr(target, "security", DEFAULT_PERMISSIONS)
        user_id = target
        flags = 0
        if user_id == self.owner:
            flags |= OWNER | SUDO | SUPPORT
        if user_id in self.sudo:
            flags |= SUDO | SUPPORT
        if user_id in self.support:
            flags |= SUPPORT
        return flags

    @staticmethod
    def _is_handler_arg(obj) -> bool:
        if isinstance(obj, int):
            return True
        if inspect.isroutine(obj):
            return True
        sec = getattr(obj, "security", None)
        return isinstance(sec, int)

    @classmethod
    def _resolve_check_args(cls, args, kwargs):
        func = kwargs.get("func")
        event = kwargs.get("message")
        if event is None:
            event = kwargs.get("event")

        if len(args) == 2:
            first, second = args
            first_is_handler = cls._is_handler_arg(first)
            second_is_handler = cls._is_handler_arg(second)
            if first_is_handler and not second_is_handler:
                func, event = first, second
            elif second_is_handler and not first_is_handler:
                event, func = first, second
            else:
                func, event = first, second
        elif len(args) == 1:
            only = args[0]
            if func is None and cls._is_handler_arg(only):
                func = only
            elif event is None:
                event = only

        user_id = kwargs.get("user_id")
        return func, event, user_id

    async def check(self, *args, **kwargs) -> bool:
        func, event, explicit_user_id = self._resolve_check_args(args, kwargs)
        if isinstance(func, int):
            security = func
        else:
            security = getattr(func, "security", 0)
        if not security:
            return True

        if security & EVERYONE:
            return True

        user_id = explicit_user_id
        if user_id is None and event is not None:
            user_id = getattr(getattr(event, "from_user", None), "id", None)
            if user_id is None:
                user_id = getattr(event, "sender_id", None)
        if user_id is None:
            return False

        user_flags = self.get_flags(user_id)

        if security & OWNER and (user_flags & OWNER):
            return True
        if security & (SUDO | SUPPORT) and (user_flags & (SUDO | SUPPORT)):
            return True

        chat_id = getattr(event, "chat_id", None) if event is not None else None
        if chat_id is None and event is not None:
            msg = getattr(event, "message", None) or getattr(event, "_event", None)
            chat_id = getattr(msg, "chat_id", None) if msg else None

        if security & PM and chat_id is not None and chat_id == user_id:
            return True

        if (
            chat_id is not None
            and isinstance(chat_id, int)
            and chat_id > 0
            and security & PM
        ):
            return True

        if (
            chat_id is not None
            and isinstance(chat_id, int)
            and chat_id < 0
            and security & GROUP_MEMBER
        ):
            return True

        if (
            chat_id is not None
            and isinstance(chat_id, int)
            and chat_id < 0
            and (security & (GROUP_ADMIN_ANY | GROUP_OWNER))
        ):
            admin_flags = await self._get_admin_flags(chat_id, user_id)
            if admin_flags is not None:
                if security & admin_flags & GROUP_ADMIN_ANY:
                    return True
                if security & admin_flags & GROUP_OWNER:
                    return True

        return False

    def _evict_cache(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._cache.items() if exp <= now]
        for key in expired:
            self._cache.pop(key, None)
        while len(self._cache) >= self.MAX_CACHE_SIZE:
            self._cache.pop(next(iter(self._cache)), None)

    async def _get_admin_flags(self, chat_id: int, user_id: int) -> int | None:
        cache_key = f"{chat_id}:{user_id}"
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None:
            expires_at, flags = cached
            if expires_at > now:
                return flags
            self._cache.pop(cache_key, None)

        if self._client is None:
            return None

        inflight = self._inflight.get(cache_key)
        if inflight is not None and not inflight.done():
            return await inflight

        task = asyncio.create_task(self._resolve_admin_flags(chat_id, user_id))
        self._inflight[cache_key] = task
        try:
            return await task
        finally:
            if self._inflight.get(cache_key) is task:
                self._inflight.pop(cache_key, None)

    async def _resolve_admin_flags(self, chat_id: int, user_id: int) -> int:
        cache_key = f"{chat_id}:{user_id}"
        flags = 0

        if self._client is None:
            return flags

        try:
            entity = await self._client.get_entity(chat_id)
            participant = await self._client.get_permissions(entity, user_id)

            is_creator = bool(getattr(participant, "is_creator", False))
            is_admin = bool(getattr(participant, "is_admin", False))
            rights = getattr(participant, "admin_rights", None)

            if is_creator:
                flags |= GROUP_OWNER | GROUP_ADMIN_ANY | GROUP_MEMBER
            elif is_admin or rights:
                flags |= GROUP_ADMIN | GROUP_MEMBER
                source = rights if rights is not None else participant
                if getattr(source, "add_admins", False) or getattr(
                    participant, "add_admins", False
                ):
                    flags |= GROUP_ADMIN_ADD_ADMINS
                if getattr(source, "change_info", False) or getattr(
                    participant, "change_info", False
                ):
                    flags |= GROUP_ADMIN_CHANGE_INFO
                if getattr(source, "ban_users", False) or getattr(
                    participant, "ban_users", False
                ):
                    flags |= GROUP_ADMIN_BAN_USERS
                if getattr(source, "delete_messages", False) or getattr(
                    participant, "delete_messages", False
                ):
                    flags |= GROUP_ADMIN_DELETE_MESSAGES
                if getattr(source, "pin_messages", False) or getattr(
                    participant, "pin_messages", False
                ):
                    flags |= GROUP_ADMIN_PIN_MESSAGES
                if getattr(source, "invite_users", False) or getattr(
                    participant, "invite_users", False
                ):
                    flags |= GROUP_ADMIN_INVITE_USERS
            else:
                flags |= GROUP_MEMBER

            now = time.monotonic()
            self._evict_cache(now)
            self._cache[cache_key] = (now + self.CACHE_TTL, flags)
            return flags
        except Exception as e:
            logger.debug("Failed to resolve admin flags: %s", e)
            self._cache.pop(cache_key, None)
            return 0

    def clear_cache(self):
        self._cache.clear()


SecurityManager = SecurityChecker
sudo = _deprecated_sec("sudo")
support = _deprecated_sec("support")


class _SecurityModule(types.ModuleType):
    pass


_security_mod = _SecurityModule("__hikka_mcub_compat_security__")
for _name, _val in {
    "OWNER": OWNER,
    "SUDO": SUDO,
    "SUPPORT": SUPPORT,
    "GROUP_OWNER": GROUP_OWNER,
    "GROUP_ADMIN_ADD_ADMINS": GROUP_ADMIN_ADD_ADMINS,
    "GROUP_ADMIN_CHANGE_INFO": GROUP_ADMIN_CHANGE_INFO,
    "GROUP_ADMIN_BAN_USERS": GROUP_ADMIN_BAN_USERS,
    "GROUP_ADMIN_DELETE_MESSAGES": GROUP_ADMIN_DELETE_MESSAGES,
    "GROUP_ADMIN_PIN_MESSAGES": GROUP_ADMIN_PIN_MESSAGES,
    "GROUP_ADMIN_INVITE_USERS": GROUP_ADMIN_INVITE_USERS,
    "GROUP_ADMIN": GROUP_ADMIN,
    "GROUP_MEMBER": GROUP_MEMBER,
    "PM": PM,
    "EVERYONE": EVERYONE,
    "GROUP_ADMIN_ANY": GROUP_ADMIN_ANY,
    "DEFAULT_PERMISSIONS": DEFAULT_PERMISSIONS,
    "PUBLIC_PERMISSIONS": PUBLIC_PERMISSIONS,
    "ALL": ALL,
    "BITMAP": BITMAP,
    "owner": owner,
    "group_owner": group_owner,
    "group_admin": group_admin,
    "group_admin_add_admins": group_admin_add_admins,
    "group_admin_change_info": group_admin_change_info,
    "group_admin_ban_users": group_admin_ban_users,
    "group_admin_delete_messages": group_admin_delete_messages,
    "group_admin_pin_messages": group_admin_pin_messages,
    "group_admin_invite_users": group_admin_invite_users,
    "group_member": group_member,
    "pm": pm,
    "unrestricted": unrestricted,
    "inline_everyone": inline_everyone,
    "sudo": sudo,
    "support": support,
    "SecurityGroup": SecurityGroup,
    "SecurityChecker": SecurityChecker,
    "SecurityManager": SecurityManager,
}.items():
    setattr(_security_mod, _name, _val)
