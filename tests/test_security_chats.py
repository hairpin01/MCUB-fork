# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import json
from functools import partial
from mcub_utils.utils import parse_arguments
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.lib.kernel_lifecycle import KernelLifecycleMixin
from core.lib.loader.dispatcher import CommandDispatcher

from core.lib.loader.security import SecurityChats
from core.modules.security_module import SecurityModule


def _event(chat_id=100, sender_id=42, text="hello", message_id=7):
    message = SimpleNamespace(
        id=message_id,
        chat_id=chat_id,
        sender_id=sender_id,
        raw_text=text,
    )
    return SimpleNamespace(
        chat_id=chat_id,
        sender_id=sender_id,
        message=message,
        is_reply=False,
    )


def test_blacklisted_user_blocks_and_logs_warning():
    logger = MagicMock()
    security = SecurityChats(SimpleNamespace(logger=logger))
    security.blacklist_user(42)

    assert not security.can_process_event(
        _event(chat_id=100, sender_id=42, text=".ping"),
        module="test_module",
        action="watcher",
    )
    logger.warning.assert_called_once_with(
        "[security] blocked blacklisted user user_id=%s chat_id=%s text=%r",
        42,
        100,
        ".ping",
    )


def test_ignore_chat_blocks_only_that_chat():
    security = SecurityChats()
    security.ignore_chat(100)

    assert not security.can_process_event(_event(chat_id=100), action="command")
    assert security.can_process_event(_event(chat_id=200), action="command")


def test_allowed_chats_switch_scope_to_allowlist_mode():
    security = SecurityChats()
    security.set_allowed_chats([100])

    assert security.can_process_event(_event(chat_id=100), action="command")
    assert not security.can_process_event(_event(chat_id=200), action="command")


def test_module_scoped_rules_do_not_affect_other_modules():
    security = SecurityChats()
    security.ignore_chat(100, module="mod_a")

    assert not security.can_process_event(_event(chat_id=100), module="mod_a")
    assert security.can_process_event(_event(chat_id=100), module="mod_b")


def test_missing_chat_id_is_not_blocked_by_chat_allowlist():
    security = SecurityChats()
    security.set_allowed_chats([100])
    event = SimpleNamespace(sender_id=42, message=SimpleNamespace(raw_text="status"))

    assert security.can_process_event(event, action="event:userupdate")


@pytest.fixture
def role_kernel():
    db = SimpleNamespace(
        db_get=AsyncMock(
            side_effect=lambda module, key: {
                "sudo_users": "[43]",
                "admin_users": "[42]",
                "everyone_rules": '[{"type": "command", "target": "*"}]',
            }.get(key)
        )
    )
    kernel = SimpleNamespace(
        ADMIN_ID=1,
        db=db,
        aliases={},
        command_handlers={},
        command_owners={},
        config={},
        get_prefix_for_sender=lambda _: ".",
        register=SimpleNamespace(invoke=AsyncMock()),
    )
    kernel.security = SecurityChats(kernel)
    kernel.is_allow = kernel.security.is_allow

    def set_event_text(event, text):
        event.message.raw_text = text

    kernel._set_event_text = set_event_text
    return kernel


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command",
    [
        "addsudo",
        "unsudo",
        "addadmin",
        "unadmin",
        "sgroup",
        "tsec",
        "utsec",
        "security",
        "future_security_command",
    ],
)
async def test_security_module_commands_require_sudo(role_kernel, command):
    role_kernel.command_handlers[command] = AsyncMock()
    role_kernel.command_owners[command] = "security_module"
    target = f"userbot:{command}"

    assert await role_kernel.security.is_admin(42)
    assert not await role_kernel.security.is_sudo(42)
    assert not await role_kernel.is_allow("command", target, 42)
    assert not await role_kernel.is_allow("command", target, 44)
    assert await role_kernel.is_allow("command", target, 43)
    assert await role_kernel.is_allow("command", target, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command, aliases",
    [
        ("addsudo", {}),
        ("grant", {"grant": "addsudo"}),
        ("addsudo", {"addsudo": "missing"}),
    ],
)
async def test_dispatch_checks_addsudo_before_invoking_as_owner(
    role_kernel, command, aliases
):
    handler = AsyncMock()
    role_kernel.command_handlers["addsudo"] = handler
    role_kernel.command_owners["addsudo"] = "security_module"
    role_kernel.aliases = aliases
    dispatcher = CommandDispatcher(role_kernel)
    admin_event = _event(sender_id=42, text=f".{command} 99")
    sudo_event = _event(sender_id=43, text=f".{command} 99")
    admin_event.message.out = sudo_event.message.out = False

    assert await dispatcher.process_command(admin_event)
    role_kernel.register.invoke.assert_not_awaited()
    handler.assert_not_awaited()

    assert await dispatcher.process_command(sudo_event)
    handler.assert_awaited_once_with(sudo_event)
    role_kernel.register.invoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_can_still_dispatch_commands_from_other_modules(role_kernel):
    role_kernel.command_handlers["ping"] = AsyncMock()
    role_kernel.command_owners["ping"] = "ping_module"
    event = _event(sender_id=42, text=".ping")

    assert await CommandDispatcher(role_kernel).process_command(event)
    role_kernel.command_handlers["ping"].assert_awaited_once_with(event)
    role_kernel.register.invoke.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("recipient", ["all", "44"])
async def test_tsec_id_grant_replies_to_original_sender(role_kernel, recipient):
    store = {"groups": '{"tester": {"users": [44]}}'}
    role_kernel.db.db_get.side_effect = lambda module, key: store.get(key)
    role_kernel.db.db_set = AsyncMock(
        side_effect=lambda module, key, value: store.update({key: value})
    )
    role_kernel.is_admin_async = role_kernel.security.is_admin
    module = SimpleNamespace(
        kernel=role_kernel,
        _resolve_recipient=SecurityModule._resolve_recipient,
        db=role_kernel.db,
        answer=AsyncMock(),
        args=lambda event: parse_arguments(event.message.raw_text, prefix="."),
        get_prefix=lambda: ".",
        client=SimpleNamespace(get_entity=AsyncMock(return_value=None)),
    )
    for name in (
        "DB_MOD",
        "DB_KEY_GROUPS",
        "DB_KEY_SUDO",
        "DB_KEY_ADMIN",
        "DB_KEY_PERSONAL",
        "DB_KEY_EVERYONE",
        "_grant_rule",
        "_resolve_user",
    ):
        setattr(module, name, getattr(SecurityModule, name))
    module._resolve_user = partial(SecurityModule._resolve_user, module)
    module._db_get_json = partial(SecurityModule._db_get_json, module)
    module._db_set_json = partial(SecurityModule._db_set_json, module)
    role_kernel.command_owners["id"] = "security_module"
    role_kernel.command_handlers["id"] = partial(SecurityModule.cmd_id, module)
    dispatcher = CommandDispatcher(role_kernel)

    allowed = _event(sender_id=44, text=".id")
    allowed.message.out = False
    allowed.reply = AsyncMock()
    assert await dispatcher.process_command(allowed)
    allowed.reply.assert_not_awaited()

    grant = SimpleNamespace(sender_id=1, raw_text=f".tsec {recipient} userbot:id")
    await SecurityModule.cmd_tsec(module, grant)
    role_kernel.db.db_set.assert_awaited_once()
    assert await dispatcher.process_command(allowed)
    allowed.reply.assert_awaited_once_with(
        "<code>uid=44 group=tester</code>", parse_mode="html"
    )

    other = _event(sender_id=45, text=".id")
    other.message.out = False
    other.reply = AsyncMock()
    assert await dispatcher.process_command(other)
    if recipient == "all":
        other.reply.assert_awaited_once_with(
            "<code>uid=45 group=nobody</code>", parse_mode="html"
        )
    else:
        other.reply.assert_not_awaited()
    role_kernel.register.invoke.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("args", "expected"), [("", 44), (" 99", 99)])
async def test_incoming_id_parses_personal_prefix(role_kernel, args, expected):
    role_kernel.custom_prefix = "M"
    role_kernel.owner_prefixes = {"1": "!", "44": "??"}
    role_kernel.get_prefix_for_sender = partial(
        KernelLifecycleMixin.get_prefix_for_sender, role_kernel
    )
    store = {"personal_rules": {"44": [SecurityModule._grant_rule(["userbot:id"])]}}
    role_kernel.db.db_get.side_effect = lambda _, key: (
        json.dumps(store[key]) if key in store else None
    )
    module = SecurityModule.__new__(SecurityModule)
    module.kernel = role_kernel
    module.db = role_kernel.db
    module.client = SimpleNamespace(get_entity=AsyncMock(return_value=None))
    role_kernel.command_owners["id"] = "security_module"
    role_kernel.command_handlers["id"] = module.cmd_id
    event = _event(sender_id=44, text=f"??id{args}")
    event.message.out = False
    event.reply = AsyncMock()

    assert await CommandDispatcher(role_kernel).process_command(event)

    module.client.get_entity.assert_awaited_once_with(expected)
    event.reply.assert_awaited_once_with(
        f"<code>uid={expected} group=nobody</code>", parse_mode="html"
    )
    role_kernel.register.invoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_callback_category_matches_dispatch_target(role_kernel):
    rule = SecurityModule._grant_rule(["button:callback"])
    assert rule == {"type": "button", "target": "callback", "allow": "all"}
    assert SecurityModule._grant_rule(["button:callback"], allow_buttons=True) == rule
    assert SecurityModule._grant_rule(["button:callback"], legacy=True) == rule
    store = {"personal_rules": {"44": [rule]}}
    role_kernel.db.db_get.side_effect = lambda _, key: (
        json.dumps(store[key]) if key in store else None
    )
    assert await role_kernel.is_allow("button", "callback", 44)
    assert not await role_kernel.is_allow("button", "callback", 45)
    assert not await role_kernel.is_allow("command", "callback", 44)


@pytest.mark.parametrize(
    "target", ["callback:*", "input:token", "button:callback:x", "command:input:x"]
)
def test_tsec_rejects_button_targets(target):
    with pytest.raises(ValueError):
        SecurityModule._grant_rule([target])


@pytest.mark.asyncio
@pytest.mark.parametrize("recipient", ["all", "44"])
async def test_tsec_block_precedes_wildcard(role_kernel, recipient):
    grant = SecurityModule._grant_rule(["command:userbot:*"])
    block = SecurityModule._grant_rule(["command:userbot:restart", "--block"])
    assert block["tag"] == "block"
    assert not SecurityModule._same_grant(
        block, SecurityModule._grant_rule(["userbot:restart"])
    )
    store = {
        "everyone_rules": [grant],
        "personal_rules": {},
        "admin_users": [42],
        "sudo_users": [43],
    }
    if recipient == "all":
        store["everyone_rules"].append(block)
    else:
        store["personal_rules"][recipient] = [block]
    role_kernel.db.db_get.side_effect = lambda _, key: (
        json.dumps(store[key]) if key in store else None
    )
    check = role_kernel.is_allow
    assert await check("command", "userbot:ping", 44)
    assert not await check("command", "userbot:restart", 44)
    assert not await check("command", "guest:ping", 44)
    assert not await check("button", "callback:ping", 44)
    assert await check("button", "callback:ping", 44, allow_user=44)
    for uid in (42, 43, 45):
        assert await check("command", "userbot:restart", uid) == (recipient != "all")


@pytest.mark.asyncio
async def test_member_rows_show_cross_memberships(monkeypatch):
    module = object.__new__(SecurityModule)
    store = {
        module.DB_KEY_GROUPS: {
            "a&b": {"users": [1, 2, 3, 4], "user_meta": {"1": 10}},
            "extra": {"users": ["1"], "user_meta": {"1": 11}},
            "hidden": {"module": "mod", "users": [1]},
        },
        module.DB_KEY_ADMIN: ["1", "2", 5],
        module.DB_KEY_SUDO: [1, "3"],
        module._ROLE_META_KEYS["admin"]: {"1": 12},
        module._ROLE_META_KEYS["sudo"]: {"1": 13},
    }
    module._db_get_json = AsyncMock(side_effect=store.get)
    module._security_author_label = AsyncMock(
        side_effect=lambda author: f"by @{author}"
    )
    module.client = SimpleNamespace(
        get_entity=AsyncMock(
            side_effect=lambda uid: SimpleNamespace(
                first_name=f"User{uid}", last_name=None, username=f"user{uid}"
            )
        )
    )
    module.strings = MagicMock()
    module.strings.__getitem__.side_effect = lambda key: key
    module.strings.return_value = "1/2"
    monkeypatch.setattr(SecurityModule, "Button", MagicMock())

    for page in ("admin", "sudo"):
        text, _ = await module._security_view(page)
        assert 'id=1">@user1 (1)</a> · view_member_groups: a&amp;b, extra ' in text
        assert ("by @12" if page == "admin" else "by @13") in text
        assert "hidden" not in text
        if page == "admin":
            assert 'id=5">@user5 (5)</a> · view_member_groups: — ' in text

    text, _ = await module._security_view("custom")
    for uid, roles in enumerate(("ADMIN, SUDO", "ADMIN", "SUDO", "—"), 1):
        assert f'id={uid}">@user{uid} ({uid})</a> · view_member_roles: {roles} ' in text
    assert "by @10" in text
    second_group_text, _ = await module._security_view("custom", index=1)
    assert "by @11" in second_group_text

    text, _ = await module._security_view("module")
    assert 'id=1">@user1 (1)</a>' in text
    assert "view_member_roles" not in text
    assert "view_member_groups" not in text


@pytest.mark.asyncio
async def test_tsec_page_lists_and_restores_rule(monkeypatch):
    module = object.__new__(SecurityModule)
    grant = SecurityModule._grant_rule(["userbot:*"])
    block = SecurityModule._grant_rule(["userbot:restart", "--block"])
    store = {module.DB_KEY_EVERYONE: [grant], module.DB_KEY_PERSONAL: {"44": [block]}}
    module._db_get_json = AsyncMock(side_effect=store.get)
    module._db_set_json = AsyncMock(side_effect=store.__setitem__)
    module.strings = {
        key: key
        for key in (
            "view_module",
            "view_custom",
            "view_sudo",
            "view_admin",
            "view_tsec",
            "view_tsec_grants",
            "view_tsec_blocks",
            "view_tsec_help",
            "view_permissions",
            "view_no_permissions",
            "view_no_blocks",
            "view_members",
            "view_no_members",
            "view_delete",
            "view_refresh",
            "view_close",
            "view_prev",
            "view_next",
        )
    }
    module.strings["tsec_help"] = "rule types help"
    monkeypatch.setattr(SecurityModule, "Button", MagicMock())
    monkeypatch.setattr(
        SecurityModule,
        "kernel",
        SimpleNamespace(is_sudo=AsyncMock(return_value=True)),
        raising=False,
    )
    text, _ = await module._security_view("tsec")
    assert "all command:userbot:*" in text
    assert "command:userbot:restart" not in text
    block_text, _ = await module._security_view("tsec_blocks")
    assert "44 command:userbot:restart all --block" in block_text
    help_text, _ = await module._security_view("tsec_help")
    assert "rule types help" in help_text
    module._security_edit = AsyncMock()
    call = SimpleNamespace(sender_id=1)
    await module._security_delete(
        call, "tsec_blocks", 0, "44", None, "permissions", block
    )
    assert store[module.DB_KEY_PERSONAL]["44"] == []
    removal = module._security_edit.await_args.args[-1]
    await module._security_finish_removal(call, removal, True)
    assert store[module.DB_KEY_PERSONAL]["44"] == [block]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page,group,meta_key,initial_meta",
    [
        ("sudo", None, SecurityModule._ROLE_META_KEYS["sudo"], {"42": 7}),
        ("custom", "staff", SecurityModule.DB_KEY_GROUPS, {"42": 7}),
        ("sudo", None, SecurityModule._ROLE_META_KEYS["sudo"], {}),
    ],
)
async def test_member_removal_undo_restores_original_author(
    monkeypatch, page, group, meta_key, initial_meta
):
    module = object.__new__(SecurityModule)
    users_key = (
        module._ROLE_KEYS[page] if page in module._ROLE_KEYS else module.DB_KEY_GROUPS
    )
    if page == "custom":
        store = {
            module.DB_KEY_GROUPS: {
                group: {"users": [42], "user_meta": dict(initial_meta)}
            }
        }
    else:
        store = {users_key: [42], meta_key: dict(initial_meta)}
    module._db_get_json = AsyncMock(side_effect=store.get)
    module._db_set_json = AsyncMock(side_effect=store.__setitem__)
    module._security_edit = AsyncMock()
    module.strings = {"view_undo_unavailable": "unavailable"}
    monkeypatch.setattr(
        SecurityModule,
        "kernel",
        SimpleNamespace(is_sudo=AsyncMock(return_value=True)),
        raising=False,
    )
    call = SimpleNamespace(sender_id=99, answer=AsyncMock())

    await module._security_delete(call, page, 0, group, None, "users", 42)
    removal = module._security_edit.await_args.args[-1]
    await module._security_finish_removal(call, removal, True)

    if page == "custom":
        assert store[module.DB_KEY_GROUPS][group]["users"] == [42]
        if "42" in initial_meta:
            assert store[module.DB_KEY_GROUPS][group]["user_meta"]["42"] == 7
        else:
            assert "42" not in store[module.DB_KEY_GROUPS][group].get("user_meta", {})
    else:
        assert store[users_key] == [42]
        if "42" in initial_meta:
            assert store[meta_key]["42"] == 7
        else:
            assert "42" not in store[meta_key]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply_id", [None, 77])
async def test_incoming_command_keeps_reply_target(role_kernel, reply_id):
    sent = SimpleNamespace(id=8)
    role_kernel.client = SimpleNamespace(send_message=AsyncMock(return_value=sent))
    role_kernel._mark_command_event_processed = MagicMock()
    role_kernel.command_handlers["ping"] = AsyncMock()
    role_kernel.command_owners["ping"] = "ping_module"
    event = _event(sender_id=42, text=".ping")
    event.message.out = False
    event.message.reply_to_msg_id = reply_id
    assert await CommandDispatcher(role_kernel).process_command(event)
    role_kernel.client.send_message.assert_awaited_once_with(
        100, ".ping", reply_to=reply_id or event.message.id, parse_mode=None
    )
    role_kernel._mark_command_event_processed.assert_called_once_with(sent)
    role_kernel.command_handlers["ping"].assert_awaited_once_with(sent)
