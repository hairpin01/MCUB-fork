# SPDX-License-Identifier: MIT

import sys
from types import ModuleType
from unittest.mock import patch

import pytest
import yaml

from core.langpacks import _load_yaml
from core.lib.loader.register import Register
from core.lib.mixin.module_utils import parse_requires


@pytest.mark.parametrize("suffix", ["", "()"])
def test_registration_uses_calling_module(monkeypatch, suffix):
    module = ModuleType("test_startup_plugin")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    module.hooks = object.__new__(Register)
    with patch("inspect.stack", side_effect=AssertionError):
        exec(f"@hooks.uninstall{suffix}\nasync def cleanup(): pass", vars(module))
    assert module.register.__uninstall__ is module.cleanup


def test_no_dependency_parsing_for_plain_module():
    with (
        patch("tokenize.generate_tokens", side_effect=AssertionError),
        patch("ast.parse", side_effect=AssertionError),
    ):
        assert parse_requires("class Plugin: pass") == []


def test_dependency_candidates():
    code = """text = '# requires: ignored'
# REQUIRES : requests
class Plugin:
    ｄependencies = ['aiohttp']
"""
    assert parse_requires(code) == ["requests", "aiohttp"]


@pytest.mark.parametrize("fallback", [False, True])
def test_language_pack_safe_loader(tmp_path, monkeypatch, fallback):
    if fallback:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    path = tmp_path / "pack.yaml"
    path.write_text("name: тест", encoding="utf-8")
    assert _load_yaml(path) == {"name": "тест"}
    path.write_text("name: !!python/tuple [1]", encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        _load_yaml(path)


@pytest.mark.asyncio
async def test_hikka_snapshot_is_classified_once():
    from unittest.mock import MagicMock

    from core.lib.loader.hikka_compat import fake_package as compat

    kernel = MagicMock()
    source = "from .. import loader\nclass TestMod(loader.Module): pass"
    with (
        patch.object(
            compat, "_detect_module_type", wraps=compat._detect_module_type
        ) as detect,
        patch.object(compat, "_load_hikka_source", return_value=(True, "", {})) as load,
    ):
        result = await compat.try_load_hikka_source(
            kernel, "missing.py", "sample", source
        )
        assert result == (True, "", {})
        detect.assert_called_once_with(source)
        load.assert_awaited_once_with(kernel, "missing.py", "sample", source, "hikka")
        assert (
            await compat.try_load_hikka_source(kernel, "other.py", "other", "pass")
            is None
        )
        kernel.set_loading_module.assert_called_once_with("sample", "user")


def test_telethon_handler_ownership_without_stack_scan():
    from telethon import events
    from telethon.sessions import MemorySession

    from core.lib.base.client import TelegramClient

    client = TelegramClient(MemorySession(), 12345, "test")
    if not hasattr(client, "remove_module_handlers"):
        pytest.skip("Only Telethon-MCUB tracks module handlers")

    async def callback(event):
        pass

    with patch("inspect.stack", side_effect=AssertionError):
        client.on(events.NewMessage)(callback)
        client.add_event_handler(callback, events.Raw())
    assert len(client._event_handlers_by_module[__name__]) == 2
    client.remove_module_handlers(__name__)
    assert not client.list_event_handlers()


def test_header_requirements_do_not_tokenize_the_module():
    with patch("tokenize.generate_tokens", side_effect=AssertionError):
        assert parse_requires("# requires: one\n\n # requires: two\npass") == [
            "one",
            "two",
        ]
    code = '# requires: one\ns = """\n# requires: ignored\n"""\n# requires: two'
    assert parse_requires(code) == ["one", "two"]


@pytest.mark.asyncio
async def test_identity_snapshot_isolated_and_cleared_on_exit():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from telethon.sessions import MemorySession

    from core.lib.base.client import TelegramClient, _TelegramClient, module_identities

    client = TelegramClient(MemorySession(), 12345, "test")
    client._mb_entity_cache.set_self_user(123, False, 12)
    user = SimpleNamespace(id=123, names=["initial"])
    client._startup_user = user
    with (
        patch.object(client, "is_connected", return_value=True),
        patch.object(_TelegramClient, "get_me", new_callable=AsyncMock) as fetch,
    ):
        fetch.return_value = "fresh"
        with module_identities(SimpleNamespace(client=client)):
            (await client.get_me()).names.append("mutated")
            assert (await client.get_me()).names == ["initial"]
            fetch.assert_not_awaited()
            assert await client.get_me(input_peer=True) == "fresh"
            task = asyncio.create_task(client.get_me())
        assert await task == "fresh"
        assert await client.get_me() == "fresh"
        assert client._startup_user is None


def test_nested_class_dependencies_keep_breadth_first_order():
    code = """
try:
    pass
except Exception:
    class Nested:
        dependencies = ["second"]
class Top:
    dependencies = ["first"]
"""
    assert parse_requires(code) == ["first", "second"]
