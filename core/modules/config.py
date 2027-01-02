# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import contextlib
import html
import inspect
import json
import re
import sys
import traceback
import uuid
from typing import Any

from telethon import Button, events, types
from telethon.errors.rpcerrorlist import DataInvalidError, MessageNotModifiedError
from telethon.tl.types import DocumentAttributeImageSize, InputWebDocument

import core.lib.loader.module_base as loader
import mcub_utils.utils as utils
from core.lib.loader.module_config import (
    Boolean,
    Choice,
    ConfigValue,
    Integer,
    ModuleConfig,
    ValidationError,
)
from core.lib.types import Event
from mcub_utils.utils.strings import Strings
from mcub_utils.utils.tg_emoji import account_has_premium, tg_emoji_to_link


def is_module_config_like(obj) -> bool:
    if isinstance(obj, ModuleConfig):
        return True
    if hasattr(obj, "_is_hikka_compat") and obj._is_hikka_compat:
        return True
    if hasattr(obj, "_config") and hasattr(obj, "_values"):
        return True
    return False


def is_config_ui_only_like(obj) -> bool:
    return bool(getattr(obj, "ui_only", False))


def get_config_ui_type(obj) -> str:
    return str(getattr(obj, "ui_type", "") or "")


def is_config_buttons_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "buttons"


def is_config_row_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "row"


def is_config_answer_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "answer"


def is_config_group_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "group"


def is_config_divider_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "divider"


def is_config_url_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "url"


def is_config_callback_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "callback"


def is_config_status_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "status"


def is_config_notice_like(obj) -> bool:
    return is_config_ui_only_like(obj) and get_config_ui_type(obj) == "notice"


def is_multi_choice_validator(validator) -> bool:
    return (
        getattr(validator, "internal_id", "") == "MultiChoice"
        or validator.__class__.__name__ == "MultiChoice"
    )


CUSTOM_EMOJI = {
    "📁": '<tg-emoji emoji-id="5433653135799228968">📁</tg-emoji>',
    "📝": '<tg-emoji emoji-id="5334882760735598374">📝</tg-emoji>',
    "📚": '<tg-emoji emoji-id="5373098009640836781">📚</tg-emoji>',
    "📖": '<tg-emoji emoji-id="5226512880362332956">📖</tg-emoji>',
    "💼": '<tg-emoji emoji-id="5359785904535774578">💼</tg-emoji>',
    "🖨": '<tg-emoji emoji-id="5386494631112353009">🖨</tg-emoji>',
    "☑️": '<tg-emoji emoji-id="5454096630372379732">☑️</tg-emoji>',
    "➕": '<tg-emoji emoji-id="5226945370684140473">➕</tg-emoji>',
    "➖": '<tg-emoji emoji-id="5229113891081956317">➖</tg-emoji>',
    "💬": '<tg-emoji emoji-id="5465300082628763143">💬</tg-emoji>',
    "🗯": '<tg-emoji emoji-id="5465132703458270101">🗯</tg-emoji>',
    "✏️": '<tg-emoji emoji-id="5334673106202010226">✏️</tg-emoji>',
    "🧊": '<tg-emoji emoji-id="5404728536810398694">🧊</tg-emoji>',
    "❄️": '<tg-emoji emoji-id="5431895003821513760">❄️</tg-emoji>',
    "📎": '<tg-emoji emoji-id="5377844313575150051">📎</tg-emoji>',
    "🗳": '<tg-emoji emoji-id="5359741159566484212">🗳</tg-emoji>',
    "🗂": '<tg-emoji emoji-id="5431736674147114227">🗂</tg-emoji>',
    "📰": '<tg-emoji emoji-id="5433982607035474385">📰</tg-emoji>',
    "🔍": '<tg-emoji emoji-id="5429283852684124412">🔍</tg-emoji>',
    "📋": '<tg-emoji emoji-id="5431736674147114227">📋</tg-emoji>',
    "⚙️": '<tg-emoji emoji-id="5332654441508119011">⚙️</tg-emoji>',
    "🔢": '<tg-emoji emoji-id="5465154440287757794">🔢</tg-emoji>',
    "🔙": '<tg-emoji emoji-id="5332600281970517875">🔙</tg-emoji>',
    "✅": '<tg-emoji emoji-id="5118861066981344121">✅</tg-emoji>',
    "❌": '<tg-emoji emoji-id="5370843963559254781">❌</tg-emoji>',
    "🔄": '<tg-emoji emoji-id="5332600281970517875">🔄</tg-emoji>',
    "🧩": '<tg-emoji emoji-id="5359785904535774578">🧩</tg-emoji>',
    "🔧": '<tg-emoji emoji-id="5332654441508119011">🔧</tg-emoji>',
}
ITEMS_PER_PAGE = 16
MODULES_PER_PAGE = 12
INLINE_RESULTS_LIMIT = 50
LONG_VALUE_BLOCKQUOTE_LIMIT = 300

TYPE_EMOJIS = {
    "str": "📝",
    "int": "🔢",
    "float": "🔢",
    "bool": "☑️",
    "list": "📚",
    "dict": "🗂",
    "NoneType": "🗳",
    "hidden": "🔒",
}

USER_EMOJI = {
    6020965582: "5469888215802482605",
    2037125547: "5467932472379480411",
    779572293: "5470163024989952512",
    8405520863: "5470170528297817805",
    855890735: "5470063433288290290",
}

RICH_STYLES = ("primary", "success", "danger", "link")
RICH_COPY_LIMIT = 256
RICH_VALUE_WIDTH = 30
RICH_BLOCK_LIMIT = 3500

RICH_LABELS = {
    "en": {
        "kernel": "Kernel",
        "modules": "Modules",
        "module": "Module",
        "settings": "Settings",
        "search": "Search",
        "keys": "keys",
        "key": "Key",
        "value": "Value",
        "default": "Default",
        "status": "Status",
        "changed": "changed",
        "is_default": "default",
        "range": "Range",
        "length": "Length",
        "choices": "Choices",
        "secret": "secret",
        "copy": "Copy value",
        "core": "core",
        "user": "user",
        "where": "Where",
        "found": "found",
        "nothing": "Nothing found",
        "page": "page",
        "rich_view": "Rich view",
        "premium_emoji": "Premium emoji",
        "per_page": "Keys per page",
        "mods_per_page": "Modules per page",
        "filter": "Modules filter",
        "on": "on",
        "off": "off",
        "hint_menu": "Pick a section. Values are visible right in the lists.",
        "hint_kernel": "Tap a key to open its card.",
        "hint_modules": "Tap a module to open its settings.",
        "hint_module": "Tap a key to view or change it. ● marks values changed from default.",
        "hint_settings": "Changes apply instantly.",
        "hint_search": "Type a part of a module or key name. module.key narrows it down.",
        "enter_query": "Enter query",
        "saved": "Saved",
        "was": "was",
        "now": "now",
        "error": "Error",
        "description": "Description",
        "placeholders": "Placeholders",
        "menu": "Menu",
        "query": "query",
        "action": "action",
        "cfg_rich_desc": "Show the config UI as Rich cards (off: classic text view)",
        "cfg_emoji_desc": "Use premium custom emoji in the config UI",
        "cfg_items_desc": "Keys shown per page",
        "cfg_mods_desc": "Modules shown per page",
        "cfg_filter_desc": "Modules list filter: all, core or user",
        "rich_failed": "Rich view is not available here, classic view is used",
        "step_limit": "Out of range",
        "all": "All",
        "core_s": "core",
        "user_s": "user",
        "changed_n": "changed",
        "results": "Results",
        "new_search": "New search",
        "toggle_hint": "Tap to switch",
        "stepper_hint": "± buttons change the number right here.",
    },
    "ru": {
        "kernel": "Ядро",
        "modules": "Модули",
        "module": "Модуль",
        "settings": "Настройки",
        "search": "Поиск",
        "keys": "ключи",
        "key": "Ключ",
        "value": "Значение",
        "default": "По умолчанию",
        "status": "Статус",
        "changed": "изменено",
        "is_default": "по умолчанию",
        "range": "Диапазон",
        "length": "Длина",
        "choices": "Варианты",
        "secret": "секрет",
        "copy": "Копировать значение",
        "core": "системный",
        "user": "пользовательский",
        "where": "Где",
        "found": "найдено",
        "nothing": "Ничего не найдено",
        "page": "стр.",
        "rich_view": "Rich-вид",
        "premium_emoji": "Премиум-эмодзи",
        "per_page": "Ключей на странице",
        "mods_per_page": "Модулей на странице",
        "filter": "Фильтр модулей",
        "on": "вкл",
        "off": "выкл",
        "hint_menu": "Выбери раздел. Значения видны прямо в списках.",
        "hint_kernel": "Нажми на ключ, чтобы открыть его карточку.",
        "hint_modules": "Нажми на модуль, чтобы открыть его настройки.",
        "hint_module": "Нажми на ключ, чтобы посмотреть или изменить. ● — значение изменено.",
        "hint_settings": "Изменения применяются сразу.",
        "hint_search": "Введи часть названия модуля или ключа. module.key сужает поиск.",
        "enter_query": "Ввести запрос",
        "saved": "Сохранено",
        "was": "было",
        "now": "стало",
        "error": "Ошибка",
        "description": "Описание",
        "placeholders": "Плейсхолдеры",
        "menu": "Меню",
        "query": "запрос",
        "action": "действие",
        "cfg_rich_desc": "Показывать конфиг как Rich-карточки (выкл: классический текстовый вид)",
        "cfg_emoji_desc": "Премиум-эмодзи в интерфейсе конфига",
        "cfg_items_desc": "Сколько ключей показывать на странице",
        "cfg_mods_desc": "Сколько модулей показывать на странице",
        "cfg_filter_desc": "Фильтр списка модулей: all, core или user",
        "rich_failed": "Rich-вид здесь недоступен, используется классический",
        "step_limit": "Вне диапазона",
        "all": "Все",
        "core_s": "сист.",
        "user_s": "польз.",
        "changed_n": "изменено",
        "results": "Результаты",
        "new_search": "Новый поиск",
        "toggle_hint": "Нажми, чтобы переключить",
        "stepper_hint": "Кнопки ± меняют число прямо здесь.",
    },
    "uk": {
        "kernel": "Ядро",
        "modules": "Модулі",
        "module": "Модуль",
        "settings": "Налаштування",
        "search": "Пошук",
        "keys": "ключі",
        "key": "Ключ",
        "value": "Значення",
        "default": "За замовчуванням",
        "status": "Статус",
        "changed": "змінено",
        "is_default": "за замовчуванням",
        "range": "Діапазон",
        "length": "Довжина",
        "choices": "Варіанти",
        "secret": "секрет",
        "copy": "Копіювати значення",
        "core": "системний",
        "user": "користувацький",
        "where": "Де",
        "found": "знайдено",
        "nothing": "Нічого не знайдено",
        "page": "стор.",
        "rich_view": "Rich-вигляд",
        "premium_emoji": "Преміум-емодзі",
        "per_page": "Ключів на сторінці",
        "mods_per_page": "Модулів на сторінці",
        "filter": "Фільтр модулів",
        "on": "увімк",
        "off": "вимк",
        "hint_menu": "Обери розділ. Значення видно прямо у списках.",
        "hint_kernel": "Натисни на ключ, щоб відкрити його картку.",
        "hint_modules": "Натисни на модуль, щоб відкрити його налаштування.",
        "hint_module": "Натисни на ключ, щоб переглянути або змінити. ● — значення змінено.",
        "hint_settings": "Зміни застосовуються одразу.",
        "hint_search": "Введи частину назви модуля або ключа. module.key звужує пошук.",
        "enter_query": "Ввести запит",
        "saved": "Збережено",
        "was": "було",
        "now": "стало",
        "error": "Помилка",
        "description": "Опис",
        "placeholders": "Плейсхолдери",
        "menu": "Меню",
        "query": "запит",
        "action": "дія",
        "cfg_rich_desc": "Показувати конфіг як Rich-картки (вимк: класичний текстовий вигляд)",
        "cfg_emoji_desc": "Преміум-емодзі в інтерфейсі конфіга",
        "cfg_items_desc": "Скільки ключів показувати на сторінці",
        "cfg_mods_desc": "Скільки модулів показувати на сторінці",
        "cfg_filter_desc": "Фільтр списку модулів: all, core або user",
        "rich_failed": "Rich-вигляд тут недоступний, використано класичний",
        "step_limit": "Поза діапазоном",
        "all": "Усі",
        "core_s": "сист.",
        "user_s": "корист.",
        "changed_n": "змінено",
        "results": "Результати",
        "new_search": "Новий пошук",
        "toggle_hint": "Натисни, щоб перемкнути",
        "stepper_hint": "Кнопки ± змінюють число прямо тут.",
    },
}
RICH_LANG_ALIASES = {"rofl": "ru", "linux": "en"}

_TG_EMOJI_RE = re.compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.S)
_RICH_BLOCK_RE = re.compile(
    r"(<blockquote[^>]*>.*?</blockquote>|<pre[^>]*>.*?</pre>)", re.S
)
_RICH_QUOTE_RE = re.compile(r"(<blockquote[^>]*>)(.*)(</blockquote>)\Z", re.S)


def rich_label(lang: str, key: str) -> str:
    lang = RICH_LANG_ALIASES.get(lang, lang)
    table = RICH_LABELS.get(lang) or RICH_LABELS["en"]
    return table.get(key) or RICH_LABELS["en"].get(key, key)


for _lang, _extra in {
    "en": {"help": "Help", "others": "Others"},
    "ru": {"help": "Подсказка", "others": "Остальные"},
    "uk": {"help": "Підказка", "others": "Інші"},
}.items():
    for _k, _v in _extra.items():
        RICH_LABELS.setdefault(_lang, {}).setdefault(_k, _v)


def rich_badge(text, style=None, *, raw: bool = False) -> str:
    body = str(text) if raw else html.escape(str(text))
    attr = f' style="{style}"' if style in RICH_STYLES else ""
    return f"<tg-badge{attr}>{body}</tg-badge>"


def rich_copy_pill(label, value, style="link") -> str:
    value = str(value)
    if not value or len(value) > RICH_COPY_LIMIT:
        return ""
    style = style if style in RICH_STYLES else "link"
    safe = html.escape(value, quote=True)
    return (
        f'<tg-button type="copy_text" style="{style}" text="{safe}">'
        f"{html.escape(str(label))}</tg-button>"
    )


def rich_short(text, limit: int = RICH_VALUE_WIDTH) -> str:
    text = str(text).replace("\r", "").replace("\n", "⏎")
    return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"


def rich_br(text) -> str:
    return html.escape(str(text)).replace("\r", "").replace("\n", "<br>")


def rich_value_cell(value, *, hidden: bool = False, limit: int = RICH_VALUE_WIDTH):
    if hidden:
        return "<code>••••••</code>"
    if value is None:
        return "<i>null</i>"
    if isinstance(value, bool):
        return "✔ <code>true</code>" if value else "✖ <code>false</code>"
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if not items:
            return "<code>[]</code>"
        preview = rich_short(", ".join(map(str, items[:3])), max(8, limit - 6))
        return f"<code>[{len(items)}]</code> {html.escape(preview)}"
    if isinstance(value, dict):
        if not value:
            return "<code>{}</code>"
        preview = rich_short(", ".join(map(str, list(value)[:3])), max(8, limit - 6))
        return f"<code>{{{len(value)}}}</code> {html.escape(preview)}"
    text = str(value)
    if text == "":
        return "<i>∅</i>"
    if text.startswith(("http://", "https://")) and " " not in text and "\n" not in text:
        label = rich_short(re.sub(r"^https?://", "", text), limit)
        return f'<a href="{html.escape(text, quote=True)}">{html.escape(label)}</a>'
    return f"<code>{html.escape(rich_short(text, limit))}</code>"


def rich_table(rows, header=None, aligns=None) -> str:
    aligns = aligns or []

    def cell(tag, index, content):
        align = aligns[index] if index < len(aligns) else None
        attr = f' align="{align}"' if align in ("left", "center", "right") else ""
        return f"<{tag}{attr}>{content}</{tag}>"

    out = ["<table bordered striped compact>"]
    if header:
        out.append(
            "<tr>" + "".join(cell("th", i, c) for i, c in enumerate(header)) + "</tr>"
        )
    for row in rows:
        out.append(
            "<tr>" + "".join(cell("td", i, c) for i, c in enumerate(row)) + "</tr>"
        )
    out.append("</table>")
    return "".join(out)


def rich_head(icon, *crumbs) -> str:
    pills = [icon] if icon else []
    pills.extend(rich_badge(text, style) for text, style in crumbs if text != "")
    return f"<blockquote>{' '.join(pills)}</blockquote>"


def rich_foot(*pills) -> str:
    body = " ".join(p for p in pills if p)
    return f"<p>{body}</p>" if body else ""


def rich_fold(title, body, *, opened: bool = False) -> str:
    if not body:
        return ""
    attr = " open" if opened else ""
    return f"<details{attr}><summary><b>{html.escape(str(title))}</b></summary>{body}</details>"


def rich_plain_emoji(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text)


def classic_to_rich(text: str, head: str = "") -> str:
    parts = [head] if head else []
    for piece in _RICH_BLOCK_RE.split(text or ""):
        piece = piece.strip()
        if not piece:
            continue
        if piece.startswith("<pre"):
            parts.append(piece)
        elif piece.startswith("<blockquote"):
            match = _RICH_QUOTE_RE.match(piece)
            if match:
                inner = match.group(2).strip().replace("\n", "<br>")
                piece = f"{match.group(1)}{inner}{match.group(3)}"
            parts.append(piece)
        else:
            parts.append("<p>" + piece.replace("\n", "<br>") + "</p>")
    return "\n".join(parts)


class Payload(tuple):

    rich = None

    def __new__(cls, items, rich=None):
        obj = super().__new__(cls, items)
        obj.rich = rich
        return obj


def rich_step_deltas(value):
    if isinstance(value, bool):
        return ()
    if isinstance(value, int):
        return (-10, -1, 1, 10)
    if isinstance(value, float):
        return (-1.0, -0.1, 0.1, 1.0)
    return ()


def rich_apply_step(value, delta, vmin=None, vmax=None):
    new = value + delta
    if isinstance(value, int) and not isinstance(value, bool):
        new = int(round(new))
    else:
        new = round(float(new), 6)
    if vmin is not None and new < vmin:
        new = vmin
    if vmax is not None and new > vmax:
        new = vmax
    return new


def rich_key_card(
    lang: str,
    *,
    icon="",
    scope: str,
    key: str,
    value,
    value_type: str,
    hidden: bool = False,
    revealed: bool = False,
    has_default: bool = False,
    default=None,
    description: str = "",
    placeholders: str = "",
    choices=None,
    vmin=None,
    vmax=None,
    min_len=None,
    max_len=None,
) -> str:

    def L(name):
        return rich_label(lang, name)

    masked = hidden and not revealed
    changed = bool(has_default and value is not None and value != default)
    head = [icon, rich_badge(scope, "primary"), rich_badge(key)]
    head.append(rich_badge(value_type, "link"))
    if masked:
        head.append(rich_badge(L("secret"), "danger"))
    elif changed:
        head.append(rich_badge(L("changed"), "success"))
    parts = [f"<blockquote>{' '.join(x for x in head if x)}</blockquote>"]

    val_rows = []
    meta_rows = []
    block = ""
    shown = value
    suffix = ""
    if value is None and has_default and default is not None:
        shown = default
        suffix = f" <i>({html.escape(L('is_default'))})</i>"

    is_url_val = (
        not masked
        and isinstance(shown, str)
        and shown.startswith(("http://", "https://"))
        and " " not in shown
        and "\n" not in shown
    )

    if masked:
        val_rows.append([html.escape(L("value")), "<code>••••••••</code>"])
    else:
        big = isinstance(shown, (dict, list, tuple, set)) or (
            isinstance(shown, str) and not is_url_val and (len(shown) > 60 or "\n" in shown)
        )
        if big:
            if isinstance(shown, str):
                raw, pre_open = shown, "<pre>"
            else:
                data = list(shown) if isinstance(shown, (tuple, set)) else shown
                raw = json.dumps(data, ensure_ascii=False, indent=2, default=str)
                pre_open = '<pre><code class="language-json">'
            cut = len(raw) > RICH_BLOCK_LIMIT
            body = html.escape(raw[:RICH_BLOCK_LIMIT]) + ("…" if cut else "")
            pre_close = "</code></pre>" if "<code" in pre_open else "</pre>"
            pre = f"{pre_open}{body}{pre_close}"
            lines = raw.count("\n") + 1
            if lines > 6 or len(raw) > 320:
                block = (
                    f"<details><summary><b>{html.escape(L('value'))}</b> "
                    f"({lines})</summary>{pre}</details>"
                )
            else:
                block = pre
        else:
            val_rows.append([html.escape(L("value")), rich_value_cell(shown, limit=40) + suffix])

    if has_default:
        default_cell = "<code>••••••••</code>" if masked else rich_value_cell(default)
        meta_rows.append([html.escape(L("default")), default_cell])
        mark = L("changed") if changed else L("is_default")
        meta_rows.append([html.escape(L("status")), f"<i>{html.escape(mark)}</i>"])
    if choices:
        shown_choices = ", ".join(
            f"<code>{html.escape(rich_short(c, 20))}</code>" for c in list(choices)[:12]
        )
        meta_rows.append([html.escape(L("choices")), shown_choices])
    if vmin is not None or vmax is not None:
        if vmin is not None and vmax is not None:
            span = f"{vmin} … {vmax}"
        elif vmin is not None:
            span = f"≥ {vmin}"
        else:
            span = f"≤ {vmax}"
        meta_rows.append([html.escape(L("range")), f"<code>{html.escape(span)}</code>"])
    if min_len is not None or max_len is not None:
        if min_len is not None and max_len is not None:
            span = f"{min_len} … {max_len}"
        elif min_len is not None:
            span = f"≥ {min_len}"
        else:
            span = f"≤ {max_len}"
        meta_rows.append([html.escape(L("length")), f"<code>{html.escape(span)}</code>"])

    if block:
        parts.append(block)
    if val_rows:
        parts.append(rich_table(val_rows, aligns=["left", "right"]))
    if description:
        desc = str(description).strip()
        if len(desc) > 160 or desc.count("\n") > 2:
            parts.append(rich_fold(L("description"), f"<blockquote><i>{rich_br(desc)}</i></blockquote>"))
        else:
            parts.append(f"<blockquote><i>{rich_br(desc)}</i></blockquote>")
    if meta_rows:
        parts.append(rich_fold(L("settings"), rich_table(meta_rows, aligns=["left", "right"])))
    if placeholders:
        parts.append(
            f"<details><summary><b>{html.escape(L('placeholders'))}</b></summary>"
            f"<pre>{html.escape(str(placeholders))}</pre></details>"
        )

    foot_pills = []
    if is_url_val:
        foot_pills.append(
            f'<tg-button type="url" style="primary" url="{html.escape(shown, quote=True)}">'
            f"{html.escape(rich_short(re.sub(r'^https?://', '', shown), 24))}</tg-button>"
        )
    if not masked and shown is not None:
        if isinstance(shown, bool):
            copy_value = "true" if shown else "false"
        elif isinstance(shown, (dict, list, tuple, set)):
            data = list(shown) if isinstance(shown, (tuple, set)) else shown
            copy_value = json.dumps(data, ensure_ascii=False, default=str)
        else:
            copy_value = str(shown)
        pill = rich_copy_pill(L("copy"), copy_value)
        if pill:
            foot_pills.append(pill)
    if foot_pills:
        parts.append(rich_foot(*foot_pills))
    return "\n".join(parts)


class InlineMessageManager:
    def __init__(self):
        self._events: dict[str, Any] = {}

    def save_event(self, key_id: str, event: Any) -> None:
        self._events[key_id] = event

    def get_event(self, key_id: str) -> Any:
        return self._events.pop(key_id, None)


class EmojiProvider:
    def __init__(self, custom_emoji_dict: dict[str, str]):
        self.custom_emoji_dict = custom_emoji_dict
        self._use_premium = True

    def __getitem__(self, emoji_char: str) -> str:
        if self._use_premium:
            return self.custom_emoji_dict.get(emoji_char, emoji_char)
        return emoji_char

    def get(self, emoji_char: str, default: str | None = None) -> str:
        if self._use_premium:
            return self.custom_emoji_dict.get(
                emoji_char, default if default is not None else emoji_char
            )
        return emoji_char if default is None else default


class ConfigSettings:
    def __init__(self):
        self._items_per_page = ITEMS_PER_PAGE
        self._modules_per_page = MODULES_PER_PAGE

    @property
    def items_per_page(self) -> int:
        return self._items_per_page

    @property
    def modules_per_page(self) -> int:
        return self._modules_per_page


CONFIG_DEFAULTS = {
    "rich_mode": True,
    "use_premium_emoji": True,
    "items_per_page": ITEMS_PER_PAGE,
    "modules_per_page": MODULES_PER_PAGE,
    "module_filter": "all",
}


class ConfigModule(loader.ModuleBase):
    name = "config"
    USER_EMOJI = USER_EMOJI
    version = "1.5.0"
    author = "@Hairpin00"
    description = {
        "en": "Module config management (Rich UI by default, classic view in Settings)",
        "ru": "Управление конфигами модулей (Rich-интерфейс по умолчанию, классический вид в настройках)",
        "uk": "Керування конфігами модулів (Rich-інтерфейс за замовчуванням)",
    }

    strings: dict | Strings = {"name": "config"}

    config = ModuleConfig(
        ConfigValue(
            "rich_mode",
            True,
            description="Show screens as Rich HTML cards",
            validator=Boolean(),
        ),
        ConfigValue(
            "use_premium_emoji",
            True,
            description="Use custom premium emoji",
            validator=Boolean(),
        ),
        ConfigValue(
            "items_per_page",
            ITEMS_PER_PAGE,
            description="Config keys per page",
            validator=Integer(min=4, max=48),
        ),
        ConfigValue(
            "modules_per_page",
            MODULES_PER_PAGE,
            description="Modules per page",
            validator=Integer(min=4, max=48),
        ),
        ConfigValue(
            "module_filter",
            "all",
            description="Default module list filter",
            validator=Choice(choices=["all", "core", "user"]),
        ),
    )

    async def on_load(self) -> None:
        await super().on_load()
        self._cfg_handler = None
        self._fcfg_handler = None
        self._bot_inline_handler = None
        await self._setup(self.kernel)

    async def on_unload(self) -> None:
        bot_client = getattr(self.kernel, "bot_client", None)
        if bot_client is not None and self._bot_inline_handler is not None:
            try:
                bot_client.remove_event_handler(self._bot_inline_handler)
            except Exception:
                pass
            bot_client._mcub_config_chosen_result_handler = None
            bot_client._mcub_config_raw_handler_registered = False
            self._bot_inline_handler = None
        await super().on_unload()

    @loader.command(
        "cfg",
        alias="config",
        doc_en="[module] [key] | -k/--kernel [key] - open config menu",
        doc_uk="[модуль] [ключ] | -k/--kernel [ключ] - меню конфігурації",
        doc_ru="[мoдyль] [ключ] | -k/--kernel [ключ] - мeню кoнфигypaции",
    )
    async def cmd_cfg(self, event: Event) -> None:
        if self._cfg_handler is not None:
            await self._cfg_handler(event)

    @loader.command(
        "fcfg",
        alias="fconfig",
        doc_en="<module> <key> <value> | -m/--module <module> <key> <value> | -k/--kernel <key> <value>",
        doc_uk="<модуль> <ключ> <значення> | -m/--module <модуль> <ключ> <значення> | -k/--kernel <ключ> <значення>",
        doc_ru="<мoдyль> <ключ> <знaчeниe> | -m/--module <мoдyль> <ключ> <знaчeниe> | -k/--kernel <ключ> <знaчeниe>",
    )
    async def cmd_fcfg(self, event: Event) -> None:
        if self._fcfg_handler is not None:
            await self._fcfg_handler(event)

    async def _setup(self, kernel) -> None:
        emoji_provider = EmojiProvider(CUSTOM_EMOJI)
        config_settings = ConfigSettings()

        MODULES_WITH_CONFIG_CACHE_TTL = 600


        def _get_filtered_modules(filter_value: str = "all") -> list[str]:
            live_configs = getattr(kernel, "_live_module_configs", {})
            with_config = set(live_configs.keys())

            if filter_value == "core":
                modules = set(kernel.system_modules.keys())
            elif filter_value == "user":
                modules = set(kernel.loaded_modules.keys())
            else:
                modules = set(kernel.system_modules.keys()) | set(
                    kernel.loaded_modules.keys()
                )

            return sorted(modules & with_config)

        def add_module_to_config_cache(module_name):
            cache_key = "modules_with_config_list"
            cached = kernel.cache.get(cache_key)
            if cached is None:
                cached = []
            if module_name not in cached:
                cached.append(module_name)
                cached = sorted(cached)
                kernel.cache.set(cache_key, cached, ttl=MODULES_WITH_CONFIG_CACHE_TTL)


        strings_obj = self.strings
        lang = strings_obj._active

        def t(string_key, **kwargs):
            if string_key not in lang and not strings_obj.has(string_key):
                return string_key
            value = strings_obj._lookup(string_key)
            if isinstance(value, str):
                return value.format(**kwargs) if kwargs else value
            return string_key

        rich_state = {"on": True, "broken": False}

        def lang_code() -> str:
            code = getattr(strings_obj, "_locale", None)
            if not isinstance(code, str) or not code:
                try:
                    code = str(kernel.config.get("language", "ru") or "ru")
                except Exception:
                    code = "ru"
            return code.lower()

        def RL(name: str) -> str:
            override = f"rich_{name}"
            try:
                if override in lang or strings_obj.has(override):
                    value = strings_obj._lookup(override)
                    if isinstance(value, str):
                        return value
            except Exception:
                pass
            return rich_label(lang_code(), name)

        def rich_on() -> bool:
            return bool(rich_state["on"]) and not rich_state["broken"]

        config_schema = self.config

        async def refresh_settings():
            try:
                cfg = await kernel.get_module_config("config", None)
            except Exception:
                return
            if not isinstance(cfg, dict):
                return
            rich_state["on"] = bool(cfg.get("rich_mode", True))
            if "use_premium_emoji" in cfg:
                emoji_provider._use_premium = bool(cfg["use_premium_emoji"])
            for attr, key, default in (
                ("_items_per_page", "items_per_page", ITEMS_PER_PAGE),
                ("_modules_per_page", "modules_per_page", MODULES_PER_PAGE),
            ):
                try:
                    number = int(cfg.get(key, default))
                except (TypeError, ValueError):
                    number = default
                setattr(config_settings, attr, max(4, min(48, number)))

        async def update_settings(**changes):
            cfg = await kernel.get_module_config("config", None)
            cfg = dict(cfg) if isinstance(cfg, dict) else {}
            for key, default in CONFIG_DEFAULTS.items():
                cfg.setdefault(key, default)
            cfg.update(changes)
            await kernel.save_module_config("config", cfg)
            await refresh_settings()

        def generic_rich(text, crumb=None):
            crumbs = [("Config", "primary")]
            if crumb:
                crumbs.append((crumb, None))
            return classic_to_rich(text, rich_head(emoji_provider["⚙️"], *crumbs))

        premium_cache = {"value": None}

        async def is_premium_account() -> bool:
            if premium_cache["value"] is not None:
                return premium_cache["value"]
            try:
                premium_cache["value"] = bool(await account_has_premium(kernel.client))
                return premium_cache["value"]
            except Exception:
                return False

        async def prep_rich_emoji(body: str, *, plain: bool = False) -> str:
            if plain or not emoji_provider._use_premium:
                return rich_plain_emoji(body)
            if not await is_premium_account():
                return tg_emoji_to_link(body)
            return body

        async def show(event, payload, *, classic_rich=False):
            text, buttons = payload[0], payload[1]
            if rich_on():
                raw_body = getattr(payload, "rich", None) or generic_rich(text)
                for plain in (False, True):
                    body = await prep_rich_emoji(raw_body, plain=plain)
                    try:
                        await event.edit_rich(body, buttons=buttons)
                        return True
                    except MessageNotModifiedError:
                        return True
                    except Exception as exc:
                        err = str(exc)
                        upper = err.upper()
                        if "NOT MODIFIED" in upper:
                            return True
                        if not plain and ("EMOJI" in upper or "DOCUMENT_INVALID" in upper):
                            continue
                        kernel.logger.debug(f"config: rich edit failed, classic used: {exc}")
                        if "RICH" in upper and "UNSUPPORTED" in upper:
                            rich_state["broken"] = True
                        break
            elif classic_rich:
                try:
                    await event.edit_rich(text, buttons=buttons)
                    return True
                except MessageNotModifiedError:
                    return True
                except Exception as exc:
                    if "NOT MODIFIED" in str(exc).upper():
                        return True
            try:
                await event.edit(text, buttons=buttons, parse_mode="html")
                return True
            except MessageNotModifiedError:
                return True
            except Exception as exc:
                if "NOT MODIFIED" in str(exc).upper():
                    return True
                raise

        async def answer_screen(event, title, payload, **kwargs):
            text, buttons = payload[0], payload[1]
            if rich_on():
                raw_body = getattr(payload, "rich", None) or generic_rich(text)
                for plain in (False, True):
                    body = await prep_rich_emoji(raw_body, plain=plain)
                    try:
                        if hasattr(event.builder, "rich_article"):
                            builder = event.builder.rich_article(
                                title,
                                body,
                                buttons=buttons,
                                parse_mode="html",
                                **kwargs,
                            )
                        else:
                            builder = event.builder.article(
                                title,
                                buttons=buttons,
                                rich_text=body,
                                rich_parse_mode="html",
                                **kwargs,
                            )
                        await event.answer([builder])
                        return
                    except Exception as exc:
                        upper = str(exc).upper()
                        if not plain and ("EMOJI" in upper or "DOCUMENT_INVALID" in upper):
                            continue
                        kernel.logger.debug(f"config: rich article failed, classic used: {exc}")
                        break
            builder = event.builder.article(
                title=title, text=text, buttons=buttons, parse_mode="html", **kwargs
            )
            await event.answer([builder])

        try:
            kernel.store_module_config_schema("config", config_schema)
            stored = await kernel.get_module_config("config", None)
            if isinstance(stored, dict) and stored:
                config_schema.from_dict(stored)
            clean = {k: v for k, v in config_schema.to_dict().items() if v is not None}
            await kernel.save_module_config("config", clean)
            await refresh_settings()
        except Exception as exc:
            kernel.logger.debug(f"config: startup settings load failed: {exc}")

        def get_live_module_config(module_name):
            live_cfg = getattr(kernel, "_live_module_configs", {}).get(module_name)
            if live_cfg is not None:
                return live_cfg

            live_mod = kernel.loaded_modules.get(module_name) or kernel.system_modules.get(
                module_name
            )
            if live_mod is not None:
                return getattr(live_mod, "config", None)

            return None

        def get_live_module_owner(module_name):
            live_mod = kernel.loaded_modules.get(module_name) or kernel.system_modules.get(
                module_name
            )
            if live_mod is None:
                return None
            return getattr(live_mod, "_class_instance", None) or live_mod

        def is_config_item_visible(module_name, key, value):
            item = value
            if not is_config_ui_only_like(value):
                live_cfg = get_live_module_config(module_name)
                item = getattr(live_cfg, "_values", {}).get(key) if live_cfg else None
            if item is None or not hasattr(item, "is_visible"):
                return True
            try:
                return bool(item.is_visible(get_live_module_owner(module_name)))
            except Exception as e:
                kernel.logger.debug(f"Config UI visibility callback failed: {e}")
                return False

        def filter_visible_config_items(module_name, items):
            return [
                (key, value)
                for key, value in items
                if is_config_item_visible(module_name, key, value)
            ]

        def get_module_config_items(module_name, stored_config):
            live_cfg = get_live_module_config(module_name)
            if is_module_config_like(live_cfg):
                if hasattr(live_cfg, "ui_items"):
                    return filter_visible_config_items(
                        module_name, list(live_cfg.ui_items())
                    )
                return filter_visible_config_items(module_name, list(live_cfg.items()))

            if is_module_config_like(stored_config):
                return filter_visible_config_items(module_name, list(stored_config.items()))
            if isinstance(stored_config, dict) and stored_config.get("__mcub_config__"):
                return [(k, v) for k, v in stored_config.items() if k != "__mcub_config__"]
            if isinstance(stored_config, dict):
                return list(stored_config.items())

            return []

        def count_module_config_items(items):
            return sum(1 for _key, value in items if not is_config_row_like(value))

        def get_config_item_button_text(module_name, key, value):
            if is_config_ui_only_like(value):
                owner = get_live_module_owner(module_name)
                if hasattr(value, "get_button_text"):
                    try:
                        return value.get_button_text(owner)
                    except Exception as e:
                        kernel.logger.debug(f"Config UI button text callback failed: {e}")
                if hasattr(value, "button_text"):
                    return value.button_text
            return key

        def get_config_item_url(module_name, value):
            owner = get_live_module_owner(module_name)
            if hasattr(value, "get_url"):
                try:
                    return value.get_url(owner)
                except Exception as e:
                    kernel.logger.debug(f"Config UI URL callback failed: {e}")
                    return ""
            return getattr(value, "url", "") or ""

        async def get_writable_module_config(module_name, key=None):
            live_cfg = get_live_module_config(module_name)
            if is_module_config_like(live_cfg):
                try:
                    if key is None or key in live_cfg.keys():
                        return live_cfg
                except Exception:
                    pass
            return await kernel.get_module_config(module_name, {})

        SENSITIVE_KEYS = ["inline_bot_token", "api_id", "api_hash", "phone"]

        msg_manager = InlineMessageManager()
        NO_EDIT = object()

        def module_key_cache_value(module_name, key, page, parent_group_key=None):
            if parent_group_key:
                return (module_name, key, page, parent_group_key)
            return (module_name, key, page)

        def unpack_module_key_cache(cached):
            module_name, key, page = cached[:3]
            parent_group_key = cached[3] if len(cached) > 3 else None
            return module_name, key, page, parent_group_key

        def cache_module_key_view(
            key_id, module_name, key, page, parent_group_key=None, event=None
        ):
            kernel.cache.set(
                f"module_cfg_view_{key_id}",
                module_key_cache_value(module_name, key, page, parent_group_key),
                ttl=86400,
            )
            if event is not None:
                msg_manager.save_event(key_id, event)

        def find_parent_group_key(module_name, child_key):
            live_cfg = get_live_module_config(module_name)
            group_items = getattr(live_cfg, "_group_items", {}) if live_cfg else {}
            for group_key, child_keys in group_items.items():
                if child_key in child_keys:
                    return group_key
            return None

        class CustomJSONEncoder(json.JSONEncoder):
            def encode(self, o):
                result = super().encode(o)
                result = re.sub(r'(?<!\\)\\\\(n|t|r|f|b|")', r"\\\1", result)
                return result

        async def save_config():
            try:
                with open(kernel.CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(
                        kernel.config,
                        f,
                        ensure_ascii=False,
                        indent=2,
                        cls=CustomJSONEncoder,
                    )
            except Exception as e:
                await kernel.handle_error(e, message="Config save failed")

        def parse_value(value_str, expected_type=None):
            value_str = value_str.strip()
            if value_str.lower() == "null":
                return None

            if expected_type:
                if expected_type == "bool":
                    if value_str.lower() == "true":
                        return True
                    elif value_str.lower() == "false":
                        return False
                    else:
                        raise ValueError("Must be true or false")
                elif expected_type == "int":
                    return int(value_str)
                elif expected_type == "float":
                    return float(value_str)
                elif expected_type == "dict":
                    return json.loads(value_str)
                elif expected_type == "list":
                    return json.loads(value_str)
                elif expected_type == "str":
                    value_str = re.sub(r"(?<!\\)\\n", "\n", value_str)
                    value_str = re.sub(r"(?<!\\)\\t", "\t", value_str)
                    value_str = re.sub(r"(?<!\\)\\r", "\r", value_str)
                    value_str = re.sub(r"\\\\n", "\\n", value_str)
                    value_str = re.sub(r"\\\\t", "\\t", value_str)
                    return value_str

            if value_str.lower() == "true":
                return True
            elif value_str.lower() == "false":
                return False
            elif value_str.isdigit() or (
                value_str.startswith("-") and value_str[1:].isdigit()
            ):
                return int(value_str)
            elif value_str.replace(".", "", 1).isdigit() and value_str.count(".") == 1:
                return float(value_str)
            elif value_str.startswith("{") and value_str.endswith("}"):
                try:
                    return json.loads(value_str)
                except Exception:
                    return value_str
            elif value_str.startswith("[") and value_str.endswith("]"):
                try:
                    return json.loads(value_str)
                except Exception:
                    return value_str
            else:
                value_str = re.sub(r"(?<!\\)\\n", "\n", value_str)
                value_str = re.sub(r"(?<!\\)\\t", "\t", value_str)
                value_str = re.sub(r"(?<!\\)\\r", "\r", value_str)
                value_str = re.sub(r"\\\\n", "\\n", value_str)
                value_str = re.sub(r"\\\\t", "\\t", value_str)
                return value_str

        def strip_formatting(value_str):
            value_str = html.unescape(value_str)

            value_str = re.sub(
                r"\|\|(.+?)\|\|", r"\1", value_str, flags=re.DOTALL
            )
            value_str = re.sub(
                r"```(?:\w+\n)?(.*?)```", r"\1", value_str, flags=re.DOTALL
            )
            value_str = re.sub(r"`(.+?)`", r"\1", value_str, flags=re.DOTALL)
            value_str = re.sub(
                r"\*\*(.+?)\*\*", r"\1", value_str, flags=re.DOTALL
            )
            value_str = re.sub(
                r"__(.+?)__", r"\1", value_str, flags=re.DOTALL
            )
            value_str = re.sub(
                r"~~(.+?)~~", r"\1", value_str, flags=re.DOTALL
            )
            value_str = re.sub(r"\*(.+?)\*", r"\1", value_str, flags=re.DOTALL)
            value_str = re.sub(
                r"(?<!\w)_(.+?)_(?!\w)", r"\1", value_str, flags=re.DOTALL
            )
            return value_str

        def is_key_hidden(key):
            hidden_keys = kernel.config.get("hidden_keys", [])
            return key in SENSITIVE_KEYS or key in hidden_keys

        def get_visible_keys():
            visible_keys = []
            for key, value in kernel.config.items():
                if is_key_hidden(key):
                    visible_keys.append((key, "*" * len(key)))
                else:
                    visible_keys.append((key, value))
            return sorted(visible_keys, key=lambda x: x[0])

        def get_type_emoji(value_type):
            return TYPE_EMOJIS.get(value_type, "📎")

        def wrap_long_display_value(display_value, raw_value):
            if len(str(raw_value)) > LONG_VALUE_BLOCKQUOTE_LIMIT:
                return f"<blockquote expandable>{display_value}</blockquote>"
            return display_value

        def truncate_key(key, max_length=15):
            if len(key) > max_length:
                return key[: max_length - 3] + "..."
            return key

        def truncate_module_name(name, max_length=12):
            if len(name) > max_length:
                return name[: max_length - 3] + "..."
            return name

        def generate_key_id(key, page, config_type="kernel"):
            return uuid.uuid4().hex[:12]


        def _append_module_list_dict_buttons(buttons, module_name, key_id, value_type):
            pfx = f"fcfg module {module_name}"
            if value_type == "list":
                buttons += [
                    [
                        Button.switch_inline(
                            text=t("btn_list_add"),
                            query=f"{pfx} list add {key_id} ",
                            same_peer=True,
                            style="success",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_list_del"),
                            query=f"{pfx} list del {key_id}",
                            same_peer=True,
                            style="danger",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_list_set"),
                            query=f"{pfx} list set {key_id} ",
                            same_peer=True,
                            style="primary",
                        )
                    ],
                ]
            elif value_type == "dict":
                buttons += [
                    [
                        Button.switch_inline(
                            text=t("btn_dict_add"),
                            query=f"{pfx} dict add {key_id} ",
                            same_peer=True,
                            style="success",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_dict_del"),
                            query=f"{pfx} dict del {key_id}",
                            same_peer=True,
                            style="danger",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_dict_set"),
                            query=f"{pfx} dict set {key_id} ",
                            same_peer=True,
                            style="primary",
                        )
                    ],
                ]

        def _append_kernel_list_dict_buttons(buttons, key_id, value_type):
            if value_type == "list":
                buttons += [
                    [
                        Button.switch_inline(
                            text=t("btn_list_add"),
                            query=f"fcfg list add {key_id} ",
                            same_peer=True,
                            style="success",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_list_del"),
                            query=f"fcfg list del {key_id}",
                            same_peer=True,
                            style="danger",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_list_set"),
                            query=f"fcfg list set {key_id} ",
                            same_peer=True,
                            style="primary",
                        )
                    ],
                ]
            elif value_type == "dict":
                buttons += [
                    [
                        Button.switch_inline(
                            text=t("btn_dict_add"),
                            query=f"fcfg dict add {key_id} ",
                            same_peer=True,
                            style="success",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_dict_del"),
                            query=f"fcfg dict del {key_id}",
                            same_peer=True,
                            style="danger",
                        )
                    ],
                    [
                        Button.switch_inline(
                            text=t("btn_dict_set"),
                            query=f"fcfg dict set {key_id} ",
                            same_peer=True,
                            style="primary",
                        )
                    ],
                ]

        def _paginate(total: int, per_page: int, page: int):
            total_pages = max(1, (total + per_page - 1) // per_page)
            page = max(0, min(page, total_pages - 1))
            return total_pages, page, page * per_page

        def _make_back_data(module_name: str, page: int, parent_group_key) -> bytes:
            if parent_group_key:
                nav_id = generate_key_id(
                    f"{module_name}__{parent_group_key}", page, "module_cfg"
                )
                gp = find_parent_group_key(module_name, parent_group_key)
                cache_module_key_view(nav_id, module_name, parent_group_key, page, gp)
                return f"module_cfg_view_{nav_id}".encode()
            nav_id = generate_key_id(module_name, page, "module_nav")
            kernel.cache.set(f"module_nav_{nav_id}", (module_name, page), ttl=86400)
            return f"module_cfg_page_nav_{nav_id}".encode()

        def format_key_value(key, value, reveal=False):
            value_type = type(value).__name__

            if is_key_hidden(key) and not reveal:
                display_value = "*" * len(key)
                value_type = "hidden"
                type_emoji = get_type_emoji("hidden")
            else:
                type_emoji = get_type_emoji(value_type)
                if isinstance(value, (dict, list)):
                    formatted_value = json.dumps(value, ensure_ascii=False, indent=2)
                    display_value = f"<pre>{html.escape(formatted_value)}</pre>"
                    display_value = wrap_long_display_value(display_value, formatted_value)
                elif value is None:
                    display_value = "<code>null</code>"
                elif isinstance(value, bool):
                    display_value = (
                        "✔️ <code>true</code>" if value else "✖️ <code>false</code>"
                    )
                elif isinstance(value, str):
                    escaped_value = html.escape(value)
                    display_value = f"<code>{escaped_value}</code>"
                    display_value = wrap_long_display_value(display_value, value)
                else:
                    raw_value = str(value)
                    display_value = f"<code>{html.escape(raw_value)}</code>"
                    display_value = wrap_long_display_value(display_value, raw_value)

            text = t(
                "key_view",
                note=emoji_provider["📝"],
                key=key,
                type_emoji=type_emoji,
                value_type=value_type,
                display_value=display_value,
            )
            return text

        async def show_key_view(event, key_id, reveal=False):
            cached = kernel.cache.get(f"cfg_view_{key_id}")
            if not cached:
                await event.answer(t("expired"), alert=True)
                return None, None, None, None, None

            key, page, config_type = cached
            if config_type != "kernel":
                await event.answer(t("invalid_type"), alert=True)
                return None, None, None, None, None

            if key not in kernel.config:
                await event.answer(t("not_found"), alert=True)
                return None, None, None, None, None

            value = kernel.config[key]
            text = format_key_value(key, value, reveal)
            return text, key, page, config_type, key_id

        def create_kernel_buttons_grid(page_keys, page, total_pages):
            buttons = []
            row = []
            for _i, (key, _value) in enumerate(page_keys):
                display_key = truncate_key(key)
                key_id = generate_key_id(key, page, "kernel")
                kernel.cache.set(f"cfg_view_{key_id}", (key, page, "kernel"), ttl=86400)
                row.append(Button.inline(display_key, data=f"cfg_view_{key_id}".encode()))
                if len(row) == 4:
                    buttons.append(row)
                    row = []
            if row:
                buttons.append(row)
            nav_buttons = []
            if page > 0:
                nav_buttons.append(
                    Button.inline(
                        t("btn_back"), data=f"config_kernel_page_{page - 1}".encode()
                    )
                )
            if page < total_pages - 1:
                nav_buttons.append(
                    Button.inline(
                        t("btn_next"), data=f"config_kernel_page_{page + 1}".encode()
                    )
                )
            nav_buttons.append(Button.inline(t("btn_menu"), data=b"config_menu"))
            if rich_on():
                nav_buttons.append(Button.inline("🔍", data=b"cfg_search"))
            if nav_buttons:
                buttons.append(nav_buttons)

            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])

            return buttons

        def create_modules_buttons_grid(modules, page, total_pages, current_filter="all"):
            buttons = []
            filter_label = {
                "all": t("filter_all"),
                "core": t("filter_core"),
                "user": t("filter_user"),
            }
            filter_row = []
            for f_val in ("all", "core", "user"):
                label = filter_label[f_val]
                if f_val == current_filter:
                    label = f"✅ {label}"
                filter_row.append(
                    Button.inline(
                        label,
                        data=f"config_modules_filter_{f_val}".encode(),
                    )
                )
            buttons.append(filter_row)
            row = []
            for _i, module_name in enumerate(modules):
                display_name = truncate_module_name(module_name)
                key_id = generate_key_id(module_name, page, "module")
                kernel.cache.set(f"module_select_{key_id}", (module_name, page), ttl=86400)
                row.append(
                    Button.inline(display_name, data=f"module_select_{key_id}".encode())
                )
                if len(row) == 4:
                    buttons.append(row)
                    row = []
            if row:
                buttons.append(row)
            nav_buttons = []
            if page > 0:
                nav_buttons.append(
                    Button.inline(
                        t("btn_back"), data=f"config_modules_page_{page - 1}".encode()
                    )
                )
            if page < total_pages - 1:
                nav_buttons.append(
                    Button.inline(
                        t("btn_next"), data=f"config_modules_page_{page + 1}".encode()
                    )
                )
            nav_buttons.append(Button.inline(t("btn_menu"), data=b"config_menu"))
            if rich_on():
                nav_buttons.append(Button.inline("🔍", data=b"cfg_search"))
            if nav_buttons:
                buttons.append(nav_buttons)

            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])

            return buttons

        def create_module_config_buttons(module_name, page_keys, page, total_pages):
            buttons = []
            row = []
            for _i, (key, value) in enumerate(page_keys):
                if not is_config_item_visible(module_name, key, value):
                    continue
                if is_config_row_like(value):
                    if row:
                        buttons.append(row)
                        row = []
                    continue

                display_key = truncate_key(
                    get_config_item_button_text(module_name, key, value)
                )
                if is_config_divider_like(value):
                    if row:
                        buttons.append(row)
                        row = []
                    key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
                    cache_module_key_view(key_id, module_name, key, page)
                    buttons.append(
                        [
                            Button.inline(
                                display_key, data=f"module_cfg_view_{key_id}".encode()
                            )
                        ]
                    )
                    continue
                if is_config_url_like(value):
                    url = get_config_item_url(module_name, value)
                    if not url:
                        continue
                    row.append(Button.url(display_key, url))
                    if len(row) == 4:
                        buttons.append(row)
                        row = []
                    continue
                key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
                cache_module_key_view(key_id, module_name, key, page)
                row.append(
                    Button.inline(display_key, data=f"module_cfg_view_{key_id}".encode())
                )
                if len(row) == 4:
                    buttons.append(row)
                    row = []
            if row:
                buttons.append(row)
            nav_buttons = []
            if page > 0:
                nav_id = generate_key_id(module_name, page - 1, "module_nav")
                kernel.cache.set(f"module_nav_{nav_id}", (module_name, page - 1), ttl=86400)
                nav_buttons.append(
                    Button.inline(
                        t("btn_back"),
                        data=f"module_cfg_page_nav_{nav_id}".encode(),
                    )
                )
            if page < total_pages - 1:
                nav_id = generate_key_id(module_name, page + 1, "module_nav")
                kernel.cache.set(f"module_nav_{nav_id}", (module_name, page + 1), ttl=86400)
                nav_buttons.append(
                    Button.inline(
                        t("btn_next"),
                        data=f"module_cfg_page_nav_{nav_id}".encode(),
                    )
                )
            nav_buttons.append(
                Button.inline(t("btn_modules"), data=b"config_modules_page_0")
            )
            if rich_on():
                nav_buttons.append(Button.inline("🔍", data=b"cfg_search"))
            if nav_buttons:
                buttons.append(nav_buttons)

            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])

            return buttons

        def create_group_config_buttons(
            module_name, group_key, group_items, page, parent_group_key=None
        ):
            buttons = []
            row = []
            for _i, (key, value) in enumerate(group_items):
                if not is_config_item_visible(module_name, key, value):
                    continue
                if is_config_row_like(value):
                    if row:
                        buttons.append(row)
                        row = []
                    continue

                display_key = truncate_key(
                    get_config_item_button_text(module_name, key, value)
                )
                if is_config_divider_like(value):
                    if row:
                        buttons.append(row)
                        row = []
                    key_id = generate_key_id(
                        f"{module_name}__{group_key}__{key}", page, "module_cfg"
                    )
                    cache_module_key_view(key_id, module_name, key, page, group_key)
                    buttons.append(
                        [
                            Button.inline(
                                display_key, data=f"module_cfg_view_{key_id}".encode()
                            )
                        ]
                    )
                    continue
                if is_config_url_like(value):
                    url = get_config_item_url(module_name, value)
                    if not url:
                        continue
                    row.append(Button.url(display_key, url))
                    if len(row) == 4:
                        buttons.append(row)
                        row = []
                    continue
                key_id = generate_key_id(
                    f"{module_name}__{group_key}__{key}", page, "module_cfg"
                )
                cache_module_key_view(key_id, module_name, key, page, group_key)
                row.append(
                    Button.inline(display_key, data=f"module_cfg_view_{key_id}".encode())
                )
                if len(row) == 4:
                    buttons.append(row)
                    row = []
            if row:
                buttons.append(row)

            buttons.append(
                [
                    Button.inline(
                        t("btn_back_simple"),
                        data=_make_back_data(module_name, page, parent_group_key),
                    )
                ]
            )
            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])
            return buttons

        def normalize_custom_buttons(raw_buttons):
            if not isinstance(raw_buttons, list) or not raw_buttons:
                return []
            if all(isinstance(row, (list, tuple)) for row in raw_buttons):
                return [list(row) for row in raw_buttons]
            return [list(raw_buttons)]

        async def build_config_buttons_payload(
            module_name, item, page, event=None, parent_group_key=None
        ):
            owner = get_live_module_owner(module_name)
            if event is not None and hasattr(item, "trigger_on_click"):
                await item.trigger_on_click(owner, event)

            title = (
                item.get_title(owner) if hasattr(item, "get_title") else item.title
            ) or (
                item.get_button_text(owner)
                if hasattr(item, "get_button_text")
                else item.button_text
            )
            text = f"{emoji_provider['🧩']} <b>{html.escape(str(title))}</b>"
            description = (
                item.get_description(owner)
                if hasattr(item, "get_description")
                else item.description
            )
            if description:
                text += (
                    "\n\n"
                    f"{emoji_provider['📖']} "
                    f"<blockquote expandable><i>{html.escape(str(description))}</i></blockquote>"
                )

            buttons = normalize_custom_buttons(item.get_buttons(owner))
            buttons.append(
                [
                    Button.inline(
                        t("btn_back_simple"),
                        data=_make_back_data(module_name, page, parent_group_key),
                    )
                ]
            )
            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])
            return text, buttons

        def build_config_answer_payload(module_name, item):
            owner = get_live_module_owner(module_name)
            button_text = (
                item.get_button_text(owner)
                if hasattr(item, "get_button_text")
                else item.button_text
            )
            answer_text = item.get_text(owner) if hasattr(item, "get_text") else item.text
            text = (
                f"{emoji_provider['📖']} <b>{html.escape(str(button_text))}</b>"
                f"\n\n<blockquote>{html.escape(str(answer_text))}</blockquote>"
            )
            return text, [[Button.inline("❌ Close", data=b"cfg_close", style="danger")]]

        def create_module_back_buttons(module_name, page, parent_group_key=None):
            return [
                [
                    Button.inline(
                        t("btn_back_simple"),
                        data=_make_back_data(module_name, page, parent_group_key),
                    )
                ],
                [Button.inline("❌ Close", data=b"cfg_close", style="danger")],
            ]

        def build_config_status_payload(module_name, item, page, parent_group_key=None):
            owner = get_live_module_owner(module_name)
            title = (
                item.get_button_text(owner) if hasattr(item, "get_button_text") else item
            )
            value = item.get_value(owner) if hasattr(item, "get_value") else ""
            if isinstance(value, (dict, list)):
                value_text = json.dumps(value, ensure_ascii=False, indent=2)
            else:
                value_text = str(value if value is not None else "")
            text = (
                f"{emoji_provider['📝']} <b>{html.escape(str(title))}</b>"
                f"\n\n<blockquote expandable>{html.escape(value_text)}</blockquote>"
            )
            return text, create_module_back_buttons(module_name, page, parent_group_key)

        def build_config_notice_payload(module_name, item):
            owner = get_live_module_owner(module_name)
            notice_text = item.get_text(owner) if hasattr(item, "get_text") else item.text
            button_text = (
                item.get_button_text(owner)
                if hasattr(item, "get_button_text")
                else item.button_text
            )
            text = (
                f"{emoji_provider['📖']} <b>{html.escape(str(button_text))}</b>"
                f"\n\n<blockquote>{html.escape(str(notice_text))}</blockquote>"
            )
            return text, [[Button.inline("❌ Close", data=b"cfg_close", style="danger")]]

        async def build_config_group_payload(
            module_name, group_key, item, page, parent_group_key=None, event=None
        ):
            owner = get_live_module_owner(module_name)
            if event is not None and hasattr(item, "trigger_on_click"):
                await item.trigger_on_click(owner, event)

            title = item.get_title(owner) if hasattr(item, "get_title") else item.title
            title = title or (
                item.get_button_text(owner)
                if hasattr(item, "get_button_text")
                else item.button_text
            )
            text = f"{emoji_provider['🧩']} <b>{html.escape(str(title))}</b>"
            description = (
                item.get_description(owner)
                if hasattr(item, "get_description")
                else item.description
            )
            if description:
                text += (
                    "\n\n"
                    f"{emoji_provider['📖']} "
                    f"<blockquote expandable><i>{html.escape(str(description))}</i></blockquote>"
                )

            live_cfg = get_live_module_config(module_name)
            group_items = (
                live_cfg.group_items(group_key)
                if is_module_config_like(live_cfg) and hasattr(live_cfg, "group_items")
                else []
            )
            buttons = create_group_config_buttons(
                module_name, group_key, group_items, page, parent_group_key
            )
            return text, buttons

        async def _dispatch_ui_item(
            module_name, key, ui_item, page, parent_group_key, event
        ):
            if ui_item is None:
                return None
            owner = get_live_module_owner(module_name)
            if is_config_divider_like(ui_item):
                if event is not None:
                    await event.answer(ui_item.get_button_text(owner), alert=False)
                return NO_EDIT
            if is_config_url_like(ui_item):
                if event is not None:
                    await event.answer("URL", alert=False)
                return NO_EDIT
            if is_config_callback_like(ui_item):
                if event is not None:
                    await ui_item.trigger_on_click(owner, event)
                return NO_EDIT
            if is_config_status_like(ui_item):
                return build_config_status_payload(
                    module_name, ui_item, page, parent_group_key
                )
            if is_config_notice_like(ui_item):
                if event is not None:
                    await event.answer(ui_item.get_text(owner), alert=ui_item.alert)
                    return NO_EDIT
                return build_config_notice_payload(module_name, ui_item)
            if is_config_answer_like(ui_item):
                answer_text = (
                    ui_item.get_text(owner)
                    if hasattr(ui_item, "get_text")
                    else ui_item.text
                )
                if event is not None:
                    await event.answer(answer_text, alert=ui_item.alert)
                    return NO_EDIT
                return build_config_answer_payload(module_name, ui_item)
            if is_config_group_like(ui_item):
                return await build_config_group_payload(
                    module_name, key, ui_item, page, parent_group_key, event=event
                )
            if is_config_buttons_like(ui_item):
                return await build_config_buttons_payload(
                    module_name,
                    ui_item,
                    page,
                    event=event,
                    parent_group_key=parent_group_key,
                )
            return None


        def module_stats(module_name):
            live = get_live_module_config(module_name)
            if live is None or not is_module_config_like(live):
                return 0, 0
            total = changed = 0
            try:
                for key, cv in (getattr(live, "_values", {}) or {}).items():
                    if getattr(cv, "hidden", False):
                        continue
                    total += 1
                    try:
                        current = live[key]
                    except Exception:
                        continue
                    if current is not None and current != getattr(cv, "default", None):
                        changed += 1
            except Exception:
                pass
            return total, changed

        def _esc(text):
            return html.escape(str(text))

        def _filter_label(filter_val):
            return RL({"all": "all", "core": "core_s", "user": "user_s"}.get(filter_val, "all"))

        def menu_rich():
            modules_all = _get_filtered_modules("all")
            core_n = len(_get_filtered_modules("core"))
            user_n = len(_get_filtered_modules("user"))
            changed_mods = []
            changed_total = 0
            for m in modules_all:
                _, ch = module_stats(m)
                if ch:
                    changed_total += ch
                    changed_mods.append([f"<code>{_esc(rich_short(m, 22))}</code>", f"<b>{ch}</b>"])

            head = rich_head(emoji_provider["⚙️"], ("Config", "primary"))
            changed_cell = (
                f'<a href="#changed"><b>{changed_total}</b></a>'
                if changed_total
                else "<code>0</code>"
            )
            rows = [
                [
                    f"{emoji_provider['✏️']} {_esc(RL('kernel'))}",
                    f"<code>{len(get_visible_keys())}</code>",
                ],
                [
                    f"{emoji_provider['🧩']} {_esc(RL('modules'))}",
                    f"<code>{len(modules_all)}</code> <i>({user_n} / {core_n})</i>",
                ],
                [
                    f"{emoji_provider['☑️']} {_esc(RL('changed'))}",
                    changed_cell,
                ],
            ]
            parts = [head, rich_table(rows, aligns=["left", "right"])]
            if changed_mods:
                parts.append('<a name="changed"></a>')
                parts.append(
                    rich_fold(
                        f"{RL('changed')} ({changed_total})",
                        rich_table(
                            changed_mods[:16],
                            header=[RL("module"), RL("changed")],
                            aligns=["left", "right"],
                        ),
                    )
                )
            return "\n".join(parts)

        def cb_module_select(name, page=0):
            key_id = generate_key_id(name, page, "module")
            kernel.cache.set(f"module_select_{key_id}", (name, page), ttl=86400)
            return f"module_select_{key_id}".encode()

        def menu_payload(menu_emoji=None):
            text = t("config_menu_text", menu_emoji=menu_emoji or emoji_provider["📋"])
            tools = [
                Button.inline(
                    RL("settings"), data=cb_module_select("config")
                )
            ]
            if rich_on():
                tools.insert(0, Button.inline(RL("search"), data=b"cfg_search"))
            buttons = [
                [
                    Button.inline(
                        t("btn_kernel_config"),
                        data=b"config_kernel_page_0",
                        style="primary",
                    ),
                    Button.inline(
                        t("btn_modules_config"),
                        data=b"config_modules_page_0",
                        style="primary",
                    ),
                ],
                tools,
                [Button.inline("❌ Close", data=b"cfg_close", style="danger")],
            ]
            return Payload((text, buttons), rich=menu_rich() if rich_on() else None)

        def kernel_page_rich(page_keys, page, total_pages, total_keys):
            head = rich_head(
                emoji_provider["✏️"],
                ("Config", "primary"),
                (RL("kernel"), None),
                (f"{page + 1}/{total_pages}", None),
                (str(total_keys), "link"),
            )
            parts = [head]
            rows = [
                [
                    f"<code>{_esc(rich_short(key, 24))}</code>",
                    rich_value_cell(value, hidden=is_key_hidden(key)),
                ]
                for key, value in page_keys
            ]
            if rows:
                tbl = rich_table(rows, header=[RL("key"), RL("value")], aligns=["left", "right"])
                if len(rows) <= 6:
                    parts.append(tbl)
                else:
                    parts.append(rich_fold(f"{RL('keys')} ({len(rows)})", tbl))
            return "\n".join(parts)

        def modules_page_rich(modules, page, total_pages, total, filter_val):
            head = rich_head(
                emoji_provider["🧩"],
                ("Config", "primary"),
                (RL("modules"), None),
                (_filter_label(filter_val), "link"),
                (f"{page + 1}/{total_pages}", None),
            )
            user_rows, core_rows = [], []
            for name in modules:
                keys_n, changed_n = module_stats(name)
                is_core = name in kernel.system_modules
                row = [
                    f"<code>{_esc(rich_short(name, 22))}</code>",
                    f"<code>{keys_n}</code>",
                    f"<b>{changed_n}</b>" if changed_n else "–",
                ]
                (core_rows if is_core else user_rows).append(row)

            def mods_table(rows):
                return rich_table(
                    rows,
                    header=[RL("module"), RL("keys"), "●"],
                    aligns=["left", "right", "right"],
                )

            parts = [head]
            if user_rows and core_rows:
                parts.append(
                    f'<p><a href="#m-user">{_esc(RL("user_s"))} ({len(user_rows)})</a>'
                    f' · <a href="#m-core">{_esc(RL("core_s"))} ({len(core_rows)})</a></p>'
                )
                parts.append('<a name="m-user"></a>')
                parts.append(
                    rich_fold(
                        f"{RL('user_s')} ({len(user_rows)})",
                        mods_table(user_rows),
                        opened=len(user_rows) <= 6,
                    )
                )
                parts.append('<a name="m-core"></a>')
                parts.append(
                    rich_fold(f"{RL('core_s')} ({len(core_rows)})", mods_table(core_rows))
                )
            elif user_rows or core_rows:
                only_rows = user_rows or core_rows
                label = RL("user_s") if user_rows else RL("core_s")
                tbl = mods_table(only_rows)
                if len(only_rows) <= 6:
                    parts.append(tbl)
                else:
                    parts.append(rich_fold(f"{label} ({len(only_rows)})", tbl))
            return "\n".join(parts)

        def module_page_rich(module_name, page_keys, page, total_pages, total_items):
            live = get_live_module_config(module_name)
            values = (getattr(live, "_values", {}) or {}) if live is not None else {}
            changed_rows = []
            default_rows = []
            for key, value in page_keys:
                if not is_config_item_visible(module_name, key, value):
                    continue
                if is_config_row_like(value):
                    continue
                if is_config_ui_only_like(value):
                    label = rich_short(get_config_item_button_text(module_name, key, value), 24)
                    if is_config_divider_like(value):
                        default_rows.append([f"<b>{_esc(label)}</b>", "—"])
                    elif is_config_url_like(value):
                        url_val = getattr(value, "url", None) or getattr(value, "default", None)
                        if isinstance(url_val, str) and url_val.startswith(("http://", "https://")):
                            default_rows.append(
                                [
                                    f"{emoji_provider['📎']} <a href=\"{html.escape(url_val, quote=True)}\">{_esc(label)}</a>",
                                    "<i>url</i>",
                                ]
                            )
                        else:
                            default_rows.append([f"{emoji_provider['📎']} {_esc(label)}", "<i>url</i>"])
                    else:
                        default_rows.append([f"▸ {_esc(label)}", "<i>…</i>"])
                    continue
                cv = values.get(key)
                hidden = bool(
                    cv is not None
                    and (
                        getattr(cv, "hidden", False)
                        or getattr(getattr(cv, "validator", None), "secret", False)
                    )
                )
                is_changed = (
                    cv is not None
                    and value is not None
                    and value != getattr(cv, "default", None)
                )
                shown = value
                if value is None and cv is not None:
                    shown = getattr(cv, "default", None)
                row = [
                    f"<code>{_esc(rich_short(key, 24))}</code>",
                    rich_value_cell(shown, hidden=hidden),
                ]
                (changed_rows if is_changed else default_rows).append(row)

            keys_n, changed_n = module_stats(module_name)
            crumbs = [
                ("Config", "primary"),
                (module_name, None),
                (f"{page + 1}/{total_pages}", None),
            ]
            if changed_n:
                crumbs.append((f"● {changed_n}", "success"))
            parts = [rich_head(emoji_provider["🧩"], *crumbs)]

            nav_links = []
            src = getattr(kernel, "_module_sources", {}).get(module_name)
            src_url = src.get("url") if isinstance(src, dict) else src
            if isinstance(src_url, str) and src_url.startswith(("http://", "https://")):
                nav_links.append(
                    f'{emoji_provider["📎"]} <a href="{html.escape(src_url, quote=True)}">source</a>'
                )
            if changed_rows and default_rows:
                nav_links.append(f'<a href="#k-def">{_esc(RL("is_default"))} ({len(default_rows)})</a>')
            if nav_links:
                parts.append(f"<p>{' · '.join(nav_links)}</p>")

            header = [RL("key"), RL("value")]
            if changed_rows:
                tbl_ch = rich_table(changed_rows, header=header, aligns=["left", "right"])
                if len(changed_rows) <= 6:
                    parts.append(tbl_ch)
                else:
                    parts.append(rich_fold(f"{RL('changed')} ({len(changed_rows)})", tbl_ch, opened=True))
                if default_rows:
                    parts.append('<a name="k-def"></a>')
                    parts.append(
                        rich_fold(
                            f"{RL('is_default')} ({len(default_rows)})",
                            rich_table(default_rows, header=header, aligns=["left", "right"]),
                        )
                    )
            elif default_rows:
                tbl_all = rich_table(default_rows, header=header, aligns=["left", "right"])
                if len(default_rows) <= 6:
                    parts.append(tbl_all)
                else:
                    parts.append(rich_fold(f"{RL('keys')} ({len(default_rows)})", tbl_all))
            return "\n".join(parts)

        def kernel_key_rich(key, value, reveal=False):
            return rich_key_card(
                lang_code(),
                icon=emoji_provider["📝"],
                scope="kernel",
                key=key,
                value=value,
                value_type=type(value).__name__ if value is not None else "NoneType",
                hidden=is_key_hidden(key),
                revealed=reveal,
            )


        def build_step_row(module_name, key, page, parent_group_key, value):
            deltas = rich_step_deltas(value)
            if not deltas:
                return None
            step_id = generate_key_id(f"{module_name}__{key}", page, "step")
            kernel.cache.set(
                f"module_step_{step_id}",
                module_key_cache_value(module_name, key, page, parent_group_key),
                ttl=86400,
            )
            row = []
            for delta in deltas:
                sign = "+" if delta > 0 else "−"
                row.append(
                    Button.inline(
                        f"{sign}{abs(delta):g}",
                        data=f"cfg_step_{step_id}:{delta}".encode(),
                    )
                )
            return row

        async def apply_step(event, module_name, key, page, parent_group_key, delta):
            try:
                module_config = await get_writable_module_config(module_name, key)
                if not is_module_config_like(module_config):
                    await event.answer(t("not_found"), alert=True)
                    return
                if key not in module_config.keys():
                    await event.answer(t("not_found"), alert=True)
                    return
                cv = module_config._values.get(key)
                current = module_config[key]
                if current is None and cv is not None:
                    current = cv.default
                if isinstance(current, bool) or not isinstance(current, (int, float)):
                    await event.answer(t("invalid_type"), alert=True)
                    return
                validator = getattr(cv, "validator", None)
                vmin = getattr(validator, "min", None)
                vmax = getattr(validator, "max", None)
                step = int(delta) if isinstance(current, int) else float(delta)
                new_value = rich_apply_step(current, step, vmin, vmax)
                if new_value == current:
                    await event.answer(RL("step_limit"), alert=False)
                    return
                module_config[key] = new_value
                await kernel.save_module_config(
                    module_name,
                    (
                        module_config.to_dict()
                        if hasattr(module_config, "to_dict")
                        else module_config
                    ),
                )
                if module_name == "config":
                    await refresh_settings()
                await show_module_key_view(event, module_name, key, page, parent_group_key)
                await event.answer(f"{current} → {new_value}", alert=False)
            except ValidationError as exc:
                await event.answer(str(exc)[:60], alert=True)
            except Exception as exc:
                await event.answer(t("error", error=str(exc)[:50]), alert=True)


        def settings_payload():
            on = bool(rich_state["on"])
            premium = bool(emoji_provider._use_premium)
            per_page = config_settings._items_per_page
            mods_per_page = config_settings._modules_per_page

            def state(flag):
                return RL("on") if flag else RL("off")

            text = (
                f"{emoji_provider['⚙️']} <b>Config — {_esc(RL('settings'))}</b>\n\n"
                f"{_esc(RL('rich_view'))}: <b>{state(on)}</b>\n"
                f"{_esc(RL('premium_emoji'))}: <b>{state(premium)}</b>\n"
                f"{_esc(RL('per_page'))}: <b>{per_page}</b>\n"
                f"{_esc(RL('mods_per_page'))}: <b>{mods_per_page}</b>\n\n"
                f"<i>{_esc(RL('hint_settings'))}</i>"
            )
            buttons = [
                [
                    Button.inline(
                        f"{'✔' if on else '✖'} {RL('rich_view')}",
                        data=b"cfg_set_rich",
                        style="success" if on else "danger",
                    ),
                    Button.inline(
                        f"{'✔' if premium else '✖'} {RL('premium_emoji')}",
                        data=b"cfg_set_emoji",
                        style="success" if premium else "danger",
                    ),
                ],
                [
                    Button.inline("➖", data=b"cfg_set_items_dn"),
                    Button.inline(f"{RL('per_page')}: {per_page}", data=b"cfg_set_noop"),
                    Button.inline("➕", data=b"cfg_set_items_up"),
                ],
                [
                    Button.inline("➖", data=b"cfg_set_mods_dn"),
                    Button.inline(
                        f"{RL('mods_per_page')}: {mods_per_page}", data=b"cfg_set_noop"
                    ),
                    Button.inline("➕", data=b"cfg_set_mods_up"),
                ],
                [Button.inline(t("btn_menu"), data=b"config_menu")],
                [Button.inline("❌ Close", data=b"cfg_close", style="danger")],
            ]
            rich = None
            if rich_on():
                rows = [
                    [_esc(RL("rich_view")), f"{'✔' if on else '✖'} <b>{_esc(state(on))}</b>"],
                    [
                        _esc(RL("premium_emoji")),
                        f"{'✔' if premium else '✖'} <b>{_esc(state(premium))}</b>",
                    ],
                    [_esc(RL("per_page")), f"<b>{per_page}</b>"],
                    [_esc(RL("mods_per_page")), f"<b>{mods_per_page}</b>"],
                ]
                rich = "\n".join(
                    [
                        rich_head(
                            emoji_provider["⚙️"],
                            ("Config", "primary"),
                            (RL("settings"), None),
                        ),
                        rich_table(rows),
                        f"<p><i>{_esc(RL('hint_settings'))}</i></p>",
                    ]
                )
            return Payload((text, buttons), rich=rich)

        async def apply_setting(action):
            if action == "rich":
                new_value = not bool(rich_state["on"])
                await update_settings(rich_mode=new_value)
                rich_state["broken"] = False
                return RL("on") if new_value else RL("off")
            if action == "emoji":
                new_value = not bool(emoji_provider._use_premium)
                await update_settings(use_premium_emoji=new_value)
                return RL("on") if new_value else RL("off")
            if action in ("items_up", "items_dn", "mods_up", "mods_dn"):
                is_items = action.startswith("items")
                current = (
                    config_settings._items_per_page
                    if is_items
                    else config_settings._modules_per_page
                )
                new_value = max(4, min(48, current + (4 if action.endswith("up") else -4)))
                if new_value == current:
                    return RL("step_limit")
                key = "items_per_page" if is_items else "modules_per_page"
                await update_settings(**{key: new_value})
                return str(new_value)
            return ""


        def search_results_payload(query):
            raw = query.strip()
            q = raw.lower()
            mod_q, key_q = None, q
            if "." in q:
                mod_q, key_q = (part.strip() for part in q.split(".", 1))

            kernel_hits, module_hits, key_hits = [], [], []
            if mod_q is None:
                for key, value in get_visible_keys():
                    if key_q in key.lower():
                        kernel_hits.append((key, value))
                for name in _get_filtered_modules("all"):
                    if key_q in name.lower():
                        module_hits.append(name)
            for name in _get_filtered_modules("all"):
                if mod_q is not None and mod_q not in name.lower():
                    continue
                live = get_live_module_config(name)
                if not is_module_config_like(live):
                    continue
                for key, cv in (getattr(live, "_values", {}) or {}).items():
                    if getattr(cv, "hidden", False):
                        continue
                    if not key_q or key_q in key.lower():
                        key_hits.append((name, key, cv))

            caps = (8, 8, 12)
            shown_kernel = kernel_hits[: caps[0]]
            shown_modules = module_hits[: caps[1]]
            shown_keys = key_hits[: caps[2]]
            found = len(kernel_hits) + len(module_hits) + len(key_hits)

            buttons = []
            row = []

            def push(button):
                nonlocal row
                row.append(button)
                if len(row) == 2:
                    buttons.append(row)
                    row = []

            for key, _value in shown_kernel:
                key_id = generate_key_id(key, 0, "kernel")
                kernel.cache.set(f"cfg_view_{key_id}", (key, 0, "kernel"), ttl=86400)
                push(
                    Button.inline(
                        truncate_key(key, 16), data=f"cfg_view_{key_id}".encode()
                    )
                )
            for name in shown_modules:
                key_id = generate_key_id(name, 0, "module")
                kernel.cache.set(f"module_select_{key_id}", (name, 0), ttl=86400)
                push(
                    Button.inline(
                        truncate_module_name(name, 16),
                        data=f"module_select_{key_id}".encode(),
                    )
                )
            for name, key, _cv in shown_keys:
                key_id = generate_key_id(f"{name}__{key}", 0, "module_cfg")
                cache_module_key_view(key_id, name, key, 0)
                push(
                    Button.inline(
                        f"{truncate_module_name(name, 8)}.{truncate_key(key, 8)}",
                        data=f"module_cfg_view_{key_id}".encode(),
                    )
                )
            if row:
                buttons.append(row)
            buttons.append(
                [
                    Button.inline(RL("new_search"), data=b"cfg_search"),
                    Button.inline(t("btn_menu"), data=b"config_menu"),
                ]
            )
            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])

            lines = []
            for key, _value in shown_kernel:
                lines.append(f"{emoji_provider['⚙️']} <code>{_esc(key)}</code>")
            for name in shown_modules:
                lines.append(f"{emoji_provider['🧩']} <code>{_esc(name)}</code>")
            for name, key, _cv in shown_keys:
                lines.append(f"{emoji_provider['📝']} <code>{_esc(name)}.{_esc(key)}</code>")
            text = (
                f"{emoji_provider['⚙️']} <b>Config — {_esc(RL('search'))}</b>: "
                f"<code>{_esc(raw)}</code>\n"
                f"{_esc(RL('found'))}: <b>{found}</b>\n\n"
                + ("\n".join(lines) if lines else _esc(RL("nothing")))
            )

            rich = None
            if rich_on():
                k_rows = [
                    [
                        f"<code>{_esc(rich_short(key, 22))}</code>",
                        rich_value_cell(value, hidden=is_key_hidden(key), limit=20),
                    ]
                    for key, value in shown_kernel
                ]
                m_rows = []
                for name in shown_modules:
                    keys_n, changed_n = module_stats(name)
                    m_rows.append(
                        [
                            f"<code>{_esc(rich_short(name, 22))}</code>",
                            f"<code>{keys_n}</code>"
                            + (f" · <b>{changed_n}</b>" if changed_n else ""),
                        ]
                    )
                v_rows = []
                for name, key, cv in shown_keys:
                    try:
                        live = get_live_module_config(name)
                        value = live[key]
                    except Exception:
                        value = None
                    if value is None:
                        value = getattr(cv, "default", None)
                    hidden = bool(
                        getattr(cv, "hidden", False)
                        or getattr(getattr(cv, "validator", None), "secret", False)
                    )
                    v_rows.append(
                        [
                            f"<code>{_esc(rich_short(name, 10))}.{_esc(rich_short(key, 14))}</code>",
                            rich_value_cell(value, hidden=hidden, limit=20),
                        ]
                    )

                sections = []
                if k_rows:
                    sections.append(("sk", RL("kernel"), [RL("key"), RL("value")], k_rows))
                if m_rows:
                    sections.append(("sm", RL("modules"), [RL("module"), RL("keys")], m_rows))
                if v_rows:
                    sections.append(("sv", RL("keys"), [RL("key"), RL("value")], v_rows))

                parts = [
                    rich_head(
                        emoji_provider["🔍"],
                        ("Config", "primary"),
                        (RL("search"), None),
                        (rich_short(raw, 22), "link"),
                        (str(found), "success" if found else "danger"),
                    )
                ]
                if len(sections) > 1:
                    jumps = [
                        f'<a href="#{anc}">{_esc(title)} ({len(sec_rows)})</a>'
                        for anc, title, _hdr, sec_rows in sections
                    ]
                    parts.append(f"<p>{' · '.join(jumps)}</p>")
                if sections:
                    single_open = len(sections) == 1
                    for anc, title, hdr, sec_rows in sections:
                        parts.append(f'<a name="{anc}"></a>')
                        tbl = rich_table(sec_rows, header=hdr, aligns=["left", "right"])
                        parts.append(
                            rich_fold(
                                f"{title} ({len(sec_rows)})",
                                tbl,
                                opened=single_open and len(sec_rows) <= 6,
                            )
                        )
                else:
                    parts.append(f"<p><i>{_esc(RL('nothing'))}</i></p>")
                rich = "\n".join(parts)
            return Payload((text, buttons), rich=rich)

        def search_prompt_payload(cb_event):

            async def on_query(event, typed, data):
                target = (data or {}).get("event")
                query = str(typed or "").strip()
                if target is None or not query:
                    return
                try:
                    await show(target, search_results_payload(query))
                except Exception as exc:
                    kernel.logger.debug(f"config: search result edit failed: {exc}")

            uid = None
            try:
                if kernel.register is not None:
                    uid = kernel.register.inline_temp(
                        on_query, ttl=900, data={"event": cb_event}
                    )
            except Exception as exc:
                kernel.logger.debug(f"config: search handler registration failed: {exc}")

            buttons = []
            if uid:
                buttons.append(
                    [
                        Button.switch_inline(
                            RL("enter_query"),
                            query=f"{uid} ",
                            same_peer=True,
                            style="primary",
                        )
                    ]
                )
            buttons.append([Button.inline(t("btn_menu"), data=b"config_menu")])
            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])
            text = (
                f"{emoji_provider['⚙️']} <b>Config — {_esc(RL('search'))}</b>\n\n"
                f"<i>{_esc(RL('hint_search'))}</i>"
            )
            rich = None
            if rich_on():
                rich = "\n".join(
                    [
                        rich_head(
                            emoji_provider["🔍"],
                            ("Config", "primary"),
                            (RL("search"), None),
                        ),
                        f"<p>{_esc(RL('hint_search'))}</p>",
                    ]
                )
            return Payload((text, buttons), rich=rich)

        async def config_menu_handler(event):
            await refresh_settings()
            query = event.text.strip()

            if query.startswith("cfg key "):
                key = query[8:].strip()
                if not key:
                    await event.answer([])
                    return
                rich_card = None
                if key not in kernel.config:
                    text = t("key_not_found", ballot=emoji_provider["🗳"], key=key)
                    buttons = [
                        [Button.inline("❌ Close", data=b"cfg_close", style="danger")]
                    ]
                else:
                    value = kernel.config[key]
                    if rich_on():
                        rich_card = kernel_key_rich(key, value)
                    value_type = type(value).__name__ if value is not None else "NoneType"
                    key_id = generate_key_id(key, 0, "kernel")
                    kernel.cache.set(f"cfg_view_{key_id}", (key, 0, "kernel"), ttl=86400)
                    text = format_key_value(key, value, reveal=False)
                    buttons = []
                    if value_type == "bool":
                        toggle_text = t("toggle_false") if value else t("toggle_true")
                        toggle_style = "danger" if value else "success"
                        buttons.append(
                            [
                                Button.inline(
                                    toggle_text,
                                    data=f"cfg_bool_toggle_{key_id}".encode(),
                                    style=toggle_style,
                                )
                            ]
                        )
                    else:
                        if value_type != "dict" and (
                            not is_key_hidden(key) or key not in SENSITIVE_KEYS
                        ):
                            buttons.append(
                                [
                                    Button.switch_inline(
                                        text=t("btn_edit"),
                                        query=f"fcfg set {key_id} ",
                                        same_peer=True,
                                        style="primary",
                                    )
                                ]
                            )

                    if value_type in ("list", "dict"):
                        _append_kernel_list_dict_buttons(buttons, key_id, value_type)

                    if key not in SENSITIVE_KEYS:
                        buttons.append(
                            [
                                Button.inline(
                                    t("btn_delete"),
                                    data=f"cfg_delete_{key_id}".encode(),
                                    style="danger",
                                )
                            ]
                        )
                    if is_key_hidden(key) and key not in SENSITIVE_KEYS:
                        buttons.append(
                            [
                                Button.inline(
                                    t("btn_reveal"),
                                    data=f"cfg_reveal_{key_id}".encode(),
                                    style="primary",
                                )
                            ]
                        )
                    buttons.append(
                        [Button.inline("❌ Close", data=b"cfg_close", style="danger")]
                    )
                await answer_screen(
                    event,
                    f"Config key: {key}",
                    Payload((text, buttons), rich=rich_card),
                )
                return

            if query.startswith("cfg module "):
                rest = query[11:].strip()
                if not rest:
                    await event.answer([])
                    return
                parts = rest.split(maxsplit=1)
                module_name = parts[0]
                module_key = parts[1].strip() if len(parts) > 1 else None

                module_config = await kernel.get_module_config(module_name, None)
                if module_config is None or (
                    isinstance(module_config, dict) and not module_config
                ):
                    live_cfg = get_live_module_config(module_name)
                    if live_cfg is not None:
                        module_config = live_cfg

                if module_config is None:
                    builder = event.builder.article(
                        title=f"Module: {module_name}",
                        text=t("no_config"),
                        parse_mode="html",
                    )
                    await event.answer([builder])
                    return

                if module_key:
                    payload = await _build_module_key_view_payload(
                        module_name, module_key, 0
                    )
                    if payload is None:
                        payload = Payload(
                            (
                                t("not_found"),
                                [
                                    [
                                        Button.inline(
                                            "❌ Close", data=b"cfg_close", style="danger"
                                        )
                                    ]
                                ],
                            )
                        )
                    await answer_screen(event, f"{module_name}: {module_key}", payload)
                    return

                items = get_module_config_items(module_name, module_config)

                layout_items = len(items)
                total_items = count_module_config_items(items)
                total_pages = (
                    (layout_items + config_settings.items_per_page - 1)
                    // config_settings.items_per_page
                    if layout_items > 0
                    else 1
                )
                page_keys = items[: config_settings.items_per_page]
                text = t(
                    "module_config_title",
                    puzzle=emoji_provider["🧩"],
                    module_name=module_name,
                    page_emoji=emoji_provider["📰"],
                    page=1,
                    total_pages=total_pages,
                    total_items=total_items,
                )
                buttons = create_module_config_buttons(
                    module_name, page_keys, 0, total_pages
                )
                rich = None
                if rich_on():
                    rich = module_page_rich(
                        module_name, page_keys, 0, total_pages, total_items
                    )
                await answer_screen(
                    event,
                    f"Module Config: {module_name}",
                    Payload((text, buttons), rich=rich),
                )
                return

            thumb = InputWebDocument(
                url="https://kappa.lol/GaFZ9I",
                size=0,
                mime_type="image/jpeg",
                attributes=[DocumentAttributeImageSize(w=0, h=0)],
            )
            await answer_screen(event, "Config Menu", menu_payload(), thumb=thumb)

        def _build_kernel_page_payload(page: int):
            visible_keys = get_visible_keys()
            total_keys = len(visible_keys)
            total_pages, page, start = _paginate(
                total_keys, config_settings.items_per_page, page
            )
            page_keys = visible_keys[start : start + config_settings.items_per_page]
            text = t(
                "kernel_config_title",
                pencil=emoji_provider["✏️"],
                page_emoji=emoji_provider["📰"],
                page=page + 1,
                total_pages=total_pages,
                total_keys=total_keys,
            )
            buttons = create_kernel_buttons_grid(page_keys, page, total_pages)
            rich = None
            if rich_on():
                rich = kernel_page_rich(page_keys, page, total_pages, total_keys)
            return Payload((text, buttons, page), rich=rich)

        async def _build_modules_page_payload(page: int, filter_val: str):
            all_modules = _get_filtered_modules(filter_val)
            total = len(all_modules)
            total_pages, page, start = _paginate(
                total, config_settings.modules_per_page, page
            )
            text = t(
                "modules_config_title",
                puzzle=emoji_provider["🧩"],
                page_emoji=emoji_provider["📰"],
                page=page + 1,
                total_pages=total_pages,
                total_modules=total,
            )
            page_modules = all_modules[start : start + config_settings.modules_per_page]
            buttons = create_modules_buttons_grid(
                page_modules,
                page,
                total_pages,
                filter_val,
            )
            rich = None
            if rich_on():
                rich = modules_page_rich(page_modules, page, total_pages, total, filter_val)
            return Payload((text, buttons), rich=rich)

        async def config_kernel_handler(event):
            await refresh_settings()
            query = event.text.strip()
            page = 0
            if query.startswith("config_kernel_"):
                try:
                    parts = query.split("_")
                    if len(parts) >= 4:
                        page = int(parts[3])
                except Exception:
                    page = 0
            payload = _build_kernel_page_payload(page)
            await answer_screen(event, f"Kernel Config - {payload[2] + 1}", payload)

        async def config_kernel_page(event, page):
            payload = _build_kernel_page_payload(page)
            try:
                await show(event, payload)
            except Exception:
                pass

        async def config_modules_handler(event):
            await refresh_settings()
            query = event.text.strip()

            cfg_config = await kernel.get_module_config("config", None)
            filter_val = "all"
            if isinstance(cfg_config, dict):
                filter_val = cfg_config.get("module_filter", "all")

            page = 0
            if query.startswith("config_modules_"):
                try:
                    parts = query.split("_")
                    if len(parts) >= 4:
                        page = int(parts[3])
                except Exception:
                    page = 0

            payload = await _build_modules_page_payload(page, filter_val)
            thumb = InputWebDocument(
                url="https://kappa.lol/GaFZ9I",
                size=0,
                mime_type="image/jpeg",
                attributes=[DocumentAttributeImageSize(w=0, h=0)],
            )
            await answer_screen(event, f"Modules Config - {page + 1}", payload, thumb=thumb)

        def build_custom_config_handler_data(module_name, modules_page=0):
            standard_nav_id = generate_key_id(module_name, 0, "module_nav")
            kernel.cache.set(f"module_nav_{standard_nav_id}", (module_name, 0), ttl=86400)
            return {
                "module_name": module_name,
                "modules_page": modules_page,
                "back_to_modules": f"config_modules_page_{modules_page}".encode(),
                "standard_config": f"module_cfg_page_nav_{standard_nav_id}".encode(),
                "menu": b"config_menu",
                "close": b"cfg_close",
            }

        async def run_module_custom_config_handler(
            event, module_name, modules_page=0
        ) -> bool:
            live_cfg = get_live_module_config(module_name)
            if not is_module_config_like(live_cfg):
                return False
            if not callable(getattr(live_cfg, "custom_handler", None)):
                return False

            owner = get_live_module_owner(module_name)
            handler_data = build_custom_config_handler_data(module_name, modules_page)
            try:
                if hasattr(live_cfg, "trigger_custom_handler"):
                    result = await live_cfg.trigger_custom_handler(
                        owner, event, handler_data
                    )
                else:
                    result = live_cfg.custom_handler(owner, event)
                    if inspect.isawaitable(result):
                        result = await result

                if result is None:
                    return True
                if isinstance(result, dict):
                    text = result.get("text", "")
                    buttons = result.get("buttons")
                    parse_mode = result.get("parse_mode", "html")
                    await event.edit(text, buttons=buttons, parse_mode=parse_mode)
                    return True
                if isinstance(result, tuple):
                    text = result[0] if len(result) > 0 else ""
                    buttons = result[1] if len(result) > 1 else None
                    parse_mode = result[2] if len(result) > 2 else "html"
                    await event.edit(text, buttons=buttons, parse_mode=parse_mode)
                    return True
                if isinstance(result, str):
                    await event.edit(result, parse_mode="html")
                    return True
                return True
            except Exception as e:
                await kernel.handle_error(
                    e,
                    message="Custom module config handler error",
                    event=event,
                )
                await event.answer(t("error", error=str(e)[:50]), alert=True)
                return True

        async def _build_module_key_view_payload(
            module_name, key, page, event=None, parent_group_key=None
        ):
            live_cfg = get_live_module_config(module_name)
            if is_module_config_like(live_cfg) and hasattr(live_cfg, "get_ui_item"):
                ui_item = live_cfg.get_ui_item(key)
                result = await _dispatch_ui_item(
                    module_name, key, ui_item, page, parent_group_key, event
                )
                if result is not None:
                    return result

            module_config = await kernel.get_module_config(module_name, {})
            if (
                is_module_config_like(live_cfg)
                and hasattr(live_cfg, "keys")
                and key in live_cfg.keys()
            ):
                module_config = live_cfg

            is_module_config = is_module_config_like(module_config)
            is_dict_config = isinstance(module_config, dict) and module_config.get(
                "__mcub_config__"
            )

            if is_module_config:
                ui_item = (
                    module_config.get_ui_item(key)
                    if hasattr(module_config, "get_ui_item")
                    else None
                )
                result = await _dispatch_ui_item(
                    module_name, key, ui_item, page, parent_group_key, event
                )
                if result is not None:
                    return result

                if key not in module_config.keys():
                    return None
                value = module_config[key]
                config_value = module_config._values.get(key)
                is_hidden = config_value.hidden if config_value else False
                is_secret = (
                    bool(getattr(config_value.validator, "secret", False))
                    if config_value
                    else False
                )
            elif is_dict_config:
                if key not in module_config or key == "__mcub_config__":
                    return None
                value = module_config[key]
                is_hidden = False
                is_secret = False
                config_value = None
            else:
                if key not in module_config:
                    return None
                value = module_config[key]
                is_hidden = False
                is_secret = False
                config_value = None

            if config_value is None:
                is_module_config = is_module_config_like(module_config)
                try:
                    if is_module_config_like(live_cfg):
                        config_value = live_cfg._values.get(key)
                        if config_value is not None:
                            is_hidden = is_hidden or config_value.hidden
                            is_secret = is_secret or bool(
                                getattr(config_value.validator, "secret", False)
                            )
                except Exception:
                    pass

            value_type = type(value).__name__
            type_emoji = get_type_emoji(value_type)

            if is_hidden or is_secret:
                display_value = f"<code>{'•' * len(key) if len(key) > 0 else '•••'}</code>"
            elif isinstance(value, (dict, list)):
                formatted_value = json.dumps(value, ensure_ascii=False, indent=2)
                display_value = f"<pre>{html.escape(formatted_value)}</pre>"
                display_value = wrap_long_display_value(display_value, formatted_value)
            elif value is None:
                if config_value is not None and config_value.default is not None:
                    default_str = str(config_value.default)
                    display_value = (
                        f"<code>{html.escape(default_str)}</code> <i>(default)</i>"
                    )
                    display_value = wrap_long_display_value(display_value, default_str)
                else:
                    display_value = "<code>null</code>"
            elif isinstance(value, bool):
                display_value = "✔️ <code>True</code>" if value else "✖️ <code>False</code>"
            elif isinstance(value, str):
                escaped_value = html.escape(value)
                display_value = f"<code>{escaped_value}</code>"
                display_value = wrap_long_display_value(display_value, value)
            else:
                raw_value = str(value)
                display_value = f"<code>{html.escape(raw_value)}</code>"
                display_value = wrap_long_display_value(display_value, raw_value)

            text = t(
                "key_view",
                note=emoji_provider["📝"],
                key=f"{module_name}.{key}",
                type_emoji=type_emoji,
                value_type=value_type,
                display_value=display_value,
            )

            choices = None
            is_multi_choice = False
            if choices is None:
                try:
                    live_cfg = getattr(kernel, "_live_module_configs", {}).get(module_name)
                    if live_cfg is None:
                        live_mod = kernel.loaded_modules.get(
                            module_name
                        ) or kernel.system_modules.get(module_name)
                        if live_mod is not None:
                            live_cfg = getattr(live_mod, "config", None)
                    if is_module_config_like(live_cfg):
                        cv = live_cfg._values.get(key)
                        if cv and hasattr(cv, "validator"):
                            choices = getattr(cv.validator, "choices", None)
                            is_multi_choice = is_multi_choice_validator(cv.validator)
                except Exception:
                    pass

            description = ""
            placeholders_help = ""
            validator = None
            if config_value:
                validator = config_value.validator
                is_multi_choice = is_multi_choice_validator(validator)
                owner = get_live_module_owner(module_name)
                description = (
                    config_value.get_description(owner)
                    if hasattr(config_value, "get_description")
                    else config_value.description
                )
                if description:
                    text += f"\n\n{emoji_provider['📖']} <blockquote expandable><i>{html.escape(str(description))}</i></blockquote>"

                if getattr(validator, "supports_placeholders", False):
                    scope_name = (
                        getattr(validator, "placeholder_scope", None) or module_name
                    )
                    placeholders_help = utils.config_placeholders(scope_name)
                    if scope_name != module_name:
                        module_placeholders = utils.config_placeholders(module_name)
                        if module_placeholders:
                            placeholders_help = (
                                f"{module_placeholders}\n{placeholders_help}"
                                if placeholders_help
                                else module_placeholders
                            )
                    if placeholders_help:
                        text += (
                            f"\n\n{emoji_provider['📋']} <b>{t('cfg_placeholders_title')}</b>:"
                            f"\n<blockquote expandable><i>{html.escape(placeholders_help)}</i></blockquote>"
                        )
                choices = getattr(validator, "choices", None)
                if choices:
                    choices_str = ", ".join(f"<code>{c}</code>" for c in choices)
                    text += (
                        f"\n{emoji_provider['📋']} <b>{t('cfg_choices')}</b>: {choices_str}"
                    )
                v_min = getattr(validator, "min", None)
                v_max = getattr(validator, "max", None)
                if v_min is not None or v_max is not None:
                    if v_min is not None and v_max is not None:
                        text += f"\n{emoji_provider['🔢']} <b>{t('cfg_range_both', min=v_min, max=v_max)}</b>"
                    elif v_min is not None:
                        text += f"\n{emoji_provider['🔢']} <b>{t('cfg_range_min', min=v_min)}</b>"
                    elif v_max is not None:
                        text += f"\n{emoji_provider['🔢']} <b>{t('cfg_range_max', max=v_max)}</b>"
                min_len = getattr(validator, "min_len", None)
                max_len = getattr(validator, "max_len", None)
                if min_len is not None or max_len is not None:
                    if min_len is not None and max_len is not None:
                        text += f"\n{emoji_provider['📝']} <b>{t('cfg_len_both', min=min_len, max=max_len)}</b>"
                    elif min_len is not None:
                        text += f"\n{emoji_provider['📝']} <b>{t('cfg_len_min', min=min_len)}</b>"
                    elif max_len is not None:
                        text += f"\n{emoji_provider['📝']} <b>{t('cfg_len_max', max=max_len)}</b>"
            if value_type == "bool":
                text += f"\n{emoji_provider['☑️']} <b>{t('cfg_type_bool')}</b>"

            rich_card = None
            if rich_on():
                rich_card = rich_key_card(
                    lang_code(),
                    icon=emoji_provider["📝"],
                    scope=module_name,
                    key=key,
                    value=value,
                    value_type=value_type,
                    hidden=bool(is_hidden or is_secret),
                    has_default=bool(
                        config_value is not None and hasattr(config_value, "default")
                    ),
                    default=(
                        getattr(config_value, "default", None)
                        if config_value is not None
                        else None
                    ),
                    description=str(description or ""),
                    placeholders=str(placeholders_help or ""),
                    choices=choices,
                    vmin=getattr(validator, "min", None),
                    vmax=getattr(validator, "max", None),
                    min_len=getattr(validator, "min_len", None),
                    max_len=getattr(validator, "max_len", None),
                )

            buttons = []

            if value_type == "bool":
                toggle_text = t("toggle_false") if value else t("toggle_true")
                toggle_style = "danger" if value else "success"
                bool_id = generate_key_id(f"{module_name}__{key}", page, "bool")
                kernel.cache.set(
                    f"module_bool_{bool_id}",
                    module_key_cache_value(module_name, key, page, parent_group_key),
                    ttl=86400,
                )
                buttons.append(
                    [
                        Button.inline(
                            toggle_text,
                            data=f"cfg_modules_bool_{bool_id}".encode(),
                            style=toggle_style,
                        )
                    ]
                )
            else:
                if not is_hidden and not is_secret and not choices and value_type != "dict":
                    key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
                    cache_module_key_view(
                        key_id, module_name, key, page, parent_group_key, event=event
                    )

                    buttons.append(
                        [
                            Button.switch_inline(
                                text=t("btn_edit"),
                                query=f"fcfg module {module_name} set {key_id} ",
                                same_peer=True,
                                style="primary",
                            )
                        ]
                    )
                    if rich_on() and config_value is not None:
                        step_row = build_step_row(
                            module_name, key, page, parent_group_key, value
                        )
                        if step_row:
                            buttons.append(step_row)

            if choices and not is_hidden and not is_secret:
                choice_id = generate_key_id(f"{module_name}__{key}", page, "choice")
                cache_key = f"module_choice_{choice_id}"
                kernel.cache.set(
                    cache_key,
                    (
                        module_name,
                        key,
                        page,
                        list(choices),
                        parent_group_key,
                        is_multi_choice,
                    ),
                    ttl=86400,
                )
                choice_buttons = []
                row = []
                for i, choice in enumerate(choices):
                    is_selected = (
                        choice in value
                        if is_multi_choice and isinstance(value, (list, tuple, set))
                        else choice == value
                    )
                    btn_text = f"{'☑️' if is_selected else '🔘'} {choice}"
                    row.append(
                        Button.inline(
                            btn_text,
                            data=f"cfg_module_choice_{choice_id}-{i}".encode(),
                        )
                    )
                    if len(row) == 3:
                        choice_buttons.append(row)
                        row = []
                if row:
                    choice_buttons.append(row)
                for row in choice_buttons:
                    buttons.append(row)

            if (
                not is_hidden
                and not is_secret
                and not is_multi_choice
                and value_type in ("list", "dict")
            ):
                key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
                cache_module_key_view(
                    key_id, module_name, key, page, parent_group_key, event=event
                )
                _append_module_list_dict_buttons(buttons, module_name, key_id, value_type)

            if is_hidden or is_secret:
                key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
                cache_module_key_view(
                    key_id, module_name, key, page, parent_group_key, event=event
                )
                buttons.append(
                    [
                        Button.inline(
                            t("btn_reveal"),
                            data=f"cfg_module_reveal_{key_id}".encode(),
                            style="primary",
                        )
                    ]
                )
                if is_secret and not is_hidden:
                    key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
                    cache_module_key_view(
                        key_id, module_name, key, page, parent_group_key, event=event
                    )
                    buttons.append(
                        [
                            Button.switch_inline(
                                text=t("btn_edit"),
                                query=f"fcfg module {module_name} set {key_id} ",
                                same_peer=True,
                                style="primary",
                            )
                        ]
                    )

            key_id = generate_key_id(f"{module_name}__{key}", page, "module_cfg")
            cache_module_key_view(
                key_id, module_name, key, page, parent_group_key, event=event
            )

            if config_value is not None and hasattr(config_value, "default"):
                show_reset = (value is None and config_value.default is not None) or (
                    value is not None and value != config_value.default
                )
                if show_reset:
                    reset_id = generate_key_id(f"{module_name}__{key}", page, "reset")
                    kernel.cache.set(
                        f"module_cfg_reset_{reset_id}",
                        module_key_cache_value(module_name, key, page, parent_group_key),
                        ttl=86400,
                    )
                    buttons.append(
                        [
                            Button.inline(
                                t("btn_reset_default"),
                                data=f"cfg_module_reset_{reset_id}".encode(),
                                style="danger",
                            )
                        ]
                    )

            buttons.append(
                [
                    Button.inline(
                        t("btn_back_simple"),
                        data=_make_back_data(module_name, page, parent_group_key),
                    ),
                    Button.inline("🔄", data=f"module_cfg_view_{key_id}".encode()),
                ]
            )
            buttons.append([Button.inline("❌ Close", data=b"cfg_close", style="danger")])
            return Payload((text, buttons), rich=rich_card)

        async def show_module_config_view(event, module_name, page=0):
            try:
                module_config = await kernel.get_module_config(module_name, None)
                if module_config is None:
                    await event.answer(t("no_config"), alert=True)
                    return

                items = get_module_config_items(module_name, module_config)

                layout_items = len(items)
                total_items = count_module_config_items(items)
                total_pages = (
                    (layout_items + config_settings.items_per_page - 1)
                    // config_settings.items_per_page
                    if layout_items > 0
                    else 1
                )

                if page < 0:
                    page = 0
                if page >= total_pages:
                    page = total_pages - 1

                start_idx = page * config_settings.items_per_page
                end_idx = start_idx + config_settings.items_per_page
                page_keys = items[start_idx:end_idx]

                text = t(
                    "module_config_title",
                    puzzle=emoji_provider["🧩"],
                    module_name=module_name,
                    page_emoji=emoji_provider["📰"],
                    page=page + 1,
                    total_pages=total_pages,
                    total_items=total_items,
                )

                buttons = create_module_config_buttons(
                    module_name, page_keys, page, total_pages
                )
                rich = None
                if rich_on():
                    rich = module_page_rich(
                        module_name, page_keys, page, total_pages, total_items
                    )
                await show(event, Payload((text, buttons), rich=rich))

            except Exception as e:
                await event.answer(t("error", error=str(e)[:50]), alert=True)

        class Api:

            async def open_module_config(self, event, module_name, page=0):
                await show_module_config_view(event, module_name, page=0)

        api = Api()

        sys.modules["config_api"] = api

        async def show_module_key_view(
            event, module_name, key, page, parent_group_key=None
        ):
            try:
                payload = await _build_module_key_view_payload(
                    module_name, key, page, event, parent_group_key
                )
                if payload is None:
                    await event.answer(t("not_found"), alert=True)
                    return
                if payload is NO_EDIT:
                    return
                await show(event, payload, classic_rich=True)
            except MessageNotModifiedError:
                return
            except Exception as e:
                if "Content of the message was not modified" in str(e):
                    return
                await kernel.handle_error(
                    e,
                    message="Config module key view error",
                    event=event,
                )
                await event.answer(t("error", error=str(e)[:50]), alert=True)

        async def toggle_module_bool_key(
            event, module_name, key, page, parent_group_key=None
        ):
            try:
                module_config = await get_writable_module_config(module_name, key)

                is_module_config = is_module_config_like(module_config)
                is_dict_config = isinstance(module_config, dict) and module_config.get(
                    "__mcub_config__"
                )

                if is_module_config:
                    if key not in module_config.keys():
                        await event.answer(t("not_found"), alert=True)
                        return
                    value = module_config[key]
                    if not isinstance(value, bool):
                        await event.answer(t("not_boolean"), alert=True)
                        return
                    module_config[key] = not value
                    await kernel.save_module_config(
                        module_name,
                        (
                            module_config.to_dict()
                            if hasattr(module_config, "to_dict")
                            else module_config
                        ),
                    )
                elif is_dict_config:
                    if key not in module_config or key == "__mcub_config__":
                        await event.answer(t("not_found"), alert=True)
                        return
                    value = module_config[key]
                    if not isinstance(value, bool):
                        await event.answer(t("not_boolean"), alert=True)
                        return
                    module_config[key] = not value
                    await kernel.save_module_config(module_name, module_config)
                    add_module_to_config_cache(module_name)
                else:
                    if key not in module_config:
                        await event.answer(t("not_found"), alert=True)
                        return
                    value = module_config[key]
                    if not isinstance(value, bool):
                        await event.answer(t("not_boolean"), alert=True)
                        return
                    module_config[key] = not value
                    await kernel.save_module_config(module_name, module_config)
                    add_module_to_config_cache(module_name)

                await show_module_key_view(event, module_name, key, page, parent_group_key)
                module_config = await get_writable_module_config(module_name, key)
                new_value = module_config[key]
                await event.answer(t("changed_to", value=new_value), alert=False)

            except Exception as e:
                await event.answer(t("error", error=str(e)[:50]), alert=True)

        def fcfg_confirm_article_text(event, confirm_id: str) -> str:
            btn_id = html.escape(f"fcfg_confirm_{confirm_id}", quote=True)
            if not getattr(event, "sender_id", False) == getattr(kernel, "ADMIN_ID", False):
                tip = "\n🗿 <em>The message will not be deleted on its own....</em>"
            else:
                tip = "\n⏳ <em>This message will be deleted!</em>"
            return (
                f"🎲 <strong><a href='tg://btn/{btn_id}'>"
                "I send a request to the module...​</a></strong>"
            ) + tip

        async def generate_simple_set_article(
            event,
            key_id,
            key,
            value_str,
            scope="kernel",
            module_name=None,
            expected_type=None,
        ):
            try:
                user_id = getattr(event, "sender_id", None)
                if user_id is None and getattr(event, "sender", None):
                    user_id = event.sender.id

                value = parse_value(value_str, expected_type)
                confirm_id = str(uuid.uuid4())[:8]

                cache_key = f"fcfg_confirm_{confirm_id}"
                kernel.cache.set(
                    cache_key,
                    {
                        "action": "set",
                        "scope": scope,
                        "module_name": module_name,
                        "cache_scope": (
                            "module_cfg_view" if scope == "module" else "cfg_view"
                        ),
                        "key_id": key_id,
                        "key": key,
                        "value": value,
                        "user_id": user_id,
                        "value_str": value_str[:50],
                    },
                    ttl=300,
                )

                scope_prefix = (
                    f"[{module_name}] " if scope == "module" and module_name else ""
                )
                builder = event.builder.article(
                    id=confirm_id,
                    title=f"✅ Set: {scope_prefix}{key} = {value_str[:50]}",
                    description=f"✅ Set: {scope_prefix}{key} = {value_str[:50]}",
                    text=fcfg_confirm_article_text(event, confirm_id),
                    parse_mode="html",
                )

                await event.answer([builder])
            except Exception as e:
                await event.answer(
                    [event.builder.article("Error", text=f"❌ Oшибкa: {str(e)[:50]}")]
                )

        async def generate_add_articles(
            event,
            data_type,
            key_id,
            key,
            current_value,
            value_str,
            scope="kernel",
            module_name=None,
        ):
            try:
                user_id = getattr(event, "sender_id", None)
                if user_id is None and getattr(event, "sender", None):
                    user_id = event.sender.id

                if data_type == "list":
                    value = parse_value(value_str)
                    confirm_id = str(uuid.uuid4())[:8]

                    cache_key = f"fcfg_confirm_{confirm_id}"
                    kernel.cache.set(
                        cache_key,
                        {
                            "action": "list_add",
                            "scope": scope,
                            "module_name": module_name,
                            "cache_scope": (
                                "module_cfg_view" if scope == "module" else "cfg_view"
                            ),
                            "key_id": key_id,
                            "key": key,
                            "value": value,
                            "user_id": user_id,
                            "value_str": value_str[:50],
                        },
                        ttl=300,
                    )

                    builder = event.builder.article(
                        id=confirm_id,
                        title=t("list_add_confirm", value=value_str[:50]),
                        description=t("list_add_confirm", value=value_str[:50]),
                        text=fcfg_confirm_article_text(event, confirm_id),
                        parse_mode="html",
                    )

                    await event.answer([builder])

                elif data_type == "dict":
                    subkey_parts = value_str.split(maxsplit=1)
                    if len(subkey_parts) < 2:
                        await event.answer(
                            [
                                event.builder.article(
                                    "Error",
                                    text="❌ Укaжитe ключ и знaчeниe: fcfg dict add <key_id> <subkey> <value>",
                                )
                            ],
                        )
                        return

                    subkey, dict_value_str = subkey_parts[0], subkey_parts[1]
                    dict_value = parse_value(dict_value_str)

                    confirm_id = str(uuid.uuid4())[:8]
                    cache_key = f"fcfg_confirm_{confirm_id}"
                    kernel.cache.set(
                        cache_key,
                        {
                            "action": "dict_add",
                            "scope": scope,
                            "module_name": module_name,
                            "cache_scope": (
                                "module_cfg_view" if scope == "module" else "cfg_view"
                            ),
                            "key_id": key_id,
                            "key": key,
                            "subkey": subkey,
                            "value": dict_value,
                            "user_id": user_id,
                            "value_str": f"{subkey}: {dict_value_str[:50]}",
                        },
                        ttl=300,
                    )

                    builder = event.builder.article(
                        id=confirm_id,
                        title=t("dict_add_confirm", key=subkey, value=dict_value_str[:30]),
                        description=t(
                            "dict_add_confirm", key=subkey, value=dict_value_str[:30]
                        ),
                        text=fcfg_confirm_article_text(event, confirm_id),
                        parse_mode="html",
                    )

                    await event.answer([builder])

            except Exception as e:
                await event.answer(
                    [event.builder.article("Error", text=f"❌ Oшибкa: {str(e)[:50]}")]
                )

        async def generate_del_articles(
            event, data_type, key_id, key, current_value, scope="kernel", module_name=None
        ):
            builders = []
            user_id = getattr(event, "sender_id", None)
            if user_id is None and getattr(event, "sender", None):
                user_id = event.sender.id

            if data_type == "list":
                if not current_value:
                    await event.answer(
                        [event.builder.article("Empty", text=t("list_empty"))]
                    )
                    return

                for index, item in enumerate(current_value):
                    confirm_id = str(uuid.uuid4())[:8]
                    cache_key = f"fcfg_confirm_{confirm_id}"

                    kernel.cache.set(
                        cache_key,
                        {
                            "action": "list_del",
                            "scope": scope,
                            "module_name": module_name,
                            "cache_scope": (
                                "module_cfg_view" if scope == "module" else "cfg_view"
                            ),
                            "key_id": key_id,
                            "key": key,
                            "index": index,
                            "user_id": user_id,
                            "value_str": f"Индeкc {index}: {str(item)[:30]}",
                        },
                        ttl=300,
                    )

                    builder = event.builder.article(
                        id=confirm_id,
                        title=t("list_remove_confirm", index=index, value=str(item)[:50]),
                        description=t(
                            "list_remove_confirm", index=index, value=str(item)[:50]
                        ),
                        text=fcfg_confirm_article_text(event, confirm_id),
                        parse_mode="html",
                    )
                    builders.append(builder)

            elif data_type == "dict":
                if not current_value:
                    await event.answer(
                        [event.builder.article("Empty", text=t("dict_empty"))]
                    )
                    return

                for subkey in current_value.keys():
                    confirm_id = str(uuid.uuid4())[:8]
                    cache_key = f"fcfg_confirm_{confirm_id}"

                    kernel.cache.set(
                        cache_key,
                        {
                            "action": "dict_del",
                            "scope": scope,
                            "module_name": module_name,
                            "cache_scope": (
                                "module_cfg_view" if scope == "module" else "cfg_view"
                            ),
                            "key_id": key_id,
                            "key": key,
                            "subkey": subkey,
                            "user_id": user_id,
                            "value_str": f"Ключ: {subkey}",
                        },
                        ttl=300,
                    )

                    value = current_value[subkey]
                    builder = event.builder.article(
                        id=confirm_id,
                        title=t("dict_remove_confirm", key=subkey),
                        description=f"Знaчeниe: {str(value)[:50]}...",
                        text=fcfg_confirm_article_text(event, confirm_id),
                        parse_mode="html",
                    )
                    builders.append(builder)

            if builders:
                await event.answer(builders[:INLINE_RESULTS_LIMIT])
            else:
                await event.answer([event.builder.article("Empty", text=t("list_empty"))])

        async def generate_set_articles(
            event,
            data_type,
            key_id,
            key,
            current_value,
            value_str,
            scope="kernel",
            module_name=None,
        ):
            try:
                user_id = getattr(event, "sender_id", None)
                if user_id is None and getattr(event, "sender", None):
                    user_id = event.sender.id

                new_value = parse_value(value_str)
                builders = []

                if data_type == "list":
                    if not current_value:
                        await event.answer(
                            [event.builder.article("Empty", text=t("list_empty"))]
                        )
                        return

                    for index, item in enumerate(current_value):
                        confirm_id = str(uuid.uuid4())[:8]
                        cache_key = f"fcfg_confirm_{confirm_id}"

                        kernel.cache.set(
                            cache_key,
                            {
                                "action": "list_set",
                                "scope": scope,
                                "module_name": module_name,
                                "cache_scope": (
                                    "module_cfg_view" if scope == "module" else "cfg_view"
                                ),
                                "key_id": key_id,
                                "key": key,
                                "index": index,
                                "value": new_value,
                                "user_id": user_id,
                                "old_value": item,
                                "value_str": f"Зaмeнить '{str(item)[:30]}' нa '{value_str[:30]}'",
                            },
                            ttl=300,
                        )

                        builder = event.builder.article(
                            id=confirm_id,
                            title=t(
                                "list_set_confirm",
                                index=index,
                                old=str(item)[:30],
                                new=value_str[:30],
                            ),
                            description=t(
                                "list_set_confirm",
                                index=index,
                                old=str(item)[:30],
                                new=value_str[:30],
                            ),
                            text=fcfg_confirm_article_text(event, confirm_id),
                            parse_mode="html",
                        )
                        builders.append(builder)

                elif data_type == "dict":
                    if not current_value:
                        await event.answer(
                            [event.builder.article("Empty", text=t("dict_empty"))]
                        )
                        return

                    for subkey in current_value.keys():
                        confirm_id = str(uuid.uuid4())[:8]
                        cache_key = f"fcfg_confirm_{confirm_id}"

                        old_value = current_value[subkey]
                        kernel.cache.set(
                            cache_key,
                            {
                                "action": "dict_set",
                                "scope": scope,
                                "module_name": module_name,
                                "cache_scope": (
                                    "module_cfg_view" if scope == "module" else "cfg_view"
                                ),
                                "key_id": key_id,
                                "key": key,
                                "subkey": subkey,
                                "value": new_value,
                                "user_id": user_id,
                                "old_value": old_value,
                                "value_str": f"Ключ {subkey}: '{str(old_value)[:30]}' → '{value_str[:30]}'",
                            },
                            ttl=300,
                        )

                        builder = event.builder.article(
                            id=confirm_id,
                            title=t(
                                "dict_set_confirm",
                                key=subkey,
                                old=str(old_value)[:30],
                                new=value_str[:30],
                            ),
                            description=t(
                                "dict_set_confirm",
                                key=subkey,
                                old=str(old_value)[:30],
                                new=value_str[:30],
                            ),
                            text=fcfg_confirm_article_text(event, confirm_id),
                            parse_mode="html",
                        )
                        builders.append(builder)

                if builders:
                    await event.answer(builders[:INLINE_RESULTS_LIMIT])
                else:
                    await event.answer(
                        [event.builder.article("Empty", text=t("list_empty"))]
                    )

            except Exception as e:
                await event.answer(
                    [event.builder.article("Error", text=f"❌ Oшибкa: {str(e)[:50]}")]
                )

        async def chosen_result_handler(event):
            result_id = event.id
            user_id = event.user_id

            cache_key = f"fcfg_confirm_{result_id}"
            confirm_data = kernel.cache.get(cache_key)

            if not confirm_data:
                if hasattr(event, "answer"):
                    await event.answer(t("fcfg_confirm_expired"), alert=True)
                return

            if confirm_data["user_id"] != user_id:
                kernel.logger.warning(
                    f"FCFG confirm user mismatch: {user_id} != {confirm_data['user_id']}"
                )
                return

            action = confirm_data.get("action", "set")
            key = confirm_data["key"]
            scope = confirm_data.get("scope", "kernel")
            module_name = confirm_data.get("module_name")
            key_id = confirm_data.get("key_id")
            expected_scope = scope
            expected_module_name = module_name

            async def show_validation_error(error: ValidationError) -> None:
                error_text = html.escape(str(error))
                scope_label = module_name if scope == "module" and module_name else "kernel"
                text = (
                    f"{emoji_provider['❌']} <b>Validation error</b>"
                    f"\n<blockquote><code>{html.escape(str(scope_label))}.{html.escape(str(key))}</code></blockquote>"
                    f"\n<code>{error_text}</code>"
                )
                back_data = (
                    f"module_cfg_view_{key_id}".encode()
                    if scope == "module"
                    else f"cfg_view_{key_id}".encode()
                )
                buttons = [[Button.inline("🔙", data=back_data)]] if key_id else None

                saved = msg_manager.get_event(key_id) if key_id else None
                if saved is not None:
                    try:
                        error_rich = None
                        if rich_on():
                            error_rich = "\n".join(
                                [
                                    rich_head(
                                        emoji_provider["❌"],
                                        (RL("error"), "danger"),
                                        (str(scope_label), None),
                                        (str(key), None),
                                    ),
                                    f"<pre>{error_text}</pre>",
                                ]
                            )
                        await show(saved, Payload((text, buttons), rich=error_rich))
                        return
                    except Exception as edit_error:
                        kernel.logger.debug(
                            f"Failed to edit validation error form: {edit_error}"
                        )

                if kernel.is_bot_available():
                    try:
                        await kernel.bot_client.send_message(
                            user_id, text, buttons=buttons, parse_mode="html"
                        )
                    except Exception as send_error:
                        kernel.logger.debug(
                            f"Failed to send validation error message: {send_error}"
                        )

            try:
                success = False
                message = ""

                module_cached = None
                kernel_cached = None

                if key_id:
                    module_cached = kernel.cache.get(f"module_cfg_view_{key_id}")
                    kernel_cached = kernel.cache.get(f"cfg_view_{key_id}")

                    if module_cached:
                        cached_module_name, cached_key, _, _ = unpack_module_key_cache(
                            module_cached
                        )
                        if cached_key != key:
                            raise ValueError("Module key mapping mismatch")
                        scope = "module"
                        module_name = cached_module_name
                    elif kernel_cached:
                        cached_key, _, cached_type = kernel_cached
                        if cached_type != "kernel" or cached_key != key:
                            raise ValueError("Kernel key mapping mismatch")
                        scope = "kernel"
                    else:
                        raise ValueError("Key mapping expired")

                    if expected_scope == "module" and scope != "module":
                        raise ValueError(
                            "Refusing to write kernel config for module-scoped confirm"
                        )
                    if expected_scope == "kernel" and scope != "kernel":
                        raise ValueError(
                            "Refusing to write module config for kernel-scoped confirm"
                        )
                    if (
                        expected_scope == "module"
                        and expected_module_name
                        and module_name != expected_module_name
                    ):
                        raise ValueError("Module mismatch in confirmation mapping")

                is_module_scope = scope == "module"
                target_config = kernel.config

                if is_module_scope:
                    if not module_name:
                        raise ValueError("Module name is not specified")
                    target_config = await get_writable_module_config(module_name, key)
                    is_module_config = is_module_config_like(target_config)
                    is_dict_config = isinstance(target_config, dict) and target_config.get(
                        "__mcub_config__"
                    )

                def has_key(cfg_key):
                    if is_module_scope and (is_module_config or is_dict_config):
                        if is_module_config:
                            return cfg_key in target_config.keys()
                        return cfg_key in target_config and cfg_key != "__mcub_config__"
                    return cfg_key in target_config

                def get_value(cfg_key):
                    return target_config[cfg_key]

                def set_value(cfg_key, cfg_value):
                    target_config[cfg_key] = cfg_value

                old_val = ""
                new_val = ""

                if action == "set":
                    value = confirm_data["value"]
                    old_val = get_value(key) if has_key(key) else target_config.get(key, "")
                    new_val = value
                    set_value(key, value)
                    success = True
                    message = t(
                        "fcfg_confirm_success", key=key, value=html.escape(str(value))
                    )

                elif action == "list_add":
                    value = confirm_data["value"]
                    if has_key(key) and isinstance(get_value(key), list):
                        current_list = list(get_value(key))
                        current_list.append(value)
                        set_value(key, current_list)
                        success = True
                        new_val = value
                        message = t("list_add_confirm", value=html.escape(str(value)))
                    else:
                        message = f"❌ Ключ {key} нe являeтcя cпиcкoм"

                elif action == "list_del":
                    index = confirm_data["index"]
                    if has_key(key) and isinstance(get_value(key), list):
                        current_list = list(get_value(key))
                        if 0 <= index < len(current_list):
                            removed = current_list.pop(index)
                            set_value(key, current_list)
                            success = True
                            old_val = removed
                            message = t(
                                "list_remove_confirm",
                                index=index,
                                value=html.escape(str(removed)),
                            )
                        else:
                            message = f"❌ Индeкc {index} внe диaпaзoнa"
                    else:
                        message = f"❌ Ключ {key} нe являeтcя cпиcкoм"

                elif action == "list_set":
                    index = confirm_data["index"]
                    value = confirm_data["value"]
                    if has_key(key) and isinstance(get_value(key), list):
                        current_list = list(get_value(key))
                        if 0 <= index < len(current_list):
                            old_value = current_list[index]
                            current_list[index] = value
                            set_value(key, current_list)
                            success = True
                            old_val = old_value
                            new_val = value
                            message = t(
                                "list_set_confirm",
                                index=index,
                                old=html.escape(str(old_value)),
                                new=html.escape(str(value)),
                            )
                        else:
                            message = f"❌ Индeкc {index} внe диaпaзoнa"
                    else:
                        message = f"❌ Ключ {key} нe являeтcя cпиcкoм"

                elif action == "dict_add":
                    subkey = confirm_data["subkey"]
                    value = confirm_data["value"]
                    if has_key(key) and isinstance(get_value(key), dict):
                        current_dict = dict(get_value(key))
                        current_dict[subkey] = value
                        set_value(key, current_dict)
                        success = True
                        new_val = f"{subkey}: {value}"
                        message = t(
                            "dict_add_confirm", key=subkey, value=html.escape(str(value))
                        )
                    else:
                        message = f"❌ Ключ {key} нe являeтcя cлoвapeм"

                elif action == "dict_del":
                    subkey = confirm_data["subkey"]
                    if has_key(key) and isinstance(get_value(key), dict):
                        current_dict = dict(get_value(key))
                        if subkey in current_dict:
                            removed_value = current_dict.pop(subkey)
                            set_value(key, current_dict)
                            success = True
                            old_val = f"{subkey}: {removed_value}"
                            message = t("dict_remove_confirm", key=subkey)
                        else:
                            message = f"❌ Ключ {subkey} нe нaйдeн в cлoвape"
                    else:
                        message = f"❌ Ключ {key} нe являeтcя cлoвapeм"

                elif action == "dict_set":
                    subkey = confirm_data["subkey"]
                    value = confirm_data["value"]
                    if has_key(key) and isinstance(get_value(key), dict):
                        current_dict = dict(get_value(key))
                        if subkey in current_dict:
                            old_value = current_dict[subkey]
                            current_dict[subkey] = value
                            set_value(key, current_dict)
                            success = True
                            old_val = f"{subkey}: {old_value}"
                            new_val = f"{subkey}: {value}"
                            message = t(
                                "dict_set_confirm",
                                key=subkey,
                                old=html.escape(str(old_value)),
                                new=html.escape(str(value)),
                            )
                        else:
                            message = f"❌ Ключ {subkey} нe нaйдeн в cлoвape"
                    else:
                        message = f"❌ Ключ {key} нe являeтcя cлoвapeм"

                if success:
                    if is_module_scope:
                        if is_module_config:
                            await kernel.save_module_config(
                                module_name,
                                (
                                    target_config.to_dict()
                                    if hasattr(target_config, "to_dict")
                                    else target_config
                                ),
                            )
                        else:
                            await kernel.save_module_config(module_name, target_config)
                        add_module_to_config_cache(module_name)
                        kernel.logger.info(
                            f"Module config updated via inline fcfg: {module_name}.{key} = {confirm_data.get('value', 'N/A')}"
                        )
                    else:
                        await save_config()
                        kernel.logger.info(
                            f"Config updated via inline fcfg: {key} = {confirm_data.get('value', 'N/A')}"
                        )

                    kernel.cache.set(cache_key, None, ttl=1)

                    hidden = key in SENSITIVE_KEYS or key in kernel.config.get(
                        "hidden_keys", []
                    )
                    if not hidden and is_module_scope:
                        live_cfg = getattr(kernel, "_live_module_configs", {}).get(
                            module_name
                        )
                        if live_cfg and hasattr(live_cfg, "_values"):
                            try:
                                cv = live_cfg._values.get(key)
                                if cv and (
                                    getattr(cv, "hidden", False)
                                    or getattr(
                                        getattr(cv, "validator", None), "secret", False
                                    )
                                ):
                                    hidden = True
                            except Exception:
                                pass
                    saved = msg_manager.get_event(key_id) if key_id else None
                    if saved is not None:
                        try:
                            scope_label = module_name if is_module_scope else "kernel"
                            if hidden:
                                safe = "*" * len(key)
                                display_old = safe
                                display_new = safe
                            else:
                                display_old = (
                                    html.escape(str(old_val)[:40]) if old_val != "" else "-"
                                )
                                display_new = (
                                    html.escape(str(new_val)[:40]) if new_val != "" else "-"
                                )
                            update_text = t(
                                "fcfg_module_update",
                                key=key,
                                module=scope_label,
                                old=display_old,
                                new=display_new,
                            )
                            update_buttons = [
                                [
                                    Button.inline(
                                        "🔙",
                                        data=(
                                            f"module_cfg_view_{key_id}".encode()
                                            if is_module_scope
                                            else f"cfg_view_{key_id}".encode()
                                        ),
                                    )
                                ]
                            ]
                            update_rich = None
                            if rich_on():
                                update_rich = "\n".join(
                                    [
                                        rich_head(
                                            emoji_provider["✅"],
                                            (RL("saved"), "success"),
                                            (str(scope_label), None),
                                            (str(key), None),
                                        ),
                                        rich_table(
                                            [
                                                [
                                                    html.escape(RL("was")),
                                                    f"<code>{display_old}</code>",
                                                ],
                                                [
                                                    html.escape(RL("now")),
                                                    f"<code>{display_new}</code>",
                                                ],
                                            ]
                                        ),
                                    ]
                                )
                            await show(
                                saved, Payload((update_text, update_buttons), rich=update_rich)
                            )
                            if is_module_scope and module_name == "config":
                                await refresh_settings()
                        except Exception as e:
                            kernel.logger.debug(f"Failed to edit with saved event: {e}")

                    if not saved and kernel.is_bot_available():
                        try:
                            await kernel.bot_client.send_message(
                                user_id, message, parse_mode="html"
                            )
                        except Exception as e:
                            kernel.logger.debug(f"Failed to send confirmation message: {e}")
                else:
                    if kernel.is_bot_available():
                        try:
                            await kernel.bot_client.send_message(
                                user_id, message, parse_mode="html"
                            )
                        except Exception as e:
                            kernel.logger.debug(f"Failed to send error message: {e}")

            except ValidationError as e:
                kernel.logger.debug(f"FCFG validation error: {e}")
                await show_validation_error(e)
            except Exception as e:
                kernel.logger.debug(f"FCFG confirm error: {e}")
                await kernel.handle_error(
                    e, message="Config result handler error", event=event
                )

        async def fcfg_inline_handler(event):

            query = event.text.strip()
            parts = query.split()

            if len(parts) < 3:
                await event.answer(
                    [event.builder.article("Usage", text=t("fcfg_inline_usage"))]
                )
                return

            module_mode = len(parts) >= 4 and parts[1].lower() == "module"
            module_name = parts[2] if module_mode else None

            if module_mode and len(parts) < 5:
                await event.answer(
                    [event.builder.article("Usage", text=t("fcfg_inline_usage"))]
                )
                return

            action_type = parts[3].lower() if module_mode else parts[1].lower()

            async def resolve_target(key_id):
                if module_mode:
                    cached = kernel.cache.get(f"module_cfg_view_{key_id}")
                    if not cached:
                        await event.answer(
                            [],
                        )
                        return None, None, None

                    cached_module_name, key, page, _ = unpack_module_key_cache(cached)
                    if cached_module_name != module_name:
                        await event.answer(
                            [
                                event.builder.article(
                                    "Error", text=t("fcfg_inline_id_not_found")
                                )
                            ],
                        )
                        return None, None, None

                    module_config = await get_writable_module_config(module_name, key)
                    is_new_format = is_module_config_like(module_config) or (
                        isinstance(module_config, dict)
                        and module_config.get("__mcub_config__")
                    )

                    if is_new_format:
                        if key not in module_config.keys():
                            await event.answer(
                                [event.builder.article("Not found", text=t("not_found"))]
                            )
                            return None, None, None
                        value = module_config[key]
                    else:
                        if key not in module_config:
                            await event.answer(
                                [event.builder.article("Not found", text=t("not_found"))]
                            )
                            return None, None, None
                        value = module_config[key]

                    return key, value, type(value).__name__

                cached = kernel.cache.get(f"cfg_view_{key_id}")
                if not cached:
                    await event.answer(
                        [
                            event.builder.article(
                                "Not found", text=t("fcfg_inline_id_not_found")
                            )
                        ]
                    )
                    return None, None, None

                key, _page, config_type = cached
                if config_type != "kernel":
                    await event.answer(
                        [event.builder.article("Error", text=t("fcfg_inline_id_not_found"))]
                    )
                    return None, None, None

                if key in SENSITIVE_KEYS:
                    await event.answer(
                        [
                            event.builder.article(
                                "Protected", text=t("fcfg_inline_protected")
                            )
                        ]
                    )
                    return None, None, None

                if key not in kernel.config:
                    await event.answer(
                        [event.builder.article("Not found", text=t("not_found"))]
                    )
                    return None, None, None

                value = kernel.config[key]
                return key, value, type(value).__name__

            scope = "module" if module_mode else "kernel"

            if action_type == "set":
                if module_mode:
                    parts_set = query.split(None, 5)
                    if len(parts_set) < 6:
                        await event.answer(
                            [
                                event.builder.article(
                                    "Usage", text="❌ Укaжитe key_id и знaчeниe"
                                )
                            ],
                        )
                        return
                    key_id = parts_set[4]
                    value_str = strip_formatting(parts_set[5])
                else:
                    parts_set = query.split(None, 3)
                    if len(parts_set) < 4:
                        await event.answer(
                            [
                                event.builder.article(
                                    "Usage", text="❌ Укaжитe key_id и знaчeниe"
                                )
                            ],
                        )
                        return
                    key_id = parts_set[2]
                    value_str = strip_formatting(parts_set[3])

                key, current_value, current_type = await resolve_target(key_id)
                if key is None:
                    return

                await generate_simple_set_article(
                    event,
                    key_id,
                    key,
                    value_str,
                    scope=scope,
                    module_name=module_name,
                    expected_type=current_type,
                )

            elif action_type in ["list", "dict"]:
                data_type = action_type

                if module_mode:
                    parts_op = query.split(None, 6)
                    if len(parts_op) < 6:
                        await event.answer(
                            [event.builder.article("Usage", text=t("fcfg_inline_usage"))]
                        )
                        return
                    action = parts_op[4].lower()
                    key_id = parts_op[5]
                    value_str = strip_formatting(parts_op[6]) if len(parts_op) > 6 else None
                else:
                    parts_op = query.split(None, 4)
                    if len(parts_op) < 4:
                        await event.answer(
                            [event.builder.article("Usage", text=t("fcfg_inline_usage"))]
                        )
                        return
                    action = parts_op[2].lower()
                    key_id = parts_op[3]
                    value_str = strip_formatting(parts_op[4]) if len(parts_op) > 4 else None

                key, current_value, current_type = await resolve_target(key_id)
                if key is None:
                    return

                if data_type == "list" and not isinstance(current_value, list):
                    await event.answer(
                        [],
                    )
                    return
                if data_type == "dict" and not isinstance(current_value, dict):
                    await event.answer(
                        [],
                    )
                    return

                if action == "add":
                    if not value_str:
                        await event.answer(
                            [],
                        )
                        return
                    await generate_add_articles(
                        event,
                        data_type,
                        key_id,
                        key,
                        current_value,
                        value_str,
                        scope=scope,
                        module_name=module_name,
                    )

                elif action == "del":
                    await generate_del_articles(
                        event,
                        data_type,
                        key_id,
                        key,
                        current_value,
                        scope=scope,
                        module_name=module_name,
                    )

                elif action == "set":
                    if not value_str:
                        await event.answer(
                            [],
                        )
                        return
                    await generate_set_articles(
                        event,
                        data_type,
                        key_id,
                        key,
                        current_value,
                        value_str,
                        scope=scope,
                        module_name=module_name,
                    )

                else:
                    await event.answer(
                        [],
                    )

            else:
                await event.answer(
                    [],
                )

        async def config_callback_handler(cb_event):
            data = cb_event.data.decode()
            await refresh_settings()

            if data == "cfg_ephemeral_close":
                await cb_event.answer()
                await cb_event.delete()
                return

            if data == "cfg_close":
                try:
                    peer = cb_event.input_chat
                    if peer:
                        result = await kernel.client.delete_messages(
                            peer, cb_event.message_id
                        )
                        affected = sum(r.pts_count for r in result)
                        if affected == 0:
                            kernel.logger.error(
                                'delete config message "%s", "%s" failed!',
                                cb_event.chat_id,
                                cb_event.message_id,
                            )
                        kernel.logger.debug("Delete (pts_count=%s)", affected)
                    else:
                        await cb_event.edit("❌ Closed")
                except Exception as e:
                    kernel.logger.error(
                        "Error in config_callback_handler cfg_close:\n%s",
                        traceback.format_exc(),
                    )
                    await kernel.handle_error(
                        e, message="Failed delete config message!", event=cb_event
                    )
                return

            if data.startswith("cfg_module_reset_"):
                try:
                    key_id = data[len("cfg_module_reset_") :]
                    cached = kernel.cache.get(f"module_cfg_reset_{key_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    module_name, key, page, parent_group_key = unpack_module_key_cache(
                        cached
                    )
                    live_config = getattr(kernel, "_live_module_configs", {}).get(
                        module_name
                    )
                    if live_config is None:
                        live_mod = kernel.loaded_modules.get(
                            module_name
                        ) or kernel.system_modules.get(module_name)
                        if live_mod is not None:
                            live_config = getattr(live_mod, "config", None)

                    if is_module_config_like(live_config):
                        config_value = live_config._values.get(key)
                        if config_value and hasattr(config_value, "default"):
                            default_val = config_value.default
                            live_config[key] = default_val
                            await kernel.save_module_config(
                                module_name, live_config.to_dict()
                            )
                            kernel.store_module_config_schema(module_name, live_config)
                            await show_module_key_view(
                                cb_event, module_name, key, page, parent_group_key
                            )
                            await cb_event.answer(t("reset_success"), alert=True)
                        else:
                            await cb_event.answer(t("no_default"), alert=True)
                    else:
                        await cb_event.answer(t("not_module_config"), alert=True)
                except Exception as e:
                    await cb_event.answer(t("error", error=str(e)[:50]), alert=True)
                return

            if data == "config_menu":
                try:
                    await show(
                        cb_event,
                        menu_payload(
                            '<tg-emoji emoji-id="5404451992456156919">🧬</tg-emoji>'
                        ),
                    )
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data == "config_settings":
                try:
                    await show(cb_event, settings_payload())
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_set_"):
                action = data[len("cfg_set_") :]
                try:
                    if action == "noop":
                        await cb_event.answer()
                        return
                    toast = await apply_setting(action)
                    await show(cb_event, settings_payload())
                    await cb_event.answer(toast or "", alert=False)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data == "cfg_search":
                try:
                    await show(cb_event, search_prompt_payload(cb_event))
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_step_"):
                step_id, _sep, delta_raw = data[len("cfg_step_") :].partition(":")
                cached = kernel.cache.get(f"module_step_{step_id}")
                if not cached:
                    await cb_event.answer(t("expired"), alert=True)
                    return
                try:
                    delta = float(delta_raw)
                except ValueError:
                    await cb_event.answer(t("invalid_format"), alert=True)
                    return
                module_name, key, page, parent_group_key = unpack_module_key_cache(cached)
                await apply_step(cb_event, module_name, key, page, parent_group_key, delta)

            elif data.startswith("config_kernel_page_"):
                try:
                    page = int(data.split("_")[3])
                    await config_kernel_page(cb_event, page)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("config_modules_filter_"):
                try:
                    filter_val = data.split("_")[3]
                    cfg = await kernel.get_module_config("config", None)
                    if isinstance(cfg, dict):
                        cfg["module_filter"] = filter_val
                        await kernel.save_module_config("config", cfg)
                    payload = await _build_modules_page_payload(0, filter_val)
                    await show(cb_event, payload)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("config_modules_page_"):
                try:
                    page = int(data.split("_")[3])
                    cfg = await kernel.get_module_config("config", None)
                    filter_val = "all"
                    if isinstance(cfg, dict):
                        filter_val = cfg.get("module_filter", "all")
                    payload = await _build_modules_page_payload(page, filter_val)
                    await show(cb_event, payload)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("module_select_"):
                try:
                    key_id = data[14:]
                    cached = kernel.cache.get(f"module_select_{key_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    module_name, page = cached
                    if await run_module_custom_config_handler(cb_event, module_name, page):
                        return
                    await show_module_config_view(cb_event, module_name, 0)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("module_cfg_page_"):
                try:
                    if data.startswith("module_cfg_page_nav_"):
                        nav_id = data[20:]
                        cached = kernel.cache.get(f"module_nav_{nav_id}")
                        if not cached:
                            await cb_event.answer(t("expired"), alert=True)
                            return
                        module_name, page = cached
                    elif "__" in data:
                        parts = data.split("__")
                        module_name = parts[0].replace("module_cfg_page_", "")
                        page = int(parts[1])
                    else:
                        parts = data.split("_")
                        page_part = parts[-1]
                        if page_part.isdigit():
                            page = int(page_part)
                            module_name = "_".join(parts[3:-1])
                        else:
                            await cb_event.answer(t("invalid_format"), alert=True)
                            return

                    await show_module_config_view(cb_event, module_name, page)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("module_cfg_view_"):
                try:
                    key_id = data[16:]
                    cached = kernel.cache.get(f"module_cfg_view_{key_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    module_name, key, page, parent_group_key = unpack_module_key_cache(
                        cached
                    )
                    msg_manager.save_event(key_id, cb_event)
                    await show_module_key_view(
                        cb_event, module_name, key, page, parent_group_key
                    )
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_modules_bool_"):
                try:
                    rest = data[17:]
                    parent_group_key = None
                    cached = kernel.cache.get(f"module_bool_{rest}")
                    if cached:
                        module_name, key, page, parent_group_key = unpack_module_key_cache(
                            cached
                        )
                    elif "__" in rest:
                        parts = rest.split("__")
                        if len(parts) >= 3:
                            module_name = parts[0]
                            key = parts[1]
                            page = int(parts[2])
                        else:
                            await cb_event.answer(t("invalid_format"), alert=True)
                            return
                    else:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    await toggle_module_bool_key(
                        cb_event, module_name, key, page, parent_group_key
                    )
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_module_choice_"):
                try:
                    rest = data[len("cfg_module_choice_") :]
                    idx = rest.rfind("-")
                    if idx == -1:
                        await cb_event.answer(t("invalid_format"), alert=True)
                        return
                    choice_id = rest[:idx]
                    choice_idx = int(rest[idx + 1 :])
                    cached = kernel.cache.get(f"module_choice_{choice_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return
                    module_name, key, page, choices = cached[:4]
                    parent_group_key = cached[4] if len(cached) > 4 else None
                    is_multi_choice = bool(cached[5]) if len(cached) > 5 else False
                    if choice_idx >= len(choices):
                        await cb_event.answer(t("invalid_format"), alert=True)
                        return
                    choice_value = choices[choice_idx]
                    kernel.logger.debug(
                        f"Choice selected: {module_name}, {key}={choice_value}, choices={choices}, multi={is_multi_choice}"
                    )
                    module_config = await get_writable_module_config(module_name, key)
                    if is_multi_choice:
                        if isinstance(module_config, dict):
                            current_value = module_config.get(key, [])
                        else:
                            current_value = module_config[key]
                        current_list = (
                            list(current_value)
                            if isinstance(current_value, (list, tuple, set))
                            else []
                        )
                        if choice_value in current_list:
                            new_value = [v for v in current_list if v != choice_value]
                        else:
                            new_value = [*current_list, choice_value]
                    else:
                        new_value = choice_value
                    if isinstance(module_config, dict):
                        module_config[key] = new_value
                    elif hasattr(module_config, "__setitem__"):
                        module_config[key] = new_value
                    await kernel.save_module_config(
                        module_name,
                        (
                            module_config
                            if isinstance(module_config, dict)
                            else module_config.to_dict()
                        ),
                    )
                    display_new_value = (
                        ", ".join(map(str, new_value)) if is_multi_choice else new_value
                    )
                    await cb_event.answer(
                        t("changed_to", value=display_new_value), alert=False
                    )
                    await show_module_key_view(
                        cb_event, module_name, key, page, parent_group_key
                    )
                except Exception as e:
                    kernel.logger.debug(f"Choice error: {e}\n{traceback.format_exc()}")
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_view_"):
                try:
                    key_id = data[9:]
                    result = await show_key_view(cb_event, key_id, reveal=False)
                    if result[0] is None:
                        return
                    text, key, page, config_type, key_id = result

                    msg_manager.save_event(key_id, cb_event)

                    value = kernel.config.get(key)
                    value_type = type(value).__name__ if value is not None else "NoneType"
                    buttons = []

                    if value_type == "bool":
                        toggle_style = "danger" if value else "success"
                        buttons.append(
                            [
                                Button.inline(
                                    t("toggle_false") if value else t("toggle_true"),
                                    data=f"cfg_bool_toggle_{key_id}".encode(),
                                    style=toggle_style,
                                )
                            ]
                        )
                    elif value_type != "dict" and (
                        not is_key_hidden(key) or key not in SENSITIVE_KEYS
                    ):
                        buttons.append(
                            [
                                Button.switch_inline(
                                    text=t("btn_edit"),
                                    query=f"fcfg set {key_id} ",
                                    same_peer=True,
                                    style="primary",
                                )
                            ]
                        )

                    _append_kernel_list_dict_buttons(buttons, key_id, value_type)

                    if key not in SENSITIVE_KEYS:
                        buttons.append(
                            [
                                Button.inline(
                                    t("btn_delete"),
                                    data=f"cfg_delete_{key_id}".encode(),
                                    style="danger",
                                )
                            ]
                        )
                    if is_key_hidden(key) and key not in SENSITIVE_KEYS:
                        buttons.append(
                            [
                                Button.inline(
                                    t("btn_reveal"),
                                    data=f"cfg_reveal_{key_id}".encode(),
                                    style="primary",
                                )
                            ]
                        )

                    buttons.append(
                        [
                            Button.inline(
                                t("btn_back_simple"),
                                data=f"config_kernel_page_{page}".encode(),
                            ),
                            Button.inline("🔄", data=f"cfg_view_{key_id}".encode()),
                        ]
                    )
                    buttons.append(
                        [Button.inline("❌ Close", data=b"cfg_close", style="danger")]
                    )

                    await show(
                        cb_event,
                        Payload(
                            (text, buttons),
                            rich=kernel_key_rich(key, value) if rich_on() else None,
                        ),
                        classic_rich=True,
                    )
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_bool_toggle_"):
                try:
                    key_id = data[16:]
                    cached = kernel.cache.get(f"cfg_view_{key_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    key, page, config_type = cached
                    if key not in kernel.config:
                        await cb_event.answer(t("not_found"), alert=True)
                        return

                    value = kernel.config[key]
                    if not isinstance(value, bool):
                        await cb_event.answer(t("not_boolean"), alert=True)
                        return

                    kernel.config[key] = not value
                    await save_config()

                    result = await show_key_view(cb_event, key_id, reveal=False)
                    if result[0] is None:
                        return
                    text, key, page, config_type, key_id = result

                    new_value = kernel.config[key]
                    toggle_text = t("toggle_false") if new_value else t("toggle_true")
                    toggle_style = "danger" if new_value else "success"
                    buttons = [
                        [
                            Button.inline(
                                toggle_text,
                                data=f"cfg_bool_toggle_{key_id}".encode(),
                                style=toggle_style,
                            )
                        ],
                        [
                            Button.inline(
                                t("btn_delete"),
                                data=f"cfg_delete_{key_id}".encode(),
                                style="danger",
                            )
                        ],
                        [
                            Button.inline(
                                t("btn_back_simple"),
                                data=f"config_kernel_page_{page}".encode(),
                            )
                        ],
                    ]

                    await show(
                        cb_event,
                        Payload(
                            (text, buttons),
                            rich=kernel_key_rich(key, new_value) if rich_on() else None,
                        ),
                    )
                    await cb_event.answer(t("changed_to", value=new_value), alert=False)
                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_delete_"):
                try:
                    key_id = data[11:]
                    cached = kernel.cache.get(f"cfg_view_{key_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    key, page, config_type = cached

                    if key in SENSITIVE_KEYS:
                        await cb_event.answer(t("fcfg_inline_protected"), alert=True)
                        return

                    if key in kernel.config:
                        kernel.config.pop(key)
                        await save_config()
                        await cb_event.answer(t("key_deleted"), alert=True)

                        await config_kernel_page(cb_event, page)
                    else:
                        await cb_event.answer(t("not_found"), alert=True)

                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_reveal_"):
                try:
                    key_id = data[11:]
                    result = await show_key_view(cb_event, key_id, reveal=True)
                    if result[0] is None:
                        return
                    text, key, page, config_type, key_id = result

                    kernel.cache.set(
                        f"cfg_view_{key_id}", (key, page, config_type), ttl=86400
                    )

                    value = kernel.config.get(key)
                    value_type = type(value).__name__ if value is not None else "NoneType"

                    buttons = []
                    if value_type == "bool":
                        toggle_text = t("toggle_false") if value else t("toggle_true")
                        toggle_style = "danger" if value else "success"
                        buttons.append(
                            [
                                Button.inline(
                                    toggle_text, data=f"cfg_bool_toggle_{key_id}".encode()
                                )
                            ]
                        )
                    elif value_type != "dict" and (
                        not is_key_hidden(key) or key not in SENSITIVE_KEYS
                    ):
                        buttons.append(
                            [
                                Button.switch_inline(
                                    t("btn_edit"),
                                    query=f"fcfg set {key_id} ",
                                    style="primary",
                                )
                            ]
                        )

                    if value_type in ("list", "dict"):
                        _append_kernel_list_dict_buttons(buttons, key_id, value_type)

                    buttons.append(
                        [
                            Button.inline(
                                t("btn_delete"),
                                data=f"cfg_delete_{key_id}".encode(),
                                style="danger",
                            )
                        ]
                    )

                    nav_buttons = [
                        Button.inline(
                            t("btn_back_simple"), data=f"config_kernel_page_{page}".encode()
                        ),
                        Button.inline("🔄", data=f"cfg_reveal_{key_id}".encode()),
                    ]
                    buttons.append(nav_buttons)

                    buttons.append(
                        [Button.inline("❌ Close", data=b"cfg_close", style="danger")]
                    )

                    await show(
                        cb_event,
                        Payload(
                            (text, buttons),
                            rich=(
                                kernel_key_rich(key, value, reveal=True)
                                if rich_on()
                                else None
                            ),
                        ),
                    )
                    await cb_event.answer("👁️ Знaчeниe pacкpытo", alert=False)

                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

            elif data.startswith("cfg_module_reveal_"):
                try:
                    key_id = data[18:]
                    cached = kernel.cache.get(f"module_cfg_view_{key_id}")
                    if not cached:
                        await cb_event.answer(t("expired"), alert=True)
                        return

                    module_name, key, page, parent_group_key = unpack_module_key_cache(
                        cached
                    )
                    msg_manager.save_event(key_id, cb_event)
                    module_config = await get_writable_module_config(module_name, key)

                    is_new_format = is_module_config_like(module_config) or (
                        isinstance(module_config, dict)
                        and module_config.get("__mcub_config__")
                    )

                    if is_new_format:
                        if key not in module_config.keys():
                            await cb_event.answer(t("not_found"), alert=True)
                            return
                        value = module_config[key]
                    else:
                        if key not in module_config:
                            await cb_event.answer(t("not_found"), alert=True)
                            return
                        value = module_config[key]

                    if value is None or value == "" or value == [] or value == {}:
                        await cb_event.answer("Key is empty", alert=True)
                        return

                    if isinstance(value, (dict, list)):
                        value_text = json.dumps(value, ensure_ascii=False, indent=2)
                    elif value is None:
                        value_text = "null"
                    else:
                        value_text = str(value)

                    ephemeral_text = (
                        f"<h1>Key <tg-pill style='success'>{html.escape(str(key))}</tg-pill> "
                        f"of <tg-pill style='danger'>{html.escape(str(module_name))}</tg-pill> module</h1>\n"
                        f"<pre><code>{html.escape(value_text)}</code></pre>"
                    )
                    await cb_event.answer("Show in ephemeral")
                    await cb_event.rich_answer_ephemeral(
                        ephemeral_text,
                        buttons=[
                            [Button.copy("Copy", copy_text=value_text)],
                            [
                                Button.inline(
                                    "Close", data=b"cfg_ephemeral_close", style="danger"
                                )
                            ],
                        ],
                    )

                except Exception as e:
                    await cb_event.answer(str(e)[:50], alert=True)

        async def _open_config_callback(event, callback_data: bytes) -> bool:
            success, message = await kernel.inline.form(
                event.chat_id,
                "💤",
                buttons=[[Button.inline(" ", data=callback_data)]],
                ttl=60,
                reply_to=getattr(event.message, "reply_to", None),
            )
            if not success or message is None:
                return False

            try:
                await message.click()
            except DataInvalidError:
                pass
            await event.delete()
            return True

        async def _open_module_config(event, module_name: str, key: str = "") -> bool:
            live_config = get_live_module_config(module_name)
            stored_config = await kernel.get_module_config(module_name, None)
            if live_config is None and not stored_config:
                await event.edit(t("no_config"), parse_mode="html")
                return False

            module_config = (
                await get_writable_module_config(module_name, key or None)
                if key
                else live_config or stored_config
            )

            if key:
                keys = module_config.keys() if hasattr(module_config, "keys") else ()
                if key not in keys:
                    await event.edit(
                        t("not_found_in_module", cross=emoji_provider["❌"]),
                        parse_mode="html",
                    )
                    return False
                key_id = generate_key_id(f"{module_name}__{key}", 0, "module_cfg")
                cache_module_key_view(key_id, module_name, key, 0)
                callback_data = f"module_cfg_view_{key_id}".encode()
            else:
                key_id = generate_key_id(module_name, 0, "module")
                kernel.cache.set(f"module_select_{key_id}", (module_name, 0), ttl=86400)
                callback_data = f"module_select_{key_id}".encode()

            return await _open_config_callback(event, callback_data)

        async def cfg_handler(event):
            await refresh_settings()
            try:
                args = event.raw_text.split()
                command_args = args[1:]

                if not command_args:
                    success, _message = await kernel.inline.query(
                        event.chat_id,
                        "cfg",
                        reply_to=getattr(event.message, "reply_to", None),
                    )
                    if success:
                        await event.delete()
                    return

                if command_args[0] in {"-k", "--kernel"}:
                    if len(command_args) == 1:
                        await _open_config_callback(event, b"config_kernel_page_0")
                        return

                    key = command_args[1].strip()
                    if key not in kernel.config:
                        await event.edit(
                            t("key_not_found", ballot=emoji_provider["🗳"], key=key),
                            parse_mode="html",
                        )
                        return

                    key_id = generate_key_id(key, 0, "kernel")
                    kernel.cache.set(f"cfg_view_{key_id}", (key, 0, "kernel"), ttl=86400)
                    await _open_config_callback(event, f"cfg_view_{key_id}".encode())
                    return

                module_name = command_args[0].strip()
                module_key = command_args[1].strip() if len(command_args) > 1 else ""
                await _open_module_config(event, module_name, module_key)
            except Exception as e:
                await kernel.handle_error(e, message="Config command error", event=event)

        def _set_event_command_text(event, command: str, rest: str = "") -> None:
            prefix = getattr(kernel, "custom_prefix", ".") or "."
            text = f"{prefix}{command}" + (f" {rest}" if rest else "")
            setter = getattr(kernel, "_set_event_text", None)
            if callable(setter):
                setter(event, text)
                return
            for attr in ("raw_text", "text"):
                with contextlib.suppress(Exception):
                    setattr(event, attr, text)

        async def fcfg_handler(event):
            await refresh_settings()
            try:
                command_parts = event.raw_text.split(maxsplit=1)
                rest = command_parts[1].strip() if len(command_parts) > 1 else ""
                if not rest:
                    await event.edit(
                        t("fcfg_usage", gear=emoji_provider["⚙️"]),
                        parse_mode="html",
                    )
                    return

                module_mode = False
                module_name = None
                legacy_actions = {"set", "delete", "del", "add", "list", "dict"}
                raw_args = rest.split()
                
                if raw_args[0].lower() in {"-k", "--kernel"}:
                    concise = rest.split(None, 1)
                    kernel_args = concise[1].strip() if len(concise) > 1 else ""
                    key_value = kernel_args.split(None, 1)
                    if len(key_value) < 2:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return
                    key, value = key_value
                    args = ["fcfg", "set", key, value]
                    _set_event_command_text(event, "fcfg", f"set {key} {value}")
                
                
                elif raw_args[0].lower() in {"-m", "--module", "module"}:
                    concise = rest.split(None, 2)
                    if len(concise) < 3:
                        await event.edit(
                            t("fcfg_module_usage", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return
                    module_mode = True
                    module_name = concise[1]
                    sub_rest = concise[2].strip()
                    sub_args = sub_rest.split()
                
                    
                    if sub_args and sub_args[0].lower() in legacy_actions:
                        args = ["fcfg", *sub_args]
                        _set_event_command_text(
                            event, "fcfg", f"module {module_name} {sub_rest}"
                        )
                    
                    else:
                        key_value = sub_rest.split(None, 1)
                        if len(key_value) < 2:
                            await event.edit(
                                t("not_enough_args", cross=emoji_provider["❌"]),
                                parse_mode="html",
                            )
                            return
                        key, value = key_value
                        args = ["fcfg", "set", key, value]
                        _set_event_command_text(
                            event, "fcfg",
                            f"module {module_name} set {key} {value}",
                        )
                
                elif raw_args[0].lower() in legacy_actions:
                    args = ["fcfg", *raw_args]
                
                else:
                    
                    concise = rest.split(None, 2)
                    if len(concise) < 3:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return
                    module_mode = True
                    module_name, key, value = concise
                    args = ["fcfg", "set", key, value]
                    
                    _set_event_command_text(
                        event, "fcfg",
                        f"module {module_name} set {key} {value}",
                    )

                action = args[1].lower()

                if action == "set":
                    if len(args) < 4:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return

                    key = args[2].strip()
                    _raw = event.text
                    _key_pos = _raw.find(key, _raw.find(args[1]))
                    if _key_pos != -1:
                        _after_key = _raw[_key_pos + len(key) :].lstrip(" \t")
                        value_str = strip_formatting(_after_key.strip())
                    else:
                        value_str = strip_formatting(" ".join(args[3:]).strip())

                    if module_mode:
                        try:
                            module_config = await get_writable_module_config(
                                module_name, key
                            )
                            is_new_format = is_module_config_like(module_config) or (
                                isinstance(module_config, dict)
                                and module_config.get("__mcub_config__")
                            )

                            if is_new_format:
                                if key not in module_config.keys():
                                    await event.edit(
                                        t(
                                            "not_found_in_module",
                                            cross=emoji_provider["❌"],
                                        ),
                                        parse_mode="html",
                                    )
                                    return
                                current_type = type(module_config[key]).__name__

                                value = parse_value(value_str, current_type)

                                try:
                                    module_config[key] = value
                                    await kernel.save_module_config(
                                        module_name,
                                        (
                                            module_config.to_dict()
                                            if hasattr(module_config, "to_dict")
                                            else module_config
                                        ),
                                    )
                                except ValidationError as ve:
                                    await event.edit(
                                        f"{emoji_provider['❌']} Validation error: {html.escape(str(ve))}",
                                        parse_mode="html",
                                    )
                                    return
                            else:
                                current_type = (
                                    type(module_config.get(key)).__name__
                                    if key in module_config
                                    else None
                                )
                                value = parse_value(value_str, current_type)
                                module_config[key] = value
                                await kernel.save_module_config(module_name, module_config)
                                add_module_to_config_cache(module_name)

                            display_value = value
                            if isinstance(value, str):
                                display_value = value.replace("\n", "\\n")
                            await event.edit(
                                t(
                                    "set_module_success",
                                    check=emoji_provider["✅"],
                                    module=module_name,
                                    key=key,
                                    value=html.escape(str(display_value)),
                                ),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )
                    else:
                        if key in SENSITIVE_KEYS:
                            await event.edit(
                                t("protected_key", cross=emoji_provider["❌"]),
                                parse_mode="html",
                            )
                            return
                        try:
                            current_type = (
                                type(kernel.config.get(key)).__name__
                                if key in kernel.config
                                else None
                            )
                            value = parse_value(value_str, current_type)
                            kernel.config[key] = value
                            await save_config()
                            display_value = value
                            if isinstance(value, str):
                                display_value = value.replace("\n", "\\n")
                            await event.edit(
                                t(
                                    "set_success",
                                    check=emoji_provider["✅"],
                                    key=key,
                                    value=html.escape(str(display_value)),
                                ),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )

                elif action == "del":
                    if len(args) < 3:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return

                    key = args[2].strip()

                    if module_mode:
                        module_config = await kernel.get_module_config(module_name, {})
                        if key in module_config:
                            module_config.pop(key)
                            await kernel.save_module_config(module_name, module_config)
                            add_module_to_config_cache(module_name)
                            await event.edit(
                                t(
                                    "delete_module_success",
                                    ballot=emoji_provider["🗳"],
                                    module=module_name,
                                    key=key,
                                ),
                                parse_mode="html",
                            )
                        else:
                            await event.edit(
                                t("not_found_in_module", cross=emoji_provider["❌"]),
                                parse_mode="html",
                            )
                    else:
                        if key in SENSITIVE_KEYS:
                            await event.edit(
                                t("protected_key", cross=emoji_provider["❌"]),
                                parse_mode="html",
                            )
                            return
                        if key in kernel.config:
                            kernel.config.pop(key)
                            if key in kernel.config.get("hidden_keys", []):
                                kernel.config["hidden_keys"].remove(key)
                            await save_config()
                            await event.edit(
                                t("delete_success", ballot=emoji_provider["🗳"], key=key),
                                parse_mode="html",
                            )
                        else:
                            await event.edit(
                                t("not_found", cross=emoji_provider["❌"]),
                                parse_mode="html",
                            )

                elif action == "add":
                    if len(args) < 4:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return

                    key = args[2].strip()
                    _raw = event.text
                    _key_pos = _raw.find(key, _raw.find(args[1]))
                    if _key_pos != -1:
                        _after_key = _raw[_key_pos + len(key) :].lstrip(" \t")
                        value_str = strip_formatting(_after_key.strip())
                    else:
                        value_str = strip_formatting(" ".join(args[3:]).strip())

                    if module_mode:
                        await event.edit(
                            t("not_found_in_module", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return
                    else:
                        if key in kernel.config:
                            await event.edit(
                                t("key_exists", cross=emoji_provider["❌"]),
                                parse_mode="html",
                            )
                            return
                        try:
                            value = parse_value(value_str)
                            kernel.config[key] = value
                            await save_config()
                            await event.edit(
                                t("add_success", check=emoji_provider["✅"], key=key),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )

                elif action == "dict":
                    if len(args) < 5:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return

                    key, subkey = args[2].strip(), args[3].strip()
                    _raw = event.text
                    _subkey_pos = _raw.find(subkey, _raw.find(key))
                    if _subkey_pos != -1:
                        _after_subkey = _raw[_subkey_pos + len(subkey) :].lstrip(" \t")
                        value_str = strip_formatting(_after_subkey.strip())
                    else:
                        value_str = strip_formatting(" ".join(args[4:]).strip())

                    if module_mode:
                        try:
                            module_config = await get_writable_module_config(
                                module_name, key
                            )

                            is_new_format = is_module_config_like(module_config) or (
                                isinstance(module_config, dict)
                                and module_config.get("__mcub_config__")
                            )

                            if is_new_format:
                                if key not in module_config.keys():
                                    await event.edit(
                                        t(
                                            "not_found_in_module",
                                            cross=emoji_provider["❌"],
                                        ),
                                        parse_mode="html",
                                    )
                                    return
                                current_value = module_config[key]
                                if not isinstance(current_value, dict):
                                    await event.edit(
                                        t("not_dict", cross=emoji_provider["❌"]),
                                        parse_mode="html",
                                    )
                                    return
                                new_value = dict(current_value)
                                new_value[subkey] = parse_value(value_str)
                                module_config[key] = new_value
                                await kernel.save_module_config(
                                    module_name,
                                    (
                                        module_config.to_dict()
                                        if hasattr(module_config, "to_dict")
                                        else module_config
                                    ),
                                )
                            else:
                                if key not in module_config:
                                    await event.edit(
                                        t(
                                            "not_found_in_module",
                                            cross=emoji_provider["❌"],
                                        ),
                                        parse_mode="html",
                                    )
                                    return
                                if not isinstance(module_config[key], dict):
                                    await event.edit(
                                        t("not_dict", cross=emoji_provider["❌"]),
                                        parse_mode="html",
                                    )
                                    return
                                module_config[key][subkey] = parse_value(value_str)
                                await kernel.save_module_config(module_name, module_config)
                                add_module_to_config_cache(module_name)

                            await event.edit(
                                t(
                                    "dict_module_success",
                                    check=emoji_provider["✅"],
                                    module=module_name,
                                    key=key,
                                    subkey=subkey,
                                ),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )
                    else:
                        try:
                            if key not in kernel.config:
                                kernel.config[key] = {}
                            if not isinstance(kernel.config[key], dict):
                                await event.edit(
                                    t("not_dict", cross=emoji_provider["❌"]),
                                    parse_mode="html",
                                )
                                return
                            kernel.config[key][subkey] = parse_value(value_str)
                            await save_config()
                            await event.edit(
                                t(
                                    "dict_success",
                                    check=emoji_provider["✅"],
                                    key=key,
                                    subkey=subkey,
                                ),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )

                elif action == "list":
                    if len(args) < 4:
                        await event.edit(
                            t("not_enough_args", cross=emoji_provider["❌"]),
                            parse_mode="html",
                        )
                        return

                    key = args[2].strip()
                    _raw = event.text
                    _key_pos2 = _raw.find(key, _raw.find(args[1]))
                    if _key_pos2 != -1:
                        _after_key2 = _raw[_key_pos2 + len(key) :].lstrip(" \t")
                        value_str = strip_formatting(_after_key2.strip())
                    else:
                        value_str = strip_formatting(" ".join(args[3:]).strip())

                    if module_mode:
                        try:
                            module_config = await get_writable_module_config(
                                module_name, key
                            )

                            is_new_format = is_module_config_like(module_config) or (
                                isinstance(module_config, dict)
                                and module_config.get("__mcub_config__")
                            )

                            if is_new_format:
                                if key not in module_config.keys():
                                    await event.edit(
                                        t(
                                            "not_found_in_module",
                                            cross=emoji_provider["❌"],
                                        ),
                                        parse_mode="html",
                                    )
                                    return
                                current_value = module_config[key]
                                if not isinstance(current_value, list):
                                    await event.edit(
                                        t("not_list", cross=emoji_provider["❌"]),
                                        parse_mode="html",
                                    )
                                    return
                                new_value = list(current_value)
                                new_value.append(parse_value(value_str))
                                module_config[key] = new_value
                                await kernel.save_module_config(
                                    module_name,
                                    (
                                        module_config.to_dict()
                                        if hasattr(module_config, "to_dict")
                                        else module_config
                                    ),
                                )
                            else:
                                if key not in module_config:
                                    await event.edit(
                                        t(
                                            "not_found_in_module",
                                            cross=emoji_provider["❌"],
                                        ),
                                        parse_mode="html",
                                    )
                                    return
                                if not isinstance(module_config[key], list):
                                    await event.edit(
                                        t("not_list", cross=emoji_provider["❌"]),
                                        parse_mode="html",
                                    )
                                    return
                                new_value = list(module_config[key])
                                new_value.append(parse_value(value_str))
                                module_config[key] = new_value
                                await kernel.save_module_config(module_name, module_config)
                                add_module_to_config_cache(module_name)

                            await event.edit(
                                t(
                                    "list_module_success",
                                    check=emoji_provider["✅"],
                                    module=module_name,
                                    key=key,
                                ),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )
                    else:
                        try:
                            if key not in kernel.config:
                                kernel.config[key] = []
                            if not isinstance(kernel.config[key], list):
                                await event.edit(
                                    t("not_list", cross=emoji_provider["❌"]),
                                    parse_mode="html",
                                )
                                return
                            kernel.config[key].append(parse_value(value_str))
                            await save_config()
                            await event.edit(
                                t("list_success", check=emoji_provider["✅"], key=key),
                                parse_mode="html",
                            )
                        except Exception as e:
                            await event.edit(
                                f"{emoji_provider['❌']} {html.escape(str(e))}",
                                parse_mode="html",
                            )

            except Exception as e:
                await kernel.handle_error(e, message="Config command error", event=event)

        self._cfg_handler = cfg_handler
        self._fcfg_handler = fcfg_handler

        for name, handler in (
            ("cfg", config_menu_handler),
            ("config_kernel", config_kernel_handler),
            ("config_modules", config_modules_handler),
            ("fcfg", fcfg_inline_handler),
        ):
            kernel.register_inline_handler(name, handler)

        for prefix in (
            "config_menu",
            "config_kernel_page_",
            "config_modules_page_",
            "config_modules_filter_",
            "module_select_",
            "module_cfg_page_",
            "module_cfg_view_",
            "cfg_modules_bool_",
            "cfg_view_",
            "cfg_bool_toggle_",
            "cfg_delete_",
            "cfg_reveal_",
            "cfg_module_reveal_",
            "cfg_ephemeral_close",
            "cfg_module_choice_",
            "cfg_module_reset_",
            "cfg_close",
            "config_settings",
            "cfg_set_",
            "cfg_search",
            "cfg_step_",
        ):
            kernel.register_callback_handler(prefix, config_callback_handler)

        bot_client = getattr(kernel, "bot_client", None)
        if bot_client is not None:
            bot_client._mcub_config_chosen_result_handler = chosen_result_handler
            if not getattr(bot_client, "_mcub_config_raw_handler_registered", False):
                bot_client._mcub_config_raw_handler_registered = True
                inline_send_event = getattr(events, "InlineSend", None)
                event_filter = (
                    inline_send_event()
                    if inline_send_event is not None
                    else events.Raw(types.UpdateBotInlineSend)
                )

                @bot_client.on(event_filter)
                async def handle_chosen_result(event):
                    handler = getattr(
                        bot_client, "_mcub_config_chosen_result_handler", None
                    )
                    if handler is not None:
                        await handler(event)

                bot_client._mcub_config_raw_handler = handle_chosen_result
                self._bot_inline_handler = handle_chosen_result