# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import asyncio
import html
import io
import os
import subprocess
import traceback
from datetime import datetime

import aiohttp
from telethon.errors import MessageIdInvalidError
from telethon.tl.functions.channels import EditPhotoRequest, InviteToChannelRequest
from telethon.tl.functions.messages import (
    AddChatUserRequest,
    CreateChatRequest,
    ExportChatInviteRequest,
    GetBotCallbackAnswerRequest,
)
from telethon.tl.types import InputMediaWebPage, InputUserSelf

import mcub_utils.utils as utils
from core.lib.loader.module_base import ModuleBase, callback, command, loop
from core.lib.loader.module_config import (
    Boolean,
    ConfigValue,
    Integer,
    ModuleConfig,
    Placeholders,
    Row,
    String,
)
from core.lib.types import Event, InlineMessage
from mcub_utils.utils import git_verify
from mcub_utils.utils.strings import Strings


class LogBot(ModuleBase):
    name = "log_bot"
    description: dict[dict[str], dict[str]] = {
        "ru": "Moдyль лoгиpoвaния",
        "uk": "Модуль логування",
        "en": "Log bot module",
    }
    author = "@Hairpin00"
    version = "1.1.0"

    strings: dict | Strings = {"name": "log_bot"}

    config = ModuleConfig(
        ConfigValue(
            "banner_url",
            default="https://raw.githubusercontent.com/hairpin01/MCUB-fork/refs/heads/main/img/start_userbot.png",
            description="banner url for start_userbot message",
            validator=String(),
        ),
        ConfigValue(
            "start_message",
            default="",
            description=(
                "Custom text for startup log message. Available placeholders:\n"
                "{mcub}, {kernel_version}, {started}, {commit_sha},\n"
                "{commit_url}, {update_status}, {update_status_link},\n"
                "{branch}, {module_version}, {module_name},\n"
                "{module_version_text}, {prefix}, {error_load_modules}"
            ),
            validator=Placeholders(placeholder_scope="any"),
        ),
        ConfigValue(
            "placeholders",
            default="",
            description="Available placeholders (auto-generated, read-only)",
            validator=String(),
        ),
        ConfigValue(
            "auto_update",
            default=False,
            description="Auto update MCUB",
            validator=Boolean(),
        ),
        Row(),
        ConfigValue(
            "chat_id",
            default=0,
            description=lambda mod: f"log chat id (saving for kernel config, module key not edit)\nnow the value is: {mod.kernel.config['log_chat_id']}",
            validator=Integer(),
            on_change=lambda mod, old, new: mod.apply_chat_id(old, new),
        ),
    )

    def apply_chat_id(self, old, new) -> None:
        self.kernel.config["log_chat_id"] = new
        self.kernel.save_config()

    async def get_git_commit(self):
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                cwd=os.path.dirname(os.path.abspath(__file__)),
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception:
            pass
        return "unknown"

    async def get_update_status(self):
        try:
            repo_path = os.path.dirname(os.path.abspath(__file__))

            async def run_git(args):
                process = await asyncio.create_subprocess_exec(
                    "git",
                    *args,
                    cwd=repo_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await process.communicate()
                return process.returncode, stdout.decode().strip()

            try:
                await asyncio.wait_for(run_git(["fetch", "origin"]), timeout=5)
            except TimeoutError:
                return self.lang["git_timeout"]

            code, output = await run_git(["rev-list", "--count", "HEAD..@{u}"])

            if code == 0 and output.isdigit():
                updates_count = int(output)
                if updates_count > 0:
                    return self.lang["updates_available"].format(count=updates_count)

            return self.lang["up_to_date"]

        except Exception as e:
            self.log.error(f"{self.lang['git_error']}: {e}")
            return self.lang["git_error"]

    async def get_new_commits(self):
        """Вoзвpaщaeт cпиcoк нoвыx кoммитoв (sha, subject, author, time) oтнocитeльнo HEAD."""
        try:
            repo_path = os.path.dirname(os.path.abspath(__file__))

            async def run_git(args):
                process = await asyncio.create_subprocess_exec(
                    "git",
                    *args,
                    cwd=repo_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await process.communicate()
                return process.returncode, stdout.decode().strip()

            try:
                await asyncio.wait_for(run_git(["fetch", "origin"]), timeout=10)
            except TimeoutError:
                return None

            code, output = await run_git(
                [
                    "log",
                    "HEAD..@{u}",
                    "--format=%h\x1f%s\x1f%an\x1f%ci",
                ]
            )
            if code != 0 or not output:
                return []

            commits = []
            for line in output.splitlines():
                parts = line.split("\x1f", 3)
                if len(parts) == 4:
                    sha, subject, author, date_str = parts
                    try:
                        dt = datetime.fromisoformat(date_str.strip())
                        time_str = dt.strftime("%d.%m %H:%M")
                    except Exception:
                        time_str = date_str.strip()[:16]
                    commits.append(
                        (sha.strip(), subject.strip(), author.strip(), time_str)
                    )
            return commits

        except Exception as e:
            self.log.error(f"get_new_commits error: {e}")
            return None

    async def notify_new_commits(self, commits, branch):
        """Oтпpaвляeт yвeдoмлeниe o нoвыx кoммитax в лoг-чaт."""
        if not self.kernel.log_chat_id:
            return

        header = self.lang["new_commits_header"].format(
            count=len(commits), branch=branch
        )

        MAX_COMMITS = 5
        commit_lines = []
        for sha, subject, author, time_str in commits[:MAX_COMMITS]:
            commit_lines.append(
                f"<blockquote><code>{sha}</code> {html.escape(subject)} | "
                f"{time_str} | By {html.escape(author)}</blockquote>"
            )

        remaining = len(commits) - MAX_COMMITS
        if remaining > 0:
            commit_lines.append(
                f"<blockquote>{self.lang['and_more_commits'].format(remaining)}</blockquote>"
            )

        text = header + "\n\n" + "\n".join(commit_lines)
        btn = self.Button.inline(
            self.lang["new_commits_btn"], self.on_update_callback, style="primary"
        )

        update_image_url = "https://raw.githubusercontent.com/hairpin01/MCUB-fork/refs/heads/main/img/update.png"

        try:
            sender = None
            if getattr(self.kernel, "bot_client", False):

                if (
                    self.kernel.bot_client
                    and await self.kernel.bot_client.is_user_authorized()
                ):
                    sender = self.kernel.inline.bot
                else:
                    sender = self.kernel.client

            _message_load = await sender.send_message(
                self.kernel.log_chat_id,
                self.strings("banner_load"),
            )

            _message_edit = await _message_load.edit(
                text,
                file=InputMediaWebPage(update_image_url, optional=True),
                invert_media=True,
                parse_mode="html",
                buttons=[[btn]],
            )
            if self.config.get("auto_update") or False:
                try:
                    all_buttons = [btn for row in _message_edit.buttons for btn in row]
                    button = all_buttons[0]

                    await self.client(
                        GetBotCallbackAnswerRequest(
                            peer=_message_edit.peer_id,
                            msg_id=_message_edit.id,
                            data=button.data,
                        )
                    )
                except MessageIdInvalidError:
                    self.kernel.logger.warning(
                        "notify_new_commits: message was deleted before button could be clicked"
                    )
                except Exception as e:
                    if e.__class__.__name__ == "MessageIdInvalidError":
                        self.kernel.logger.warning(
                            "notify_new_commits: callback target is no longer valid"
                        )
                        return
                    await self.kernel.handle_error(
                        e, message='Failed call "click"', event=_message_edit
                    )
                    raw_tb = "".join(
                        traceback.format_exception(type(e), e, e.__traceback__)
                    ).replace("Traceback (most recent call last):\n", "")
                    await _message_edit.edit(
                        self.strings["error"]("full_error", error=e, full_error=raw_tb),
                        parse_mode="html",
                    )
        except Exception as e:
            self.kernel.logger.error(f"notify_new_commits error: {e}")

    update_check_interval = 60

    @loop(
        interval=update_check_interval,
        wait_before=True,
    )
    async def update_check_loop(self):
        if not self.kernel.log_chat_id:
            return

        try:
            branch = await self.kernel.version_manager.detect_branch()
            commits = await self.get_new_commits()

            if not commits:  # None or []
                return

            newest_sha = commits[0][0]
            stored = await self.kernel.db_get(
                "log_bot", "last_notified_sha"
            ) or self.kernel.cache.get("log_bot:last_notified_sha")
            if newest_sha == stored:
                return

            await self.notify_new_commits(commits, branch)
            await self.kernel.db_set("log_bot", "last_notified_sha", newest_sha)
            self.kernel.cache.set("log_bot:last_notified_sha", newest_sha)

        except Exception as e:
            self.log.error(f"update_check_loop error: {e}")

    async def _apply_update(self, call: InlineMessage, target: str) -> None:
        """Fast-forward to the exact commit ``target``, report, restart."""
        repo_path = os.path.dirname(os.path.abspath(__file__))
        rc, out, err = await git_verify.merge_commit(
            repo_path, target, ff_only=True, timeout=30
        )
        if rc != 0:
            raise Exception(f"git merge failed (code {rc}): {err or out}")

        proc2 = await asyncio.create_subprocess_exec(
            "git",
            "rev-parse",
            "--short",
            "HEAD",
            cwd=repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout2, _ = await proc2.communicate()
        sha = stdout2.decode().strip() or "?"

        self.kernel.cache.set("log_bot:last_notified_sha", sha)

        await self.edit(
            call,
            self.lang["update_done"].format(sha=sha),
            as_html=True,
            buttons=None,
        )
        await self.invoke("restart", chat_id=self.kernel.log_chat_id)

    async def _prompt_mismatch(
        self,
        call: InlineMessage,
        result: git_verify.VerifyResult,
        branch: str,
    ) -> None:
        """Show the warning with [force] / [skip] instead of updating."""
        text = self.strings(
            "sig_mismatch", sha=result.short, branch=html.escape(branch)
        )
        force_btn = self.Button.inline(
            self.strings("sig_btn_force"),
            self.on_force_update_callback,
            args=(result.sha,),
            style="danger",
        )
        skip_btn = self.Button.inline(
            self.strings("sig_btn_skip"),
            self.on_skip_update_callback,
            args=(result.sha,),
            style="primary",
        )
        await self.edit(call, text, buttons=[[force_btn, skip_btn]], as_html=True)

    @callback()
    async def on_update_callback(self, call: InlineMessage, data=None):
        await call.answer()
        try:
            await self.edit(
                call, self.lang["update_running"], buttons=None, as_html=True
            )
        except Exception:
            pass
        try:
            repo_path = os.path.dirname(os.path.abspath(__file__))
            branch = await self.kernel.version_manager.detect_branch()

            # Resolve the exact commit first: what we verify is what we merge.
            # With auto_update this click is automatic, but a commit that fails
            # verification is never applied here: it stops at the prompt below
            # and waits for a human to press the "continue" button.
            target = await git_verify.fetch_target(repo_path, branch, timeout=30)

            if not await git_verify.is_up_to_date(repo_path, target):
                result = await git_verify.check_commit(repo_path, target)
                if not result.ok:
                    self.log.error(git_verify.WARNING)
                    self.log.error(f"log_bot: {result.describe()}")
                    await self._prompt_mismatch(call, result, branch)
                    return

            await self._apply_update(call, target)
        except Exception as e:
            await self.edit(
                call,
                self.lang["update_error"].format(error=html.escape(str(e))),
                as_html=True,
                buttons=None,
            )

    @callback()
    async def on_force_update_callback(self, call: InlineMessage, sha: str):
        await call.answer()
        self.log.warning(
            f"log_bot: forced update to commit {sha[:12]} "
            "that failed signature verification"
        )
        try:
            await self.edit(
                call,
                self.strings("sig_forcing", sha=sha[:12]),
                buttons=None,
                as_html=True,
            )
            await self._apply_update(call, sha)
        except Exception as e:
            await self.edit(
                call,
                self.lang["update_error"].format(error=html.escape(str(e))),
                as_html=True,
                buttons=None,
            )

    @callback()
    async def on_skip_update_callback(self, call: InlineMessage, sha: str):
        await call.answer()
        self.log.info(f"log_bot: commit {sha[:12]} skipped, not merged")
        await self.edit(
            call,
            self.strings("sig_skipped", sha=sha[:12]),
            buttons=None,
            as_html=True,
        )

    async def setup_log_chat(self):

        if self.kernel.config.get("log_chat_id"):
            self.kernel.log_chat_id = self.kernel.config["log_chat_id"]
            bot_entity = await self._get_log_bot_entity()
            await self._ensure_log_bot_access(bot_entity)
            return True

        self.log.info(
            f"{self.kernel.Colors.YELLOW}{self.lang['setup_log_group']}{self.kernel.Colors.RESET}"
        )

        try:
            async for dialog in self.kernel.client.iter_dialogs():
                if dialog.title and "MCUB-logs" in dialog.title:
                    self.kernel.log_chat_id = dialog.id
                    self.kernel.config["log_chat_id"] = dialog.id
                    self.kernel.save_config()
                    bot_entity = await self._get_log_bot_entity()
                    await self._ensure_log_bot_access(bot_entity)

                    self.log.info(
                        f"{self.kernel.Colors.GREEN}✅ {dialog.title}{self.kernel.Colors.RESET}"
                    )
                    return True
        except Exception as e:
            self.log.error(f"{self.lang['searching_logs']}: {e}")

        self.log.info(
            f"{self.kernel.Colors.YELLOW}{self.lang['creating_log_group']}{self.kernel.Colors.RESET}"
        )

        users_to_invite = [InputUserSelf()]
        bot_entity = await self._get_log_bot_entity()
        if bot_entity:
            users_to_invite.append(bot_entity)

        try:
            me = await self.kernel.client.get_me()
            created = await self.kernel.client(
                CreateChatRequest(
                    title=f"MCUB-logs [{me.first_name}]", users=users_to_invite
                )
            )

            chat_id = None
            if hasattr(created, "updates") and created.updates:
                updates_list = (
                    created.updates.updates
                    if hasattr(created.updates, "updates")
                    else created.updates
                )
                if hasattr(updates_list, "__iter__"):
                    for update in updates_list:
                        if hasattr(update, "participants") and hasattr(
                            update.participants, "chat_id"
                        ):
                            chat_id = update.participants.chat_id
                            break
                if (
                    not chat_id
                    and hasattr(created.updates, "chats")
                    and created.updates.chats
                ):
                    chat_id = created.updates.chats[0].id
            self.log.debug(f"chat_id:{chat_id}")

            if not chat_id and hasattr(created, "chats") and created.chats:
                chat_id = created.chats[0].id

            if not chat_id:
                self.log.error(
                    f"{self.kernel.Colors.RED}{self.lang['chat_id_error']}{self.kernel.Colors.RESET}"
                )
                return False

            self.kernel.log_chat_id = chat_id
            self.kernel.config["log_chat_id"] = self.kernel.log_chat_id

            self.log.debug(f"Chat created. ID: {self.kernel.log_chat_id}")

            try:
                # Use the project's own GitHub-hosted avatar instead of a
                # third-party paste/shortlink service (x0.at) that could be
                # taken down, redirected, or serve malicious content.
                _LOG_GROUP_AVATAR_URL = (
                    "https://raw.githubusercontent.com/hairpin01/MCUB-fork"
                    "/refs/heads/main/img/start_userbot.png"
                )
                async with aiohttp.ClientSession() as session:
                    async with session.get(_LOG_GROUP_AVATAR_URL) as resp:
                        if resp.status == 200:
                            photo_data = await resp.read()

                            content_type = resp.headers.get(
                                "Content-Type", "image/jpeg"
                            )
                            ext_map = {
                                "image/jpeg": "photo.jpg",
                                "image/jpg": "photo.jpg",
                                "image/png": "photo.png",
                                "image/webp": "photo.jpg",
                                "image/gif": "photo.gif",
                            }
                            filename = ext_map.get(
                                content_type.split(";")[0].strip(), "photo.jpg"
                            )

                            buf = io.BytesIO(photo_data)
                            buf.name = filename

                            input_file = await self.kernel.client.upload_file(buf)
                            await self.kernel.client(
                                EditPhotoRequest(channel=chat_id, photo=input_file)
                            )
            except Exception as e:
                self.log.warning(
                    f"{self.kernel.Colors.YELLOW}{self.lang['avatar_error']}: {e}{self.kernel.Colors.RESET}"
                )

            try:
                invite = await self.kernel.client(
                    ExportChatInviteRequest(self.kernel.log_chat_id)
                )
                if hasattr(invite, "link"):
                    self.log.info(
                        f"{self.kernel.Colors.GREEN}✅ {invite.link}{self.kernel.Colors.RESET}"
                    )
            except Exception as e:
                self.log.warning(
                    f"{self.kernel.Colors.YELLOW}{self.lang['invite_error']}: {e}{self.kernel.Colors.RESET}"
                )

            await self._ensure_log_bot_access(bot_entity)

            self.kernel.save_config()

            self.log.info(
                f"{self.kernel.Colors.GREEN}✅ {self.kernel.log_chat_id}{self.kernel.Colors.RESET}"
            )
            return True

        except Exception as e:
            import traceback

            tb = traceback.format_exc()
            self.log.error(
                f"{self.kernel.Colors.RED}{self.lang['chat_create_error']}: {e}{self.kernel.Colors.RESET}\n{tb}"
            )

            return False

    async def _get_log_bot_entity(self):
        if not (
            hasattr(self.kernel, "bot_client")
            and self.kernel.bot_client
            and await self.kernel.bot_client.is_user_authorized()
        ):
            self.log.warning(
                f"{self.lang['bot_prepare_error']}: bot client is unavailable"
            )
            return None

        try:
            bot_me = await self.kernel.bot_client.get_me()
            username = getattr(bot_me, "username", None)
            if not username:
                self.log.warning(
                    f"{self.lang['bot_prepare_error']}: bot username is unavailable"
                )
                return None
            return await self.kernel.client.get_input_entity(username)
        except Exception as e:
            self.log.warning(f"{self.lang['bot_prepare_error']}: {e}")
            return None

    async def _ensure_log_bot_access(self, bot_entity) -> bool:
        if not self.kernel.log_chat_id or not bot_entity:
            return False

        added = await self._add_log_bot_to_chat(bot_entity)
        if not added:
            return False
        promoted = await self._promote_log_bot(bot_entity)
        return promoted

    async def _add_log_bot_to_chat(self, bot_entity) -> bool:
        try:
            chat = await self.kernel.client.get_entity(self.kernel.log_chat_id)
            if getattr(chat, "megagroup", False) or getattr(chat, "broadcast", False):
                await self.kernel.client(InviteToChannelRequest(chat, [bot_entity]))
            else:
                await self.kernel.client(
                    AddChatUserRequest(
                        chat_id=getattr(chat, "id", self.kernel.log_chat_id),
                        user_id=bot_entity,
                        fwd_limit=0,
                    )
                )
            self.log.info(
                f"{self.kernel.Colors.GREEN}{self.lang['bot_added']}{self.kernel.Colors.RESET}"
            )
            return True
        except Exception as e:
            if self._is_already_participant_error(e):
                self.log.debug("Log bot is already in the log chat")
                return True
            self.log.warning(
                f"{self.kernel.Colors.YELLOW}{self.lang['bot_add_error']}: {e}{self.kernel.Colors.RESET}"
            )
            return False

    async def _promote_log_bot(self, bot_entity) -> bool:
        try:
            chat = await self.kernel.client.get_entity(self.kernel.log_chat_id)
            if await self._log_bot_is_admin(chat, bot_entity):
                self.log.debug("Log bot already has admin rights")
                return True

            await self.kernel.client.edit_admin(
                chat,
                bot_entity,
                is_admin=True,
                title="MCUB logs",
            )
            self.log.info(
                f"{self.kernel.Colors.GREEN}Log bot admin rights granted{self.kernel.Colors.RESET}"
            )
            return True
        except Exception as e:
            try:
                chat = await self.kernel.client.get_entity(self.kernel.log_chat_id)
                if await self._log_bot_is_admin(chat, bot_entity):
                    self.log.debug(
                        "Log bot already has admin rights after edit_admin failure: %s",
                        e,
                    )
                    return True
            except Exception:
                pass

            self.log.warning(
                f"{self.kernel.Colors.YELLOW}Log bot admin rights were not granted: {e}{self.kernel.Colors.RESET}"
            )
            return False

    async def _log_bot_is_admin(self, chat, bot_entity) -> bool:
        try:
            permissions = await self.kernel.client.get_permissions(chat, bot_entity)
        except Exception as e:
            self.log.debug("Could not check log bot permissions: %s", e)
            return False

        return bool(getattr(permissions, "is_admin", False))

    @staticmethod
    def _is_already_participant_error(error: Exception) -> bool:
        error_name = type(error).__name__.lower()
        error_text = str(error).lower()
        return (
            "useralreadyparticipant" in error_name
            or "user_already_participant" in error_text
        )

    @command(
        "log_setup",
        doc_en="setup logging chat",
        doc_ru="нacтpoить чaт для лoгoв",
        doc_uk="налаштувати чат для логів",
    )
    async def log_setup_handler(self, event: Event):
        await event.edit(self.lang["log_setup_title"])
        if await self.setup_log_chat():
            await event.edit(
                f"{self.lang['log_setup_success']}\nID: `{self.kernel.log_chat_id}`"
            )
        else:
            await event.edit(self.lang["log_setup_fail"])

    async def mcub_handler(self):
        me = self.kernel.cache.get("log_bot:me")
        if me is None:
            me = await self.kernel.client.get_me()
            self.kernel.cache.set("log_bot:me", me, ttl=3600)
        mcub_emoji = (
            '<tg-emoji emoji-id="5470015630302287916">🔮</tg-emoji><tg-emoji emoji-id="5469945764069280010">🔮</tg-emoji><tg-emoji emoji-id="5469943045354984820">🔮</tg-emoji><tg-emoji emoji-id="5469879466954098867">🔮</tg-emoji>'
            if me.premium
            else "MCUB"
        )
        return mcub_emoji

    async def send_startup_message(self):
        if not self.kernel.log_chat_id:
            return
        cfg = self.config
        update_status = await self.get_update_status()
        image_url = (
            cfg.get("banner_url")
            or "https://raw.githubusercontent.com/hairpin01/MCUB-fork/refs/heads/main/img/start_userbot.png"
        )

        branch = await self.kernel.version_manager.detect_branch()
        commit_sha = await self.kernel.version_manager.get_commit_sha()
        commit_url = await self.kernel.version_manager.get_github_commit_url()

        if commit_url:
            commit_display = f'<b><a href="{commit_url}">{update_status}</a></b>'
        else:
            commit_display = f"<b>{update_status}</b>"

        mcub = await self.mcub_handler()
        module_version_text = self.lang("version", version=self.version, name=self.name)
        default_message = f"""<b>{mcub}</b> <b>{self.kernel.VERSION}</b> {self.lang["started"]}
<blockquote><b><tg-emoji emoji-id="5368585403467048206">🔭</tg-emoji> GitHub commit SHA:</b> <code>{commit_sha}</code>
<tg-emoji emoji-id="5467480195143310096">🎩</tg-emoji> <b>{self.lang["update_status"]}:</b> <i>{commit_display}</i>
<tg-emoji emoji-id="5436275698664759373">🌂</tg-emoji> <b>branch:</b> <code>{branch}</code>
{module_version_text}{"" if self.kernel.error_load_modules else "</blockquote>"}"""

        if self.kernel.error_load_modules:
            default_message += f'\n<tg-emoji emoji-id="5467928559664242360">❗</tg-emoji> <b>Error load modules:</b> <code>{self.kernel.error_load_modules}</code></blockquote>'

        default_message += f'\n<tg-emoji emoji-id="5426900601101374618">🧿</tg-emoji> <b><i>{self.lang["prefix"]}:</i></b> <code>{self.kernel.custom_prefix}</code>'

        custom_message = cfg.get("start_message") or ""
        if custom_message:
            try:
                message = await utils.resolve_placeholders(
                    self.name,
                    custom_message,
                    data={
                        "mcub": mcub,
                        "kernel_version": self.kernel.VERSION,
                        "started": self.lang["started"],
                        "commit_sha": commit_sha,
                        "commit_url": commit_url or "",
                        "update_status": update_status,
                        "update_status_link": commit_display,
                        "branch": branch,
                        "module_version": self.version,
                        "module_name": self.name,
                        "module_version_text": module_version_text,
                        "prefix": self.kernel.custom_prefix,
                        "error_load_modules": self.kernel.error_load_modules or "",
                    },
                    strict=False,
                )
            except Exception as e:
                self.log.error(f"start_message template error: {e}")
                message = default_message
        else:
            message = default_message

        try:
            if await self.kernel.bot_client.is_user_authorized():
                _message_load = await self.kernel.bot_client.send_message(
                    self.kernel.log_chat_id,
                    self.strings("banner_load"),
                    parse_mode="html",
                )

                await _message_load.edit(
                    message,
                    file=InputMediaWebPage(image_url, optional=True),
                    invert_media=True,
                    parse_mode="html",
                )
                self.log.info(
                    f"{self.kernel.Colors.GREEN}{self.lang['startup_via_bot']}{self.kernel.Colors.RESET}"
                )
            else:
                _message_load = await self.client.send_message(
                    self.kernel.log_chat_id,
                    self.strings("banner_load"),
                    parse_mode="html",
                )

                await _message_load.edit(
                    message,
                    file=InputMediaWebPage(image_url, optional=True),
                    invert_media=True,
                    parse_mode="html",
                )

                self.log.error(
                    f"{self.kernel.Colors.YELLOW}{self.lang['startup_via_userbot']}{self.kernel.Colors.RESET}"
                )
        except Exception as e:
            self.log.error(
                f"{self.kernel.Colors.RED}{self.lang['startup_error']}: {e}{self.kernel.Colors.RESET}"
            )

    async def send_log_message_via_bot(self, text, file=None):
        if not self.kernel.log_chat_id:
            return False
        try:
            if (
                hasattr(self.kernel, "bot_client")
                and self.kernel.bot_client
                and await self.kernel.bot_client.is_user_authorized()
            ):
                client_to_use = self.kernel.bot_client
            else:
                client_to_use = self.kernel.client
            if file:
                await client_to_use.send_file(
                    self.kernel.log_chat_id, file, caption=text, parse_mode="html"
                )
            else:
                await client_to_use.send_message(
                    self.kernel.log_chat_id, text, parse_mode="html"
                )
            return True
        except Exception as e:
            try:
                if client_to_use == self.kernel.bot_client:
                    fallback_client = self.kernel.client
                else:
                    fallback_client = self.kernel.bot_client
                if fallback_client and await fallback_client.is_user_authorized():
                    if file:
                        await fallback_client.send_file(
                            self.kernel.log_chat_id,
                            file,
                            caption=text,
                            parse_mode="html",
                        )
                    else:
                        await fallback_client.send_message(
                            self.kernel.log_chat_id, text, parse_mode="html"
                        )
                    return True
            except Exception:
                pass
            self.log.error(
                f"{self.kernel.Colors.RED}{self.lang['send_log_error']}: {e}{self.kernel.Colors.RESET}"
            )
            return False

    # async def log_info(text):
    #     await send_log_message_via_bot(kernel, f"🧬 {text}")
    #
    # async def log_warning(text):
    #     await send_log_message_via_bot(kernel, f"⚠️ {text}")
    #
    # async def log_error(text):
    #     await send_log_message_via_bot(kernel, f"❌ {text}")
    #
    # async def log_network(text):
    #     await send_log_message_via_bot(kernel, f"✈️ {text}")
    #
    # async def log_module(text):
    #     await send_log_message_via_bot(kernel, f"🧿 {text}")
    #
    # kernel.send_log_message = lambda text, file=None: send_log_message_via_bot(
    #     kernel, text, file
    # )
    # kernel.log_info = log_info
    # kernel.log_warning = log_warning
    # self.kernel.log_error = log_error
    # self.kernel.log_network = log_network
    # self.kernel.log_module = log_module

    async def _run_startup_tasks(self) -> None:
        try:
            await self.setup_log_chat()
            await self.send_startup_message()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.log.warning("log_bot background startup failed: %s", e)

    async def on_load(self):
        await super().on_load()

        self.lang = self.strings
        if self.kernel.config.get("log_chat_id"):
            self.kernel.log_chat_id = self.kernel.config["log_chat_id"]
        self._startup_task = asyncio.create_task(self._run_startup_tasks())

    async def on_unload(self):
        startup_task = getattr(self, "_startup_task", None)
        if startup_task and not startup_task.done():
            startup_task.cancel()
            try:
                await startup_task
            except (asyncio.CancelledError, Exception):
                pass
        await super().on_unload()
