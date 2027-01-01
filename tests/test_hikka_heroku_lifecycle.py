"""Comprehensive parity & regression tests for Heroku/Hikka compat in MCUB."""

from __future__ import annotations

import asyncio
import importlib
import types
from unittest.mock import AsyncMock, MagicMock

import pytest
from telethon.tl.types import (
    MessageEntityBold,
    MessageMediaGeo,
    MessageMediaPhoto,
    PeerChannel,
)

from core.lib.loader.hikka_compat.decorators import (
    tag,
)
from core.lib.loader.hikka_compat.fake_package import (
    _ensure_fake_package,
    _normalize_watcher_tags,
    _watcher_passes_filters,
    load_hikka_module,
    notify_inline_ready,
    unload_hikka_module,
)
from core.lib.loader.hikka_compat.runtime import (
    InlineProxy,
)
from core.lib.loader.hikka_compat.utils import _Utils
from core.lib.loader.hikka_compat.utils import utils as compat_utils


class TestUtilsParity:
    def test_arguments_and_escaping(self) -> None:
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

    def test_censor_and_media(self) -> None:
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

    def test_relocate_entities(self) -> None:
        # relocate_entities mutates list and entities in-place
        ent1 = MessageEntityBold(offset=0, length=5)
        ent2 = MessageEntityBold(offset=6, length=4)
        ents = [ent1, ent2]
        ret = compat_utils.relocate_entities(ents, -3, text="hello")
        assert ret is ents
        assert len(ents) == 2
        assert (ent1.offset, ent1.length) == (0, 2)
        assert (ent2.offset, ent2.length) == (3, 2)

    def test_serialization_merge_and_formatting(self) -> None:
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

    @pytest.mark.asyncio
    async def test_answer_file(self) -> None:
        msg = types.SimpleNamespace(
            id=1,
            chat_id=123,
            client=types.SimpleNamespace(send_file=AsyncMock(return_value="ok")),
        )
        assert await _Utils().answer_file(msg, b"data", caption="cap") == "ok"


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


class TestWatchersAndLifecycleParity:
    @pytest.mark.asyncio
    async def test_tds_applies_and_registers_translatable_docs(self, tmp_path) -> None:
        module_path = tmp_path / "doc_module.py"
        module_path.write_text(
            '''
from .. import loader

@loader.tds
class DocModule(loader.Module):
    """English module description."""
    strings = {"name": "DocModule", "_cmd_doc_ping": "Base ping doc"}
    strings_en = {
        "_cls_doc": "English module description",
        "_cmd_doc_ping": "English ping doc",
        "_ihandle_doc_info": "English inline doc",
    }
    strings_ru = {
        "_cls_doc": "Описание модуля",
        "_cmd_doc_ping": "Описание команды",
        "_ihandle_doc_info": "Описание inline-обработчика",
    }

    def config_complete(self):
        self.configured = True

    @loader.command()
    async def ping(self, message):
        """Fallback ping doc."""

    @loader.inline_handler(pattern="info")
    async def info_inline_handler(self, call):
        """Fallback inline doc."""
''',
            encoding="utf-8",
        )

        kernel = _make_kernel()
        ok, _, _ = await load_hikka_module(kernel, str(module_path), "doc_module")

        assert ok is True
        instance = kernel.loaded_modules["doc_module"]
        assert instance.configured is True
        assert instance.__doc__ == "English module description"
        assert instance.ping.__doc__ == "English ping doc"
        assert instance.info_inline_handler.__doc__ == "English inline doc"
        assert kernel.registered_meta["ping"]["doc"] == {
            "en": "English ping doc",
            "ru": "Описание команды",
        }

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
    async def test_inline_emoji_alt_map_relative_import(self, tmp_path) -> None:
        path = tmp_path / "emoji_lookup.py"
        path.write_text(
            """
from .. import loader
from ..inline.utils import EMOJI_ALT_MAP

@loader.tds
class EmojiLookupMod(loader.Module):
    strings = {"name": "EmojiLookup"}
    alternatives = EMOJI_ALT_MAP
""",
            encoding="utf-8",
        )
        kernel = _make_kernel()
        ok, message, _ = await load_hikka_module(kernel, str(path), "emoji_lookup")
        assert ok, message
        try:
            mapping = kernel.loaded_modules["emoji_lookup"].alternatives
            for prefix in ("heroku", "hikka"):
                utils = importlib.import_module(f"{prefix}.inline.utils")
                assert utils.EMOJI_ALT_MAP is mapping
            assert isinstance(mapping, dict)
            assert mapping.get("unknown", "fallback") == "fallback"
        finally:
            await unload_hikka_module(kernel, "emoji_lookup")

    @pytest.mark.asyncio
    async def test_rollback(self, tmp_path) -> None:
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

    @pytest.mark.asyncio
    async def test_self_suspend(self, tmp_path) -> None:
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

    @pytest.mark.asyncio
    async def test_late_inline_and_task_cleanup(self, tmp_path) -> None:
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

    @pytest.mark.asyncio
    async def test_inline_isolation(self, tmp_path) -> None:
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
