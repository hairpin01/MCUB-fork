# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01
from __future__ import annotations

from dataclasses import dataclass
import asyncio
import json
import re
import shlex
import time

from html import escape
from typing import Any

# MCUB sdk
from telethon.tl.types import User
from mcub_utils.utils.helpers import get_args_raw
from core.lib.types import (
    Event,
    InlineMessage,
)
from core.lib.loader.module_base import (
    ModuleBase,
    command,
    callback,
)


def to_uid(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return None


@dataclass
class SecurityRemoval:
    page: str
    index: int
    group: str | None
    owner: str | None
    field: str
    value: Any
    pending: bool = True
    author: Any = None


SEC_ACCESS_CATEGORIES = {
    "modules": {
        "en": {
            "label": "Modules",
            "desc": "unloading, cleaning and managing installed modules",
        },
        "ru": {
            "label": "Moдyли",
            "desc": "выгpyзкa, oчиcткa и yпpaвлeниe yжe ycтaнoвлeнными мoдyлями",
        },
        "uk": {
            "label": "Модулі",
            "desc": "вивантаження, очищення та керування встановленими модулями",
        },
        "commands": [],
        "is_module_cmds": True,
    },
    "loader": {
        "en": {
            "label": "Module Loader",
            "desc": "install external modules from files, links and presets",
        },
        "ru": {
            "label": "Уcтaнoвкa мoдyлeй",
            "desc": "ycтaнoвкa внeшниx мoдyлeй из фaйлoв, ccылoк и пpeceтoв",
        },
        "uk": {
            "label": "Завантаження модулів",
            "desc": "встановлення зовнішніх модулів з файлів, посилань і пресетів",
        },
        "commands": ["iload", "dlm", "um", "reload", "addrepo", "delrepo"],
        "owners": ["loader", "installation"],
    },
    "config": {
        "en": {"label": "Config", "desc": "userbot settings and basic parameters"},
        "ru": {"label": "Кoнфиг", "desc": "нacтpoйки юзepбoтa и бaзoвыe пapaмeтpы"},
        "uk": {"label": "Конфіг", "desc": "налаштування юзербота та базові параметри"},
        "commands": [
            "cfg",
            "config",
            "fcfg",
            "fconfig",
            "setprefix",
            "addalias",
            "delalias",
            "setlang",
            "cleardb",
            "clearmodules",
            "clearcache",
            "api_protection",
            "piped",
            "api_reset",
            "api_suspend",
            "unla",
            "iloadalias",
            "logs",
        ],
        "owners": ["config", "settings", "api_protection"],
    },
    "backup": {
        "en": {"label": "Backups", "desc": "database and modules backup"},
        "ru": {"label": "Бэкaпы", "desc": "peзepвныe кoпии бaзы и мoдyлeй"},
        "uk": {"label": "Бекапи", "desc": "резервні копії бази та модулів"},
        "commands": ["backup", "restore", "restore_with"],
        "owners": ["userbot-backup"],
    },
    "terminal": {
        "en": {"label": "Terminal", "desc": "system shell commands on server"},
        "ru": {"label": "Тepминaл", "desc": "cиcтeмныe shell-кoмaнды нa cepвepe"},
        "uk": {"label": "Термінал", "desc": "системні shell-команди на сервері"},
        "commands": ["t", "tkill", "write"],
        "owners": ["terminal"],
    },
    "eval": {
        "en": {"label": "Code / Eval", "desc": "eval and code execution"},
        "ru": {"label": "Кoд / Eval", "desc": "eval и выпoлнeниe кoдa"},
        "uk": {"label": "Код / Eval", "desc": "eval і виконання коду"},
        "commands": ["py", "js", "rb", "go", "rs"],
        "owners": ["evaluator"],
    },
    "security": {
        "en": {
            "label": "Security",
            "desc": "owner, security, targeted rules and accesses",
        },
        "ru": {
            "label": "Бeзoпacнocть",
            "desc": "owner, security, targeted rules и дocтyпы",
        },
        "uk": {
            "label": "Безпека",
            "desc": "owner, security, targeted rules та доступи",
        },
        "commands": [
            "id",
            "rules",
            "security",
            "sec",
            "addsudo",
            "unsudo",
            "addadmin",
            "unadmin",
            "tsec",
            "utsec",
            "sgroup",
        ],
        "owners": ["security_module"],
    },
    "system": {
        "en": {"label": "System", "desc": "update, restart and system maintenance"},
        "ru": {"label": "Cиcтeмa", "desc": "update, restart и cиcтeмнoe oбcлyживaниe"},
        "uk": {
            "label": "Система",
            "desc": "update, restart та системне обслуговування",
        },
        "commands": ["restart", "update", "stop", "rollback"],
        "owners": ["updates", "MCUB_info", "tr", "translations", "man"],
    },
    "inline": {
        "en": {"label": "Inline", "desc": "use inline commands and bot"},
        "ru": {"label": "Inline", "desc": "иcпoльзoвaть инлaйн-кoмaнды и бoтa"},
        "uk": {"label": "Inline", "desc": "використовувати інлайн-команди та бота"},
        "commands": [],
    },
    "callback": {
        "en": {"label": "Callback", "desc": "press callback buttons"},
        "ru": {"label": "Callback", "desc": "нaжимaть нa callback-кнoпки"},
        "uk": {"label": "Callback", "desc": "натискати callback-кнопки"},
        "commands": [],
    },
    "aliases": {
        "en": {"label": "Aliases", "desc": "use command aliases and shortcuts"},
        "ru": {
            "label": "Aлиacы",
            "desc": "иcпoльзoвaть aлиacы и coкpaщeния кoмaнд",
        },
        "uk": {
            "label": "Аліаси",
            "desc": "використовувати аліаси та скорочення команд",
        },
        "commands": [],
    },
}

SEC_CATEGORY_ROWS = (
    ("modules", "loader"),
    ("config", "backup"),
    ("terminal", "eval"),
    ("security", "system"),
    ("inline", "callback"),
    ("aliases",),
)

SEC_COMMAND_TO_CATEGORY = {
    command: category
    for category, info in SEC_ACCESS_CATEGORIES.items()
    for command in info.get("commands", [])
}


class SecurityModule(ModuleBase):
    name = "security_module"
    version = "1.0.0"
    author = "@hairpin00"
    description: dict[str, str] = {
        "en": "Unified access control, sudo, admin and security groups",
        "ru": "Единая система прав доступа: sudo, admin и группы безопасности",
        "uk": "Єдина система прав доступу: sudo, admin та групи безпеки",
    }

    strings = {"name": "security_chats"}

    DB_MOD = "security"
    DB_KEY_SUDO = "sudo_users"  # pragma: allowlist secret
    DB_KEY_ADMIN = "admin_users"  # pragma: allowlist secret
    DB_KEY_GROUPS = "groups"  # pragma: allowlist secret
    DB_KEY_PERSONAL = "personal_rules"  # pragma: allowlist secret
    DB_KEY_EVERYONE = "everyone_rules"  # pragma: allowlist secret
    DB_KEY_TRUSTED_ACCESS = "trusted_access"  # pragma: allowlist secret
    DB_KEY_TRUSTED_CMD_ACCESS = "trusted_cmd_access"  # pragma: allowlist secret
    _SEC_RULE_MARKER = "sec_access"
    _SEC_MENU_TTL = 600
    _SEC_ITEMS_PER_PAGE = 10
    _TEMP_CLEAN_INTERVAL = 60

    async def on_load(self) -> None:
        await super().on_load()
        self._temp_cleaner_task = asyncio.create_task(self._temporary_rule_cleaner())

    async def on_unload(self) -> None:
        task = getattr(self, "_temp_cleaner_task", None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await super().on_unload()

    async def _temporary_rule_cleaner(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._TEMP_CLEAN_INTERVAL)
                await self._purge_expired_rules()
        except asyncio.CancelledError:
            raise

    @staticmethod
    def _rule_expired(rule: Any, now: float | None = None) -> bool:
        expiry = rule.get("temp") if isinstance(rule, dict) else None
        return (
            isinstance(expiry, (int, float))
            and expiry > 0
            and expiry <= (now or time.time())
        )

    async def _purge_expired_rules(self) -> None:
        changed = False
        everyone = await self._db_get_json(self.DB_KEY_EVERYONE, [])
        if isinstance(everyone, list):
            fresh = [rule for rule in everyone if not self._rule_expired(rule)]
            if fresh != everyone:
                await self._db_set_json(self.DB_KEY_EVERYONE, fresh)
                changed = True
        personal = await self._db_get_json(self.DB_KEY_PERSONAL, {})
        if isinstance(personal, dict):
            fresh_personal = {
                uid: [rule for rule in rules if not self._rule_expired(rule)]
                for uid, rules in personal.items()
                if isinstance(rules, list)
            }
            fresh_personal = {
                uid: rules for uid, rules in fresh_personal.items() if rules
            }
            if fresh_personal != personal:
                await self._db_set_json(self.DB_KEY_PERSONAL, fresh_personal)
                changed = True
        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
        if isinstance(groups, dict):
            fresh_groups = json.loads(json.dumps(groups))
            for group in fresh_groups.values():
                permissions = group.get("permissions", [])
                group["permissions"] = [
                    rule for rule in permissions if not self._rule_expired(rule)
                ]
            if fresh_groups != groups:
                await self._db_set_json(self.DB_KEY_GROUPS, fresh_groups)
                changed = True
        if changed:
            sec = getattr(self.kernel, "security", None)
            if sec and hasattr(sec, "invalidate_cache"):
                sec.invalidate_cache()

    async def _db_get_json(self, key: str, default: Any) -> Any:
        try:
            raw = await self.db.db_get(self.DB_MOD, key)
            if not raw:
                return default
            return json.loads(raw) if isinstance(raw, str) else json.loads(str(raw))
        except Exception:
            return default

    async def _db_set_json(self, key: str, value: Any) -> None:
        await self.db.db_set(self.DB_MOD, key, json.dumps(value))
        sec = getattr(self.kernel, "security", None)
        if sec and hasattr(sec, "invalidate_cache"):
            sec.invalidate_cache()

    _ROLE_KEYS = {"sudo": DB_KEY_SUDO, "admin": DB_KEY_ADMIN}
    _ROLE_META_KEYS = {
        "sudo": DB_KEY_SUDO + "_authors",
        "admin": DB_KEY_ADMIN + "_authors",
    }

    _PERMISSION_NAMESPACES = {"userbot", "guest", "inline", "bot"}

    def _security_details(self, heading, rows, empty):
        body = (
            "<ul>" + "".join(f"<li>{row}</li>" for row in rows) + "</ul>"
            if rows
            else escape(self.strings[empty])
        )
        return f"<details><summary>{escape(self.strings[heading])}</summary>{body}</details>"

    async def _security_author_label(self, author: Any) -> str:
        if author is None:
            return ""
        try:
            entity = await self.client.get_entity(int(author))
            username = getattr(entity, "username", None)
            if username:
                return f"by @{username}"
        except Exception:
            pass
        return f"by {author}"

    def _security_rule_label(self, rule):
        target = str(rule.get("target", ""))

        namespace, _, command_name = target.partition(":")
        tags = []
        if command_name and namespace in self._PERMISSION_NAMESPACES:
            tags.append(self.strings[f"view_tag_{namespace}"])
            target = command_name
        if rule.get("tag") == "block":
            tags.append(self.strings["view_tag_block"])
        tags.append(
            self.strings["view_auto" if rule.get("module_generated") else "view_manual"]
        )
        return " ".join(
            [
                f"<code>{escape(target)}</code>",
                *(
                    f'<tg-button type="disabled">{escape(tag)}</tg-button>'
                    for tag in tags
                ),
            ]
        )

    async def _security_view(self, page="module", index=0, removal=None):
        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
        module_groups = sorted(
            name for name, group in groups.items() if group.get("module")
        )
        custom_groups = sorted(
            name for name, group in groups.items() if not group.get("module")
        )
        roles = {
            role: await self._db_get_json(key, [])
            for role, key in self._ROLE_KEYS.items()
        }
        everyone = await self._db_get_json(self.DB_KEY_EVERYONE, [])
        personal = await self._db_get_json(self.DB_KEY_PERSONAL, {})
        tsec = [("all", rule) for rule in everyone]
        tsec.extend((uid, rule) for uid, rules in personal.items() for rule in rules)
        tsec_blocks = [(uid, rule) for uid, rule in tsec if rule.get("tag") == "block"]
        tsec_grants = [(uid, rule) for uid, rule in tsec if rule.get("tag") != "block"]
        counts = {
            "module": len(module_groups),
            "custom": len(custom_groups),
            **{role: len(users) for role, users in roles.items()},
        }
        rule_pages = {"tsec": tsec_grants, "tsec_blocks": tsec_blocks}
        pages = {
            "custom": len(custom_groups),
            **{name: (len(rules) + 7) // 8 for name, rules in rule_pages.items()},
        }.get(page, 1)
        index = min(max(index, 0), max(pages - 1, 0))
        buttons = []
        if pages > 1:
            pager = []
            if index > 0:
                pager.append(
                    self.Button.inline(
                        self.strings["view_prev"],
                        self._security_page,
                        args=(page, index - 1),
                    )
                )
            if index + 1 < pages:
                pager.append(
                    self.Button.inline(
                        self.strings["view_next"],
                        self._security_page,
                        args=(page, index + 1),
                    )
                )
            buttons.append(pager)
        buttons.append(
            [
                self.Button.inline(
                    f'{self.strings[f"view_{tab}"]} · {count}',
                    self._security_page,
                    args=(tab,),
                    style="primary" if tab == page else None,
                )
                for tab, count in counts.items()
            ]
        )
        buttons.append(
            [
                self.Button.inline(
                    f'{self.strings["view_tsec_grants"]} · {len(tsec_grants)}',
                    self._security_page,
                    args=("tsec",),
                    style="primary" if page == "tsec" else None,
                ),
                self.Button.inline(
                    f'{self.strings["view_tsec_blocks"]} · {len(tsec_blocks)}',
                    self._security_page,
                    args=("tsec_blocks",),
                    style="primary" if page == "tsec_blocks" else None,
                ),
            ]
        )
        buttons.append(
            [
                self.Button.inline(
                    self.strings["view_tsec_help"],
                    self._security_page,
                    args=("tsec_help",),
                    style="primary" if page == "tsec_help" else None,
                )
            ]
        )
        buttons.append(
            [
                self.Button.inline(
                    self.strings["view_refresh"],
                    self._security_page,
                    args=(page, index),
                ),
            ]
        )

        def delete(group, owner, field, value):
            return self.Button.rich.inline(
                self.strings["view_delete"],
                self._security_delete,
                args=(page, index, group, owner, field, value),
                style="danger",
                html_tag=True,
            )

        membership_key = None
        sources = ()
        if page in roles:
            membership_key = "view_member_groups"
            sources = ((name, groups[name].get("users", [])) for name in custom_groups)
        elif page == "custom":
            membership_key = "view_member_roles"
            sources = ((role.upper(), roles[role]) for role in sorted(roles))

        memberships = {}
        for name, users in sources:
            for uid in set(map(str, users)):
                memberships.setdefault(uid, []).append(name)

        async def members(users, group=None, owner=None, role=None):
            rows = []
            role_meta = (
                await self._db_get_json(self._ROLE_META_KEYS[role], {}) if role else {}
            )
            group_meta = groups.get(group, {}).get("user_meta", {}) if group else {}
            for uid in users:
                label = str(uid)
                try:
                    entity = await self.client.get_entity(int(uid))
                    display = " ".join(
                        filter(None, (entity.first_name, entity.last_name))
                    )
                    username = getattr(entity, "username", None)
                    if username:
                        label = f"@{username} ({uid})"
                    elif display:
                        label = f"{display} ({uid})"
                except Exception:
                    pass  # The ID remains usable when Telegram cannot resolve a name.
                link = f'<a href="tg://user?id={escape(str(uid))}">{escape(label)}</a>'
                if membership_key:
                    names = ", ".join(memberships.get(str(uid), ())) or "—"
                    link += (
                        f" · {escape(self.strings[membership_key])}: {escape(names)}"
                    )
                author = (role_meta if role else group_meta).get(str(uid))
                if author is None and hasattr(self, "_member_authors"):
                    author = self._member_authors.get((role or group, str(uid)))
                if author is not None:
                    link += f" · {escape(await self._security_author_label(author))}"

                rows.append(f'{link} {delete(group, owner, "users", uid)}')
            return self._security_details("view_members", rows, "view_no_members")

        title_key = {
            "tsec": "view_tsec_grants",
            "tsec_blocks": "view_tsec_blocks",
            "tsec_help": "view_tsec_help",
        }.get(page, f"view_{page}")
        title = escape(self.strings[title_key])
        if page == "custom" and custom_groups:
            title += " · " + escape(
                # pylint: disable-next=not-callable
                self.strings(
                    "view_page_number", current=index + 1, total=len(custom_groups)
                )
            )
        blocks = [f"<aside><b>{title}</b></aside>"]
        if page == "tsec_help":
            blocks.append(self.strings["tsec_help"])
        elif page in rule_pages:
            rules = rule_pages[page]
            rows = []
            for uid, rule in rules[index * 8 : index * 8 + 8]:
                parts = [
                    uid,
                    rule.get("type", "command") + ":" + rule["target"],
                    rule.get("allow", "all"),
                ]
                if rule.get("tag") == "block":
                    parts.append("--block")
                if "temp" in rule:
                    parts.append(f"temp={rule['temp']}")
                label = escape(" ".join(parts))
                author = await self._security_author_label(rule.get("by"))
                rows.append(
                    f'<code>{label}</code> {escape(author)} {delete(uid, None, "permissions", rule)}'
                )

            heading = (
                "view_tsec_blocks" if page == "tsec_blocks" else "view_permissions"
            )
            empty = "view_no_blocks" if page == "tsec_blocks" else "view_no_permissions"
            blocks.append(self._security_details(heading, rows, empty))
        elif page in roles:
            blocks.append(
                f'<blockquote>{escape(self.strings[f"view_{page}_hint"])}</blockquote>'
            )
            if roles[page]:
                blocks.append(await members(roles[page], role=page))
            else:
                blocks.append(f'<p>{escape(self.strings[f"view_empty_{page}"])}</p>')
        else:
            selected = (
                custom_groups[index : index + 1] if page == "custom" else module_groups
            )
            for group in selected:
                record = groups[group]
                owner = record.get("module")
                header = f'<aside><b>{escape(self.strings["view_group"])}:</b> <code>{escape(group)}</code></aside>'
                rules = [
                    f'<p>{self._security_rule_label(rule)} {delete(group, owner, "permissions", rule)}</p>'
                    for rule in record.get("permissions", [])
                ]
                blocks.append(
                    header
                    + await members(record.get("users", []), group, owner)
                    + self._security_details(
                        "view_permissions", rules, "view_no_permissions"
                    )
                )
            if not selected:
                empty = "view_no_custom" if page == "custom" else "view_no_groups"
                blocks.append(f"<p>{escape(self.strings[empty])}</p>")
        if removal and removal.pending:
            blocks.append(self._security_removal_notice(removal))
        return "<hr/>".join(blocks), buttons

    def _security_removal_notice(self, removal):
        item = (
            removal.value.get("target", "")
            if removal.field == "permissions"
            else removal.value
        )
        group = (
            removal.group
            if removal.group is not None
            else self.strings[f"view_{removal.page}"]
        )
        message = escape(self.strings("view_removed", item=item, group=group))
        actions = [
            self.Button.rich.inline(
                self.strings[label],
                self._security_finish_removal,
                args=(removal, undo),
                style=style,
                html_tag=True,
            )
            for label, undo, style in (
                ("view_undo", True, "success"),
                ("view_dismiss", False, "primary"),
            )
        ]
        return f'<blockquote><b>{message}</b><p>{" ".join(actions)}</p></blockquote>'

    async def _security_edit(self, call, page, index, removal=None):
        text, buttons = await self._security_view(page, index, removal)
        await call.edit_rich(text, buttons=buttons)

    async def _sec_get_access(self, user_id: int) -> dict[str, bool]:
        defaults = dict.fromkeys(SEC_ACCESS_CATEGORIES, False)
        defaults["aliases"] = True
        raw = await self.db.db_get(self.DB_KEY_TRUSTED_ACCESS, str(user_id))
        if not raw:
            return defaults
        try:
            stored = json.loads(raw) if isinstance(raw, str) else json.loads(str(raw))
            if not isinstance(stored, dict):
                return defaults
            return {
                key: stored.get(key, key == "aliases") for key in SEC_ACCESS_CATEGORIES
            }
        except Exception:
            return defaults

    async def _sec_save_access(self, user_id: int, access: dict[str, bool]) -> None:
        await self.db.db_set(
            self.DB_KEY_TRUSTED_ACCESS, str(user_id), json.dumps(access)
        )

    async def _sec_get_cmd_access(self, user_id: int) -> dict[str, bool]:
        raw = await self.db.db_get(self.DB_KEY_TRUSTED_CMD_ACCESS, str(user_id))
        if not raw:
            return {}
        try:
            stored = json.loads(raw) if isinstance(raw, str) else json.loads(str(raw))
            return stored if isinstance(stored, dict) else {}
        except Exception:
            return {}

    async def _sec_save_cmd_access(
        self, user_id: int, cmd_access: dict[str, bool]
    ) -> None:
        await self.db.db_set(
            self.DB_KEY_TRUSTED_CMD_ACCESS, str(user_id), json.dumps(cmd_access)
        )

    async def _sec_user_display(self, user_id: int) -> str:
        try:
            entity = await self.client.get_entity(user_id)
            username = getattr(entity, "username", None)
            if username:
                return f"@{username}"
            return getattr(entity, "first_name", None) or str(user_id)
        except Exception:
            return str(user_id)

    def _sec_registered_commands(self) -> list[str]:
        return sorted(getattr(self.kernel, "command_handlers", {}) or {})

    def _sec_command_categories(self) -> dict[str, str]:
        categories = dict(SEC_COMMAND_TO_CATEGORY)
        owners = getattr(self.kernel, "command_owners", {}) or {}
        for cmd in self._sec_registered_commands():
            if cmd in categories:
                continue
            owner = str(owners.get(cmd, "")).lower()
            for key, info in SEC_ACCESS_CATEGORIES.items():
                if owner in {str(name).lower() for name in info.get("owners", ())}:
                    categories[cmd] = key
                    break
            categories.setdefault(cmd, "modules")
        return categories

    def _sec_category_commands(self, category: str) -> list[str]:
        if category == "inline":
            return sorted(getattr(self.kernel, "inline_handlers", {}) or {})
        if category == "callback":
            return []
        categories = self._sec_command_categories()
        return sorted(cmd for cmd, key in categories.items() if key == category)

    def _sec_category_rules(self, category: str) -> dict[tuple[str, str, str], bool]:
        """Map a category to the current security rules that enforce it."""
        if category == "inline":
            targets = [
                ("command", f"inline:{cmd}")
                for cmd in self._sec_category_commands("inline")
            ]
        elif category == "callback":
            targets = [("button", "callback:*")]
        elif category == "aliases":
            targets = []
        else:
            targets = [
                ("command", f"userbot:{cmd}")
                for cmd in self._sec_category_commands(category)
            ]
        return {(category, *target): True for target in targets}

    async def _sec_apply_rules(
        self,
        user_id: int,
        changes: dict[tuple[str, str, str], bool],
        author: Any = None,
        clear: bool = False,
    ) -> None:
        personal = await self._db_get_json(self.DB_KEY_PERSONAL, {})
        if not isinstance(personal, dict):
            personal = {}
        rules = personal.get(str(user_id), [])
        if not isinstance(rules, list):
            rules = []
        fresh = []
        for rule in rules:
            if not isinstance(rule, dict):
                fresh.append(rule)
                continue
            key = (
                rule.get(self._SEC_RULE_MARKER),
                rule.get("type", "command"),
                rule.get("target"),
            )
            if clear or key in changes:
                continue
            fresh.append(rule)
        if not clear:
            granted = {key for key, allowed in changes.items() if allowed}
            existing = {
                (
                    rule.get(self._SEC_RULE_MARKER),
                    rule.get("type", "command"),
                    rule.get("target"),
                )
                for rule in fresh
                if isinstance(rule, dict)
            }
            for key in sorted(granted - existing):
                rule = {
                    "type": key[1],
                    "target": key[2],
                    "allow": "all",
                    self._SEC_RULE_MARKER: key[0],
                }
                if author is not None:
                    rule["by"] = int(author)
                fresh.append(rule)
        if fresh:
            personal[str(user_id)] = fresh
        else:
            personal.pop(str(user_id), None)
        await self._db_set_json(self.DB_KEY_PERSONAL, personal)

    async def _sec_group_access(self, user_id: int) -> dict[str, Any]:
        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
        if not isinstance(groups, dict):
            return {}
        categories = self._sec_command_categories()
        result = {}
        for name, group in groups.items():
            if not isinstance(group, dict):
                continue
            members = (str(member) for member in group.get("users", []))
            if str(user_id) not in members:
                continue
            access = dict.fromkeys(SEC_ACCESS_CATEGORIES, False)
            for rule in group.get("permissions", []):
                if not isinstance(rule, dict) or rule.get("tag") == "block":
                    continue
                target = str(rule.get("target", ""))
                namespace, _, value = target.partition(":")
                if target in {"*", "userbot:*"}:
                    access = dict.fromkeys(SEC_ACCESS_CATEGORIES, True)
                elif namespace == "inline" and value.endswith("*"):
                    access["inline"] = True
                elif namespace in {"callback", "button"}:
                    access["callback"] = True
                elif namespace == "userbot" and value:
                    command = value[:-1] if value.endswith("*") else value
                    category = categories.get(command)
                    if category or value.endswith("*"):
                        access[category or "modules"] = True
            result[name] = {"access": access}
        return result

    def _sec_build_access_text(
        self,
        name: str,
        access: dict[str, bool],
        group_access: dict[str, Any] | None = None,
    ) -> str:
        # pylint: disable-next=not-callable
        lines = [self.strings("sec_access_title", user=escape(name))]
        body = []
        language = self.get_lang()
        for key, info in SEC_ACCESS_CATEGORIES.items():
            allowed = access.get(key, False)
            group_allowed = bool(
                group_access
                and any(
                    group.get("access", {}).get(key, False)
                    for group in group_access.values()
                )
            )
            if allowed or group_allowed:
                state = self.strings["access_allowed"]
            else:
                state = self.strings["access_denied"]
            if group_allowed and not allowed:
                state = self.strings["access_allowed_group"]
            localized = info.get(language, info["en"])
            body.append(
                f"{'<tg-emoji emoji-id=\"5260416304224936047\">✅</tg-emoji>' if allowed or group_allowed else '<tg-emoji emoji-id=\"5260342697075416641\">❌</tg-emoji>'} "
                f"{localized['label']} - <em>{state}</em>\n"
                f"└ {localized['desc']}"
            )
        lines.append("<blockquote expandable>" + "\n".join(body) + "</blockquote>")
        lines.append(self.strings["sec_access_footer"])
        return "\n".join(lines)

    def _sec_build_access_buttons(
        self,
        user_id: int,
        access: dict[str, bool],
        group_access: dict[str, Any] | None = None,
    ) -> list[list[Any]]:
        language = self.get_lang()
        rows = []
        for row in SEC_CATEGORY_ROWS:
            buttons = []
            for key in row:
                info = SEC_ACCESS_CATEGORIES[key]
                localized = info.get(language, info["en"])
                group_allowed = bool(
                    group_access
                    and any(
                        group.get("access", {}).get(key, False)
                        for group in group_access.values()
                    )
                )
                allowed = access.get(key, False) or group_allowed
                buttons.append(
                    self.Button.inline(
                        f"{'✅' if allowed else '🚫'} {localized['label']}",
                        self._sec_toggle_category,
                        args=(user_id, key),
                        ttl=self._SEC_MENU_TTL,
                        style="success" if allowed else "danger",
                    )
                )
            rows.append(buttons)

        rows.append(
            [
                self.Button.inline(
                    self.strings["btn_cmds"],
                    self._sec_commands,
                    args=(user_id,),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                ),
                self.Button.inline(
                    self.strings["btn_inline_cmds"],
                    self._sec_inline_commands,
                    args=(user_id,),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                ),
            ]
        )
        rows.append(
            [
                self.Button.inline(
                    self.strings["btn_allow_all"],
                    self._sec_allow_all,
                    args=(user_id,),
                    ttl=self._SEC_MENU_TTL,
                    style="success",
                ),
                self.Button.inline(
                    self.strings["btn_deny_all"],
                    self._sec_deny_all,
                    args=(user_id,),
                    ttl=self._SEC_MENU_TTL,
                    style="danger",
                ),
            ]
        )
        rows.append(
            [
                self.Button.inline(
                    self.strings["btn_close"],
                    self._sec_close,
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                ),
            ]
        )
        return rows

    async def _sec_access_view(self, user_id: int) -> tuple[str, list[list[Any]]]:
        access = await self._sec_get_access(user_id)
        name = await self._sec_user_display(user_id)
        groups = await self._sec_group_access(user_id)
        return (
            self._sec_build_access_text(name, access, groups),
            self._sec_build_access_buttons(user_id, access, groups),
        )

    async def _sec_edit_access(self, call: InlineMessage, user_id: int) -> None:
        text, buttons = await self._sec_access_view(user_id)
        await call.edit(text, buttons=buttons, parse_mode="html")

    def _sec_command_allowed(
        self, cmd: str, access: dict[str, bool], cmd_access: dict[str, bool]
    ) -> bool:
        if cmd in cmd_access:
            return cmd_access[cmd]
        categories = self._sec_command_categories()
        return access.get(categories.get(cmd, "modules"), False)

    async def _sec_percmd_menu(
        self,
        user_id: int,
        access: dict[str, bool],
        cmd_access: dict[str, bool],
        name: str,
        page: int = 0,
    ) -> tuple[str, list[list[Any]]]:
        commands = self._sec_registered_commands()
        total = max(
            1,
            (len(commands) + self._SEC_ITEMS_PER_PAGE - 1) // self._SEC_ITEMS_PER_PAGE,
        )
        page = min(max(page, 0), total - 1)
        page_cmds = commands[
            page * self._SEC_ITEMS_PER_PAGE : (page + 1) * self._SEC_ITEMS_PER_PAGE
        ]
        lines = [self.strings("percmd_title", user=escape(name)), "<blockquote>"]
        for cmd in page_cmds:
            allowed = self._sec_command_allowed(cmd, access, cmd_access)
            state = self.strings["access_allowed" if allowed else "access_denied"]
            lines.append(
                f"{'✅' if allowed else '🚫'} <code>{escape(cmd)}</code> - "
                f"<em>{state}</em>"
            )
        if total > 1:
            lines.append(f"<em>{page + 1}/{total}</em>")
        lines.append("</blockquote>")

        rows = []
        for cmd in page_cmds:
            allowed = self._sec_command_allowed(cmd, access, cmd_access)
            rows.append(
                [
                    self.Button.inline(
                        f"{'✅' if allowed else '🚫'} {cmd}",
                        self._sec_toggle_command,
                        args=(user_id, cmd, page),
                        ttl=self._SEC_MENU_TTL,
                        style="success" if allowed else "danger",
                    )
                ]
            )
        nav = []
        if page > 0:
            nav.append(
                self.Button.inline(
                    "<",
                    self._sec_command_page,
                    args=(user_id, page - 1),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                )
            )
        if page + 1 < total:
            nav.append(
                self.Button.inline(
                    ">",
                    self._sec_command_page,
                    args=(user_id, page + 1),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                )
            )
        if nav:
            rows.append(nav)
        rows.append(
            [
                self.Button.inline(
                    self.strings["percmd_back"],
                    self._sec_back,
                    args=(user_id,),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                )
            ]
        )
        return "\n".join(lines), rows

    async def _sec_inline_allowed(self, user_id: int, cmd: str) -> bool:
        checker = getattr(self.kernel, "is_allow", None)
        if checker is None:
            return False
        return bool(await checker("command", f"inline:{cmd}", user_id))

    async def _sec_inline_menu(
        self, user_id: int, name: str, page: int = 0
    ) -> tuple[str, list[list[Any]]]:
        commands = sorted(getattr(self.kernel, "inline_handlers", {}) or {})
        total = max(
            1,
            (len(commands) + self._SEC_ITEMS_PER_PAGE - 1) // self._SEC_ITEMS_PER_PAGE,
        )
        page = min(max(page, 0), total - 1)
        page_cmds = commands[
            page * self._SEC_ITEMS_PER_PAGE : (page + 1) * self._SEC_ITEMS_PER_PAGE
        ]
        states = {
            cmd: await self._sec_inline_allowed(user_id, cmd) for cmd in page_cmds
        }
        lines = [self.strings("inlinecmd_title", user=escape(name)), "<blockquote>"]
        if not page_cmds:
            lines.append(self.strings["inlinecmd_empty"])
        for cmd in page_cmds:
            state = self.strings["access_allowed" if states[cmd] else "access_denied"]
            lines.append(
                f"{'✅' if states[cmd] else '🚫'} <code>{escape(cmd)}</code> - "
                f"<em>{state}</em>"
            )
        if total > 1:
            lines.append(f"<em>{page + 1}/{total}</em>")
        lines.append("</blockquote>")

        rows = []
        for cmd in page_cmds:
            rows.append(
                [
                    self.Button.inline(
                        f"{'✅' if states[cmd] else '🚫'} {cmd}",
                        self._sec_toggle_inline,
                        args=(user_id, cmd, states[cmd], page),
                        ttl=self._SEC_MENU_TTL,
                        style="success" if states[cmd] else "danger",
                    )
                ]
            )
        nav = []
        if page > 0:
            nav.append(
                self.Button.inline(
                    "<",
                    self._sec_inline_page,
                    args=(user_id, page - 1),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                )
            )
        if page + 1 < total:
            nav.append(
                self.Button.inline(
                    ">",
                    self._sec_inline_page,
                    args=(user_id, page + 1),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                )
            )
        if nav:
            rows.append(nav)
        rows.append(
            [
                self.Button.inline(
                    self.strings["percmd_back"],
                    self._sec_back,
                    args=(user_id,),
                    ttl=self._SEC_MENU_TTL,
                    style="primary",
                )
            ]
        )
        return "\n".join(lines), rows

    def _is_owner_user(self, user_id: Any) -> bool:
        if user_id is None:
            return False
        sec = getattr(self.kernel, "security", None)
        checker = getattr(sec, "_is_owner", None)
        if callable(checker):
            try:
                return bool(checker(user_id))
            except (TypeError, ValueError):
                pass
        admin_id = getattr(self.kernel, "ADMIN_ID", None)
        if admin_id is None:
            return False
        try:
            return int(user_id) == int(admin_id)
        except (TypeError, ValueError):
            return False

    @command(
        "sec",
        doc_ru=".sec <reply|@username|ID> — права доступа пользователя",
        doc_en=".sec <reply|@username|ID> — manage user access",
        doc_uk=".sec <reply|@username|ID> — керування правами користувача",
    )
    async def cmd_sec(self, event: Event) -> None:
        if not self._is_owner_user(event.sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return
        user_id = await self._resolve_user(event)
        if not user_id:
            await self.answer(event, self.strings["sec_access_usage"], as_html=True)
            return
        text, buttons = await self._sec_access_view(user_id)
        await self.inline(
            event.chat_id,
            text,
            buttons=buttons,
            ttl=self._SEC_MENU_TTL,
            reply_to=getattr(event, "reply_to", None),
        )

    @callback
    async def _sec_toggle_category(
        self, call: InlineMessage, user_id: int, category: str
    ) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        access = await self._sec_get_access(user_id)
        access[category] = not access.get(category, False)
        await self._sec_save_access(user_id, access)
        changes = dict.fromkeys(self._sec_category_rules(category), access[category])
        await self._sec_apply_rules(user_id, changes, call.sender_id)
        await self._sec_edit_access(call, user_id)

    @callback
    async def _sec_allow_all(self, call: InlineMessage, user_id: int) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        await self._sec_save_access(user_id, dict.fromkeys(SEC_ACCESS_CATEGORIES, True))
        await self._sec_apply_rules(
            user_id,
            {
                ("all", "command", "*"): True,
                ("all", "button", "callback:*"): True,
            },
            call.sender_id,
        )
        await self._sec_edit_access(call, user_id)

    @callback
    async def _sec_deny_all(self, call: InlineMessage, user_id: int) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        await self._sec_save_access(
            user_id, dict.fromkeys(SEC_ACCESS_CATEGORIES, False)
        )
        await self._sec_apply_rules(user_id, {}, call.sender_id, clear=True)
        await self._sec_edit_access(call, user_id)

    @callback
    async def _sec_close(self, call: InlineMessage) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        await call.delete()

    @callback
    async def _sec_commands(self, call: InlineMessage, user_id: int) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        access = await self._sec_get_access(user_id)
        cmd_access = await self._sec_get_cmd_access(user_id)
        name = await self._sec_user_display(user_id)
        text, rows = await self._sec_percmd_menu(user_id, access, cmd_access, name)
        await call.edit(text, buttons=rows, parse_mode="html")

    @callback
    async def _sec_inline_commands(self, call: InlineMessage, user_id: int) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        name = await self._sec_user_display(user_id)
        text, rows = await self._sec_inline_menu(user_id, name)
        await call.edit(text, buttons=rows, parse_mode="html")

    @callback
    async def _sec_command_page(
        self, call: InlineMessage, user_id: int, page: int
    ) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        access = await self._sec_get_access(user_id)
        cmd_access = await self._sec_get_cmd_access(user_id)
        name = await self._sec_user_display(user_id)
        text, rows = await self._sec_percmd_menu(
            user_id, access, cmd_access, name, page
        )
        await call.edit(text, buttons=rows, parse_mode="html")

    @callback
    async def _sec_inline_page(
        self, call: InlineMessage, user_id: int, page: int
    ) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        name = await self._sec_user_display(user_id)
        text, rows = await self._sec_inline_menu(user_id, name, page)
        await call.edit(text, buttons=rows, parse_mode="html")

    @callback
    async def _sec_toggle_command(
        self, call: InlineMessage, user_id: int, cmd: str, page: int
    ) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        cmd_access = await self._sec_get_cmd_access(user_id)
        access = await self._sec_get_access(user_id)
        allowed = not self._sec_command_allowed(cmd, access, cmd_access)
        cmd_access[cmd] = allowed
        await self._sec_save_cmd_access(user_id, cmd_access)
        await self._sec_apply_rules(
            user_id,
            {("cmd", "command", f"userbot:{cmd}"): allowed},
            call.sender_id,
        )
        name = await self._sec_user_display(user_id)
        text, rows = await self._sec_percmd_menu(
            user_id, access, cmd_access, name, page
        )
        await call.edit(text, buttons=rows, parse_mode="html")

    @callback
    async def _sec_toggle_inline(
        self,
        call: InlineMessage,
        user_id: int,
        cmd: str,
        allowed: bool,
        page: int,
    ) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        await self._sec_apply_rules(
            user_id,
            {("inline", "command", f"inline:{cmd}"): not allowed},
            call.sender_id,
        )
        name = await self._sec_user_display(user_id)
        text, rows = await self._sec_inline_menu(user_id, name, page)
        await call.edit(text, buttons=rows, parse_mode="html")

    @callback
    async def _sec_back(self, call: InlineMessage, user_id: int) -> None:
        if not self._is_owner_user(call.sender_id):
            await call.answer()
            return
        await self._sec_edit_access(call, user_id)

    @command("id", doc_ru=".id <reply|username|id>", doc_en=".id <reply|username|id>")
    async def cmd_id(self, event: Event) -> None:
        user_id = await self._resolve_user(event)
        if user_id is None:
            user_id = event.sender_id

        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
        names = {
            name
            for name, group in groups.items()
            if any(str(member) == str(user_id) for member in group.get("users", []))
        }
        sudo_users = await self._db_get_json(self.DB_KEY_SUDO, [])
        admin_users = await self._db_get_json(self.DB_KEY_ADMIN, [])
        if user_id is not None and str(user_id) in {str(uid) for uid in sudo_users}:
            names.add("SUDO")
        if user_id is not None and str(user_id) in {str(uid) for uid in admin_users}:
            names.add("ADMIN")
        if user_id is not None and str(user_id) == str(
            getattr(self.kernel, "ADMIN_ID", None)
        ):
            names.discard("ADMIN")
            names.add("SUDO")

        if not names:
            names.add("nobody")
        try:
            entity = await self.client.get_entity(user_id)
        except (ValueError, TypeError):
            entity = None
        username = getattr(entity, "username", None)
        label = f"({escape(username)})" if username else ""
        text = f"uid={user_id}{label} group={escape(','.join(sorted(names)))}"
        message = getattr(event, "message", event)
        if not getattr(message, "out", True):
            await event.reply(f"<code>{text}</code>", parse_mode="html")
            return

        prefix = self.kernel.get_prefix_for_sender(user_id)
        await self.answer(
            event, f"<code>{text} prefix={escape(prefix)}</code>", as_html=True
        )

    _ADMIN_RULE_EXCEPTIONS = (
        "addsudo",
        "unsudo",
        "addadmin",
        "unadmin",
        "sgroup",
        "security",
        "sec",
        "utsec",
        "tsec",
    )

    @staticmethod
    def _rule_parts(rule):
        namespace, sep, pattern = rule["target"].partition(":")
        if not sep:
            namespace, pattern = ("all", "*") if namespace == "*" else (namespace, "*")
        scope = rule.get("allow", "all")
        if scope in {"pm", "private", "personal messages"}:
            scope = "pm"
        elif scope in {"chat", "group", "chats", "groups"}:
            scope = "chat"
        else:
            scope = "all"
        return namespace, pattern, scope

    @staticmethod
    def _rule_covers(outer, inner):
        from fnmatch import fnmatchcase

        if outer == "*" or outer == inner:
            return True
        if not any(char in inner for char in "*?["):
            return fnmatchcase(inner, outer)
        if outer.endswith("*") and not any(char in outer[:-1] for char in "*?["):
            prefix = re.split(r"[?*\[]", inner, maxsplit=1)[0]
            return prefix.startswith(outer[:-1])
        return False

    @classmethod
    def _rule_block_labels(cls, grant, blocks):
        namespace, pattern, scope = cls._rule_parts(grant)
        labels = {}
        for block in blocks:
            if block.get("type", "command") != grant.get("type", "command"):
                continue
            other, mask, where = cls._rule_parts(block)
            if other not in {namespace, "all"} and namespace != "all":
                continue
            if where != "all" and scope not in {where, "all"}:
                continue
            if namespace == other == "callback" and (grant["target"] == "callback") != (
                block["target"] == "callback"
            ):
                continue
            covers = (other == namespace or other == "all") and cls._rule_covers(
                mask, pattern
            )
            if covers and where in {"all", scope}:
                return None
            if covers or cls._rule_covers(pattern, mask) or namespace == "all":
                label = pattern if covers else mask
                key = (other if namespace == "all" else namespace, where)
                if label not in labels.setdefault(key, []):
                    labels[key].append(label)
        return labels

    async def _rules_user_label(self, user_id):
        try:
            entity = await self.client.get_entity(int(user_id))
            username = getattr(entity, "username", None)
        except Exception:
            username = None
        return f"{user_id}({username or '?'})"

    async def _rules_report(self, user_id):
        rules = await self.kernel.security.active_user_rules(user_id)
        blocks = [rule for rule in rules if rule.get("tag") == "block"]
        grants = [rule for rule in rules if rule.get("tag") != "block"]
        sudo = await self.kernel.is_sudo(user_id)
        admin = sudo or await self.kernel.is_admin_async(user_id)
        if admin and not sudo:
            blocks.extend(
                {"target": f"userbot:{name}"} for name in self._ADMIN_RULE_EXCEPTIONS
            )
        if admin:
            if not blocks:
                grants = [{"target": "*"}]
            else:
                grants = [
                    {"target": f"{ns}:*"}
                    for ns in ("userbot", "inline", "guest", "bot")
                ]
                grants.append({"target": "callback", "type": "button"})

        user_label = await self._rules_user_label(user_id)
        authors = {user_id: user_label}
        lines = {}
        for grant in grants:
            namespace, pattern, scope = self._rule_parts(grant)
            blocked = self._rule_block_labels(grant, blocks)
            if blocked is None:
                continue
            line = f"{pattern}=grant({namespace},{scope})"
            author = grant.get("by")
            if author is not None:
                if author not in authors:
                    authors[author] = await self._rules_user_label(author)
                line += f" by={authors[author]}"
            for (category, where), names in blocked.items():
                suffix = (
                    ""
                    if category == namespace and where == scope
                    else f"({category},{where})"
                )
                line += f" blocked{suffix}=" + ",".join(names)
            lines[line] = None
        body = (
            "\n".join(f"<code>{escape(line)}</code>" for line in lines)
            or "<code>none</code>"
        )
        return f"<code>uid={escape(user_label)}, granted rules</code>\n<blockquote>{body}</blockquote>"

    @command(
        "rules",
        doc_ru=".rules [reply|@username|ID]",
        doc_en=".rules [reply|@username|ID]",
    )
    async def cmd_rules(self, event: Event) -> None:
        sender = event.sender_id
        args = self.args(event).args
        user_id = await self._resolve_user(event) if args or event.is_reply else sender
        if not isinstance(user_id, int) or user_id <= 0 or len(args) > 1:
            await self.answer(event, self.strings["user_not_found"], as_html=True)
            return
        await self.answer(event, await self._rules_report(user_id), as_html=True)

    @command("security", doc_ru=".security", doc_en=".security")
    async def cmd_security(self, event: Event) -> None:
        if not await self.kernel.is_sudo(event.sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return
        text, buttons = await self._security_view()
        await self.subinline.rich_form(
            event.chat_id,
            text,
            buttons=buttons,
            reply_to=getattr(event, "reply_to", None),
        )

    @callback
    async def _security_page(self, call: InlineMessage, page: str, index=0) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        await self._security_edit(call, page, index)

    @callback
    async def _security_close(self, call: InlineMessage) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        await call.delete()

    async def _security_removal_data(self, removal):
        if removal.page in ("tsec", "tsec_blocks") and removal.field == "permissions":
            if removal.group == "all":
                rules = await self._db_get_json(self.DB_KEY_EVERYONE, [])
                return self.DB_KEY_EVERYONE, rules, rules
            personal = await self._db_get_json(self.DB_KEY_PERSONAL, {})
            return (
                self.DB_KEY_PERSONAL,
                personal,
                personal.setdefault(removal.group, []),
            )
        if removal.page in self._ROLE_KEYS and removal.field == "users":
            key = self._ROLE_KEYS[removal.page]
            users = await self._db_get_json(key, [])
            return key, users, users
        if removal.page in ("module", "custom") and removal.field in (
            "users",
            "permissions",
        ):
            groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
            record = groups.get(removal.group)
            if record is not None and record.get("module") == removal.owner:
                return self.DB_KEY_GROUPS, groups, record.setdefault(removal.field, [])
        return None

    @callback
    async def _security_delete(
        self, call: InlineMessage, page, index, group, owner, field, value
    ) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        removal = SecurityRemoval(page, index, group, owner, field, value)

        stored = await self._security_removal_data(removal)
        if stored is None or value not in stored[2]:
            await self._security_edit(call, page, index)
            return
        key, data, items = stored
        items.remove(value)
        if removal.field == "users":
            if removal.page in self._ROLE_KEYS:
                meta_key = self._ROLE_META_KEYS[removal.page]
                authors = await self._db_get_json(meta_key, {})
                removal.author = authors.pop(str(value), None)
                await self._db_set_json(meta_key, authors)
            elif isinstance(data.get(removal.group), dict):
                removal.author = (
                    data[removal.group].get("user_meta", {}).pop(str(value), None)
                )
        await self._db_set_json(key, data)
        await self._security_edit(call, page, index, removal)

    @callback
    async def _security_finish_removal(
        self, call: InlineMessage, removal: SecurityRemoval, undo: bool
    ) -> None:
        if not await self.kernel.is_sudo(call.sender_id) or not removal.pending:
            await call.answer()
            return
        removal.pending = False
        if undo:
            try:
                stored = await self._security_removal_data(removal)
                if stored is None:
                    await call.answer(self.strings["view_undo_unavailable"])
                else:
                    key, data, items = stored
                    if removal.value not in items:
                        items.append(removal.value)
                        if removal.field == "users" and removal.author is not None:
                            author = int(removal.author)
                            if removal.page in self._ROLE_KEYS:
                                meta_key = self._ROLE_META_KEYS[removal.page]
                                authors = await self._db_get_json(meta_key, {})
                                authors[str(removal.value)] = author
                                await self._db_set_json(meta_key, authors)
                            elif isinstance(data.get(removal.group), dict):
                                data[removal.group].setdefault("user_meta", {})[
                                    str(removal.value)
                                ] = author
                        await self._db_set_json(key, data)
            except Exception:
                removal.pending = True
                raise
        await self._security_edit(call, removal.page, removal.index)

    @staticmethod
    async def _resolve_recipient(
        event: Event, client: Any, token: str | None = None, *, allow_all=False
    ) -> int | str | None:
        if token is None and getattr(event, "is_reply", False):
            reply = await event.get_reply_message()
            sender_id = getattr(reply, "sender_id", None)
            if sender_id:
                return int(sender_id)
        if token is None:
            return None
        token = token.strip()
        if allow_all and token == "all":
            return "all"
        if token.lstrip("-").isdigit():
            value = int(token)
            return value if value > 0 and len(token.lstrip("-")) <= 19 else None
        if not re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]*", token):
            return None
        try:
            entity = await client.get_entity(token.lstrip("@"))
        except Exception:
            return None
        return int(entity.id) if isinstance(entity, User) else None

    async def _resolve_user(self, event: Event, index=0) -> int | None:
        args = self.args(event).args
        token = str(args[index]).strip() if len(args) > index else None
        resolved = await self._resolve_recipient(event, self.client, token)
        return resolved if isinstance(resolved, int) else None

    def _target_registered(self, rule: dict[str, Any]) -> bool:
        target = rule.get("target", "")
        if target in {"*", "callback"}:
            return True
        namespace, separator, name = target.partition(":")
        if not separator:
            return False
        if namespace == "module":
            owners = set(self.kernel.command_owners.values())
            return any(re.fullmatch(name.replace("*", ".*"), owner) for owner in owners)
        registry = {
            "userbot": "command_handlers",
            "guest": "guest_handler",
            "inline": "inline_handlers",
            "bot": "bot_command_handlers",
        }.get(namespace)
        if not registry:
            return namespace in {"callback", "input"}
        commands = getattr(self.kernel, registry, {}) or {}
        return any(
            re.fullmatch(re.escape(name).replace(r"\*", ".*"), command)
            for command in commands
        )

    def _validate_rule_target(self, rule: dict[str, Any]) -> bool:
        return rule.get("type") == "button" or self._target_registered(rule)

    async def _role_group_prompt(
        self, call: InlineMessage, user_id: int, role: str
    ) -> None:
        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
        names = sorted(
            name for name, group in groups.items() if not group.get("module")
        )
        buttons = [
            [
                self.Button.inline(
                    name, self._on_add_role_group, args=(user_id, role, name)
                )
            ]
            for name in names
        ]
        buttons.append(
            [
                self.Button.inline(
                    self.strings["role_group_skip"],
                    self._on_skip_role_group,
                    args=(user_id, role),
                )
            ]
        )
        await call.edit(
            # pylint: disable-next=not-callable
            self.strings("role_group_prompt", user=user_id),
            buttons=buttons,
            parse_mode="html",
        )

    @callback
    async def _on_add_role_group(
        self, call: InlineMessage, user_id: int, role: str, group_name: str
    ) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})
        group = groups.get(group_name)
        if not group or group.get("module"):
            await call.edit(self.strings["role_group_missing"], parse_mode="html")
            return
        users = group.setdefault("users", [])
        if user_id not in users:
            users.append(user_id)
            group.setdefault("user_meta", {})[str(user_id)] = int(call.sender_id)
            await self._db_set_json(self.DB_KEY_GROUPS, groups)

        text_key = "sudo_added" if role == "sudo" else "admin_added"
        await call.edit(
            # pylint: disable-next=not-callable
            self.strings(text_key, user=user_id) + "\n"
            # pylint: disable-next=not-callable
            + self.strings("role_group_added", group=group_name),
            parse_mode="html",
        )

    @callback
    async def _on_skip_role_group(
        self, call: InlineMessage, user_id: int, role: str
    ) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        text_key = "sudo_added" if role == "sudo" else "admin_added"
        await call.edit(self.strings(text_key, user=user_id), parse_mode="html")

    @callback
    async def _on_confirm_sudo(self, call: InlineMessage, user_id: int) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        sudo_users: list[int] = await self._db_get_json(self.DB_KEY_SUDO, [])
        if user_id not in sudo_users:
            sudo_users.append(user_id)
            await self._db_set_json(self.DB_KEY_SUDO, sudo_users)
        meta = await self._db_get_json(self._ROLE_META_KEYS["sudo"], {})
        meta.setdefault(str(user_id), int(call.sender_id))
        await self._db_set_json(self._ROLE_META_KEYS["sudo"], meta)
        await self._role_group_prompt(call, user_id, "sudo")

    @callback
    async def _on_confirm_unsudo(self, call: InlineMessage, user_id: int) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        sudo_users: list[int] = await self._db_get_json(self.DB_KEY_SUDO, [])
        if user_id in sudo_users:
            sudo_users.remove(user_id)
            await self._db_set_json(self.DB_KEY_SUDO, sudo_users)
        meta = await self._db_get_json(self._ROLE_META_KEYS["sudo"], {})
        if str(user_id) in meta:
            del meta[str(user_id)]
            await self._db_set_json(self._ROLE_META_KEYS["sudo"], meta)
        await call.edit(self.strings("sudo_removed", user=user_id), parse_mode="html")

    @callback
    async def _on_confirm_sadmin(self, call: InlineMessage, user_id: int) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        admin_users: list[int] = await self._db_get_json(self.DB_KEY_ADMIN, [])
        if user_id not in admin_users:
            admin_users.append(user_id)
            await self._db_set_json(self.DB_KEY_ADMIN, admin_users)
        meta = await self._db_get_json(self._ROLE_META_KEYS["admin"], {})
        meta.setdefault(str(user_id), int(call.sender_id))
        await self._db_set_json(self._ROLE_META_KEYS["admin"], meta)
        await self._role_group_prompt(call, user_id, "admin")

    @callback
    async def _on_confirm_unsadmin(self, call: InlineMessage, user_id: int) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        admin_users: list[int] = await self._db_get_json(self.DB_KEY_ADMIN, [])
        if user_id in admin_users:
            admin_users.remove(user_id)
            await self._db_set_json(self.DB_KEY_ADMIN, admin_users)
        meta = await self._db_get_json(self._ROLE_META_KEYS["admin"], {})
        if str(user_id) in meta:
            del meta[str(user_id)]
            await self._db_set_json(self._ROLE_META_KEYS["admin"], meta)
        await call.edit(self.strings("admin_removed", user=user_id), parse_mode="html")

    @callback
    async def _on_confirm_delete_group(self, call: InlineMessage, name: str) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        groups: dict[str, Any] = await self._db_get_json(self.DB_KEY_GROUPS, {})
        if name in groups:
            del groups[name]
            await self._db_set_json(self.DB_KEY_GROUPS, groups)
            text = self.strings("sgroup_deleted", name=name)
        else:
            text = self.strings("sgroup_not_found", name=name)
        await call.edit(text, parse_mode="html")

    @callback
    async def _on_cancel(self, call: InlineMessage) -> None:
        if not await self.kernel.is_sudo(call.sender_id):
            await call.answer()
            return
        await call.edit(self.strings["action_cancelled"], parse_mode="html")

    @command(
        "addsudo",
        doc_ru=".addsudo <reply|@username|ID>",
        doc_en=".addsudo <reply|@username|ID>",
    )
    async def cmd_addsudo(self, event: Event) -> None:
        sender_id = getattr(event, "sender_id", None)
        if hasattr(self.kernel, "is_sudo") and not await self.kernel.is_sudo(sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return

        user_id = await self._resolve_user(event)
        if not user_id:
            await self.answer(event, self.strings["usage_sudo"], as_html=True)
            return

        sudo_users: list[int] = await self._db_get_json(self.DB_KEY_SUDO, [])
        if user_id in sudo_users:
            await self.answer(event, self.strings["sec_user_already"], as_html=True)
            return

        confirm_text = self.strings("confirm_sudo_title", user=user_id)
        buttons = [
            [
                self.Button.inline(
                    self.strings["btn_confirm"], self._on_confirm_sudo, args=(user_id,)
                ),
                self.Button.inline(self.strings["btn_cancel"], self._on_cancel),
            ]
        ]
        await self.inline(
            event.chat_id,
            confirm_text,
            buttons=buttons,
            reply_to=getattr(event, "reply_to", None),
        )

    @command(
        "unsudo",
        doc_ru=".unsudo <reply|@username|ID>",
        doc_en=".unsudo <reply|@username|ID>",
    )
    async def cmd_unsudo(self, event: Event) -> None:
        sender_id = getattr(event, "sender_id", None)
        if hasattr(self.kernel, "is_sudo") and not await self.kernel.is_sudo(sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return

        user_id = await self._resolve_user(event)
        if not user_id:
            await self.answer(event, self.strings["usage_unsudo"], as_html=True)
            return

        sudo_users: list[int] = await self._db_get_json(self.DB_KEY_SUDO, [])
        if user_id not in sudo_users:
            await self.answer(event, self.strings["sec_user_not_in_list"], as_html=True)
            return

        confirm_text = self.strings("confirm_unsudo_title", user=user_id)
        buttons = [
            [
                self.Button.inline(
                    self.strings["btn_confirm"],
                    self._on_confirm_unsudo,
                    args=(user_id,),
                ),
                self.Button.inline(self.strings["btn_cancel"], self._on_cancel),
            ]
        ]
        await self.inline(
            event.chat_id,
            confirm_text,
            buttons=buttons,
            reply_to=getattr(event, "reply_to", None),
        )

    @command(
        "addadmin",
        doc_ru=".addadmin <reply|@username|ID>",
        doc_en=".addadmin <reply|@username|ID>",
    )
    async def cmd_addadmin(self, event: Event) -> None:
        sender_id = getattr(event, "sender_id", None)
        if hasattr(self.kernel, "is_sudo") and not await self.kernel.is_sudo(sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return

        user_id = await self._resolve_user(event)
        if not user_id:
            await self.answer(event, self.strings["usage_sadmin"], as_html=True)
            return

        admin_users: list[int] = await self._db_get_json(self.DB_KEY_ADMIN, [])
        if user_id in admin_users:
            await self.answer(event, self.strings["sec_user_already"], as_html=True)
            return

        confirm_text = self.strings("confirm_sadmin_title", user=user_id)
        buttons = [
            [
                self.Button.inline(
                    self.strings["btn_confirm"],
                    self._on_confirm_sadmin,
                    args=(user_id,),
                ),
                self.Button.inline(self.strings["btn_cancel"], self._on_cancel),
            ]
        ]
        await self.inline(
            event.chat_id,
            confirm_text,
            buttons=buttons,
            reply_to=getattr(event, "reply_to", None),
        )

    @command(
        "unadmin",
        doc_ru=".unadmin <reply|@username|ID>",
        doc_en=".unadmin <reply|@username|ID>",
    )
    async def cmd_unadmin(self, event: Event) -> None:
        sender_id = getattr(event, "sender_id", None)
        if hasattr(self.kernel, "is_sudo") and not await self.kernel.is_sudo(sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return

        user_id = await self._resolve_user(event)
        if not user_id:
            await self.answer(event, self.strings["usage_unsadmin"], as_html=True)
            return

        admin_users: list[int] = await self._db_get_json(self.DB_KEY_ADMIN, [])
        if user_id not in admin_users:
            await self.answer(event, self.strings["sec_user_not_in_list"], as_html=True)
            return

        confirm_text = self.strings("confirm_unsadmin_title", user=user_id)
        buttons = [
            [
                self.Button.inline(
                    self.strings["btn_confirm"],
                    self._on_confirm_unsadmin,
                    args=(user_id,),
                ),
                self.Button.inline(self.strings["btn_cancel"], self._on_cancel),
            ]
        ]
        await self.inline(
            event.chat_id,
            confirm_text,
            buttons=buttons,
            reply_to=getattr(event, "reply_to", None),
        )

    @staticmethod
    def _grant_rule(tokens, *, legacy=False, allow_buttons=False):
        if not tokens:
            raise ValueError
        target, *options = tokens
        explicit_command = target.startswith("command:")
        if explicit_command:
            target = target[len("command:") :]
        prefix, sep, name = target.partition(":")
        callback_category = not explicit_command and target == "button:callback"
        if callback_category:
            target = "callback"
        elif sep:
            if (
                prefix
                not in {
                    "inline",
                    "userbot",
                    "guest",
                    "bot",
                    "callback",
                    "input",
                    "module",
                }
                or not name
            ):

                raise ValueError
        elif explicit_command or not legacy or not target or target.startswith("-"):
            raise ValueError
        elif target != "*":
            target = f"userbot:{target}"
        kind = (
            "button"
            if callback_category or (sep and prefix in {"callback", "input"})
            else "command"
        )
        if kind == "button" and (
            explicit_command or not (callback_category or allow_buttons or legacy)
        ):
            raise ValueError
        rule = {"type": kind, "target": target, "allow": "all"}
        block = False
        scope = None
        if (
            legacy
            and options
            and options[0]
            in {
                "all",
                "*",
                "chat",
                "pm",
                "group",
                "groups",
                "chats",
                "private",
                "personal messages",
            }
        ):
            scope = options.pop(0)
        while options:
            flag = options.pop(0)
            if flag in {"--chat", "--pm"} and scope is None:
                scope = flag[2:]
            elif flag == "--block" and not block:
                block = True
            elif flag == "--temp" and "temp" not in rule:
                units = {}
                while options and not options[0].startswith("--"):
                    match = re.fullmatch(r"([hms])([0-9]{1,9})", options.pop(0))
                    if not match or match[1] in units:
                        raise ValueError
                    units[match[1]] = int(match[2])
                seconds = sum(
                    units.get(k, 0) * n for k, n in (("h", 3600), ("m", 60), ("s", 1))
                )
                if not seconds:
                    raise ValueError
                rule["temp"] = int(time.time()) + seconds
            else:
                raise ValueError
        rule["allow"] = scope or "all"
        if block:
            rule["tag"] = "block"
        return rule

    @command(
        "tsec",
        doc_ru=".tsec [all|@username|ID|reply] <rule> [--chat|--pm] [--block] [--temp hN mN sN]",
        doc_en=".tsec [all|@username|ID|reply] <rule> [--chat|--pm] [--block] [--temp hN mN sN]",
    )
    async def cmd_tsec(self, event: Event) -> None:
        if not await self.kernel.is_admin_async(event.sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return
        try:
            tokens = shlex.split(get_args_raw(event))
            recipient = None
            if tokens and ":" not in tokens[0]:
                recipient = tokens.pop(0)
            if recipient is None and not event.is_reply:
                raise ValueError
            rule = self._grant_rule(tokens)
        except ValueError:
            await self.answer(event, self.strings["tsec_usage"], as_html=True)
            return
        validate_target = getattr(self, "_validate_rule_target", None)
        if validate_target is not None and not validate_target(rule):
            await self.answer(event, self.strings["tsec_usage"], as_html=True)
            return
        resolved = await self._resolve_recipient(
            event, self.client, recipient, allow_all=True
        )
        if resolved == "all":

            key = self.DB_KEY_EVERYONE
            data = bucket = await self._db_get_json(key, [])
        elif isinstance(resolved, int):
            recipient = str(resolved)
            key = self.DB_KEY_PERSONAL
            data = await self._db_get_json(key, {})
            if not isinstance(data, dict):
                await self.answer(event, self.strings["tsec_usage"], as_html=True)
                return
            bucket = data.setdefault(recipient, [])
        else:
            await self.answer(event, self.strings["user_not_found"], as_html=True)
            return
        rule = {**rule, "by": int(event.sender_id)}
        if rule not in bucket:
            bucket.append(rule)
            await self._db_set_json(key, data)

        await self.answer(
            event,
            f"<code>{recipient}</code>: <code>{escape(rule['target'])}</code> ({rule['allow']})",
            as_html=True,
        )

    @staticmethod
    def _same_grant(stored: Any, selector: dict[str, Any]) -> bool:
        return (
            isinstance(stored, dict)
            and stored.get("type", "command") == selector["type"]
            and stored.get("target") == selector["target"]
            and stored.get("allow", "all") == selector["allow"]
            and stored.get("tag") == selector.get("tag")
        )

    @command(
        "utsec",
        doc_ru=".utsec [all|@username|ID|reply] <rule> [--chat|--pm] [--block] [--temp hN mN sN]",
        doc_en=".utsec [all|@username|ID|reply] <rule> [--chat|--pm] [--block] [--temp hN mN sN]",
    )
    async def cmd_utsec(self, event: Event) -> None:
        if not await self.kernel.is_admin_async(event.sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return
        try:
            tokens = shlex.split(get_args_raw(event))
            recipient = None
            if tokens and ":" not in tokens[0]:
                recipient = tokens.pop(0)
            if recipient is None and not event.is_reply:
                raise ValueError
            selector = self._grant_rule(tokens, allow_buttons=True)
        except ValueError:
            await self.answer(event, self.strings["utsec_usage"], as_html=True)
            return
        resolved = await self._resolve_recipient(
            event, self.client, recipient, allow_all=True
        )
        if resolved == "all":
            key = self.DB_KEY_EVERYONE
            data = await self._db_get_json(key, [])

            if not isinstance(data, list):
                data = []
            bucket = data
        elif isinstance(resolved, int):
            recipient = str(resolved)
            key = self.DB_KEY_PERSONAL
            data = await self._db_get_json(key, {})
            if not isinstance(data, dict):
                await self.answer(event, self.strings["utsec_usage"], as_html=True)
                return
            bucket = data.get(recipient, [])
            if not isinstance(bucket, list):
                bucket = []
        else:
            await self.answer(event, self.strings["user_not_found"], as_html=True)
            return

        remaining = [r for r in bucket if not self._same_grant(r, selector)]
        removed = len(bucket) - len(remaining)
        if not removed:
            await self.answer(
                event,
                # pylint: disable-next=not-callable
                self.strings(
                    "utsec_not_found",
                    recipient=recipient or "?",
                    target=escape(selector["target"]),
                ),
                as_html=True,
            )
            return
        if recipient == "all":
            data = remaining
        else:
            data[recipient] = remaining
            if not remaining:
                data.pop(recipient, None)
        await self._db_set_json(key, data)
        await self.answer(
            event,
            # pylint: disable-next=not-callable
            self.strings(
                "utsec_removed",
                recipient=recipient or "?",
                target=escape(selector["target"]),
                count=removed,
            ),
            as_html=True,
        )

    @command(
        "sgroup",
        doc_ru=".sgroup [create <group>|delete <group>|add <group> <user>|remove <group> <user>|grant|deny <group> <rule>]",
        doc_en=".sgroup [create <group>|delete <group>|add <group> <user>|remove <group> <user>|grant|deny <group> <rule>]",
    )
    async def cmd_sgroup(self, event: Event) -> None:
        sender_id = getattr(event, "sender_id", None)
        if hasattr(self.kernel, "is_sudo") and not await self.kernel.is_sudo(sender_id):
            await self.answer(event, self.strings["not_owner"], as_html=True)
            return

        raw_args = self.args(event).args
        if not raw_args:
            groups: dict[str, Any] = await self._db_get_json(self.DB_KEY_GROUPS, {})
            if not groups:
                await self.answer(
                    event,
                    self.strings["sgroup_list_empty"]
                    + chr(10) * 2
                    + self.strings["sgroup_args_hint"],
                    as_html=True,
                )
                return
            title = self.strings["sgroup_list_title"]
            lines = [title]
            for name, g in groups.items():
                u_count = len(g.get("users", []))
                p_count = len(g.get("permissions", []))
                lines.append(f"• <b>{name}</b>: {u_count} users, {p_count} rules")
            await self.answer(
                event,
                "\n".join(lines) + "\n\n" + self.strings["sgroup_args_hint"],
                as_html=True,
            )
            return

        action = raw_args[0].lower()
        groups = await self._db_get_json(self.DB_KEY_GROUPS, {})

        if action == "create" and len(raw_args) > 1:
            name = raw_args[1].lower()
            if name in groups:
                await self.answer(
                    event,
                    # pylint: disable-next=not-callable
                    self.strings("sgroup_already_exists", name=name),
                    as_html=True,
                )
                return
            groups[name] = {"users": [], "permissions": []}
            await self._db_set_json(self.DB_KEY_GROUPS, groups)
            await self.answer(
                event,
                # pylint: disable-next=not-callable
                self.strings("sgroup_created", name=name),
                as_html=True,
            )

        elif action == "delete" and len(raw_args) > 1:
            name = raw_args[1].lower()
            if name not in groups:
                await self.answer(
                    event,
                    # pylint: disable-next=not-callable
                    self.strings("sgroup_not_found", name=name),
                    as_html=True,
                )
                return
            confirm_text = self.strings("sgroup_confirm_delete", name=name)
            buttons = [
                [
                    self.Button.inline(
                        self.strings["btn_confirm_delete"],
                        self._on_confirm_delete_group,
                        args=(name,),
                    ),
                    self.Button.inline(self.strings["btn_cancel"], self._on_cancel),
                ]
            ]
            await self.inline(
                event.chat_id,
                confirm_text,
                buttons=buttons,
                reply_to=getattr(event, "reply_to", None),
            )

        elif (
            action == "add"
            and len(raw_args) > 1
            and (len(raw_args) > 2 or getattr(event, "is_reply", False))
        ):
            name = raw_args[1].lower()
            if name not in groups:
                await self.answer(
                    event,
                    # pylint: disable-next=not-callable
                    self.strings("sgroup_not_found", name=name),
                    as_html=True,
                )
                return
            target_str = raw_args[2] if len(raw_args) > 2 else None
            uid = to_uid(target_str)
            if not uid:
                uid = await self._resolve_user(event, index=2)
            if not uid:
                await self.answer(event, self.strings["user_not_found"], as_html=True)
                return
            if uid in groups[name]["users"]:
                await self.answer(
                    event, self.strings["sgroup_user_in_group"], as_html=True
                )
                return
            groups[name]["users"].append(uid)
            groups[name].setdefault("user_meta", {})[str(uid)] = int(sender_id)
            await self._db_set_json(self.DB_KEY_GROUPS, groups)
            await self.answer(
                event,
                # pylint: disable-next=not-callable
                self.strings("sgroup_user_added", user=uid, group=name),
                as_html=True,
            )

        elif (
            action == "remove"
            and len(raw_args) > 1
            and (len(raw_args) > 2 or getattr(event, "is_reply", False))
        ):
            name = raw_args[1].lower()
            if name not in groups:
                await self.answer(
                    event,
                    # pylint: disable-next=not-callable
                    self.strings("sgroup_not_found", name=name),
                    as_html=True,
                )
                return
            target_str = raw_args[2] if len(raw_args) > 2 else None
            uid = to_uid(target_str)
            if not uid:
                uid = await self._resolve_user(event, index=2)
            if not uid:
                await self.answer(event, self.strings["user_not_found"], as_html=True)
                return
            if uid not in groups[name]["users"]:
                await self.answer(
                    event, self.strings["sgroup_user_not_in_group"], as_html=True
                )
                return
            groups[name]["users"].remove(uid)
            groups[name].setdefault("user_meta", {}).pop(str(uid), None)
            await self._db_set_json(self.DB_KEY_GROUPS, groups)
            await self.answer(
                event,
                # pylint: disable-next=not-callable
                self.strings("sgroup_user_removed", user=uid, group=name),
                as_html=True,
            )

        elif action in {"grant", "deny"} and len(raw_args) > 2:
            name = raw_args[1].lower()
            if name not in groups:
                await self.answer(
                    event,
                    # pylint: disable-next=not-callable
                    self.strings("sgroup_not_found", name=name),
                    as_html=True,
                )
                return
            try:
                rule = self._grant_rule(
                    shlex.split(get_args_raw(event))[2:]
                    + (["--block"] if action == "deny" else []),
                    legacy=True,
                )
            except ValueError:
                await self.answer(event, self.strings["sgroup_usage"], as_html=True)
                return
            if rule not in groups[name]["permissions"]:
                groups[name]["permissions"].append(rule)
                await self._db_set_json(self.DB_KEY_GROUPS, groups)
            await self.answer(
                event,
                f"<code>{escape(name)}</code>: <code>{escape(rule['target'])}</code> ({rule['allow']})",
                as_html=True,
            )
        else:
            await self.answer(event, self.strings["sgroup_usage"], as_html=True)
