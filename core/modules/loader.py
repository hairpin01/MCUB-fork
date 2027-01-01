# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

# author: @Hairpin00
# version: 1.1.5
# description: Module loader
import asyncio
import contextlib
import html
import inspect
import logging
import os
import random
import re
import shutil
import sys
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

import aiohttp
from telethon import Button, events
from telethon.errors.rpcerrorlist import MessageNotModifiedError
from telethon.types import InputMediaWebPage

from mcub_utils.utils.strings import Strings

if TYPE_CHECKING:
    pass

import mcub_utils.utils as utils
from core.lib.loader.module_base import ModuleBase, command
from core.lib.loader.module_config import (
    Boolean,
    ConfigValue,
    ModuleConfig,
)
from core.lib.loader.repository import validate_remote_url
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
    _OLD_MCUB_COMPAT = False

    def is_hikka_module(code):
        from core.lib.loader.hikka_compat.fake_package import (
            is_hikka_module as _is_hikka,
        )

        return _is_hikka(code)

    async def load_hikka_module(kernel, path, name):
        return False, "hikka_compat not found"

    async def unload_hikka_module(kernel, name):
        return False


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


logger = logging.getLogger("mcub.loader")

current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir in sys.path:
    sys.path.remove(parent_dir)
sys.path.insert(0, parent_dir)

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
    "bot": '<tg-emoji emoji-id="5372981976804366741">🤖</tg-emoji>',
    "wait": '<tg-emoji emoji-id="5326015457155620929">🧳</tg-emoji>',
    "link": '<tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji>',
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


class Loader(ModuleBase):
    name = "loader"
    version = "1.1.5"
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
    )

    strings: dict | Strings = {"name": "loader"}

    async def on_load(self) -> None:
        await super().on_load()

        defaults = {
            "loader_protect_system": True,
            "loader_show_banners": True,
            "loader_allow_hikka_modules": True,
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

    async def _mcub_handler(self) -> str:
        me = await self.kernel.client.get_me()
        mcub_emoji = (
            '<tg-emoji emoji-id="5470015630302287916">🔮</tg-emoji>'
            '<tg-emoji emoji-id="5469945764069280010">🔮</tg-emoji>'
            '<tg-emoji emoji-id="5469943045354984820">🔮</tg-emoji>'
            '<tg-emoji emoji-id="5469879466954098867">🔮</tg-emoji>'
            if me.premium
            else "MCUB"
        )
        return mcub_emoji

    async def _log_to_bot(self, text: str) -> None:
        if hasattr(self.kernel, "_log") and self.kernel._log:
            await self.kernel._log.log_module(text)
        elif hasattr(self.kernel, "send_log_message"):
            await self.kernel.send_log_message(f"{CUSTOM_EMOJI['crystal']} {text}")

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

    async def _send_with_emoji(self, chat_id: int | str, text: str, **kwargs) -> Any:
        try:
            if "<emoji" in text:
                text = text.replace("<emoji document_id=", "<tg-emoji emoji-id=")
                text = text.replace("</emoji>", "</tg-emoji>")
            if "<tg-emoji" in text or re.search(r"<[^>]+>", text):
                parse_mode = kwargs.pop("parse_mode", "html")
                return await self.client.send_message(
                    chat_id, text, parse_mode=parse_mode, **kwargs
                )
            else:
                return await self.client.send_message(chat_id, text, **kwargs)
        except Exception as e:
            await self.kernel.handle_error(e, message="Send with emoji failed")
            fallback = re.sub(r"<tg-emoji[^>]*>.*?</tg-emoji>", "", text)
            fallback = re.sub(r"<emoji[^>]*>.*?</emoji>", "", fallback)
            fallback = re.sub(r"<[^>]+>", "", fallback)
            return await self.client.send_message(chat_id, fallback, **kwargs)

    @staticmethod
    def _detect_module_type(module: object) -> str:
        register = getattr(module, "register", None)
        if register is None:
            return "none"
        try:
            params = list(inspect.signature(register).parameters.keys())
        except (TypeError, ValueError):
            return "unknown"
        if len(params) == 0:
            return "unknown"
        if len(params) == 1:
            param_name = params[0]
            if param_name == "kernel":
                return "new"
            if param_name == "client":
                return "old"
        return "unknown"

    # Values that kernel.get_module_metadata() emits when it cannot parse
    # a field from function-style modules (comment headers).
    _META_DEFAULTS: dict[str, set] = {
        "version": {"?.?.?", "?", "0.0.0", ""},
        "author": {"unknown", ""},
        "description": {"No description", ""},
    }

    @staticmethod
    def _parse_comment_metadata(code: str) -> dict:
        """Extract ``# key: value`` header lines from a module's source."""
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
        """
        Fill in ``metadata`` fields that the kernel left at their defaults
        by reading the module's ``# key: value`` comment headers.

        Only overwrites a field when the current value is a known default
        placeholder, so kernel-provided values are always kept.
        """
        if not code:
            return metadata

        parsed = self._parse_comment_metadata(code)
        for field, defaults in self._META_DEFAULTS.items():
            current = metadata.get(field)
            if current in defaults and field in parsed:
                metadata[field] = parsed[field]

        # description_i18n: if kernel left it empty, wrap the plain string
        if not metadata.get("description_i18n") and metadata.get("description"):
            metadata["description_i18n"] = {
                "ru": metadata["description"],
                "en": metadata["description"],
                "uk": metadata["description"],
            }

        return metadata

    @staticmethod
    def _parse_name_from_comments(code: str) -> str | None:
        """Return the ``# name: ...`` comment value, or *None* if absent."""
        m = re.search(r"^#\s*name\s*:\s*(\S+)", code, re.MULTILINE)
        return m.group(1).strip() if m else None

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

    async def _handle_catalog(self, event, query_or_data: str) -> tuple[str, list]:
        try:
            if query_or_data in {"catalog", "catalog_main"}:
                return self._catalog_main_menu(event)
            if query_or_data == "catalog_install":
                return self._catalog_install_menu(event)
            if query_or_data.startswith("catalog_search_"):
                parts = query_or_data.split("_")
                if len(parts) >= 4:
                    return await self._handle_catalog_search(
                        event, parts[2], int(parts[3])
                    )

            parts = query_or_data.split("_")

            repo_index = 0
            page = 1

            if len(parts) >= 2 and parts[1].isdigit():
                repo_index = int(parts[1])
            if len(parts) >= 3 and parts[2].isdigit():
                page = int(parts[2])

            repos = [self.kernel.default_repo, *self.kernel.repositories]

            if repo_index < 0 or repo_index >= len(repos):
                repo_index = 0

            repo_url = repos[repo_index]
            cache_key = f"catalog:{repo_url}"
            cached = self.kernel.cache.get(cache_key)

            if cached is not None:
                modules, repo_name = cached
            else:
                try:
                    modules = await self.kernel.get_repo_modules_list(repo_url)
                    repo_name = await self.kernel.get_repo_name(repo_url)
                    self.kernel.cache.set(cache_key, (modules, repo_name), ttl=300)
                except Exception:
                    modules = []
                    repo_name = repo_url.split("/")[-2] if "/" in repo_url else repo_url

            per_page = 8
            total_pages = (len(modules) + per_page - 1) // per_page if modules else 1
            page = max(1, min(page, total_pages))
            start_idx = (page - 1) * per_page
            page_modules = modules[start_idx : start_idx + per_page] if modules else []

            header = (
                self.strings("catalog_title", repo_url=repo_url)
                if repo_index == 0
                else self.strings(
                    "catalog_custom", repo_name=repo_name, repo_url=repo_url
                )
            ).strip()
            body = (
                " | ".join([f"<code>{m}</code>" for m in page_modules])
                if page_modules
                else self.strings["no_modules_catalog"]
            )
            page_text = self.strings("catalog_page", page=page, total_pages=total_pages)
            msg = f"{header}\n<blockquote>{body}</blockquote>\n<blockquote>{page_text}</blockquote>"

            buttons = []
            nav_buttons = []

            if page > 1:
                nav_buttons.append(
                    Button.inline(
                        self.strings["btn_back"],
                        f"catalog_{repo_index}_{page - 1}".encode(),
                        style="primary",
                    )
                )
            if page < total_pages:
                nav_buttons.append(
                    Button.inline(
                        self.strings["btn_next"],
                        f"catalog_{repo_index}_{page + 1}".encode(),
                        style="primary",
                    )
                )
            if nav_buttons:
                buttons.append(nav_buttons)

            if len(repos) > 1:
                buttons.append(
                    [
                        Button.inline(
                            f"{i + 1}", f"catalog_{i}_1".encode(), style="primary"
                        )
                        for i in range(len(repos))
                    ]
                )

            buttons.append(
                [
                    self.Button.input(
                        self.strings["catalog_search_repo_btn"],
                        self._catalog_search_input,
                        allow_user=getattr(event, "sender_id", None),
                        style="primary",
                        data={
                            "event": event,
                            "scope": "repo",
                            "repo_index": repo_index,
                        },
                    ),
                    self.Button.input(
                        self.strings["catalog_search_all_btn"],
                        self._catalog_search_input,
                        allow_user=getattr(event, "sender_id", None),
                        style="success",
                        data={"event": event, "scope": "all", "repo_index": repo_index},
                    ),
                ]
            )
            buttons.append(
                [
                    Button.inline(
                        self.strings["catalog_back_btn"],
                        b"catalog_main",
                        style="primary",
                    )
                ]
            )

            return msg, buttons

        except Exception as e:
            logger.error(f"Oшибкa в handle_catalog: {e}")
            import traceback

            traceback.print_exc()
            return self.strings("catalog_error", error=str(e)[:100]), []

    def _catalog_main_menu(self, event) -> tuple[str, list]:
        text = self.strings["catalog_main_menu"]
        buttons = [
            [
                Button.inline(
                    self.strings["catalog_install_btn"],
                    b"catalog_install",
                    style="success",
                )
            ],
            [
                Button.inline(
                    self.strings["catalog_open_btn"], b"catalog_0_1", style="primary"
                )
            ],
        ]
        return text, buttons

    def _catalog_install_menu(self, event) -> tuple[str, list]:
        text = self.strings["catalog_install_menu"]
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
            [
                Button.inline(
                    self.strings["catalog_back_btn"], b"catalog_main", style="primary"
                )
            ],
        ]
        return text, buttons

    async def _catalog_install_input(
        self, event, text: str, data: dict | None = None
    ) -> None:
        target = (data or {}).get("event") or event
        query = (text or "").strip()
        if not query:
            return
        await self._run_dlm_install(target, query)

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
        msg, buttons = await self._handle_catalog_search(target, session_id, 1)
        await target.edit(msg, buttons=buttons if buttons else None, parse_mode="html")

    async def _handle_catalog_search(
        self, event, session_id: str, page: int
    ) -> tuple[str, list]:
        payload = self.kernel._inline._session_get(f"catalog_search:{session_id}")
        if not payload:
            return self.strings["catalog_search_expired"], [
                [
                    Button.inline(
                        self.strings["catalog_back_btn"],
                        b"catalog_main",
                        style="primary",
                    )
                ]
            ]
        query = str(payload.get("query") or "").strip()
        scope = str(payload.get("scope") or "repo")
        repo_index = int(payload.get("repo_index") or 0)
        repos = [self.kernel.default_repo, *self.kernel.repositories]
        selected_repos = (
            list(enumerate(repos))
            if scope == "all"
            else [(repo_index, repos[max(0, min(repo_index, len(repos) - 1))])]
        )
        found: list[str] = []
        needle = query.lower()
        for _idx, repo_url in selected_repos:
            try:
                modules = await self.kernel.get_repo_modules_list(repo_url)
                found.extend(name for name in modules if needle in name.lower())
            except Exception as exc:
                self.kernel.logger.debug(
                    "catalog search repo failed %s: %s", repo_url, exc
                )
        found = sorted(dict.fromkeys(found), key=str.lower)
        per_page = 8
        total_pages = (len(found) + per_page - 1) // per_page if found else 1
        page = max(1, min(page, total_pages))
        page_modules = found[(page - 1) * per_page : page * per_page]
        body = (
            " | ".join(f"<code>{html.escape(name)}</code>" for name in page_modules)
            or self.strings["catalog_search_empty"]
        )
        msg = self.strings(
            "catalog_search_result",
            query=html.escape(query),
            body=body,
            page=self.strings("catalog_page", page=page, total_pages=total_pages),
        )
        buttons: list[list] = []
        nav = []
        if page > 1:
            nav.append(
                Button.inline(
                    self.strings["btn_back"],
                    f"catalog_search_{session_id}_{page - 1}".encode(),
                    style="primary",
                )
            )
        if page < total_pages:
            nav.append(
                Button.inline(
                    self.strings["btn_next"],
                    f"catalog_search_{session_id}_{page + 1}".encode(),
                    style="primary",
                )
            )
        if nav:
            buttons.append(nav)
        buttons.append(
            [
                Button.inline(
                    self.strings["catalog_back_btn"],
                    f"catalog_{repo_index}_1".encode(),
                    style="primary",
                )
            ]
        )
        return msg, buttons

    async def _catalog_inline_handler(self, event) -> None:
        try:
            query = event.text or ""
            if not query or query == "catalog":
                query = "catalog_main"

            msg, buttons = await self._handle_catalog(event, query)

            builder = (
                event.builder.article(
                    "Catalog", text=msg, buttons=buttons, parse_mode="html"
                )
                if buttons
                else event.builder.article("Catalog", text=msg, parse_mode="html")
            )
            await event.answer([builder])
        except Exception as e:
            logger.error(f"Oшибкa в catalog_inline_handler: {e}")

    async def _catalog_callback_handler(self, event) -> None:
        try:
            data_str = (
                event.data.decode("utf-8")
                if isinstance(event.data, bytes)
                else str(event.data)
            )
            msg, buttons = await self._handle_catalog(event, data_str)
            await event.edit(
                msg, buttons=buttons if buttons else None, parse_mode="html"
            )
        except Exception as e:
            logger.error(f"Oшибкa в catalog_callback_handler: {e}")
            await event.answer(f"Oшибкa: {str(e)[:50]}", alert=True)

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

        # Find the correct-case module name from the selected match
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
    ) -> str | None:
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
            await self._edit_with_emoji(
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

        install_log: list[str] = []

        def add_log(message: str) -> None:
            timestamp = datetime.now().strftime("%H:%M:%S")
            log_entry = f"[{timestamp}] {message}"
            install_log.append(log_entry)
            self.kernel.logger.debug(log_entry)

        # Initialize before try so except handler can safely reference them
        # even if an exception is raised early in the try block.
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

                        await self._edit_with_emoji(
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
                        await self._edit_with_emoji(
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
                        await self._edit_with_emoji(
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
                                await self._edit_with_emoji(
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
                    await self._edit_with_emoji(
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
                await self._edit_with_emoji(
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
                    await self._edit_with_emoji(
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

            # file_path, old_file_backup, old_file_backup_path are already
            # initialized before the try block - only override when needed.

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

                await self._edit_with_emoji(
                    target_message(),
                    self.strings(
                        "sending_module",
                        upload=CUSTOM_EMOJI["upload"],
                        module_name=module_name,
                    ),
                )
                await event.edit(
                    self.strings(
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
                    ),
                    file=file_path,
                    parse_mode="html",
                )
                add_log(self.strings["log_file_sent"])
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

            # Resolve # name: from code - the URL / repo filename may differ
            # from the module's canonical name in its header.
            post_meta_name = None
            try:
                if code and not is_archive:
                    post_meta_name = self.kernel._loader._parse_module_name_from_code(
                        code
                    )
            except Exception:
                pass
            # Fallback: kernel parser only handles class-style ``name = "..."``
            # attributes; function-style modules declare their name via the
            # ``# name: ...`` comment header, which we parse directly.
            if not post_meta_name and code and not is_archive:
                post_meta_name = self._parse_name_from_comments(code)
            # Also check metadata dict enriched above (covers both styles)
            if not post_meta_name:
                meta_name = metadata.get("name") or metadata.get("class_name")
                if meta_name:
                    post_meta_name = meta_name
            if post_meta_name and post_meta_name != module_name:
                # Re-check protection with the real name from # name:
                if post_meta_name in self.kernel.system_modules:
                    add_log(
                        self.strings(
                            "log_system_module_protected",
                            module_name=post_meta_name,
                        )
                    )
                    await self._edit_with_emoji(
                        msg or event,
                        self.strings(
                            "system_module_install_attempt",
                            confused=CUSTOM_EMOJI["confused"],
                            module_name=post_meta_name,
                            blocked=CUSTOM_EMOJI["blocked"],
                        ),
                    )
                    return
                # Update name & path so the rest of the flow uses the
                # canonical name (the file will be saved where it belongs)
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
                    await self._edit_with_emoji(
                        target_message(),
                        self.strings("hikka_disabled", warning=CUSTOM_EMOJI["warning"]),
                    )
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    return
                if not HIKKA_COMPAT:
                    await self._edit_with_emoji(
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
                    )
                else:
                    add_log(self.strings("log_install_error", error=err))
                    log_text = "\n".join(install_log)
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

                # Clean up stale entry that may have been saved with wrong key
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
                await self._edit_with_emoji(
                    target_message(),
                    self.strings(
                        "install_failed",
                        blocked=CUSTOM_EMOJI["blocked"],
                        idea=CUSTOM_EMOJI["idea"],
                        log=html.escape(log_text),
                    ),
                )

        except CommandConflictError as e:
            add_log(self.strings("log_conflict", error=e))
            log_text = "\n".join(install_log)

            if e.conflict_type == "system":
                await self._edit_with_emoji(
                    target_message(),
                    self.strings(
                        "conflict_system_alt",
                        shield=CUSTOM_EMOJI["shield"],
                        command=e.command,
                        log=html.escape(log_text),
                    ),
                )
            elif e.conflict_type == "user":
                await self._edit_with_emoji(
                    target_message(),
                    self.strings(
                        "conflict_user_alt",
                        error=CUSTOM_EMOJI["error"],
                        log=html.escape(log_text),
                    ),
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
            import traceback

            add_log(self.strings("log_traceback", traceback=traceback.format_exc()))

            log_text = "\n".join(install_log)
            await self._edit_with_emoji(
                msg or event,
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
            if is_update:
                await self._restore_module_after_failed_update(
                    module_name, is_system_target, old_file_backup_path, add_log
                )
            self.kernel._module_sources.pop(module_name, None)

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
                        command_line += self.strings(
                            "aliases_text", alias_text=alias_text
                        )
                        add_log(
                            self.strings(
                                "log_aliases_found", cmd=cmd, aliases=", ".join(aliases)
                            )
                        )

                commands_list += command_line + "\n"

        # Guest commands (`@bot cmd`)
        if guest_commands:
            guest_emoji = CUSTOM_EMOJI["bot"]
            bot_username = self.kernel.config.get("inline_bot_username") or "bot"
            add_log(self.strings("log_guest_commands_found", count=len(guest_commands)))
            for cmd, desc, aliases in guest_commands:
                line = f"{guest_emoji} <code>@{bot_username} {cmd}</code>"
                if desc:
                    line += f" - <b>{desc}</b>"
                if aliases:
                    alias_text = ", ".join(
                        f"<code>@{bot_username} {a}</code>" for a in aliases
                    )
                    line += self.strings("aliases_text", alias_text=alias_text)
                commands_list += line + "\n"

        # Inline commands
        inline_commands = self.kernel.get_module_inline_commands(module_name)
        if inline_commands:
            inline_emoji = CUSTOM_EMOJI["bot"]
            bot_username = self.kernel.config.get("inline_bot_username", "bot")
            for cmd, desc in inline_commands:
                if desc:
                    commands_list += f"{inline_emoji} <code>@{bot_username} {cmd}</code> - <b>{desc}</b>\n"
                else:
                    commands_list += (
                        f"{inline_emoji} <code>@{bot_username} {cmd}</code>\n"
                    )

        return commands_list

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
        # Check both class_name (class-style) and name (function-style # name:)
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

        if (
            show_banners
            and banner_url
            and banner_url.startswith(("http://", "https://"))
        ):
            try:
                media = InputMediaWebPage(banner_url, optional=True)
                await message.edit(
                    final_msg, file=media, parse_mode="html", invert_media=True
                )
                return

            except Exception as e:
                self.log.error(f"Banner edit error: {e}")

        await self.edit(message, final_msg, as_html=True)

    @command(
        "iload",
        alias=["im", "loadmod", "lm"],
        doc_en="<reply> load module from reply",
        doc_uk="<відповідь> завантажити модуль з відповіді",
        doc_ru="<oтвeт> зaгpyзить мoдyль из oтвeтa",
    )
    async def cmd_iload(self, event) -> None:
        if not event.is_reply:
            await self._edit_with_emoji(
                event, self.strings("reply_to_py", warning=CUSTOM_EMOJI["warning"])
            )
            return

        reply = await event.get_reply_message()

        file_name = next(
            (
                getattr(attr, "file_name", None)
                for attr in (
                    reply.document.attributes if reply and reply.document else []
                )
                if hasattr(attr, "file_name")
            ),
            None,
        )

        if not file_name:
            await self._edit_with_emoji(
                event,
                self.strings("reply_to_py", warning=CUSTOM_EMOJI["warning"]),
            )
            return

        install_log: list[str] = []

        def add_log(message: str) -> None:
            timestamp = datetime.now().strftime("%H:%M:%S")
            log_entry = f"[{timestamp}] {message}"
            install_log.append(log_entry)
            self.kernel.logger.debug(log_entry)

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
                await reply.download_media(archive_path)
                add_log(f"Archive downloaded to {archive_path}")

                with open(archive_path, "rb") as f:
                    archive_bytes = f.read()

                result = await self.kernel._loader._archive_mgr.extract(
                    archive_bytes, temp_dir
                )
                if not result.success:
                    await self._edit_with_emoji(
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
                    await self._edit_with_emoji(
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
                        await self._edit_with_emoji(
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
                        await self._edit_with_emoji(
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
                        await self._edit_with_emoji(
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

                await self._edit_with_emoji(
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
                await self._edit_with_emoji(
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

        install_log = []

        def add_log(message: str) -> None:
            timestamp = datetime.now().strftime("%H:%M:%S")
            log_entry = f"[{timestamp}] {message}"
            install_log.append(log_entry)
            self.kernel.logger.debug(log_entry)

        cfg = self.get_config()
        force_unload = not (cfg and cfg.get("loader_protect_system", True))

        if module_name in self.kernel.system_modules:
            await self._edit_with_emoji(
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
            await reply.download_media(file_path)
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
                    await self._edit_with_emoji(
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
                    await self._edit_with_emoji(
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

            # Function-style modules: cross-check the ``# name:`` header.
            # The uploaded filename may differ from the module's real name.
            if not (metadata.get("is_class_style") and metadata.get("class_name")):
                canonical = self._parse_name_from_comments(code) or metadata.get("name")
                if canonical and canonical != module_name:
                    add_log(
                        f"[iload] canonical name: {canonical!r} (uploaded as: {module_name!r})"
                    )
                    if canonical in self.kernel.system_modules:
                        await self._edit_with_emoji(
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
                    # Rename to canonical so the file is saved correctly.
                    # The file was already downloaded to the old path, so we
                    # move it to the canonical destination before load.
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

            msg = await event.edit(
                self.strings("starting_install", action=action), parse_mode="html"
            )
            add_log(
                self.strings(
                    "log_start",
                    action="oбнoвлeниe" if is_update else "ycтaнoвкy",
                    module_name=module_name,
                )
            )
            add_log(self.strings("log_filename", filename=file_name))

            await self._mcub_handler()
            add_log(self.strings["log_checking_compatibility"])

            dependencies = self.kernel._loader.parse_requires(code)
            if dependencies:
                add_log(self.strings("log_deps_found", deps=", ".join(dependencies)))

            if is_hikka_module(code):
                add_log(self.strings["log_hikka_detected"])
                if not self._allow_hikka_modules():
                    await self._edit_with_emoji(
                        msg,
                        self.strings("hikka_disabled", warning=CUSTOM_EMOJI["warning"]),
                    )
                    self._restore_backup_and_cleanup(
                        old_file_backup, old_file_backup_path, file_path, add_log
                    )
                    return
                if not HIKKA_COMPAT:
                    await self._edit_with_emoji(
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
                self.strings(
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
                    source_link=self._get_source_link(loaded_module_name),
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
                )
            else:
                add_log(self.strings("log_install_error", error=message_text))
                log_text = "\n".join(install_log)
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
                await self._edit_with_emoji(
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
                await self._edit_with_emoji(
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
            import traceback

            add_log(self.strings("log_traceback", traceback=traceback.format_exc()))
            log_text = "\n".join(install_log)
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

            await self._edit_with_emoji(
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
                message_lines = []
                errors = []

                for i, repo in enumerate(repos):
                    try:
                        modules = await self.kernel.get_repo_modules_list(repo)
                        repo_name = await self.kernel.get_repo_name(repo)
                        if modules:
                            message_lines.append(
                                f"<b>{repo_name}</b>: {' | '.join(modules)}"
                            )
                        else:
                            errors.append(f"{i + 1}. {repo_name}: пycтoй cпиcoк")
                    except Exception as e:
                        errors.append(f"{i + 1}. {repo}: oшибкa - {str(e)[:50]}")

                if message_lines:
                    final_msg = self.strings(
                        "dlm_list_title",
                        folder=CUSTOM_EMOJI["folder"],
                        list="\n".join(message_lines),
                    )
                    if errors:
                        final_msg += self.strings(
                            "dlm_list_errors",
                            warning=CUSTOM_EMOJI["warning"],
                            errors="<br>".join(errors),
                        )
                else:
                    final_msg = self.strings(
                        "dlm_list_failed", warning=CUSTOM_EMOJI["warning"]
                    )
                    if errors:
                        final_msg += f"\n<blockquote expandable>{'<br>'.join(errors)}</blockquote>"

                await self._edit_with_emoji(event, final_msg)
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
                            await self._edit_with_emoji(
                                msg,
                                self.strings(
                                    "module_info",
                                    file=CUSTOM_EMOJI["file"],
                                    module_name=module_name,
                                    idea=CUSTOM_EMOJI["idea"],
                                    description=self._module_description(metadata),
                                    crystal=CUSTOM_EMOJI["crystal"],
                                    version=metadata["version"],
                                    angel=CUSTOM_EMOJI["angel"],
                                    author=metadata["author"],
                                    folder=CUSTOM_EMOJI["folder"],
                                    size=len(code.encode("utf-8")),
                                    cloud=CUSTOM_EMOJI["cloud"],
                                    repo=repo,
                                ),
                            )
                            break
                    except Exception as e:
                        await self.kernel.log_error(
                            f"Oшибкa пoиcкa мoдyля {module_name} в {repo}: {e}"
                        )

                if not found:
                    await self._edit_with_emoji(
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
                await self._edit_with_emoji(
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
            await self._edit_with_emoji(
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
        cfg = self.get_config()
        force_unload = not (cfg and cfg.get("loader_protect_system", True))

        for raw_name in module_names:
            actual_name, _ = self.kernel._loader.find_module_case_insensitive(raw_name)
            if actual_name is None:
                failed.append(self.strings("um_not_found", module_name=raw_name))
                continue

            module_name = actual_name

            if module_name in self.kernel.system_modules:
                failed.append(self.strings("um_system_module", module_name=module_name))
                continue

            try:
                await self.kernel.unregister_module_commands(
                    module_name, force=force_unload
                )
            except PermissionError:
                failed.append(self.strings("um_system_module", module_name=module_name))
                continue

            instance = self.kernel.loaded_modules.get(module_name)
            if instance and getattr(instance, "_hikka_compat", False):
                await unload_hikka_module(self.kernel, module_name)
            else:
                commands_to_remove = [
                    cmd
                    for cmd, owner in self.kernel.command_owners.items()
                    if owner == module_name
                ]
                try:
                    await self.kernel.unregister_module_commands(
                        module_name, force=force_unload
                    )
                except PermissionError:
                    failed.append(
                        self.strings("um_system_module", module_name=module_name)
                    )
                    continue
                self.kernel._loader.remove_module_aliases(
                    module_name, commands_to_remove
                )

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
            success.append(module_name)

            if force_wipe:
                await self.kernel.delete_module_config(module_name)
                wiped.append(module_name)

        await self.kernel.save_module_sources()

        msg_parts: list[str] = []
        if success:
            names = ", ".join(f"<code>{m}</code>" for m in success)
            msg_parts.append(
                self.strings(
                    "um_success_header",
                    success=CUSTOM_EMOJI["success"],
                    count=str(len(success)),
                )
                + "\n"
                + f"<blockquote>{names}</blockquote>"
            )
            if force_wipe and wiped:
                msg_parts.append(
                    f"\n{CUSTOM_EMOJI['process']} <b>"
                    + self.strings("um_data_wiped")
                    + "</b>"
                )
        if failed:
            msg_parts.append(
                self.strings(
                    "um_failed_header",
                    blocked=CUSTOM_EMOJI["blocked"],
                    count=str(len(failed)),
                )
                + "\n"
                + "<blockquote>"
                + "\n".join(f for f in failed)
                + "</blockquote>"
            )

        await self._edit_with_emoji(event, "\n".join(msg_parts))

    @command(
        "unlm",
        doc_en="<n> unload module as file",
        doc_uk="<ім'я> вивантажити модуль як файл",
        doc_ru="<имя> выгpyзить мoдyль видe фaйл",
    )
    async def cmd_unlm(self, event) -> None:
        args = event.raw_text.split()
        if len(args) < 2:
            await self._edit_with_emoji(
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
            await self._edit_with_emoji(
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
        from core.lib.mixin.module_utils import has_scop_flag

        try:
            with open(file_path, encoding="utf-8") as f:
                code = f.read()
            if has_scop_flag(code, "no_unlm") or has_scop_flag(code, "no_ml"):
                await self.edit(
                    event,
                    self.strings(
                        "module_protection_unlm",
                        warning=CUSTOM_EMOJI["warning"],
                        module=module_name,
                    ),
                )
                return
        except OSError:
            pass

        if not os.path.exists(file_path):
            await self._edit_with_emoji(
                event,
                self.strings("module_file_not_found", warning=CUSTOM_EMOJI["warning"]),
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
        await event.edit(
            self.strings(
                "file_upload_caption",
                file=CUSTOM_EMOJI["file"],
                module_name=module_name,
                prefix=self.get_prefix(),
                source_link=self._get_source_link(module_name),
            ),
            parse_mode="html",
            file=file_path,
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
            # Reload all
            modules_to_reload = list(self.kernel.loaded_modules.keys())
            if not modules_to_reload:
                self.kernel.logger.debug("[reload] no-loaded-modules")
                await self._edit_with_emoji(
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

            if failed:
                failed_list = ""
                for name in failed[:10]:
                    failed_list += self.strings("failed_module", name=name)
                if failed_count > 10:
                    failed_list += self.strings("and_more", count=failed_count - 10)

                if success_count > 0:
                    await self._edit_with_emoji(
                        msg,
                        self.strings(
                            "reload_all_partial",
                            success=CUSTOM_EMOJI["success"],
                            success_count=f"✓ {success_count}",
                            warning=CUSTOM_EMOJI["warning"],
                            failed_count=failed_count,
                            failed_list=failed_list,
                        ),
                    )
                else:
                    await self._edit_with_emoji(
                        msg,
                        self.strings(
                            "reload_all_failed",
                            warning=CUSTOM_EMOJI["warning"],
                            count=failed_count,
                            failed_list=failed_list,
                        ),
                    )
            else:
                if success_count == 1:
                    await self._edit_with_emoji(
                        msg,
                        self.strings(
                            "reload_all_success_one",
                            success=CUSTOM_EMOJI["success"],
                            count="1",
                            name=results[0],
                        ),
                    )
                else:
                    await self._edit_with_emoji(
                        msg,
                        self.strings(
                            "reload_all_success",
                            success=CUSTOM_EMOJI["success"],
                            count=f"✓ {success_count}",
                        ),
                    )

            self.kernel.dedupe_event_builders(reason="reload_bulk_complete")
            self.kernel.ensure_core_message_handlers(reason="reload_bulk_complete")
            self.kernel.ensure_registered_module_handlers(reason="reload_bulk_complete")
            return

        # Single module reload
        module_name = args[1]
        actual_name, _ = self.kernel._loader.find_module_case_insensitive(module_name)
        if actual_name is None:
            self.kernel.logger.debug(
                "[reload] module-not-found requested=%r loaded=%r system=%r",
                module_name,
                list(self.kernel.loaded_modules.keys()),
                list(self.kernel.system_modules.keys()),
            )
            await self._edit_with_emoji(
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
            await self._edit_with_emoji(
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
            await self._edit_with_emoji(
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
                await self._edit_with_emoji(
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
            cmd_text = (
                f"{CUSTOM_EMOJI['crystal']} {', '.join([f'<code>{self.get_prefix()}{cmd}</code>' for cmd in commands])}"
                if commands
                else self.strings["no_commands"]
            )
            emoji = random.choice(RANDOM_EMOJIS)
            self.kernel.logger.info(f"Moдyль {actual_module_name} пepeзaгpyжeн")
            await self._edit_with_emoji(
                msg,
                self.strings(
                    "reload_success",
                    success=CUSTOM_EMOJI["success"],
                    module_name=actual_module_name,
                    emoji=emoji,
                    cmd_text=cmd_text,
                ),
            )
        else:
            await self.kernel.handle_error(
                Exception(message_text), source="reload_module_handler", event=event
            )
            await self._edit_with_emoji(
                msg, self.strings("reload_error", warning=CUSTOM_EMOJI["warning"])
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
            await self._edit_with_emoji(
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

        await self._edit_with_emoji(
            event,
            f"{CUSTOM_EMOJI['success'] if success else CUSTOM_EMOJI['warning']} <b>{message}</b>",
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
            await self._edit_with_emoji(
                event,
                self.strings(
                    "delrepo_usage",
                    warning=CUSTOM_EMOJI["warning"],
                    prefix=self.get_prefix(),
                ),
            )
            return

        success, message = await self.kernel.remove_repository(args[1])
        await self._edit_with_emoji(
            event,
            f"{CUSTOM_EMOJI['success'] if success else CUSTOM_EMOJI['warning']} <b>{message}</b>",
        )
