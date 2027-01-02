# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

# author: @Hairpin00
# version: 1.2.0
# description: Module loader
import asyncio
import contextlib
import html
import logging
import os
import random
import re
import shutil
import sys
import traceback
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import aiohttp
from telethon import Button, events
from telethon.errors.rpcerrorlist import MessageNotModifiedError
from telethon.types import InputMediaWebPage

from mcub_utils.utils.strings import Strings
from mcub_utils.utils.tg_emoji import account_has_premium, tg_emoji_to_link

import mcub_utils.utils as utils
from core.lib.loader.module_base import ModuleBase, command
from core.lib.loader.module_config import (
    Boolean,
    ConfigValue,
    ModuleConfig,
)
from core.lib.loader.repository import validate_remote_url
from core.lib.mixin.module_utils import has_scop_flag
from core.lib.utils.exceptions import CommandConflictError

try:
    from core.lib.loader.hikka_compat import (
        is_hikka_module,
        load_hikka_module,
        unload_hikka_module,
    )

    HIKKA_COMPAT = True
except ImportError:
    HIKKA_COMPAT = False

    def is_hikka_module(code):
        from core.lib.loader.hikka_compat.fake_package import (
            is_hikka_module as _is_hikka,
        )

        return _is_hikka(code)

    async def load_hikka_module(kernel, path, name):
        return False, "hikka_compat not found"

    async def unload_hikka_module(kernel, name):
        return False


logger = logging.getLogger("mcub.loader")

async def safe_edit(msg, *args, **kwargs):
    """Edit message, ignoring MessageNotModifiedError."""
    try:
        return await msg.edit(*args, **kwargs)
    except MessageNotModifiedError:
        return msg
    except Exception as e:
        if "Content of the message was not modified" in str(e):
            return msg
        raise


_core_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _core_dir in sys.path:
    sys.path.remove(_core_dir)
sys.path.insert(0, _core_dir)

CUSTOM_EMOJI = {
    "loading": '<tg-emoji emoji-id="5893368370530621889">🔜</tg-emoji>',
    "dependencies": '<tg-emoji emoji-id="5328311576736833844">🟠</tg-emoji>',
    "confused": '<tg-emoji emoji-id="5249119354825487565">🫨</tg-emoji>',
    "error": '<tg-emoji emoji-id="5370843963559254781">😖</tg-emoji>',
    "file": '<tg-emoji emoji-id="5269353173390225894">💾</tg-emoji>',
    "process": '<tg-emoji emoji-id="5426958067763804056">⏳</tg-emoji>',
    "blocked": '<tg-emoji emoji-id="5431895003821513760">🚫</tg-emoji>',
    "warning": '<tg-emoji emoji-id="5409235172979672859">⚠️</tg-emoji>',
    "stone": '<tg-emoji emoji-id="4904687665158292410">🗿</tg-emoji>',
    "idea": '<tg-emoji emoji-id="5411134407517964108">💡</tg-emoji>',
    "success": '<tg-emoji emoji-id="5118861066981344121">✅</tg-emoji>',
    "test": '<tg-emoji emoji-id="5134183530313548836">🧪</tg-emoji>',
    "crystal": '<tg-emoji emoji-id="5368585403467048206">🪬</tg-emoji>',
    "sparkle": '<tg-emoji emoji-id="5426900601101374618">🪩</tg-emoji>',
    "folder": '<tg-emoji emoji-id="5217444336089714383">📂</tg-emoji>',
    "upload": '<tg-emoji emoji-id="5253526631221307799">📤</tg-emoji>',
    "shield": '<tg-emoji emoji-id="5253671358734281000">🛡</tg-emoji>',
    "angel": '<tg-emoji emoji-id="5404521025465518254">😇</tg-emoji>',
    "nerd": '<tg-emoji emoji-id="5465154440287757794">🤓</tg-emoji>',
    "cloud": '<tg-emoji emoji-id="5370947515220761242">🌩</tg-emoji>',
    "reload": '<tg-emoji emoji-id="5893368370530621889">🔜</tg-emoji>',
    "convert": '<tg-emoji emoji-id="5332600281970517875">🔄</tg-emoji>',
    "download": '<tg-emoji emoji-id="5469785308386041323">⬇️</tg-emoji>',
    "no_cmd": '<tg-emoji emoji-id="5429428837895141860">🫨</tg-emoji>',
    "author": '<tg-emoji emoji-id="5332630862137685609">💖</tg-emoji>',
    "lib": '<tg-emoji emoji-id="5359785904535774578">💼</tg-emoji>',
    "wait": '<tg-emoji emoji-id="5326015457155620929">🧳</tg-emoji>',
    "link": '<tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji>',
    "bot": '<tg-emoji emoji-id="5372981976804366741">🤖</tg-emoji>',
}

RANDOM_EMOJIS = [
    "ಠ_ಠ",
    "( ཀ ʖ̯ ཀ)",
    "(◕‿◕✿)",
    "(つ･･)つ",
    "༼つ◕_◕༽つ",
    "(•_•)",
    "☜(ﾟヮﾟ☜)",
    "(☞ﾟヮﾟ)☞",
    "ʕ•ᴥ•ʔ",
    "(づ￣ ³￣)づ",
]


RICH_LABELS = {
    "ru": ("Команды", "Подробнее", "Исходник", "готово", "ошибка", "запрещено",
           "внимание", "ошибка установки", "Лог установки"),
    "rofl": ("Чё умеет", "Ещё приколы", "Откуда стырено", "кайф", "всё сломалось",
             "нельзя", "осторожно", "не встало", "Простыня лога"),
    "uk": ("Команди", "Детальніше", "Джерело", "готово", "помилка", "заборонено",
           "увага", "помилка встановлення", "Лог встановлення"),
    "en": ("Commands", "Details", "Source", "done", "error", "blocked",
           "warning", "install failed", "Install log"),
    "linux": ("Binaries", "Verbose", "Upstream", "ok", "failed", "denied",
              "warn", "dpkg: error", "apt.log"),
}
RICH_NAMES = ("commands", "details", "source", "done", "error", "blocked",
              "warning", "install_failed", "install_log")

_TG_EMOJI_RE = re.compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.S)


def _rich_plain_emoji(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text)


def _rich_br(text: Any) -> str:
    return html.escape(str(text)).replace("\r", "").replace("\n", "<br>")


def _rich_badge(text: Any, style: str | None = None) -> str:
    attr = f' style="{style}"' if style in ("primary", "success", "danger", "link") else ""
    return f"<tg-badge{attr}>{html.escape(str(text))}</tg-badge>"


def _rich_copy_pill(label: Any, value: Any, style: str = "primary") -> str:
    raw = str(value)
    if not raw or len(raw) > 256:
        return ""
    attr = f' style="{style}"' if style in ("primary", "success", "danger", "link") else ""
    return (
        f'<tg-button type="copy_text"{attr} text="{html.escape(raw, quote=True)}">'
        f"{html.escape(str(label))}</tg-button>"
    )


def _rich_url_pill(label: Any, url: str, style: str = "primary") -> str:
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return ""
    attr = f' style="{style}"' if style in ("primary", "success", "danger", "link") else ""
    return (
        f'<tg-button type="url"{attr} url="{html.escape(url, quote=True)}">'
        f"{html.escape(str(label))}</tg-button>"
    )


def _rich_head(icon: str, *crumbs: tuple[Any, str | None]) -> str:
    parts = [icon] if icon else []
    rendered = [_rich_badge(text, style) for text, style in crumbs if str(text)]
    if rendered:
        parts.append(" › ".join(rendered[:2]) + (
            (" " + " ".join(rendered[2:])) if len(rendered) > 2 else ""
        ))
    return f"<blockquote>{' '.join(parts)}</blockquote>"


def _rich_table(
    rows: list[list[str]],
    header: list[str] | None = None,
    aligns: list[str | None] | None = None,
) -> str:
    aligns = aligns or []

    def _cell(tag: str, idx: int, content: str) -> str:
        align = aligns[idx] if idx < len(aligns) else None
        attr = f' align="{align}"' if align in ("left", "center", "right") else ""
        return f"<{tag}{attr}>{content}</{tag}>"

    out = ["<table bordered striped compact>"]
    if header:
        out.append("<tr>" + "".join(_cell("th", i, c) for i, c in enumerate(header)) + "</tr>")
    for row in rows:
        out.append("<tr>" + "".join(_cell("td", i, c) for i, c in enumerate(row)) + "</tr>")
    out.append("</table>")
    return "".join(out)


class _Screen(tuple):
    """Inline screen: unpacks as (classic_text, buttons) and carries .rich HTML."""

    rich: str | None = None

    def __new__(cls, text: str, buttons: list, rich: str | None = None):
        obj = super().__new__(cls, (text, buttons))
        obj.rich = rich
        return obj


LOCAL_UI = {
    "ru": {
        "main_title": "Менеджер модулей",
        "main_body": "Репозиториев: <b>{repos}</b> · Установлено: <b>{installed}</b>\nВыбери раздел или сразу установи модуль:",
        "main_hint": "Выбери раздел. В каталоге ✓ отмечены уже установленные модули.",
        "btn_catalog": "Каталог",
        "btn_installed": "Установленные",
        "btn_repos": "Репозитории",
        "btn_close": "Закрыть",
        "btn_search_all": "Поиск",
        "btn_install_by": "Установить по имени / ссылке",
        "btn_search_repo": "Поиск в репо",
        "btn_search_everywhere": "Поиск везде",
        "btn_search_inst": "Поиск",
        "btn_menu": "‹ Меню",
        "btn_to_list": "‹ К списку",
        "btn_install": "Установить",
        "btn_update": "Обновить",
        "btn_man": "📖 Описание",
        "btn_manage": "⚙️ Управление",
        "btn_send": "Файлом",
        "btn_reload": "Перезагрузить",
        "btn_reload_all": "Перезагрузить все",
        "btn_unload": "Выгрузить",
        "btn_unload_wipe": "Выгрузить + данные",
        "btn_confirm_unload": "Да, выгрузить",
        "btn_confirm_wipe": "Да, удалить всё",
        "btn_confirm_reload_all": "Да, перезагрузить все",
        "btn_cancel": "‹ Отмена",
        "btn_refresh": "Обновить кэш",
        "btn_add_repo": "+ Добавить репо",
        "btn_del_repo": "Удалить #{num}",
        "filter_all": "Все",
        "filter_new": "Новые",
        "filter_inst": "Установленные",
        "install_title": "Установка модуля",
        "install_body": "Нажми кнопку и отправь имя модуля или ссылку на него.",
        "repo_head": "{folder} <b>{name}</b>\n<i>{total} мод. · стр. {page}/{pages}</i>",
        "repo_hint": "Нажми на модуль, чтобы открыть карточку. ✓ — уже установлен.",
        "empty": "Здесь пока пусто.",
        "empty_filter": "По этому фильтру модулей нет.",
        "search_head": "<b>{query}</b>\n<i>найдено {total} · стр. {page}/{pages}</i>",
        "search_empty": "Ничего не нашлось. Попробуй другое слово.",
        "expired": "Сессия устарела — открой каталог заново.",
        "no_access": "Это меню не для тебя.",
        "not_found": "Модуль не найден в репозитории.",
        "card_author": "Автор",
        "card_version": "Версия",
        "card_size": "Размер",
        "card_repo": "Репозиторий",
        "card_type": "Тип",
        "card_deps": "Зависимости",
        "card_commands": "Команды",
        "card_source": "Источник",
        "card_config": "Конфиг",
        "card_installed": "установлен",
        "card_local": "локальный",
        "card_yes": "есть",
        "card_no": "нет",
        "card_no_desc": "Описание не указано.",
        "toast_install": "Запускаю установку…",
        "toast_send": "Готовлю файл…",
        "toast_reloaded": "Перезагружен: {name}",
        "toast_unloaded": "Выгружен: {name}",
        "toast_refreshed": "Кэш репозиториев обновлён",
        "toast_saved": "Настройка обновлена",
        "error": "Ошибка каталога: {error}",
        "list_title": "Репозитории",
        "list_errors": "Не удалось загрузить",
        "list_failed": "Не удалось загрузить ни один репозиторий.",
        "inst_title": "Установленные",
        "inst_hint": "Нажми на модуль для перезагрузки, обновления или выгрузки.",
        "inst_empty": "Пользовательские модули ещё не установлены.",
        "repos_title": "Репозитории",
        "repos_hint": "Нажми на репозиторий, чтобы открыть его модули.",
        "repos_default": "основной",
        "repos_custom": "добавленный",
        "repos_col_name": "Репозиторий",
        "repos_col_mods": "Мод.",
        "repos_col_kind": "Тип",
        "stat_installed": "Установлено",
        "stat_repos": "Репозиториев",
        "stat_mode": "Интерфейс",
        "stat_hikka": "Hikka-совм.",
        "on": "вкл",
        "off": "выкл",
        "closed": "Меню закрыто.",
        "file_sent_ok": "Файл <code>{name}.py</code> прикреплён.",
        "file_cmd_hint": "Не удалось встроить файл в карточку — скопируй команду ниже:",
        "confirm_unload_q": "Выгрузить модуль <b>{name}</b>?",
        "confirm_wipe_q": "Выгрузить <b>{name}</b> и удалить все его данные/конфиг?",
        "confirm_reload_all_q": "Перезагрузить все установленные модули ({count})?",
        "um_done": "Выгружено",
        "um_failed": "Не удалось",
        "um_wiped": "Данные модулей удалены",
        "reload_title": "Перезагрузка",
        "reload_done": "Перезагружено",
        "reload_failed": "С ошибкой",
        "updated_badge": "обновлён",
        "repo_choice_hint": "Модуль найден в нескольких репозиториях — выбери нужный:",
        "back_catalog": "‹ В каталог",
        "iload_pick_title": "Выбор модуля",
        "iload_pick_hint": "В сообщении найдено несколько файлов — выбери, какой установить:",
        "iload_pick_cancelled": "Установка отменена.",
        "iload_pick_fallback": "Найдено несколько файлов. Ответь на сообщение командой <code>{prefix}iload N</code>:",
        "iload_bad_index": "Неверный номер файла (доступно: 1–{count}).",
        "iload_col_file": "Файл",
        "iload_col_size": "Размер",
    },
    "uk": {
        "main_title": "Менеджер модулів",
        "main_body": "Репозиторіїв: <b>{repos}</b> · Встановлено: <b>{installed}</b>\nОбери розділ або одразу встанови модуль:",
        "main_hint": "Обери розділ. У каталозі ✓ позначені вже встановлені модулі.",
        "btn_catalog": "Каталог",
        "btn_installed": "Встановлені",
        "btn_repos": "Репозиторії",
        "btn_close": "Закрити",
        "btn_search_all": "Пошук",
        "btn_install_by": "Встановити за іменем / посиланням",
        "btn_search_repo": "Пошук у репо",
        "btn_search_everywhere": "Пошук скрізь",
        "btn_search_inst": "Пошук",
        "btn_menu": "‹ Меню",
        "btn_to_list": "‹ До списку",
        "btn_install": "Встановити",
        "btn_update": "Оновити",
        "btn_man": "📖 Опис",
        "btn_manage": "⚙️ Керування",
        "btn_send": "Файлом",
        "btn_reload": "Перезавантажити",
        "btn_reload_all": "Перезавантажити всі",
        "btn_unload": "Вивантажити",
        "btn_unload_wipe": "Вивантажити + дані",
        "btn_confirm_unload": "Так, вивантажити",
        "btn_confirm_wipe": "Так, видалити все",
        "btn_confirm_reload_all": "Так, перезавантажити всі",
        "btn_cancel": "‹ Скасувати",
        "btn_refresh": "Оновити кеш",
        "btn_add_repo": "+ Додати репо",
        "btn_del_repo": "Видалити #{num}",
        "filter_all": "Усі",
        "filter_new": "Нові",
        "filter_inst": "Встановлені",
        "install_title": "Встановлення модуля",
        "install_body": "Натисни кнопку й надішли ім'я модуля або посилання.",
        "repo_head": "{folder} <b>{name}</b>\n<i>{total} мод. · стор. {page}/{pages}</i>",
        "repo_hint": "Натисни на модуль, щоб відкрити картку. ✓ — уже встановлено.",
        "empty": "Тут поки порожньо.",
        "empty_filter": "За цим фільтром модулів немає.",
        "search_head": "<b>{query}</b>\n<i>знайдено {total} · стор. {page}/{pages}</i>",
        "search_empty": "Нічого не знайшлось. Спробуй інше слово.",
        "expired": "Сесія застаріла — відкрий каталог знову.",
        "no_access": "Це меню не для тебе.",
        "not_found": "Модуль не знайдено в репозиторії.",
        "card_author": "Автор",
        "card_version": "Версія",
        "card_size": "Розмір",
        "card_repo": "Репозиторій",
        "card_type": "Тип",
        "card_deps": "Залежності",
        "card_commands": "Команди",
        "card_source": "Джерело",
        "card_config": "Конфіг",
        "card_installed": "встановлено",
        "card_local": "локальний",
        "card_yes": "є",
        "card_no": "немає",
        "card_no_desc": "Опис не вказано.",
        "toast_install": "Запускаю встановлення…",
        "toast_send": "Готую файл…",
        "toast_reloaded": "Перезавантажено: {name}",
        "toast_unloaded": "Вивантажено: {name}",
        "toast_refreshed": "Кеш репозиторіїв оновлено",
        "toast_saved": "Налаштування оновлено",
        "error": "Помилка каталогу: {error}",
        "list_title": "Репозиторії",
        "list_errors": "Не вдалося завантажити",
        "list_failed": "Не вдалося завантажити жоден репозиторій.",
        "inst_title": "Встановлені",
        "inst_hint": "Натисни на модуль для перезавантаження, оновлення або вивантаження.",
        "inst_empty": "Користувацькі модулі ще не встановлені.",
        "repos_title": "Репозиторії",
        "repos_hint": "Натисни на репозиторій, щоб відкрити його модулі.",
        "repos_default": "основний",
        "repos_custom": "доданий",
        "repos_col_name": "Репозиторій",
        "repos_col_mods": "Мод.",
        "repos_col_kind": "Тип",
        "stat_installed": "Встановлено",
        "stat_repos": "Репозиторіїв",
        "stat_mode": "Інтерфейс",
        "stat_hikka": "Hikka-сумісн.",
        "on": "увімк",
        "off": "вимк",
        "closed": "Меню закрито.",
        "file_sent_ok": "Файл <code>{name}.py</code> прикріплено.",
        "file_cmd_hint": "Не вдалося вбудувати файл у картку — скопіюй команду нижче:",
        "confirm_unload_q": "Вивантажити модуль <b>{name}</b>?",
        "confirm_wipe_q": "Вивантажити <b>{name}</b> і видалити всі його дані/конфіг?",
        "confirm_reload_all_q": "Перезавантажити всі встановлені модулі ({count})?",
        "um_done": "Вивантажено",
        "um_failed": "Не вдалося",
        "um_wiped": "Дані модулів видалено",
        "reload_title": "Перезавантаження",
        "reload_done": "Перезавантажено",
        "reload_failed": "З помилкою",
        "updated_badge": "оновлено",
        "repo_choice_hint": "Модуль знайдено у кількох репозиторіях — обери потрібний:",
        "back_catalog": "‹ До каталогу",
        "iload_pick_title": "Вибір модуля",
        "iload_pick_hint": "У повідомленні знайдено кілька файлів — обери, який встановити:",
        "iload_pick_cancelled": "Встановлення скасовано.",
        "iload_pick_fallback": "Знайдено кілька файлів. Відповіси на повідомлення командою <code>{prefix}iload N</code>:",
        "iload_bad_index": "Невірний номер файлу (доступно: 1–{count}).",
        "iload_col_file": "Файл",
        "iload_col_size": "Розмір",
    },
    "en": {
        "main_title": "Module Manager",
        "main_body": "Repositories: <b>{repos}</b> · Installed: <b>{installed}</b>\nPick a section or install a module right away:",
        "main_hint": "Pick a section. ✓ marks already installed modules in the catalog.",
        "btn_catalog": "Catalog",
        "btn_installed": "Installed",
        "btn_repos": "Repositories",
        "btn_close": "Close",
        "btn_search_all": "Search",
        "btn_install_by": "Install by name / link",
        "btn_search_repo": "Search repo",
        "btn_search_everywhere": "Search all",
        "btn_search_inst": "Search",
        "btn_menu": "‹ Menu",
        "btn_to_list": "‹ Back to list",
        "btn_install": "Install",
        "btn_update": "Update",
        "btn_man": "📖 Info",
        "btn_manage": "⚙️ Manage",
        "btn_send": "As file",
        "btn_reload": "Reload",
        "btn_reload_all": "Reload all",
        "btn_unload": "Unload",
        "btn_unload_wipe": "Unload + wipe data",
        "btn_confirm_unload": "Yes, unload",
        "btn_confirm_wipe": "Yes, wipe all",
        "btn_confirm_reload_all": "Yes, reload all",
        "btn_cancel": "‹ Cancel",
        "btn_refresh": "Refresh cache",
        "btn_add_repo": "+ Add repo",
        "btn_del_repo": "Remove #{num}",
        "filter_all": "All",
        "filter_new": "New",
        "filter_inst": "Installed",
        "install_title": "Install a module",
        "install_body": "Tap the button and send a module name or a link.",
        "repo_head": "{folder} <b>{name}</b>\n<i>{total} modules · page {page}/{pages}</i>",
        "repo_hint": "Tap a module to open its card. ✓ marks installed.",
        "empty": "Nothing here yet.",
        "empty_filter": "No modules match this filter.",
        "search_head": "<b>{query}</b>\n<i>found {total} · page {page}/{pages}</i>",
        "search_empty": "Nothing found. Try another word.",
        "expired": "Session expired — open the catalog again.",
        "no_access": "This menu is not for you.",
        "not_found": "Module not found in the repository.",
        "card_author": "Author",
        "card_version": "Version",
        "card_size": "Size",
        "card_repo": "Repository",
        "card_type": "Type",
        "card_deps": "Dependencies",
        "card_commands": "Commands",
        "card_source": "Source",
        "card_config": "Config",
        "card_installed": "installed",
        "card_local": "local",
        "card_yes": "yes",
        "card_no": "no",
        "card_no_desc": "No description.",
        "toast_install": "Starting install…",
        "toast_send": "Preparing file…",
        "toast_reloaded": "Reloaded: {name}",
        "toast_unloaded": "Unloaded: {name}",
        "toast_refreshed": "Repository cache refreshed",
        "toast_saved": "Setting updated",
        "error": "Catalog error: {error}",
        "list_title": "Repositories",
        "list_errors": "Failed to load",
        "list_failed": "Could not load any repository.",
        "inst_title": "Installed",
        "inst_hint": "Tap a module to reload, update, export or unload it.",
        "inst_empty": "No user modules installed yet.",
        "repos_title": "Repositories",
        "repos_hint": "Tap a repository to browse its modules.",
        "repos_default": "default",
        "repos_custom": "custom",
        "repos_col_name": "Repository",
        "repos_col_mods": "Mods",
        "repos_col_kind": "Type",
        "stat_installed": "Installed",
        "stat_repos": "Repositories",
        "stat_mode": "UI mode",
        "stat_hikka": "Hikka compat",
        "on": "on",
        "off": "off",
        "closed": "Menu closed.",
        "file_sent_ok": "File <code>{name}.py</code> attached.",
        "file_cmd_hint": "Could not embed file into card — copy the command below:",
        "confirm_unload_q": "Unload module <b>{name}</b>?",
        "confirm_wipe_q": "Unload <b>{name}</b> and wipe all its data/config?",
        "confirm_reload_all_q": "Reload all installed modules ({count})?",
        "um_done": "Unloaded",
        "um_failed": "Failed",
        "um_wiped": "Module data wiped",
        "reload_title": "Reload",
        "reload_done": "Reloaded",
        "reload_failed": "Failed",
        "updated_badge": "updated",
        "repo_choice_hint": "Module found in multiple repositories — choose one:",
        "back_catalog": "‹ Catalog",
        "iload_pick_title": "Select module",
        "iload_pick_hint": "Multiple module files found in the message — choose one to install:",
        "iload_pick_cancelled": "Installation cancelled.",
        "iload_pick_fallback": "Multiple files found. Reply to the message with <code>{prefix}iload N</code>:",
        "iload_bad_index": "Invalid file number (available: 1–{count}).",
        "iload_col_file": "File",
        "iload_col_size": "Size",
    },
}


class Loader(ModuleBase):
    name = "loader"
    version = "1.2.0"
    author = "@Hairpin00"
    description: dict[str, str] = {
        "ru": "Зaгpyзчик мoдyлeй",
        "uk": "Завантажувач модулів",
        "en": "Module loader",
    }

    config = ModuleConfig(
        ConfigValue(
            "loader_protect_system",
            True,
            description="Protect system modules from being overwritten",
            validator=Boolean(),
        ),
        ConfigValue(
            "loader_show_banners",
            True,
            description="Show module banners in loaded modules list",
            validator=Boolean(),
        ),
        ConfigValue(
            "loader_allow_hikka_modules",
            True,
            description="Allow loading Hikka/Heroku compatible modules",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_mode",
            True,
            description="Show install results as Rich HTML cards",
            validator=Boolean(),
        ),
    )

    strings: dict | Strings = {"name": "loader"}

    async def on_load(self) -> None:
        await super().on_load()

        defaults = {
            "loader_protect_system": True,
            "loader_show_banners": True,
            "loader_allow_hikka_modules": True,
            "rich_mode": True,
        }
        config_dict = await self.kernel.get_module_config(self.name, defaults)
        self.config.from_dict(config_dict)
        self.kernel.store_module_config_schema(self.name, self.config)
        clean = {k: v for k, v in self.config.to_dict().items() if v is not None}
        if clean:
            await self.kernel.save_module_config(self.name, clean)

        self._register_catalog_handlers()

    async def on_unload(self) -> None:
        pass

    def _register_catalog_handlers(self) -> None:
        self.kernel.register_inline_handler("catalog", self._catalog_inline_handler)

        inline_owners = getattr(self.kernel, "inline_handlers_owners", None)
        if isinstance(inline_owners, dict):
            inline_owners["catalog"] = self.name

        self.kernel.register_callback_handler(
            "catalog_", self._catalog_callback_handler
        )

    def get_config(self):
        live = getattr(self.kernel, "_live_module_configs", {}).get(self.name)
        return live if live else self.config

    def _allow_hikka_modules(self) -> bool:
        cfg = self.get_config()
        if cfg is None:
            return True
        return cfg.get("loader_allow_hikka_modules", True)

    def _module_description(self, metadata: dict | None) -> str:
        if not metadata:
            return ""
        current_lang = self.kernel.config.get("language", "en")
        fallback = metadata.get("description") or ""
        return self.kernel._loader.pick_localized_text(
            metadata.get("description_i18n"),
            current_lang,
            fallback,
        )

    def _build_module_type_text(
        self,
        module_name: str,
        module_obj: Any | None = None,
        *,
        hikka_compat: bool = False,
        hikka_library: bool = False,
    ) -> str:
        man_module = self.lookup_module("man")
        if man_module is None or not hasattr(man_module, "_build_module_type_text"):
            return ""
        typ = "library" if hikka_library else "user"
        return man_module._build_module_type_text(
            module_name,
            typ,
            module_obj,
            hikka_compat=hikka_compat,
            hikka_library=hikka_library,
        )

    def _build_module_config_text(
        self, module_name: str, module_obj: Any | None = None
    ) -> str:
        man_module = self.lookup_module("man")
        if man_module is None or not hasattr(man_module, "_build_module_config_text"):
            return ""
        return man_module._build_module_config_text(module_name, module_obj)

    @staticmethod
    def _restore_backup_and_cleanup(
        backup_content: str | None,
        backup_path: str | None,
        new_file_path: str,
        add_log_fn: Callable,
    ) -> None:
        if os.path.exists(new_file_path):
            os.remove(new_file_path)
        if backup_content and backup_path:
            try:
                with open(backup_path, "w", encoding="utf-8") as f:
                    f.write(backup_content)
                add_log_fn(f"=> Backup restored: {backup_path}")
                logger.info(f"[loader] Backup restored to {backup_path}")
            except Exception as e:
                logger.error(f"[loader] Failed to restore backup: {e}")
                add_log_fn(f"=X Failed to restore backup: {e}")

    def _move_module_to_install_path(
        self,
        file_path: str,
        module_name: str,
        add_log_fn: Callable | None = None,
    ) -> str:
        target_path = self.kernel._loader.get_user_module_install_path(module_name)
        if file_path != target_path and os.path.exists(file_path):
            os.replace(file_path, target_path)
            if add_log_fn is not None:
                add_log_fn(
                    f"[iload] moved file: {os.path.basename(file_path)!r}"
                    f" → {os.path.basename(target_path)!r}"
                )
        return target_path

    async def _restore_module_after_failed_update(
        self,
        module_name: str,
        is_system_target: bool,
        backup_path: str | None,
        add_log_fn: Callable,
    ) -> None:
        """Reload module from restored backup so commands are not lost."""
        if not backup_path or not os.path.exists(backup_path):
            return
        if is_system_target:
            add_log_fn("=X System module backup reload is blocked by loader policy")
            return
        try:
            res = await self.kernel.load_module_from_file(
                backup_path,
                module_name,
                False,
                is_reload=True,
            )
            if res and res[0]:
                add_log_fn(f"=> Backup module reloaded: {module_name}")
            else:
                reason = (
                    res[1] if isinstance(res, tuple) and len(res) > 1 else "unknown"
                )
                add_log_fn(f"=X Backup reload failed: {reason}")
        except Exception as e:
            add_log_fn(f"=X Backup reload exception: {e}")

    @staticmethod
    async def _edit_with_emoji(
        message,
        text: str,
        parse_mode: str = "html",
        **kwargs,
    ) -> bool:
        try:
            await message.edit(text, parse_mode=parse_mode, **kwargs)
            return True
        except Exception:
            return False

    _META_DEFAULTS: dict[str, set] = {
        "version": {"?.?.?", "?", "0.0.0", ""},
        "author": {"unknown", ""},
        "description": {"No description", ""},
    }

    @staticmethod
    def _parse_comment_metadata(code: str) -> dict:
        result: dict = {}
        for key in ("name", "version", "author", "description"):
            m = re.search(
                rf"^#\s*{key}\s*:\s*(.+)$",
                code,
                re.MULTILINE | re.IGNORECASE,
            )
            if m:
                result[key] = m.group(1).strip()
        return result

    def _enrich_metadata(self, metadata: dict, code: str) -> dict:
        if not code:
            return metadata

        parsed = self._parse_comment_metadata(code)
        for field, defaults in self._META_DEFAULTS.items():
            current = metadata.get(field)
            if current in defaults and field in parsed:
                metadata[field] = parsed[field]

        if not metadata.get("description_i18n") and metadata.get("description"):
            metadata["description_i18n"] = {
                "ru": metadata["description"],
                "en": metadata["description"],
                "uk": metadata["description"],
            }

        return metadata

    @staticmethod
    def _parse_name_from_comments(code: str) -> str | None:
        m = re.search(r"^#\s*name\s*:\s*(\S+)", code, re.MULTILINE)
        return m.group(1).strip() if m else None

    def _make_install_log(self) -> tuple[list[str], Callable[[str], None]]:
        entries: list[str] = []

        def add_log(message: str) -> None:
            entry = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
            entries.append(entry)
            self.kernel.logger.debug(entry)

        return entries, add_log

    def _get_source_link(self, module_name: str) -> str:
        source = self.kernel._module_sources.get(module_name)
        if source:
            if isinstance(source, str):
                return f'<blockquote><tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji> Source link {source}</blockquote>'
            url = source.get("url")
            if url:
                return f'<blockquote><tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji> Source link {url}</blockquote>'
        return ""

    @staticmethod
    def _full_module_source_url(
        source_url: str | None,
        source_repo: str | None,
        module_name: str,
    ) -> str | None:
        if source_url:
            return source_url.strip()
        if source_repo:
            return f"{source_repo.rstrip('/')}/{module_name}.py"
        return None

    def _store_module_source(self, module_name: str, source_url: str | None) -> None:
        if source_url:
            self.kernel._module_sources[module_name] = {"url": source_url}

    async def _get_inline_bot_username(self) -> str | None:
        username = self.kernel.config.get("inline_bot_username")
        if username:
            return username.lstrip("@")
        if self.kernel.is_bot_available():
            try:
                bot_info = await self.kernel.bot_client.get_me()
                return bot_info.username
            except Exception as e:
                self.log.error(f"Error getting inline bot username: {e}")
        return None

    async def _open_inline_result(self, event, query: str) -> bool:
        bot_username = await self._get_inline_bot_username()
        if not bot_username:
            return False
        results = await self.client.inline_query(bot_username, query)
        if not results:
            return False
        await results[0].click(event.chat_id, reply_to=event.reply_to_msg_id)
        await event.delete()
        return True

    def _ui(self, key: str, **kw) -> str:
        lang = str(self.kernel.config.get("language", "ru"))
        table = LOCAL_UI.get(lang) or LOCAL_UI["ru" if lang == "rofl" else "en"]
        text = table.get(key) or LOCAL_UI["en"][key]
        return text.format(**kw) if kw else text

    @staticmethod
    def _clean(value: Any) -> str:
        return html.escape(re.sub(r"<[^>]+>", "", str(value)))

    def _all_repos(self) -> list[str]:
        return [self.kernel.default_repo, *self.kernel.repositories]

    def _is_rich_mode(self) -> bool:
        cfg = self.get_config()
        return True if cfg is None else bool(cfg.get("rich_mode", True))

    def _find_installed_name(self, name: str) -> str | None:
        low = name.lower()
        for mod_name in self.kernel.loaded_modules:
            if str(mod_name).lower() == low:
                return str(mod_name)
        return None

    def _is_installed(self, name: str) -> bool:
        return self._find_installed_name(name) is not None

    def _user_installed_modules(self) -> list[str]:
        system = set(self.kernel.system_modules.keys())
        return sorted(
            (str(n) for n in self.kernel.loaded_modules if n not in system),
            key=str.lower,
        )

    def _module_source_url(self, module_name: str) -> str | None:
        source = self.kernel._module_sources.get(module_name)
        if isinstance(source, dict):
            url = source.get("url")
            return url if isinstance(url, str) and url else None
        if isinstance(source, str) and source:
            return source
        return None

    def _module_has_config(self, module_name: str) -> bool:
        live = getattr(self.kernel, "_live_module_configs", {})
        if module_name in live and live[module_name]:
            return True
        mod = self.kernel.loaded_modules.get(module_name)
        cls_inst = getattr(mod, "_class_instance", None)
        cfg = getattr(cls_inst, "config", None) or getattr(mod, "config", None)
        return bool(cfg)

    async def _is_owner(self, event) -> bool:
        sender = getattr(event, "sender_id", None)
        if sender is None:
            return False
        allowed = set()
        admin = getattr(self.kernel, "ADMIN_ID", None)
        if admin:
            allowed.add(admin)
        if getattr(self, "_me_id", None) is None:
            try:
                me = await self.kernel.client.get_me()
                self._me_id = me.id
            except Exception:
                self._me_id = None
        if self._me_id:
            allowed.add(self._me_id)
        return sender in allowed

    async def _repo_modules(
        self, repo_index: int, *, force_refresh: bool = False
    ) -> tuple[list[str], str, str]:
        repos = self._all_repos()
        if repo_index < 0 or repo_index >= len(repos):
            repo_index = 0
        repo_url = repos[repo_index]
        cache_key = f"catalog:{repo_url}"
        cached = None if force_refresh else self.kernel.cache.get(cache_key)
        if cached is not None:
            modules, repo_name = cached
        else:
            try:
                if force_refresh:
                    repo_mgr = getattr(self.kernel, "_repo_mgr", None)
                    if repo_mgr is not None and hasattr(repo_mgr, "_cache"):
                        repo_mgr._cache.pop(f"modules:{repo_url}", None)
                        repo_mgr._cache.pop(f"name:{repo_url}", None)
                modules = await self.kernel.get_repo_modules_list(repo_url)
                repo_name = await self.kernel.get_repo_name(repo_url)
                self.kernel.cache.set(cache_key, (modules, repo_name), ttl=300)
            except Exception:
                modules = []
                repo_name = repo_url.split("/")[-2] if "/" in repo_url else repo_url
        return list(modules or []), self._clean(repo_name), repo_url

    def _page_session(
        self, items: list[Any], back: str, *, kind: str = "catalog"
    ) -> str:
        pid = uuid.uuid4().hex[:8]
        self.kernel._inline._session_put(
            f"catalog_pg:{pid}", {"items": items, "back": back, "kind": kind}, ttl=1800
        )
        return pid

    def _nav_row(self, page: int, total_pages: int, prefix: str) -> list:
        if total_pages <= 1:
            return []
        noop = b"catalog_noop"
        prev_btn = (
            Button.inline("‹", f"{prefix}_{page - 1}".encode(), style="primary")
            if page > 1
            else Button.inline("·", noop)
        )
        next_btn = (
            Button.inline("›", f"{prefix}_{page + 1}".encode(), style="primary")
            if page < total_pages
            else Button.inline("·", noop)
        )
        return [prev_btn, Button.inline(f"{page}/{total_pages}", noop), next_btn]

    def _module_rows(
        self,
        entries: list[tuple[int, str, str]],
        pid: str,
        *,
        cb_prefix: str = "catalog_m",
        mark_installed: bool = True,
    ) -> list:
        """entries: (repo_index, name, label); two buttons per row."""
        rows, row = [], []
        for i, (_repo_index, name, label) in enumerate(entries):
            installed = mark_installed and self._is_installed(name)
            mark = "✓ " if installed else ""
            text = f"{mark}{label}"
            if len(text) > 28:
                text = text[:27] + "…"
            row.append(
                Button.inline(
                    text,
                    f"{cb_prefix}_{pid}_{i}".encode(),
                    style="success" if installed else "primary",
                )
            )
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        return rows

    async def _is_premium(self) -> bool:
        cached = getattr(self, "_premium_cache", None)
        if cached is not None:
            return cached
        try:
            self._premium_cache = bool(await account_has_premium(self.kernel.client))
            return self._premium_cache
        except Exception:
            return False

    async def _prep_emoji(self, text: str, *, plain: bool = False) -> str:
        if plain:
            return _rich_plain_emoji(text)
        if not await self._is_premium():
            return tg_emoji_to_link(text)
        return text

    async def _with_emoji_fallback(
        self,
        raw_html: str,
        action: Callable[[str], Awaitable[Any]],
        *,
        log_label: str,
    ) -> bool:
        for plain in (False, True):
            body = await self._prep_emoji(raw_html, plain=plain)
            try:
                res = await action(body)
                return bool(res) if res is not None else True
            except MessageNotModifiedError:
                return True
            except Exception as exc:
                upper = str(exc).upper()
                if "NOT MODIFIED" in upper:
                    return True
                if not plain and ("EMOJI" in upper or "DOCUMENT_INVALID" in upper):
                    continue
                logger.debug(f"{log_label}: {exc}")
                return False
        return False

    async def _embed_file(self, html_text: str, path: str):
        """Build an InputRichMessage with *path* embedded as PageBlockDocument."""
        try:
            from telethon.extensions import richparser
            from telethon.tl import types as tl_types

            uploaded = await self.kernel.inline._upload_source_as_rich_file(
                "mod", path, "document"
            )
            doc = uploaded.document
            msg = richparser.html_to_input_rich_message(html_text, documents=[doc])
            caption = tl_types.PageCaption(
                tl_types.TextPlain(os.path.basename(path)),
                tl_types.TextPlain(""),
            )
            msg.blocks = list(msg.blocks) + [
                tl_types.PageBlockDocument(doc.id, caption)
            ]
            return msg
        except Exception as e:
            logger.debug(f"loader: cannot embed file in rich card ({e})")
            return None

    def _build_file_card_rich(
        self,
        module_name: str,
        metadata: dict | None,
        size_bytes: int,
        *,
        repo_name: str | None = None,
        source_url: str | None = None,
        copy_cmd: str | None = None,
    ) -> str:
        meta = metadata or {}
        version = str(meta.get("version") or "?")
        author = str(meta.get("author") or "unknown")
        desc = str(self._module_description(meta) or "").strip()

        rows = [
            [html.escape(self._ui("card_author")), f"<code>{html.escape(author)}</code>"],
            [html.escape(self._ui("card_size")), f"<code>{size_bytes / 1024:.1f} KB</code>"],
        ]
        if repo_name:
            rows.append([html.escape(self._ui("card_repo")), repo_name])

        parts = [
            _rich_head(
                CUSTOM_EMOJI["file"],
                ("Loader", "primary"),
                (f"{module_name}.py", None),
                (f"v{version}", "success"),
            )
        ]
        if desc:
            parts.append(
                f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{_rich_br(desc)}</i></blockquote>"
            )
        parts.append(_rich_table(rows, aligns=["left", "right"]))

        foot = []
        if copy_cmd:
            foot.append(_rich_copy_pill(copy_cmd, copy_cmd, "primary"))
        if source_url:
            foot.append(_rich_url_pill(self._label("source"), source_url, "link"))
        foot_line = " ".join(p for p in foot if p)
        if foot_line:
            parts.append(f"<p>{foot_line}</p>")
        return "\n".join(parts)

    async def _send_file_card(
        self,
        event,
        file_path: str,
        module_name: str,
        metadata: dict | None,
        *,
        caption: str,
        repo_name: str | None = None,
        source_url: str | None = None,
        copy_cmd: str | None = None,
        buttons=None,
    ) -> None:
        size_bytes = os.path.getsize(file_path) if os.path.exists(file_path) else 0
        is_cb = self._is_inline_callback(event)
        rich_html = self._build_file_card_rich(
            module_name,
            metadata,
            size_bytes,
            repo_name=repo_name,
            source_url=source_url,
            copy_cmd=copy_cmd,
        )

        if self._rich_enabled(event):
            async def _send_embedded(body: str) -> bool:
                page = await self._embed_file(body, file_path)
                if page is None:
                    return False
                if is_cb and hasattr(event, "edit_rich"):
                    await event.edit_rich(
                        rich_message=page,
                        buttons=buttons if buttons else None,
                    )
                    return True
                result = await self.kernel.inline.rich_form(
                    event,
                    None,
                    buttons=buttons if buttons else None,
                    reply_to=getattr(event, "reply_to", None),
                    rich_message=page,
                )
                return bool(result and result[0])

            if await self._with_emoji_fallback(
                rich_html, _send_embedded, log_label="loader: rich file card failed"
            ):
                return

        if is_cb:
            chat_id = getattr(event, "chat_id", None)
            if chat_id:
                await self.client.send_file(
                    chat_id, file_path, caption=caption, parse_mode="html"
                )
                sent_text = self._ui("file_sent_ok", name=html.escape(module_name))
                rich_sent = (
                    f"{_rich_head(CUSTOM_EMOJI['success'], ('Loader', 'primary'), (f'{module_name}.py', 'success'))}\n"
                    f"<blockquote>{CUSTOM_EMOJI['file']} {sent_text}</blockquote>"
                )
                await self._render_screen(
                    event,
                    _Screen(
                        f"{CUSTOM_EMOJI['success']} {sent_text}",
                        buttons or [],
                        rich=rich_sent,
                    ),
                )
                return
            # Inline queries without peer chat_id cannot receive files directly; fall back to copy command.
            fallback_cmd = copy_cmd or f"{self.get_prefix()}unlm {module_name}"
            hint = self._ui("file_cmd_hint")
            pill = _rich_copy_pill(fallback_cmd, fallback_cmd, "primary")
            rich_fb = (
                f"{_rich_head(CUSTOM_EMOJI['file'], ('Loader', 'primary'), (f'{module_name}.py', None))}\n"
                f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{html.escape(hint)}</i></blockquote>\n"
                f"<p>{pill}</p>"
            )
            classic_fb = (
                f"{CUSTOM_EMOJI['file']} <b>{html.escape(module_name)}.py</b>\n"
                f"<blockquote>{html.escape(hint)}\n<code>{html.escape(fallback_cmd)}</code></blockquote>"
            )
            await self._render_screen(
                event, _Screen(classic_fb, buttons or [], rich=rich_fb)
            )
            return

        await event.edit(caption, file=file_path, parse_mode="html")

    async def _render_screen(self, event, screen: _Screen | tuple[str, list]) -> None:
        text, buttons = screen[0], screen[1]
        btns = buttons if buttons else None
        if self._is_rich_mode() and hasattr(event, "edit_rich"):
            raw_body = getattr(screen, "rich", None) or self._to_rich(text)
            if await self._with_emoji_fallback(
                raw_body,
                lambda body: event.edit_rich(body, buttons=btns),
                log_label="catalog rich edit failed",
            ):
                return
        classic = await self._prep_emoji(text)
        if hasattr(event, "safe_edit"):
            await event.safe_edit(classic, buttons=btns, parse_mode="html")
            return
        with contextlib.suppress(MessageNotModifiedError):
            await event.edit(classic, buttons=btns, parse_mode="html")

    async def _answer_screen(
        self, event, title: str, screen: _Screen | tuple[str, list]
    ) -> None:
        text, buttons = screen[0], screen[1]
        btns = buttons if buttons else None
        if self._is_rich_mode():
            raw_body = getattr(screen, "rich", None) or self._to_rich(text)
            if await self._with_emoji_fallback(
                raw_body,
                lambda body: event.answer(
                    [event.builder.rich_article(title, body, buttons=btns)]
                ),
                log_label="catalog rich article failed",
            ):
                return
        classic = await self._prep_emoji(text)
        builder = (
            event.builder.article(title, text=classic, buttons=btns, parse_mode="html")
            if btns
            else event.builder.article(title, text=classic, parse_mode="html")
        )
        await event.answer([builder])

    async def _handle_catalog(self, event, query_or_data: str) -> _Screen:
        try:
            if query_or_data in {"catalog", "catalog_main"}:
                return self._catalog_main_menu(event)
            if query_or_data == "catalog_install":
                return self._catalog_install_menu(event)
            if query_or_data == "catalog_repos":
                return await self._catalog_repos_screen(event, 1)
            if query_or_data.startswith("catalog_repos_"):
                parts = query_or_data.split("_")
                page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
                return await self._catalog_repos_screen(event, page)
            if query_or_data == "catalog_cra":
                return self._catalog_confirm_reload_all()
            if query_or_data.startswith("catalog_inst_"):
                parts = query_or_data.split("_")
                page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
                return self._catalog_installed_screen(event, page)
            if query_or_data.startswith("catalog_im_"):
                parts = query_or_data.split("_")
                if len(parts) >= 4:
                    return await self._catalog_installed_card(
                        event, parts[2], int(parts[3])
                    )
            if query_or_data.startswith(("catalog_cu_", "catalog_cw_")):
                parts = query_or_data.split("_")
                if len(parts) >= 4:
                    return self._catalog_confirm_unload(
                        parts[2], int(parts[3]), wipe=(parts[1] == "cw")
                    )
            if query_or_data.startswith("catalog_search_"):
                parts = query_or_data.split("_")
                if len(parts) >= 4:
                    return await self._handle_catalog_search(
                        event, parts[2], int(parts[3])
                    )
            if query_or_data.startswith("catalog_m_"):
                parts = query_or_data.split("_")
                if len(parts) >= 4:
                    return await self._catalog_module_card(
                        event, parts[2], int(parts[3])
                    )
            if query_or_data.startswith("catalog_r_"):
                parts = query_or_data.split("_")
                repo_index = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
                flt = parts[3] if len(parts) >= 4 and parts[3] in {"a", "n", "i"} else "a"
                page = int(parts[4]) if len(parts) >= 5 and parts[4].isdigit() else 1
                return await self._catalog_repo_screen(event, repo_index, page, flt=flt)

            parts = query_or_data.split("_")
            repo_index = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
            page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
            return await self._catalog_repo_screen(event, repo_index, page, flt="a")

        except Exception as e:
            logger.error(f"catalog error: {e}", exc_info=True)
            err_text = self._ui("error", error=html.escape(str(e)[:100]))
            rich = (
                f"{_rich_head(CUSTOM_EMOJI['error'], ('Loader', 'primary'), (self._label('error'), 'danger'))}\n"
                f"<blockquote>{err_text}</blockquote>"
            )
            return _Screen(
                err_text,
                [[Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary")]],
                rich=rich,
            )

    def _catalog_main_menu(self, event) -> _Screen:
        repos_count = len(self._all_repos())
        installed_count = len(self._user_installed_modules())
        rich_on = self._is_rich_mode()
        hikka_on = self._allow_hikka_modules()

        classic = (
            f"{CUSTOM_EMOJI['folder']} <b>{self._ui('main_title')}</b>\n"
            f"<blockquote>{self._ui('main_body', repos=repos_count, installed=installed_count)}</blockquote>"
        )
        rows = [
            [
                html.escape(self._ui("stat_installed")),
                f"<code>{installed_count}</code>",
            ],
            [
                html.escape(self._ui("stat_repos")),
                f"<code>{repos_count}</code>",
            ],
            [
                html.escape(self._ui("stat_mode")),
                "<code>Rich</code>" if rich_on else "<code>Classic</code>",
            ],
            [
                html.escape(self._ui("stat_hikka")),
                f"✔ <code>{html.escape(self._ui('on'))}</code>"
                if hikka_on
                else f"✖ <code>{html.escape(self._ui('off'))}</code>",
            ],
        ]
        rich = "\n".join(
            [
                _rich_head(
                    CUSTOM_EMOJI["folder"],
                    ("Loader", "primary"),
                    (self._ui("main_title"), None),
                ),
                _rich_table(rows, aligns=["left", "right"]),
                f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{html.escape(self._ui('main_hint'))}</i></blockquote>",
            ]
        )

        sender = getattr(event, "sender_id", None)
        buttons = [
            [
                Button.inline(
                    self._ui("btn_catalog"), b"catalog_0_1", style="primary"
                ),
                Button.inline(
                    f"{self._ui('btn_installed')} ({installed_count})",
                    b"catalog_inst_1",
                    style="primary",
                ),
            ],
            [
                self.Button.input(
                    self._ui("btn_search_all"),
                    self._catalog_search_input,
                    allow_user=sender,
                    style="success",
                    data={"event": event, "scope": "all", "repo_index": 0},
                ),
                Button.inline(
                    f"{self._ui('btn_repos')} ({repos_count})",
                    b"catalog_repos",
                    style="primary",
                ),
            ],
            [
                self.Button.input(
                    self._ui("btn_install_by"),
                    self._catalog_install_input,
                    allow_user=sender,
                    style="success",
                    data={"event": event},
                )
            ],
            [
                Button.inline(
                    self._ui("btn_close"), b"catalog_close", style="danger"
                ),
            ],
        ]
        return _Screen(classic, buttons, rich=rich)

    def _catalog_install_menu(self, event) -> _Screen:
        classic = (
            f"{CUSTOM_EMOJI['download']} <b>{self._ui('install_title')}</b>\n"
            f"<blockquote>{self._ui('install_body')}</blockquote>"
        )
        rich = "\n".join(
            [
                _rich_head(
                    CUSTOM_EMOJI["download"],
                    ("Loader", "primary"),
                    (self._ui("install_title"), "success"),
                ),
                f"<blockquote>{html.escape(self._ui('install_body'))}</blockquote>",
            ]
        )
        buttons = [
            [
                self.Button.input(
                    self.strings["catalog_install_input_btn"],
                    self._catalog_install_input,
                    allow_user=getattr(event, "sender_id", None),
                    style="success",
                    data={"event": event},
                )
            ],
            [Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary")],
        ]
        return _Screen(classic, buttons, rich=rich)

    async def _catalog_repo_screen(
        self, event, repo_index: int, page: int, *, flt: str = "a"
    ) -> _Screen:
        repos = self._all_repos()
        if repo_index < 0 or repo_index >= len(repos):
            repo_index = 0
        all_modules, repo_name, _repo_url = await self._repo_modules(repo_index)
        installed_in_repo = sum(1 for m in all_modules if self._is_installed(m))

        if flt == "n":
            modules = [m for m in all_modules if not self._is_installed(m)]
        elif flt == "i":
            modules = [m for m in all_modules if self._is_installed(m)]
        else:
            modules = all_modules

        per_page = 8
        total_pages = max(1, (len(modules) + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        page_modules = modules[(page - 1) * per_page : page * per_page]

        head = self._ui(
            "repo_head",
            folder=CUSTOM_EMOJI["folder"],
            name=repo_name,
            total=len(modules),
            page=page,
            pages=total_pages,
        )
        empty_key = "empty_filter" if (all_modules and not modules) else "empty"
        body = self._ui("repo_hint") if page_modules else self._ui(empty_key)
        classic = f"{head}\n<blockquote>{body}</blockquote>"

        rich_parts = [
            _rich_head(
                CUSTOM_EMOJI["folder"],
                ("Loader", "primary"),
                (html.unescape(repo_name), None),
                (f"{len(modules)}/{len(all_modules)}", "link")
                if flt != "a"
                else (str(len(all_modules)), "link"),
                (f"✓ {installed_in_repo}", "success") if installed_in_repo else ("", None),
                (f"{page}/{total_pages}", None) if total_pages > 1 else ("", None),
            ),
            f"<blockquote>{html.escape(body)}</blockquote>",
        ]
        rich = "\n".join(rich_parts)

        back = f"catalog_r_{repo_index}_{flt}_{page}"
        pid = self._page_session([(repo_index, m) for m in page_modules], back)
        buttons = self._module_rows([(repo_index, m, m) for m in page_modules], pid)

        nav = self._nav_row(page, total_pages, f"catalog_r_{repo_index}_{flt}")
        if nav:
            buttons.append(nav)

        buttons.append(
            [
                Button.inline(
                    f"● {self._ui('filter_all')}" if flt == "a" else self._ui("filter_all"),
                    f"catalog_r_{repo_index}_a_1".encode(),
                    style="success" if flt == "a" else "primary",
                ),
                Button.inline(
                    f"● {self._ui('filter_new')}" if flt == "n" else self._ui("filter_new"),
                    f"catalog_r_{repo_index}_n_1".encode(),
                    style="success" if flt == "n" else "primary",
                ),
                Button.inline(
                    f"● {self._ui('filter_inst')}" if flt == "i" else self._ui("filter_inst"),
                    f"catalog_r_{repo_index}_i_1".encode(),
                    style="success" if flt == "i" else "primary",
                ),
            ]
        )

        if len(repos) > 1:
            prev_repo = (repo_index - 1) % len(repos)
            next_repo = (repo_index + 1) % len(repos)
            short_repo = html.unescape(repo_name)
            if len(short_repo) > 16:
                short_repo = short_repo[:15] + "…"
            buttons.append(
                [
                    Button.inline(
                        "«",
                        f"catalog_r_{prev_repo}_{flt}_1".encode(),
                        style="primary",
                    ),
                    Button.inline(
                        f"{short_repo} ({repo_index + 1}/{len(repos)})",
                        b"catalog_repos_1",
                        style="primary",
                    ),
                    Button.inline(
                        "»",
                        f"catalog_r_{next_repo}_{flt}_1".encode(),
                        style="primary",
                    ),
                ]
            )

        sender = getattr(event, "sender_id", None)
        buttons.append(
            [
                self.Button.input(
                    self._ui("btn_search_repo"),
                    self._catalog_search_input,
                    allow_user=sender,
                    style="primary",
                    data={"event": event, "scope": "repo", "repo_index": repo_index},
                ),
                self.Button.input(
                    self._ui("btn_search_everywhere"),
                    self._catalog_search_input,
                    allow_user=sender,
                    style="success",
                    data={"event": event, "scope": "all", "repo_index": repo_index},
                ),
            ]
        )
        buttons.append(
            [
                Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
                Button.inline(self._ui("btn_close"), b"catalog_close", style="danger"),
            ]
        )
        return _Screen(classic, buttons, rich=rich)

    async def _catalog_module_card(
        self, event, pid: str, index: int
    ) -> _Screen:
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            expired = self._ui("expired")
            return _Screen(
                expired,
                [[Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary")]],
                rich=(
                    f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (self._label('warning'), 'danger'))}\n"
                    f"<blockquote>{html.escape(expired)}</blockquote>"
                ),
            )
        repo_index, name = items[index]
        back = payload.get("back") or "catalog_0_1"
        repos = self._all_repos()
        repo_url = repos[repo_index] if 0 <= repo_index < len(repos) else repos[0]

        info_key = f"catalog_info:{repo_url}:{name}"
        info = self.kernel.cache.get(info_key)
        if info is None:
            try:
                code = await self.kernel.download_module_from_repo(repo_url, name)
            except Exception:
                code = None
            if code:
                metadata = await self.kernel.get_module_metadata(code)
                metadata = self._enrich_metadata(metadata, code)
                deps = self.kernel._loader.parse_requires(code)
                info = {
                    "description": self._module_description(metadata),
                    "version": (metadata or {}).get("version", "?"),
                    "author": (metadata or {}).get("author", "unknown"),
                    "size": len(code.encode("utf-8")),
                    "hikka": bool(is_hikka_module(code)),
                    "deps": list(deps or []),
                }
                self.kernel.cache.set(info_key, info, ttl=600)

        back_row = [
            Button.inline(self._ui("btn_to_list"), back.encode(), style="primary"),
            Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
        ]
        if not info:
            classic_nf = (
                f"{CUSTOM_EMOJI['warning']} <b>{html.escape(name)}</b>\n"
                f"<blockquote>{self._ui('not_found')}</blockquote>"
            )
            rich_nf = (
                f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (name, 'danger'))}\n"
                f"<blockquote>{html.escape(self._ui('not_found'))}</blockquote>"
            )
            return _Screen(classic_nf, [back_row], rich=rich_nf)

        _, repo_name, _ = await self._repo_modules(repo_index)
        installed_actual = self._find_installed_name(name)
        installed = installed_actual is not None
        inst_version = None
        if installed_actual:
            with contextlib.suppress(Exception):
                inst_path = self.kernel._loader.get_module_path(installed_actual)
                inst_version = await self.kernel._loader.get_module_version_from_file(
                    inst_path
                )

        repo_ver = str(info["version"])
        ver_display = f"v{repo_ver}"
        has_diff_ver = bool(inst_version and str(inst_version) != repo_ver)
        state = f" · <i>{self._ui('card_installed')}</i>" if installed else ""
        size_kb = info["size"] / 1024
        description = str(info["description"] or "").strip()

        classic = (
            f"{CUSTOM_EMOJI['file']} <b>{html.escape(name)}</b> "
            f"<code>{html.escape(ver_display)}</code>{state}\n"
            f"<blockquote>{CUSTOM_EMOJI['idea']} "
            f"<i>{html.escape(description) or self._ui('card_no_desc')}</i></blockquote>\n"
            f"{CUSTOM_EMOJI['angel']} <b>{self._ui('card_author')}:</b> "
            f"{html.escape(str(info['author']))}\n"
            f"{CUSTOM_EMOJI['folder']} <b>{self._ui('card_size')}:</b> {size_kb:.1f} KB\n"
            f"{CUSTOM_EMOJI['cloud']} <b>{self._ui('card_repo')}:</b> {repo_name}"
        )

        crumbs: list[tuple[Any, str | None]] = [
            ("Loader", "primary"),
            (name, None),
            (ver_display, "success" if not has_diff_ver else "primary"),
        ]
        if installed:
            crumbs.append((f"✓ {self._ui('card_installed')}", "success"))
        if info.get("hikka"):
            crumbs.append(("Hikka", "link"))

        version_cell = (
            f"<code>v{html.escape(str(inst_version))}</code> → <code>v{html.escape(repo_ver)}</code>"
            if has_diff_ver
            else f"<code>{html.escape(ver_display)}</code>"
        )
        rows = [
            [html.escape(self._ui("card_author")), f"<code>{html.escape(str(info['author']))}</code>"],
            [html.escape(self._ui("card_version")), version_cell],
            [html.escape(self._ui("card_size")), f"<code>{size_kb:.1f} KB</code>"],
            [html.escape(self._ui("card_repo")), repo_name],
        ]
        if info.get("deps"):
            deps_str = ", ".join(str(d) for d in info["deps"][:6])
            if len(info["deps"]) > 6:
                deps_str += f" +{len(info['deps']) - 6}"
            rows.append([html.escape(self._ui("card_deps")), f"<code>{html.escape(deps_str)}</code>"])

        src_url = self._full_module_source_url(None, repo_url, name)
        prefix = self.get_prefix()
        foot_pills = [
            _rich_copy_pill(f"{prefix}dlm {name}", f"{prefix}dlm {name}", "primary"),
        ]
        if src_url:
            foot_pills.append(_rich_url_pill(self._label("source"), src_url, "link"))
        foot = " ".join(p for p in foot_pills if p)

        rich_parts = [
            _rich_head(CUSTOM_EMOJI["file"], *crumbs),
            f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{_rich_br(description) if description else html.escape(self._ui('card_no_desc'))}</i></blockquote>",
            _rich_table(rows, aligns=["left", "right"]),
        ]
        if foot:
            rich_parts.append(f"<p>{foot}</p>")
        rich = "\n".join(rich_parts)

        buttons: list[list[Any]] = [
            [
                Button.inline(
                    self._ui("btn_update" if installed else "btn_install"),
                    f"catalog_i_{pid}_{index}".encode(),
                    style="success",
                ),
                Button.inline(
                    self._ui("btn_send"),
                    f"catalog_s_{pid}_{index}".encode(),
                    style="primary",
                ),
            ]
        ]
        if installed_actual:
            im_pid = self._page_session([installed_actual], back, kind="installed")
            buttons.append(
                [
                    Button.inline(
                        self._ui("btn_reload"),
                        f"catalog_rl_{im_pid}_0".encode(),
                        style="primary",
                    ),
                    Button.inline(
                        self._ui("btn_unload"),
                        f"catalog_cu_{im_pid}_0".encode(),
                        style="danger",
                    ),
                ]
            )
        buttons.append(back_row)
        return _Screen(classic, buttons, rich=rich)

    def _catalog_installed_screen(self, event, page: int) -> _Screen:
        modules = self._user_installed_modules()
        per_page = 8
        total_pages = max(1, (len(modules) + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        chunk = modules[(page - 1) * per_page : page * per_page]

        hint = self._ui("inst_hint") if chunk else self._ui("inst_empty")
        classic = (
            f"{CUSTOM_EMOJI['folder']} <b>{self._ui('inst_title')}</b> · <i>{len(modules)}</i>\n"
            f"<blockquote>{hint}</blockquote>"
        )
        rich = "\n".join(
            [
                _rich_head(
                    CUSTOM_EMOJI["folder"],
                    ("Loader", "primary"),
                    (self._ui("inst_title"), None),
                    (str(len(modules)), "success" if modules else "link"),
                    (f"{page}/{total_pages}", None) if total_pages > 1 else ("", None),
                ),
                f"<blockquote>{html.escape(hint)}</blockquote>",
            ]
        )

        back = f"catalog_inst_{page}"
        pid = self._page_session(chunk, back, kind="installed")
        buttons = self._module_rows(
            [(0, m, m) for m in chunk],
            pid,
            cb_prefix="catalog_im",
            mark_installed=False,
        )
        nav = self._nav_row(page, total_pages, "catalog_inst")
        if nav:
            buttons.append(nav)

        sender = getattr(event, "sender_id", None)
        if modules:
            buttons.append(
                [
                    self.Button.input(
                        self._ui("btn_search_inst"),
                        self._catalog_search_input,
                        allow_user=sender,
                        style="primary",
                        data={"event": event, "scope": "inst", "repo_index": 0},
                    ),
                    Button.inline(
                        self._ui("btn_reload_all"),
                        b"catalog_cra",
                        style="primary",
                    ),
                ]
            )
        buttons.append(
            [
                Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
                Button.inline(self._ui("btn_close"), b"catalog_close", style="danger"),
            ]
        )
        return _Screen(classic, buttons, rich=rich)

    def manage_button(self, module_name: str, back: str = "catalog_inst_1"):
        """Button opening the installed-module card; used by ``man``.

        Returns None for system and unknown modules. The card's actions are
        owner-checked by their own callback handlers.
        """
        actual = self._find_installed_name(module_name)
        if not actual or actual in self.kernel.system_modules:
            return None
        pid = self._page_session([actual], back, kind="inst")
        return Button.inline(
            self._ui("btn_manage"), f"catalog_im_{pid}_0".encode(), style="primary"
        )

    async def _catalog_open_man(self, event, pid: str, index: int) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            await event.answer(self._ui("expired"), alert=True)
            return
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        actual = self._find_installed_name(name)
        man_module = self.lookup_module("man")
        opener = getattr(man_module, "cb_open_about_mod", None)
        if not actual or not callable(opener):
            await event.answer(self._ui("not_found"), alert=True)
            return
        with contextlib.suppress(Exception):
            await event.answer()
        await opener(event, actual)

    async def _catalog_installed_card(
        self, event, pid: str, index: int
    ) -> _Screen:
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            expired = self._ui("expired")
            return _Screen(
                expired,
                [[Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary")]],
                rich=(
                    f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (self._label('warning'), 'danger'))}\n"
                    f"<blockquote>{html.escape(expired)}</blockquote>"
                ),
            )
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        back = payload.get("back") or "catalog_inst_1"
        actual = self._find_installed_name(name)
        back_row = [
            Button.inline(self._ui("btn_to_list"), back.encode(), style="primary"),
            Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
        ]
        if not actual:
            nf = self.strings("module_not_found_um", warning=CUSTOM_EMOJI["warning"], module_name=name)
            return _Screen(
                nf,
                [back_row],
                rich=(
                    f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (name, 'danger'))}\n"
                    f"<blockquote>{nf}</blockquote>"
                ),
            )

        mod_obj = self.kernel.loaded_modules.get(actual)
        is_hikka = bool(getattr(mod_obj, "_hikka_compat", False))
        file_path = self.kernel._loader.get_module_path(actual)
        code = ""
        size_bytes = 0
        if file_path and os.path.exists(file_path):
            with contextlib.suppress(Exception):
                size_bytes = os.path.getsize(file_path)
                with open(file_path, encoding="utf-8", errors="replace") as f:
                    code = f.read()

        metadata = await self.kernel.get_module_metadata(code) if code else {}
        metadata = self._enrich_metadata(metadata or {}, code)
        version = str(metadata.get("version") or "?")
        author = str(metadata.get("author") or "unknown")
        description = str(self._module_description(metadata) or "").strip()

        lang = self.kernel.config.get("language", "ru")
        commands, aliases_info, descriptions = self.kernel._loader.get_module_commands(
            actual, lang
        )
        inline_cmds = self.kernel.get_module_inline_commands(actual) or []
        total_cmds = len(commands or []) + len(inline_cmds)
        src_url = self._module_source_url(actual)
        has_cfg = self._module_has_config(actual)
        prefix = self.get_prefix()

        classic = (
            f"{CUSTOM_EMOJI['file']} <b>{html.escape(actual)}</b> <code>v{html.escape(version)}</code>\n"
            f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{html.escape(description) or self._ui('card_no_desc')}</i></blockquote>\n"
            f"{CUSTOM_EMOJI['angel']} <b>{self._ui('card_author')}:</b> {html.escape(author)}\n"
            f"{CUSTOM_EMOJI['crystal']} <b>{self._ui('card_commands')}:</b> <code>{total_cmds}</code>"
        )

        crumbs: list[tuple[Any, str | None]] = [
            ("Loader", "primary"),
            (actual, None),
            (f"v{version}", "success"),
        ]
        if is_hikka:
            crumbs.append(("Hikka", "link"))

        rows = [
            [html.escape(self._ui("card_author")), f"<code>{html.escape(author)}</code>"],
            [html.escape(self._ui("card_commands")), f"<code>{total_cmds}</code>"],
            [html.escape(self._ui("card_size")), f"<code>{size_bytes / 1024:.1f} KB</code>"],
            [
                html.escape(self._ui("card_config")),
                f"✔ <code>{html.escape(self._ui('card_yes'))}</code>"
                if has_cfg
                else f"<i>{html.escape(self._ui('card_no'))}</i>",
            ],
            [
                html.escape(self._ui("card_source")),
                f"<code>URL</code>" if src_url else f"<i>{html.escape(self._ui('card_local'))}</i>",
            ],
        ]

        cmd_blocks: list[str] = []
        for cmd in commands or []:
            desc = descriptions.get(cmd) or metadata.get("commands", {}).get(cmd)
            aliases = aliases_info.get(cmd) or []
            if isinstance(aliases, str):
                aliases = [aliases]
            pills = [_rich_copy_pill(prefix + cmd, prefix + cmd, "primary")]
            pills.extend(_rich_copy_pill(prefix + a, prefix + a, "link") for a in aliases)
            line = " ".join(p for p in pills if p)
            if desc:
                cmd_blocks.append(f"<blockquote>{line}<br>{_rich_br(desc)}</blockquote>")
            else:
                cmd_blocks.append(f"<blockquote>{line}</blockquote>")
        bot = self.kernel.config.get("inline_bot_username", "bot")
        for icmd, idesc in inline_cmds:
            pill = _rich_copy_pill(f"@{bot} {icmd}", f"@{bot} {icmd}", "success")
            if idesc:
                cmd_blocks.append(f"<blockquote>{pill}<br>{_rich_br(idesc)}</blockquote>")
            else:
                cmd_blocks.append(f"<blockquote>{pill}</blockquote>")

        rich_parts = [
            _rich_head(CUSTOM_EMOJI["file"], *crumbs),
            f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{_rich_br(description) if description else html.escape(self._ui('card_no_desc'))}</i></blockquote>",
            _rich_table(rows, aligns=["left", "right"]),
        ]
        if cmd_blocks:
            opened = " open" if len(cmd_blocks) <= 4 else ""
            rich_parts.append(
                f"<details{opened}><summary>{CUSTOM_EMOJI['crystal']} "
                f"<b>{html.escape(self._label('commands'))}</b> "
                f"{_rich_badge(len(cmd_blocks))}</summary>{''.join(cmd_blocks)}</details>"
            )

        foot_pills = []
        if has_cfg:
            foot_pills.append(
                _rich_copy_pill(f"{prefix}config {actual}", f"{prefix}config {actual}", "primary")
            )
        if src_url:
            foot_pills.append(_rich_url_pill(self._label("source"), src_url, "link"))
        foot = " ".join(p for p in foot_pills if p)
        if foot:
            rich_parts.append(f"<p>{foot}</p>")
        rich = "\n".join(rich_parts)

        row1 = [
            Button.inline(
                self._ui("btn_reload"),
                f"catalog_rl_{pid}_{index}".encode(),
                style="primary",
            )
        ]
        if src_url:
            row1.append(
                Button.inline(
                    self._ui("btn_update"),
                    f"catalog_up_{pid}_{index}".encode(),
                    style="success",
                )
            )
        if self.lookup_module("man") is not None:
            row1.append(
                Button.inline(
                    self._ui("btn_man"),
                    f"catalog_mn_{pid}_{index}".encode(),
                    style="primary",
                )
            )
        buttons = [
            row1,
            [
                Button.inline(
                    self._ui("btn_send"),
                    f"catalog_ex_{pid}_{index}".encode(),
                    style="primary",
                ),
                Button.inline(
                    self._ui("btn_unload"),
                    f"catalog_cu_{pid}_{index}".encode(),
                    style="danger",
                ),
            ],
            [
                Button.inline(
                    self._ui("btn_unload_wipe"),
                    f"catalog_cw_{pid}_{index}".encode(),
                    style="danger",
                )
            ],
            back_row,
        ]
        return _Screen(classic, buttons, rich=rich)

    def _catalog_confirm_unload(
        self, pid: str, index: int, *, wipe: bool = False
    ) -> _Screen:
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            expired = self._ui("expired")
            return _Screen(
                expired,
                [[Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary")]],
            )
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        q_key = "confirm_wipe_q" if wipe else "confirm_unload_q"
        question = self._ui(q_key, name=html.escape(name))
        classic = f"{CUSTOM_EMOJI['warning']} {question}"
        rich = (
            f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (name, 'danger'))}\n"
            f"<blockquote>{question}</blockquote>"
        )
        do_code = "dw" if wipe else "du"
        btn_key = "btn_confirm_wipe" if wipe else "btn_confirm_unload"
        buttons = [
            [
                Button.inline(
                    self._ui(btn_key),
                    f"catalog_{do_code}_{pid}_{index}".encode(),
                    style="danger",
                ),
                Button.inline(
                    self._ui("btn_cancel"),
                    f"catalog_im_{pid}_{index}".encode(),
                    style="primary",
                ),
            ]
        ]
        return _Screen(classic, buttons, rich=rich)

    def _catalog_confirm_reload_all(self) -> _Screen:
        count = len(self._user_installed_modules())
        question = self._ui("confirm_reload_all_q", count=count)
        classic = f"{CUSTOM_EMOJI['reload']} {question}"
        rich = (
            f"{_rich_head(CUSTOM_EMOJI['reload'], ('Loader', 'primary'), (self._ui('reload_title'), 'primary'))}\n"
            f"<blockquote>{html.escape(question)}</blockquote>"
        )
        buttons = [
            [
                Button.inline(
                    self._ui("btn_confirm_reload_all"),
                    b"catalog_dra",
                    style="success",
                ),
                Button.inline(
                    self._ui("btn_cancel"),
                    b"catalog_inst_1",
                    style="primary",
                ),
            ]
        ]
        return _Screen(classic, buttons, rich=rich)

    async def _catalog_repos_screen(self, event, page: int = 1) -> _Screen:
        repos = self._all_repos()
        per_page = 6
        total_pages = max(1, (len(repos) + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        start = (page - 1) * per_page
        end = min(len(repos), start + per_page)
        page_indices = list(range(start, end))

        fetched = await asyncio.gather(
            *(self._repo_modules(i) for i in page_indices),
            return_exceptions=True,
        )
        rows: list[list[str]] = []
        classic_lines: list[str] = []
        buttons: list[list[Any]] = []
        for i, res in zip(page_indices, fetched):
            if isinstance(res, Exception):
                mods, rname = [], self._clean(repos[i])
            else:
                mods, rname, _ = res
            kind = self._ui("repos_default") if i == 0 else self._ui("repos_custom")
            rows.append(
                [
                    f"<b>{i + 1}.</b> {rname}",
                    f"<code>{len(mods)}</code>",
                    f"<i>{html.escape(kind)}</i>",
                ]
            )
            classic_lines.append(f"<b>{i + 1}.</b> {rname} · <code>{len(mods)}</code> ({kind})")
            label = html.unescape(rname)
            if len(label) > 22:
                label = label[:21] + "…"
            row_btns = [
                Button.inline(
                    f"{i + 1}. {label} ({len(mods)})",
                    f"catalog_r_{i}_a_1".encode(),
                    style="primary",
                )
            ]
            if i > 0:
                row_btns.append(
                    Button.inline(
                        f"× #{i}",
                        f"catalog_dr_{i}_{page}".encode(),
                        style="danger",
                    )
                )
            buttons.append(row_btns)

        nav = self._nav_row(page, total_pages, "catalog_repos")
        if nav:
            buttons.append(nav)

        page_suffix = f" · {page}/{total_pages}" if total_pages > 1 else ""
        classic = (
            f"{CUSTOM_EMOJI['cloud']} <b>{self._ui('repos_title')}</b> · <i>{len(repos)}{page_suffix}</i>\n"
            f"<blockquote>" + "\n".join(classic_lines) + "</blockquote>"
        )
        rich = "\n".join(
            [
                _rich_head(
                    CUSTOM_EMOJI["cloud"],
                    ("Loader", "primary"),
                    (self._ui("repos_title"), None),
                    (str(len(repos)), "link"),
                    (f"{page}/{total_pages}", None) if total_pages > 1 else ("", None),
                ),
                _rich_table(
                    rows,
                    header=[
                        html.escape(self._ui("repos_col_name")),
                        html.escape(self._ui("repos_col_mods")),
                        html.escape(self._ui("repos_col_kind")),
                    ],
                    aligns=["left", "right", "right"],
                ),
                f"<blockquote><i>{html.escape(self._ui('repos_hint'))}</i></blockquote>",
            ]
        )

        sender = getattr(event, "sender_id", None)
        buttons.append(
            [
                self.Button.input(
                    self._ui("btn_add_repo"),
                    self._catalog_addrepo_input,
                    allow_user=sender,
                    style="success",
                    data={"event": event},
                ),
                Button.inline(
                    self._ui("btn_refresh"), f"catalog_rf_{page}".encode(), style="primary"
                ),
            ]
        )
        buttons.append(
            [
                Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
                Button.inline(self._ui("btn_close"), b"catalog_close", style="danger"),
            ]
        )
        return _Screen(classic, buttons, rich=rich)

    async def _catalog_refresh_repos(self, event, page: int = 1) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        repos = self._all_repos()
        await asyncio.gather(
            *(self._repo_modules(i, force_refresh=True) for i in range(len(repos))),
            return_exceptions=True,
        )
        with contextlib.suppress(Exception):
            await event.answer(self._ui("toast_refreshed"))
        await self._render_screen(event, await self._catalog_repos_screen(event, page))

    async def _catalog_del_repo(self, event, custom_idx: int, page: int = 1) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        ok, message = await self.kernel.remove_repository(str(custom_idx))
        with contextlib.suppress(Exception):
            await event.answer(str(message)[:180], alert=not ok)
        await self._render_screen(event, await self._catalog_repos_screen(event, page))

    async def _catalog_addrepo_input(
        self, event, text: str, data: dict | None = None
    ) -> None:
        target = (data or {}).get("event") or event
        url = (text or "").strip()
        if not url:
            return
        with contextlib.suppress(Exception):
            await target.edit(CUSTOM_EMOJI["loading"], parse_mode="html")
        ok, message = await self.kernel.add_repository(url)
        screen = await self._catalog_repos_screen(target)
        banner = (
            f"{CUSTOM_EMOJI['success'] if ok else CUSTOM_EMOJI['warning']} "
            f"<b>{html.escape(str(message))}</b>"
        )
        new_classic = f"{banner}\n{screen[0]}"
        new_rich = f"<blockquote>{banner}</blockquote>\n{screen.rich}" if screen.rich else None
        await self._render_screen(target, _Screen(new_classic, screen[1], rich=new_rich))

    async def _catalog_do_install(
        self, event, pid: str, index: int, send_mode: bool
    ) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            await event.answer(self._ui("expired"), alert=True)
            return
        repo_index, name = items[index]
        back = f"catalog_m_{pid}_{index}"
        with contextlib.suppress(Exception):
            await event.answer(self._ui("toast_send" if send_mode else "toast_install"))
        await self._run_dlm_install(
            event,
            name,
            send_mode=send_mode,
            repo_index=repo_index,
            back_cb=back,
        )

    async def _catalog_do_update_installed(
        self, event, pid: str, index: int
    ) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            await event.answer(self._ui("expired"), alert=True)
            return
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        actual = self._find_installed_name(name)
        src_url = self._module_source_url(actual) if actual else None
        if not actual or not src_url:
            await event.answer(self._ui("not_found"), alert=True)
            return
        with contextlib.suppress(Exception):
            await event.answer(self._ui("toast_install"))
        await self._run_dlm_install(
            event,
            src_url,
            send_mode=False,
            back_cb=f"catalog_im_{pid}_{index}",
        )

    async def _catalog_do_export_installed(
        self, event, pid: str, index: int
    ) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            await event.answer(self._ui("expired"), alert=True)
            return
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        actual = self._find_installed_name(name)
        if not actual:
            await event.answer(self._ui("not_found"), alert=True)
            return
        file_path = self.kernel._loader.get_module_path(actual)
        if not file_path or not os.path.exists(file_path):
            await event.answer(self._ui("not_found"), alert=True)
            return
        if self._is_export_protected(file_path):
            # Alerts are plain text: strip the HTML from the shared string.
            text = self.strings(
                "module_protection_unlm", warning="⚠️", module=actual
            )
            await event.answer(re.sub(r"<[^>]+>", "", text)[:200], alert=True)
            return
        with contextlib.suppress(Exception):
            await event.answer(self._ui("toast_send"))
        code = ""
        with contextlib.suppress(Exception):
            with open(file_path, encoding="utf-8", errors="replace") as f:
                code = f.read()
        metadata = await self.kernel.get_module_metadata(code) if code else {}
        metadata = self._enrich_metadata(metadata or {}, code)
        caption = self.strings(
            "file_upload_caption",
            file=CUSTOM_EMOJI["file"],
            module_name=actual,
            prefix=self.get_prefix(),
            source_link=self._get_source_link(actual),
        )
        back_buttons = [
            [
                Button.inline(
                    self._ui("btn_to_list"),
                    f"catalog_im_{pid}_{index}".encode(),
                    style="primary",
                ),
                Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
            ]
        ]
        await self._send_file_card(
            event,
            file_path,
            actual,
            metadata,
            caption=caption,
            source_url=self._module_source_url(actual),
            copy_cmd=f"{self.get_prefix()}unlm {actual}",
            buttons=back_buttons,
        )

    async def _unload_single_module(
        self, raw_name: str, *, force_wipe: bool = False
    ) -> tuple[bool, str, bool]:
        """Unload one user module. Returns (ok, module_name_or_error, wiped)."""
        cfg = self.get_config()
        force_unload = not (cfg and cfg.get("loader_protect_system", True))
        actual_name, _ = self.kernel._loader.find_module_case_insensitive(raw_name)
        if actual_name is None:
            return False, self.strings("um_not_found", module_name=raw_name), False

        module_name = actual_name
        if module_name in self.kernel.system_modules:
            return False, self.strings("um_system_module", module_name=module_name), False

        try:
            await self.kernel.unregister_module_commands(
                module_name, force=force_unload
            )
        except PermissionError:
            return False, self.strings("um_system_module", module_name=module_name), False

        instance = self.kernel.loaded_modules.get(module_name)
        if instance and getattr(instance, "_hikka_compat", False):
            await unload_hikka_module(self.kernel, module_name)
        else:
            commands_to_remove = [
                cmd
                for cmd, owner in self.kernel.command_owners.items()
                if owner == module_name
            ]
            self.kernel._loader.remove_module_aliases(module_name, commands_to_remove)

        file_path = self.kernel._loader.get_module_path(module_name)
        if os.path.exists(file_path):
            os.remove(file_path)

        package_dir = os.path.join(self.kernel.MODULES_LOADED_DIR, module_name)
        if os.path.isdir(package_dir):
            shutil.rmtree(package_dir)

        for mod in list(sys.modules.keys()):
            if mod == module_name or mod.startswith(f"{module_name}."):
                del sys.modules[mod]

        if module_name in self.kernel.loaded_modules:
            del self.kernel.loaded_modules[module_name]

        self.kernel._module_sources.pop(module_name, None)
        wiped = False
        if force_wipe:
            await self.kernel.delete_module_config(module_name)
            wiped = True
        return True, module_name, wiped

    async def _reload_single_module(self, raw_name: str) -> tuple[bool, str, str]:
        """Reload one user module. Returns (ok, actual_name_or_raw, error_message)."""
        actual_name, _ = self.kernel._loader.find_module_case_insensitive(raw_name)
        if actual_name is None:
            return False, raw_name, "not_found"
        if actual_name in self.kernel.system_modules:
            return False, actual_name, "system"
        file_path = self.kernel._loader.get_module_path(actual_name)
        if not os.path.exists(file_path):
            return False, actual_name, "file_missing"

        cfg = self.get_config()
        force_unload = not (cfg and cfg.get("loader_protect_system", True))
        instance = self.kernel.loaded_modules.get(actual_name)
        if instance and getattr(instance, "_hikka_compat", False):
            if HIKKA_COMPAT:
                await unload_hikka_module(self.kernel, actual_name)
                await asyncio.sleep(0)
        else:
            try:
                await self.kernel.unregister_module_commands(
                    actual_name, force=force_unload
                )
            except PermissionError:
                return False, actual_name, "system"

        if actual_name in sys.modules:
            del sys.modules[actual_name]
        if actual_name in self.kernel.loaded_modules:
            del self.kernel.loaded_modules[actual_name]

        old_source = self.kernel._module_sources.get(actual_name)
        old_url = old_source.get("url") if isinstance(old_source, dict) else old_source
        result = await self.kernel.load_module_from_file(
            file_path,
            actual_name,
            False,
            is_reload=True,
            source_url=old_url,
            source_repo=None,
        )
        success = bool(result and result[0])
        msg_txt = result[1] if isinstance(result, tuple) and len(result) >= 2 else ""
        self.kernel.dedupe_event_builders(reason=f"reload_inline_{actual_name}")
        self.kernel.ensure_core_message_handlers(reason=f"reload_inline_{actual_name}")
        self.kernel.ensure_registered_module_handlers(reason=f"reload_inline_{actual_name}")
        if success:
            return True, self._resolve_actual_module_name(actual_name), ""
        return False, actual_name, str(msg_txt)

    async def _catalog_do_reload(self, event, pid: str, index: int) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            await event.answer(self._ui("expired"), alert=True)
            return
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        ok, actual, err = await self._reload_single_module(name)
        if ok:
            with contextlib.suppress(Exception):
                await event.answer(self._ui("toast_reloaded", name=actual))
            await self._render_screen(
                event, await self._catalog_installed_card(event, pid, index)
            )
        else:
            with contextlib.suppress(Exception):
                await event.answer(f"{self._label('error')}: {err[:120]}", alert=True)

    async def _catalog_do_unload(
        self, event, pid: str, index: int, *, wipe: bool = False
    ) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        payload = self.kernel._inline._session_get(f"catalog_pg:{pid}")
        items = (payload or {}).get("items") or []
        if not payload or index < 0 or index >= len(items):
            await event.answer(self._ui("expired"), alert=True)
            return
        item = items[index]
        name = item[1] if isinstance(item, (tuple, list)) else str(item)
        ok, res_name, wiped = await self._unload_single_module(name, force_wipe=wipe)
        await self.kernel.save_module_sources()
        if ok:
            with contextlib.suppress(Exception):
                await event.answer(self._ui("toast_unloaded", name=res_name))
            back = payload.get("back") or "catalog_inst_1"
            screen = await self._handle_catalog(event, back)
            note = self._ui("um_wiped") if wiped else self._ui("toast_unloaded", name=res_name)
            banner = f"{CUSTOM_EMOJI['success']} <b>{html.escape(note)}</b>"
            new_rich = f"<blockquote>{banner}</blockquote>\n{screen.rich}" if screen.rich else None
            await self._render_screen(
                event, _Screen(f"{banner}\n{screen[0]}", screen[1], rich=new_rich)
            )
        else:
            with contextlib.suppress(Exception):
                await event.answer(re.sub(r"<[^>]+>", "", res_name)[:180], alert=True)

    async def _catalog_do_reload_all(self, event) -> None:
        if not await self._is_owner(event):
            await event.answer(self._ui("no_access"), alert=True)
            return
        modules = self._user_installed_modules()
        ok_list: list[str] = []
        fail_list: list[str] = []
        for mod in modules:
            ok, actual, _err = await self._reload_single_module(mod)
            if ok:
                ok_list.append(actual)
            else:
                fail_list.append(mod)
        summary_rows = [
            [html.escape(self._ui("reload_done")), f"✔ <code>{len(ok_list)}</code>"],
        ]
        if fail_list:
            summary_rows.append(
                [html.escape(self._ui("reload_failed")), f"✖ <code>{len(fail_list)}</code>"]
            )
        rich_parts = [
            _rich_head(
                CUSTOM_EMOJI["success"] if not fail_list else CUSTOM_EMOJI["warning"],
                ("Loader", "primary"),
                (self._ui("reload_title"), "success" if not fail_list else "danger"),
                (f"✓ {len(ok_list)}", "success"),
            ),
            _rich_table(summary_rows, aligns=["left", "right"]),
        ]
        if fail_list:
            failed_html = "<br>".join(f"<code>{html.escape(m)}</code>" for m in fail_list[:15])
            rich_parts.append(
                f"<details><summary><b>{html.escape(self._ui('reload_failed'))}</b> "
                f"{_rich_badge(len(fail_list), 'danger')}</summary><blockquote>{failed_html}</blockquote></details>"
            )
        classic = (
            f"{CUSTOM_EMOJI['success']} <b>{self._ui('reload_done')}:</b> <code>{len(ok_list)}</code>"
            + (
                f"\n{CUSTOM_EMOJI['warning']} <b>{self._ui('reload_failed')}:</b> "
                + ", ".join(f"<code>{html.escape(m)}</code>" for m in fail_list[:10])
                if fail_list
                else ""
            )
        )
        buttons = [
            [
                Button.inline(self._ui("btn_installed"), b"catalog_inst_1", style="primary"),
                Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
            ]
        ]
        await self._render_screen(event, _Screen(classic, buttons, rich="\n".join(rich_parts)))

    async def _catalog_install_input(
        self, event, text: str, data: dict | None = None
    ) -> None:
        target = (data or {}).get("event") or event
        query = (text or "").strip()
        if not query:
            return
        await self._run_dlm_install(target, query, back_cb="catalog_main")

    async def _catalog_search_input(
        self, event, text: str, data: dict | None = None
    ) -> None:
        data = data or {}
        target = data.get("event") or event
        query = (text or "").strip()
        if not query:
            return
        with contextlib.suppress(Exception):
            await target.edit(CUSTOM_EMOJI["loading"], parse_mode="html")
        session_id = uuid.uuid4().hex[:8]
        self.kernel._inline._session_put(
            f"catalog_search:{session_id}",
            {
                "query": query,
                "scope": data.get("scope") or "repo",
                "repo_index": int(data.get("repo_index") or 0),
            },
            ttl=300,
        )
        screen = await self._handle_catalog_search(target, session_id, 1)
        await self._render_screen(target, screen)

    async def _handle_catalog_search(
        self, event, session_id: str, page: int
    ) -> _Screen:
        menu_btn = [[Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary")]]
        payload = self.kernel._inline._session_get(f"catalog_search:{session_id}")
        if not payload:
            expired = self._ui("expired")
            return _Screen(expired, menu_btn)
        query = str(payload.get("query") or "").strip()
        scope = str(payload.get("scope") or "repo")
        repo_index = int(payload.get("repo_index") or 0)
        needle = query.lower()

        if scope == "inst":
            installed = self._user_installed_modules()
            found_inst = [m for m in installed if needle in m.lower()]
            per_page = 8
            total_pages = max(1, (len(found_inst) + per_page - 1) // per_page)
            page = max(1, min(page, total_pages))
            chunk_inst = found_inst[(page - 1) * per_page : page * per_page]

            head = self._ui(
                "search_head",
                query=html.escape(query),
                total=len(found_inst),
                page=page,
                pages=total_pages,
            )
            hint = self._ui("inst_hint") if chunk_inst else self._ui("search_empty")
            classic = f"{head}\n<blockquote>{hint}</blockquote>"
            rich = "\n".join(
                [
                    _rich_head(
                        CUSTOM_EMOJI["idea"],
                        ("Loader", "primary"),
                        (self._ui("inst_title"), None),
                        (query, "link"),
                        (str(len(found_inst)), "success" if found_inst else "danger"),
                    ),
                    f"<blockquote>{html.escape(hint)}</blockquote>",
                ]
            )
            back_target = f"catalog_search_{session_id}_{page}"
            pid = self._page_session(chunk_inst, back_target, kind="installed")
            buttons = self._module_rows(
                [(0, m, m) for m in chunk_inst],
                pid,
                cb_prefix="catalog_im",
                mark_installed=False,
            )
            nav = self._nav_row(page, total_pages, f"catalog_search_{session_id}")
            if nav:
                buttons.append(nav)
            buttons.append(
                [
                    Button.inline(self._ui("btn_installed"), b"catalog_inst_1", style="primary"),
                    Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
                ]
            )
            return _Screen(classic, buttons, rich=rich)

        repos = self._all_repos()
        repo_index = max(0, min(repo_index, len(repos) - 1))
        selected = (
            list(enumerate(repos)) if scope == "all" else [(repo_index, repos[repo_index])]
        )

        found: list[tuple[int, str]] = []
        for idx, repo_url in selected:
            try:
                modules = await self.kernel.get_repo_modules_list(repo_url)
                found.extend((idx, n) for n in modules if needle in n.lower())
            except Exception as exc:
                self.kernel.logger.debug("catalog search repo failed %s: %s", repo_url, exc)
        found.sort(key=lambda it: (it[1].lower(), it[0]))

        per_page = 8
        total_pages = max(1, (len(found) + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        chunk = found[(page - 1) * per_page : page * per_page]

        head = self._ui(
            "search_head",
            query=html.escape(query),
            total=len(found),
            page=page,
            pages=total_pages,
        )
        hint = self._ui("repo_hint") if chunk else self._ui("search_empty")
        classic = f"{head}\n<blockquote>{hint}</blockquote>"
        rich = "\n".join(
            [
                _rich_head(
                    CUSTOM_EMOJI["idea"],
                    ("Loader", "primary"),
                    (query, "link"),
                    (str(len(found)), "success" if found else "danger"),
                    (f"{page}/{total_pages}", None) if total_pages > 1 else ("", None),
                ),
                f"<blockquote>{html.escape(hint)}</blockquote>",
            ]
        )

        back_target = f"catalog_search_{session_id}_{page}"
        pid = self._page_session(chunk, back_target)
        multi = scope == "all" and len(repos) > 1
        buttons = self._module_rows(
            [(i, n, f"{n} · {i + 1}" if multi else n) for i, n in chunk], pid
        )
        nav = self._nav_row(page, total_pages, f"catalog_search_{session_id}")
        if nav:
            buttons.append(nav)
        buttons.append(
            [
                Button.inline(
                    self._ui("btn_catalog"),
                    f"catalog_{repo_index}_1".encode(),
                    style="primary",
                ),
                Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
            ]
        )
        return _Screen(classic, buttons, rich=rich)

    async def _catalog_inline_handler(self, event) -> None:
        try:
            query = event.text or ""
            if not query or query == "catalog":
                query = "catalog_main"

            screen = await self._handle_catalog(event, query)
            await self._answer_screen(event, self._ui("main_title"), screen)
        except Exception as e:
            logger.error(f"Oшибкa в catalog_inline_handler: {e}")

    async def _catalog_callback_handler(self, event) -> None:
        try:
            data_str = (
                event.data.decode("utf-8")
                if isinstance(event.data, bytes)
                else str(event.data)
            )
            if data_str == "catalog_noop":
                await event.answer()
                return
            if data_str == "catalog_close":
                if not await self._is_owner(event):
                    await event.answer(self._ui("no_access"), alert=True)
                    return
                with contextlib.suppress(Exception):
                    await event.answer()
                closed = self._ui("closed")
                rich = _rich_head(CUSTOM_EMOJI["folder"], ("Loader", "primary"), (closed, None))
                await self._render_screen(event, _Screen(f"{CUSTOM_EMOJI['folder']} <i>{closed}</i>", [], rich=rich))
                return
            if data_str == "catalog_rf" or data_str.startswith("catalog_rf_"):
                parts = data_str.split("_")
                page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
                await self._catalog_refresh_repos(event, page=page)
                return
            if data_str == "catalog_dra":
                await self._catalog_do_reload_all(event)
                return
            if data_str.startswith("catalog_dr_"):
                parts = data_str.split("_")
                if len(parts) >= 3 and parts[2].isdigit():
                    page = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else 1
                    await self._catalog_del_repo(event, int(parts[2]), page=page)
                    return
            if data_str.startswith("catalog_il_"):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._iload_choice_callback(event, parts[2], parts[3])
                    return
            if data_str.startswith(("catalog_i_", "catalog_s_")):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._catalog_do_install(
                        event, parts[2], int(parts[3]), send_mode=parts[1] == "s"
                    )
                    return
            if data_str.startswith("catalog_rl_"):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._catalog_do_reload(event, parts[2], int(parts[3]))
                    return
            if data_str.startswith("catalog_up_"):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._catalog_do_update_installed(event, parts[2], int(parts[3]))
                    return
            if data_str.startswith("catalog_mn_"):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._catalog_open_man(event, parts[2], int(parts[3]))
                    return
            if data_str.startswith("catalog_ex_"):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._catalog_do_export_installed(event, parts[2], int(parts[3]))
                    return
            if data_str.startswith(("catalog_du_", "catalog_dw_")):
                parts = data_str.split("_")
                if len(parts) >= 4:
                    await self._catalog_do_unload(
                        event, parts[2], int(parts[3]), wipe=(parts[1] == "dw")
                    )
                    return

            screen = await self._handle_catalog(event, data_str)
            await self._render_screen(event, screen)
        except Exception as e:
            logger.error(f"catalog callback error: {e}", exc_info=True)
            with contextlib.suppress(Exception):
                await event.answer(self._ui("error", error=str(e)[:50]), alert=True)

    async def _find_repo_matches(
        self,
        module_name: str,
        repos: list[str],
        add_log: Callable | None = None,
    ) -> list[dict]:
        matches = []
        normalized = module_name.lower()

        for i, repo in enumerate(repos):
            try:
                if add_log:
                    add_log(self.strings("log_checking_repo", index=i + 1, repo=repo))
                modules = await self.kernel.get_repo_modules_list(repo)
                if modules:
                    matched_name = None
                    for name in modules:
                        if name.lower() == normalized:
                            matched_name = name
                            break
                    if matched_name:
                        repo_name = await self.kernel.get_repo_name(repo)
                        matches.append(
                            {
                                "repo_index": i,
                                "repo_name": repo_name,
                                "module_name": matched_name,
                            }
                        )
                        if add_log:
                            add_log(self.strings["log_found_in_repo"])
                    elif add_log:
                        add_log(self.strings["log_not_found_in_repo"])
            except Exception as e:
                if add_log:
                    add_log(
                        self.strings("log_repo_error", repo=repo, error=str(e)[:100])
                    )
                await self.kernel.log_error(
                    f"Oшибкa пoиcкa мoдyля {module_name} в peпoзитopии {repo}: {e}"
                )

        return matches

    async def _open_repo_choice_form(
        self,
        event,
        module_name: str,
        send_mode: bool,
        matches: list[dict],
    ) -> bool:
        from core_inline.api.inline import make_cb_button

        session_uuid = str(uuid.uuid4())[:8]
        session_key = f"dlm:{session_uuid}"
        self.kernel._inline._session_put(
            session_key,
            {
                "module_name": module_name,
                "send_mode": send_mode,
                "user_id": event.sender_id,
                "matches": [
                    {
                        "repo_index": item["repo_index"],
                        "repo_name": item["repo_name"],
                        "module_name": item.get("module_name", module_name),
                    }
                    for item in matches
                ],
            },
            ttl=300,
        )

        buttons = []
        for item in matches:
            clean_name = re.sub(r"<[^>]+>", "", item["repo_name"])[:40]
            buttons.append(
                [
                    make_cb_button(
                        self.kernel,
                        f"{item['repo_index'] + 1}. {clean_name}",
                        self._dlm_repo_session_callback,
                        args=[session_uuid, str(item["repo_index"])],
                        ttl=300,
                    )
                ]
            )
        buttons.append(
            [
                make_cb_button(
                    self.kernel,
                    re.sub(r"<[^>]+>", "", self.strings["dlm_repo_choice_cancel"]),
                    self._dlm_repo_session_callback,
                    args=[session_uuid, "cancel"],
                    ttl=300,
                )
            ]
        )

        action_key = (
            "dlm_repo_choice_action_send"
            if send_mode
            else "dlm_repo_choice_action_install"
        )
        title = self.strings(
            "dlm_repo_choice_title",
            cloud="🧩",
            module_name=module_name,
            action=self.strings[action_key],
        )

        success = False
        if self._is_rich_mode():
            rows = [
                [f"<b>{item['repo_index'] + 1}.</b>", self._clean(item["repo_name"])]
                for item in matches
            ]
            rich = "\n".join(
                [
                    _rich_head(
                        CUSTOM_EMOJI["cloud"],
                        ("Loader", "primary"),
                        (module_name, "link"),
                        (str(len(matches)), "primary"),
                    ),
                    f"<blockquote>{html.escape(self._ui('repo_choice_hint'))}</blockquote>",
                    _rich_table(rows, aligns=["right", "left"]),
                ]
            )
            with contextlib.suppress(Exception):
                res = await self.kernel.inline.rich_form(
                    event.chat_id,
                    rich,
                    text=title,
                    buttons=buttons,
                    auto_send=True,
                    ttl=300,
                    reply_to=getattr(event.message, "reply_to", None),
                )
                success = bool(res and res[0])

        if not success:
            success, _ = await self.kernel.inline_form(
                event.chat_id,
                title=title,
                buttons=buttons,
                auto_send=True,
                ttl=300,
                reply_to=getattr(event.message, "reply_to", None),
            )

        if success:
            await event.delete()
            return True
        return False

    async def _dlm_repo_session_callback(
        self, event: events.CallbackQuery.Event, *args
    ) -> None:
        if not args:
            return

        session_uuid = args[0]
        action = args[1] if len(args) > 1 else ""
        session_key = f"dlm:{session_uuid}"
        select_data = self.kernel._inline._session_get(session_key, pop=True)

        if not select_data:
            await event.answer(self.strings["dlm_repo_choice_expired"], alert=True)
            return

        if action == "cancel":
            await event.edit(
                self.strings["dlm_repo_choice_cancelled"], parse_mode="html"
            )
            return

        if select_data.get("user_id") != event.sender_id:
            await event.answer(self.strings["dlm_repo_choice_expired"], alert=True)
            return

        repo_index = int(action)

        correct_name = select_data["module_name"]
        for m in select_data.get("matches", []):
            if m.get("repo_index") == repo_index:
                correct_name = m.get("module_name", select_data["module_name"])
                break

        await self._run_dlm_install(
            event,
            correct_name,
            send_mode=select_data.get("send_mode", False),
            repo_index=repo_index,
        )

    async def _run_dlm_install(
        self,
        event,
        module_or_url: str,
        send_mode: bool = False,
        repo_index: int | None = None,
        preloaded_code: str | None = None,
        preloaded_repo_url: str | None = None,
        back_cb: str | None = None,
    ) -> str | None:
        is_callback = self._is_inline_callback(event)
        back_buttons = (
            [
                [
                    Button.inline(
                        self._ui("back_catalog"), back_cb.encode(), style="primary"
                    ),
                    Button.inline(self._ui("btn_menu"), b"catalog_main", style="primary"),
                ]
            ]
            if back_cb
            else None
        )
        is_url = module_or_url.startswith(
            ("http://", "https://", "raw.githubusercontent.com")
        )
        is_archive = False
        if is_url:
            if module_or_url.endswith(".py"):
                module_name = os.path.basename(module_or_url)[:-3]
            else:
                module_name = os.path.basename(module_or_url).split("?")[0]
                if "." in module_name:
                    module_name = module_name.split(".")[0]
        else:
            module_name = module_or_url
        source_file_name = module_name

        cfg = self.get_config()
        force_unload = not (cfg and cfg.get("loader_protect_system", True))
        if module_name in self.kernel.system_modules:
            await self._final(
                event,
                self.strings(
                    "system_module_install_attempt",
                    confused=CUSTOM_EMOJI["confused"],
                    module_name=module_name,
                    blocked=CUSTOM_EMOJI["blocked"],
                ),
            )
            return None

        is_update = module_name in self.kernel.loaded_modules
        is_system_target = False
        old_version = None
        if is_update:
            old_file_path = self.kernel._loader.get_module_path(module_name)
            old_version = await self.kernel._loader.get_module_version_from_file(
                old_file_path
            )

        install_log, add_log = self._make_install_log()
        old_file_backup: str | None = None
        old_file_backup_path: str | None = None
        file_path = self.kernel._loader.get_user_module_install_path(module_name)

        try:
            code = preloaded_code
            repo_url = preloaded_repo_url
            msg = None

            def target_message():
                return event

            add_log(
                self.strings(
                    "log_start",
                    action="cкaчивaниe" if send_mode else "ycтaнoвкy",
                    module_name=module_name,
                )
            )
            add_log(
                self.strings("log_mode", mode="oтпpaвкa" if send_mode else "ycтaнoвкa")
            )
            add_log(
                self.strings("log_type", type="URL" if is_url else "из peпoзитopия")
            )

            if is_url:
                is_archive = self.kernel._loader.is_archive_url(module_or_url)

                if is_archive:
                    add_log(self.strings("log_download_url", url=module_or_url))
                    add_log("Detected archive file, using archive installer")

                    success, msg_txt, extra = (
                        await self.kernel._loader.install_from_archive(
                            module_or_url, module_name
                        )
                    )

                    if success:
                        add_log(f"Archive install success: {msg_txt}")
                        loaded_list = (
                            extra.get("loaded", []) if isinstance(extra, dict) else []
                        )
                        if len(loaded_list) > 1:
                            display_name = f"{len(loaded_list)} мoдyлeй"
                            desc = "archive pack"
                        else:
                            display_name = module_name
                            desc = self._module_description(None)

                        await self._final(
                            event,
                            self.strings(
                                "module_loaded",
                                success=CUSTOM_EMOJI["success"],
                                module_name=display_name,
                                emoji=CUSTOM_EMOJI["idea"],
                                idea=CUSTOM_EMOJI["idea"],
                                description=desc,
                                version="1.0.0",
                                emoji_author=CUSTOM_EMOJI["author"],
                                author="unknown",
                                commands_list="",
                                source_link="",
                            ),
                        )
                        return
                    else:
                        add_log(f"Archive install failed: {msg_txt}")
                        await self._final(
                            event,
                            self.strings(
                                "module_not_found_repos",
                                warning=CUSTOM_EMOJI["warning"],
                                module_name=msg_txt,
                            ),
                        )
                        return

                try:
                    add_log(self.strings("log_download_url", url=module_or_url))
                    valid_url, url_error = validate_remote_url(module_or_url)
                    if not valid_url:
                        await self._final(
                            msg or event,
                            self.strings(
                                "url_exception",
                                warning=CUSTOM_EMOJI["warning"],
                                error=url_error[:100],
                            ),
                        )
                        return
                    async with aiohttp.ClientSession() as session:
                        async with session.get(module_or_url) as resp:
                            if resp.status == 200:
                                code = await resp.text()
                                add_log(
                                    self.strings(
                                        "log_download_success", status=resp.status
                                    )
                                )
                            else:
                                add_log(
                                    self.strings(
                                        "log_download_failed", status=resp.status
                                    )
                                )
                                await self._final(
                                    msg or event,
                                    self.strings(
                                        "url_download_error",
                                        warning=CUSTOM_EMOJI["warning"],
                                        status=resp.status,
                                    ),
                                )
                                return
                except Exception as e:
                    add_log(self.strings("log_download_exception", error=str(e)))
                    await self.kernel.handle_error(
                        e, source="install_for_url", event=event
                    )
                    await self._final(
                        event,
                        self.strings(
                            "url_exception",
                            warning=CUSTOM_EMOJI["warning"],
                            error=str(e)[:100],
                        ),
                    )
                    return

            elif code is None:
                repos = [self.kernel.default_repo, *self.kernel.repositories]
                add_log(self.strings("log_checking_repos", count=len(repos)))

                if repo_index is not None and 0 <= repo_index < len(repos):
                    repo_url = repos[repo_index]
                    add_log(self.strings("log_using_repo", repo=repo_url))
                    code = await self.kernel.download_module_from_repo(
                        repo_url, module_name
                    )
                    add_log(
                        self.strings["log_found_in_repo"]
                        if code
                        else self.strings["log_not_found_in_repo"]
                    )
                else:
                    for i, repo in enumerate(repos):
                        try:
                            add_log(
                                self.strings(
                                    "log_checking_repo", index=i + 1, repo=repo
                                )
                            )
                            code = await self.kernel.download_module_from_repo(
                                repo, module_name
                            )
                            if code:
                                repo_url = repo
                                add_log(self.strings["log_found_in_repo"])
                                break
                            else:
                                add_log(self.strings["log_not_found_in_repo"])
                        except Exception as e:
                            add_log(
                                self.strings(
                                    "log_repo_error", repo=repo, error=str(e)[:100]
                                )
                            )
                            await self.kernel.log_error(
                                f"Oшибкa cкaчивaния мoдyля {module_name} из {repo}: {e}"
                            )

            if not code:
                await self._final(
                    event,
                    self.strings(
                        "module_not_found_repos",
                        warning=CUSTOM_EMOJI["warning"],
                        module_name=module_name,
                    ),
                )
                return

            metadata = await self.kernel.get_module_metadata(code)
            metadata = self._enrich_metadata(metadata, code)
            add_log(self.strings["log_getting_metadata"])
            add_log(self.strings("log_author", author=metadata["author"]))
            add_log(self.strings("log_version", version=metadata["version"]))
            add_log(
                self.strings(
                    "log_description", description=self._module_description(metadata)
                )
            )

            if metadata.get("is_class_style") and metadata.get("class_name"):
                class_name = metadata["class_name"]
                if class_name in self.kernel.system_modules:
                    await self._final(
                        event,
                        self.strings(
                            "system_module_install_attempt",
                            confused=CUSTOM_EMOJI["confused"],
                            module_name=class_name,
                            blocked=CUSTOM_EMOJI["blocked"],
                        ),
                    )
                    return

            if send_mode:
                action = self.strings(
                    "downloading_module", download=CUSTOM_EMOJI["download"]
                )
            else:
                if is_update:
                    new_version = metadata["version"]
                    self.kernel.logger.info(
                        f"[loader] update check: {module_name} old={old_version} new={new_version}"
                    )
                    action = (
                        self.strings(
                            "updating_version",
                            reload=CUSTOM_EMOJI["loading"],
                            old_version=old_version,
                            new_version=new_version,
                        )
                        if old_version != new_version
                        else self.strings("updating", reload=CUSTOM_EMOJI["loading"])
                    )
                else:
                    action = self.strings("installing", test=CUSTOM_EMOJI["loading"])

            msg = await event.edit(
                self.strings(
                    "starting_install", action=action, module_name=module_name
                ),
                parse_mode="html",
            )

            new_class_name = metadata.get("class_name")
            for loaded_name, loaded_mod in list(self.kernel.loaded_modules.items()):
                class_instance = getattr(loaded_mod, "_class_instance", None)
                if class_instance is not None:
                    class_display_name = getattr(type(class_instance), "name", None)
                    if (
                        class_display_name == module_name
                        or class_display_name == new_class_name
                    ) and loaded_name != module_name:
                        old_file_path_cls = os.path.join(
                            self.kernel.MODULES_LOADED_DIR, f"{loaded_name}.py"
                        )
                        new_file_path_cls = os.path.join(
                            self.kernel.MODULES_LOADED_DIR, f"{module_name}.py"
                        )
                        if os.path.exists(old_file_path_cls):
                            with open(old_file_path_cls, encoding="utf-8") as f:
                                old_file_backup = f.read()
                            old_file_backup_path = old_file_path_cls
                            os.remove(old_file_path_cls)
                            self.kernel.logger.info(
                                f"[loader] Removed old file {old_file_path_cls} for class module {module_name}"
                            )
                        file_path = new_file_path_cls
                        is_update = True
                        await self.kernel.unregister_module_commands(
                            loaded_name, force=force_unload
                        )
                        break

            if send_mode:
                add_log(self.strings["log_saving_for_send"])
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(code)

                caption = self.strings(
                    "file_sent_caption",
                    file=CUSTOM_EMOJI["file"],
                    module_name=module_name,
                    idea=CUSTOM_EMOJI["idea"],
                    description=self._module_description(metadata),
                    crystal=CUSTOM_EMOJI["crystal"],
                    version=metadata["version"],
                    angel=CUSTOM_EMOJI["angel"],
                    author=metadata["author"],
                    folder=CUSTOM_EMOJI["folder"],
                    size=os.path.getsize(file_path),
                )
                await self._edit_with_emoji(
                    target_message(),
                    self.strings(
                        "sending_module",
                        upload=CUSTOM_EMOJI["upload"],
                        module_name=module_name,
                    ),
                )
                repo_label = None
                if repo_url:
                    with contextlib.suppress(Exception):
                        repo_label = self._clean(await self.kernel.get_repo_name(repo_url))
                src_url = self._full_module_source_url(
                    module_or_url if is_url else None,
                    repo_url if not is_url and repo_url else None,
                    source_file_name,
                )
                try:
                    await self._send_file_card(
                        event,
                        file_path,
                        module_name,
                        metadata,
                        caption=caption,
                        repo_name=repo_label,
                        source_url=src_url,
                        copy_cmd=f"{self.get_prefix()}dlm -send {module_name}",
                        buttons=back_buttons,
                    )
                finally:
                    add_log(self.strings["log_file_sent"])
                    if os.path.exists(file_path):
                        os.remove(file_path)
                return

            add_log(self.strings["log_install_mode"])

            dependencies = self.kernel._loader.parse_requires(code)
            if dependencies:
                add_log(self.strings("log_deps_found", deps=", ".join(dependencies)))
                deps_with_emoji = "\n".join(
                    f"{CUSTOM_EMOJI['lib']} {dep}" for dep in dependencies
                )
                await self._edit_with_emoji(
                    target_message(),
                    self.strings(
                        "installing_deps",
                        dependencies=CUSTOM_EMOJI["dependencies"],
                        deps_list=deps_with_emoji,
                    ),
                )
                await self._install_dependencies_safe(
                    dependencies,
                    add_log=add_log,
                    module_name=module_name,
                )

            if is_update:
                add_log(self.strings("log_removing_old", module_name=module_name))
                if old_file_backup is None and os.path.exists(file_path):
                    with open(file_path, encoding="utf-8") as f:
                        old_file_backup = f.read()
                    old_file_backup_path = file_path
                await self.kernel.unregister_module_commands(
                    module_name, force=force_unload
                )

            post_meta_name = None
            if code and not is_archive:
                with contextlib.suppress(Exception):
                    post_meta_name = self.kernel._loader._parse_module_name_from_code(
                        code
                    )
                if not post_meta_name:
                    post_meta_name = self._parse_name_from_comments(code)
            if not post_meta_name:
                post_meta_name = metadata.get("name") or metadata.get("class_name")
            if post_meta_name and post_meta_name != module_name:
                if post_meta_name in self.kernel.system_modules:
                    add_log(
                        self.strings(
                            "log_system_module_protected",
                            module_name=post_meta_name,
                        )
                    )
                    await self._final(
                        msg or event,
                        self.strings(
                            "system_module_install_attempt",
                            confused=CUSTOM_EMOJI["confused"],
                            module_name=post_meta_name,
                            blocked=CUSTOM_EMOJI["blocked"],
                        ),
                    )
                    return
                module_name = post_meta_name
                file_path = self.kernel._loader.get_user_module_install_path(
                    module_name
                )

            add_log(self.strings("log_saving_file", file_path=file_path))
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(code)

            add_log(self.strings["log_loading_to_kernel"])

            if is_hikka_module(code):
                add_log(self.strings["log_hikka_detected"])
                if not self._allow_hikka_modules():
                    await self._final(
                        target_message(),
                        self.strings("hikka_disabled", warning=CUSTOM_EMOJI["warning"]),
                    )
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    return
                if not HIKKA_COMPAT:
                    await self._final(
                        target_message(),
                        self.strings(
                            "hikka_no_compat", warning=CUSTOM_EMOJI["warning"]
                        ),
                    )
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    return

                ok, err, extra = await load_hikka_module(
                    self.kernel, file_path, module_name
                )
                extra = extra or {}
                conflicts = extra.get("conflicts", [])

                if ok:
                    add_log(self.strings["log_module_loaded_kernel"])
                    actual_module_name = self._resolve_actual_module_name(
                        module_name, metadata
                    )
                    lang = self.kernel.config.get("language", "ru")
                    commands, aliases_info, descriptions = (
                        self.kernel._loader.get_module_commands(
                            actual_module_name, lang
                        )
                    )
                    emoji = random.choice(RANDOM_EMOJIS)
                    commands_list = self._build_commands_list(
                        actual_module_name,
                        commands,
                        aliases_info,
                        descriptions,
                        metadata,
                        add_log,
                    )

                    conflict_text = ""
                    if conflicts:
                        conflict_text = (
                            f"\n\n⚠️ <b>Command conflicts ({len(conflicts)}):</b>\n"
                        )
                        for cf in conflicts:
                            owner = cf.get("owner") or "unknown"
                            conflict_text += f"<code>{cf['command']}</code> - registered by <code>{owner}</code>\n"

                    self.kernel.logger.info(
                        f"Hikka мoдyль {actual_module_name} ycтaнoвлeн"
                    )
                    loaded_obj = self.kernel.loaded_modules.get(actual_module_name)
                    module_type_text = self._build_module_type_text(
                        actual_module_name,
                        loaded_obj,
                        hikka_compat=True,
                        hikka_library=bool(extra.get("library")),
                    )
                    config_lookup_name = extra.get("library") or actual_module_name
                    module_config_text = self._build_module_config_text(
                        config_lookup_name,
                        loaded_obj,
                    )
                    await self._send_module_loaded(
                        msg or event,
                        metadata,
                        actual_module_name,
                        actual_module_name,
                        commands_list + conflict_text,
                        emoji,
                        module_type_text=module_type_text,
                        module_config_text=module_config_text,
                        is_update=is_update,
                        old_version=old_version,
                        is_hikka=True,
                        buttons=back_buttons,
                    )
                else:
                    add_log(self.strings("log_install_error", error=err))
                    log_text = "\n".join(install_log)
                    if not await self._rich_failed(
                        msg or event, log_text, error_summary=str(err), buttons=back_buttons
                    ):
                        await self._edit_with_emoji(
                            msg or event,
                            self.strings(
                                "install_failed",
                                blocked=CUSTOM_EMOJI["blocked"],
                                idea=CUSTOM_EMOJI["idea"],
                                log=html.escape(log_text),
                            ),
                            buttons=back_buttons,
                        )
                    self._restore_backup_and_cleanup(
                        old_file_backup, old_file_backup_path, file_path, add_log
                    )
                return

            lang = self.kernel.config.get("language", "ru")
            result = await self.kernel.load_module_from_file(
                file_path,
                module_name,
                False,
                source_url=None,
                source_repo=None,
            )

            result_tuple = result
            if len(result_tuple) >= 3:
                success, message_text, loaded_module_name = result_tuple[:3]
            elif len(result_tuple) == 2:
                success, message_text = result_tuple
                loaded_module_name = module_name
            else:
                success, _message_text, loaded_module_name = (
                    False,
                    "Unknown error",
                    module_name,
                )

            if success:
                add_log(self.strings["log_module_loaded_kernel"])
                actual_module_name = self._resolve_actual_module_name(
                    loaded_module_name, metadata
                )

                self._store_module_source(
                    actual_module_name,
                    self._full_module_source_url(
                        module_or_url if is_url else None,
                        repo_url if not is_url and repo_url else None,
                        source_file_name,
                    ),
                )

                if module_name != actual_module_name:
                    self.kernel._module_sources.pop(module_name, None)
                await self.kernel.save_module_sources()

                class_instance = getattr(
                    self.kernel.loaded_modules.get(actual_module_name),
                    "_class_instance",
                    None,
                )
                display_name = (
                    getattr(type(class_instance), "name", actual_module_name)
                    if class_instance is not None
                    else actual_module_name
                )

                commands, aliases_info, descriptions = (
                    self.kernel._loader.get_module_commands(actual_module_name, lang)
                )
                emoji = random.choice(RANDOM_EMOJIS)
                commands_list = self._build_commands_list(
                    actual_module_name,
                    commands,
                    aliases_info,
                    descriptions,
                    metadata,
                    add_log,
                )

                self.kernel.logger.info(f"Moдyль {actual_module_name} cкaчaн")
                loaded_obj = self.kernel.loaded_modules.get(
                    actual_module_name
                ) or self.kernel.system_modules.get(actual_module_name)
                module_type_text = self._build_module_type_text(
                    actual_module_name,
                    loaded_obj,
                )
                module_config_text = self._build_module_config_text(
                    actual_module_name,
                    loaded_obj,
                )
                await self._send_module_loaded(
                    event,
                    metadata,
                    actual_module_name,
                    display_name,
                    commands_list,
                    emoji,
                    source_link=self._get_source_link(actual_module_name),
                    module_type_text=module_type_text,
                    module_config_text=module_config_text,
                    is_update=is_update,
                    old_version=old_version,
                    buttons=back_buttons,
                )
            else:
                add_log(self.strings("log_install_error", error=message_text))
                self._restore_backup_and_cleanup(
                    old_file_backup, old_file_backup_path, file_path, add_log
                )
                if is_update:
                    await self._restore_module_after_failed_update(
                        module_name, is_system_target, old_file_backup_path, add_log
                    )
                log_text = "\n".join(install_log)
                if not await self._rich_failed(
                    target_message(),
                    log_text,
                    error_summary=str(message_text),
                    buttons=back_buttons,
                ):
                    await self._edit_with_emoji(
                        target_message(),
                        self.strings(
                            "install_failed",
                            blocked=CUSTOM_EMOJI["blocked"],
                            idea=CUSTOM_EMOJI["idea"],
                            log=html.escape(log_text),
                        ),
                        buttons=back_buttons,
                    )

        except CommandConflictError as e:
            add_log(self.strings("log_conflict", error=e))
            log_text = "\n".join(install_log)

            if e.conflict_type == "system":
                await self._final(
                    target_message(),
                    self.strings(
                        "conflict_system_alt",
                        shield=CUSTOM_EMOJI["shield"],
                        command=e.command,
                        log=html.escape(log_text),
                    ),
                    buttons=back_buttons,
                )
            elif e.conflict_type == "user":
                await self._final(
                    target_message(),
                    self.strings(
                        "conflict_user_alt",
                        error=CUSTOM_EMOJI["error"],
                        log=html.escape(log_text),
                    ),
                    buttons=back_buttons,
                )

            self._restore_backup_and_cleanup(
                old_file_backup, old_file_backup_path, file_path, add_log
            )
            if is_update:
                await self._restore_module_after_failed_update(
                    module_name, is_system_target, old_file_backup_path, add_log
                )

        except Exception as e:
            add_log(self.strings("log_critical", error=str(e)))
            add_log(self.strings("log_traceback", traceback=traceback.format_exc()))

            log_text = "\n".join(install_log)
            if not await self._rich_failed(
                msg or event, log_text, error_summary=str(e), buttons=back_buttons
            ):
                await self._edit_with_emoji(
                    msg or event,
                    self.strings(
                        "install_failed",
                        blocked=CUSTOM_EMOJI["blocked"],
                        idea=CUSTOM_EMOJI["idea"],
                        log=html.escape(log_text),
                    ),
                    buttons=back_buttons,
                )
            self._restore_backup_and_cleanup(
                old_file_backup, old_file_backup_path, file_path, add_log
            )
            if is_update:
                await self._restore_module_after_failed_update(
                    module_name, is_system_target, old_file_backup_path, add_log
                )
            self.kernel._module_sources.pop(module_name, None)

    def _build_commands_list(
        self,
        module_name: str,
        commands: list[str],
        aliases_info: dict,
        descriptions: dict,
        metadata: dict,
        add_log: Callable,
    ) -> str:
        commands_list = ""
        guest_commands = self._get_guest_commands_list(module_name)
        if not commands and not guest_commands:
            return commands_list

        if commands:
            add_log(self.strings("log_commands_found", count=len(commands)))

        for cmd in commands:
            cmd_desc = (
                descriptions.get(cmd)
                or (metadata or {}).get("commands", {}).get(cmd)
                or self.strings("no_cmd_desc", no_cmd=CUSTOM_EMOJI["no_cmd"])
            )
            command_line = self.strings(
                "command_line",
                crystal=CUSTOM_EMOJI["crystal"],
                prefix=self.get_prefix(),
                cmd=cmd,
                desc=cmd_desc,
            )

            if cmd in aliases_info:
                aliases = aliases_info[cmd]
                if isinstance(aliases, str):
                    aliases = [aliases]
                if aliases:
                    alias_text = ", ".join(
                        [f"<code>{self.get_prefix()}{a}</code>" for a in aliases]
                    )
                    command_line += self.strings("aliases_text", alias_text=alias_text)
                    add_log(
                        self.strings(
                            "log_aliases_found", cmd=cmd, aliases=", ".join(aliases)
                        )
                    )

            commands_list += command_line + "\n"

        inline_commands = self.kernel.get_module_inline_commands(module_name)
        if inline_commands:
            inline_emoji = '<tg-emoji emoji-id="5372981976804366741">🤖</tg-emoji>'
            bot_username = self.kernel.config.get("inline_bot_username", "bot")
            for cmd, desc in inline_commands:
                if desc:
                    commands_list += f"{inline_emoji} <code>@{bot_username} {cmd}</code> - <b>{desc}</b>\n"
                else:
                    commands_list += (
                        f"{inline_emoji} <code>@{bot_username} {cmd}</code>\n"
                    )

        if guest_commands:
            bot_username = self.kernel.config.get("inline_bot_username") or "bot"
            add_log(
                self.strings("log_guest_commands_found", count=len(guest_commands))
            )
            for cmd, desc, aliases in guest_commands:
                line = f"{CUSTOM_EMOJI['bot']} <code>@{bot_username} {cmd}</code>"
                if desc:
                    line += f" - <b>{desc}</b>"
                if aliases:
                    alias_text = ", ".join(
                        f"<code>@{bot_username} {a}</code>" for a in aliases
                    )
                    line += self.strings("aliases_text", alias_text=alias_text)
                commands_list += line + "\n"

        return commands_list

    def _get_guest_commands_list(
        self, module_name: str
    ) -> list[tuple[str, str, list[str]]]:
        """Return guest commands (``@bot <cmd>``) registered by a module."""
        register = getattr(self.kernel, "register", None)
        getter = getattr(register, "get_module_guest_commands", None)
        if not callable(getter):
            return []
        try:
            lang = self.kernel.config.get("language", "ru")
            return list(getter(module_name, lang) or [])
        except Exception as e:
            self.log.debug(f"guest commands lookup failed for {module_name}: {e}")
            return []

    def _is_export_protected(self, file_path: str) -> bool:
        """True when the module forbids export (``# scop: no_unlm`` / ``no_ml``)."""
        try:
            with open(file_path, encoding="utf-8", errors="replace") as f:
                code = f.read()
        except OSError:
            return False
        return has_scop_flag(code, "no_unlm") or has_scop_flag(code, "no_ml")

    async def _install_dependencies_safe(
        self,
        dependencies: list[str],
        *,
        add_log: Callable,
        module_name: str,
    ) -> None:
        if not dependencies:
            return
        installer = getattr(self.kernel._loader, "install_dependencies_batch", None)
        if callable(installer):
            await installer(dependencies, log_fn=add_log)
            return

        add_log(
            self.strings(
                "log_deps_installer_missing",
                fallback="install_dependencies_batch",
            )
        )
        pip_install = getattr(self.kernel._loader, "_pip_install", None)
        if not callable(pip_install):
            raise AttributeError(
                "ModuleLoader has no install_dependencies_batch or _pip_install"
            )
        for dep in dependencies:
            await pip_install(dep, module_name)

    def _build_placeholders_block(self, module_name: str) -> str:
        placeholder_docs = utils.config_placeholders(module_name)
        if not placeholder_docs:
            return ""
        return self.strings(
            "placeholders_block",
            title=self.strings("placeholders_title"),
            placeholders=placeholder_docs,
        )

    def _resolve_actual_module_name(
        self, module_name: str, metadata: dict | None = None
    ) -> str:
        if (
            module_name in self.kernel.loaded_modules
            or module_name in self.kernel.system_modules
        ):
            return module_name

        meta = metadata or {}
        for key in ("class_name", "name"):
            meta_name = meta.get(key)
            if isinstance(meta_name, str):
                if (
                    meta_name in self.kernel.loaded_modules
                    or meta_name in self.kernel.system_modules
                ):
                    return meta_name

        module_name_lower = str(module_name).lower()
        for mod_name in self.kernel.loaded_modules:
            if mod_name.lower() == module_name_lower:
                return mod_name
        for mod_name in self.kernel.system_modules:
            if mod_name.lower() == module_name_lower:
                return mod_name

        return module_name

    @staticmethod
    def _is_inline_callback(message) -> bool:
        return isinstance(message, events.CallbackQuery.Event) or bool(
            getattr(message, "inline_message_id", None)
        )

    def _rich_enabled(self, message) -> bool:
        cfg = self.get_config()
        if cfg and not cfg.get("rich_mode", True):
            return False
        if getattr(message, "guest_mode", False):
            return False
        return bool(
            getattr(message, "chat_id", None) or self._is_inline_callback(message)
        )

    def _label(self, name: str) -> str:
        custom = self.strings.get(f"rich_{name}")
        if custom:
            return str(custom)
        lang = self.kernel.config.get("language", "ru")
        table = RICH_LABELS.get(lang, RICH_LABELS["en"])
        return table[RICH_NAMES.index(name)]

    async def _send_rich(
        self, message, text: str, rich_media=None, *, buttons=None
    ) -> bool:
        if self._is_inline_callback(message) and hasattr(message, "edit_rich"):
            return await self._with_emoji_fallback(
                text,
                lambda body: message.edit_rich(body, buttons=buttons),
                log_label="Loader rich callback edit error",
            )

        async def _send_form(body: str) -> bool:
            result = await self.kernel.inline.rich_form(
                message,
                body,
                buttons=buttons,
                rich_media=rich_media,
                reply_to=getattr(message, "reply_to", None),
            )
            return bool(result and result[0])

        return await self._with_emoji_fallback(
            text, _send_form, log_label="Loader rich card error"
        )

    async def _rich_failed(
        self,
        message,
        log_text: str,
        *,
        error_summary: str | None = None,
        buttons=None,
    ) -> bool:
        if not self._rich_enabled(message):
            return False
        log_text = log_text[-3000:]
        summary = (error_summary or "").strip()
        if not summary:
            for line in reversed(log_text.splitlines()):
                cleaned = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s*", "", line).strip()
                if cleaned and any(tok in cleaned for tok in ("=X", "Error", "Exception", "✗")):
                    summary = cleaned
                    break
        parts = [
            _rich_head(
                CUSTOM_EMOJI["blocked"],
                ("Loader", "primary"),
                (self._label("install_failed"), "danger"),
            )
        ]
        if summary:
            parts.append(
                f"<blockquote>{CUSTOM_EMOJI['error']} <code>{html.escape(summary[:280])}</code></blockquote>"
            )
        lines_count = log_text.count("\n") + 1
        parts.append(
            f"<details><summary><b>{html.escape(self._label('install_log'))}</b> "
            f"{_rich_badge(lines_count)}</summary>"
            f"<pre>{html.escape(log_text)}</pre></details>"
        )
        return await self._send_rich(message, "\n".join(parts), buttons=buttons)

    def _to_rich(self, text: str) -> str:
        """Turn a classic loader message into the same card style."""
        text = text.replace("<blockquote expandable>", "<blockquote>")
        low = text.lower()
        marks = {
            "success": (self._label("done"), "success"),
            "error": (self._label("error"), "danger"),
            "blocked": (self._label("blocked"), "danger"),
            "warning": (self._label("warning"), "danger"),
            "confused": (self._label("warning"), "danger"),
        }
        state = None
        for key, mark in marks.items():
            match = re.search(r'emoji-id="(\d+)"', CUSTOM_EMOJI[key])
            if match and match.group(1) in low:
                state = mark
                break
        head = _rich_badge("Loader", "primary")
        if state:
            head += " " + _rich_badge(*state)
        parts = [f"<blockquote>{head}</blockquote>"]
        pieces = re.split(r"(<blockquote>.*?</blockquote>|<pre>.*?</pre>)", text, flags=re.S)
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            if piece.startswith("<pre>"):
                parts.append(piece)
                continue
            if piece.startswith("<blockquote>"):
                piece = piece[len("<blockquote>") : -len("</blockquote>")].strip()
            piece = piece.replace("\n", "<br>")
            parts.append(f"<blockquote>{piece}</blockquote>")
        return "\n".join(parts)

    async def _final(
        self,
        message,
        text: str,
        *,
        rich_text: str | None = None,
        buttons=None,
        **kwargs,
    ) -> bool:
        """Last message of a command: rich card, classic text as fallback."""
        if not kwargs and self._rich_enabled(message):
            body = rich_text if rich_text is not None else (self._to_rich(text) if len(text) < 8000 else None)
            if body is not None:
                if await self._send_rich(message, body, buttons=buttons):
                    return True
        if buttons is not None:
            kwargs["buttons"] = buttons
        return await self._edit_with_emoji(message, text, **kwargs)

    async def _rich_loaded(
        self,
        message,
        metadata: dict,
        module_scope: str,
        display_name: str,
        commands_list: str,
        notes: list[str],
        banner_url: str | None,
        *,
        is_update: bool = False,
        old_version: str | None = None,
        is_hikka: bool = False,
        buttons=None,
    ) -> bool:
        if not self._rich_enabled(message):
            return False
        meta = metadata or {}
        lang = self.kernel.config.get("language", "ru")
        commands, aliases_info, descriptions = (
            self.kernel._loader.get_module_commands(module_scope, lang)
        )

        def row(command: str, desc, aliases=(), style="primary") -> str:
            pills = [_rich_copy_pill(command, command, style)]
            pills.extend(_rich_copy_pill(a, a, "link") for a in aliases)
            badges = " ".join(p for p in pills if p)
            if desc:
                return f"<blockquote>{badges}<br>{_rich_br(desc)}</blockquote>"
            return f"<blockquote>{badges}</blockquote>"

        raw_prefix = self.get_prefix()
        items = []
        for cmd in commands or []:
            desc = descriptions.get(cmd) or meta.get("commands", {}).get(cmd)
            aliases = aliases_info.get(cmd) or []
            if isinstance(aliases, str):
                aliases = [aliases]
            items.append(
                row(raw_prefix + cmd, desc, [raw_prefix + a for a in aliases])
            )
        bot = self.kernel.config.get("inline_bot_username", "bot")
        for cmd, desc in self.kernel.get_module_inline_commands(module_scope) or []:
            items.append(row(f"@{bot} {cmd}", desc, style="success"))
        for cmd, desc, aliases in self._get_guest_commands_list(module_scope):
            items.append(
                row(
                    f"@{bot} {cmd}",
                    desc,
                    [f"@{bot} {a}" for a in aliases],
                    style="success",
                )
            )

        version = str(meta.get("version", "?"))
        author = str(meta.get("author", "unknown"))
        ver_changed = bool(is_update and old_version and str(old_version) != version)

        parts = []
        is_cb = self._is_inline_callback(message)
        use_banner = bool(banner_url and not is_cb)
        if use_banner:
            parts.append('<img src="tg://photo?id=banner"/>')

        crumbs: list[tuple[Any, str | None]] = [
            ("Loader", "primary"),
            (str(display_name), None),
            (
                f"v{old_version} → v{version}" if ver_changed else f"v{version}",
                "success",
            ),
        ]
        if is_update and not ver_changed:
            crumbs.append((self._ui("updated_badge"), "link"))
        if is_hikka:
            crumbs.append(("Hikka", "link"))

        parts.append(_rich_head(CUSTOM_EMOJI["success"], *crumbs))

        description = self._module_description(metadata)
        if description:
            parts.append(
                f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{_rich_br(description)}</i></blockquote>"
            )

        meta_rows = [
            [html.escape(self._ui("card_author")), f"<code>{html.escape(author)}</code>"],
            [html.escape(self._ui("card_commands")), f"<code>{len(items)}</code>"],
        ]
        has_cfg = self._module_has_config(module_scope)
        if has_cfg:
            meta_rows.append(
                [html.escape(self._ui("card_config")), f"✔ <code>{html.escape(self._ui('card_yes'))}</code>"]
            )
        parts.append(_rich_table(meta_rows, aligns=["left", "right"]))

        if items:
            opened = " open" if len(items) <= 6 else ""
            parts.append(
                f"<details{opened}><summary>{CUSTOM_EMOJI['crystal']} "
                f"<b>{html.escape(self._label('commands'))}</b> "
                f"{_rich_badge(len(items))}</summary>{''.join(items)}</details>"
            )

        conflicts = commands_list.find("<b>Command conflicts")
        if conflicts != -1:
            tail = commands_list[conflicts:].strip().replace("\n", "<br>")
            notes = [*notes, tail]
        placeholders = self._build_placeholders_block(module_scope).strip()
        if placeholders:
            notes = [*notes, placeholders.replace("\n", "<br>")]
        if notes:
            body = "".join(
                f"<blockquote>{CUSTOM_EMOJI['lib']} {note}</blockquote>"
                for note in notes
            )
            parts.append(
                f"<details><summary><b>{html.escape(self._label('details'))}</b></summary>{body}</details>"
            )

        foot: list[str] = []
        if has_cfg:
            foot.append(
                _rich_copy_pill(
                    f"{raw_prefix}config {module_scope}",
                    f"{raw_prefix}config {module_scope}",
                    "primary",
                )
            )
        foot.append(
            _rich_copy_pill(
                f"{raw_prefix}reload {module_scope}",
                f"{raw_prefix}reload {module_scope}",
                "link",
            )
        )
        foot.append(
            _rich_copy_pill(
                f"{raw_prefix}um {module_scope}",
                f"{raw_prefix}um {module_scope}",
                "danger",
            )
        )
        url = self._module_source_url(module_scope)
        if url:
            foot.append(_rich_url_pill(self._label("source"), url, "primary"))
        foot_line = " ".join(p for p in foot if p)
        if foot_line:
            parts.append(f"<p>{foot_line}</p>")

        text = "\n".join(parts)
        media = {"banner": banner_url} if use_banner else None
        if await self._send_rich(message, text, media, buttons=buttons):
            return True
        if use_banner:
            return await self._send_rich(message, "\n".join(parts[1:]), buttons=buttons)
        return False

    async def _send_module_loaded(
        self,
        message,
        metadata: dict,
        module_scope: str,
        display_name: str,
        commands_list: str,
        emoji: str,
        source_link: str = "",
        module_type_text: str = "",
        module_config_text: str = "",
        *,
        is_update: bool = False,
        old_version: str | None = None,
        is_hikka: bool = False,
        buttons=None,
    ) -> None:
        cfg = self.get_config()
        show_banners = cfg.get("loader_show_banners", False) if cfg else False
        banner_url = metadata.get("banner_url") if metadata else None

        final_msg = self.strings(
            "module_loaded",
            success=CUSTOM_EMOJI["success"],
            module_name=display_name,
            emoji=emoji,
            idea=CUSTOM_EMOJI["idea"],
            description=self._module_description(metadata),
            version=(metadata or {}).get("version", "?"),
            author=(metadata or {}).get("author", "unknown"),
            emoji_author=CUSTOM_EMOJI["author"],
            commands_list=commands_list,
            source_link=source_link,
        )
        if module_type_text:
            final_msg += (
                f"\n<blockquote>{CUSTOM_EMOJI['lib']} "
                f"<i>{html.escape(module_type_text)}</i></blockquote>"
            )
        if module_config_text:
            final_msg += (
                f"\n<blockquote>{CUSTOM_EMOJI['lib']} "
                f"<i>{html.escape(module_config_text)}</i></blockquote>"
            )
        final_msg += self._build_placeholders_block(module_scope)

        banner = None
        if show_banners and str(banner_url or "").startswith(("http://", "https://")):
            banner = banner_url
        notes = [
            html.escape(note) for note in (module_type_text, module_config_text) if note
        ]
        if await self._rich_loaded(
            message,
            metadata,
            module_scope,
            display_name,
            commands_list,
            notes,
            banner,
            is_update=is_update,
            old_version=old_version,
            is_hikka=is_hikka,
            buttons=buttons,
        ):
            return

        if (
            show_banners
            and banner_url
            and banner_url.startswith(("http://", "https://"))
            and not self._is_inline_callback(message)
        ):
            try:
                media = InputMediaWebPage(banner_url, optional=True)
                await message.edit(
                    final_msg, file=media, parse_mode="html", invert_media=True
                )
                return

            except Exception as e:
                self.log.error(f"Banner edit error: {e}")

        if buttons is not None or self._is_inline_callback(message):
            await self._edit_with_emoji(message, final_msg, buttons=buttons)
        else:
            await self.edit(message, final_msg, as_html=True)

    _INSTALLABLE_EXTS = (".py", ".zip", ".tar.gz", ".tgz", ".tar")

    @classmethod
    def _is_installable_filename(cls, file_name: str | None) -> bool:
        if not file_name or not isinstance(file_name, str):
            return False
        low = file_name.strip().lower()
        return any(low.endswith(ext) for ext in cls._INSTALLABLE_EXTS)

    async def _extract_message_module_files(self, reply: Any) -> list[dict[str, Any]]:
        if reply is None:
            return []

        messages = [reply]
        grouped_id = getattr(reply, "grouped_id", None)
        chat_id = getattr(reply, "chat_id", None)
        reply_id = getattr(reply, "id", None)
        if grouped_id is not None and chat_id is not None and isinstance(reply_id, int):
            with contextlib.suppress(Exception):
                nearby = await self.client.get_messages(
                    chat_id,
                    ids=list(range(max(1, reply_id - 10), reply_id + 11)),
                )
                album_msgs = [
                    m
                    for m in (nearby or [])
                    if m is not None and getattr(m, "grouped_id", None) == grouped_id
                ]
                if album_msgs:
                    album_msgs.sort(key=lambda m: getattr(m, "id", 0))
                    messages = album_msgs

        candidates: list[dict[str, Any]] = []
        seen_doc_ids: set[int] = set()
        for msg in messages:
            for file_obj in getattr(msg, "files", None) or ():
                doc = getattr(file_obj, "media", None)
                fname = getattr(file_obj, "name", None)
                if doc is None or not self._is_installable_filename(fname):
                    continue
                did = getattr(doc, "id", None)
                if did is not None:
                    if did in seen_doc_ids:
                        continue
                    seen_doc_ids.add(did)
                candidates.append(
                    {
                        "doc": doc,
                        "file_name": os.path.basename(fname.strip()),
                        "size": int(getattr(file_obj, "size", 0) or 0),
                    }
                )
        return candidates

    def _iload_choice_screen(
        self, session_uuid: str, files: list[dict[str, Any]], page: int = 1
    ) -> _Screen:
        per_page = 6
        total_pages = max(1, (len(files) + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        start = (page - 1) * per_page
        chunk = files[start : start + per_page]

        rows: list[list[str]] = []
        classic_lines: list[str] = []
        buttons: list[list[Any]] = []

        for offset, item in enumerate(chunk):
            idx = start + offset
            fname = item["file_name"]
            size_kb = item.get("size", 0) / 1024
            size_str = f"{size_kb:.1f} KB" if item.get("size", 0) else "—"
            rows.append(
                [
                    f"<b>{idx + 1}.</b> <code>{html.escape(fname)}</code>",
                    f"<code>{size_str}</code>",
                ]
            )
            classic_lines.append(
                f"<b>{idx + 1}.</b> <code>{html.escape(fname)}</code> · <i>{size_str}</i>"
            )
            btn_name = fname if len(fname) <= 28 else fname[:27] + "…"
            buttons.append(
                [
                    Button.inline(
                        f"{idx + 1}. {btn_name}",
                        f"catalog_il_{session_uuid}_{idx}".encode(),
                        style="primary",
                    )
                ]
            )

        if total_pages > 1:
            noop = b"catalog_noop"
            prev_btn = (
                Button.inline(
                    "‹",
                    f"catalog_il_{session_uuid}_p{page - 1}".encode(),
                    style="primary",
                )
                if page > 1
                else Button.inline("·", noop)
            )
            next_btn = (
                Button.inline(
                    "›",
                    f"catalog_il_{session_uuid}_p{page + 1}".encode(),
                    style="primary",
                )
                if page < total_pages
                else Button.inline("·", noop)
            )
            buttons.append(
                [prev_btn, Button.inline(f"{page}/{total_pages}", noop), next_btn]
            )

        buttons.append(
            [
                Button.inline(
                    self._ui("btn_cancel"),
                    f"catalog_il_{session_uuid}_cancel".encode(),
                    style="danger",
                )
            ]
        )

        hint = self._ui("iload_pick_hint")
        classic = (
            f"{CUSTOM_EMOJI['file']} <b>{self._ui('iload_pick_title')}</b> · <i>{len(files)}</i>\n"
            f"<blockquote>{html.escape(hint)}\n" + "\n".join(classic_lines) + "</blockquote>"
        )
        rich = "\n".join(
            [
                _rich_head(
                    CUSTOM_EMOJI["file"],
                    ("Loader", "primary"),
                    (self._ui("iload_pick_title"), None),
                    (str(len(files)), "link"),
                    (f"{page}/{total_pages}", None) if total_pages > 1 else ("", None),
                ),
                f"<blockquote>{html.escape(hint)}</blockquote>",
                _rich_table(
                    rows,
                    header=[
                        html.escape(self._ui("iload_col_file")),
                        html.escape(self._ui("iload_col_size")),
                    ],
                    aligns=["left", "right"],
                ),
            ]
        )
        return _Screen(classic, buttons, rich=rich)

    async def _open_iload_choice_form(
        self, event, files: list[dict[str, Any]]
    ) -> bool:
        session_uuid = uuid.uuid4().hex[:8]
        self.kernel._inline._session_put(
            f"iload:{session_uuid}",
            {"user_id": event.sender_id, "files": files},
            ttl=300,
        )
        screen = self._iload_choice_screen(session_uuid, files, page=1)
        success = False

        if self._rich_enabled(event) and screen.rich:
            fallback_text = await self._prep_emoji(screen[0], plain=True)

            async def _send_choice(body: str) -> bool:
                res = await self.kernel.inline.rich_form(
                    event.chat_id,
                    body,
                    text=fallback_text,
                    buttons=screen[1],
                    auto_send=True,
                    ttl=300,
                    reply_to=getattr(event.message, "reply_to", None),
                )
                return bool(res and res[0])

            success = await self._with_emoji_fallback(
                screen.rich, _send_choice, log_label="loader: iload rich choice form failed"
            )

        if not success:
            with contextlib.suppress(Exception):
                ok, _ = await self.kernel.inline_form(
                    event.chat_id,
                    title=await self._prep_emoji(screen[0], plain=True),
                    buttons=screen[1],
                    auto_send=True,
                    ttl=300,
                    reply_to=getattr(event.message, "reply_to", None),
                )
                success = bool(ok)

        if success:
            with contextlib.suppress(Exception):
                await event.delete()
            return True
        return False

    async def _iload_choice_callback(
        self, event, session_uuid: str, action: str
    ) -> None:
        session_key = f"iload:{session_uuid}"
        payload = self.kernel._inline._session_get(session_key)
        if not payload:
            await event.answer(self._ui("expired"), alert=True)
            return
        if payload.get("user_id") != event.sender_id:
            await event.answer(self._ui("no_access"), alert=True)
            return

        if action == "cancel":
            self.kernel._inline._session_get(session_key, pop=True)
            with contextlib.suppress(Exception):
                await event.answer()
            cancelled = self._ui("iload_pick_cancelled")
            rich = _rich_head(
                CUSTOM_EMOJI["file"], ("Loader", "primary"), (cancelled, None)
            )
            await self._render_screen(
                event, _Screen(f"{CUSTOM_EMOJI['file']} <i>{cancelled}</i>", [], rich=rich)
            )
            return

        files = payload.get("files") or []
        if action.startswith("p") and action[1:].isdigit():
            with contextlib.suppress(Exception):
                await event.answer()
            screen = self._iload_choice_screen(session_uuid, files, page=int(action[1:]))
            await self._render_screen(event, screen)
            return

        if not action.isdigit():
            await event.answer()
            return

        idx = int(action)
        if idx < 0 or idx >= len(files):
            await event.answer(self._ui("expired"), alert=True)
            return

        self.kernel._inline._session_get(session_key, pop=True)
        chosen = files[idx]
        with contextlib.suppress(Exception):
            await event.answer(self._ui("toast_install"))
        await self._install_from_document(
            event,
            chosen["doc"],
            chosen["file_name"],
        )

    @command(
        "iload",
        alias=["im", "loadmod", "lm"],
        doc_en="<reply> [N] load module from reply (regular or Rich message)",
        doc_uk="<відповідь> [N] завантажити модуль з відповіді (звичайного або Rich повідомлення)",
        doc_ru="<oтвeт> [N] зaгpyзить мoдyль из oтвeтa (обычного или Rich сообщения)",
    )
    async def cmd_iload(self, event) -> None:
        if not event.is_reply:
            await self._final(
                event, self.strings("reply_to_py", warning=CUSTOM_EMOJI["warning"])
            )
            return

        reply = await event.get_reply_message()
        if not reply:
            await self._final(
                event,
                self.strings("reply_to_py", warning=CUSTOM_EMOJI["warning"]),
            )
            return

        candidates = await self._extract_message_module_files(reply)
        if not candidates:
            await self._final(
                event,
                self.strings("reply_to_py", warning=CUSTOM_EMOJI["warning"]),
            )
            return

        args = event.raw_text.split()
        if len(args) >= 2 and args[1].isdigit():
            idx = int(args[1]) - 1
            if 0 <= idx < len(candidates):
                chosen = candidates[idx]
                await self._install_from_document(
                    event,
                    chosen["doc"],
                    chosen["file_name"],
                )
                return
            await self._final(
                event,
                f"{CUSTOM_EMOJI['warning']} {self._ui('iload_bad_index', count=len(candidates))}",
            )
            return

        if len(candidates) == 1:
            chosen = candidates[0]
            await self._install_from_document(
                event,
                chosen["doc"],
                chosen["file_name"],
            )
            return

        opened = await self._open_iload_choice_form(event, candidates)
        if opened:
            return

        lines = [
            f"<b>{i + 1}.</b> <code>{html.escape(c['file_name'])}</code>"
            for i, c in enumerate(candidates)
        ]
        fallback_text = (
            f"{CUSTOM_EMOJI['file']} {self._ui('iload_pick_fallback', prefix=html.escape(self.get_prefix()))}\n"
            f"<blockquote>" + "\n".join(lines) + "</blockquote>"
        )
        await self._final(event, fallback_text)

    async def _install_from_document(
        self,
        event,
        doc_obj: Any,
        file_name: str,
    ) -> None:
        install_log, add_log = self._make_install_log()

        is_archive = file_name.lower().endswith((".zip", ".tar.gz", ".tgz", ".tar"))

        if is_archive:
            add_log(f"Detected archive file: {file_name}")

            temp_dir = os.path.join(
                self.kernel.MODULES_LOADED_DIR, "_temp_iload_archive"
            )
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)
            os.makedirs(temp_dir, exist_ok=True)

            try:

                def rollback_created_paths() -> None:
                    return None

                archive_path = os.path.join(temp_dir, file_name)
                downloaded = await self.client.download_media(
                    doc_obj, file=archive_path
                )
                if not downloaded or not os.path.exists(archive_path):
                    raise RuntimeError(f"Failed to download archive {file_name}")
                add_log(f"Archive downloaded to {archive_path}")

                with open(archive_path, "rb") as f:
                    archive_bytes = f.read()

                result = await self.kernel._loader._archive_mgr.extract(
                    archive_bytes, temp_dir
                )
                if not result.success:
                    await self._final(
                        event,
                        f"{CUSTOM_EMOJI['error']} <b>Archive extraction failed:</b> {result.error}",
                    )
                    return

                add_log(
                    f"Archive extracted, type={result.pack_type}, modules={[m.name for m in result.modules]}"
                )

                module_name = os.path.splitext(file_name)[0]
                if result.metadata and result.metadata.name:
                    module_name = result.metadata.name

                if module_name in self.kernel.system_modules:
                    await self._final(
                        event,
                        self.strings(
                            "system_module_install_attempt",
                            confused=CUSTOM_EMOJI["confused"],
                            blocked=CUSTOM_EMOJI["blocked"],
                            module_name=module_name,
                        ),
                    )
                    return

                deps = []
                if result.metadata and result.metadata.dependencies:
                    deps = result.metadata.dependencies
                    add_log(f"Archive dependencies: {deps}")
                    for dep in deps:
                        bare = re.split(r"[>=<!]", dep)[0].strip()
                        try:
                            __import__(bare.replace("-", "_"))
                        except ImportError:
                            ok, msg_txt = await self.kernel._loader.install_dependency(
                                bare
                            )
                            add_log(
                                f"Installed dependency: {dep}"
                                if ok
                                else f"Failed to install {dep}: {msg_txt}"
                            )

                target_dir = self.kernel.MODULES_LOADED_DIR
                loaded_modules: list[str] = []
                created_paths: list[str] = []
                backup_root = os.path.join(temp_dir, "_pre_update_backup")
                os.makedirs(backup_root, exist_ok=True)
                path_backups: list[tuple[str, str, bool]] = []
                backed_up_paths: set[str] = set()

                def backup_existing_path(path: str) -> None:
                    if path in backed_up_paths or not os.path.exists(path):
                        return

                    is_dir = os.path.isdir(path)
                    backup_path = os.path.join(
                        backup_root,
                        f"{len(path_backups)}_{os.path.basename(path)}",
                    )
                    if is_dir:
                        shutil.copytree(path, backup_path)
                    else:
                        shutil.copy2(path, backup_path)

                    path_backups.append((path, backup_path, is_dir))
                    backed_up_paths.add(path)

                def rollback_created_paths() -> None:
                    for created_path in reversed(created_paths):
                        try:
                            if os.path.isdir(created_path):
                                shutil.rmtree(created_path)
                            elif os.path.exists(created_path):
                                os.remove(created_path)
                        except Exception as cleanup_err:
                            add_log(f"Cleanup failed for {created_path}: {cleanup_err}")

                    for original_path, backup_path, is_dir in path_backups:
                        try:
                            if os.path.exists(original_path):
                                if os.path.isdir(original_path):
                                    shutil.rmtree(original_path)
                                else:
                                    os.remove(original_path)
                            if is_dir:
                                shutil.copytree(backup_path, original_path)
                            else:
                                os.makedirs(
                                    os.path.dirname(original_path), exist_ok=True
                                )
                                shutil.copy2(backup_path, original_path)
                        except Exception as restore_err:
                            add_log(
                                f"Rollback failed for {original_path}: {restore_err}"
                            )

                if result.pack_type == "single":
                    main_mod = next(
                        (m for m in result.modules if m.is_main), result.modules[0]
                    )
                    source_file = os.path.join(temp_dir, main_mod.file_path)

                    with open(source_file, encoding="utf-8") as f:
                        main_code = f.read()

                    has_local_import = (
                        "from . import" in main_code or "from .lib import" in main_code
                    )

                    if has_local_import:
                        module_dir = os.path.join(target_dir, module_name)
                        backup_existing_path(module_dir)
                        if os.path.exists(module_dir):
                            shutil.rmtree(module_dir)
                        os.makedirs(module_dir, exist_ok=True)
                        created_paths.append(module_dir)

                        for root, _dirs, files in os.walk(temp_dir):
                            rel_dir = os.path.relpath(root, temp_dir)
                            if rel_dir == ".":
                                continue
                            target_subdir = os.path.join(module_dir, rel_dir)
                            os.makedirs(target_subdir, exist_ok=True)
                            for fname_item in files:
                                if fname_item.endswith(".py"):
                                    shutil.copy2(
                                        os.path.join(root, fname_item),
                                        os.path.join(target_subdir, fname_item),
                                    )

                        main_in_package = os.path.join(module_dir, "__init__.py")
                        with open(main_in_package, "w") as f:
                            content = main_code
                            content = re.sub(
                                r"from \.([^\s]+) import",
                                f"from {module_name}.\\1 import",
                                content,
                            )
                            content = re.sub(
                                r"from \. import", f"from {module_name} import", content
                            )
                            f.write(content)

                        if target_dir not in sys.path:
                            sys.path.insert(0, target_dir)

                        res = await self.kernel._loader.load_module_from_file(
                            main_in_package, module_name, False
                        )
                        success = res[0]
                        msg_txt = res[1] if len(res) >= 2 else ""
                    else:
                        target_file = os.path.join(target_dir, f"{module_name}.py")
                        backup_existing_path(target_file)
                        shutil.copy2(source_file, target_file)
                        created_paths.append(target_file)
                        res = await self.kernel._loader.load_module_from_file(
                            target_file, module_name, False
                        )
                        success = res[0]
                        msg_txt = res[1] if len(res) >= 2 else ""

                    if success:
                        actual_module_name = self._resolve_actual_module_name(
                            module_name
                        )
                        loaded_modules.append(actual_module_name)
                    else:
                        rollback_created_paths()
                        await self._final(
                            event,
                            f"{CUSTOM_EMOJI['error']} <b>Failed to load module:</b> {msg_txt}",
                        )
                        return
                else:
                    system_conflicts = [
                        mod.name
                        for mod in result.modules
                        if mod.name in self.kernel.system_modules
                    ]
                    if system_conflicts:
                        await self._final(
                            event,
                            f"{CUSTOM_EMOJI['confused']} <b>System module conflict:</b> {', '.join(system_conflicts)}",
                        )
                        return

                    failed_modules: list[str] = []
                    for mod in result.modules:
                        target_file = os.path.join(target_dir, f"{mod.name}.py")
                        source_file = os.path.join(temp_dir, mod.file_path)
                        if os.path.exists(source_file):
                            backup_existing_path(target_file)
                            shutil.copy2(source_file, target_file)
                            created_paths.append(target_file)
                            res = await self.kernel._loader.load_module_from_file(
                                target_file, mod.name, False
                            )
                            success = res[0]
                            msg_txt = res[1] if len(res) >= 2 else ""
                            if success:
                                actual_module_name = self._resolve_actual_module_name(
                                    mod.name
                                )
                                loaded_modules.append(actual_module_name)
                            else:
                                failed_modules.append(f"{mod.name}: {msg_txt}")
                                add_log(f"Failed to load {mod.name}: {msg_txt}")
                                rollback_created_paths()
                                break

                    if failed_modules:
                        await self._final(
                            event,
                            f"{CUSTOM_EMOJI['error']} <b>Failed to load module:</b> {failed_modules[0]}",
                        )
                        return

                await self.kernel.save_module_sources()

                if result.pack_type == "single":
                    code_for_meta = (
                        main_code if has_local_import else open(source_file).read()
                    )
                    metadata = await self.kernel.get_module_metadata(code_for_meta)
                    metadata = self._enrich_metadata(metadata, code_for_meta)
                else:
                    metadata = await self.kernel.get_module_metadata("")

                lang = self.kernel.config.get("language", "ru")
                commands_owner = self._resolve_actual_module_name(module_name, metadata)
                commands, aliases_info, descriptions = (
                    self.kernel._loader.get_module_commands(commands_owner, lang)
                )

                commands_list = ""
                for cmd in commands:
                    cmd_desc = (
                        descriptions.get(cmd)
                        or metadata["commands"].get(cmd)
                        or self.strings("no_cmd_desc", no_cmd=CUSTOM_EMOJI["no_cmd"])
                    )
                    commands_list += (
                        self.strings(
                            "command_line",
                            crystal=CUSTOM_EMOJI["crystal"],
                            prefix=self.get_prefix(),
                            cmd=cmd,
                            desc=cmd_desc,
                        )
                        + "\n"
                    )

                await self._final(
                    event,
                    self.strings(
                        "module_loaded",
                        success=CUSTOM_EMOJI["success"],
                        module_name=", ".join(loaded_modules),
                        emoji=CUSTOM_EMOJI["idea"],
                        idea=CUSTOM_EMOJI["idea"],
                        description=self._module_description(metadata),
                        version=metadata["version"],
                        emoji_author=CUSTOM_EMOJI["author"],
                        author=metadata.get("author", "unknown"),
                        commands_list=commands_list,
                        source_link=self._get_source_link(module_name),
                    ),
                )
                return

            except Exception as e:
                rollback_created_paths()
                await self.kernel.handle_error(
                    e, message="Archive install failed", event=event
                )
                await self._final(
                    event,
                    f"{CUSTOM_EMOJI['error']} <b>Archive install error:</b> {str(e)[:200]}",
                )
                return
            finally:
                if os.path.exists(temp_dir):
                    try:
                        shutil.rmtree(temp_dir)
                    except Exception:
                        pass

        module_name = file_name[:-3]

        cfg = self.get_config()
        force_unload = not (cfg and cfg.get("loader_protect_system", True))

        if module_name in self.kernel.system_modules:
            await self._final(
                event,
                self.strings(
                    "system_module_update_attempt",
                    confused=CUSTOM_EMOJI["confused"],
                    module_name=module_name,
                    blocked=CUSTOM_EMOJI["blocked"],
                ),
            )
            return

        is_update = module_name in self.kernel.loaded_modules

        class_instance = getattr(
            self.kernel.loaded_modules.get(module_name), "_class_instance", None
        )
        if class_instance is not None:
            existing_class_name = getattr(type(class_instance), "name", None)
            if existing_class_name:
                is_update = True
                module_name = existing_class_name

        old_version = None
        old_file_backup = None
        old_file_backup_path = None
        msg = event

        if is_update:
            old_file_path = self.kernel._loader.get_module_path(module_name)
            old_version = await self.kernel._loader.get_module_version_from_file(
                old_file_path
            )
            self.kernel.logger.info(
                f"[loader] BEFORE download - old_file={old_file_path} old_version={old_version}"
            )

        file_path = self.kernel._loader.get_user_module_install_path(module_name)

        try:
            add_log(self.strings("log_downloading", file_path=file_path))
            downloaded = await self.client.download_media(doc_obj, file=file_path)
            if not downloaded or not os.path.exists(file_path):
                raise RuntimeError(f"Failed to download file {file_name}")
            add_log(self.strings["log_downloaded"])

            with open(file_path, encoding="utf-8") as f:
                code = f.read()
            add_log(self.strings["log_file_read"])

            add_log(self.strings["log_getting_metadata"])
            metadata = await self.kernel.get_module_metadata(code)
            metadata = self._enrich_metadata(metadata, code)

            new_class_name = metadata.get("class_name")
            for loaded_name, loaded_mod in list(self.kernel.loaded_modules.items()):
                class_instance = getattr(loaded_mod, "_class_instance", None)
                if class_instance is not None:
                    class_display_name = getattr(type(class_instance), "name", None)
                    if (
                        class_display_name == module_name
                        or (
                            new_class_name is not None
                            and class_display_name == new_class_name
                        )
                    ) and loaded_name != module_name:
                        old_file_path_cls = self.kernel._loader.get_module_path(
                            loaded_name
                        )
                        if os.path.exists(old_file_path_cls):
                            with open(old_file_path_cls, encoding="utf-8") as f:
                                old_file_backup = f.read()
                            old_file_backup_path = old_file_path_cls
                            os.remove(old_file_path_cls)
                            self.kernel.logger.info(
                                f"[loader] Removed old file {old_file_path_cls} for class module {class_display_name}"
                            )
                        target_name = (
                            new_class_name or class_display_name or module_name
                        )
                        file_path = self._move_module_to_install_path(
                            file_path, target_name, add_log
                        )
                        self.kernel.logger.info(
                            f"[loader] Using path {file_path} for class module {target_name}"
                        )
                        is_update = True
                        break

            add_log(self.strings("log_author", author=metadata["author"]))
            add_log(self.strings("log_version", version=metadata["version"]))
            add_log(
                self.strings(
                    "log_description", description=self._module_description(metadata)
                )
            )

            if metadata.get("is_class_style") and metadata.get("class_name"):
                class_name = metadata["class_name"]
                if class_name in self.kernel.system_modules:
                    await self._final(
                        event,
                        self.strings(
                            "system_module_install_attempt",
                            confused=CUSTOM_EMOJI["confused"],
                            module_name=class_name,
                            blocked=CUSTOM_EMOJI["blocked"],
                        ),
                    )
                    self._restore_backup_and_cleanup(
                        old_file_backup, old_file_backup_path, file_path, add_log
                    )
                    return
                if not is_update:
                    for loaded_name, loaded_mod in list(
                        self.kernel.loaded_modules.items()
                    ):
                        class_instance = getattr(loaded_mod, "_class_instance", None)
                        if class_instance is not None:
                            existing_class = getattr(type(class_instance), "name", None)
                            if existing_class == class_name:
                                old_file_path_cls = self.kernel._loader.get_module_path(
                                    loaded_name
                                )
                                if os.path.exists(old_file_path_cls):
                                    if old_file_backup is None:
                                        with open(
                                            old_file_path_cls, encoding="utf-8"
                                        ) as f:
                                            old_file_backup = f.read()
                                        old_file_backup_path = old_file_path_cls
                                    os.remove(old_file_path_cls)
                                    self.kernel.logger.info(
                                        f"[loader] Removed old file {old_file_path_cls} for class module {class_name}"
                                    )
                                is_update = True
                                await self.kernel.unregister_module_commands(
                                    loaded_name, force=force_unload
                                )
                                self.kernel.logger.info(
                                    f"[loader] Detected update via class name match: {class_name}"
                                )
                                break

            canonical = metadata.get("name") or self._parse_name_from_comments(code)
            if canonical and canonical != module_name:
                add_log(
                    f"[iload] canonical name: {canonical!r} (uploaded as: {module_name!r})"
                )
                if canonical in self.kernel.system_modules:
                    await self._final(
                        event,
                        self.strings(
                            "system_module_install_attempt",
                            confused=CUSTOM_EMOJI["confused"],
                            module_name=canonical,
                            blocked=CUSTOM_EMOJI["blocked"],
                        ),
                    )
                    self._restore_backup_and_cleanup(
                        old_file_backup, old_file_backup_path, file_path, add_log
                    )
                    return

                old_downloaded_path = file_path
                module_name = canonical
                file_path = self._move_module_to_install_path(
                    old_downloaded_path, module_name, add_log
                )

            if is_update:
                new_version = metadata["version"]
                self.kernel.logger.info(
                    f"[loader] update check: {module_name} old={old_version} new={new_version}"
                )
                action = (
                    self.strings(
                        "updating_version",
                        reload=CUSTOM_EMOJI["loading"],
                        old_version=old_version,
                        new_version=new_version,
                    )
                    if old_version != new_version
                    else self.strings("updating", reload=CUSTOM_EMOJI["loading"])
                )
            else:
                action = self.strings("installing", test=CUSTOM_EMOJI["loading"])

            edited = await event.edit(
                self.strings("starting_install", action=action), parse_mode="html"
            )
            msg = (
                edited
                if edited is not None and not isinstance(edited, bool)
                else event
            )
            add_log(
                self.strings(
                    "log_start",
                    action="oбнoвлeниe" if is_update else "ycтaнoвкy",
                    module_name=module_name,
                )
            )
            add_log(self.strings("log_filename", filename=file_name))

            add_log(self.strings["log_checking_compatibility"])

            dependencies = self.kernel._loader.parse_requires(code)
            if dependencies:
                add_log(self.strings("log_deps_found", deps=", ".join(dependencies)))

            if is_hikka_module(code):
                add_log(self.strings["log_hikka_detected"])
                if not self._allow_hikka_modules():
                    await self._final(
                        msg,
                        self.strings("hikka_disabled", warning=CUSTOM_EMOJI["warning"]),
                    )
                    self._restore_backup_and_cleanup(
                        old_file_backup, old_file_backup_path, file_path, add_log
                    )
                    return
                if not HIKKA_COMPAT:
                    await self._final(
                        msg,
                        self.strings(
                            "hikka_no_compat", warning=CUSTOM_EMOJI["warning"]
                        ),
                    )
                    self._restore_backup_and_cleanup(
                        old_file_backup, old_file_backup_path, file_path, add_log
                    )
                    return

                await self._edit_with_emoji(
                    msg,
                    self.strings(
                        "starting_install",
                        action=self.strings("installing", test=CUSTOM_EMOJI["loading"]),
                    ),
                )

            if dependencies:
                deps_with_emoji = "\n".join(
                    f"{CUSTOM_EMOJI['lib']} {dep}" for dep in dependencies
                )
                await self._edit_with_emoji(
                    msg,
                    self.strings(
                        "installing_deps",
                        dependencies=CUSTOM_EMOJI["dependencies"],
                        deps_list=deps_with_emoji,
                    ),
                )
                await self._install_dependencies_safe(
                    dependencies,
                    add_log=add_log,
                    module_name=module_name,
                )

            if is_update:
                add_log(self.strings("log_removing_old", module_name=module_name))
                if old_file_backup is None and os.path.exists(file_path):
                    with open(file_path, encoding="utf-8") as f:
                        old_file_backup = f.read()
                    old_file_backup_path = file_path
                await self.kernel.unregister_module_commands(
                    module_name, force=force_unload
                )

            add_log(self.strings("log_loading_module", module_name=module_name))
            result = await self.kernel.load_module_from_file(
                file_path,
                module_name,
                False,
                source_url=None,
                source_repo=None,
            )
            success = result[0]
            message_text = result[1] if len(result) >= 2 else ""
            loaded_module_name = result[2] if len(result) >= 3 else module_name

            if success:
                add_log(self.strings["log_module_loaded"])
                actual_module_name = self._resolve_actual_module_name(
                    loaded_module_name, metadata
                )
                loaded_obj = self.kernel.loaded_modules.get(
                    actual_module_name
                ) or self.kernel.system_modules.get(actual_module_name)
                class_instance = getattr(loaded_obj, "_class_instance", None)
                display_name = (
                    getattr(type(class_instance), "name", actual_module_name)
                    if class_instance is not None
                    else actual_module_name
                )

                lang = self.kernel.config.get("language", "ru")
                commands, aliases_info, descriptions = (
                    self.kernel._loader.get_module_commands(actual_module_name, lang)
                )
                emoji = random.choice(RANDOM_EMOJIS)
                commands_list = self._build_commands_list(
                    actual_module_name,
                    commands,
                    aliases_info,
                    descriptions,
                    metadata,
                    add_log,
                )

                self.kernel.logger.info(f"Moдyль {display_name} ycтaнoвлeн")
                module_type_text = self._build_module_type_text(
                    actual_module_name,
                    loaded_obj,
                )
                module_config_text = self._build_module_config_text(
                    actual_module_name,
                    loaded_obj,
                )
                await self._send_module_loaded(
                    msg,
                    metadata,
                    actual_module_name,
                    display_name,
                    commands_list,
                    emoji,
                    source_link=self._get_source_link(actual_module_name),
                    module_type_text=module_type_text,
                    module_config_text=module_config_text,
                    is_update=is_update,
                    old_version=old_version,
                    is_hikka=bool(is_hikka_module(code)),
                )
            else:
                add_log(self.strings("log_install_error", error=message_text))
                log_text = "\n".join(install_log)
                if not await self._rich_failed(
                    msg, log_text, error_summary=str(message_text)
                ):
                    await self._edit_with_emoji(
                        msg,
                        self.strings(
                            "install_failed",
                            blocked=CUSTOM_EMOJI["blocked"],
                            idea=CUSTOM_EMOJI["idea"],
                            log=html.escape(log_text),
                        ),
                    )
                self._restore_backup_and_cleanup(
                    old_file_backup, old_file_backup_path, file_path, add_log
                )

        except CommandConflictError as e:
            add_log(self.strings("log_conflict", error=e))
            log_text = "\n".join(install_log)

            if e.conflict_type == "system":
                await self._final(
                    msg,
                    self.strings(
                        "conflict_system",
                        shield=CUSTOM_EMOJI["shield"],
                        prefix=self.get_prefix(),
                        command=e.command,
                        log=html.escape(log_text),
                    ),
                )
            elif e.conflict_type == "user":
                owner_module = self.kernel.command_owners.get(e.command, "unknown")
                await self._final(
                    msg,
                    self.strings(
                        "conflict_user",
                        error=CUSTOM_EMOJI["error"],
                        prefix=self.get_prefix(),
                        command=e.command,
                        owner_module=owner_module,
                        log=html.escape(log_text),
                    ),
                )
            self._restore_backup_and_cleanup(
                old_file_backup, old_file_backup_path, file_path, add_log
            )

        except Exception as e:
            add_log(self.strings("log_critical", error=str(e)))
            add_log(self.strings("log_traceback", traceback=traceback.format_exc()))
            log_text = "\n".join(install_log)
            if not await self._rich_failed(msg, log_text):
                await self._edit_with_emoji(
                    msg,
                    self.strings(
                        "install_failed",
                        blocked=CUSTOM_EMOJI["blocked"],
                        idea=CUSTOM_EMOJI["idea"],
                        log=html.escape(log_text),
                    ),
                )
            await self.kernel.handle_error(
                e, source="install_module_handler", event=event
            )
            self._restore_backup_and_cleanup(
                old_file_backup, old_file_backup_path, file_path, add_log
            )

        return None

    @command(
        "dlm",
        alias="dlmod",
        doc_en="<URL/[-send] [name]/[-list] [name/None]> download and install module from URL or repo",
        doc_uk="<URL/[-send] [name]/[-list] [name/None]> завантажити та встановити модуль з URL або репозиторію",
        doc_ru="<URL/[-send] [name]/[-list] [name/None]> cкaчaть и ycтaнoвить мoдyль из URL или peпoзитopия",
    )
    async def cmd_dlm(self, event) -> None:
        args = event.raw_text.split()

        if len(args) < 2:
            try:
                if await self._open_inline_result(event, "catalog"):
                    return
            except Exception as e:
                self.kernel.logger.error(f"Error calling inline catalog: {e}")

            await self._final(
                event,
                self.strings(
                    "dlm_usage",
                    warning=CUSTOM_EMOJI["warning"],
                    prefix=self.get_prefix(),
                ),
            )
            return

        await self._edit_with_emoji(
            event, self.strings("wait", wait=CUSTOM_EMOJI["wait"])
        )

        if args[1] == "-list":
            if len(args) == 2:
                await self._edit_with_emoji(
                    event,
                    self.strings("dlm_list_loading", loading=CUSTOM_EMOJI["loading"]),
                )
                repos = [self.kernel.default_repo, *self.kernel.repositories]
                blocks: list[str] = []
                rich_blocks: list[str] = []
                errors: list[str] = []
                total = 0

                for i, repo in enumerate(repos):
                    try:
                        modules = await self.kernel.get_repo_modules_list(repo)
                        repo_name = self._clean(await self.kernel.get_repo_name(repo))
                        if modules:
                            total += len(modules)
                            names = "  ".join(
                                f"<code>{html.escape(m)}</code>" for m in modules
                            )
                            blocks.append(
                                f"<blockquote expandable><b>{i + 1}. {repo_name}</b>"
                                f" · <i>{len(modules)}</i>\n{names}</blockquote>"
                            )
                            rich_names = "  ".join(
                                (
                                    f"<b>✓</b> <code>{html.escape(m)}</code>"
                                    if self._is_installed(m)
                                    else f"<code>{html.escape(m)}</code>"
                                )
                                for m in modules
                            )
                            opened = " open" if len(repos) == 1 and len(modules) <= 30 else ""
                            rich_blocks.append(
                                f"<details{opened}><summary><b>{i + 1}. {repo_name}</b> "
                                f"{_rich_badge(len(modules), 'link')}</summary>"
                                f"<blockquote>{rich_names}</blockquote></details>"
                            )
                        else:
                            errors.append(f"{i + 1}. {repo_name}: —")
                    except Exception as e:
                        errors.append(f"{i + 1}. {html.escape(str(repo))}: {html.escape(str(e)[:50])}")

                if blocks:
                    final_msg = (
                        f"{CUSTOM_EMOJI['folder']} <b>{self._ui('list_title')}</b>"
                        f" · <i>{total}</i>\n" + "\n".join(blocks)
                    )
                    rich_parts = [
                        _rich_head(
                            CUSTOM_EMOJI["folder"],
                            ("Loader", "primary"),
                            (self._ui("list_title"), None),
                            (str(total), "success"),
                        ),
                        *rich_blocks,
                    ]
                    if errors:
                        final_msg += (
                            f"\n{CUSTOM_EMOJI['warning']} <b>{self._ui('list_errors')}</b>\n"
                            f"<blockquote expandable>{chr(10).join(errors)}</blockquote>"
                        )
                        rich_parts.append(
                            f"<details><summary>{CUSTOM_EMOJI['warning']} "
                            f"<b>{html.escape(self._ui('list_errors'))}</b> "
                            f"{_rich_badge(len(errors), 'danger')}</summary>"
                            f"<blockquote>{'<br>'.join(errors)}</blockquote></details>"
                        )
                    rich_list = "\n".join(rich_parts)
                else:
                    final_msg = f"{CUSTOM_EMOJI['warning']} <b>{self._ui('list_failed')}</b>"
                    if errors:
                        final_msg += f"\n<blockquote expandable>{chr(10).join(errors)}</blockquote>"
                    rich_list = (
                        f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (self._label('error'), 'danger'))}\n"
                        f"<blockquote>{html.escape(self._ui('list_failed'))}</blockquote>"
                        + (
                            f"<details><summary><b>{html.escape(self._ui('list_errors'))}</b></summary>"
                            f"<blockquote>{'<br>'.join(errors)}</blockquote></details>"
                            if errors
                            else ""
                        )
                    )

                await self._final(event, final_msg, rich_text=rich_list)
                return
            else:
                module_name = args[2]
                msg = await event.edit(
                    self.strings(
                        "dlm_searching",
                        loading=CUSTOM_EMOJI["loading"],
                        module_name=module_name,
                    ),
                    parse_mode="html",
                )
                repos = [self.kernel.default_repo, *self.kernel.repositories]
                found = False

                for repo in repos:
                    try:
                        code = await self.kernel.download_module_from_repo(
                            repo, module_name
                        )
                        if code:
                            found = True
                            metadata = await self.kernel.get_module_metadata(code)
                            metadata = self._enrich_metadata(metadata, code)
                            repo_name = self._clean(await self.kernel.get_repo_name(repo))
                            size_bytes = len(code.encode("utf-8"))
                            desc = str(self._module_description(metadata) or "").strip()
                            installed = self._is_installed(module_name)
                            src_url = self._full_module_source_url(None, repo, module_name)
                            prefix = self.get_prefix()
                            crumbs: list[tuple[Any, str | None]] = [
                                ("Loader", "primary"),
                                (module_name, None),
                                (f"v{metadata['version']}", "success"),
                            ]
                            if installed:
                                crumbs.append((f"✓ {self._ui('card_installed')}", "success"))
                            if is_hikka_module(code):
                                crumbs.append(("Hikka", "link"))
                            rows = [
                                [html.escape(self._ui("card_author")), f"<code>{html.escape(str(metadata['author']))}</code>"],
                                [html.escape(self._ui("card_size")), f"<code>{size_bytes / 1024:.1f} KB</code>"],
                                [html.escape(self._ui("card_repo")), repo_name],
                            ]
                            foot_pills = [
                                _rich_copy_pill(f"{prefix}dlm {module_name}", f"{prefix}dlm {module_name}", "primary"),
                            ]
                            if src_url:
                                foot_pills.append(_rich_url_pill(self._label("source"), src_url, "link"))
                            rich_info = "\n".join(
                                [
                                    _rich_head(CUSTOM_EMOJI["file"], *crumbs),
                                    f"<blockquote>{CUSTOM_EMOJI['idea']} <i>{_rich_br(desc) if desc else html.escape(self._ui('card_no_desc'))}</i></blockquote>",
                                    _rich_table(rows, aligns=["left", "right"]),
                                    f"<p>{' '.join(p for p in foot_pills if p)}</p>",
                                ]
                            )
                            await self._final(
                                msg,
                                self.strings(
                                    "module_info",
                                    file=CUSTOM_EMOJI["file"],
                                    module_name=module_name,
                                    idea=CUSTOM_EMOJI["idea"],
                                    description=desc,
                                    crystal=CUSTOM_EMOJI["crystal"],
                                    version=metadata["version"],
                                    angel=CUSTOM_EMOJI["angel"],
                                    author=metadata["author"],
                                    folder=CUSTOM_EMOJI["folder"],
                                    size=size_bytes,
                                    cloud=CUSTOM_EMOJI["cloud"],
                                    repo=repo,
                                ),
                                rich_text=rich_info,
                            )
                            break
                    except Exception as e:
                        await self.kernel.log_error(
                            f"Oшибкa пoиcкa мoдyля {module_name} в {repo}: {e}"
                        )

                if not found:
                    await self._final(
                        msg,
                        self.strings(
                            "module_not_found",
                            warning=CUSTOM_EMOJI["warning"],
                            module_name=module_name,
                        ),
                    )
                return

        send_mode = False
        module_or_url = None
        repo_index = None

        if args[1] in ["-send", "-s", "--send"]:
            if len(args) < 3:
                await self._final(
                    event,
                    self.strings(
                        "dlm_send_usage",
                        warning=CUSTOM_EMOJI["warning"],
                        prefix=self.get_prefix(),
                    ),
                )
                return
            send_mode = True
            module_or_url = args[2]
            if len(args) > 3 and args[3].isdigit():
                repo_index = int(args[3]) - 1
        else:
            module_or_url = args[1]
            if len(args) > 2 and args[2].isdigit():
                repo_index = int(args[2]) - 1

        is_url = module_or_url.startswith(
            ("http://", "https://", "raw.githubusercontent.com")
        )

        if not is_url and repo_index is None:
            repos = [self.kernel.default_repo, *self.kernel.repositories]
            matches = await self._find_repo_matches(module_or_url, repos)

            if len(matches) > 1:
                opened = await self._open_repo_choice_form(
                    event, module_or_url, send_mode, matches
                )
                if opened:
                    return

            if len(matches) == 1:
                module_or_url = matches[0]["module_name"]
                repo_index = matches[0]["repo_index"]

        await self._run_dlm_install(
            event, module_or_url, send_mode=send_mode, repo_index=repo_index
        )

    @command(
        "um",
        alias=["unloadmod", "ulm"],
        doc_en="<n> unload module by name, -f to wipe module data",
        doc_uk="<ім'я> вивантажити модуль за ім'ям, -f для видалення даних модуля",
        doc_ru="<имя> выгpyзить мoдyль пo имeни, -f для yдaлeния дaнныx мoдyля",
    )
    async def cmd_um(self, event) -> None:
        args = self.args_raw(event)
        if not args:
            try:
                if await self._open_inline_result(event, "catalog_inst_1"):
                    return
            except Exception as e:
                self.kernel.logger.debug(f"um inline manager fallback: {e}")
            await self._final(
                event,
                self.strings(
                    "um_usage",
                    warning=CUSTOM_EMOJI["warning"],
                    prefix=self.get_prefix(),
                ),
            )
            return

        force_wipe = False
        parts = args.split()
        filtered_parts = []
        for part in parts:
            if part in ("-f", "--force"):
                force_wipe = True
            else:
                filtered_parts.append(part)
        filtered_args = " ".join(filtered_parts)
        module_names = [n.strip() for n in filtered_args.split(",") if n.strip()]

        success: list[str] = []
        wiped: list[str] = []
        failed: list[str] = []

        for raw_name in module_names:
            ok, result_val, did_wipe = await self._unload_single_module(
                raw_name, force_wipe=force_wipe
            )
            if ok:
                success.append(result_val)
                if did_wipe:
                    wiped.append(result_val)
            else:
                failed.append(result_val)

        await self.kernel.save_module_sources()

        msg_parts: list[str] = []
        rich_parts: list[str] = [
            _rich_head(
                CUSTOM_EMOJI["success"] if success and not failed else CUSTOM_EMOJI["blocked"],
                ("Loader", "primary"),
                (
                    self._ui("um_done") if success else self._ui("um_failed"),
                    "success" if success and not failed else "danger",
                ),
                (f"✓ {len(success)}", "success") if success else ("", None),
                (f"✖ {len(failed)}", "danger") if failed else ("", None),
            )
        ]
        if success:
            names = "  ".join(f"<code>{html.escape(m)}</code>" for m in success)
            msg_parts.append(
                f"{CUSTOM_EMOJI['success']} <b>{self._ui('um_done')}</b>"
                f" · <i>{len(success)}</i>\n<blockquote>{names}</blockquote>"
            )
            rich_parts.append(f"<blockquote>{CUSTOM_EMOJI['success']} {names}</blockquote>")
            if force_wipe and wiped:
                msg_parts.append(f"{CUSTOM_EMOJI['process']} <i>{self._ui('um_wiped')}</i>")
                rich_parts.append(
                    f"<blockquote>{CUSTOM_EMOJI['process']} <i>{html.escape(self._ui('um_wiped'))}</i></blockquote>"
                )
        if failed:
            msg_parts.append(
                f"{CUSTOM_EMOJI['blocked']} <b>{self._ui('um_failed')}</b>"
                f" · <i>{len(failed)}</i>\n<blockquote>{chr(10).join(failed)}</blockquote>"
            )
            rich_parts.append(
                f"<blockquote>{CUSTOM_EMOJI['blocked']} {'<br>'.join(failed)}</blockquote>"
            )

        await self._final(event, "\n".join(msg_parts), rich_text="\n".join(rich_parts))

    @command(
        "unlm",
        doc_en="<n> unload module as file",
        doc_uk="<ім'я> вивантажити модуль як файл",
        doc_ru="<имя> выгpyзить мoдyль видe фaйл",
    )
    async def cmd_unlm(self, event) -> None:
        args = event.raw_text.split()
        if len(args) < 2:
            await self._final(
                event,
                self.strings(
                    "unlm_usage",
                    warning=CUSTOM_EMOJI["warning"],
                    prefix=self.get_prefix(),
                ),
            )
            return

        module_name = args[1]
        actual_name, _ = self.kernel._loader.find_module_case_insensitive(module_name)
        if actual_name is None:
            await self._final(
                event,
                self.strings(
                    "module_not_found_um",
                    warning=CUSTOM_EMOJI["warning"],
                    module_name=module_name,
                ),
            )
            return

        module_name = actual_name
        file_path = self.kernel._loader.get_module_path(module_name)

        if not os.path.exists(file_path):
            await self._final(
                event,
                self.strings("module_file_not_found", warning=CUSTOM_EMOJI["warning"]),
            )
            return

        if self._is_export_protected(file_path):
            await self._final(
                event,
                self.strings(
                    "module_protection_unlm",
                    warning=CUSTOM_EMOJI["warning"],
                    module=module_name,
                ),
            )
            return

        await self._edit_with_emoji(
            event,
            self.strings(
                "uploading_module",
                upload=CUSTOM_EMOJI["upload"],
                module_name=module_name,
            ),
        )
        code = ""
        with contextlib.suppress(Exception):
            with open(file_path, encoding="utf-8", errors="replace") as f:
                code = f.read()
        metadata = await self.kernel.get_module_metadata(code) if code else {}
        metadata = self._enrich_metadata(metadata or {}, code)
        caption = self.strings(
            "file_upload_caption",
            file=CUSTOM_EMOJI["file"],
            module_name=module_name,
            prefix=self.get_prefix(),
            source_link=self._get_source_link(module_name),
        )
        await self._send_file_card(
            event,
            file_path,
            module_name,
            metadata,
            caption=caption,
            source_url=self._module_source_url(module_name),
            copy_cmd=f"{self.get_prefix()}iload",
        )

    @command(
        "reload",
        doc_en="<name/None> reload module(s)",
        doc_uk="<ім'я/нічого> перезавантажити модуль або модулі",
        doc_ru="<имя/нeчeгo> пepeзaгpyзить мoдyль или мoдyли",
    )
    async def cmd_reload(self, event) -> None:
        args = event.raw_text.split()
        self.kernel.dedupe_event_builders(reason="reload_command_start_precheck")
        self.kernel.ensure_core_message_handlers(reason="reload_command_start")
        self.kernel.ensure_registered_module_handlers(reason="reload_command_start")
        self.kernel.logger.debug(
            "[reload] request text=%r loaded=%r system=%r",
            event.raw_text,
            list(self.kernel.loaded_modules.keys()),
            list(self.kernel.system_modules.keys()),
        )

        if len(args) < 2:
            modules_to_reload = list(self.kernel.loaded_modules.keys())
            if not modules_to_reload:
                self.kernel.logger.debug("[reload] no-loaded-modules")
                await self._final(
                    event, self.strings("no_modules", folder=CUSTOM_EMOJI["folder"])
                )
                return

            msg = await event.edit(
                self.strings("reload_all", reload=CUSTOM_EMOJI["reload"]),
                parse_mode="html",
            )

            results: list[str] = []
            failed: list[str] = []

            cfg = self.get_config()
            force_unload = not (cfg and cfg.get("loader_protect_system", True))

            for module_name in modules_to_reload:
                self.kernel.logger.debug(
                    "[reload] reloading-from-bulk module=%r", module_name
                )

                file_path = os.path.join(
                    (
                        self.kernel.MODULES_DIR
                        if module_name in self.kernel.system_modules
                        else self.kernel.MODULES_LOADED_DIR
                    ),
                    f"{module_name}.py",
                )

                if not os.path.exists(file_path):
                    self.kernel.logger.debug(
                        "[reload] missing-file bulk module=%r file=%r",
                        module_name,
                        file_path,
                    )
                    failed.append(module_name)
                    continue

                if module_name in sys.modules:
                    del sys.modules[module_name]

                try:
                    await self.kernel.unregister_module_commands(
                        module_name, force=force_unload
                    )
                except PermissionError:
                    self.kernel.logger.debug(
                        "[reload] skipped-system-module module=%r", module_name
                    )
                    continue

                if module_name in self.kernel.loaded_modules:
                    del self.kernel.loaded_modules[module_name]

                old_source = self.kernel._module_sources.get(module_name)
                old_url = (
                    old_source.get("url")
                    if isinstance(old_source, dict)
                    else old_source
                )
                result = await self.kernel.load_module_from_file(
                    file_path,
                    module_name,
                    False,
                    is_reload=True,
                    source_url=old_url,
                    source_repo=None,
                )
                success = result[0]
                self.kernel.dedupe_event_builders(
                    reason=f"reload_bulk_after_{module_name}"
                )
                self.kernel.ensure_core_message_handlers(
                    reason=f"reload_bulk_after_{module_name}"
                )
                self.kernel.ensure_registered_module_handlers(
                    reason=f"reload_bulk_after_{module_name}"
                )

                if success:
                    actual_module_name = self._resolve_actual_module_name(module_name)
                    results.append(actual_module_name)
                else:
                    failed.append(module_name)

            success_count = len(results)
            failed_count = len(failed)

            summary_rows = [
                [html.escape(self._ui("reload_done")), f"✔ <code>{success_count}</code>"],
            ]
            if failed_count:
                summary_rows.append(
                    [html.escape(self._ui("reload_failed")), f"✖ <code>{failed_count}</code>"]
                )
            rich_reload_parts = [
                _rich_head(
                    CUSTOM_EMOJI["success"] if not failed else CUSTOM_EMOJI["warning"],
                    ("Loader", "primary"),
                    (
                        self._ui("reload_title"),
                        "success" if not failed else "danger",
                    ),
                    (f"✓ {success_count}", "success") if success_count else ("", None),
                    (f"✖ {failed_count}", "danger") if failed_count else ("", None),
                ),
                _rich_table(summary_rows, aligns=["left", "right"]),
            ]
            if failed:
                failed_html = "<br>".join(
                    f"<code>{html.escape(n)}</code>" for n in failed[:15]
                )
                if failed_count > 15:
                    failed_html += f"<br><i>+{failed_count - 15}</i>"
                rich_reload_parts.append(
                    f"<details open><summary>{CUSTOM_EMOJI['warning']} "
                    f"<b>{html.escape(self._ui('reload_failed'))}</b></summary>"
                    f"<blockquote>{failed_html}</blockquote></details>"
                )
            rich_reload = "\n".join(rich_reload_parts)

            if failed:
                failed_list = ""
                for name in failed[:10]:
                    failed_list += self.strings("failed_module", name=name)
                if failed_count > 10:
                    failed_list += self.strings("and_more", count=failed_count - 10)

                if success_count > 0:
                    await self._final(
                        msg,
                        self.strings(
                            "reload_all_partial",
                            success=CUSTOM_EMOJI["success"],
                            success_count=f"✓ {success_count}",
                            warning=CUSTOM_EMOJI["warning"],
                            failed_count=failed_count,
                            failed_list=failed_list,
                        ),
                        rich_text=rich_reload,
                    )
                else:
                    await self._final(
                        msg,
                        self.strings(
                            "reload_all_failed",
                            warning=CUSTOM_EMOJI["warning"],
                            count=failed_count,
                            failed_list=failed_list,
                        ),
                        rich_text=rich_reload,
                    )
            else:
                if success_count == 1:
                    await self._final(
                        msg,
                        self.strings(
                            "reload_all_success_one",
                            success=CUSTOM_EMOJI["success"],
                            count="1",
                            name=results[0],
                        ),
                        rich_text=rich_reload,
                    )
                else:
                    await self._final(
                        msg,
                        self.strings(
                            "reload_all_success",
                            success=CUSTOM_EMOJI["success"],
                            count=f"✓ {success_count}",
                        ),
                        rich_text=rich_reload,
                    )

            self.kernel.dedupe_event_builders(reason="reload_bulk_complete")
            self.kernel.ensure_core_message_handlers(reason="reload_bulk_complete")
            self.kernel.ensure_registered_module_handlers(reason="reload_bulk_complete")
            return

        module_name = args[1]
        actual_name, _ = self.kernel._loader.find_module_case_insensitive(module_name)
        if actual_name is None:
            self.kernel.logger.debug(
                "[reload] module-not-found requested=%r loaded=%r system=%r",
                module_name,
                list(self.kernel.loaded_modules.keys()),
                list(self.kernel.system_modules.keys()),
            )
            await self._final(
                event,
                self.strings(
                    "module_not_found_um",
                    warning=CUSTOM_EMOJI["warning"],
                    module_name=module_name,
                ),
            )
            return

        module_name = actual_name
        file_path = self.kernel._loader.get_module_path(module_name)
        is_system = module_name in self.kernel.system_modules

        if is_system:
            await self._final(
                event,
                self.strings(
                    "system_module_update_attempt",
                    confused=CUSTOM_EMOJI["confused"],
                    module_name=module_name,
                    blocked=CUSTOM_EMOJI["blocked"],
                ),
            )
            return

        if not os.path.exists(file_path):
            self.kernel.logger.debug(
                "[reload] single-missing-file module=%r file=%r system=%s",
                module_name,
                file_path,
                is_system,
            )
            await self._final(
                event,
                self.strings("module_file_not_found", warning=CUSTOM_EMOJI["warning"]),
            )
            return

        msg = await event.edit(
            self.strings(
                "reloading", reload=CUSTOM_EMOJI["reload"], module_name=module_name
            ),
            parse_mode="html",
        )
        self.kernel.logger.debug(
            "[reload] single-start module=%r system=%s file=%r",
            module_name,
            is_system,
            file_path,
        )

        try:
            with open(file_path, encoding="utf-8") as f:
                code = f.read()
            dependencies = self.kernel._loader.parse_requires(code)
        except Exception as e:
            dependencies = []
            self.kernel.logger.warning(
                "[reload] failed to parse dependencies for %s: %s", module_name, e
            )

        if dependencies:
            deps_with_emoji = "\n".join(
                f"{CUSTOM_EMOJI['lib']} {dep}" for dep in dependencies
            )
            await self._edit_with_emoji(
                msg,
                self.strings(
                    "installing_deps",
                    dependencies=CUSTOM_EMOJI["dependencies"],
                    deps_list=deps_with_emoji,
                ),
            )
            try:
                await self._install_dependencies_safe(
                    dependencies,
                    add_log=lambda _msg: None,
                    module_name=module_name,
                )
            except Exception as e:
                self.kernel.logger.error(
                    "[reload] deps install failed for %s: %s", module_name, e
                )
                if not await self._rich_failed(msg, str(e)):
                    await self._edit_with_emoji(
                        msg,
                        self.strings(
                            "install_failed",
                            blocked=CUSTOM_EMOJI["blocked"],
                            idea=CUSTOM_EMOJI["idea"],
                            log=html.escape(str(e)),
                        ),
                    )
                return

        instance = self.kernel.loaded_modules.get(
            module_name
        ) or self.kernel.system_modules.get(module_name)
        if instance and getattr(instance, "_hikka_compat", False):
            self.kernel.logger.debug(
                "[reload] single-hikka-compat module=%r", module_name
            )
            if HIKKA_COMPAT:
                await unload_hikka_module(self.kernel, module_name)
                await asyncio.sleep(0)
        else:
            cfg = self.get_config()
            force_unload = not (cfg and cfg.get("loader_protect_system", True))
            try:
                await self.kernel.unregister_module_commands(
                    module_name, force=force_unload
                )
            except PermissionError:
                await self._final(
                    msg,
                    self.strings(
                        "system_module_unload_attempt",
                        confused=CUSTOM_EMOJI["confused"],
                        blocked=CUSTOM_EMOJI["blocked"],
                        module_name=module_name,
                    ),
                )
                return

        if module_name in sys.modules:
            del sys.modules[module_name]
        if module_name in self.kernel.loaded_modules:
            del self.kernel.loaded_modules[module_name]

        result = await self.kernel.load_module_from_file(
            file_path, module_name, False, is_reload=True
        )
        success = result[0]
        message_text = result[1] if len(result) >= 2 else ""

        self.kernel.dedupe_event_builders(reason=f"reload_single_after_{module_name}")
        self.kernel.ensure_core_message_handlers(
            reason=f"reload_single_after_{module_name}"
        )
        self.kernel.ensure_registered_module_handlers(
            reason=f"reload_single_after_{module_name}"
        )

        if success:
            actual_module_name = self._resolve_actual_module_name(module_name)
            lang = self.kernel.config.get("language", "ru")
            commands, _, _ = self.kernel._loader.get_module_commands(
                actual_module_name, lang
            )
            raw_prefix = self.get_prefix()
            cmd_text = (
                f"{CUSTOM_EMOJI['crystal']} {', '.join([f'<code>{raw_prefix}{cmd}</code>' for cmd in commands])}"
                if commands
                else self.strings["no_commands"]
            )
            emoji = random.choice(RANDOM_EMOJIS)
            self.kernel.logger.info(f"Moдyль {actual_module_name} пepeзaгpyжeн")

            rich_single_parts = [
                _rich_head(
                    CUSTOM_EMOJI["success"],
                    ("Loader", "primary"),
                    (self._ui("reload_title"), None),
                    (actual_module_name, "success"),
                )
            ]
            if commands:
                cmd_pills = " ".join(
                    p
                    for p in (
                        _rich_copy_pill(raw_prefix + c, raw_prefix + c, "primary")
                        for c in commands[:20]
                    )
                    if p
                )
                rich_single_parts.append(
                    f"<blockquote>{CUSTOM_EMOJI['crystal']} {cmd_pills}</blockquote>"
                )
            else:
                rich_single_parts.append(f"<blockquote>{self.strings['no_commands']}</blockquote>")

            await self._final(
                msg,
                self.strings(
                    "reload_success",
                    success=CUSTOM_EMOJI["success"],
                    module_name=actual_module_name,
                    emoji=emoji,
                    cmd_text=cmd_text,
                ),
                rich_text="\n".join(rich_single_parts),
            )
        else:
            await self.kernel.handle_error(
                Exception(message_text), source="reload_module_handler", event=event
            )
            rich_err = (
                f"{_rich_head(CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (self._ui('reload_title'), 'danger'), (module_name, None))}\n"
                f"<blockquote>{self.strings('reload_error', warning=CUSTOM_EMOJI['warning'])}</blockquote>"
                + (
                    f"<details><summary><b>{html.escape(self._label('details'))}</b></summary>"
                    f"<pre>{html.escape(str(message_text)[:1500])}</pre></details>"
                    if message_text
                    else ""
                )
            )
            await self._final(
                msg,
                self.strings("reload_error", warning=CUSTOM_EMOJI["warning"]),
                rich_text=rich_err,
            )

    @command(
        "addrepo",
        doc_en="<URL> add module repository URL",
        doc_uk="<URL> додати URL репозиторію модулів",
        doc_ru="<URL> дoбaвить URL peпoзитopия мoдyлeй",
    )
    async def cmd_addrepo(self, event) -> None:
        args = event.raw_text.split()
        if len(args) < 2:
            await self._final(
                event,
                self.strings(
                    "addrepo_usage",
                    warning=CUSTOM_EMOJI["warning"],
                    prefix=self.get_prefix(),
                ),
            )
            return

        url = args[1].strip()
        success, message = await self.kernel.add_repository(url)
        rich = (
            f"{_rich_head(CUSTOM_EMOJI['success'] if success else CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (self._ui('repos_title'), 'success' if success else 'danger'))}\n"
            f"<blockquote><b>{html.escape(str(message))}</b><br><code>{html.escape(url)}</code></blockquote>"
        )
        await self._final(
            event,
            f"{CUSTOM_EMOJI['success'] if success else CUSTOM_EMOJI['warning']} <b>{message}</b>",
            rich_text=rich,
        )

    @command(
        "delrepo",
        doc_en="<ID> remove module repository",
        doc_uk="<ID> видалити репозиторій модулів",
        doc_ru="<ID> yдaлить peпoзитopий мoдyлeй",
    )
    async def cmd_delrepo(self, event) -> None:
        args = event.raw_text.split()
        if len(args) < 2:
            await self._final(
                event,
                self.strings(
                    "delrepo_usage",
                    warning=CUSTOM_EMOJI["warning"],
                    prefix=self.get_prefix(),
                ),
            )
            return

        success, message = await self.kernel.remove_repository(args[1])
        rich = (
            f"{_rich_head(CUSTOM_EMOJI['success'] if success else CUSTOM_EMOJI['warning'], ('Loader', 'primary'), (self._ui('repos_title'), 'success' if success else 'danger'))}\n"
            f"<blockquote><b>{html.escape(str(message))}</b></blockquote>"
        )
        await self._final(
            event,
            f"{CUSTOM_EMOJI['success'] if success else CUSTOM_EMOJI['warning']} <b>{message}</b>",
            rich_text=rich,
        )