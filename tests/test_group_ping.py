import pytest

from core.lib.loader.security import SecurityChats
from core.modules.security_module import SecurityModule


@pytest.mark.parametrize("spelling", ["ping", "userbot:ping", "command:userbot:ping"])
def test_group_grant_spelling(spelling):
    assert SecurityModule._grant_rule([spelling], legacy=True) == {
        "type": "command",
        "target": "userbot:ping",
        "allow": "all",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["ping", "userbot:ping"])
async def test_group_ping_access(stored):
    security = SecurityChats()
    await security._ensure_cache_loaded()
    rule = {"type": "command", "target": stored, "allow": "all"}
    security._groups_cache = {"ping": {"users": [42], "permissions": [rule]}}
    assert await security.is_allow("command", "userbot:ping", 42)
    assert not await security.is_allow("command", "userbot:ping", 43)
    for target in ("inline:ping", "bot:ping", "guest:ping", "userbot:other"):
        assert not await security.is_allow("command", target, 42)
    rule["allow"] = "chat"
    assert await security.is_allow("command", "userbot:ping", 42, "group")
    assert not await security.is_allow("command", "userbot:ping", 42, "private")
    rule["temp"] = 1
    assert not await security.is_allow("command", "userbot:ping", 42, "group")


from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock


@pytest.mark.asyncio
async def test_sgroup_user_resolver_uses_reply_sender():
    module = SimpleNamespace(
        _resolve_recipient=SecurityModule._resolve_recipient,
        args=lambda event: SimpleNamespace(args=["add", "operators"]),
        client=MagicMock(),
    )
    event = SimpleNamespace(
        is_reply=True,
        get_reply_message=AsyncMock(return_value=SimpleNamespace(sender_id=9876)),
    )
    assert await SecurityModule._resolve_user(module, event, index=2) == 9876
    module.client.get_entity.assert_not_called()


@pytest.mark.asyncio
async def test_sgroup_user_resolver_without_target_or_reply_is_safe():
    module = SimpleNamespace(
        _resolve_recipient=SecurityModule._resolve_recipient,
        args=lambda event: SimpleNamespace(args=["add", "operators"]),
        client=MagicMock(),
    )
    event = SimpleNamespace(is_reply=False)
    assert await SecurityModule._resolve_user(module, event, index=2) is None
    module.client.get_entity.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "user_id, expected",
    [
        (42, "uid=42 group=ADMIN,SUDO,helper,tester"),
        (1, "uid=1 group=SUDO"),
        (99, "uid=99 group=nobody"),
    ],
)
async def test_id_command_shows_user_id_and_default_security_groups(user_id, expected):
    from unittest.mock import AsyncMock

    module = SimpleNamespace(
        DB_KEY_GROUPS=SecurityModule.DB_KEY_GROUPS,
        DB_KEY_SUDO=SecurityModule.DB_KEY_SUDO,
        DB_KEY_ADMIN=SecurityModule.DB_KEY_ADMIN,
        kernel=SimpleNamespace(ADMIN_ID=1, get_prefix_for_sender=lambda _: "."),
        _resolve_user=AsyncMock(return_value=None),
        client=SimpleNamespace(get_entity=AsyncMock(return_value=None)),
        _db_get_json=AsyncMock(
            side_effect=[
                {
                    "tester": {"users": [42]},
                    "helper": {"users": ["42"]},
                    "other": {"users": [100]},
                },
                [42],
                [42],
            ]
        ),
        answer=AsyncMock(),
    )
    event = SimpleNamespace(sender_id=user_id)

    await SecurityModule.cmd_id(module, event)

    module.answer.assert_awaited_once_with(
        event, f"<code>{expected} prefix=.</code>", as_html=True
    )


def test_sgroup_deny_builds_block_rule():
    rule = SecurityModule._grant_rule(["userbot:restart", "--block"], legacy=True)
    assert rule["tag"] == "block"
    assert rule["target"] == "userbot:restart"
