# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import ast
import asyncio
import contextlib
import contextvars
import html
import io
import keyword
import os
import pprint
import re
import tempfile
import textwrap
import time
import traceback
from typing import Any

import telethon
import utils

import core.lib.loader.module_base as loader
from core.lib.loader.module_config import Boolean, ConfigValue, Integer, ModuleConfig
from core.lib.types import Event
from core.lib.utils.logger import ErrorFormatter
from mcub_utils.utils.strings import Strings
from mcub_utils.utils.tg_emoji import account_has_premium, tg_emoji_to_link

_TG_EMOJI_RE = re.compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.S)

CUSTOM_EMOJI = {
    "🧿": '<tg-emoji emoji-id="5426900601101374618">🧿</tg-emoji>',
    "❌": '<tg-emoji emoji-id="5388785832956016892">❌</tg-emoji>',
    "🧬": '<tg-emoji emoji-id="5368513458469878442">🧬</tg-emoji>',
    "💠": '<tg-emoji emoji-id="5404366668635865453">💠</tg-emoji>',
}

LANG_EMOJI = {
    "py": '<tg-emoji emoji-id="5300928913956938544">💻</tg-emoji>',
    "js": '<tg-emoji emoji-id="5301114585393144059">💻</tg-emoji>',
    "rb": '<tg-emoji emoji-id="5303402295428390127">💻</tg-emoji>',
    "go": '<tg-emoji emoji-id="5300888829027165969">💻</tg-emoji>',
    "rs": '<tg-emoji emoji-id="5301209568594894358">💻</tg-emoji>',
}

_LANG_SPECS: dict[str, tuple[str, list[str], str]] = {
    "js": ("JavaScript", ["node"], ".js"),
    "rb": ("Ruby", ["ruby"], ".rb"),
    "go": ("Go", ["go", "run"], ".go"),
    "rs": ("Rust", ["rustc"], ".rs"),
}

_LABELS = {
    "ru": ("готово", "ошибка", "копировать код", "копировать вывод", "полный вывод: файл ниже"),
    "rofl": ("кайф", "всё сломалось", "копировать код", "копировать вывод", "полный вывод: файл ниже"),
    "uk": ("готово", "помилка", "копіювати код", "копіювати вивід", "повний вивід: файл нижче"),
    "en": ("ok", "error", "copy code", "copy output", "full output: file below"),
}

_RICH_CAPS = (12000, 3500, 1800)
_PLAIN_CAP = 3500
_COPY_LIMIT = 256  # Telegram limit for copy_text button payload
_NO_RETURN = object()


def _plain_emoji(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text)


def _is_guest(event: Any) -> bool:
    return bool(getattr(event, "guest_mode", False))


def _clean_code(raw: str) -> str:
    text = html.unescape(raw).replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    return textwrap.dedent(text.strip("\n")).rstrip()


def _normalize_output(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))
    return text.rstrip("\n")


def _clip_tail(raw: str, cap: int) -> str:
    if len(raw) <= cap:
        return raw
    tail = raw[-cap:]
    nl = tail.find("\n")
    if 0 <= nl < cap // 4:
        tail = tail[nl + 1 :]
    return "…\n" + tail


def _truncate_lines(text: str, max_lines: int) -> str:
    if max_lines <= 0 or not text:
        return text
    lines = text.split("\n")
    if len(lines) <= max_lines:
        return text
    return "...\n" + "\n".join(lines[-max_lines:])


def _compile_function(code: str, name: str, *, with_arguments: bool = False):
    tree = ast.parse(code or "pass", mode="exec")
    body = list(tree.body)
    if body and isinstance(body[-1], ast.Expr):
        body[-1] = ast.copy_location(ast.Return(value=body[-1].value), body[-1])
    body.append(ast.Return(value=ast.Name(id="_NO_RETURN", ctx=ast.Load())))

    fn = ast.AsyncFunctionDef(
        name=name,
        args=ast.arguments(
            posonlyargs=[],
            args=[],
            vararg=ast.arg(arg="args") if with_arguments else None,
            kwonlyargs=[],
            kw_defaults=[],
            kwarg=ast.arg(arg="kwargs") if with_arguments else None,
            defaults=[],
        ),
        body=body,
        decorator_list=[],
    )
    module = ast.Module(body=[fn], type_ignores=[])
    ast.fix_missing_locations(module)
    return compile(module, "<evaluator>", "exec")


def _compile_eval_function(code: str):
    return _compile_function(code, "__exec")


class _EvalFunctionStore:
    """Persistent Python functions exposed to evaluator code as ``function``."""

    # Keep this outside the evaluator module config: module config schemas may
    # discard unknown keys, and saved functions are intentionally not UI config.
    _CONFIG_KEY = "evaluator_functions"

    def __init__(self, owner: EvalModule) -> None:
        self._owner = owner
        self._code: dict[str, str] = {}
        self._compiled: dict[str, Any] = {}
        self._scope: contextvars.ContextVar[dict[str, Any] | None] = (
            contextvars.ContextVar("evaluator_function_scope", default=None)
        )

    async def load(self) -> None:
        stored = await self._owner.kernel.get_module_config(self._CONFIG_KEY, {})
        if not isinstance(stored, dict):
            return
        for name, code in stored.items():
            if not isinstance(name, str) or not isinstance(code, str):
                continue
            try:
                self._validate_name(name)
                compiled = _compile_function(
                    code, "__stored_function", with_arguments=True
                )
            except (SyntaxError, ValueError):
                self._owner.kernel.logger.warning(
                    "evaluator: ignoring invalid stored function %r", name
                )
                continue
            self._code[name] = code
            self._compiled[name] = compiled

    def bind(self, scope: dict[str, Any]) -> None:
        self._scope.set(scope)

    def list(self) -> list[str]:
        return list(self._code)

    async def add(self, name: str, code: str):
        self._validate_name(name)
        if not isinstance(code, str):
            raise TypeError("function code must be a string")
        compiled = _compile_function(code, "__stored_function", with_arguments=True)
        previous_code = self._code.get(name)
        previous_compiled = self._compiled.get(name)
        self._code[name] = code
        self._compiled[name] = compiled
        try:
            if not await self._save():
                raise RuntimeError("could not save evaluator function")
        except Exception:
            if previous_code is None:
                self._code.pop(name, None)
                self._compiled.pop(name, None)
            else:
                self._code[name] = previous_code
                self._compiled[name] = previous_compiled
            raise
        return self(name)

    async def delete(self, name: str) -> bool:
        if name not in self._code:
            return False
        code = self._code.pop(name)
        compiled = self._compiled.pop(name)
        try:
            if not await self._save():
                raise RuntimeError("could not save evaluator functions")
        except Exception:
            self._code[name] = code
            self._compiled[name] = compiled
            raise
        return True

    def __getattr__(self, name: str):
        # ``function.del(...)`` cannot be parsed by Python because ``del`` is a
        # keyword, but getattr(function, "del")(...) remains usable.
        if name == "del":
            return self.delete
        raise AttributeError(name)

    def __call__(self, name: str):
        if name not in self._compiled:
            raise KeyError(f"unknown evaluator function: {name}")
        compiled = self._compiled[name]

        async def invoke(*args, **kwargs):
            scope = dict(self._scope.get() or {})
            scope.update({"args": args, "kwargs": kwargs, "function": self})
            exec(compiled, scope)
            return await scope["__stored_function"](*args, **kwargs)

        return invoke

    async def _save(self) -> bool:
        return await self._owner.kernel.save_module_config(
            self._CONFIG_KEY, dict(self._code)
        )

    @staticmethod
    def _validate_name(name: str) -> None:
        if (
            not isinstance(name, str)
            or not name.isidentifier()
            or keyword.iskeyword(name)
        ):
            raise ValueError("function name must be a valid Python identifier")


def _format_eval_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    width = 1 if isinstance(value, (dict, list, tuple, set, frozenset)) else 88
    return pprint.pformat(value, width=width, compact=False, sort_dicts=False)


class EvalModule(loader.ModuleBase):
    name = "evaluator"
    version = "1.2.0"
    author = "@hairpin00"
    description = {
        "ru": "Выпoлнeниe Python, JS, Ruby, Go, Rust кoдa",
        "uk": "Виконання коду Python, JS, Ruby, Go, Rust",
        "en": "Execute Python, JS, Ruby, Go, Rust code",
    }

    strings: dict | Strings = {"name": "eval"}

    config = ModuleConfig(
        ConfigValue(
            "rich_mode",
            False,
            description="Show results as a Rich HTML card",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_direct",
            False,
            description="Premium: turn your own command message into the card (no inline bot)",
            validator=Boolean(),
        ),
        ConfigValue(
            "rich_big_output",
            False,
            description="Rich: up to 12000 chars of output in the card (off: 3500)",
            validator=Boolean(),
        ),
        ConfigValue(
            "error_pills",
            False,
            description="Rich: red label on the error block",
            validator=Boolean(),
        ),
        ConfigValue(
            "copy_buttons",
            False,
            description="Rich: copy buttons under the card",
            validator=Boolean(),
        ),
        ConfigValue(
            "output_file",
            False,
            description="Send the whole output as a file when the card had to cut it",
            validator=Boolean(),
        ),
        ConfigValue(
            "timeout",
            30,
            description="Subprocess execution timeout in seconds (0 = disabled)",
            validator=Integer(min=0),
        ),
        ConfigValue(
            "max_lines",
            0,
            description="Truncate output to last N lines (0 = disabled)",
            validator=Integer(min=0),
        ),
    )

    async def on_load(self) -> None:
        await super().on_load()
        self._premium: bool | None = None
        self._direct_off = False
        self._direct_badges = True

        defaults = {
            "rich_mode": False,
            "rich_direct": False,
            "rich_big_output": False,
            "error_pills": False,
            "copy_buttons": False,
            "output_file": False,
            "timeout": 30,
            "max_lines": 0,
        }
        self.kernel.store_module_config_schema(self.name, self.config)
        config_dict = await self.kernel.get_module_config(self.name, defaults)
        self.config.from_dict(config_dict)
        self._functions = _EvalFunctionStore(self)
        await self._functions.load()
        clean = {k: v for k, v in self.config.to_dict().items() if v is not None}
        if clean:
            await self.kernel.save_module_config(self.name, clean)

        self._register_guest_command(
            "py",
            self._guest_cmd_py,
            doc_ru="<кoд> выпoлнить Python кoд",
            doc_en="<code> execute Python code",
            doc_uk="<код> виконати Python код",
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

    def _cfg(self, key: str, default: Any = False) -> Any:
        live = getattr(self.kernel, "_live_module_configs", {}).get(self.name)
        cfg = live if live else self.config
        try:
            value = cfg.get(key)
        except Exception:
            return default
        return default if value is None else value

    def _caps(self) -> tuple[int, ...]:
        return _RICH_CAPS if self._cfg("rich_big_output") else (_PLAIN_CAP,)

    async def _guest_cmd_py(self, event: Event) -> None:
        command_text = event.raw_text
        try:
            message = await event.reply("🤔")
        except Exception as err:
            self.kernel.logger.error(f"eval: guest reply failed: {err}")
            await self.kernel.handle_error(err, message="eval guest reply failed")
            return
        if message is None or not hasattr(message, "edit"):
            return

        # Assign raw_text (not .text) so markdown parsing does not mangle code.
        message.raw_text = command_text
        message.guest_mode = True
        try:
            await self.cmd_py(message)
        except Exception as err:
            self.kernel.logger.error(f"eval: guest run failed: {err}")
            await self.kernel.handle_error(err, message="eval guest run failed")
            with contextlib.suppress(Exception):
                await message.edit(
                    f"⚠️ <code>{html.escape(str(err))}</code>", parse_mode="html"
                )

    @loader.command(
        "py",
        doc_ru="<кoд> выпoлнить Python кoд",
        doc_en="<code> execute Python code",
        doc_uk="<код> виконати Python код",
    )
    async def cmd_py(self, event: Event) -> None:
        code = _clean_code(self.args_raw(event))
        pipe_input = getattr(event, "pipe_input", None) or ""
        if not code and pipe_input:
            code = pipe_input

        start_time = time.time()
        # Per-invocation buffer: replacing sys.stdout globally breaks concurrent .py runs.
        output = io.StringIO()

        me = await self.client.get_me()
        reply = await event.get_reply_message()
        r_text = html.unescape(self.kernel.raw_text(reply))
        r_html = getattr(reply, "text", None) or r_text

        local_vars: dict[str, Any] = {
            "loader": loader,
            "self": self,
            "r_text": r_text,
            "r_html": r_html,
            "r": reply,
            "c": self.client,
            "m": event,
            "me": me,
            "start_time": start_time,
            "kernel": self.kernel,
            "k": self.kernel,
            "client": self.client,
            "bot": self.kernel.bot_client,
            "event": event,
            "utils": utils,
            "asyncio": asyncio,
            "telethon": telethon,
            "Button": telethon.Button,
            "events": telethon.events,
            "pipe_input": pipe_input,
            "_": pipe_input,
            "_NO_RETURN": _NO_RETURN,
            "function": self._functions,
        }
        self._functions.bind(local_vars)

        tb_raw: str | None = None
        stdout_text = ""
        return_val = _NO_RETURN
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                exec(_compile_eval_function(code), local_vars)
                return_val = await local_vars["__exec"]()
            stdout_text = output.getvalue()
        except Exception:
            tb_raw = traceback.format_exc()

        elapsed = round((time.time() - start_time) * 1000, 2)
        s = self.strings
        max_lines = int(self._cfg("max_lines", 0) or 0)

        if tb_raw:
            tb_clean = tb_raw.replace("Traceback (most recent call last):\n", "", 1)
            tb_lines = [line for line in tb_clean.split("\n") if line]
            if len(tb_lines) > 1:
                stack_part = "\n".join(tb_lines[:-1])
                error_part = tb_lines[-1]
                result_text = ErrorFormatter.format_full_traceback(stack_part) + "\n"
            else:
                error_part = tb_lines[0] if tb_lines else "Unknown error"
                result_text = ""
            result_text += (
                f'{CUSTOM_EMOJI["❌"]} <code>{html.escape(error_part)}</code>'
            )
            result_header = s["result_header_error"]
        else:
            result_parts = []
            stdout_text = _truncate_lines(_normalize_output(stdout_text), max_lines)
            if stdout_text:
                result_parts.append(
                    f'{CUSTOM_EMOJI["🧬"]} <b>{s["result_header_stdout"]}</b>\n'
                    f"<blockquote expandable><pre><code>{html.escape(stdout_text)}</code></pre></blockquote>"
                )
            if return_val is not _NO_RETURN and return_val is not None:
                ret_text = _truncate_lines(_format_eval_value(return_val), max_lines)
                result_parts.append(
                    f'{CUSTOM_EMOJI["🧬"]} <b>{s["result_header_return"]}</b>\n'
                    f"<blockquote expandable><pre><code>{html.escape(ret_text)}</code></pre></blockquote>"
                )
            result_text = "\n".join(result_parts)
            result_header = ""

        if self._handle_piped(event, result_text, None, tb_raw=tb_raw):
            return

        if tb_raw:
            sections = [("error", tb_clean)]
        else:
            sections = [("output", stdout_text)]
            if return_val is not _NO_RETURN and return_val is not None:
                sections.append(("return", _format_eval_value(return_val)))

        if await self._rich_card(
            event, "Python", code, sections, not tb_raw, elapsed
        ):
            return

        code_display = html.escape(code[:1000]) + ("..." if len(code) > 1000 else "")
        if len(result_text) > 4600:
            await self._deliver_plain_file(
                event,
                LANG_EMOJI["py"],
                code_display,
                tb_raw or result_text,
                "eval_result.txt",
                elapsed,
            )
            return

        if tb_raw:
            result_output = (
                f'{CUSTOM_EMOJI["🧬"]} <b>{result_header}</b>\n'
                f"<blockquote expandable>{result_text}</blockquote>"
            )
        else:
            result_output = result_text

        parts = [
            f'{LANG_EMOJI["py"]} <b>{s["code"]}</b>',
            f'<blockquote expandable><pre><code class="language-python">{code_display}</code></pre></blockquote>',
        ]
        if result_output:
            parts.append(result_output)
        parts.append(
            f'<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> '
            f'<code>{elapsed}{s["ms"]}</code></blockquote>'
        )
        response = "\n".join(parts)
        await self._edit_plain(event, await self._emo(response))

    async def _edit_plain(self, event: Event, text: str, **kwargs: Any) -> None:
        if _is_guest(event):
            with contextlib.suppress(Exception):
                await event.edit(text, parse_mode="html")
            return
        with contextlib.suppress(Exception):
            await self.edit(event, text, as_html=True, **kwargs)

    async def _deliver_plain_file(
        self,
        event: Event,
        lang_emoji: str,
        code_display: str,
        file_content: str,
        filename: str,
        elapsed: float,
    ) -> None:
        s = self.strings
        response = await self._emo(
            f'{lang_emoji} <b>{s["code"]}</b>\n'
            f"<blockquote expandable><pre><code>{code_display}</code></pre></blockquote>\n"
            f'{CUSTOM_EMOJI["🧬"]} <b>{s["result_file"]}</b>\n'
            f'<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> '
            f'<code>{elapsed}{s["ms"]}</code></blockquote>'
        )
        # Never send files via user client in guest mode (would expose the account).
        if _is_guest(event):
            snippet = html.escape(file_content[-3000:])
            await self._edit_plain(
                event,
                f"{response}\n<blockquote expandable><code>{snippet}</code></blockquote>",
            )
            return

        result_file = io.BytesIO(file_content.encode("utf-8", errors="replace"))
        result_file.name = filename
        try:
            await self.edit(
                event, response, file=result_file, as_html=True, force_document=True
            )
        except Exception:
            result_file.seek(0)
            try:
                await self.client.send_file(
                    event.chat_id,
                    file=result_file,
                    caption=response,
                    parse_mode="html",
                    reply_to=event.id,
                    force_document=True,
                )
            except Exception:
                await self._edit_plain(event, response)

    async def _rich_card(
        self,
        event: Event,
        lang: str,
        code: str,
        sections: list[tuple[str, str]],
        ok: bool,
        elapsed: float,
    ) -> bool:
        if not self._cfg("rich_mode"):
            return False

        max_lines = int(self._cfg("max_lines", 0) or 0)
        sections = [
            (t, _truncate_lines(_normalize_output(str(v)), max_lines))
            for t, v in sections
            if str(v).strip()
        ]

        s = self.strings
        titles = {
            "code": "code",
            "output": "result_header_stdout",
            "error": "result_header_error",
            "return": "result_header_return",
        }
        caps = self._caps()
        via_guest = _is_guest(event)

        def badge(text: str, style: str | None = None) -> str:
            attr = f' style="{style}"' if style else ""
            return f"<tg-badge{attr}>{text}</tg-badge>"

        locale = self.kernel.config.get("language", "ru")
        words = _LABELS.get(locale, _LABELS["en"])
        good = str(s.get("rich_ok") or words[0])
        bad = str(s.get("rich_error") or words[1])
        key = {"Python": "py", "JavaScript": "js", "Ruby": "rb", "Rust": "rs"}.get(
            lang, "go"
        )
        icon = LANG_EMOJI.get(key, CUSTOM_EMOJI["💠"])
        shown_code = code[:1500] + ("..." if len(code) > 1500 else "")

        clip = _clip_tail

        def block(
            title: str,
            raw: str,
            cap: int,
            bd,
            language: str | None = None,
        ) -> str:
            label = str(s.get(titles.get(title, title)) or title)
            body = html.escape(clip(raw, cap))
            if language:
                body = f'<code class="language-{language}">{body}</code>'
            body = f"<pre>{body}</pre>"
            lines = raw.count("\n") + 1

            if title == "code":
                if len(raw) > 200 or raw.count("\n") > 4:
                    return f"<details><summary><b>{label}</b> ({lines})</summary>{body}</details>"
                return body

            if title == "error":
                head = (
                    bd(label, "danger")
                    if self._cfg("error_pills")
                    else f"<b>{label}</b>"
                )
                short = lines <= 12 and len(raw) <= 700
                return (
                    f"<details{' open' if short else ''}>"
                    f"<summary>{head} ({lines})</summary>{body}</details>"
                )

            if lines > 12 or len(raw) > 700:
                return f"<details><summary><b>{label}</b> ({lines})</summary>{body}</details>"
            if title == "output" and len(sections) == 1:
                return body
            return f"<p><b>{label}</b></p>\n{body}"

        def make_for(cap: int, note: bool):
            def make(badges: bool) -> str:
                def bd(text: str, style: str | None = None) -> str:
                    return badge(text, style) if badges else f"<code>{text}</code>"

                st = bd(good, "success") if ok else bd(bad, "danger")
                parts = [
                    f"<blockquote>{icon} {bd(lang, 'primary')} {st}</blockquote>",
                    block("code", shown_code, cap, bd, lang.lower()),
                ]
                parts.extend(block(t, raw, cap, bd) for t, raw in sections)
                parts.append(
                    f"<p>{bd(str(elapsed) + ' ' + str(s.get('ms') or 'ms'))}</p>"
                )
                if badges and self._cfg("copy_buttons"):
                    def copy_pill(label: str, value: str) -> str:
                        safe = html.escape(value[:_COPY_LIMIT], quote=True)
                        return (
                            f'<tg-button type="copy_text" style="link" text="{safe}">'
                            f"{label}</tg-button>"
                        )

                    pills = [copy_pill(words[2], code)]
                    first = next((r for t, r in sections if t != "error"), "")
                    if first.strip() and len(first.strip()) <= _COPY_LIMIT:
                        pills.append(copy_pill(words[3], first.strip()))
                    parts.append(f"<p>{' '.join(pills)}</p>")
                if note and not via_guest:
                    parts.append(f"<p>{bd(words[4], 'link')}</p>")
                return "\n".join(parts)

            return make

        premium = await self._is_premium()
        biggest = max([len(code)] + [len(raw) for _, raw in sections])
        want_file = bool(self._cfg("output_file"))
        tmp_files: list[str] = []
        try:
            for i, cap in enumerate(caps):
                if biggest <= cap and i > 0:
                    break
                cut = biggest > cap
                path = (
                    self._write_output_file(code, sections)
                    if cut and want_file
                    else None
                )
                if path:
                    tmp_files.append(path)
                embedded = await self._send_rich(
                    event, make_for(cap, cut and want_file), premium, path
                )
                if embedded:
                    if cut and want_file and embedded != "embedded" and not via_guest:
                        await self._send_output_file(event, code, sections)
                    return True
            return False
        except Exception as err:
            self.kernel.logger.error(f"eval: rich card error: {err}")
            return False
        finally:
            for tmp in tmp_files:
                with contextlib.suppress(OSError):
                    os.remove(tmp)

    def _write_output_file(self, code: str, sections: list[tuple[str, str]]) -> str:
        body = "\n\n".join(
            [f"# code\n{code}"] + [f"# {t}\n{raw}" for t, raw in sections]
        )
        fd, path = tempfile.mkstemp(prefix="eval_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(body)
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
                tl_types.TextPlain(os.path.basename(path)), tl_types.TextPlain("")
            )
            msg.blocks = [
                *list(msg.blocks),
                tl_types.PageBlockDocument(doc.id, caption),
            ]
            return msg
        except Exception as err:
            self.kernel.logger.debug(f"eval: cannot embed file ({err})")
            return None

    async def _send_output_file(
        self, event: Event, code: str, sections: list[tuple[str, str]]
    ) -> None:
        body = "\n\n".join(
            [f"# code\n{code}"] + [f"# {t}\n{raw}" for t, raw in sections]
        )
        data = io.BytesIO(body.encode("utf-8", errors="replace"))
        data.name = f"eval_{int(time.time())}.txt"
        try:
            await self.client.send_file(
                event.chat_id, data, force_document=True, caption="output"
            )
        except Exception as err:
            self.kernel.logger.debug(f"eval: output file failed ({err})")

    async def _is_premium(self) -> bool:
        if self._premium is None:
            try:
                self._premium = bool(await account_has_premium(self.client))
            except Exception:
                return False
        return self._premium

    async def _emo(self, text: str) -> str:
        if await self._is_premium():
            return text
        return tg_emoji_to_link(text)

    async def _send_rich_guest(
        self, event: Event, make, premium: bool, embed_path: str | None
    ) -> bool | str:
        text = make(True)
        if not premium:
            text = tg_emoji_to_link(text)
        embed_failed = False
        for _ in range(3):
            page = None
            if embed_path and not embed_failed:
                page = await self._embed_file(text, embed_path)
                if page is None:
                    embed_failed = True
            kwargs: dict[str, Any] = {"html": text, "fallback": False}
            if page is not None:
                kwargs["rich_message"] = page
            try:
                await event.edit_rich(**kwargs)
                return "embedded" if page is not None else True
            except TypeError:
                if page is not None:
                    embed_failed = True
                    continue
                return False
            except Exception as err:
                msg = str(err)
                if "not modified" in msg.lower():
                    return True
                if page is not None:
                    embed_failed = True
                    continue
                if "EMOJI" in msg or "DOCUMENT_INVALID" in msg:
                    text = _plain_emoji(text)
                    continue
                self.kernel.logger.error(f"eval: guest rich card error: {err}")
                return False
        return False

    async def _send_rich(
        self, event: Event, make, premium: bool, embed_path: str | None = None
    ) -> bool | str:
        if _is_guest(event):
            return await self._send_rich_guest(event, make, premium, embed_path)

        if (
            premium
            and not embed_path
            and self._cfg("rich_direct")
            and getattr(event, "out", False)
            and not self._direct_off
        ):
            variants = [True, False] if self._direct_badges else [False]
            last = ""
            for badges in variants:
                text = make(badges)
                for _ in range(2):
                    try:
                        await event.edit_rich(html=text, fallback=False)
                    except Exception as err:
                        msg = str(err)
                        if "not modified" in msg.lower():
                            return True
                        if "EMOJI" in msg or "DOCUMENT_INVALID" in msg:
                            text = _plain_emoji(text)
                            continue
                        last = msg
                        break
                    if not badges:
                        self._direct_badges = False
                    return True
            if "RICH_MESSAGE" in last or "PREMIUM" in last:
                self._direct_off = True

        text = make(True)
        if not premium:
            text = tg_emoji_to_link(text)
        for attempt in range(2):
            page = None
            if embed_path and attempt == 0:
                page = await self._embed_file(text, embed_path)
            try:
                result = await self.kernel.inline.rich_form(
                    event,
                    None if page is not None else text,
                    reply_to=getattr(event, "reply_to", None),
                    rich_message=page,
                )
                if result and result[0]:
                    return "embedded" if page is not None else True
            except Exception as err:
                self.kernel.logger.error(f"eval: rich card error: {err}")
            text = _plain_emoji(make(True))
        return False

    async def _run_subprocess(
        self, code: str, cmd: list[str], ext: str, lang_name: str
    ) -> tuple[str, str | None, float]:
        code = _clean_code(code)
        timeout_val = int(self._cfg("timeout", 30) or 0)
        timeout = timeout_val if timeout_val > 0 else None
        start = time.time()
        tmp = tempfile.NamedTemporaryFile(
            suffix=ext, mode="w", delete=False, encoding="utf-8"
        )
        exe: str | None = None
        try:
            tmp.write(code)
            tmp.close()

            if lang_name == "Rust":
                exe = tmp.name + ".bin"
                compile_proc = await asyncio.create_subprocess_exec(
                    "rustc",
                    tmp.name,
                    "-o",
                    exe,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    _, cerr = await asyncio.wait_for(
                        compile_proc.communicate(), timeout=timeout
                    )
                except TimeoutError:
                    compile_proc.kill()
                    await compile_proc.wait()
                    return "", f"⏱ rustc timeout ({timeout}s)", round((time.time() - start) * 1000, 2)
                cerr_text = _normalize_output(cerr.decode("utf-8", errors="replace"))
                if compile_proc.returncode != 0:
                    return "", cerr_text or "Rust compilation failed", round((time.time() - start) * 1000, 2)
                if not os.path.isfile(exe):
                    return "", "Rust compilation produced no binary", round((time.time() - start) * 1000, 2)
                proc = await asyncio.create_subprocess_exec(
                    exe,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            else:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    tmp.name,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )

            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except TimeoutError:
                proc.kill()
                await proc.wait()
                return "", f"⏱ Timeout ({timeout}s)", round((time.time() - start) * 1000, 2)

            elapsed = round((time.time() - start) * 1000, 2)
            out = _normalize_output(stdout.decode("utf-8", errors="replace"))
            err = _normalize_output(stderr.decode("utf-8", errors="replace"))
            if proc.returncode != 0 and err:
                return out or "", err, elapsed
            if out:
                return out, None, elapsed
            if err:
                return "", err, elapsed
            return "[done]", None, elapsed
        except FileNotFoundError:
            return "", self.strings("not_installed", lang=lang_name), round((time.time() - start) * 1000, 2)
        except Exception as err:
            return "", str(err), round((time.time() - start) * 1000, 2)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp.name)
            if exe:
                with contextlib.suppress(OSError):
                    os.unlink(exe)

    async def _format_subprocess_output(
        self,
        event: Event,
        code: str,
        output: str,
        error: str | None,
        elapsed: float,
        lang_key: str,
    ) -> None:
        lang_emoji = LANG_EMOJI.get(lang_key, CUSTOM_EMOJI["💠"])
        s = self.strings
        max_lines = int(self._cfg("max_lines", 0) or 0)
        output = _truncate_lines(output, max_lines)
        if error:
            error = _truncate_lines(error, max_lines)

        lang_name = _LANG_SPECS.get(lang_key, (lang_key, [], ""))[0]
        sections = [("output", output or ""), ("error", error or "")]
        if await self._rich_card(event, lang_name, code, sections, not error, elapsed):
            return

        if error:
            result_text = f'{CUSTOM_EMOJI["❌"]} <code>{html.escape(error)}</code>'
            result_header = s["result_header_error"]
        elif output:
            result_text = (
                f"<code>{html.escape(output[:3000])}</code>"
                if len(output) < 4000
                else output
            )
            result_header = s["result_header_output"]
        else:
            result_text = ""
            result_header = s["result_header_empty"]

        code_display = html.escape(code[:1000]) + ("..." if len(code) > 1000 else "")
        if len(result_text) > 4000:
            await self._deliver_plain_file(
                event,
                lang_emoji,
                code_display,
                error or output,
                "result.txt",
                elapsed,
            )
            return

        result_block = (
            f"<blockquote expandable>{result_text}</blockquote>"
            if error
            else f"<blockquote expandable><pre><code>{html.escape(output)}</code></pre></blockquote>"
        )
        response = (
            f'{lang_emoji} <b>{s["code"]}</b>\n'
            f"<blockquote expandable><pre><code>{code_display}</code></pre></blockquote>\n"
            f'{CUSTOM_EMOJI["🧬"]} <b>{result_header}</b>\n'
            f"{result_block}\n"
            f'<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> '
            f'<code>{elapsed}{s["ms"]}</code></blockquote>'
        )
        await self._edit_plain(event, await self._emo(response))

    @staticmethod
    def _handle_piped(
        event: Event, out: str, err: str | None, tb_raw: str | None = None
    ) -> bool:
        if not getattr(event, "piped", False):
            return False
        event.pipe_output = tb_raw or (err if err else out)
        return True

    async def _run_lang(self, event: Event, lang_key: str) -> None:
        code = _clean_code(self.args_raw(event))
        pipe_input = getattr(event, "pipe_input", None) or ""
        if not code and pipe_input:
            code = pipe_input
        if not code:
            await self._edit_plain(event, f'❌ {self.strings(f"usage_{lang_key}")}')
            return
        _, cmd, ext = _LANG_SPECS[lang_key]
        out, err, elapsed = await self._run_subprocess(
            code, cmd, ext, self.strings(f"lang_{lang_key}")
        )
        if self._handle_piped(event, out, err):
            return
        await self._format_subprocess_output(event, code, out, err, elapsed, lang_key)

    @loader.command(
        "js",
        doc_en="<code> execute JavaScript (Node.js) code",
        doc_uk="<код> виконати JavaScript (Node.js) код",
        doc_ru="<кoд> выпoлнить JavaScript (Node.js) кoд",
    )
    async def cmd_js(self, event: Event) -> None:
        await self._run_lang(event, "js")

    @loader.command(
        "rb",
        doc_en="<code> execute Ruby code",
        doc_uk="<код> виконати Ruby код",
        doc_ru="<кoд> выпoлнить Ruby кoд",
    )
    async def cmd_rb(self, event: Event) -> None:
        await self._run_lang(event, "rb")

    @loader.command(
        "go",
        doc_en="<code> execute Go code",
        doc_uk="<код> виконати Go код",
        doc_ru="<кoд> выпoлнить Go кoд",
    )
    async def cmd_go(self, event: Event) -> None:
        await self._run_lang(event, "go")

    @loader.command(
        "rs",
        doc_en="<code> execute Rust code",
        doc_uk="<код> виконати Rust код",
        doc_ru="<кoд> выпoлнить Rust кoд",
    )
    async def cmd_rs(self, event: Event) -> None:
        await self._run_lang(event, "rs")