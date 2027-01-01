# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01
# name: terminal
from __future__ import annotations

# requires:
# author: @Hairpin00
# version: 3.1.2
# description: en: Terminal commands with real-time output streaming, parallel slots and stdin input / ru: Терминальные команды с потоковым выводом в реальном времени, параллельными слотами и вводом stdin / uk: Термінальні команди з потоковим виведенням у реальному часі, паралельними слотами та введенням stdin
import asyncio
import contextlib
import html
import os
import re
import shlex
import signal
import time
import uuid
from typing import Any

from telethon import Button

from core_inline.api.inline import make_cb_button
from core.lib.types.inline_message import _normalize_inline_message_id
from core.lib.loader.module_config import (
    Boolean,
    Choice,
    ConfigValue,
    Float,
    Integer,
    ModuleConfig,
    String,
)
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

# How long (seconds) an "input" button keeps pointing at its terminal slot.
_INPUT_KEY_TTL = 3600


def _filter_proxychains_output(text: str) -> str:
    """Remove lines containing [proxychains] markers from output."""
    if not text:
        return text
    return "\n".join(line for line in text.split("\n") if "[proxychains]" not in line)


def _filter_ansi(text: str) -> str:
    """Strip ANSI escape codes from text."""
    if not text:
        return text
    return ANSI_RE.sub("", text)


def _filter_by_pattern(text: str, pattern: str) -> str:
    """Remove lines matching a custom regex pattern."""
    if not text or not pattern:
        return text
    try:
        return "\n".join(
            line for line in text.split("\n") if not re.search(pattern, line)
        )
    except re.error:
        # Invalid regex - return text unchanged; not a runtime error.
        return text


def _strip_trailing_whitespace(text: str) -> str:
    """Strip trailing spaces and tabs from each line."""
    if not text:
        return text
    return "\n".join(line.rstrip(" \t") for line in text.split("\n"))


def _truncate_lines(text: str, max_lines: int) -> str:
    """Return last max_lines lines. If max_lines <= 0, return text unchanged."""
    if max_lines <= 0 or not text:
        return text
    lines = text.split("\n")
    if len(lines) <= max_lines:
        return text
    return "\n".join(lines[-max_lines:])


def _apply_output_filters(text: str, cfg) -> str:
    """Apply all configured output filters in order."""
    if cfg.get("filter_ansi", True):
        text = _filter_ansi(text)
    if cfg.get("filter_proxychains", True):
        text = _filter_proxychains_output(text)
    if cfg.get("strip_trailing_whitespace"):
        text = _strip_trailing_whitespace(text)
    pattern = cfg.get("filter_pattern", "")
    if pattern:
        text = _filter_by_pattern(text, pattern)
    return text


def _get_shell_path(cfg) -> str:
    """Return effective shell path: custom_shell when shell=custom, else shell name."""
    shell = cfg.get("shell") or "bash"
    if shell == "custom":
        return cfg.get("custom_shell") or shell
    return shell


def _get_shell_args(cfg) -> list[str]:
    """Return shell arguments as a list (supports multi-part via shlex.split)."""
    args_str = cfg.get("args") or "-c"
    return shlex.split(args_str)


def _elapsed(cmd_data: dict) -> float:
    """Command run time. Stops when the process exits, so the time spent
    sending or editing the Telegram message is not counted."""
    end = cmd_data.get("end_time") or time.time()
    return end - cmd_data["start_time"]


# A rich card costs an inline-bot round trip. Commands that finish within
# this many seconds get a single, already final card instead of a "running"
# card that is edited right after.
_RICH_DELAY = 1.5

_TG_EMOJI_RE = re.compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.S)


def _plain_emoji(text: str) -> str:
    """Replace premium emoji tags with their ordinary fallback characters."""
    return _TG_EMOJI_RE.sub(r"\1", text)


def _is_guest(event) -> bool:
    return bool(getattr(event, "guest_mode", False))


_ERR_RE = re.compile(
    r"(?:^|\W)(?:error|fatal|failed|exception)\s*[:!]|traceback \(most recent|^\s*E: ",
    re.I,
)
_WARN_RE = re.compile(r"(?:^|\W)warning\s*[:!]|^\s*W: ", re.I)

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

# How much output the final card may carry (inside a folded block). Telegram
# may refuse a big rich message, so a refused card is retried with the next,
# smaller cap; what still does not fit goes as a file.
_RICH_CAPS = (12000, 3500, 1800)
_PLAIN_CAP = 2000
_COPY_LIMIT = 256  # Telegram's limit for a copy button


def _caps(cfg) -> tuple:
    """Output caps for a rich card, biggest first."""
    return _RICH_CAPS if cfg.get("rich_big_output") else (_PLAIN_CAP,)


def _msg_link(chat_id, message_id):
    """t.me link to a message, only possible in supergroups/channels."""
    cid = str(chat_id)
    if message_id and cid.startswith("-100"):
        return f"https://t.me/c/{cid[4:]}/{message_id}"
    return None


def _count_lines(text: str, pattern) -> int:
    return sum(1 for line in text.split("\n") if pattern.search(line))


def _parse_slot(text: str) -> tuple[str, str]:
    """
    Parse optional '@N' slot prefix from command text.

    Examples:
        '@2 ls -la'  → ('2', 'ls -la')
        '@all'       → ('all', '')       ← for tkill @all
        'ls -la'     → ('1', 'ls -la')   ← default slot
        ''           → ('1', '')
    """
    text = text.strip()
    if text.startswith("@"):
        parts = text.split(maxsplit=1)
        slot = parts[0][1:]  # strip leading '@'
        rest = parts[1] if len(parts) > 1 else ""
        return slot, rest
    return "1", text


def register(kernel):
    client = kernel.client
    logger = kernel.logger

    lang = Strings(kernel, {"name": "terminal"})

    config = ModuleConfig(
        ConfigValue(
            "update_interval",
            3,
            description=lambda: lang["config_update_interval"],
            validator=Integer(min=1, max=30),
        ),
        ConfigValue(
            "shell",
            "bash",
            description=lambda: "Shell to use for command execution",
            validator=Choice(choices=["zsh", "sh", "fish", "dash", "bash", "custom"]),
        ),
        ConfigValue(
            "filter_proxychains",
            True,
            description=lambda: "Filter [proxychains] noise from stdout/stderr output",
            validator=Boolean(),
        ),
        ConfigValue(
            "custom_shell",
            "",
            description=lambda: "Custom shell path (used when shell=custom)",
            validator=String(),
        ),
        ConfigValue(
            "args",
            "-c",
            description=lambda: "Shell arguments (default: -c)",
            validator=String(),
        ),
        # Filters
        ConfigValue(
            "filter_ansi",
            True,
            description=lambda: "Strip ANSI escape codes from output",
            validator=Boolean(),
        ),
        ConfigValue(
            "filter_pattern",
            "",
            description=lambda: "Custom regex: remove lines matching this pattern",
            validator=String(),
        ),
        ConfigValue(
            "strip_trailing_whitespace",
            False,
            description=lambda: "Strip trailing whitespace from each output line",
            validator=Boolean(),
        ),
        ConfigValue(
            "max_lines",
            0,
            description=lambda: "Truncate output to last N lines (0 = disabled, uses byte limit)",
            validator=Integer(min=0),
        ),
        ConfigValue(
            "tail_lines",
            0,
            description=lambda: "Show only last N lines in output (0 = disabled)",
            validator=Integer(min=0),
        ),
        # Process
        ConfigValue(
            "timeout",
            0,
            description=lambda: "Auto-kill process after N seconds (0 = disabled)",
            validator=Integer(min=0),
        ),
        ConfigValue(
            "cwd",
            "",
            description=lambda: "Working directory for command (empty = bot's cwd)",
            validator=String(),
        ),
        ConfigValue(
            "env_extra",
            "",
            description=lambda: "Extra env vars: KEY=VAL KEY2=VAL2 (space-separated)",
            validator=String(),
        ),
        ConfigValue(
            "stdin_eof",
            False,
            description=lambda: "Close stdin immediately after process start",
            validator=Boolean(),
        ),
        # Display
        ConfigValue(
            "show_stderr_inline",
            False,
            description=lambda: "Merge stderr into stdout in order of arrival",
            validator=Boolean(),
        ),
        ConfigValue(
            "show_pid",
            False,
            description=lambda: "Show process PID in command footer",
            validator=Boolean(),
        ),
        ConfigValue(
            "compact_mode",
            False,
            description=lambda: "Hide shell/elapsed footer during execution, show on completion",
            validator=Boolean(),
        ),
        # Throttling
        ConfigValue(
            "min_edit_interval",
            1.0,
            description=lambda: "Minimum interval between message edits (seconds)",
            validator=Float(),
        ),
        ConfigValue(
            "edit_on_newline_only",
            False,
            description=lambda: "Only edit message when newline arrives in output",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_mode",
            False,
            description=lambda: "Show commands as a Rich HTML card",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_direct",
            False,
            description=lambda: "Premium: turn your own message into the finished card (no inline bot)",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_big_output",
            False,
            description=lambda: "Rich: up to 12000 chars of output in the card (off: 2000)",
            validator=Boolean(),
        ),
        ConfigValue(
            "error_pills",
            False,
            description=lambda: "Count errors/warnings, red stderr label (rich and plain)",
            validator=Boolean(),
        ),
        ConfigValue(
            "copy_buttons",
            False,
            description=lambda: "Rich: copy buttons under the finished card",
            validator=Boolean(),
        ),
        ConfigValue(
            "output_file",
            False,
            description=lambda: "Send the whole output as a file when the message had to cut it",
            validator=Boolean(),
        ),
        ConfigValue(
            "background",
            False,
            description=lambda: "Enable `Mt -b cmd`: run in background, notify when done",
            validator=Boolean(),
        ),
    )

    async def _startup():
        # Register schema FIRST so save_module_config doesn't crash on new keys
        kernel.store_module_config_schema(__name__, config)
        cfg_dict = await kernel.get_module_config(
            __name__,
            {
                "update_interval": 3,
                "shell": "bash",
                "filter_proxychains": True,
                "custom_shell": "",
                "args": "-c",
            },
        )
        config.from_dict(cfg_dict)
        clean = {k: v for k, v in config.to_dict().items() if v is not None}
        if clean:
            await kernel.save_module_config(__name__, clean)

    asyncio.create_task(_startup())

    def _get_config() -> ModuleConfig:
        """Always get the live config if available."""
        live = getattr(kernel, "_live_module_configs", {}).get(__name__)
        return live if live else config

    def _L(key: str) -> str:
        try:
            code = str(kernel.config.get("language", "ru"))
        except Exception:
            code = "ru"
        table = _LABELS.get(code) or _LABELS["en"]
        return table.get(key) or _LABELS["en"][key]

    class TerminalModule:
        def __init__(self):
            # Keys are (chat_id, slot) tuples to support parallel execution.
            # slot is a string, default "1".
            self.running_commands: dict = {}
            self.update_tasks: dict = {}
            self.input_form_id: str | None = None
            # Inline forms behind the "exit" and "next command" buttons.
            self.exit_form_id: str | None = None
            self.next_form_id: str | None = None
            # Message events of running slots, so edits go through the event
            # itself (guest/inline messages are not editable by id).
            self.events: dict[str, Any] = {}
            # Cache keys of the buttons of the last message of a slot, so
            # every edit of a running command reuses the same keys instead of
            # filling the shared kernel cache with one entry per edit.
            self.button_keys: dict[str, dict] = {}
            # Premium status of the account (asked once), and whether Telegram
            # has refused a direct rich edit from it.
            self._premium: bool | None = None
            self._direct_off = False
            # <tg-button> badges are bot-card markup; a user account may be
            # refused them. Learned once, then direct edits use <code> badges.
            self._direct_badges = True

        @staticmethod
        def _slot_key(chat_id, slot: str = "1") -> str:
            return f"{chat_id}:{slot}"

        async def _edit_message(
            self,
            chat_id,
            slot: str,
            message_id,
            text: str,
            *,
            event=None,
            **kwargs: Any,
        ) -> Any:
            """Edit a terminal message through whoever owns it.

            A guest message belongs to the bot and is addressed only by its
            inline id, so it is edited through its event and never by
            chat/message id (that would hit some other message).
            """
            if event is None or getattr(event, "id", None) != message_id:
                event = self._event_for(chat_id, slot, message_id)
            if event is not None:
                try:
                    return await event.edit(text, **kwargs)
                except Exception as e:
                    if _is_guest(event):
                        raise
                    logger.debug(f"terminal: event edit failed ({e})")
            return await kernel.bot_client.edit_message(
                chat_id, message_id, text, **kwargs
            )

        def _event_for(self, chat_id, slot: str, message_id):
            """Return the slot's event, but only if it is *message_id*.

            Guest/inline messages cannot be edited by id, so the message
            event is what makes them editable. A stale button must never
            borrow the event of a message that replaced it.
            """
            event = self.events.get(self._slot_key(chat_id, slot))
            if event is None or getattr(event, "id", None) != message_id:
                return None
            return event

        def _buttons(
            self,
            chat_id,
            slot: str = "1",
            *,
            running: bool,
            message_id=None,
            rich: bool | None = None,
        ):
            """Build the button row shown under every terminal message.

            ``[stdin] [exit | next command]``

            * stdin - opens the bot's inline mode in the same chat, what the
              user types is written to the slot's stdin.
            * next command - the same inline input, but the typed text is
              executed as a new command in this very message, so a chat keeps
              one scrolling terminal instead of a message per command. Shown
              instead of exit once the command has stopped.
            * exit - a callback button that stops the slot, i.e. ``tkill``
              without the arguments. The pressed data is only a token from
              ``kernel.inline_callback_map``, the slot travels in the args.

            Switch-inline buttons take the chat id and slot from a cache
            entry keyed by the uuid embedded in the query, because an inline
            update carries no chat id.
            """
            # Buttons turn the live message into a separate inline message, and
            # the rich card then cannot delete it by the original id.
            # ``rich`` says whether *this* command still uses a rich card: once
            # Telegram refused the card (rich_off) the plain message is all
            # that is left, and it needs its buttons.
            if rich is None:
                rich = bool(_get_config().get("rich_mode"))
            if rich:
                return None

            if not (self.input_form_id and self.next_form_id):
                return None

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
            kernel.cache.set(state["stdin"], target, ttl=_INPUT_KEY_TTL)
            kernel.cache.set(state["next"], target, ttl=_INPUT_KEY_TTL)

            action = (
                # The token is reused on every edit of the same message and
                # only refreshed in place, otherwise a streaming command would
                # register one callback token per edit.
                make_cb_button(
                    kernel,
                    f"🛑 {lang['stop_button']}",
                    self._on_exit_button,
                    args=[chat_id, slot],
                    ttl=_INPUT_KEY_TTL,
                    token=state["exit"],
                )
                if running
                else Button.switch_inline(
                    f"⏭ {lang['next_command_button']}",
                    query=f"{self.next_form_id} {state['next']} ",
                    same_peer=True,
                )
            )
            return [
                [
                    Button.switch_inline(
                        f"✏️ {lang['input_button']}",
                        query=f"{self.input_form_id} {state['stdin']} ",
                        same_peer=True,
                    ),
                    action,
                ]
            ]

        def _button_target(self, event, key: str) -> dict | None:
            """Resolve a cached button target, or None if it must be ignored.

            Inline buttons are as privileged as the commands behind them, so
            only the admin may press them.
            """
            if not key:
                logger.debug("terminal: empty button key")
                return None

            target = kernel.cache.get(key)
            if not target:
                logger.debug(f"terminal: expired button key {key}")
                return None

            user_id = getattr(event, "user_id", None)
            if not kernel.is_admin(user_id):
                logger.warning(f"terminal: button denied for {user_id}")
                return None

            return target

        async def _on_exit_button(self, call, chat_id, slot: str = "1") -> None:
            """Callback behind the "exit" button: ``tkill`` in button form."""
            try:
                # Toast answers are plain text: no HTML, no <tg-emoji>.
                await call.answer(f"☑️ {lang['command_stopped']}")
            except Exception as e:
                logger.debug(f"terminal: exit button answer failed ({e})")
            await self.kill_command(chat_id, slot=slot)

        async def _handle_input(self, event, args: str) -> None:
            """inline_temp handler: write the typed text to the slot's stdin.

            ``UpdateBotInlineSend`` has no ``answer()`` and the message must not
            be spammed back into the chat, so the result only goes to the log.
            """
            key, _, text = (args or "").partition(" ")
            target = self._button_target(event, key)
            if not target or not text:
                return

            ok, err = await self.send_stdin(target["chat_id"], target["slot"], text)
            if ok:
                logger.debug(f"terminal: stdin <- {text!r} (slot {target['slot']})")
            else:
                logger.warning(
                    f"terminal: stdin write failed (slot {target['slot']}): {err}"
                )

        async def _handle_next(self, event, args: str) -> None:
            """inline_temp handler: run the typed text in the button's message.

            The command reuses the message the button lives in, so the chat
            keeps a single terminal message instead of one per command. The
            message event is handed over as well: guest/inline messages can
            only be edited through it.
            """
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

        def _format_output(self, text: str, max_length: int = 2000) -> str:
            """Escape and truncate output. Shows tail - it's more recent."""
            if not text:
                return lang["empty"]
            text = str(text)
            cfg = _get_config()
            line_limit = cfg.get("max_lines") or cfg.get("tail_lines") or 0
            if line_limit > 0:
                lines = text.split("\n")
                if len(lines) > line_limit:
                    text = "...\n" + "\n".join(lines[-line_limit:])
            elif len(text) > max_length:
                text = "...\n" + text[-max_length:]
            return html.escape(text)

        def _build_message(self, cmd_data: dict, *, final: bool = False) -> str:
            """Build the Telegram message for a running/completed command."""
            stdout_raw = cmd_data["stdout"].decode("utf-8", errors="ignore")
            stderr_raw = cmd_data["stderr"].decode("utf-8", errors="ignore")
            cfg = _get_config()

            stdout_raw = _apply_output_filters(stdout_raw, cfg)
            stderr_raw = _apply_output_filters(stderr_raw, cfg)

            if cfg.get("show_stderr_inline") and stderr_raw.strip():
                stdout_raw = stdout_raw + "\n" + stderr_raw
                stderr_raw = ""

            def block(raw):
                return f"<pre><code>{self._format_output(raw)}</code></pre>"

            output = block(stdout_raw)
            if stderr_raw.strip():
                output += f"\n<b>stderr</b>{block(stderr_raw)}"

            elapsed = _elapsed(cmd_data)
            cmd_escaped = html.escape(cmd_data["command"])
            shell = html.escape(os.path.basename(_get_shell_path(cfg)))
            slot = cmd_data.get("slot", "1")
            slot_label = f" › <code>@{html.escape(slot)}</code>" if slot != "1" else ""
            exit_code_label = ""

            info = [
                f"{CUSTOM_EMOJI['🧮']} <code>{elapsed:.2f} {lang['seconds']}</code>"
            ]
            if final:
                code = cmd_data["return_code"]
                icon = CUSTOM_EMOJI["done" if code == 0 else "done_error_code"]
                exit_code_label = f"{CUSTOM_EMOJI['📰']} <b>{lang['exit_code']}</b> <code>{code}</code>"
            else:
                icon = CUSTOM_EMOJI["loading"]
            info.append(f"{CUSTOM_EMOJI['🉐']} <code>{shell}</code>")
            if cfg.get("show_pid") and cmd_data.get("pid"):
                info.append(f"<b>PID</b> <code>{cmd_data['pid']}</code>")
            if final and cfg.get("error_pills"):
                n_err = _count_lines(stdout_raw, _ERR_RE) + _count_lines(
                    stderr_raw, _ERR_RE
                )
                n_warn = _count_lines(stdout_raw, _WARN_RE) + _count_lines(
                    stderr_raw, _WARN_RE
                )
                if n_err:
                    info.append(f"❗ <b>{n_err} {_L('errors')}</b>")
                if n_warn:
                    info.append(f"⚠️ {n_warn} {_L('warnings')}")

            text = (
                f"<b>{icon} {lang['system_command']}</b> {slot_label}\n"
                f"<blockquote><code>{cmd_escaped}</code></blockquote>\n"
                f"<b>{exit_code_label}</b>\n"
                f"{output}"
            )
            if final or not cfg.get("compact_mode"):
                text += f"<blockquote>{' | '.join(info)}</blockquote>"

            # Guest mode on accounts without Premium cannot render
            # <tg-emoji> tags - rewrite them as tg://emoji links. The same
            # goes for a message whose rich card Telegram refused because of
            # custom emoji: the plain fallback would be refused as well.
            if cmd_data.get("plain_emoji"):
                text = _plain_emoji(text)
            elif cmd_data.get("downgrade_emoji"):
                text = tg_emoji_to_link(text)
            return text

        async def _build_process(
            self,
            command: str,
            cfg,
            *,
            use_setsid: bool = True,
        ):
            """
            Build and launch a subprocess.

            stdin is always PIPE so that `ti` can send input later.
            `use_setsid=True`  → wrap in a new process group (interactive mode).
            `use_setsid=False` → flat process (piped/one-shot mode).
            """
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

            kwargs: dict = {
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
            chat_id,
            command,
            message_id=None,
            slot: str = "1",
            event=None,
            background: bool = False,
        ):
            """Launch a shell command in the given slot with live streaming output.

            ``background``: no live updates, a notification message when done.
            """
            # Guest-mode commands are answered by the bot; on accounts
            # without Premium their <tg-emoji> tags must be downgraded to
            # tg://emoji links. Resolved once per command (one get_me call).
            via_guest = _is_guest(event)
            # Without Premium every custom emoji becomes a tg://emoji link,
            # which still shows the emoji itself (guest or not).
            downgrade_emoji = not await self._is_premium()

            key = (chat_id, slot)
            running = self.running_commands.get(key)
            if (
                running is not None
                and not via_guest
                and message_id
                and running.get("message_id") == message_id
            ):
                # The same message delivered twice (e.g. new + edited): it is
                # already being executed, so stay silent.
                return
            if running is not None:
                slot_label = f" (@{slot})" if slot != "1" else ""
                busy_text = f"{CUSTOM_EMOJI['🗯']} <i>{lang['command_already_running']}{slot_label}</i>"
                if downgrade_emoji:
                    busy_text = tg_emoji_to_link(busy_text)
                if via_guest:
                    # The only thing we may touch is the bot's own reply.
                    await event.edit(busy_text, parse_mode="html")
                else:
                    await client.send_message(chat_id, busy_text, parse_mode="html")
                return

            # Only now: a refused command must not take over the event of
            # the command that is still running in this slot.
            if event is not None:
                self.events[self._slot_key(chat_id, slot)] = event

            piped = False

            try:
                data_event = asyncio.Event()
                cmd_data = {
                    "command": command,
                    "slot": slot,
                    "stdout": b"",
                    "stderr": b"",
                    "completed": False,
                    "return_code": None,
                    "process": None,
                    "pid": None,
                    "start_time": time.time(),
                    "data_event": data_event,
                    "piped": piped,
                    "timeout_task": None,
                    "downgrade_emoji": downgrade_emoji,
                    "via_guest": via_guest,
                    "background": bool(background) and not via_guest,
                    # Kept per command: the slot is freed before the final
                    # edit, so a newer command may take over self.events.
                    "event": (
                        event
                        if event is not None
                        and getattr(event, "id", None) == message_id
                        else None
                    ),
                }

                cfg_shell = _get_config()
                process = await self._build_process(command, cfg_shell, use_setsid=True)

                cmd_data["process"] = process
                cmd_data["pid"] = process.pid
                self.running_commands[key] = cmd_data

                # stdin_eof: close stdin immediately (opt-in; ti won't work then)
                if cfg_shell.get("stdin_eof") and process.stdin:
                    process.stdin.close()

                # timeout: auto-kill after N seconds
                timeout = cfg_shell.get("timeout") or 0
                if timeout > 0:

                    async def _kill_timeout(proc=process):
                        await asyncio.sleep(timeout)
                        if proc.returncode is None:
                            try:
                                proc.kill()
                            except ProcessLookupError:
                                # Process already gone - acceptable.
                                pass

                    timeout_task = asyncio.create_task(_kill_timeout())
                    cmd_data["timeout_task"] = timeout_task

                if message_id:
                    cmd_data["message_id"] = message_id
                    if self._rich_allowed(chat_id, message_id, cmd_data):
                        # Do not wait for the card: output is read from the
                        # start, and a fast command gets only the final card.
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
                                rich=self._rich_allowed(chat_id, message_id, cmd_data),
                            ),
                        )
                else:
                    slot_label = (
                        f" <code>@{html.escape(slot)}</code>" if slot != "1" else ""
                    )
                    initial_text = (
                        f"{CUSTOM_EMOJI['loading']} <i>{lang['system_command']}</i>{slot_label} "
                        f"<blockquote><code>{html.escape(command)}</code></blockquote>\n"
                        f"{CUSTOM_EMOJI['❄️']} <i>{lang['executing']}</i>"
                    )
                    if downgrade_emoji:
                        initial_text = tg_emoji_to_link(initial_text)
                    msg = await client.send_message(
                        chat_id,
                        initial_text,
                        parse_mode="html",
                        buttons=self._buttons(chat_id, slot, running=True),
                    )
                    cmd_data["message_id"] = msg.id
                    # Not setdefault: this message replaces whatever the slot
                    # was showing, so edits must not follow the old one.
                    self.events[self._slot_key(chat_id, slot)] = msg

                update_task = asyncio.create_task(self._update_loop(key))
                read_task = asyncio.create_task(self._read_output(key))
                self.update_tasks[key] = {"update": update_task, "read": read_task}

            except Exception as e:
                error_msg = (
                    f"{CUSTOM_EMOJI['🗯']} <i>{lang['launch_error']}</i> "
                    f"<code>{html.escape(str(e))}</code>"
                )
                if downgrade_emoji:
                    error_msg = tg_emoji_to_link(error_msg)
                if via_guest:
                    with contextlib.suppress(Exception):
                        await event.edit(error_msg, parse_mode="html")
                elif message_id:
                    await client.edit_message(
                        chat_id, message_id, error_msg, parse_mode="html"
                    )
                else:
                    await client.send_message(chat_id, error_msg, parse_mode="html")
                self.running_commands.pop(key, None)
                await kernel.handle_error(e, message="Terminal command failed")

        async def run_command_piped(
            self,
            chat_id,
            command,
            message_id=None,
            quiet=False,
        ):
            """Run a command and return its output as a string (pipe mode)."""
            try:
                cfg_shell = _get_config()
                process = await self._build_process(
                    command, cfg_shell, use_setsid=False
                )

                # stdin_eof
                if cfg_shell.get("stdin_eof") and process.stdin:
                    process.stdin.close()

                # timeout
                timeout = cfg_shell.get("timeout") or 0
                if timeout > 0:
                    try:
                        await asyncio.wait_for(process.wait(), timeout=timeout)
                    except TimeoutError:
                        # Timeout expired - kill and collect what we have.
                        process.kill()
                        stdout, stderr = await process.communicate()
                    else:
                        stdout, stderr = await process.communicate()
                else:
                    stdout, stderr = await process.communicate()

                output = stdout.decode("utf-8", errors="ignore")
                if not quiet:
                    output += stderr.decode("utf-8", errors="ignore")

                output = _apply_output_filters(output, _get_config())
                return output
            except Exception as e:
                logger.error(f"terminal: piped command error: {e}")
                await kernel.handle_error(e, message="Terminal piped command failed")
                return f"Error: {e!s}"

        async def send_stdin(
            self,
            chat_id,
            slot: str,
            text: str,
        ) -> tuple[bool, str | None]:
            """
            Write *text* (+ newline) to the stdin of a running slot.
            Returns (True, None) on success, (False, reason) on failure.
            """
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
            except Exception as e:
                logger.error(f"terminal: stdin write error (slot {slot}): {e}")
                return False, str(e)

        async def _read_output(self, key: tuple):
            """Reads stdout/stderr in chunks and signals update_loop about new data."""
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
                except Exception as e:
                    logger.error(f"terminal: stream read error: {e}")

            try:
                await asyncio.gather(
                    _read_stream(process.stdout, False),
                    _read_stream(process.stderr, True),
                )
                await process.wait()

                cmd_data["end_time"] = time.time()
                cmd_data["completed"] = True
                cmd_data["return_code"] = process.returncode
                cmd_data["data_event"].set()  # final signal

            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error(f"terminal: read_output error: {e}")
                await kernel.handle_error(e, message="Terminal output read failed")
            finally:
                # Cancel timeout task if still running
                timeout_task = cmd_data.get("timeout_task")
                if timeout_task and not timeout_task.done():
                    timeout_task.cancel()
                    try:
                        await timeout_task
                    except asyncio.CancelledError:
                        pass

                rich_task = cmd_data.get("rich_task")
                if rich_task and not rich_task.done() and not cmd_data.get("rich_msg"):
                    # Still sleeping: the final card replaces it. If it is
                    # already creating the card, the lock orders the two.
                    if (
                        "rich_lock" not in cmd_data
                        or not cmd_data["rich_lock"].locked()
                    ):
                        rich_task.cancel()

                # Stop update_loop
                tasks = self.update_tasks.pop(key, None)
                if tasks:
                    t = tasks["update"]
                    if not t.done():
                        t.cancel()
                        try:
                            await t
                        except asyncio.CancelledError:
                            pass

                # Send final output and clean state
                # Free the slot first: the final rich card is an inline-bot
                # round trip, and the next command must not be refused as
                # "already running" while it is on its way.
                done = self.running_commands.pop(key, None)
                if done is not None:
                    await self._send_final(key, done)

        async def _update_loop(self, key: tuple):
            """
            Update message in real-time:
            - on each new chunk (data_event) or
            - on timeout (update_interval from config).
            Edits are throttled to avoid Telegram API flood.
            Only edits when the formatted message actually changed.

            The command's raw stdout/stderr are compared separately from the
            rendered message text: the rendered footer also carries a live
            elapsed-time counter that ticks on every poll even when the
            command is silent. Comparing rendered text alone would therefore
            never actually skip an edit (the timer always differs), so a
            quiet long-running command would get its message re-edited every
            `update_interval` seconds for no visible reason - exactly the
            kind of edit flood (-> FloodWait) this check exists to prevent.
            stdout/stderr only ever grow (bytes are appended, never
            rewritten), so comparing their lengths against the lengths as of
            the last actual edit is an exact, O(1) way to tell whether the
            command produced anything new since then.
            """
            last_edit = 0.0
            last_edit_stdout_len = 0
            last_edit_stderr_len = 0

            while key in self.running_commands:
                cmd_data = self.running_commands[key]

                if cmd_data["completed"]:
                    break

                interval = _get_config().get("update_interval") or 3
                try:
                    await asyncio.wait_for(
                        asyncio.shield(cmd_data["data_event"].wait()),
                        timeout=float(interval),
                    )
                except TimeoutError:
                    # Normal poll timeout - continue loop.
                    pass
                except asyncio.CancelledError:
                    break

                cmd_data["data_event"].clear()

                if cmd_data["completed"]:
                    break

                if cmd_data.get("background"):
                    continue  # only the final card, plus a notification

                # Command output unchanged since the last edit: there is
                # nothing new to show, so don't even bother with the rest of
                # the pipeline (newline check, throttle sleep, rendering).
                if (
                    len(cmd_data["stdout"]) == last_edit_stdout_len
                    and len(cmd_data["stderr"]) == last_edit_stderr_len
                ):
                    continue

                cfg = _get_config()

                # edit_on_newline_only: skip if no newline in new data
                if cfg.get("edit_on_newline_only") and not cmd_data["completed"]:
                    prev_len = cmd_data.get("_prev_stdout_len", 0)
                    new_bytes = cmd_data["stdout"][prev_len:]
                    if b"\n" not in new_bytes:
                        continue
                cmd_data["_prev_stdout_len"] = len(cmd_data["stdout"])

                # Throttling: respect min_edit_interval from config
                now = time.time()
                min_edit = cfg.get("min_edit_interval") or 1.0
                wait_time = min_edit - (now - last_edit)
                if wait_time > 0:
                    try:
                        await asyncio.sleep(wait_time)
                    except asyncio.CancelledError:
                        break

                # Re-measure right before rendering: more output may have
                # arrived while we were asleep above, and this is what the
                # upcoming message will actually reflect.
                stdout_len = len(cmd_data["stdout"])
                stderr_len = len(cmd_data["stderr"])

                # Build message and compare - skip if identical (output
                # filters can make visually-identical text even though the
                # raw byte count above grew, e.g. an ANSI-only chunk).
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
                    event = cmd_data.get("event")
                    direct = self._rich_direct_intent(event, cmd_data["message_id"])
                    await self._edit_message(
                        chat_id,
                        cmd_data.get("slot", "1"),
                        cmd_data["message_id"],
                        new_text,
                        parse_mode="html",
                        event=event,
                        buttons=(
                            None
                            if direct
                            else self._buttons(
                                chat_id,
                                cmd_data.get("slot", "1"),
                                running=True,
                                message_id=cmd_data["message_id"],
                                rich=self._rich_allowed(
                                    chat_id, cmd_data["message_id"], cmd_data
                                ),
                            )
                        ),
                    )
                    last_edit = time.time()
                except asyncio.CancelledError:
                    break
                except Exception:
                    # Ignore "message not modified" and other temporary Telegram errors.
                    pass

        def _build_rich(
            self, cmd_data: dict, *, final: bool, badges: bool = True
        ) -> str:
            """Rich HTML card, used both while running and when finished."""
            cfg = _get_config()
            out = cmd_data["stdout"].decode("utf-8", errors="ignore")
            err = cmd_data["stderr"].decode("utf-8", errors="ignore")
            out = _apply_output_filters(out, cfg)
            err = _apply_output_filters(err, cfg)
            if cfg.get("show_stderr_inline") and err.strip():
                out, err = out + "\n" + err, ""

            def badge(text, style=None):
                if not badges:
                    return f"<code>{text}</code>"
                attr = f' style="{style}"' if style else ""
                return f'<tg-button type="disabled"{attr}>{text}</tg-button>'

            caps = _caps(cfg)
            cap = caps[min(cmd_data.get("rich_cap_i", 0), len(caps) - 1)]
            if final:
                cmd_data["_cap_used"] = cap

            def fold(title, raw):
                raw = raw.rstrip("\n")
                lines = raw.split("\n")
                long = len(lines) > 12 or len(raw) > 700
                if not long:
                    return f"<pre>{self._format_output(raw, cap)}</pre>"
                if not final:
                    # live view stays short: only the newest lines
                    tail = "\n".join(lines[-8:])[-600:]
                    return f"<pre>{self._format_output(tail)}</pre>"
                return (
                    f"<details><summary><b>{title}</b> ({len(lines)})</summary>"
                    f"<pre>{self._format_output(raw, cap)}</pre></details>"
                )

            def fold_err(raw):
                """stderr: folded under its pill; open when short."""
                raw = raw.rstrip("\n")
                lines = raw.split("\n")
                if not final:
                    tail = "\n".join(lines[-8:])[-600:]
                    return f"<pre>{self._format_output(tail)}</pre>"
                short = len(lines) <= 12 and len(raw) <= 700
                return (
                    f"<details{' open' if short else ''}>"
                    f"<summary>{len(lines)} {_L('lines')}</summary>"
                    f"<pre>{self._format_output(raw, cap)}</pre></details>"
                )

            if final:
                code = cmd_data["return_code"]
                ok = code == 0
                icon = CUSTOM_EMOJI["done" if ok else "done_error_code"]
                label = f"exit {code}"
                if code is not None and code < 0:
                    label = f"{_L('killed')} ({-code})"
                state = badge(label, "success" if ok else "danger")
            else:
                icon = CUSTOM_EMOJI["loading"]
                state = badge("running")

            head = [icon, badge("Terminal", "primary"), state]
            slot = cmd_data.get("slot", "1")
            if slot != "1":
                head.append(badge(f"@{html.escape(slot)}"))

            command = cmd_data["command"]
            shown = (
                f'<pre><code class="language-bash">$ {html.escape(command[:1500])}'
                "</code></pre>"
            )
            if len(command) > 200 or command.count("\n") > 4:
                shown = f"<details><summary><b>command</b></summary>{shown}</details>"

            parts = [f"<blockquote>{' '.join(head)}</blockquote>", shown]
            if out.strip() or not err.strip():
                parts.append(fold("stdout", out))
            if err.strip():
                parts.append(
                    f"<p>{badge('stderr', 'danger')}</p>"
                    if cfg.get("error_pills")
                    else "<p><b>stderr</b></p>"
                )
                parts.append(fold_err(err))

            elapsed = _elapsed(cmd_data)
            shell = html.escape(os.path.basename(_get_shell_path(cfg)))
            foot = [badge(f"{elapsed:.2f} {lang['seconds']}"), badge(shell)]
            if cfg.get("show_pid") and cmd_data.get("pid"):
                foot.append(badge(f"PID {cmd_data['pid']}"))
            if cmd_data.get("background"):
                foot.append(badge(_L("bg_started")))
            if final and cfg.get("error_pills"):
                n_err = _count_lines(out, _ERR_RE) + _count_lines(err, _ERR_RE)
                n_warn = _count_lines(out, _WARN_RE) + _count_lines(err, _WARN_RE)
                if n_err:
                    foot.append(badge(f"{n_err} {_L('errors')}", "danger"))
                if n_warn:
                    foot.append(badge(f"{n_warn} {_L('warnings')}"))
            parts.append(f"<p>{' '.join(foot)}</p>")
            if final and badges and cfg.get("copy_buttons"):
                # Copy pills (clickable): only on the bot's card, a user
                # account cannot attach them.
                def copy_pill(label, value):
                    safe = html.escape(value[:_COPY_LIMIT], quote=True)
                    return (
                        f'<tg-button type="copy_text" style="link" text="{safe}">'
                        f"{label}</tg-button>"
                    )

                pills = [copy_pill(_L("copy_cmd"), command)]
                if out.strip() and len(out.strip()) <= _COPY_LIMIT:
                    pills.append(copy_pill(_L("copy_out"), out.strip()))
                parts.append(f"<p>{' '.join(pills)}</p>")
            if (
                final
                and cfg.get("output_file")
                and not cmd_data.get("via_guest")
                and (len(out) > cap or len(err) > cap)
            ):
                parts.append(f"<p>{badge(_L('file'), 'link')}</p>")
            text = "\n".join(parts)
            # No Premium: emoji become tg://emoji links. If Telegram refuses
            # even that (plain_emoji), fall back to ordinary characters.
            if cmd_data.get("plain_emoji"):
                text = _plain_emoji(text)
            elif cmd_data.get("downgrade_emoji"):
                text = tg_emoji_to_link(text)
            return text

        def _card_file(self, cmd_data: dict) -> str | None:
            """Temp file with the whole output, when ``output_file`` is on and
            the card has to cut it. None: nothing to attach."""
            if cmd_data.get("via_guest") or not _get_config().get("output_file"):
                return None
            path = cmd_data.get("out_file")
            if path and os.path.exists(path):
                return path
            cfg = _get_config()
            out = _apply_output_filters(
                cmd_data["stdout"].decode("utf-8", errors="ignore"), cfg
            )
            err = _apply_output_filters(
                cmd_data["stderr"].decode("utf-8", errors="ignore"), cfg
            )
            caps = _caps(cfg)
            cap = caps[min(cmd_data.get("rich_cap_i", 0), len(caps) - 1)]
            if len(out) <= cap and len(err) <= cap:
                return None
            import tempfile

            body = out + (f"\n--- stderr ---\n{err}" if err.strip() else "")
            name = f"terminal_{cmd_data.get('slot', '1')}_{int(time.time())}.txt"
            path = os.path.join(tempfile.gettempdir(), name)
            with open(path, "w", encoding="utf-8", errors="replace") as fh:
                fh.write(body)
            cmd_data["out_file"] = path
            return path

        async def _embed_file(self, html_text: str, path: str):
            """The card itself, with the file as a document block inside it.

            HTML cannot express a document block, so the page is built from
            the parsed HTML and the block is added by hand. None when it
            cannot be built (the file is then sent separately).
            """
            try:
                from telethon.extensions import richparser
                from telethon.tl import types as tl_types

                uploaded = await kernel.inline._upload_source_as_rich_file(
                    "out", path, "document"
                )
                doc = uploaded.document
                msg = richparser.html_to_input_rich_message(html_text, documents=[doc])
                caption = tl_types.PageCaption(
                    tl_types.TextPlain(os.path.basename(path)),
                    tl_types.TextPlain(""),
                )
                msg.blocks = [
                    *list(msg.blocks),
                    tl_types.PageBlockDocument(doc.id, caption),
                ]
                return msg
            except Exception as e:
                logger.debug(f"terminal: cannot embed the file ({e})")
                return None

        @staticmethod
        def _lower_cap(cmd_data: dict) -> bool:
            """Telegram refused the card: retry with less output, if that
            makes it any smaller."""
            caps = _caps(_get_config())
            i = cmd_data.get("rich_cap_i", 0)
            if i + 1 >= len(caps):
                return False
            size = max(len(cmd_data["stdout"]), len(cmd_data["stderr"]))
            if size <= caps[i + 1]:
                return False
            cmd_data["rich_cap_i"] = i + 1
            return True

        def _rich_markup(self, chat_id, cmd_data: dict):
            # The button is not optional: Telegram reports an editable inline
            # message id only for inline results that carry a keyboard.
            slot = cmd_data.get("slot", "1")
            return [
                [
                    make_cb_button(
                        kernel,
                        lang["stop_button"],
                        self._on_exit_button,
                        args=[chat_id, slot],
                        ttl=_INPUT_KEY_TTL,
                    )
                ]
            ]

        def _rich_allowed(self, chat_id, message_id, cmd_data: dict) -> bool:
            return bool(_get_config().get("rich_mode")) and not cmd_data.get("rich_off")

        async def _is_premium(self) -> bool:
            if self._premium is None:
                try:
                    self._premium = bool(await account_has_premium(client))
                except Exception as e:
                    # Not cached: ask again next time. Without a known
                    # Premium the safe choice is the plain-emoji rendering.
                    logger.debug(f"terminal: premium check failed ({e})")
                    return False
            return self._premium

        async def _show_rich_guest(
            self, event, chat_id, cmd_data: dict, *, final: bool
        ) -> bool:
            """The guest reply is the bot's own message: make it the card."""
            for _ in range(2):
                try:
                    await event.edit_rich(
                        html=self._build_rich(cmd_data, final=final),
                        buttons=(
                            None if final else self._rich_markup(chat_id, cmd_data)
                        ),
                        fallback=False,
                    )
                except Exception as e:
                    err = str(e)
                    if "not modified" not in err.lower():
                        if not cmd_data.get("plain_emoji") and (
                            "EMOJI" in err or "DOCUMENT_INVALID" in err
                        ):
                            cmd_data["plain_emoji"] = True
                            continue
                        if self._lower_cap(cmd_data):
                            continue
                        logger.error(f"terminal: guest rich card error: {e}")
                        break
                cmd_data["rich_msg"] = event
                return True
            cmd_data["rich_off"] = True
            return False

        def _can_rich_direct(self, event, message_id) -> bool:
            return bool(
                not self._direct_off
                and _get_config().get("rich_direct")
                and event is not None
                and getattr(event, "id", None) == message_id
                and getattr(event, "out", False)
                and self._premium is not False
            )

        def _rich_direct_intent(self, event, message_id) -> bool:
            return bool(
                not self._direct_off
                and _get_config().get("rich_direct")
                and event is not None
                and getattr(event, "id", None) == message_id
                and getattr(event, "out", False)
            )

        async def _show_rich_direct(
            self, event, message_id, cmd_data: dict, *, final: bool = True
        ) -> bool:
            """Premium: turn our own command message into the rich card.

            No buttons can be attached this way, so rich_direct mode never shows
            a Stop button. Running commands are updated by editing the same
            message directly; the final result uses the same path.

            This is gated purely by the Premium check:

            * ``_is_premium()`` returns True  -> try the native rich edit;
            * returns False (account without Premium, or the check itself
              failed, since ``_is_premium`` already turns exceptions into
              False) -> return False, and the caller falls back to the
              inline bot, which works for every account.

            A user account is not a bot, so the card is first tried with
            ``<tg-button>`` badges and, if Telegram refuses it, with plain
            ``<code>`` badges (remembered for the next commands). A refused
            custom emoji downgrades to ordinary characters and retries.
            Direct editing is switched off only when Telegram refuses the
            rich edit itself, not because of one card's content.
            """
            if (
                not self._can_rich_direct(event, message_id)
                or not await self._is_premium()
            ):
                return False

            variants = [True, False] if self._direct_badges else [False]
            last_err = ""
            for badges in variants:
                for _ in range(2):  # 2nd pass: after the emoji downgrade
                    try:
                        await event.edit_rich(
                            html=self._build_rich(cmd_data, final=final, badges=badges),
                            fallback=False,
                        )
                    except Exception as e:
                        err = str(e)
                        if "not modified" in err.lower():
                            return True
                        if not cmd_data.get("plain_emoji") and (
                            "EMOJI" in err or "DOCUMENT_INVALID" in err
                        ):
                            cmd_data["plain_emoji"] = True
                            continue
                        last_err = err
                        logger.debug(
                            f"terminal: direct rich edit failed "
                            f"(badges={badges}): {e}"
                        )
                        break
                    if not badges and self._direct_badges:
                        # Only the badge-less card went through.
                        self._direct_badges = False
                    return True

            if "RICH_MESSAGE" in last_err or "PREMIUM" in last_err:
                # Telegram does not let this account do it: stop trying.
                self._direct_off = True
            return False

        async def _delayed_rich(self, chat_id, message_id, cmd_data: dict) -> None:
            """Open the "running" card only if the command is still running."""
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
                            rich=self._rich_allowed(chat_id, message_id, cmd_data),
                        ),
                    )
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.debug(f"terminal: delayed rich card failed ({e})")

        async def _show_rich(
            self, chat_id, message_id, cmd_data: dict, *, final: bool = False
        ) -> bool:
            """Open or update the rich card via the inline bot.

            False: no card exists, use the plain view.
            """
            if not self._rich_allowed(chat_id, message_id, cmd_data):
                return False
            event = cmd_data.get("event") or self._event_for(
                chat_id, cmd_data.get("slot", "1"), message_id
            )
            direct_candidate = bool(
                cmd_data.get("rich_msg") is None
                and self._rich_direct_intent(event, message_id)
            )
            # rich_direct: edit the user's own message directly (no inline bot,
            # no Stop button). Skip the inline-bot delay and let locked path try.
            if (
                not final
                and cmd_data.get("rich_msg") is None
                and not direct_candidate
                and time.time() - cmd_data["start_time"] < _RICH_DELAY
            ):
                # Too early for a card: _delayed_rich opens it if needed.
                return True
            lock = cmd_data.setdefault("rich_lock", asyncio.Lock())
            async with lock:
                return await self._show_rich_locked(
                    chat_id, message_id, cmd_data, final=final
                )

        async def _show_rich_locked(
            self, chat_id, message_id, cmd_data: dict, *, final: bool
        ) -> bool:
            if cmd_data.get("rich_off"):
                return False
            event = cmd_data.get("event") or self._event_for(
                chat_id, cmd_data.get("slot", "1"), message_id
            )
            if _is_guest(event):
                return await self._show_rich_guest(
                    event, chat_id, cmd_data, final=final
                )
            card = cmd_data.get("rich_msg")
            if card is None and await self._show_rich_direct(
                event, message_id, cmd_data, final=final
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
                    result = await kernel.inline.rich_form(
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
                    await kernel.bot_client.edit_rich_message(
                        _normalize_inline_message_id(inline_id),
                        html=None if page is not None else text,
                        rich_message=page,
                        buttons=None if final else self._rich_markup(chat_id, cmd_data),
                        fallback=False,
                    )
                    cmd_data["file_in_card"] = page is not None
                elif final:
                    # no editable id: send the result anew, drop the old card
                    result = await kernel.inline.rich_form(
                        chat_id,
                        None if page is not None else text,
                        ttl=_INPUT_KEY_TTL,
                        rich_message=page,
                    )
                    if result and result[0]:
                        cmd_data["file_in_card"] = page is not None
                        await client.delete_messages(chat_id, card.message_id)
            except Exception as e:
                err = str(e)
                if page is not None and "not modified" not in err.lower():
                    # Telegram did not take the embedded file: card without it.
                    logger.debug(f"terminal: card with the file refused ({e})")
                    cmd_data["embed_failed"] = True
                    return await self._show_rich_locked(
                        chat_id, message_id, cmd_data, final=final
                    )
                if not cmd_data.get("plain_emoji") and (
                    "EMOJI" in err or "DOCUMENT_INVALID" in err
                ):
                    cmd_data["plain_emoji"] = True
                    return await self._show_rich_locked(
                        chat_id, message_id, cmd_data, final=final
                    )
                if "not modified" not in err.lower():
                    if self._lower_cap(cmd_data):
                        return await self._show_rich_locked(
                            chat_id, message_id, cmd_data, final=final
                        )
                    logger.error(f"terminal: rich card error: {e}")
                    if card is None:
                        cmd_data["rich_off"] = True
                        return False
            return True

        async def _send_final(self, key: tuple, cmd_data: dict):
            try:
                await self._send_final_inner(key, cmd_data)
            finally:
                try:
                    await self._after_final(key, cmd_data)
                except Exception as e:
                    logger.debug(f"terminal: after-final step failed ({e})")

        async def _after_final(self, key: tuple, cmd_data: dict) -> None:
            """Full output as a file when the message had to cut it (option
            ``output_file``); background commands announce that they finished."""
            if cmd_data.get("piped") or cmd_data.get("via_guest"):
                return
            chat_id = key[0]
            cfg = _get_config()
            card = cmd_data.get("rich_msg")
            card_id = getattr(card, "message_id", None)
            tmp = cmd_data.get("out_file")
            if cfg.get("output_file") and not cmd_data.get("file_in_card"):
                out = _apply_output_filters(
                    cmd_data["stdout"].decode("utf-8", errors="ignore"), cfg
                )
                err = _apply_output_filters(
                    cmd_data["stderr"].decode("utf-8", errors="ignore"), cfg
                )
                # A plain message cuts at 2000, a rich card at the cap it used.
                if cmd_data.get("rich_off") or "_cap_used" not in cmd_data:
                    cap = _PLAIN_CAP
                else:
                    cap = cmd_data["_cap_used"]
                if len(out) > cap or len(err) > cap:
                    import io

                    body = out + (f"\n--- stderr ---\n{err}" if err.strip() else "")
                    data = io.BytesIO(body.encode("utf-8", errors="replace"))
                    data.name = (
                        f"terminal_{cmd_data.get('slot', '1')}_{int(time.time())}.txt"
                    )
                    try:
                        await client.send_file(
                            chat_id,
                            data,
                            caption=f"$ {cmd_data['command'][:200]}",
                            force_document=True,
                            reply_to=card_id or cmd_data.get("message_id"),
                        )
                    except Exception:
                        with contextlib.suppress(Exception):
                            data.seek(0)
                            await client.send_file(
                                chat_id,
                                data,
                                caption=f"$ {cmd_data['command'][:200]}",
                                force_document=True,
                            )
            if tmp:
                with contextlib.suppress(OSError):
                    os.remove(tmp)
            if cmd_data.get("background"):
                await self._notify_background(chat_id, cmd_data, card is not None)

        async def _notify_background(self, chat_id, cmd_data: dict, card_shown: bool):
            """Tell that a background command has finished.

            A rich card replying to the terminal message, with a button that
            jumps to it; the plain text is only the fallback.
            """
            code = cmd_data.get("return_code")
            ok = code == 0
            card = cmd_data.get("rich_msg")
            target_id = getattr(card, "message_id", None) or cmd_data.get("message_id")
            link = _msg_link(chat_id, target_id)
            command = cmd_data["command"]
            short = html.escape(command[:80] + ("…" if len(command) > 80 else ""))
            word = _L("done") if ok else _L("failed")
            elapsed = f"{_elapsed(cmd_data):.2f} {lang['seconds']}"

            if _get_config().get("rich_mode") and not cmd_data.get("rich_off"):

                def badge(text, style=None):
                    attr = f' style="{style}"' if style else ""
                    return f'<tg-button type="disabled"{attr}>{html.escape(str(text))}</tg-button>'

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
                    f"<p>{badge(elapsed)} {badge(_L('bg_started'))}</p>",
                ]
                if link:
                    parts.append(
                        "<tg-button-row>"
                        f'<tg-button type="url" style="primary" url="{link}">'
                        f"{html.escape(_L('to_terminal'))}</tg-button>"
                        "</tg-button-row>"
                    )
                text = "\n".join(parts)
                if cmd_data.get("plain_emoji"):
                    text = _plain_emoji(text)
                elif cmd_data.get("downgrade_emoji"):
                    text = tg_emoji_to_link(text)
                try:
                    result = await kernel.inline.rich_form(
                        chat_id,
                        text,
                        reply_to=target_id if isinstance(target_id, int) else None,
                        ttl=_INPUT_KEY_TTL,
                    )
                    if result and result[0]:
                        return
                except Exception as e:
                    logger.debug(f"terminal: rich notification failed ({e})")

            mark = "✅" if ok else "❌"
            where = (
                f' · <a href="{link}">{html.escape(_L("to_terminal"))}</a>'
                if link
                else ""
            )
            await client.send_message(
                chat_id,
                f"{mark} <b>{word}</b> · <code>{short}</code> · exit {code} · {elapsed}{where}",
                parse_mode="html",
                reply_to=target_id if isinstance(target_id, int) else None,
            )

        async def _send_final_inner(self, key: tuple, cmd_data: dict):
            """Edit the message one last time with final output + exit code."""
            chat_id = key[0]

            piped = cmd_data.get("piped", False)
            slot = cmd_data.get("slot", "1")
            if not piped and await self._show_rich(
                chat_id, cmd_data["message_id"], cmd_data, final=True
            ):
                return

            # The command has stopped: exit is pointless, offer the next one.
            buttons = self._buttons(
                chat_id,
                slot,
                running=False,
                message_id=cmd_data["message_id"],
                rich=self._rich_allowed(chat_id, cmd_data["message_id"], cmd_data),
            )

            try:
                if piped:
                    stdout = cmd_data["stdout"].decode("utf-8", errors="ignore")
                    stdout = _apply_output_filters(stdout, _get_config())
                    await client.edit_message(
                        chat_id,
                        cmd_data["message_id"],
                        stdout,
                    )
                else:
                    await self._edit_message(
                        chat_id,
                        slot,
                        cmd_data["message_id"],
                        self._build_message(cmd_data, final=True),
                        parse_mode="html",
                        event=cmd_data.get("event"),
                        buttons=buttons,
                    )
            except Exception as e:
                logger.error(f"terminal: final edit error: {e}")

        async def kill_command(
            self,
            chat_id,
            slot: str = "1",
            message_id=None,
        ):
            """Kill slot *slot* or all slots in the chat when slot='all'."""
            if slot == "all":
                keys = [k for k in self.running_commands if k[0] == chat_id]
                if not keys:
                    msg_text = (
                        f"{CUSTOM_EMOJI['🗯']} <i>{lang['no_running_commands']}</i>"
                    )
                    if message_id:
                        await client.edit_message(
                            chat_id, message_id, msg_text, parse_mode="html"
                        )
                    else:
                        await client.send_message(chat_id, msg_text, parse_mode="html")
                    return
                # Kill every running slot concurrently.
                await asyncio.gather(
                    *[self._kill_one(chat_id, k[1]) for k in keys],
                    return_exceptions=True,
                )
                if message_id:
                    count = len(keys)
                    await client.edit_message(
                        chat_id,
                        message_id,
                        f"{CUSTOM_EMOJI['☑️']} <i>{lang['command_stopped']} ({count})</i>",
                        parse_mode="html",
                    )
                return

            await self._kill_one(chat_id, slot, message_id)

        async def _kill_one(
            self,
            chat_id,
            slot: str,
            message_id=None,
        ):
            """Kill a single slot."""
            key = (chat_id, slot)
            if key not in self.running_commands:
                msg_text = f"{CUSTOM_EMOJI['🗯']} <i>{lang['no_running_commands']}</i>"
                if message_id:
                    await client.edit_message(
                        chat_id, message_id, msg_text, parse_mode="html"
                    )
                return

            cmd_data = self.running_commands[key]

            if cmd_data["completed"]:
                msg_text = f"{CUSTOM_EMOJI['💬']} <i>{lang['already_completed']}</i>"
                if message_id:
                    await client.edit_message(
                        chat_id, message_id, msg_text, parse_mode="html"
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
                        try:
                            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                            await asyncio.sleep(1)
                            if process.returncode is None:
                                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                        except (ProcessLookupError, OSError):
                            # Process already gone - acceptable.
                            pass

                    try:
                        await asyncio.wait_for(process.wait(), timeout=5.0)
                    except TimeoutError:
                        # Process didn't exit within 5 s - give up waiting.
                        pass

                if message_id:
                    # message_id is the user's own `tkill` message.
                    await client.edit_message(
                        chat_id,
                        message_id,
                        f"{CUSTOM_EMOJI['☑️']} <i>{lang['command_stopped']}</i>",
                        parse_mode="html",
                    )

            except Exception as e:
                error_msg = (
                    f"{CUSTOM_EMOJI['🗯']} <i>{lang['stop_error']}</i> "
                    f"<pre>{html.escape(str(e))}</pre>"
                )
                if message_id:
                    await client.edit_message(
                        chat_id, message_id, error_msg, parse_mode="html"
                    )
                await kernel.handle_error(e, message="Terminal kill command failed")

    terminal = TerminalModule()
    # Long-lived inline forms back the "stdin" and "next command" buttons on
    # every message: the slot and message they act on travel in the inline
    # query, not in the event. "exit" needs no form - it is a token callback.
    terminal.input_form_id = kernel.register.inline_temp(
        terminal._handle_input,
        ttl=_INPUT_KEY_TTL,
    )
    terminal.next_form_id = kernel.register.inline_temp(
        terminal._handle_next,
        ttl=_INPUT_KEY_TTL,
    )

    @kernel.register.command(
        "t",
        doc_en="[@N] [-b] [command] execute shell command (optional slot @1-@N, -b = background)",
        doc_uk="[@N] [-b] [команда] виконати shell-команду (слот @1-@N, -b — у фоні)",
        doc_ru="[@N] [-b] [кoмaндa] выпoлнить shell кoмaндy (cлoт @1-@N, -b — в фoнe)",
    )
    async def terminal_handler(event):
        """Execute a shell command. Prefix with @N to use a named parallel slot."""
        args = event.raw_text.split(maxsplit=1)
        pipe_input = getattr(event, "pipe_input", None)
        piped = getattr(event, "piped", False)

        if len(args) < 2:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{lang['command_not_specified']}</i>",
                parse_mode="html",
            )
            return

        slot, cmd = _parse_slot(args[1])

        quiet = False
        background = False
        flags = ("-q ", "-b ") if _get_config().get("background") else ("-q ",)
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
                f"{CUSTOM_EMOJI['🗯']} <i>{lang['command_not_specified']}</i>",
                parse_mode="html",
            )
            return

        if piped:
            output = await terminal.run_command_piped(
                event.chat_id, cmd, event.id, quiet
            )
            await event.edit(output if output else "done")
        else:
            await terminal.run_command(
                event.chat_id,
                cmd,
                event.id,
                slot=slot,
                event=event,
                background=background,
            )

    @kernel.register.guest_command(
        "t",
        doc_en="[@N] [command] execute shell command (optional slot @1-@N)",
        doc_uk="[@N] [команда] виконати shell-команду (необов’язковий слот @1-@N)",
        doc_ru="[@N] [кoмaндa] выпoлнить shell кoмaндy (cлoт @1-@N нeoбязaтeлeн)",
    )
    async def guest_cmd_t(event):
        logger.info(f"terminal: guest command received: {event.raw_text!r}")
        command_text = event.raw_text

        # The bot's own reply becomes the terminal message: it is our message,
        # so the terminal can edit it in place.
        try:
            message = await event.reply("🤔")
        except Exception as e:
            logger.error(f"terminal: guest reply failed: {e}")
            await kernel.handle_error(e, message="terminal guest reply failed")
            return
        if message is None or not hasattr(message, "edit"):
            logger.error(
                "terminal: guest reply gave no editable message "
                f"({type(message).__name__}), nothing to run the command in"
            )
            return

        try:
            # raw_text only: assigning .text runs the markdown parser and
            # turns e.g. __init__.py into italics, changing the command.
            message.raw_text = command_text
            # Marks the guest origin so run_command downgrades <tg-emoji>
            # tags when the account has no Premium.
            message.guest_mode = True
        except Exception as e:
            logger.error(f"terminal: cannot prepare guest message: {e}")
            await kernel.handle_error(e, message="terminal guest prepare failed")
            with contextlib.suppress(Exception):
                await message.edit(
                    f"⚠️ <code>{html.escape(str(e))}</code>", parse_mode="html"
                )
            return

        try:
            await terminal_handler(message)
        except Exception as e:
            # Never die silently: the guest chat sees the reason.
            logger.error(f"terminal: guest run failed: {e}")
            await kernel.handle_error(e, message="terminal guest run failed")
            with contextlib.suppress(Exception):
                await message.edit(
                    f"⚠️ <code>{html.escape(str(e))}</code>", parse_mode="html"
                )

    @kernel.register.command(
        "iterm",
        alias="it",
        doc_en="[...] invoke `@bot t ...` in guest mode (runs via the inline bot)",
        doc_uk="[...] викликати `@bot t ...` у guest-режимі (виконує inline-бот)",
        doc_ru="[...] вызвaть `@bot t ...` в guest-peжимe (выпoлняeт inline-бoт)",
    )
    async def iterm_handler(event):
        """Invoke the terminal through guest mode: sends `@bot t ...`.

        The message triggers ``updateBotGuestChatQuery`` on the bot client,
        so execution (and its output) comes from the bot, exactly like a
        manually sent ``@bot t <command>``. The command message itself is
        deleted to keep the chat clean.
        """
        bot_username = (kernel.config.get("inline_bot_username") or "").lstrip("@")
        if not bot_username:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{lang['iterm_no_bot']}</i>",
                parse_mode="html",
            )
            return

        parts = event.raw_text.split(maxsplit=1)
        rest = parts[1] if len(parts) > 1 else ""
        guest_text = f"@{bot_username} t {rest}".strip()

        try:
            await client.send_message(
                event.chat_id,
                guest_text,
                reply_to=getattr(event, "reply_to_msg_id", None),
            )
        except Exception as e:
            await kernel.handle_error(e, message="iterm guest invoke failed")
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{lang['iterm_no_bot']}</i>",
                parse_mode="html",
            )
            return

        with contextlib.suppress(Exception):
            await event.delete()

    @kernel.register.command(
        "tkill",
        doc_en="[@N|@all] stop running terminal command(s)",
        doc_uk="[@N|@all] зупинити запущені команди термінала",
        doc_ru="[@N|@all] ocтaнoвить выпoлняeмyю кoмaндy тepминaлa",
    )
    async def terminal_kill_handler(event):
        """Kill a slot (@N) or all slots (@all). Defaults to slot @1."""
        args = event.raw_text.split(maxsplit=1)
        rest = args[1].strip() if len(args) > 1 else ""
        slot, _ = _parse_slot(rest) if rest else ("1", "")
        await terminal.kill_command(event.chat_id, slot=slot, message_id=event.id)

    @kernel.register.command(
        "ti",
        doc_en="[@N] <text> send text to stdin of a running command",
        doc_uk="[@N] <текст> надіслати текст у stdin запущеної команди",
        doc_ru="[@N] <тeкcт> oтпpaвить тeкcт в stdin зaпyщeннoй кoмaнды",
    )
    async def terminal_input_handler(event):
        """Write text to the stdin of a running process (useful for interactive programs)."""
        args = event.raw_text.split(maxsplit=1)
        if len(args) < 2:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{lang['command_not_specified']}</i>",
                parse_mode="html",
            )
            return

        slot, text = _parse_slot(args[1])

        ok, err = await terminal.send_stdin(event.chat_id, slot, text)

        slot_label = f" <code>@{html.escape(slot)}</code>" if slot != "1" else ""

        if ok:
            await event.edit(
                f"{CUSTOM_EMOJI['☑️']} <i>stdin{slot_label} ← </i>"
                f"<code>{html.escape(text)}</code>",
                parse_mode="html",
            )
        elif err == "no_running":
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>{lang['no_running_commands']}{slot_label}</i>",
                parse_mode="html",
            )
        elif err == "completed":
            await event.edit(
                f"{CUSTOM_EMOJI['💬']} <i>{lang['already_completed']}{slot_label}</i>",
                parse_mode="html",
            )
        elif err == "no_stdin":
            await event.edit(
                f"{CUSTOM_EMOJI['⚠️']} <i>stdin{slot_label} closed "
                f"(stdin_eof enabled?)</i>",
                parse_mode="html",
            )
        else:
            await event.edit(
                f"{CUSTOM_EMOJI['🗯']} <i>stdin error{slot_label}:</i> "
                f"<code>{html.escape(str(err))}</code>",
                parse_mode="html",
            )
