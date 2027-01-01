# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock

import pytest

from core.modules import man

_ASSERT = TestCase()


@pytest.mark.asyncio
async def test_man_repairs_python_literal_config_and_clamps_page_size():
    saved = {}

    async def db_get(module, key):
        assert (module, key) == ("module_configs", "man")
        return "{'man_modules_per_page': 999, 'man_banner_url': 'https://example.com/a.jpg'}"

    async def db_set(module, key, value):
        saved[(module, key)] = value

    module_instance = man.ManModule.__new__(man.ManModule)
    module_instance.name = "man"
    module_instance.kernel = SimpleNamespace(db_get=db_get, db_set=db_set)
    module_instance.log = SimpleNamespace(debug=lambda *_, **__: None)

    await module_instance._repair_persisted_config()

    payload = json.loads(saved[("module_configs", "man")])
    assert payload["man_modules_per_page"] == 50
    assert payload["man_banner_url"] == "https://example.com/a.jpg"


@pytest.mark.asyncio
async def test_man_repairs_unparseable_config_payload():
    saved = {}

    async def db_get(module, key):
        assert (module, key) == ("module_configs", "man")
        return "{broken config"

    async def db_set(module, key, value):
        saved[(module, key)] = value

    module_instance = man.ManModule.__new__(man.ManModule)
    module_instance.name = "man"
    module_instance.kernel = SimpleNamespace(db_get=db_get, db_set=db_set)
    module_instance.log = SimpleNamespace(debug=lambda *_, **__: None)

    await module_instance._repair_persisted_config()

    assert json.loads(saved[("module_configs", "man")]) == {}


class CallableStrings(dict):
    def __call__(self, key: str, **kwargs):
        value = self[key]
        if isinstance(value, dict):
            return CallableStrings(value)
        return value.format(**kwargs) if kwargs and isinstance(value, str) else value


@pytest.mark.asyncio
async def test_edit_with_banner_retry_removes_banner_on_webpage_url_invalid():
    from telethon.errors import BadRequestError

    calls = []

    async def event_edit(text, **kwargs):
        calls.append((text, dict(kwargs)))
        if len(calls) == 1:
            raise BadRequestError(object(), "WEBPAGE_URL_INVALID", 400)
        return "ok"

    module_instance = man.ManModule.__new__(man.ManModule)
    module_instance.log = SimpleNamespace(debug=lambda *_, **__: None)
    event = SimpleNamespace(edit=event_edit)

    result = await module_instance._edit_with_banner_retry(
        event,
        "hello",
        file="https://bad.example/banner.png",
        parse_mode="html",
        invert_media=True,
    )

    assert result == "ok"
    assert len(calls) == 2
    assert calls[0][1]["file"] == "https://bad.example/banner.png"
    assert calls[0][1]["invert_media"] is True
    assert calls[1] == ("hello", {"parse_mode": "html"})


@pytest.mark.asyncio
async def test_load_module_metadata_uses_cache(tmp_path, monkeypatch):
    """The repeat file does not have to read the file repeatedly."""

    kernel = SimpleNamespace()
    kernel.MODULES_DIR = str(tmp_path)
    kernel.MODULES_LOADED_DIR = str(tmp_path)
    kernel.get_module_metadata = AsyncMock(return_value={"description": "ok"})

    module_file = tmp_path / "demo.py"
    module_file.write_text("# dummy", encoding="utf-8")

    module_instance = man.ManModule.__new__(man.ManModule)
    module_instance.kernel = kernel
    module_instance.strings = {"no_description": "нeт", "unknown": "?"}

    man._METADATA_CACHE.clear()

    first = await module_instance._load_module_metadata("demo", "system")
    _ASSERT.assertEqual(first["description"], "ok")

    called = False

    async def _fail(_):
        nonlocal called
        called = True
        return {}

    kernel.get_module_metadata = _fail

    second = await module_instance._load_module_metadata("demo", "system")
    _ASSERT.assertEqual(second, first)
    _ASSERT.assertFalse(called)


def test_gather_all_modules_hides_modules():
    """gather_all_modules hides modules if show_hidden=False."""

    kernel = SimpleNamespace(
        system_modules={"sys": object()},
        loaded_modules={"user": object()},
    )

    module_instance = man.ManModule.__new__(man.ManModule)
    module_instance.kernel = kernel

    hidden = ["user"]

    result = module_instance._gather_all_modules(show_hidden=False, hidden=hidden)
    _ASSERT.assertNotIn("user", result)
    _ASSERT.assertIn("sys", result)

    result_shown = module_instance._gather_all_modules(show_hidden=True, hidden=hidden)
    _ASSERT.assertIn("user", result_shown)
    _ASSERT.assertIn("sys", result_shown)


def _make_man_instance(**kernel_overrides):
    kernel = SimpleNamespace(
        system_modules={},
        loaded_modules={},
        _hikka_compat_libraries=[],
        config={"language": "ru"},
        custom_prefix=".",
        _loader=SimpleNamespace(
            _module_type_cache={},
            pick_localized_text=lambda values, lang, fallback: (
                values.get(lang) or values.get("en") or fallback
            ),
        ),
        get_module_inline_commands=lambda name: [],
    )
    for key, value in kernel_overrides.items():
        setattr(kernel, key, value)

    module_instance = man.ManModule.__new__(man.ManModule)
    module_instance.kernel = kernel
    module_instance.strings = CallableStrings(
        {
            "no_description": "нeт",
            "description": "Описание",
            "command": "Команды",
            "unknown": "?",
            "no_commands": "нeт кoмaнд",
            "bot_commands": "Бoт-кoмaнды",
            "author": "Aвтop",
            "aliases": "Aлиacы",
            "placeholders_title": "Плeйcxoлдepы",
            "type_module": {
                "module_style_class": "Class",
                "module_style_kernel": "Kernel",
                "module_style_client_old": "Client (устаревший)",
                "module_type_native": "Данный модуль MCUB нативный, использует {style} стиль",
                "module_type_hikka": "Данный модуль использует Heroku/Hikka compat (возможны ошибки)",
                "module_type_hikka_library": "Данный модуль-библиотека использует Heroku/Hikka compat (возможны ошибки)",
                "module_config_info": "У этого модуля есть Module config, всего ключей {count}",
            },
        }
    )
    return module_instance


def _configure_man_list_instance(module_instance, monkeypatch):
    module_instance.kernel.system_modules = {"system": object()}
    module_instance.kernel.loaded_modules = {"demo": object()}
    module_instance.kernel.custom_prefix = "."
    module_instance.kernel.load_kernel = None
    module_instance.kernel.config["inline_bot_username"] = "helper_bot"
    module_instance.kernel.get_module_inline_commands = lambda name: (
        [("search", "Search")] if name == "demo" else []
    )
    module_instance.config = {"man_modules_per_page": 10, "man_emoji": "🛠️"}
    module_instance.strings.update(
        {
            "module_list_title": "Module catalogue",
            "modules_available": "Available modules",
            "built_in_modules": "Built-in",
            "additional_modules": "Additional",
            "description": "Summary",
            "page": "page",
            "of": "of",
            "close": "Close",
        }
    )
    module_instance._get_module_commands = lambda name: (
        (["run"], {}, {}) if name == "demo" else ([], {}, {})
    )
    module_instance._get_module_bot_commands = lambda name: (
        [("status", "Status")] if name == "demo" else []
    )
    module_instance._get_module_guest_commands = lambda name: (
        [("hello", "Hello", ["hi"])] if name == "demo" else []
    )
    module_instance._load_module_metadata = AsyncMock(
        side_effect=lambda name, _kind: {
            "description": "fallback description",
            "description_i18n": {
                "ru": (
                    "Русское описание первой строки\n"
                    "и второй строки длинной"
                )
                if name == "demo"
                else "Описание системного модуля"
            },
        }
    )

    rich_button_calls = []

    def rich_inline(text, handler, **kwargs):
        rich_button_calls.append((text, kwargs))
        return f"<tg-button>{text}</tg-button>"

    button = SimpleNamespace(rich=SimpleNamespace(inline=rich_inline))
    monkeypatch.setattr(man.ManModule, "Button", property(lambda self: button))
    return rich_button_calls


@pytest.mark.asyncio
async def test_module_list_shows_command_count_and_localized_description(monkeypatch):
    module_instance = _make_man_instance()
    button_calls = _configure_man_list_instance(module_instance, monkeypatch)

    text, buttons = await module_instance._get_paginated_data(0)

    assert "<h1>🛠️ Module catalogue</h1>" in text
    assert "Available modules" in text
    assert "<summary>Built-in</summary>" in text
    assert "<summary>Additional</summary>" in text
    assert "<table bordered striped compact>" in text
    assert "<th align='center' valign='middle'>Module</th>" in text
    assert "<th align='center' valign='middle'>Summary</th>" in text
    assert (
        "<tg-pill>0</tg-pill></td><td valign='middle'>"
        "Описание системного модуля</td>"
    ) in text
    assert (
        "<tg-pill>4</tg-pill></td><td valign='middle'>"
        "Русское описание первой строк…</td>"
    ) in text
    assert "\n" not in text
    assert "fallback description" not in text
    assert ": Русское" not in text
    assert len(button_calls) == 2
    assert all(call[1]["style"] == "success" for call in button_calls)
    assert len(buttons) == 1


@pytest.mark.asyncio
async def test_module_list_shows_pagination_only_for_multiple_pages(monkeypatch):
    module_instance = _make_man_instance()
    _configure_man_list_instance(module_instance, monkeypatch)
    module_instance.kernel.loaded_modules = {
        "one": object(),
        "two": object(),
        "three": object(),
    }
    module_instance.config["man_modules_per_page"] = 2

    _, buttons = await module_instance._get_paginated_data(0)

    assert len(buttons) == 2


def test_module_type_text_for_native_styles():
    module_instance = _make_man_instance()

    class_module = SimpleNamespace(_class_instance=object())
    _ASSERT.assertIn(
        "Class стиль",
        module_instance._build_module_type_text("NativeClass", "user", class_module),
    )

    kernel_module = SimpleNamespace(register=lambda kernel: None, __name__="kernel_mod")
    _ASSERT.assertIn(
        "Kernel стиль",
        module_instance._build_module_type_text("kernel_mod", "user", kernel_module),
    )

    client_module = SimpleNamespace(register=lambda client: None, __name__="client_mod")
    _ASSERT.assertIn(
        "Client (устаревший) стиль",
        module_instance._build_module_type_text("client_mod", "user", client_module),
    )


def test_module_type_text_for_hikka_module_and_library():
    class VoiceLib:
        name = "VoiceLib"

    library = VoiceLib()
    module_instance = _make_man_instance(_hikka_compat_libraries=[library])

    hikka_module = SimpleNamespace(_hikka_compat=True)
    _ASSERT.assertEqual(
        module_instance._build_module_type_text("H", "user", hikka_module),
        "Данный модуль использует Heroku/Hikka compat (возможны ошибки)",
    )
    _ASSERT.assertEqual(
        module_instance._build_module_type_text("VoiceLib", "library", library),
        "Данный модуль-библиотека использует Heroku/Hikka compat (возможны ошибки)",
    )

    gathered = module_instance._gather_all_modules(show_hidden=False, hidden=[])
    _ASSERT.assertEqual(gathered["VoiceLib"], ("library", library))


def test_module_config_text_counts_keys():
    module_instance = _make_man_instance()

    module = SimpleNamespace(config={"a": 1, "b": 2, "__mcub_config__": True})
    _ASSERT.assertEqual(module_instance._module_config_key_count("demo", module), 2)
    _ASSERT.assertIn("2", module_instance._build_module_config_text("demo", module))

    config = SimpleNamespace(_values={"x": object(), "y": object(), "z": object()})
    module = SimpleNamespace(config=config)
    _ASSERT.assertEqual(module_instance._module_config_key_count("demo", module), 3)


@pytest.mark.asyncio
async def test_build_module_detail_includes_module_type_text(monkeypatch):
    loader = SimpleNamespace(
        _module_type_cache={},
        pick_localized_text=lambda i18n, lang, fallback: fallback,
        get_module_commands=lambda name, lang: ({}, {}, {}),
    )
    kernel_module = SimpleNamespace(register=lambda kernel: None, __name__="kernel_mod")
    module_instance = _make_man_instance(_loader=loader)

    async def _metadata(name, typ):
        return {
            "description": "desc",
            "description_i18n": {},
            "version": "1.0.0",
            "author": "me",
            "banner_url": None,
            "commands": {},
        }

    monkeypatch.setattr(module_instance, "_load_module_metadata", _metadata)

    text, banner = await module_instance._build_module_detail(
        ("kernel_mod", "user", kernel_module)
    )

    _ASSERT.assertIsNone(banner)
    _ASSERT.assertIn("Данный модуль MCUB нативный, использует Kernel стиль", text)


@pytest.mark.asyncio
async def test_build_module_detail_includes_bot_commands_with_descriptions(
    monkeypatch,
):
    loader = SimpleNamespace(
        _module_type_cache={},
        pick_localized_text=lambda i18n, lang, fallback: i18n.get(lang)
        or i18n.get("en")
        or fallback,
        get_module_commands=lambda name, lang: ({}, {}, {}),
    )
    kernel_module = SimpleNamespace(register=lambda kernel: None, __name__="bot_mod")
    module_instance = _make_man_instance(
        _loader=loader,
        bot_command_owners={
            "start": "bot_mod",
            "help": "bot_mod",
            "skip": "other_mod",
        },
        bot_command_docs={
            "start": {"ru": "Пoкaзaть cтapтoвoe мeню", "en": "Show start menu"},
            "help": {"en": "Show help"},
        },
    )

    async def _metadata(name, typ):
        return {
            "description": "desc",
            "description_i18n": {},
            "version": "1.0.0",
            "author": "me",
            "banner_url": None,
            "commands": {},
        }

    monkeypatch.setattr(module_instance, "_load_module_metadata", _metadata)

    text, banner = await module_instance._build_module_detail(
        ("bot_mod", "user", kernel_module)
    )

    _ASSERT.assertIsNone(banner)
    _ASSERT.assertIn("<summary>Бoт-кoмaнды</summary>", text)
    _ASSERT.assertIn("<code>/start</code> - <b>Пoкaзaть cтapтoвoe мeню</b>", text)
    _ASSERT.assertIn("<code>/help</code> - <b>Show help</b>", text)
    _ASSERT.assertNotIn("/skip", text)


@pytest.mark.asyncio
@pytest.mark.parametrize("invert, index", [(False, 0), (True, -1)])
async def test_man_banner_photo_on_callback(invert, index):
    from telethon.tl import types

    photo = types.InputPhoto(101, 202, b"ref")
    upload = AsyncMock(return_value=types.InputRichFilePhoto("man_banner", photo))
    inst = _make_man_instance(bot_client=object(), inline=SimpleNamespace(_upload_url_as_rich_file=upload))
    inst.config = {"man_banner_url": "https://example.com/default.png", "man_invert_media": invert}
    event = SimpleNamespace(edit_rich=AsyncMock())
    buttons = [["Back"]]
    await inst._edit_man_page(event, "<h1>Module</h1>", buttons, "https://example.com/module.png")
    upload.assert_awaited_once_with("man_banner", "https://example.com/module.png", "photo")
    kwargs = event.edit_rich.await_args.kwargs
    assert kwargs["buttons"] is buttons
    rich = kwargs["rich_message"]
    assert isinstance(rich.blocks[index], types.PageBlockPhoto)
    assert rich.blocks[index].photo_id == rich.photos[0].id == photo.id
    assert any(isinstance(block, types.PageBlockHeading1) for block in rich.blocks)


@pytest.mark.asyncio
async def test_man_banner_disabled_or_unavailable_keeps_text():
    upload = AsyncMock(side_effect=OSError("unavailable"))
    inst = _make_man_instance(bot_client=object(), inline=SimpleNamespace(_upload_url_as_rich_file=upload))
    inst.config = {"man_banner_url": "https://example.com/default.png", "man_quote_media": False}
    inst.log = SimpleNamespace(warning=lambda *args: None)
    assert await inst._banner_message("<p>test</p>") is None
    upload.assert_not_awaited()
    inst.config["man_quote_media"] = True
    assert await inst._banner_message("<p>test</p>") is None
    upload.assert_awaited_once_with("man_banner", "https://example.com/default.png", "photo")


class _GuestEvent:
    def __init__(self, args=""):
        self.guest_args = args
        self.reply = AsyncMock()
        self.rich_reply = AsyncMock()


def _guest_man_instance(n_modules=2, per_page=10):
    inst = man.ManModule.__new__(man.ManModule)
    inst.kernel = SimpleNamespace(
        loaded_modules={f"m{i}": object() for i in range(n_modules)},
        handle_error=AsyncMock(),
    )
    inst.config = {"man_modules_per_page": per_page}
    inst._get_hidden_modules = AsyncMock(return_value=[])
    inst._get_paginated_data = AsyncMock(return_value=("LIST", ["btn"]))
    inst._generate_detailed_page = AsyncMock(return_value=("DETAIL", None))
    inst._man_page_cb = object()
    inst._man_close_cb = object()
    return inst


def test_man_registers_guest_command():
    names = [p for p, _f, _m in man.ManModule._guest_cmd_registry]
    _ASSERT.assertEqual(names, ["man"])
    # regular .man is untouched
    _ASSERT.assertIn("man", [p for p, _f, _k in man.ManModule._cmd_registry])


@pytest.mark.asyncio
async def test_guest_man_list_single_page_has_no_buttons():
    inst = _guest_man_instance(n_modules=2, per_page=10)
    event = _GuestEvent("")
    await inst.guest_man(event)
    event.reply.assert_awaited_once_with("LIST", parse_mode="html")


@pytest.mark.asyncio
async def test_guest_man_list_paginates_with_buttons():
    inst = _guest_man_instance(n_modules=5, per_page=2)
    event = _GuestEvent("")
    await inst.guest_man(event)
    event.reply.assert_awaited_once_with("LIST", parse_mode="html", buttons=["btn"])


@pytest.mark.asyncio
async def test_guest_man_detail_by_name():
    inst = _guest_man_instance()
    event = _GuestEvent("terminal -f")
    await inst.guest_man(event)
    inst._generate_detailed_page.assert_awaited_once_with("terminal", show_hidden=True)
    event.rich_reply.assert_awaited_once_with("DETAIL")


@pytest.mark.asyncio
async def test_guest_man_errors_go_to_kernel():
    inst = _guest_man_instance()
    inst._get_hidden_modules = AsyncMock(side_effect=RuntimeError("x"))
    await inst.guest_man(_GuestEvent(""))
    inst.kernel.handle_error.assert_awaited_once()
