"""Comprehensive parity & regression tests for Heroku/Hikka compat in MCUB."""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
import types
from unittest.mock import AsyncMock, MagicMock

import pytest
from telethon.tl.custom.participantpermissions import ParticipantPermissions
from telethon.tl.types import (
    ChannelParticipantAdmin,
    ChannelParticipantCreator,
    ChatAdminRights,
    MessageEntityBold,
    MessageMediaGeo,
    MessageMediaPhoto,
    PeerChannel,
)

from core.lib.loader.hikka_compat.config import (
    ConfigValue,
    ModuleConfig,
)
from core.lib.loader.hikka_compat.decorators import (
    InfiniteLoop,
    command,
    ratelimit,
    tag,
    translatable_docstring,
)
from core.lib.loader.hikka_compat.fake_package import (
    _ensure_fake_package,
    _normalize_watcher_tags,
    _watcher_passes_filters,
    load_hikka_module,
    notify_inline_ready,
    unload_hikka_module,
)
from core.lib.loader.hikka_compat.inline_types import BotInlineMessage, InlineQuery
from core.lib.loader.hikka_compat.proxies import (
    PointerDict,
    PointerList,
    SafeClientProxy,
)
from core.lib.loader.hikka_compat.runtime import (
    InlineProxy,
    _make_hikka_client_proxy,
    _PointerDict,
    _PointerList,
)
from core.lib.loader.hikka_compat.security import (
    GROUP_ADMIN,
    SecurityChecker,
    SecurityGroup,
    SecurityManager,
    group_admin,
    group_admin_ban_users,
    group_admin_delete_messages,
    owner,
)
from core.lib.loader.hikka_compat.types import InlineDownError
from core.lib.loader.hikka_compat.utils import _Utils, utils as compat_utils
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
    async def test_security_manager_specific_admin_rights_real_telethon_perms_and_heroku_sig(
        self,
    ) -> None:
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

        client = FakePermClient()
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
    async def test_real_client_proxy_hikka_me_cached_methods_and_async_rich_article(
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


class TestUtilsParity:
    @pytest.mark.asyncio
    async def test_utils_helpers_censor_escape_quotes_and_relocate_entities(
        self,
    ) -> None:
        assert compat_utils.get_args('.cmd "hello world" 42') == ["hello world", "42"]
        assert compat_utils.get_args_int(".cmd 1 abc -5 2") == [1, -5, 2]
        assert compat_utils.get_args_bool(".cmd true no 1 off maybe") == [
            True,
            False,
            True,
            False,
        ]
        assert compat_utils.get_args_split_by(".cmd a,b;c", [",", ";"]) == [
            "a",
            "b",
            "c",
        ]
        assert compat_utils.get_entity_id(PeerChannel(12345)) == -1000000012345
        assert (
            compat_utils.escape_quotes('<b>"hello"</b>')
            == "&lt;b&gt;&quot;hello&quot;&lt;/b&gt;"
        )
        assert (
            compat_utils.remove_html(
                '<b>Hi</b> <tg-emoji emoji-id="1">😀</tg-emoji>',
                keep_emojis=True,
            )
            == 'Hi <tg-emoji emoji-id="1">😀</tg-emoji>'
        )
        assert compat_utils.remove_emoji("hi 😀🔥") == "hi "

        # Heroku censor(obj) censors fields in-place and handles cyclic references
        user_obj = types.SimpleNamespace(id=1, phone="123456789", nested=None)
        user_obj.nested = user_obj
        censored = compat_utils.censor(user_obj)
        assert censored is user_obj
        assert user_obj.id == 1
        assert user_obj.phone == "redacted_9_chars"

        # has_media checks supported media types only
        assert (
            compat_utils.has_media(types.SimpleNamespace(media=MessageMediaPhoto()))
            is True
        )
        assert (
            compat_utils.has_media(
                types.SimpleNamespace(media=MessageMediaGeo(geo=None))
            )
            is False
        )

        # relocate_entities mutates list and entities in-place
        ent1 = MessageEntityBold(offset=0, length=5)
        ent2 = MessageEntityBold(offset=6, length=4)
        ents = [ent1, ent2]
        ret = compat_utils.relocate_entities(ents, -3, text="hello")
        assert ret is ents
        assert len(ents) == 2
        assert (ent1.offset, ent1.length) == (0, 2)
        assert (ent2.offset, ent2.length) == (3, 2)

        assert compat_utils.is_serializable({"a": [1, 2]}) is True
        assert compat_utils.is_serializable(object()) is False
        assert compat_utils.merge(
            {"a": {"x": 1}, "l": [2]}, {"a": {"y": 2}, "l": [1]}
        ) == {
            "a": {"y": 2, "x": 1},
            "l": [1, 2],
        }
        assert compat_utils.is_url("https://example.com/a") is True
        assert compat_utils.is_url("not-a-url") is False
        assert compat_utils.format_file_size(1536) == "1.5 KB"
        assert compat_utils.get_iso_time().endswith("Z")
        assert isinstance(compat_utils.uptime(), int)

        msg = types.SimpleNamespace(
            id=1,
            chat_id=123,
            client=types.SimpleNamespace(send_file=AsyncMock(return_value="ok")),
        )
        assert await _Utils().answer_file(msg, b"data", caption="cap") == "ok"


class TestWatchersAndLifecycleParity:
    def test_watcher_distinguishes_sender_vs_chat_ids_and_editable_rules(self) -> None:
        @tag(
            "no_commands",
            "only_groups",
            "out",
            "only_messages",
            "editable",
            from_id=[42],
            chat_id=[999],
        )
        async def watcher(self, message):
            return None

        tags = _normalize_watcher_tags(watcher)
        kernel = types.SimpleNamespace(custom_prefix=".")

        class Chat:
            participants_count = 5

        ev_ok = types.SimpleNamespace(
            raw_text="hello",
            out=True,
            action=None,
            fwd_from=None,
            sticker=None,
            via_bot_id=None,
            chat=Chat(),
            sender_id=42,
            chat_id=-100999,
        )
        assert _watcher_passes_filters(ev_ok, tags, kernel) is True

        # Channel sender_id -1000000000042 MUST NOT match user from_id=42
        ev_spoof_sender = types.SimpleNamespace(
            **{**vars(ev_ok), "sender_id": -1000000000042}
        )
        assert _watcher_passes_filters(ev_spoof_sender, tags, kernel) is False

        # Editable must reject stickers and inline bot messages
        ev_sticker = types.SimpleNamespace(**{**vars(ev_ok), "sticker": object()})
        assert _watcher_passes_filters(ev_sticker, tags, kernel) is False
        ev_inline = types.SimpleNamespace(**{**vars(ev_ok), "via_bot_id": 123})
        assert _watcher_passes_filters(ev_inline, tags, kernel) is False

    def test_real_imports_for_nested_hikka_and_heroku_submodules(self) -> None:
        _ensure_fake_package()
        for prefix in ("heroku", "hikka"):
            for sub in (
                "loader",
                "utils",
                "types",
                "validators",
                "pointers",
                "database",
                "dispatcher",
                "inline",
                "inline.types",
                "inline.utils",
            ):
                mod = importlib.import_module(f"{prefix}.{sub}")
                assert mod is not None
        assert (
            importlib.import_module("hikka.inline.types").InlineCall
            is importlib.import_module("heroku.inline.types").InlineCall
        )

    @pytest.mark.asyncio
    async def test_lifecycle_rollback_suspend_task_cleanup_and_inline_isolation(
        self, tmp_path
    ) -> None:
        def _make_kernel(*, with_bot: bool = True):
            kernel = MagicMock()
            kernel.loaded_modules = {}
            kernel.command_handlers = {}
            kernel.command_owners = {}
            kernel.aliases = {}
            kernel.inline_handlers = {}
            kernel.inline_handlers_owners = {}
            kernel.inline_callback_map = {}
            kernel._hikka_compat_inline_state = {}
            kernel.db_manager = None
            kernel.custom_prefix = "."
            kernel.ADMIN_ID = 111
            kernel.bot_client = MagicMock() if with_bot else None
            kernel.client = MagicMock()
            kernel.client.on = lambda *a, **kw: lambda f: f
            kernel.client.remove_event_handler = MagicMock()
            kernel.set_loading_module = MagicMock()
            kernel.clear_loading_module = MagicMock()
            kernel.get_module_config = AsyncMock(return_value={})
            kernel.db_get = AsyncMock(return_value=None)
            kernel.registered_meta = {}

            def _reg_cmd(name, **meta):
                def _dec(fn):
                    kernel.command_handlers[name] = fn
                    kernel.command_owners[name] = "test"
                    kernel.registered_meta[name] = meta
                    return fn

                return _dec

            kernel.register = types.SimpleNamespace(command=_reg_cmd)
            return kernel

        # 1. Unexpected exception in client_ready rolls back partial load
        mod_boom = tmp_path / "mod_boom.py"
        mod_boom.write_text(
            """
from .. import loader

@loader.tds
class BoomMod(loader.Module):
    strings = {"name": "BoomMod"}
    async def client_ready(self):
        raise RuntimeError("boom")
    async def inline_ready(self):
        self.inline_ran = True
    async def boomcmd(self, message):
        return None
""",
            encoding="utf-8",
        )
        k_boom = _make_kernel()
        ok, msg, _ = await load_hikka_module(k_boom, str(mod_boom), "mod_boom")
        assert ok is False
        assert "boom" in msg
        assert "mod_boom" not in k_boom.loaded_modules
        assert "boom" not in k_boom.command_handlers

        # 2. SelfSuspend does NOT start autostart loops or call inline_ready
        mod_susp = tmp_path / "mod_susp.py"
        mod_susp.write_text(
            """
from .. import loader

@loader.tds
class SuspMod(loader.Module):
    strings = {"name": "SuspMod"}
    inline_ran = False
    loop_ran = False

    async def client_ready(self):
        raise loader.SelfSuspend("wait")

    async def inline_ready(self):
        self.inline_ran = True

    @loader.loop(interval=0.1, autostart=True)
    async def tick(self):
        self.loop_ran = True
""",
            encoding="utf-8",
        )
        k_susp = _make_kernel()
        ok, _, _ = await load_hikka_module(k_susp, str(mod_susp), "mod_susp")
        assert ok is True
        inst_susp = k_susp.loaded_modules["mod_susp"]
        assert inst_susp._self_suspended is True
        assert inst_susp.inline_ran is False
        assert inst_susp.tick._task is None

        # 3. Managed task async finally completes BEFORE on_unload, plus late inline_ready
        mod_ok = tmp_path / "mod_ok.py"
        mod_ok.write_text(
            """
import asyncio
from .. import loader

@loader.tds
class OkMod(loader.Module):
    strings = {"name": "OkMod"}
    events = []

    def internal_init(self):
        self.events = ["internal_init"]

    async def client_ready(self):
        self.events.append("client_ready")
        async def worker():
            try:
                await asyncio.sleep(60)
            finally:
                await asyncio.sleep(0)
                self.events.append("task_finally")
        self.bg_task = self.create_task(worker())

    async def inline_ready(self):
        self.events.append("inline_ready")

    async def on_unload(self):
        self.events.append("on_unload")
""",
            encoding="utf-8",
        )
        k_late = _make_kernel(with_bot=False)
        ok, _, _ = await load_hikka_module(k_late, str(mod_ok), "mod_ok")
        assert ok is True
        inst = k_late.loaded_modules["mod_ok"]
        assert inst.events == ["internal_init", "client_ready"]

        # Late inline initialization notifies once (idempotent)
        await notify_inline_ready(k_late)
        await notify_inline_ready(k_late)
        assert inst.events == ["internal_init", "client_ready", "inline_ready"]

        # Unload awaits task finally BEFORE calling on_unload
        await asyncio.sleep(0)
        await unload_hikka_module(k_late, "mod_ok")
        assert inst.events == [
            "internal_init",
            "client_ready",
            "inline_ready",
            "task_finally",
            "on_unload",
        ]

        # 4. Two modules share inline state without colliding ownership on unload
        k_iso = _make_kernel()
        mod_a = tmp_path / "mod_a.py"
        mod_b = tmp_path / "mod_b.py"
        for p, cls_name in ((mod_a, "ModA"), (mod_b, "ModB")):
            p.write_text(
                f"""
from .. import loader

@loader.tds
class {cls_name}(loader.Module):
    strings = {{"name": "{cls_name}"}}
""",
                encoding="utf-8",
            )
        await load_hikka_module(k_iso, str(mod_a), "mod_a")
        await load_hikka_module(k_iso, str(mod_b), "mod_b")
        inst_a = k_iso.loaded_modules["mod_a"]
        inst_b = k_iso.loaded_modules["mod_b"]
        assert isinstance(inst_a.inline, InlineProxy)
        assert inst_a.inline is not inst_b.inline

        async def cb(_call):
            return None

        inst_a.inline._register_unit("unit_a", {"text": "A"})
        inst_a.inline._prepare_markup(
            [[{"text": "A", "callback": cb, "data": "tok_a"}]], unit_id="unit_a"
        )
        inst_b.inline._register_unit("unit_b", {"text": "B"})
        inst_b.inline._prepare_markup(
            [[{"text": "B", "callback": cb, "data": "tok_b"}]], unit_id="unit_b"
        )

        await unload_hikka_module(k_iso, "mod_b")
        assert "unit_b" not in k_iso._hikka_compat_inline_state["units"]
        assert "tok_b" not in k_iso.inline_callback_map
        assert "unit_a" in k_iso._hikka_compat_inline_state["units"]
        assert "tok_a" in k_iso.inline_callback_map
