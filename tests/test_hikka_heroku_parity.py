"""Comprehensive parity & regression tests for Heroku/Hikka compat in MCUB."""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
import types
from unittest.mock import AsyncMock

import pytest
from telethon.tl.custom.participantpermissions import ParticipantPermissions
from telethon.tl.types import (
    ChannelParticipantAdmin,
    ChannelParticipantCreator,
    ChatAdminRights,
)

from core.lib.loader.hikka_compat.config import (
    ConfigValue,
    ModuleConfig,
)
from core.lib.loader.hikka_compat.decorators import (
    InfiniteLoop,
    command,
    ratelimit,
    translatable_docstring,
)
from core.lib.loader.hikka_compat.fake_package import (
    _ensure_fake_package,
)
from core.lib.loader.hikka_compat.inline_types import BotInlineMessage, InlineQuery
from core.lib.loader.hikka_compat.proxies import (
    PointerDict,
    PointerList,
    SafeClientProxy,
)
from core.lib.loader.hikka_compat.runtime import (
    _make_hikka_client_proxy,
    _PointerDict,
    _PointerList,
)
from core.lib.loader.hikka_compat.security import (
    GROUP_ADMIN,
    SUDO,
    SUPPORT,
    SecurityChecker,
    SecurityGroup,
    SecurityManager,
    group_admin,
    group_admin_ban_users,
    group_admin_delete_messages,
    owner,
)
from core.lib.loader.hikka_compat.types import InlineDownError
from core.lib.loader.hikka_compat.validators import (
    Choice,
    Emoji,
    EntityLike,
    Float,
    Integer,
    LocalizedText,
    MultiChoice,
    RandomLink,
    RandomLinkList,
    Series,
    String,
    TelegramID,
    ValidationError,
    validators,
)


class TestValidatorsParity:
    def test_series_accepts_positional_validator_and_fixed_len(self) -> None:
        v = Series(Integer(), min_len=1, max_len=3)
        assert v.validate("1, 2, 3") == [1, 2, 3]
        with pytest.raises(ValidationError):
            v.validate("1, 2, 3, 4")

        fixed = Series(Integer(), fixed_len=2)
        assert fixed.validate(["10", "20"]) == [10, 20]
        with pytest.raises(ValidationError):
            fixed.validate(["10"])

        semi = Series(";", validator=Integer())
        assert semi.validate("4;5") == [4, 5]

    def test_string_exact_length_and_graphemes(self) -> None:
        v = String(length=4)
        assert v.validate("abcd") == "abcd"
        with pytest.raises(ValidationError):
            v.validate("abc")
        assert String(length=1).validate("👍🏽") == "👍🏽"

    def test_float_positional_bounds_and_comma_decimal(self) -> None:
        v = Float(0.5, 5.0)
        assert v.validate("2,5") == 2.5
        with pytest.raises(ValidationError):
            v.validate("0,1")
        with pytest.raises(ValidationError):
            v.validate("9.9")

    def test_choice_and_multichoice_stringified_match(self) -> None:
        c = Choice([1, 2, 3])
        assert c.validate("2") == 2

        mc = MultiChoice([1, 2, 3])
        assert mc.validate(["1", 1, "3"]) == [1, 3]

    def test_telegram_id_strips_channel_prefix_and_bounds(self) -> None:
        v = TelegramID()
        assert v.validate("-1001234567890") == 1234567890
        assert TelegramID(allow_zero=True).validate(0) == 0
        with pytest.raises(ValidationError):
            v.validate(0)
        with pytest.raises(ValidationError):
            v.validate(-5)

    def test_entity_like_normalizes_ids_and_usernames(self) -> None:
        v = EntityLike()
        assert v.validate("-1001234567890") == 1234567890
        assert v.validate("42") == 42
        assert v.validate("https://t.me/my_channel") == "@my_channel"
        assert v.validate("my_channel") == "@my_channel"
        assert v.validate("@my_channel") == "@my_channel"
        with pytest.raises(ValidationError):
            v.validate("not valid spaces!")

    def test_emoji_compound_graphemes_and_non_emoji_rejection(self) -> None:
        single = Emoji(length=1)
        for sample in ("🔥", "👍🏽", "🇺🇦", "❤️", "👨‍👩‍👧‍👦"):
            assert single.validate(sample) == sample
        with pytest.raises(ValidationError):
            single.validate("a")
        with pytest.raises(ValidationError):
            Emoji(min_len=1, max_len=2).validate("🔥🚀🌟")

        links = RandomLink().validate("https://a.example, https://b.example")
        assert isinstance(links, RandomLinkList)
        assert str(links) in {"https://a.example", "https://b.example"}
        assert bytes(links).decode("utf-8") in {
            "https://a.example",
            "https://b.example",
        }
        assert str(RandomLinkList()) == ""
        assert validators.LocalizedText is LocalizedText
        assert validators.RandomLinkList is RandomLinkList


class TestConfigParity:
    def test_config_value_and_module_config_preserve_explicit_none(self) -> None:
        cv = ConfigValue("opt", default="hello", doc="d", folder="General")
        assert cv.value == "hello"
        assert cv.folder == "General"
        cfg = ModuleConfig(cv)
        cfg["opt"] = None
        assert cfg["opt"] is None
        assert cfg.get("opt", "fallback") is None
        assert cfg.get("missing", "fallback") == "fallback"

        cv_init = ConfigValue("opt2", default="hello", value="override")
        assert cv_init.value == "override"

    def test_config_category_grouping_via_heroku_loader_import(self) -> None:
        _ensure_fake_package()
        heroku_loader = importlib.import_module("heroku.loader")
        cat = heroku_loader.ConfigCategory(
            "Main",
            heroku_loader.ConfigValue("a", 1, "doc a"),
            heroku_loader.ConfigValue("b", "x", "doc b"),
            doc=lambda: "Main category",
        )
        cfg = heroku_loader.ModuleConfig(
            cat, heroku_loader.ConfigValue("c", True, "doc c")
        )
        assert cfg["a"] == 1
        assert cfg["b"] == "x"
        assert cfg["c"] is True
        assert cfg.get_category("a") is cat
        assert cfg.get_category("c") is None
        assert cat.getdoc() == "Main category"
        assert dict(cfg.grouped_options()) == {"Main": ["a", "b"], None: ["c"]}


class TestDecoratorsAndSecurityParity:
    @pytest.mark.asyncio
    async def test_infinite_loop_restart_double_stop_and_immediate_cancel(self) -> None:
        first_run = asyncio.Event()
        second_run = asyncio.Event()
        runs = 0

        async def body(_mod):
            nonlocal runs
            runs += 1
            if runs == 1:
                first_run.set()
            elif runs >= 2:
                second_run.set()

        loop_obj = InfiniteLoop(body, interval=0.1)
        loop_obj.module_instance = object()
        loop_obj.start()
        await asyncio.wait_for(first_run.wait(), timeout=2.0)

        # Double stop before completion must resolve both waiters cleanly.
        w1 = loop_obj.stop()
        w2 = loop_obj.stop()
        await asyncio.wait_for(asyncio.gather(w1, w2), timeout=2.0)
        assert loop_obj._task is None
        assert loop_obj.status is False

        # Restart after stop works.
        loop_obj.start()
        await asyncio.wait_for(second_run.wait(), timeout=2.0)
        await asyncio.wait_for(loop_obj.stop(), timeout=2.0)
        assert runs >= 2

        # Immediate cancel before body runs cleans up _task.
        loop_obj.start()
        await asyncio.wait_for(loop_obj.stop(), timeout=2.0)
        assert loop_obj._task is None

    def test_ratelimit_tds_and_command_ru_en_docs(self) -> None:
        @ratelimit
        @command(ru_doc="Русское описание", en_doc="English doc")
        async def demo(self, message):
            return None

        assert demo.ratelimit is True
        assert demo.doc_ru == "Русское описание"
        assert demo.__doc_ru__ == "Русское описание"
        assert demo.doc_en == "English doc"
        assert translatable_docstring is not None

    @pytest.mark.asyncio
    async def test_support_does_not_grant_sudo(self) -> None:
        checker = SecurityChecker(owner_id=1)
        checker.sudo = [2]
        checker.support = [3]
        assert await checker.check(SUDO, user_id=3) is False
        assert await checker.check(SUPPORT, user_id=3) is True
        assert await checker.check(SUDO, user_id=2) is True
        assert await checker.check(SUPPORT, user_id=2) is True

    @pytest.mark.asyncio
    async def test_cancelled_waiter_preserves_shared_lookup(self) -> None:
        client = self._permission_client()
        started = asyncio.Event()
        release = asyncio.Event()

        async def get_entity(chat_id):
            started.set()
            await release.wait()
            return chat_id

        client.get_entity = get_entity
        checker = SecurityChecker(client=client)
        event = types.SimpleNamespace(sender_id=42, chat_id=-123)
        first = asyncio.create_task(checker.check(GROUP_ADMIN, event))
        await asyncio.wait_for(started.wait(), timeout=2)
        second = asyncio.create_task(checker.check(GROUP_ADMIN, event))
        await asyncio.sleep(0)
        first.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert await second
        assert client.calls == 1
        assert not checker._inflight

    @pytest.mark.asyncio
    async def test_cache_reset_discards_stale_admin_result(self) -> None:
        client = self._permission_client()
        checker = SecurityChecker(client=client)
        event = types.SimpleNamespace(sender_id=42, chat_id=-123)

        async def get_entity(chat_id):
            checker.clear_cache()
            return chat_id

        client.get_entity = get_entity
        assert not await checker.check(GROUP_ADMIN, event)
        assert not checker._cache

    @staticmethod
    def _permission_client():
        ban_only_admin = ParticipantPermissions(
            ChannelParticipantAdmin(
                user_id=42,
                promoted_by=1,
                date=None,
                admin_rights=ChatAdminRights(ban_users=True, delete_messages=False),
            ),
            False,
        )
        creator = ParticipantPermissions(
            ChannelParticipantCreator(
                user_id=77,
                admin_rights=ChatAdminRights(ban_users=True, delete_messages=True),
            ),
            False,
        )

        class FakePermClient:
            def __init__(self) -> None:
                self.calls = 0

            async def get_entity(self, chat_id):
                return chat_id

            async def get_permissions(self, entity, user_id):
                self.calls += 1
                if user_id == 42:
                    return ban_only_admin
                if user_id == 77:
                    return creator
                raise RuntimeError("chat admin required")

        return FakePermClient()

    @pytest.mark.asyncio
    async def test_security_manager_specific_admin_rights_real_telethon_perms_and_heroku_sig(
        self,
    ) -> None:
        client = self._permission_client()
        checker = SecurityChecker(client=client, owner_id=1)
        assert SecurityManager is SecurityChecker
        assert SecurityGroup("g", [1], []).todict() == {
            "name": "g",
            "users": [1],
            "permissions": [],
        }

        @group_admin_delete_messages
        async def del_cmd(message):
            return None

        @group_admin_ban_users
        async def ban_cmd(message):
            return None

        @group_admin
        async def any_admin_cmd(message):
            return None

        @owner
        async def owner_cmd(message):
            return None

        assert checker.get_flags(any_admin_cmd) & GROUP_ADMIN

        ev_admin = types.SimpleNamespace(sender_id=42, chat_id=-100999)
        # Admin with only ban_users MUST fail @group_admin_delete_messages
        assert await checker.check(del_cmd, ev_admin) is False
        # And pass @group_admin_ban_users and @group_admin (cached, no extra call)
        assert await checker.check(ban_cmd, ev_admin) is True
        assert await checker.check(any_admin_cmd, ev_admin) is True
        assert client.calls == 1

        # Heroku argument order: check(message, func) and kwargs check(message=..., func=...)
        assert await checker.check(ev_admin, ban_cmd) is True
        assert await checker.check(message=ev_admin, func=del_cmd) is False

        # Creator passes all admin checks
        ev_creator = types.SimpleNamespace(sender_id=77, chat_id=-100999)
        assert await checker.check(ev_creator, del_cmd) is True

        # Non-owner calling OWNER-only command in group makes NO Telegram API call
        calls_before = client.calls
        assert await checker.check(ev_admin, owner_cmd) is False
        assert client.calls == calls_before

        # Missing sender_id fails closed on protected handler
        ev_anon = types.SimpleNamespace(chat_id=-100999)
        assert await checker.check(ev_anon, owner_cmd) is False

        # Permission fetch error fails closed
        ev_err = types.SimpleNamespace(sender_id=999, chat_id=-100999)
        assert await checker.check(ev_err, ban_cmd) is False


class TestPointersAndProxiesParity:
    def test_pointers_deep_snapshot_json_and_all_nested_operators(self) -> None:
        store: dict[tuple[str, str], object] = {}
        writes = 0

        class SnapshotDb:
            def get(self, mod, key, default=None):
                val = store.get((mod, key), default)
                return copy.deepcopy(val)

            def set(self, mod, key, value):
                nonlocal writes
                writes += 1
                store[(mod, key)] = copy.deepcopy(value)
                return True

        db = SnapshotDb()
        pd = PointerDict(db, "m", "d", default={"nested": {"a": 1}, "items": [2, 1]})
        assert json.loads(json.dumps(pd["nested"])) == {"a": 1}
        assert pd["items"].count(2) == 1
        assert pd["items"].index(1) == 1
        assert pd["items"] + [9] == [2, 1, 9]

        pd["nested"]["b"] = 2
        pd["nested"] |= {"c": 3}
        pd["items"] += [3]
        pd["items"] *= 2
        pd.setdefault("extra", {})["k"] = "v"

        expected = {
            "nested": {"a": 1, "b": 2, "c": 3},
            "items": [2, 1, 3, 2, 1, 3],
            "extra": {"k": "v"},
        }
        assert store[("m", "d")] == expected
        assert pd.todict() == expected
        assert writes >= 5

        # Reloading from independent snapshot reproduces exact state
        reloaded = PointerDict(db, "m", "d")
        assert reloaded.todict() == expected

        pl = PointerList(db, "m", "l", default=[{"x": 1}, {"x": 2}])
        pl[0]["x"] = 99
        assert store[("m", "l")][0]["x"] == 99

        nums = PointerList(db, "m", "nums", default=[3, 1, 2])
        nums.sort()
        assert store[("m", "nums")] == [1, 2, 3]
        nums.reverse()
        assert store[("m", "nums")] == [3, 2, 1]
        assert nums.tolist() == [3, 2, 1]

    def test_runtime_pointers_snapshot_json_and_operators(self) -> None:
        snapshots: list[object] = []
        pd = _PointerDict(lambda v: snapshots.append(copy.deepcopy(v)), {"a": {"x": 1}})
        assert json.loads(json.dumps(pd["a"])) == {"x": 1}
        pd["a"]["y"] = 2
        pd |= {"b": 3}
        assert snapshots[-1] == {"a": {"x": 1, "y": 2}, "b": 3}

        list_snaps: list[object] = []
        pl = _PointerList(
            lambda v: list_snaps.append(copy.deepcopy(v)), [{"n": 1}, {"n": 2}]
        )
        pl[0]["n"] = 10
        assert list_snaps[-1] == [{"n": 10}, {"n": 2}]

        pl2 = _PointerList(lambda v: list_snaps.append(copy.deepcopy(v)), [3, 1, 2])
        pl2.sort()
        pl2.reverse()
        pl2 *= 2
        assert list_snaps[-1] == [3, 2, 1, 3, 2, 1]

    @pytest.mark.asyncio
    async def test_real_client_proxy_hikka_me_cached_methods(
        self,
    ) -> None:
        class FakeRawClient:
            def __init__(self) -> None:
                self._me = types.SimpleNamespace(id=77, username="owner")
                self.tg_id = 77
                self.parse_mode = "html"
                self.perm_calls = 0
                self.full_calls = 0

            async def get_entity(self, entity):
                return f"ent:{entity}"

            async def get_permissions(self, entity, user=None):
                self.perm_calls += 1
                return f"perms:{entity}:{user}"

            async def __call__(self, req):
                self.full_calls += 1
                return f"{type(req).__name__}:{self.full_calls}"

        raw = FakeRawClient()
        kernel = types.SimpleNamespace(client=raw, ADMIN_ID=77)
        # Goes through real MCUB ClientProxy (which blocks _me access with CallInsecure!)
        h_proxy = _make_hikka_client_proxy(kernel, "test_mod")
        assert h_proxy.hikka_me.id == 77
        assert await h_proxy.force_get_entity("@u") == "ent:@u"
        assert await h_proxy.get_perms_cached("chat1") == "perms:chat1:None"
        assert await h_proxy.get_perms_cached("chat1") == "perms:chat1:None"
        assert raw.perm_calls == 1
        assert await h_proxy.get_perms_cached("chat1", force=True) == "perms:chat1:None"
        assert raw.perm_calls == 2

        r1 = await h_proxy.get_fulluser("u1", exp=60)
        r2 = await h_proxy.get_fulluser("u1", exp=60)
        assert r1 == r2
        r3 = await h_proxy.get_fulluser("u1", force=True)
        assert r3 != r1

        safe = SafeClientProxy(raw, owner_id=77)
        assert await safe.get_fullchannel("c1", exp=60) == await safe.get_fullchannel(
            "c1", exp=60
        )

        bot = types.SimpleNamespace(
            send_message=AsyncMock(return_value="sent_msg"),
            send_photo=AsyncMock(return_value="sent_photo"),
        )
        manager = types.SimpleNamespace(bot=bot, _units={})
        bmsg = BotInlineMessage(100, 200, inline_proxy=manager)
        assert await bmsg.answer("hi") == "sent_msg"
        assert (
            await bmsg.answer_photo("https://ex/p.png", caption="pic") == "sent_photo"
        )

    @pytest.mark.asyncio
    async def test_rich_article(self) -> None:
        iq = InlineQuery(query_id="1", query="test")
        art = await iq.rich_article(
            "Title", html="<b>Body</b>", description="Desc", id="a1"
        )
        assert art["title"] == "Title"
        assert art["message"] == "<b>Body</b>"
        assert art["parse_mode"] == "html"
        assert art["id"] == "a1"
        with pytest.raises(ValueError):
            await iq.rich_article("Empty")
        assert issubclass(InlineDownError, AttributeError)
        rich = types.SimpleNamespace(html=None, markdown="**Body**")
        article = await iq.rich_article("Title", rich_message=rich)
        assert article["parse_mode"] == "markdown"
        assert article["message"] == rich.markdown
        with pytest.raises(TypeError):
            await iq.rich_article("Title", html="body", typo="oops")
