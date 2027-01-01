# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import ast
import asyncio
import contextvars
import html
import io
import keyword
import os
import pprint
import tempfile
import time
import traceback
from typing import Any

import core.lib.loader.module_base as loader
from core.lib.loader.module_config import Boolean, ConfigValue, ModuleConfig
from core.lib.types import Event
from core.lib.utils.logger import ErrorFormatter
from mcub_utils.utils.strings import Strings

from mcub_utils.utils.tg_emoji import account_has_premium, tg_emoji_to_link

_TG_EMOJI_RE = __import__("re").compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", 16)


def _plain_emoji(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text)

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

_NO_RETURN = object()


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
    version = "1.1.0"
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
    )

    async def on_load(self) -> None:
        await super().on_load()
        defaults = {
            "rich_mode": False,
            "rich_direct": False,
            "rich_big_output": False,
            "error_pills": False,
            "copy_buttons": False,
            "output_file": False,
        }
        config_dict = await self.kernel.get_module_config(self.name, defaults)
        self.config.from_dict(config_dict)
        self.kernel.store_module_config_schema(self.name, self.config)
        self._functions = _EvalFunctionStore(self)
        await self._functions.load()
        clean = {k: v for k, v in self.config.to_dict().items() if v is not None}
        if clean:
            await self.kernel.save_module_config(self.name, clean)

    def _cfg(self, key: str, default=False):
        live = getattr(self.kernel, "_live_module_configs", {}).get(self.name)
        cfg = live if live else self.config
        try:
            value = cfg.get(key)
        except Exception:
            return default
        return default if value is None else value

    @loader.command(
        "py",
        doc_ru="<кoд> выпoлнить Python кoд",
        doc_en="<code> execute Python code",
        doc_uk="<код> виконати Python код",
    )
    async def cmd_py(self, event: Event) -> None:
        code = html.unescape(self.args_raw(event).strip()).replace("\u00a0", " ")
        pipe_input = getattr(event, "pipe_input", None) or ""

        if not code and pipe_input:
            code = pipe_input

        start_time = time.time()

        # Use a per-invocation buffer.  Do NOT replace sys.stdout globally -
        # that is not concurrency-safe: two concurrent .py commands would share
        # or swap each other's buffers, and an unhandled exception before the
        # restore line would permanently silence all logging.
        output = io.StringIO()

        me = await self.client.get_me()
        m = event
        bot = self.kernel.bot_client
        reply = await m.get_reply_message()
        r_text = html.unescape(self.kernel.raw_text(reply))
        r_html = html.unescape(self.kernel.raw_text(reply))

        local_vars: dict[str, Any] = {
            "loader": loader,
            "self": self,
            "r_text": r_text,
            "r_html": r_html,
            "r": reply,
            "c": self.client,
            "m": m,
            "me": me,
            "start_time": start_time,
            "kernel": self.kernel,
            "k": self.kernel,
            "client": self.client,
            "bot": bot,
            "event": event,
            "utils": __import__("utils"),
            "asyncio": __import__("asyncio"),
            "telethon": __import__("telethon"),
            "Button": __import__("telethon").Button,
            "events": __import__("telethon").events,
            "pipe_input": pipe_input,
            "_": pipe_input,
            "_NO_RETURN": _NO_RETURN,
            "function": self._functions,
        }
        self._functions.bind(local_vars)

        _tb_raw: str | None = None
        import contextlib

        stdout_text = ""
        return_val = _NO_RETURN
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                exec(_compile_eval_function(code), local_vars)
                return_val = await local_vars["__exec"]()
            stdout_text = output.getvalue()
        except Exception:
            _tb_raw = traceback.format_exc()

        end_time = time.time()
        elapsed = round((end_time - start_time) * 1000, 2)

        s = self.strings

        if _tb_raw:
            _tb_clean = _tb_raw.replace("Traceback (most recent call last):\n", "", 1)
            _tb_lines = [l for l in _tb_clean.split("\n") if l]
            if len(_tb_lines) > 1:
                stack_part = "\n".join(_tb_lines[:-1])
                error_part = _tb_lines[-1]
                result_text = ErrorFormatter.format_full_traceback(stack_part) + "\n"
            else:
                error_part = _tb_lines[0] if _tb_lines else "Unknown error"
                result_text = ""
            result_text += (
                f'{CUSTOM_EMOJI["❌"]} <code>{html.escape(error_part)}</code>'
            )
            result_header = s["result_header_error"]
        else:
            result_parts = []
            stdout_text = stdout_text.rstrip("\n")
            if stdout_text:
                result_parts.append(
                    f'{CUSTOM_EMOJI["🧬"]} <b>{s["result_header_stdout"]}</b>\n'
                    f"<blockquote expandable><code>{html.escape(stdout_text)}</code></blockquote>"
                )
            if return_val is not _NO_RETURN and return_val is not None:
                result_parts.append(
                    f'{CUSTOM_EMOJI["🧬"]} <b>{s["result_header_return"]}</b>\n'
                    f"<blockquote expandable><code>{html.escape(_format_eval_value(return_val))}</code></blockquote>"
                )
            result_text = "\n".join(result_parts)
            result_header = ""

        code_display = html.escape(code[:1000]) + ("..." if len(code) > 1000 else "")

        if getattr(event, "piped", False):
            event.pipe_output = _tb_raw or result_text
            return

        if _tb_raw:
            sections = [("error", _tb_clean)]
        else:
            sections = [("output", stdout_text)]
            if return_val is not _NO_RETURN and return_val is not None:
                sections.append(("return", _format_eval_value(return_val)))
        if await self._rich_card(
            event, "Python", code, sections, not _tb_raw, elapsed
        ):
            return

        if len(result_text) > 4600:
            file_content = _tb_raw or result_text
            result_file = io.BytesIO(file_content.encode("utf-8", errors="replace"))
            result_file.name = "eval_result.txt"

            response = f"""{LANG_EMOJI["py"]} <b>{s["code"]}</b>
<blockquote expandable><code>{code_display}</code></blockquote>
{CUSTOM_EMOJI["🧬"]} <b>{s["result_file"]}</b>
<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> <code>{elapsed}{s["ms"]}</code></blockquote>"""

            response = await self._emo(response)
            try:
                await self.edit(
                    event, response, file=result_file, as_html=True, force_document=True
                )
            except Exception:
                try:
                    result_file.seek(0)
                except Exception:
                    pass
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
                    try:
                        await self.edit(event, response, as_html=True)
                    except Exception:
                        pass
        else:
            if _tb_raw:
                result_output = (
                    f'{CUSTOM_EMOJI["🧬"]} <b>{result_header}</b>\n'
                    f"<blockquote expandable>{result_text}</blockquote>"
                )
            elif result_text:
                result_output = result_text
            else:
                result_output = ""
            response = f"""{LANG_EMOJI["py"]} <b>{s["code"]}</b>
<blockquote expandable><code>{code_display}</code></blockquote>
{result_output}
<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> <code>{elapsed}{s["ms"]}</code></blockquote>"""
            response = await self._emo(response)
            try:
                await self.edit(event, response, as_html=True)
            except Exception:
                pass

    async def _rich_card(
        self, event, lang: str, code: str, sections, ok: bool, elapsed
    ) -> bool:
        """Rich result card. False: let the plain view (or file) handle it.

        The card carries the whole output in folded blocks. If Telegram
        refuses it, it is retried with less; what does not fit is attached
        to the card itself as a file.
        """
        if not self._cfg("rich_mode"):
            return False
        sections = [(t, str(v).rstrip("\n")) for t, v in sections if str(v).strip()]

        s = self.strings
        titles = {
            "code": "code",
            "output": "result_header_stdout",
            "error": "result_header_error",
            "return": "result_header_return",
        }
        caps = (12000, 3500) if self._cfg("rich_big_output") else (3500,)

        def badge(text, style=None):
            attr = f' style="{style}"' if style else ""
            return f'<tg-button type="disabled"{attr}>{text}</tg-button>'

        locale = self.kernel.config.get("language", "ru")
        words = {
            "ru": ("готово", "ошибка", "копировать код", "копировать вывод", "полный вывод файлом ниже"),
            "rofl": ("кайф", "всё сломалось", "копировать код", "копировать вывод", "полный вывод файлом ниже"),
            "uk": ("готово", "помилка", "копіювати код", "копіювати вивід", "повний вивід файлом нижче"),
        }.get(
            locale,
            ("ok", "error", "copy code", "copy output", "full output as a file below"),
        )
        good = str(s.get("rich_ok") or words[0])
        bad = str(s.get("rich_error") or words[1])
        key = {"Python": "py", "JavaScript": "js", "Ruby": "rb", "Rust": "rs"}.get(
            lang, "go"
        )
        icon = LANG_EMOJI.get(key, CUSTOM_EMOJI["💠"])
        shown_code = code[:1500] + ("..." if len(code) > 1500 else "")

        def clip(raw, cap):
            return raw if len(raw) <= cap else "…\n" + raw[-cap:]

        def block(title, raw, cap, bd, language=None):
            label = str(s.get(titles.get(title, title)) or title)
            body = html.escape(clip(raw, cap))
            if language:
                body = f'<code class="language-{language}">{body}</code>'
            body = f"<pre>{body}</pre>"
            lines = raw.count("\n") + 1
            if title == "error":
                head = (
                    bd(label, "danger")
                    if self._cfg("error_pills")
                    else f"<b>{label}</b>"
                )
                short = lines <= 12 and len(raw) <= 700
                return (
                    f"<p>{head}</p>\n<details{' open' if short else ''}>"
                    f"<summary>{lines}</summary>{body}</details>"
                )
            if lines > 12 or len(raw) > 700:
                return (
                    f"<details><summary><b>{label}</b> ({lines})</summary>{body}</details>"
                )
            head = (
                bd(label, "danger")
                if title == "error" and self._cfg("error_pills")
                else f"<b>{label}</b>"
            )
            return f"<p>{head}</p>\n{body}"

        def make_for(cap, note):
            def make(badges: bool) -> str:
                def bd(text, style=None):
                    if not badges:
                        return f"<code>{text}</code>"
                    return badge(text, style)

                st = bd(good, "success") if ok else bd(bad, "danger")
                parts = [
                    f"<blockquote>{icon} {bd(lang, 'primary')} {st}</blockquote>",
                    block("code", shown_code, cap, bd, lang.lower()),
                ]
                parts += [block(t, raw, cap, bd) for t, raw in sections]
                parts.append(
                    f"<p>{bd(str(elapsed) + ' ' + str(s.get('ms') or 'ms'))}</p>"
                )
                if badges and self._cfg("copy_buttons"):
                    def copy_pill(label, value):
                        safe = html.escape(value[:256], quote=True)
                        return (
                            f'<tg-button type="copy_text" style="link" text="{safe}">'
                            f"{label}</tg-button>"
                        )

                    pills = [copy_pill(words[2], code)]
                    first = next((r for t, r in sections if t != "error"), "")
                    if first.strip() and len(first.strip()) <= 256:
                        pills.append(copy_pill(words[3], first.strip()))
                    parts.append(f"<p>{' '.join(pills)}</p>")
                if note:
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
                    break  # a smaller cap would not shrink the card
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
                    if cut and want_file and embedded != "embedded":
                        await self._send_output_file(event, code, sections)
                    return True
            return False
        except Exception as err:
            self.kernel.logger.error(f"eval: rich card error: {err}")
            return False
        finally:
            for tmp in tmp_files:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def _write_output_file(self, code: str, sections) -> str:
        body = "\n\n".join(
            [f"# code\n{code}"] + [f"# {t}\n{raw}" for t, raw in sections]
        )
        fd, path = tempfile.mkstemp(prefix="eval_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(body)
        return path

    async def _embed_file(self, html_text: str, path: str):
        """The card with the file as a document block inside it (HTML has no
        document block, so the page is built from the parsed HTML)."""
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
            self.kernel.logger.debug(f"eval: cannot embed the file ({err})")
            return None

    async def _send_output_file(self, event, code: str, sections) -> None:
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
        cached = getattr(self, "_premium", None)
        if cached is None:
            try:
                cached = bool(await account_has_premium(self.client))
            except Exception:
                return False  # not cached: ask again next time
            self._premium = cached
        return cached

    async def _emo(self, text: str) -> str:
        """No Premium: custom emoji become tg://emoji links (still emoji)."""
        if await self._is_premium():
            return text
        return tg_emoji_to_link(text)

    async def _send_rich(
        self, event, make, premium: bool, embed_path: str | None = None
    ) -> bool | str:
        """Deliver the card. ``make(badges)`` renders the HTML.

        Premium: first try turning the command message itself into the card
        (no "via bot"), badges then plain <code> badges if refused. Otherwise,
        or if Telegram refuses, the inline bot sends it. Without Premium the
        emoji are links; if even that is refused, ordinary characters.
        """
        if (
            premium
            and not embed_path
            and self._cfg("rich_direct")
            and getattr(event, "out", False)
            and not getattr(self, "_direct_off", False)
        ):
            variants = [True, False] if getattr(self, "_direct_badges", True) else [False]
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
            text = _plain_emoji(make(True))  # retry once without custom emoji
        return False

    async def _run_subprocess(
        self, code: str, cmd: list[str], ext: str, lang_name: str, timeout: int = 30
    ) -> tuple[str, str | None, float]:
        code = html.unescape(code).replace("\u00a0", " ")
        start = time.time()
        tmp = tempfile.NamedTemporaryFile(
            suffix=ext, mode="w", delete=False, encoding="utf-8"
        )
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
                    elapsed = round((time.time() - start) * 1000, 2)
                    return "", f"⏱ rustc timeout ({timeout}s)", elapsed
                cerr_text = cerr.decode("utf-8", errors="replace").strip()
                if compile_proc.returncode != 0:
                    elapsed = round((time.time() - start) * 1000, 2)
                    try:
                        os.unlink(exe)
                    except Exception:
                        pass
                    return "", cerr_text or "Rust compilation failed", elapsed
                if not os.path.isfile(exe):
                    elapsed = round((time.time() - start) * 1000, 2)
                    try:
                        os.unlink(exe)
                    except Exception:
                        pass
                    return "", "Rust compilation produced no binary", elapsed
                proc = await asyncio.create_subprocess_exec(
                    exe,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            else:
                full_cmd = [*cmd, tmp.name]
                proc = await asyncio.create_subprocess_exec(
                    *full_cmd,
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
                elapsed = round((time.time() - start) * 1000, 2)
                return "", f"⏱ Timeout ({timeout}s)", elapsed
            elapsed = round((time.time() - start) * 1000, 2)
            out = stdout.decode("utf-8", errors="replace").strip()
            err = stderr.decode("utf-8", errors="replace").strip()
            if lang_name == "Rust":
                try:
                    os.unlink(exe)
                except Exception:
                    pass
            if proc.returncode != 0 and err:
                return out or "", err, elapsed
            if out:
                return out, None, elapsed
            if err:
                return "", err, elapsed
            return "[done]", None, elapsed
        except FileNotFoundError:
            elapsed = round((time.time() - start) * 1000, 2)
            return "", self.strings("not_installed", lang=lang_name), elapsed
        except Exception as e:
            elapsed = round((time.time() - start) * 1000, 2)
            return "", str(e), elapsed
        finally:
            try:
                os.unlink(tmp.name)
            except Exception:
                pass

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

        name = {"js": "JavaScript", "rb": "Ruby", "go": "Go", "rs": "Rust"}.get(
            lang_key, lang_key
        )
        sections = [("output", output or ""), ("error", error or "")]
        if await self._rich_card(event, name, code, sections, not error, elapsed):
            return

        if len(str(result_text)) > 4000:
            file_content = error or output
            fio = io.BytesIO(file_content.encode("utf-8", errors="replace"))
            fio.name = "result.txt"
            response = f"""{lang_emoji} <b>{s["code"]}</b>
<blockquote expandable><code>{code_display}</code></blockquote>
{CUSTOM_EMOJI["🧬"]} <b>{s["result_file"]}</b>
<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> <code>{elapsed}{s["ms"]}</code></blockquote>"""
            response = await self._emo(response)
            try:
                await self.edit(
                    event, response, file=fio, as_html=True, force_document=True
                )
            except Exception:
                try:
                    await self.client.send_file(
                        event.chat_id,
                        file=fio,
                        caption=response,
                        parse_mode="html",
                        reply_to=event.id,
                        force_document=True,
                    )
                except Exception:
                    pass
        else:
            if error:
                result_block = f"<blockquote expandable>{result_text}</blockquote>"
            else:
                result_block = f"<blockquote expandable><code>{html.escape(output)}</code></blockquote>"
            response = f"""{lang_emoji} <b>{s["code"]}</b>
<blockquote expandable><code>{code_display}</code></blockquote>
{CUSTOM_EMOJI["🧬"]} <b>{result_header}</b>
{result_block}
<blockquote>{CUSTOM_EMOJI["💠"]} <i>{s["executed_in"]}</i> <code>{elapsed}{s["ms"]}</code></blockquote>"""
            response = await self._emo(response)
            try:
                await self.edit(event, response, as_html=True)
            except Exception:
                pass

    async def _handle_piped(
        self, event, code: str, out: str, err, elapsed, lang: str, tb_raw=None
    ) -> bool:
        piped = getattr(event, "piped", False)
        if not piped:
            return False
        result = out if not err else err
        event.pipe_output = tb_raw or result
        return True

    @loader.command(
        "js",
        doc_en="<code> execute JavaScript (Node.js) code",
        doc_uk="<код> виконати JavaScript (Node.js) код",
        doc_ru="<кoд> выпoлнить JavaScript (Node.js) кoд",
    )
    async def cmd_js(self, event: Event) -> None:
        code = self.args_raw(event).strip()
        pipe_input = getattr(event, "pipe_input", None) or ""
        if not code and pipe_input:
            code = pipe_input
        if not code:
            await self.edit(event, f'❌ {self.strings("usage_js")}', parse_mode="html")
            return
        out, err, elapsed = await self._run_subprocess(
            code, ["node"], ".js", self.strings("lang_js")
        )
        if await self._handle_piped(event, code, out, err, elapsed, "js"):
            return
        await self._format_subprocess_output(event, code, out, err, elapsed, "js")

    @loader.command(
        "rb",
        doc_en="<code> execute Ruby code",
        doc_uk="<код> виконати Ruby код",
        doc_ru="<кoд> выпoлнить Ruby кoд",
    )
    async def cmd_rb(self, event: Event) -> None:
        code = self.args_raw(event).strip()
        pipe_input = getattr(event, "pipe_input", None) or ""
        if not code and pipe_input:
            code = pipe_input
        if not code:
            await self.edit(event, f'❌ {self.strings("usage_rb")}', parse_mode="html")
            return
        out, err, elapsed = await self._run_subprocess(
            code, ["ruby"], ".rb", self.strings("lang_rb")
        )
        if await self._handle_piped(event, code, out, err, elapsed, "rb"):
            return
        await self._format_subprocess_output(event, code, out, err, elapsed, "rb")

    @loader.command(
        "go",
        doc_en="<code> execute Go code",
        doc_uk="<код> виконати Go код",
        doc_ru="<кoд> выпoлнить Go кoд",
    )
    async def cmd_go(self, event: Event) -> None:
        code = self.args_raw(event).strip()
        pipe_input = getattr(event, "pipe_input", None) or ""
        if not code and pipe_input:
            code = pipe_input
        if not code:
            await self.edit(event, f'❌ {self.strings("usage_go")}', parse_mode="html")
            return
        out, err, elapsed = await self._run_subprocess(
            code, ["go", "run"], ".go", self.strings("lang_go")
        )
        if await self._handle_piped(event, code, out, err, elapsed, "go"):
            return
        await self._format_subprocess_output(event, code, out, err, elapsed, "go")

    @loader.command(
        "rs",
        doc_en="<code> execute Rust code",
        doc_uk="<код> виконати Rust код",
        doc_ru="<кoд> выпoлнить Rust кoд",
    )
    async def cmd_rs(self, event: Event) -> None:
        code = self.args_raw(event).strip()
        pipe_input = getattr(event, "pipe_input", None) or ""
        if not code and pipe_input:
            code = pipe_input
        if not code:
            await self.edit(event, f'❌ {self.strings("usage_rs")}', parse_mode="html")
            return
        out, err, elapsed = await self._run_subprocess(
            code, ["rustc"], ".rs", self.strings("lang_rs")
        )
        if await self._handle_piped(event, code, out, err, elapsed, "rs"):
            return
        await self._format_subprocess_output(event, code, out, err, elapsed, "rs")
