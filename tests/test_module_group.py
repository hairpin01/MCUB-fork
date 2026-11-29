# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.lib.loader.security import (
    SecurityChats,
    _COMMAND_REGISTRIES,
    _owns_target,
    _sync_module_group,
)



def _fake_kernel(*, mod_owner="test_mod", commands=(), guest=(), inline=(), bot=()):
    """Return a kernel-like object with given registries."""
    cmd_handlers = {}
    cmd_owners = {}
    for c in commands:
        cmd_handlers[c] = MagicMock()
        cmd_owners[c] = mod_owner
    guest_handler = {}
    guest_owners = {}
    for c in guest:
        guest_handler[c] = MagicMock()
        guest_owners[c] = mod_owner
    inline_handlers = {}
    inline_owners = {}
    for c in inline:
        inline_handlers[c] = MagicMock()
        inline_owners[c] = mod_owner
    bot_handlers = {}
    bot_owners = {}
    for c in bot:
        bot_handlers[c] = (f"pattern_{c}", MagicMock())
        bot_owners[c] = mod_owner

    db_store = {}

    async def db_get(mod, key):
        return db_store.get(key)

    async def db_set(mod, key, value):
        db_store[key] = value

    security = SecurityChats()
    security._group_sync_lock = asyncio.Lock()

    kernel = SimpleNamespace(
        command_handlers=cmd_handlers,
        command_owners=cmd_owners,
        guest_handler=guest_handler,
        guest_handler_owners=guest_owners,
        inline_handlers=inline_handlers,
        inline_handlers_owners=inline_owners,
        bot_command_handlers=bot_handlers,
        bot_command_owners=bot_owners,
        db=SimpleNamespace(db_get=db_get, db_set=db_set),
        security=security,
    )
    security.kernel = kernel
    return kernel



@pytest.mark.parametrize("namespace,cmd,expected", [
    ("userbot", "ping", True),
    ("guest", "ping", True),
    ("inline", "ping", True),
    ("bot", "ping", True),
    ("userbot", "missing", False),
    ("guest", "missing", False),
    ("inline", "missing", False),
    ("bot", "missing", False),
])
def test_owns_target_match(namespace, cmd, expected):
    kernel = _fake_kernel(commands=["ping"], guest=["ping"], inline=["ping"], bot=["ping"])
    assert _owns_target(kernel, "test_mod", f"{namespace}:{cmd}") == expected


def test_owns_target_wrong_owner():
    kernel = _fake_kernel(commands=["ping"])
    assert not _owns_target(kernel, "other_mod", "userbot:ping")


def test_owns_target_empty_inputs():
    kernel = _fake_kernel()
    assert not _owns_target(kernel, None, "userbot:ping")
    assert not _owns_target(kernel, "test_mod", "")
    assert not _owns_target(kernel, "test_mod", "*")
    assert not _owns_target(kernel, "test_mod", "unknown:cmd")



@pytest.mark.asyncio
async def test_sync_creates_group_and_generated_permissions():
    kernel = _fake_kernel(commands=["run_service"], guest=["run_service"], inline=["run_service"])
    await _sync_module_group(kernel, "test_mod", "service")

    raw = await kernel.db.db_get("irrelevant", "groups")
    groups = json.loads(raw)
    assert "service" in groups
    g = groups["service"]
    assert g["module"] == "test_mod"
    assert g["users"] == []

    perms = {(r["target"], r.get("module_generated", False)) for r in g["permissions"]}
    assert ("userbot:run_service", True) in perms
    assert ("guest:run_service", True) in perms
    assert ("inline:run_service", True) in perms
    # bot not registered
    assert not any(t.startswith("bot:") for t, _ in perms)


@pytest.mark.asyncio
async def test_sync_preserves_users_and_manual_rules():
    kernel = _fake_kernel(commands=["cmd1"])
    await _sync_module_group(kernel, "test_mod", "g")
    await kernel.db.db_set(
        "security", "groups",
        json.dumps({
            "g": {
                "module": "test_mod",
                "users": [123, 456],
                "permissions": [
                    {"type": "command", "target": "userbot:cmd1", "allow": "all", "module_generated": True},
                    {"type": "command", "target": "userbot:manual_extra", "allow": "chat"},
                ],
            },
        }),
    )
    kernel.security.invalidate_cache()

    await _sync_module_group(kernel, "test_mod", "g")

    raw = await kernel.db.db_get("irrelevant", "groups")
    groups = json.loads(raw)
    g = groups["g"]
    assert g["users"] == [123, 456]
    manual = [r for r in g["permissions"] if not r.get("module_generated")]
    assert len(manual) == 1
    assert manual[0]["target"] == "userbot:manual_extra"
    generated = [r for r in g["permissions"] if r.get("module_generated")]
    assert len(generated) == 1
    assert generated[0]["target"] == "userbot:cmd1"


@pytest.mark.asyncio
async def test_sync_ownership_conflict():
    kernel = _fake_kernel(commands=["a"])
    await _sync_module_group(kernel, "owner_a", "lock")
    with pytest.raises(ValueError, match="another owner"):
        await _sync_module_group(kernel, "owner_b", "lock")


@pytest.mark.asyncio
async def test_sync_refresh_adds_new_commands():
    kernel = _fake_kernel(commands=["old"])
    await _sync_module_group(kernel, "test_mod", "g")

    kernel.command_handlers["new"] = MagicMock()
    kernel.command_owners["new"] = "test_mod"
    await _sync_module_group(kernel, "test_mod", "g")

    raw = await kernel.db.db_get("irrelevant", "groups")
    groups = json.loads(raw)
    perms = [r["target"] for r in groups["g"]["permissions"] if r.get("module_generated")]
    assert "userbot:old" in perms
    assert "userbot:new" in perms


@pytest.mark.asyncio
async def test_sync_invalid_name():
    kernel = _fake_kernel()
    with pytest.raises(ValueError):
        await _sync_module_group(kernel, "mod", "")
    with pytest.raises(ValueError):
        await _sync_module_group(kernel, "mod", "bad name")



@pytest.mark.asyncio
async def test_is_allow_module_group_userbot():
    security = SecurityChats()
    kernel = SimpleNamespace(
        command_handlers={"ping": MagicMock()},
        command_owners={"ping": "test_mod"},
        guest_handler={},
        guest_handler_owners={},
        inline_handlers={},
        inline_handlers_owners={},
        bot_command_handlers={},
        bot_command_owners={},
    )
    security.kernel = kernel
    await security._ensure_cache_loaded()
    security._groups_cache = {
        "service": {
            "module": "test_mod",
            "users": [42],
            "permissions": [
                {"type": "command", "target": "userbot:ping", "allow": "all", "module_generated": True},
            ],
        },
    }

    assert await security.is_allow("command", "userbot:ping", 42)
    assert not await security.is_allow("command", "userbot:ping", 43)


@pytest.mark.asyncio
async def test_is_allow_module_group_stale_permission_ignored():
    """If module no longer owns the command, generated permission is skipped."""
    security = SecurityChats()
    kernel = SimpleNamespace(
        command_handlers={"ping": MagicMock()},
        command_owners={"ping": "other_mod"},
        guest_handler={},
        guest_handler_owners={},
        inline_handlers={},
        inline_handlers_owners={},
        bot_command_handlers={},
        bot_command_owners={},
    )
    security.kernel = kernel
    await security._ensure_cache_loaded()
    security._groups_cache = {
        "service": {
            "module": "test_mod",
            "users": [42],
            "permissions": [
                {"type": "command", "target": "userbot:ping", "allow": "all", "module_generated": True},
            ],
        },
    }

    assert not await security.is_allow("command", "userbot:ping", 42)


@pytest.mark.asyncio
async def test_is_allow_module_group_guest_and_inline():
    security = SecurityChats()
    kernel = SimpleNamespace(
        command_handlers={},
        command_owners={},
        guest_handler={"run": MagicMock()},
        guest_handler_owners={"run": "m"},
        inline_handlers={"q": MagicMock()},
        inline_handlers_owners={"q": "m"},
        bot_command_handlers={},
        bot_command_owners={},
    )
    security.kernel = kernel
    await security._ensure_cache_loaded()
    security._groups_cache = {
        "g": {
            "module": "m",
            "users": [1],
            "permissions": [
                {"type": "command", "target": "guest:run", "allow": "all", "module_generated": True},
                {"type": "command", "target": "inline:q", "allow": "all", "module_generated": True},
            ],
        },
    }

    assert await security.is_allow("command", "guest:run", 1)
    assert await security.is_allow("command", "inline:q", 1)
    assert not await security.is_allow("command", "bot:run", 1)


@pytest.mark.asyncio
async def test_is_allow_module_group_non_member_denied():
    security = SecurityChats()
    kernel = SimpleNamespace(
        command_handlers={"x": MagicMock()},
        command_owners={"x": "m"},
        guest_handler={},
        guest_handler_owners={},
        inline_handlers={},
        inline_handlers_owners={},
        bot_command_handlers={},
        bot_command_owners={},
    )
    security.kernel = kernel
    await security._ensure_cache_loaded()
    security._groups_cache = {
        "g": {
            "module": "m",
            "users": [100],
            "permissions": [
                {"type": "command", "target": "userbot:x", "allow": "all", "module_generated": True},
            ],
        },
    }

    assert await security.is_allow("command", "userbot:x", 100)
    assert not await security.is_allow("command", "userbot:x", 200)
    assert not await security.is_allow("command", "userbot:x", None)



@pytest.mark.asyncio
async def test_proxy_ensure_security_group():
    """End-to-end: proxy calls _sync_module_group and lands in db."""
    from core.lib.loader.kernel_proxy import ModuleKernelProxy

    kernel = _fake_kernel(commands=["hello"], guest=["hello"])

    class FakeKernel:
        def __getattribute__(self, name):
            raise AttributeError

    # Patch proxy internals to point to our fake kernel
    inner = SimpleNamespace(__init__=None)
    object.__setattr__(inner, "_kernel", kernel)
    object.__setattr__(inner, "module_name", "test_mod")
    object.__setattr__(inner, "_module_name", "test_mod")

    result = await ModuleKernelProxy.ensure_security_group(inner, "svc")
    assert result == "svc"

    raw = await kernel.db.db_get("", "groups")
    groups = json.loads(raw)
    assert "svc" in groups
    targets = [r["target"] for r in groups["svc"]["permissions"] if r.get("module_generated")]
    assert "userbot:hello" in targets
    assert "guest:hello" in targets
