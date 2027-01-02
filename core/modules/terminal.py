# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import os
import re
import shlex
import signal
import tempfile
import time
import uuid
from typing import Any

from telethon import Button

import core.lib.loader.module_base as loader
from core.lib.loader.module_config import (
    Boolean,
    Choice,
    ConfigValue,
    Float,
    Integer,
    ModuleConfig,
    String,
)
from core.lib.types import Event
from core.lib.types.inline_message import _normalize_inline_message_id
from core_inline.api.inline import make_cb_button
from mcub_utils.utils.strings import Strings
from mcub_utils.utils.tg_emoji import account_has_premium, tg_emoji_to_link

CUSTOM_EMOJI = {
    "💻": '<tg-emoji emoji-id="5472111548572900003">💻</tg-emoji>',
    "📔": '<tg-emoji emoji-id="5334882760735598374">📔</tg-emoji>',
    "🧮": '<tg-emoji emoji-id="5472404950673791399">🧮</tg-emoji>',
    "🔎": '<tg-emoji emoji-id="5377844313575150051">🔎</tg-emoji>',
    "📕": '<tg-emoji emoji-id="5433653135799228968">📕</tg-emoji>',
    "📰": '<tg-emoji emoji-id="5433982607035474385">📰</tg-emoji>',
    "📚": '<tg-emoji emoji-id="5373098009640836781">📚</tg-emoji>',
    "⌨️": '<tg-emoji emoji-id="5472111548572900003">⌨️</tg-emoji>',
    "💼": '<tg-emoji emoji-id="5359785904535774578">💼</tg-emoji>',
    "🖨": '<tg-emoji emoji-id="5386494631112353009">🖨</tg-emoji>',
    "☑️": '<tg-emoji emoji-id="5454096630372379732">☑️</tg-emoji>',
    "➕": '<tg-emoji emoji-id="5226945370684140473">➕</tg-emoji>',
    "➖": '<tg-emoji emoji-id="5229113891081956317">➖</tg-emoji>',
    "💬": '<tg-emoji emoji-id="5465300082628763143">💬</tg-emoji>',
    "💭": '<tg-emoji emoji-id="5465143921912846619">💭</tg-emoji>',
    "🗯": '<tg-emoji emoji-id="5465132703458270101">🗯</tg-emoji>',
    "✏️": '<tg-emoji emoji-id="5334673106202010226">✏️</tg-emoji>',
    "🉐": '<tg-emoji emoji-id="5470088387048266598">🉐</tg-emoji>',
    "🢂": '<tg-emoji emoji-id="5350813992732338949">🢂</tg-emoji>',
    "🧊": '<tg-emoji emoji-id="5404728536810398694">🧊</tg-emoji>',
    "❄️": '<tg-emoji emoji-id="5431895003821513760">❄️</tg-emoji>',
    "🔔": '<tg-emoji emoji-id="5413720894091851002">🔔</tg-emoji>',
    "⚠️": '<tg-emoji emoji-id="5453943626921666997">⚠️</tg-emoji>',
    "✅": '<tg-emoji emoji-id="5332762073388578651">✅</tg-emoji>',
    "loading": '<tg-emoji emoji-id="5310041868191407556">🔘</tg-emoji>',
    "done": '<tg-emoji emoji-id="5332533929020761310">☑️</tg-emoji>',
    "done_error_code": '<tg-emoji emoji-id="5330273431898318607">😖</tg-emoji>',
}

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[mABCDEFGHJKSTfhilmnprsu]")
_TG_EMOJI_RE = re.compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.S)
_ERR_RE = re.compile(
    r"(?:^|\W)(?:error|fatal|failed|exception)\s*[:!]|traceback \(most recent|^\s*E: ",
    re.I,
)
_WARN_RE = re.compile(r"(?:^|\W)warning\s*[:!]|^\s*W: ", re.I)

_INPUT_KEY_TTL = 3600
# Commands finishing within this window skip the intermediate "running" rich card.
_RICH_DELAY = 1.5
_RICH_CAPS = (12000, 3500, 1800)
_PLAIN_CAP = 2000
_COPY_LIMIT = 256  # Telegram limit for copy_text button payload

_LABELS = {
    "ru": {
        "copy_cmd": "копировать команду",
        "copy_out": "копировать вывод",
        "file": "полный вывод: файл ниже",
        "bg_started": "в фоне",
        "done": "готово",
        "failed": "завершилось с ошибкой",
        "errors": "ошибок",
        "warnings": "предупреждений",
        "killed": "прервано",
        "to_terminal": "к терминалу",
        "lines": "строк",
    },
    "en": {
        "copy_cmd": "copy command",
        "copy_out": "copy output",
        "file": "full output: file below",
        "bg_started": "background",
        "done": "done",
        "failed": "failed",
        "errors": "errors",
        "warnings": "warnings",
        "killed": "killed",
        "to_terminal": "to the terminal",
        "lines": "lines",
    },
    "uk": {
        "copy_cmd": "копіювати команду",
        "copy_out": "копіювати вивід",
        "file": "повний вивід: файл нижче",
        "bg_started": "у фоні",
        "done": "готово",
        "failed": "завершилось з помилкою",
        "errors": "помилок",
        "warnings": "попереджень",
        "killed": "перервано",
        "to_terminal": "до термінала",
        "lines": "рядків",
    },
}
_LABELS["rofl"] = _LABELS["ru"]


def _apply_output_filters(text: str, cfg: ModuleConfig) -> str:
    if not text:
        return text
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))
    if cfg.get("filter_ansi", True):
        text = ANSI_RE.sub("", text)
    if cfg.get("filter_proxychains", True):
        text = "\n".join(line for line in text.split("\n") if "[proxychains]" not in line)
    if cfg.get("strip_trailing_whitespace"):
        text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    pattern = cfg.get("filter_pattern", "")
    if pattern:
        try:
            text = "\n".join(
                line for line in text.split("\n") if not re.search(pattern, line)
            )
        except re.error:
            pass
    return text


def _get_shell_path(cfg: ModuleConfig) -> str:
    shell = cfg.get("shell") or "bash"
    if shell == "custom":
        return cfg.get("custom_shell") or shell
    return shell


def _get_shell_args(cfg: ModuleConfig) -> list[str]:
    return shlex.split(cfg.get("args") or "-c")


def _elapsed(cmd_data: dict) -> float:
    end = cmd_data.get("end_time") or time.time()
    return end - cmd_data["start_time"]


def _plain_emoji(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text)


def _is_guest(event: Any) -> bool:
    return bool(getattr(event, "guest_mode", False))


def _caps(cfg: ModuleConfig) -> tuple[int, ...]:
    return _RICH_CAPS if cfg.get("rich_big_output") else (_PLAIN_CAP,)


def _msg_link(chat_id: Any, message_id: Any) -> str | None:
    cid = str(chat_id)
    if message_id and cid.startswith("-100"):
        return f"https://t.me/c/{cid[4:]}/{message_id}"
    return None


def _count_lines(text: str, pattern: re.Pattern) -> int:
    return sum(1 for line in text.split("\n") if pattern.search(line))


def _parse_slot(text: str) -> tuple[str, str]:
    text = text.strip()
    if text.startswith("@"):
        parts = text.split(maxsplit=1)
        return parts[0][1:], (parts[1] if len(parts) > 1 else "")
    return "1", text


class TerminalModule(loader.ModuleBase):
    name = "terminal"
    version = "3.2.0"
    author = "@Hairpin00"
    description = {
        "en": "Terminal commands with real-time output streaming, parallel slots and stdin input",
        "ru": "Терминальные команды с потоковым выводом в реальном времени, параллельными слотами и вводом stdin",
        "uk": "Термінальні команди з потоковим виведенням у реальному часі, паралельними слотами та введенням stdin",
    }

    strings: dict | Strings = {"name": "terminal"}

    config = ModuleConfig(
        ConfigValue(
            "update_interval",
            3,
            description="Message update interval (seconds)",
            validator=Integer(min=1, max=30),
        ),
        ConfigValue(
            "shell",
            "bash",
            description="Shell to use for command execution",
            validator=Choice(choices=["zsh", "sh", "fish", "dash", "bash", "custom"]),
        ),
        ConfigValue(
            "filter_proxychains",
            True,
            description="Filter [proxychains] noise from stdout/stderr output",
            validator=Boolean(),
        ),
        ConfigValue(
            "custom_shell",
            "",
            description="Custom shell path (used when shell=custom)",
            validator=String(),
        ),
        ConfigValue(
            "args",
            "-c",
            description="Shell arguments (default: -c)",
            validator=String(),
        ),
        ConfigValue(
            "filter_ansi",
            True,
            description="Strip ANSI escape codes from output",
            validator=Boolean(),
        ),
        ConfigValue(
            "filter_pattern",
            "",
            description="Custom regex: remove lines matching this pattern",
            validator=String(),
        ),
        ConfigValue(
            "strip_trailing_whitespace",
            False,
            description="Strip trailing whitespace from each output line",
            validator=Boolean(),
        ),
        ConfigValue(
            "max_lines",
            0,
            description="Truncate output to last N lines (0 = disabled, uses byte limit)",
            validator=Integer(min=0),
        ),
        ConfigValue(
            "tail_lines",
            0,
            description="Show only last N lines in output (0 = disabled)",
            validator=Integer(min=0),
        ),
        ConfigValue(
            "timeout",
            0,
            description="Auto-kill process after N seconds (0 = disabled)",
            validator=Integer(min=0),
        ),
        ConfigValue(
            "cwd",
            "",
            description="Working directory for command (empty = bot's cwd)",
            validator=String(),
        ),
        ConfigValue(
            "env_extra",
            "",
            description="Extra env vars: KEY=VAL KEY2=VAL2 (space-separated)",
            validator=String(),
        ),
        ConfigValue(
            "stdin_eof",
            False,
            description="Close stdin immediately after process start",
            validator=Boolean(),
        ),
        ConfigValue(
            "show_stderr_inline",
            False,
            description="Merge stderr into stdout in order of arrival",
            validator=Boolean(),
        ),
        ConfigValue(
            "show_pid",
            False,
            description="Show process PID in command footer",
            validator=Boolean(),
        ),
        ConfigValue(
            "compact_mode",
            False,
            description="Hide shell/elapsed footer during execution, show on completion",
            validator=Boolean(),
        ),
        ConfigValue(
            "min_edit_interval",
            1.0,
            description="Minimum interval between message edits (seconds)",
            validator=Float(),
        ),
        ConfigValue(
            "idle_refresh",
            10.0,
            description="Silent command (sleep): re-edit this often so its timer keeps ticking (seconds, 0 = off)",
            validator=Float(),
        ),
        ConfigValue(
            "edit_on_newline_only",
            False,
            description="Only edit message when newline arrives in output",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_mode",
            False,
            description="Show commands as a Rich HTML card",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_direct",
            False,
            description="Premium: turn your own message into the finished card (no inline bot; commands up to 1.5 s only)",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_big_output",
            False,
            description="Rich: up to 12000 chars of output in the card (off: 2000)",
            validator=Boolean(),
        ),
        ConfigValue(
            "error_pills",
            False,
            description="Count errors/warnings, red stderr label (rich and plain)",
            validator=Boolean(),
        ),
        ConfigValue(
            "copy_buttons",
            False,
            description="Rich: copy buttons under the finished card",
            validator=Boolean(),
        ),
        ConfigValue(
            "output_file",
            False,
            description="Send the whole output as a file when the message had to cut it",
            validator=Boolean(),
        ),
        ConfigValue(
            "background",
            False,
            description="Enable `-b cmd`: run in background, notify when done",
            validator=Boolean(),
        ),
    )

    async def on_load(self) -> None:
        await super().on_load()
        self.running_commands: dict[tuple[Any, str], dict] = {}
        self.update_tasks: dict[tuple[Any, str], dict[str, asyncio.Task]] = {}
        self.events: dict[str, Any] = {}
        self.button_keys: dict[str, dict] = {}
        self._premium: bool | None = None
        self._direct_off = False
        self._direct_badges = True

        self.kernel.store_module_config_schema(self.name, self.config)
        cfg_dict = await self.kernel.get_module_config(
            self.name,
            {
                "update_interval": 3,
                "shell": "bash",
                "filter_proxychains": True,
                "custom_shell": "",
                "args": "-c",
            },
        )
        self.config.from_dict(cfg_dict)
        clean = {k: v for k, v in self.config.to_dict().items() if v is not None}
        if clean:
            await self.kernel.save_module_config(self.name, clean)

        self.input_form_id = self.kernel.register.inline_temp(
            self._handle_input, ttl=_INPUT_KEY_TTL
        )
        self.next_form_id = self.kernel.register.inline_temp(
            self._handle_next, ttl=_INPUT_KEY_TTL
        )
        self._register_guest_command(
            "t",
            self._guest_cmd_t,
            doc_en="[@N] [command] execute shell command (optional slot @1-@N)",
            doc_uk="[@N] [команда] виконати shell-команду (необов’язковий слот @1-@N)",
            doc_ru="[@N] [кoмaндa] выпoлнить shell кoмaндy (cлoт @1-@N нeoбязaтeлeн)",
        )

    def _register_guest_command(self, cmd: str, handler, **kwargs: Any) -> None:
        reg = self.kernel.register
        if not hasattr(reg, "guest_command"):
            return
        # on_load runs after sync module registration clears current_loading_module.
        prev_mod = getattr(self.kernel, "current_loading_module", None)
        prev_type = getattr(self.kernel, "current_loading_module_type", None)
        if prev_mod is None:
            mod_type = (
                "system"
                if self.name in getattr(self.kernel, "system_modules", {})
                else "user"
            )
            self.kernel.current_loading_module = self.name
            self.kernel.current_loading_module_type = mod_type
        try:
            reg.guest_command(cmd, **kwargs)(handler)
        finally:
            if prev_mod is None:
                self.kernel.current_loading_module = prev_mod
                self.kernel.current_loading_module_type = prev_type

    async def on_unload(self) -> None:
        for tasks in list(self.update_tasks.values()):
            for task in tasks.values():
                if not task.done():
                    task.cancel()
        self.update_tasks.clear()

        for cmd_data in list(self.running_commands.values()):
            for task_key in ("timeout_task", "rich_task"):
                task = cmd_data.get(task_key)
                if task and not task.done():
                    task.cancel()
            proc = cmd_data.get("process")
            if proc and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    if os.name == "nt":
                        proc.kill()
                    else:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        self.running_commands.clear()
        await super().on_unload()

    def _get_config(self) -> ModuleConfig:
        live = getattr(self.kernel, "_live_module_configs", {}).get(self.name)
        return live if live else self.config

    def _L(self, key: str) -> str:
        try:
            code = str(self.kernel.config.get("language", "ru"))
        except Exception:
            code = "ru"
        table = _LABELS.get(code) or _LABELS["en"]
        return table.get(key) or _LABELS["en"][key]

    @staticmethod
    def _slot_key(chat_id: Any, slot: str = "1") -> str:
        return f"{chat_id}:{slot}"

    def _event_for(self, chat_id: Any, slot: str, message_id: Any):
        event = self.events.get(self._slot_key(chat_id, slot))
        if event is None or getattr(event, "id", None) != message_id:
            return None
        return event

    async def _edit_message(
        self,
        chat_id: Any,
        slot: str,
        message_id: Any,
        text: str,
        *,
        event: Any = None,
        **kwargs: Any,
    ) -> Any:
        # Guest messages are owned by the bot and addressed only by inline id.
        if event is None or getattr(event, "id", None) != message_id:
            event = self._event_for(chat_id, slot, message_id)
        if event is not None:
            try:
                if hasattr(event, "safe_edit"):
                    return await event.safe_edit(text, **kwargs)
                return await event.edit(text, **kwargs)
            except Exception as err:
                if _is_guest(event):
                    raise
                self.kernel.logger.debug(f"terminal: event edit failed ({err})")
        return await self.kernel.bot_client.edit_message(
            chat_id, message_id, text, **kwargs
        )

    def _ensure_button_state(
        self, chat_id: Any, slot: str, message_id: Any = None
    ) -> dict[str, Any]:
        slot_key = self._slot_key(chat_id, slot)
        state = self.button_keys.get(slot_key)
        if state is None or (
            message_id is not None and state.get("message_id") != message_id
        ):
            state = {
                "message_id": message_id,
                "stdin": f"terminal_stdin_{uuid.uuid4().hex[:12]}",
                "next": f"terminal_next_{uuid.uuid4().hex[:12]}",
                "exit": uuid.uuid4().hex,
            }
            self.button_keys[slot_key] = state

        target = {"chat_id": chat_id, "slot": slot, "message_id": message_id}
        self.kernel.cache.set(state["stdin"], target, ttl=_INPUT_KEY_TTL)
        self.kernel.cache.set(state["next"], target, ttl=_INPUT_KEY_TTL)
        return state

    def _buttons(
        self,
        chat_id: Any,
        slot: str = "1",
        *,
        running: bool,
        message_id: Any = None,
        rich: bool | None = None,
    ):
        # Inline buttons convert the message into an inline message, breaking rich-card cleanup.
        if rich is None:
            rich = bool(self._get_config().get("rich_mode"))
        if rich or not (self.input_form_id and self.next_form_id):
            return None

        state = self._ensure_button_state(chat_id, slot, message_id)

        s = self.strings
        action = (
            # Reuse token in place across streaming edits to avoid unbounded callback map growth.
            make_cb_button(
                self.kernel,
                f"🛑 {s['stop_button']}",
                self._on_exit_button,
                args=[chat_id, slot],
                ttl=_INPUT_KEY_TTL,
                token=state["exit"],
            )
            if running
            else Button.switch_inline(
                f"⏭ {s['next_command_button']}",
                query=f"{self.next_form_id} {state['next']} ",
                same_peer=True,
            )
        )
        return [
            [
                Button.switch_inline(
                    f"✏️ {s['input_button']}",
                    query=f"{self.input_form_id} {state['stdin']} ",
                    same_peer=True,
                ),
                action,
            ]
        ]

    def _button_target(self, event: Any, key: str) -> dict | None:
        if not key:
            return None
        target = self.kernel.cache.get(key)
        if not target:
            return None
        user_id = getattr(event, "user_id", None)
        if not self.kernel.is_admin(user_id):
            self.kernel.logger.warning(f"terminal: button denied for {user_id}")
            return None
        return target

    async def _on_exit_button(self, call: Any, chat_id: Any, slot: str = "1") -> None:
        with contextlib.suppress(Exception):
            await call.answer(f"☑️ {self.strings['command_stopped']}")
        await self.kill_command(chat_id, slot=slot)

    async def _handle_input(self, event: Any, args: str) -> None:
        key, _, text = (args or "").partition(" ")
        target = self._button_target(event, key)
        if not target or not text:
            return
        ok, err = await self.send_stdin(target["chat_id"], target["slot"], text)
        if not ok:
            self.kernel.logger.warning(
                f"terminal: stdin write failed (slot {target['slot']}): {err}"
            )

    async def _handle_next(self, event: Any, args: str) -> None:
        key, _, text = (args or "").partition(" ")
        command = text.strip()
        target = self._button_target(event, key)
        if not target or not command:
            return
        chat_id = target["chat_id"]
        slot = target["slot"]
        message_id = target.get("message_id")
        await self.run_command(
            chat_id,
            command,
            message_id,
            slot=slot,
            event=self._event_for(chat_id, slot, message_id),
        )

    def _format_output(self, text: str, max_length: int = _PLAIN_CAP) -> str:
        text = str(text).rstrip("\n") if text else ""
        if not text:
            return self.strings["empty"]
        cfg = self._get_config()
        line_limit = cfg.get("max_lines") or cfg.get("tail_lines") or 0
        if line_limit > 0:
            lines = text.split("\n")
            if len(lines) > line_limit:
                text = "...\n" + "\n".join(lines[-line_limit:])
        elif len(text) > max_length:
            tail = text[-max_length:]
            nl = tail.find("\n")
            if 0 <= nl < max_length // 4:
                tail = tail[nl + 1 :]
            text = "...\n" + tail
        return html.escape(text)

    def _build_message(self, cmd_data: dict, *, final: bool = False) -> str:
        stdout_raw = cmd_data["stdout"].decode("utf-8", errors="ignore")
        stderr_raw = cmd_data["stderr"].decode("utf-8", errors="ignore")
        cfg = self._get_config()
        s = self.strings

        stdout_raw = _apply_output_filters(stdout_raw, cfg)
        stderr_raw = _apply_output_filters(stderr_raw, cfg)

        if cfg.get("show_stderr_inline") and stderr_raw.strip():
            stdout_raw = "\n".join(
                p for p in (stdout_raw.rstrip("\n"), stderr_raw.rstrip("\n")) if p
            )
            stderr_raw = ""

        def block(raw: str) -> str:
            return f'<pre><code class="language-bash">{self._format_output(raw)}</code></pre>'

        output = block(stdout_raw)
        if stderr_raw.strip():
            output += f"\n<b>stderr</b>\n<blockquote expandable>{block(stderr_raw)}</blockquote>"

        elapsed = _elapsed(cmd_data)
        cmd_escaped = html.escape(cmd_data["command"])
        shell = html.escape(os.path.basename(_get_shell_path(cfg)))
        slot = cmd_data.get("slot", "1")
        slot_label = f" › <code>@{html.escape(slot)}</code>" if slot != "1" else ""
        exit_code_label = ""

        info = [f"{CUSTOM_EMOJI['🧮']} <code>{elapsed:.2f} {s['seconds']}</code>"]
        if final:
            code = cmd_data["return_code"]
            icon = CUSTOM_EMOJI["done" if code == 0 else "done_error_code"]
            exit_code_label = f"{CUSTOM_EMOJI['📰']} <b>{s['exit_code']}</b> <code>{code}</code>"
        else:
            icon = CUSTOM_EMOJI["loading"]
        info.append(f"{CUSTOM_EMOJI['🉐']} <code>{shell}</code>")
        if cfg.get("show_pid") and cmd_data.get("pid"):
            info.append(f"{CUSTOM_EMOJI['🔎']} PID <code>{cmd_data['pid']}</code>")
        if final and cfg.get("error_pills"):
            n_err = _count_lines(stdout_raw, _ERR_RE) + _count_lines(stderr_raw, _ERR_RE)
            n_warn = _count_lines(stdout_raw, _WARN_RE) + _count_lines(stderr_raw, _WARN_RE)
            if n_err:
                info.append(f"❗ <b>{n_err} {self._L('errors')}</b>")
            if n_warn:
                info.append(f"⚠️ {n_warn} {self._L('warnings')}")

        parts = [
            f"<b>{icon} {s['system_command']}</b>{slot_label}",
            f"<blockquote><code>{cmd_escaped}</code></blockquote>",
        ]
        if exit_code_label:
            parts.append(f"<b>{exit_code_label}</b>")
        parts.append(output)
        if final or not cfg.get("compact_mode"):
            parts.append(f"<blockquote>{' | '.join(info)}</blockquote>")
        text = "\n".join(parts)

        if cmd_data.get("plain_emoji"):
            text = _plain_emoji(text)
        elif cmd_data.get("downgrade_emoji"):
            text = tg_emoji_to_link(text)
        return text

    async def _build_process(
        self, command: str, cfg: ModuleConfig, *, use_setsid: bool = True
    ):
        shell_path = _get_shell_path(cfg)
        shell_args = _get_shell_args(cfg)
        cwd_val = cfg.get("cwd") or None

        env_val = None
        env_extra = cfg.get("env_extra", "")
        if env_extra.strip():
            env_val = os.environ.copy()
            for pair in shlex.split(env_extra):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    env_val[k] = v

        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "cwd": cwd_val,
            "env": env_val,
        }
        if use_setsid and os.name != "nt":
            kwargs["preexec_fn"] = os.setsid

        return await asyncio.create_subprocess_exec(
            shell_path, *shell_args, command, **kwargs
        )

    async def run_command(
        self,
        chat_id: Any,
        command: str,
        message_id: Any = None,
        slot: str = "1",
        event: Any = None,
        background: bool = False,
    ) -> None:
        via_guest = _is_guest(event)
        downgrade_emoji = not await self._is_premium()
        s = self.strings

        key = (chat_id, slot)
        running = self.running_commands.get(key)
        if (
            running is not None
            and not via_guest
            and message_id
            and running.get("message_id") == message_id
        ):
            return
        if running is not None:
            slot_label = f" (@{slot})" if slot != "1" else ""
            busy_text = f"{CUSTOM_EMOJI['🗯']} <i>{s['command_already_running']}{slot_label}</i>"
            if downgrade_emoji:
                busy_text = tg_emoji_to_link(busy_text)
            if via_guest:
                await event.edit(busy_text, parse_mode="html")
            else:
                await self.client.send_message(chat_id, busy_text, parse_mode="html")
            return

        if event is not None:
            self.events[self._slot_key(chat_id, slot)] = event

        try:
            cmd_data: dict[str, Any] = {
                "command": command,
                "slot": slot,
                "stdout": b"",
                "stderr": b"",
                "completed": False,
                "return_code": None,
                "process": None,
                "pid": None,
                "start_time": time.time(),
                "data_event": asyncio.Event(),
                "timeout_task": None,
                "downgrade_emoji": downgrade_emoji,
                "via_guest": via_guest,
                "background": bool(background) and not via_guest,
                "event": (
                    event
                    if event is not None and getattr(event, "id", None) == message_id
                    else None
                ),
            }

            cfg_shell = self._get_config()
            process = await self._build_process(command, cfg_shell, use_setsid=True)
            cmd_data["process"] = process
            cmd_data["pid"] = process.pid
            self.running_commands[key] = cmd_data

            if cfg_shell.get("stdin_eof") and process.stdin:
                process.stdin.close()

            timeout = cfg_shell.get("timeout") or 0
            if timeout > 0:
                async def _kill_timeout(proc=process):
                    await asyncio.sleep(timeout)
                    if proc.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            proc.kill()

                cmd_data["timeout_task"] = asyncio.create_task(_kill_timeout())

            if message_id:
                cmd_data["message_id"] = message_id
                if self._rich_allowed(cmd_data):
                    cmd_data["rich_task"] = asyncio.create_task(
                        self._delayed_rich(chat_id, message_id, cmd_data)
                    )
                elif not await self._show_rich(chat_id, message_id, cmd_data):
                    await self._edit_message(
                        chat_id,
                        slot,
                        message_id,
                        self._build_message(cmd_data),
                        parse_mode="html",
                        event=cmd_data.get("event"),
                        buttons=self._buttons(
                            chat_id,
                            slot,
                            running=True,
                            message_id=message_id,
                            rich=self._rich_allowed(cmd_data),
                        ),
                    )
            else:
                slot_label = f" <code>@{html.escape(slot)}</code>" if slot != "1" else ""
                initial_text = (
                    f"{CUSTOM_EMOJI['loading']} <i>{s['system_command']}</i>{slot_label} "
                    f"<blockquote><code>{html.escape(command)}</code></blockquote>\n"
                    f"{CUSTOM_EMOJI['❄️']} <i>{s['executing']}</i>"
                )
                if downgrade_emoji:
                    initial_text = tg_emoji_to_link(initial_text)
                msg = await self.client.send_message(
                    chat_id,
                    initial_text,
                    parse_mode="html",
                    buttons=self._buttons(chat_id, slot, running=True),
                )
                cmd_data["message_id"] = msg.id
                self.events[self._slot_key(chat_id, slot)] = msg

            update_task = asyncio.create_task(self._update_loop(key))
            read_task = asyncio.create_task(self._read_output(key))
            self.update_tasks[key] = {"update": update_task, "read": read_task}

        except Exception as err:
            error_msg = (
                f"{CUSTOM_EMOJI['🗯']} <i>{s['launch_error']}</i> "
                f"<code>{html.escape(str(err))}</code>"
            )
            if downgrade_emoji:
                error_msg = tg_emoji_to_link(error_msg)
            if via_guest:
                with contextlib.suppress(Exception):
                    await event.edit(error_msg, parse_mode="html")
            elif message_id:
                await self.client.edit_message(
                    chat_id, message_id, error_msg, parse_mode="html"
                )
            else:
                await self.client.send_message(chat_id, error_msg, parse_mode="html")
            self.running_commands.pop(key, None)
            await self.kernel.handle_error(err, message="Terminal command failed")

    async def run_command_piped(self, command: str, quiet: bool = False) -> str:
        try:
            cfg_shell = self._get_config()
            process = await self._build_process(command, cfg_shell, use_setsid=False)
            if cfg_shell.get("stdin_eof") and process.stdin:
                process.stdin.close()

            timeout = cfg_shell.get("timeout") or 0
            if timeout > 0:
                try:
                    await asyncio.wait_for(process.wait(), timeout=timeout)
                except TimeoutError:
                    process.kill()
            stdout, stderr = await process.communicate()

            output = stdout.decode("utf-8", errors="ignore")
            if not quiet:
                output += stderr.decode("utf-8", errors="ignore")
            return _apply_output_filters(output, self._get_config())
        except Exception as err:
            self.kernel.logger.error(f"terminal: piped command error: {err}")
            await self.kernel.handle_error(err, message="Terminal piped command failed")
            return f"Error: {err!s}"

    async def send_stdin(
        self, chat_id: Any, slot: str, text: str
    ) -> tuple[bool, str | None]:
        key = (chat_id, slot)
        if key not in self.running_commands:
            return False, "no_running"
        cmd_data = self.running_commands[key]
        if cmd_data["completed"]:
            return False, "completed"
        process = cmd_data["process"]
        if not process or not process.stdin or process.stdin.is_closing():
            return False, "no_stdin"
        try:
            process.stdin.write((text + "\n").encode())
            await process.stdin.drain()
            return True, None
        except Exception as err:
            self.kernel.logger.error(f"terminal: stdin write error (slot {slot}): {err}")
            return False, str(err)

    async def _read_output(self, key: tuple[Any, str]) -> None:
        if key not in self.running_commands:
            return
        cmd_data = self.running_commands[key]
        process = cmd_data["process"]

        async def _read_stream(stream, is_stderr: bool):
            try:
                while True:
                    chunk = await stream.read(4096)
                    if not chunk:
                        break
                    if is_stderr:
                        cmd_data["stderr"] += chunk
                    else:
                        cmd_data["stdout"] += chunk
                    cmd_data["data_event"].set()
            except Exception as err:
                self.kernel.logger.error(f"terminal: stream read error: {err}")

        try:
            await asyncio.gather(
                _read_stream(process.stdout, False),
                _read_stream(process.stderr, True),
            )
            await process.wait()
            cmd_data["end_time"] = time.time()
            cmd_data["completed"] = True
            cmd_data["return_code"] = process.returncode
            cmd_data["data_event"].set()
        except asyncio.CancelledError:
            pass
        except Exception as err:
            self.kernel.logger.error(f"terminal: read_output error: {err}")
            await self.kernel.handle_error(err, message="Terminal output read failed")
        finally:
            timeout_task = cmd_data.get("timeout_task")
            if timeout_task and not timeout_task.done():
                timeout_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await timeout_task

            rich_task = cmd_data.get("rich_task")
            if rich_task and not rich_task.done() and not cmd_data.get("rich_msg"):
                if "rich_lock" not in cmd_data or not cmd_data["rich_lock"].locked():
                    rich_task.cancel()

            tasks = self.update_tasks.pop(key, None)
            if tasks:
                upd = tasks["update"]
                if not upd.done():
                    upd.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await upd

            # Free the slot before sending the final card so the next command is not blocked during inline round-trip.
            done = self.running_commands.pop(key, None)
            if done is not None:
                await self._send_final(key, done)

    async def _update_loop(self, key: tuple[Any, str]) -> None:
        # Compare raw stdout/stderr lengths (not rendered text) because the footer timer ticks on every poll.
        last_edit = 0.0
        last_edit_stdout_len = 0
        last_edit_stderr_len = 0
        idle_refresh = float(self._get_config().get("idle_refresh") or 0.0)

        while key in self.running_commands:
            cmd_data = self.running_commands[key]
            if cmd_data["completed"]:
                break

            interval = self._get_config().get("update_interval") or 3
            try:
                await asyncio.wait_for(
                    asyncio.shield(cmd_data["data_event"].wait()),
                    timeout=float(interval),
                )
            except (asyncio.TimeoutError, TimeoutError):
                pass
            except asyncio.CancelledError:
                break

            cmd_data["data_event"].clear()
            if cmd_data["completed"]:
                break
            if cmd_data.get("background"):
                continue

            idle = (
                len(cmd_data["stdout"]) == last_edit_stdout_len
                and len(cmd_data["stderr"]) == last_edit_stderr_len
            )
            if idle and (
                idle_refresh <= 0
                or _elapsed(cmd_data) < _RICH_DELAY
                or time.time() - last_edit < idle_refresh
            ):
                continue

            cfg = self._get_config()
            if (
                not idle
                and cfg.get("edit_on_newline_only")
                and not cmd_data["completed"]
            ):
                prev_len = cmd_data.get("_prev_stdout_len", 0)
                if b"\n" not in cmd_data["stdout"][prev_len:]:
                    continue
            cmd_data["_prev_stdout_len"] = len(cmd_data["stdout"])

            min_edit = cfg.get("min_edit_interval") or 1.0
            wait_time = min_edit - (time.time() - last_edit)
            if wait_time > 0:
                try:
                    await asyncio.sleep(wait_time)
                except asyncio.CancelledError:
                    break

            stdout_len = len(cmd_data["stdout"])
            stderr_len = len(cmd_data["stderr"])

            new_text = self._build_message(cmd_data)
            if new_text == cmd_data.get("_last_sent_text"):
                last_edit_stdout_len = stdout_len
                last_edit_stderr_len = stderr_len
                continue
            cmd_data["_last_sent_text"] = new_text
            last_edit_stdout_len = stdout_len
            last_edit_stderr_len = stderr_len

            chat_id = key[0]
            if await self._show_rich(chat_id, cmd_data["message_id"], cmd_data):
                last_edit = time.time()
                continue
            try:
                await self._edit_message(
                    chat_id,
                    cmd_data.get("slot", "1"),
                    cmd_data["message_id"],
                    new_text,
                    parse_mode="html",
                    event=cmd_data.get("event"),
                    buttons=self._buttons(
                        chat_id,
                        cmd_data.get("slot", "1"),
                        running=True,
                        message_id=cmd_data["message_id"],
                        rich=self._rich_allowed(cmd_data),
                    ),
                )
                last_edit = time.time()
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    def _build_rich(
        self, cmd_data: dict, *, final: bool, badges: bool = True
    ) -> str:
        cfg = self._get_config()
        s = self.strings
        out = _apply_output_filters(cmd_data["stdout"].decode("utf-8", errors="ignore"), cfg)
        err = _apply_output_filters(cmd_data["stderr"].decode("utf-8", errors="ignore"), cfg)
        if cfg.get("show_stderr_inline") and err.strip():
            out = "\n".join(p for p in (out.rstrip("\n"), err.rstrip("\n")) if p)
            err = ""

        def badge(text: str, style: str | None = None) -> str:
            if not badges:
                return f"<code>{text}</code>"
            attr = f' style="{style}"' if style else ""
            return f"<tg-badge{attr}>{text}</tg-badge>"

        caps = _caps(cfg)
        cap = caps[min(cmd_data.get("rich_cap_i", 0), len(caps) - 1)]
        if final:
            cmd_data["_cap_used"] = cap

        def fold(title: str, raw: str) -> str:
            raw = raw.rstrip("\n")
            lines = raw.split("\n")
            if len(lines) <= 12 and len(raw) <= 700:
                return f"<pre>{self._format_output(raw, cap)}</pre>"
            if not final:
                tail = "\n".join(lines[-8:])[-600:]
                return f"<pre>{self._format_output(tail)}</pre>"
            return (
                f"<details><summary><b>{title}</b> ({len(lines)})</summary>"
                f"<pre>{self._format_output(raw, cap)}</pre></details>"
            )

        def fold_err(raw: str) -> str:
            raw = raw.rstrip("\n")
            lines = raw.split("\n")
            head = badge("stderr", "danger") if cfg.get("error_pills") else "<b>stderr</b>"
            if not final:
                tail = "\n".join(lines[-8:])[-600:]
                return f"<p>{head}</p>\n<pre>{self._format_output(tail)}</pre>"
            short = len(lines) <= 12 and len(raw) <= 700
            return (
                f"<details{' open' if short else ''}>"
                f"<summary>{head} ({len(lines)})</summary>"
                f"<pre>{self._format_output(raw, cap)}</pre></details>"
            )

        if final:
            code = cmd_data["return_code"]
            ok = code == 0
            icon = CUSTOM_EMOJI["done" if ok else "done_error_code"]
            label = f"{self._L('killed')} ({-code})" if code is not None and code < 0 else f"exit {code}"
            state = badge(label, "success" if ok else "danger")
        else:
            icon = CUSTOM_EMOJI["loading"]
            state = badge("running")

        head = [icon, badge("Terminal", "primary"), state]
        slot = cmd_data.get("slot", "1")
        if slot != "1":
            head.append(badge(f"@{html.escape(slot)}"))

        command = cmd_data["command"]
        prompt = "" if cmd_data.get("via_guest") else "$ "
        shown = (
            f'<pre><code class="language-bash">{prompt}{html.escape(command[:1500])}'
            "</code></pre>"
        )
        if len(command) > 200 or command.count("\n") > 4:
            shown = f"<details><summary><b>command</b></summary>{shown}</details>"

        parts = [f"<blockquote>{' '.join(head)}</blockquote>", shown]
        if out.strip() or not err.strip():
            parts.append(fold("stdout", out))
        if err.strip():
            parts.append(fold_err(err))

        elapsed = _elapsed(cmd_data)
        shell = html.escape(os.path.basename(_get_shell_path(cfg)))
        foot = [badge(f"{elapsed:.2f} {s['seconds']}"), badge(shell)]
        if cfg.get("show_pid") and cmd_data.get("pid"):
            foot.append(badge(f"PID {cmd_data['pid']}"))
        if cmd_data.get("background"):
            foot.append(badge(self._L("bg_started")))
        if final and cfg.get("error_pills"):
            n_err = _count_lines(out, _ERR_RE) + _count_lines(err, _ERR_RE)
            n_warn = _count_lines(out, _WARN_RE) + _count_lines(err, _WARN_RE)
            if n_err:
                foot.append(badge(f"{n_err} {self._L('errors')}", "danger"))
            if n_warn:
                foot.append(badge(f"{n_warn} {self._L('warnings')}"))
        parts.append(f"<p>{' '.join(foot)}</p>")

        if final and badges and cfg.get("copy_buttons"):
            def copy_pill(label: str, value: str) -> str:
                safe = html.escape(value[:_COPY_LIMIT], quote=True)
                return (
                    f'<tg-button type="copy_text" style="link" text="{safe}">'
                    f"{label}</tg-button>"
                )

            pills = [copy_pill(self._L("copy_cmd"), command)]
            if out.strip() and len(out.strip()) <= _COPY_LIMIT:
                pills.append(copy_pill(self._L("copy_out"), out.strip()))
            parts.append(f"<p>{' '.join(pills)}</p>")

        if (
            final
            and cfg.get("output_file")
            and not cmd_data.get("via_guest")
            and (len(out) > cap or len(err) > cap)
        ):
            parts.append(f"<p>{badge(self._L('file'), 'link')}</p>")

        text = "\n".join(parts)
        if cmd_data.get("plain_emoji"):
            text = _plain_emoji(text)
        elif cmd_data.get("downgrade_emoji"):
            text = tg_emoji_to_link(text)
        return text

    def _card_file(self, cmd_data: dict) -> str | None:
        cfg = self._get_config()
        if not cfg.get("output_file"):
            return None
        path = cmd_data.get("out_file")
        if path and os.path.exists(path):
            return path
        out = _apply_output_filters(cmd_data["stdout"].decode("utf-8", errors="ignore"), cfg)
        err = _apply_output_filters(cmd_data["stderr"].decode("utf-8", errors="ignore"), cfg)
        caps = _caps(cfg)
        cap = caps[min(cmd_data.get("rich_cap_i", 0), len(caps) - 1)]
        if len(out) <= cap and len(err) <= cap:
            return None

        body = out + (f"\n--- stderr ---\n{err}" if err.strip() else "")
        name = f"terminal_{cmd_data.get('slot', '1')}_{int(time.time())}.txt"
        path = os.path.join(tempfile.gettempdir(), name)
        with open(path, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(body)
        cmd_data["out_file"] = path
        return path

    async def _embed_file(self, html_text: str, path: str):
        # Rich HTML has no document block tag; append PageBlockDocument to the parsed page.
        try:
            from telethon.extensions import richparser
            from telethon.tl import types as tl_types

            uploaded = await self.kernel.inline._upload_source_as_rich_file(
                "out", path, "document"
            )
            doc = uploaded.document
            msg = richparser.html_to_input_rich_message(html_text, documents=[doc])
            caption = tl_types.PageCaption(
                tl_types.TextPlain(os.path.basename(path)),
                tl_types.TextPlain(""),
            )
            msg.blocks = list(msg.blocks) + [tl_types.PageBlockDocument(doc.id, caption)]
            return msg
        except Exception as err:
            self.kernel.logger.debug(f"terminal: cannot embed file ({err})")
            return None

    def _lower_cap(self, cmd_data: dict) -> bool:
        caps = _caps(self._get_config())
        i = cmd_data.get("rich_cap_i", 0)
        if i + 1 >= len(caps):
            return False
        if max(len(cmd_data["stdout"]), len(cmd_data["stderr"])) <= caps[i + 1]:
            return False
        cmd_data["rich_cap_i"] = i + 1
        return True

    def _rich_markup(self, chat_id: Any, cmd_data: dict):
        # Keyboard is required so Telegram returns an editable inline_message_id.
        slot = cmd_data.get("slot", "1")
        state = self._ensure_button_state(chat_id, slot, cmd_data.get("message_id"))
        s = self.strings
        row = []
        if self.input_form_id:
            row.append(
                Button.switch_inline(
                    f"✏️ {s['input_button']}",
                    query=f"{self.input_form_id} {state['stdin']} ",
                    same_peer=True,
                )
            )
        row.append(
            make_cb_button(
                self.kernel,
                f"🛑 {s['stop_button']}",
                self._on_exit_button,
                args=[chat_id, slot],
                ttl=_INPUT_KEY_TTL,
                token=state["exit"],
            )
        )
        return [row]

    def _rich_allowed(self, cmd_data: dict) -> bool:
        return bool(self._get_config().get("rich_mode")) and not cmd_data.get("rich_off")

    async def _is_premium(self) -> bool:
        if self._premium is None:
            try:
                self._premium = bool(await account_has_premium(self.client))
            except Exception as err:
                self.kernel.logger.debug(f"terminal: premium check failed ({err})")
                return False
        return self._premium

    async def _show_rich_guest(
        self, event: Any, chat_id: Any, cmd_data: dict, *, final: bool
    ) -> bool:
        for _ in range(3):
            text = self._build_rich(cmd_data, final=final)
            page = None
            if final and not cmd_data.get("embed_failed"):
                path = self._card_file(cmd_data)
                if path:
                    page = await self._embed_file(text, path)
                    if page is None:
                        cmd_data["embed_failed"] = True
            kwargs: dict[str, Any] = {
                "html": text,
                "buttons": None if final else self._rich_markup(chat_id, cmd_data),
                "fallback": False,
            }
            if page is not None:
                kwargs["rich_message"] = page
            try:
                await event.edit_rich(**kwargs)
            except TypeError:
                if page is not None:
                    cmd_data["embed_failed"] = True
                    continue
                raise
            except Exception as err:
                msg = str(err)
                if page is not None and "not modified" not in msg.lower():
                    cmd_data["embed_failed"] = True
                    continue
                if "not modified" not in msg.lower():
                    if not cmd_data.get("plain_emoji") and (
                        "EMOJI" in msg or "DOCUMENT_INVALID" in msg
                    ):
                        cmd_data["plain_emoji"] = True
                        continue
                    if self._lower_cap(cmd_data):
                        continue
                    self.kernel.logger.error(f"terminal: guest rich card error: {err}")
                    break
            cmd_data["rich_msg"] = event
            cmd_data["file_in_card"] = page is not None
            return True
        cmd_data["rich_off"] = True
        return False

    async def _show_rich_direct(
        self, event: Any, message_id: Any, cmd_data: dict
    ) -> bool:
        if (
            self._direct_off
            or not self._get_config().get("rich_direct")
            or event is None
            or getattr(event, "id", None) != message_id
            or not getattr(event, "out", False)
            or not await self._is_premium()
        ):
            return False

        variants = [True, False] if self._direct_badges else [False]
        last_err = ""
        for badges in variants:
            for _ in range(2):
                try:
                    await event.edit_rich(
                        html=self._build_rich(cmd_data, final=True, badges=badges),
                        fallback=False,
                    )
                except Exception as err:
                    msg = str(err)
                    if "not modified" in msg.lower():
                        return True
                    if not cmd_data.get("plain_emoji") and (
                        "EMOJI" in msg or "DOCUMENT_INVALID" in msg
                    ):
                        cmd_data["plain_emoji"] = True
                        continue
                    last_err = msg
                    break
                if not badges and self._direct_badges:
                    self._direct_badges = False
                return True

        if "RICH_MESSAGE" in last_err or "PREMIUM" in last_err:
            self._direct_off = True
        return False

    async def _delayed_rich(self, chat_id: Any, message_id: Any, cmd_data: dict) -> None:
        try:
            await asyncio.sleep(_RICH_DELAY)
            if cmd_data["completed"] or cmd_data.get("rich_msg") is not None:
                return
            if not await self._show_rich(chat_id, message_id, cmd_data):
                await self._edit_message(
                    chat_id,
                    cmd_data.get("slot", "1"),
                    message_id,
                    self._build_message(cmd_data),
                    parse_mode="html",
                    event=cmd_data.get("event"),
                    buttons=self._buttons(
                        chat_id,
                        cmd_data.get("slot", "1"),
                        running=True,
                        message_id=message_id,
                        rich=self._rich_allowed(cmd_data),
                    ),
                )
        except asyncio.CancelledError:
            pass
        except Exception as err:
            self.kernel.logger.debug(f"terminal: delayed rich card failed ({err})")

    async def _show_rich(
        self, chat_id: Any, message_id: Any, cmd_data: dict, *, final: bool = False
    ) -> bool:
        if not self._rich_allowed(cmd_data):
            return False
        if (
            not final
            and cmd_data.get("rich_msg") is None
            and time.time() - cmd_data["start_time"] < _RICH_DELAY
        ):
            return True
        lock = cmd_data.setdefault("rich_lock", asyncio.Lock())
        async with lock:
            return await self._show_rich_locked(
                chat_id, message_id, cmd_data, final=final
            )

    async def _show_rich_locked(
        self, chat_id: Any, message_id: Any, cmd_data: dict, *, final: bool
    ) -> bool:
        if cmd_data.get("rich_off"):
            return False
        event = cmd_data.get("event") or self._event_for(
            chat_id, cmd_data.get("slot", "1"), message_id
        )
        if _is_guest(event):
            return await self._show_rich_guest(event, chat_id, cmd_data, final=final)

        card = cmd_data.get("rich_msg")
        if (
            card is None
            and final
            and _elapsed(cmd_data) <= _RICH_DELAY
            and await self._show_rich_direct(event, message_id, cmd_data)
        ):
            return True

        text = self._build_rich(cmd_data, final=final)
        page = None
        if final and not cmd_data.get("embed_failed"):
            path = self._card_file(cmd_data)
            if path:
                page = await self._embed_file(text, path)
                if page is None:
                    cmd_data["embed_failed"] = True
        try:
            if card is None:
                result = await self.kernel.inline.rich_form(
                    event if event is not None else chat_id,
                    None if page is not None else text,
                    buttons=None if final else self._rich_markup(chat_id, cmd_data),
                    reply_to=getattr(event, "reply_to", None),
                    ttl=_INPUT_KEY_TTL,
                    rich_message=page,
                )
                if not (result and result[0]):
                    if page is not None:
                        cmd_data["embed_failed"] = True
                        return await self._show_rich_locked(
                            chat_id, message_id, cmd_data, final=final
                        )
                    if self._lower_cap(cmd_data):
                        return await self._show_rich_locked(
                            chat_id, message_id, cmd_data, final=final
                        )
                    cmd_data["rich_off"] = True
                    return False
                cmd_data["rich_msg"] = result[1]
                cmd_data["file_in_card"] = page is not None
                return True

            inline_id = getattr(card, "inline_message_id", None)
            if inline_id is not None:
                await self.kernel.bot_client.edit_rich_message(
                    _normalize_inline_message_id(inline_id),
                    html=None if page is not None else text,
                    rich_message=page,
                    buttons=None if final else self._rich_markup(chat_id, cmd_data),
                    fallback=False,
                )
                cmd_data["file_in_card"] = page is not None
            elif final:
                result = await self.kernel.inline.rich_form(
                    chat_id,
                    None if page is not None else text,
                    ttl=_INPUT_KEY_TTL,
                    rich_message=page,
                )
                if result and result[0]:
                    cmd_data["file_in_card"] = page is not None
                    await self.client.delete_messages(chat_id, card.message_id)
        except Exception as err:
            msg = str(err)
            if page is not None and "not modified" not in msg.lower():
                cmd_data["embed_failed"] = True
                return await self._show_rich_locked(
                    chat_id, message_id, cmd_data, final=final
                )
            if not cmd_data.get("plain_emoji") and (
                "EMOJI" in msg or "DOCUMENT_INVALID" in msg
            ):
                cmd_data["plain_emoji"] = True
                return await self._show_rich_locked(
                    chat_id, message_id, cmd_data, final=final
                )
            if "not modified" not in msg.lower():
                if self._lower_cap(cmd_data):
                    return await self._show_rich_locked(
                        chat_id, message_id, cmd_data, final=final
                    )
                self.kernel.logger.error(f"terminal: rich card error: {err}")
                if card is None:
                    cmd_data["rich_off"] = True
                    return False
        return True

    async def _send_final(self, key: tuple[Any, str], cmd_data: dict) -> None:
        try:
            await self._send_final_inner(key, cmd_data)
        finally:
            try:
                await self._after_final(key, cmd_data)
            except Exception as err:
                self.kernel.logger.debug(f"terminal: after-final failed ({err})")

    async def _after_final(self, key: tuple[Any, str], cmd_data: dict) -> None:
        tmp = cmd_data.get("out_file")
        # Never send files via user client in guest mode (would expose the account).
        if cmd_data.get("via_guest"):
            if tmp:
                with contextlib.suppress(OSError):
                    os.remove(tmp)
            return

        chat_id = key[0]
        cfg = self._get_config()
        card = cmd_data.get("rich_msg")
        card_id = getattr(card, "message_id", None)
        if cfg.get("output_file") and not cmd_data.get("file_in_card"):
            out = _apply_output_filters(
                cmd_data["stdout"].decode("utf-8", errors="ignore"), cfg
            )
            err = _apply_output_filters(
                cmd_data["stderr"].decode("utf-8", errors="ignore"), cfg
            )
            cap = (
                _PLAIN_CAP
                if cmd_data.get("rich_off") or "_cap_used" not in cmd_data
                else cmd_data["_cap_used"]
            )
            if len(out) > cap or len(err) > cap:
                body = out + (f"\n--- stderr ---\n{err}" if err.strip() else "")
                data = io.BytesIO(body.encode("utf-8", errors="replace"))
                data.name = f"terminal_{cmd_data.get('slot', '1')}_{int(time.time())}.txt"
                try:
                    await self.client.send_file(
                        chat_id,
                        data,
                        caption=cmd_data["command"][:200],
                        force_document=True,
                        reply_to=card_id or cmd_data.get("message_id"),
                    )
                except Exception:
                    with contextlib.suppress(Exception):
                        data.seek(0)
                        await self.client.send_file(
                            chat_id,
                            data,
                            caption=cmd_data["command"][:200],
                            force_document=True,
                        )
        if tmp:
            with contextlib.suppress(OSError):
                os.remove(tmp)
        if cmd_data.get("background"):
            await self._notify_background(chat_id, cmd_data)

    async def _notify_background(self, chat_id: Any, cmd_data: dict) -> None:
        code = cmd_data.get("return_code")
        ok = code == 0
        card = cmd_data.get("rich_msg")
        target_id = getattr(card, "message_id", None) or cmd_data.get("message_id")
        link = _msg_link(chat_id, target_id)
        command = cmd_data["command"]
        short = html.escape(command[:80] + ("…" if len(command) > 80 else ""))
        word = self._L("done") if ok else self._L("failed")
        elapsed = f"{_elapsed(cmd_data):.2f} {self.strings['seconds']}"

        if self._get_config().get("rich_mode") and not cmd_data.get("rich_off"):
            def badge(text: str, style: str | None = None) -> str:
                attr = f' style="{style}"' if style else ""
                return f"<tg-badge{attr}>{html.escape(str(text))}</tg-badge>"

            icon = CUSTOM_EMOJI["done" if ok else "done_error_code"]
            head = " ".join(
                [
                    icon,
                    badge("Terminal", "primary"),
                    badge(word, "success" if ok else "danger"),
                    badge(f"exit {code}", "success" if ok else "danger"),
                ]
            )
            parts = [
                f"<blockquote>{head}</blockquote>",
                f'<pre><code class="language-bash">$ {short}</code></pre>',
                f"<p>{badge(elapsed)} {badge(self._L('bg_started'))}</p>",
            ]
            if link:
                parts.append(
                    "<tg-button-row>"
                    f'<tg-button type="url" style="primary" url="{link}">'
                    f"{html.escape(self._L('to_terminal'))}</tg-button>"
                    "</tg-button-row>"
                )
            text = "\n".join(parts)
            if cmd_data.get("plain_emoji"):
                text = _plain_emoji(text)
            elif cmd_data.get("downgrade_emoji"):
                text = tg_emoji_to_link(text)
            try:
                result = await self.kernel.inline.rich_form(
                    chat_id,
                    text,
                    reply_to=target_id if isinstance(target_id, int) else None,
                    ttl=_INPUT_KEY_TTL,
                )
                if result and result[0]:
                    return
            except Exception as err:
                self.kernel.logger.debug(f"terminal: rich notification failed ({err})")

        mark = "✅" if ok else "❌"
        where = f' · <a href="{link}">{html.escape(self._L("to_terminal"))}</a>' if link else ""
        await self.client.send_message(
            chat_id,
            f"{mark} <b>{word}</b> · <code>{short}</code> · exit {code} · {elapsed}{where}",
            parse_mode="html",
            reply_to=target_id if isinstance(target_id, int) else None,
        )

    async def _send_final_inner(self, key: tuple[Any, str], cmd_data: dict) -> None:
        chat_id = key[0]
        slot = cmd_data.get("slot", "1")
        if await self._show_rich(chat_id, cmd_data["message_id"], cmd_data, final=True):
            return

        buttons = self._buttons(
            chat_id,
            slot,
            running=False,
            message_id=cmd_data["message_id"],
            rich=self._rich_allowed(cmd_data),
        )
        try:
            await self._edit_message(
                chat_id,
                slot,
                cmd_data["message_id"],
                self._build_message(cmd_data, final=True),
                parse_mode="html",
                event=cmd_data.get("event"),
                buttons=buttons,
            )
        except Exception as err:
            self.kernel.logger.error(f"terminal: final edit error: {err}")

    async def kill_command(
        self, chat_id: Any, slot: str = "1", message_id: Any = None
    ) -> None:
        s = self.strings
        if slot == "all":
            keys = [k for k in self.running_commands if k[0] == chat_id]
            if not keys:
                msg_text = f"{CUSTOM_EMOJI['🗯']} <i>{s['no_running_commands']}</i>"
                if message_id:
                    await self.client.edit_message(
                        chat_id, message_id, msg_text, parse_mode="html"
                    )
                else:
                    await self.client.send_message(chat_id, msg_text, parse_mode="html")
                return
            await asyncio.gather(
                *[self._kill_one(chat_id, k[1]) for k in keys],
                return_exceptions=True,
            )
            if message_id:
                await self.client.edit_message(
                    chat_id,
                    message_id,
                    f"{CUSTOM_EMOJI['☑️']} <i>{s['command_stopped']} ({len(keys)})</i>",
                    parse_mode="html",
                )
            return

        await self._kill_one(chat_id, slot, message_id)

    async def _kill_one(
        self, chat_id: Any, slot: str, message_id: Any = None
    ) -> None:
        s = self.strings
        key = (chat_id, slot)
        if key not in self.running_commands:
            if message_id:
                await self.client.edit_message(
                    chat_id,
                    message_id,
                    f"{CUSTOM_EMOJI['🗯']} <i>{s['no_running_commands']}</i>",
                    parse_mode="html",
                )
            return

        cmd_data = self.running_commands[key]
        if cmd_data["completed"]:
            if message_id:
                await self.client.edit_message(
                    chat_id,
                    message_id,
                    f"{CUSTOM_EMOJI['💬']} <i>{s['already_completed']}</i>",
                    parse_mode="html",
                )
            return

        try:
            process = cmd_data["process"]
            if process and process.returncode is None:
                if os.name == "nt":
                    process.terminate()
                    await asyncio.sleep(1)
                    if process.returncode is None:
                        process.kill()
                else:
                    with contextlib.suppress(ProcessLookupError, OSError):
                        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                        await asyncio.sleep(1)
                        if process.returncode is None:
                            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), timeout=5.0)

            if message_id:
                await self.client.edit_message(
                    chat_id,
                    message_id,
                    f"{CUSTOM_EMOJI['☑️']} <i>{s['command_stopped']}</i>",
                    parse_mode="html",
                )
        except Exception as err:
            error_msg = (
                f"{CUSTOM_EMOJI['🗯']} <i>{s['stop_error']}</i> "
                f"<pre>{html.escape(str(err))}</pre>"
            )
            if message_id:
                await self.client.edit_message(
                    chat_id, message_id, error_msg, parse_mode="html"
                )
            await self.kernel.handle_error(err, message="Terminal kill command failed")

    async def _guest_cmd_t(self, event: Event) -> None:
        command_text = event.raw_text
        try:
            message = await event.reply("🤔")
        except Exception as err:
            self.kernel.logger.error(f"terminal: guest reply failed: {err}")
            await self.kernel.handle_error(err, message="terminal guest reply failed")
            return
        if message is None or not hasattr(message, "edit"):
            return

        # Assign raw_text (not .text) so markdown parsing does not mangle arguments like __init__.py.
        message.raw_text = command_text
        message.guest_mode = True
        try:
            await self.cmd_t(message)
        except Exception as err:
            self.kernel.logger.error(f"terminal: guest run failed: {err}")
            await self.kernel.handle_error(err, message="terminal guest run failed")
            with contextlib.suppress(Exception):
                await message.edit(
                    f"⚠️ <code>{html.escape(str(err))}</code>", parse_mode="html"
                )

    @loader.command(
        "t",
        doc_en="[@N] [-b] [command] execute shell command (optional slot @1-@N, -b = background)",
        doc_uk="[@N] [-b] [команда] виконати shell-команду (слот @1-@N, -b — у фоні)",
        doc_ru="[@N] [-b] [кoмaндa] выпoлнить shell кoмaндy (cлoт @1-@N, -b — в фoнe)",
    )
    async def cmd_t(self, event: Event) -> None:
        args = event.raw_text.split(maxsplit=1)
        pipe_input = getattr(event, "pipe_input", None)
        piped = getattr(event, "piped", False)

        if len(args) < 2:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{self.strings['command_not_specified']}</i>",
                parse_mode="html",
            )
            return

        slot, cmd = _parse_slot(args[1])
        quiet = False
        background = False
        flags = ("-q ", "-b ") if self._get_config().get("background") else ("-q ",)
        while cmd.startswith(flags):
            if cmd.startswith("-q "):
                quiet = True
            else:
                background = True
            cmd = cmd[3:]

        if pipe_input:
            cmd = f"{pipe_input}\n{cmd}"

        if not cmd.strip():
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{self.strings['command_not_specified']}</i>",
                parse_mode="html",
            )
            return

        if piped:
            output = await self.run_command_piped(cmd, quiet=quiet)
            await event.edit(output if output else "done")
        else:
            await self.run_command(
                event.chat_id,
                cmd,
                event.id,
                slot=slot,
                event=event,
                background=background,
            )

    @loader.command(
        "iterm",
        alias="it",
        doc_en="[...] invoke `@bot t ...` in guest mode (runs via the inline bot)",
        doc_uk="[...] викликати `@bot t ...` у guest-режимі (виконує inline-бот)",
        doc_ru="[...] вызвaть `@bot t ...` в guest-peжимe (выпoлняeт inline-бoт)",
    )
    async def cmd_iterm(self, event: Event) -> None:
        bot_username = (self.kernel.config.get("inline_bot_username") or "").lstrip("@")
        if not bot_username:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{self.strings['iterm_no_bot']}</i>",
                parse_mode="html",
            )
            return

        parts = event.raw_text.split(maxsplit=1)
        rest = parts[1] if len(parts) > 1 else ""
        guest_text = f"@{bot_username} t {rest}".strip()

        try:
            await self.client.send_message(
                event.chat_id,
                guest_text,
                reply_to=getattr(event, "reply_to_msg_id", None),
            )
        except Exception as err:
            await self.kernel.handle_error(err, message="iterm guest invoke failed")
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{self.strings['iterm_no_bot']}</i>",
                parse_mode="html",
            )
            return

        with contextlib.suppress(Exception):
            await event.delete()

    @loader.command(
        "tkill",
        doc_en="[@N|@all] stop running terminal command(s)",
        doc_uk="[@N|@all] зупинити запущені команди термінала",
        doc_ru="[@N|@all] ocтaнoвить выпoлняeмyю кoмaндy тepминaлa",
    )
    async def cmd_tkill(self, event: Event) -> None:
        args = event.raw_text.split(maxsplit=1)
        rest = args[1].strip() if len(args) > 1 else ""
        slot, _ = _parse_slot(rest) if rest else ("1", "")
        await self.kill_command(event.chat_id, slot=slot, message_id=event.id)

    @loader.command(
        "ti",
        doc_en="[@N] <text> send text to stdin of a running command",
        doc_uk="[@N] <текст> надіслати текст у stdin запущеної команди",
        doc_ru="[@N] <тeкcт> oтпpaвить тeкcт в stdin зaпyщeннoй кoмaнды",
    )
    async def cmd_ti(self, event: Event) -> None:
        args = event.raw_text.split(maxsplit=1)
        s = self.strings
        if len(args) < 2:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{s['command_not_specified']}</i>",
                parse_mode="html",
            )
            return

        slot, text = _parse_slot(args[1])
        ok, err = await self.send_stdin(event.chat_id, slot, text)
        slot_label = f" <code>@{html.escape(slot)}</code>" if slot != "1" else ""

        if ok:
            msg = f"{CUSTOM_EMOJI['☑️']} <i>stdin{slot_label} ← </i><code>{html.escape(text)}</code>"
        elif err == "no_running":
            msg = f"{CUSTOM_EMOJI['🗯']} <i>{s['no_running_commands']}{slot_label}</i>"
        elif err == "completed":
            msg = f"{CUSTOM_EMOJI['💬']} <i>{s['already_completed']}{slot_label}</i>"
        elif err == "no_stdin":
            msg = f"{CUSTOM_EMOJI['⚠️']} <i>stdin{slot_label} closed (stdin_eof enabled?)</i>"
        else:
            msg = f"{CUSTOM_EMOJI['🗯']} <i>stdin error{slot_label}:</i> <code>{html.escape(str(err))}</code>"

        await event.edit(msg, parse_mode="html")