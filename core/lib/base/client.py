# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import os
import random
import sys
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from typing import TYPE_CHECKING

from .telegram_backend import (
    bot_token_key,
    config_value,
    is_test_backend,
    open_test_session,
    session_name,
)

# Only module initialization tasks inherit this mapping. Clear it on exit
# because long-lived tasks spawned by modules can retain a copy of the context.
_module_users: ContextVar[dict | None] = ContextVar("mcub_module_users", default=None)


@contextmanager
def module_identities(kernel):
    users = {}
    for client in (kernel.client, getattr(kernel, "bot_client", None)):
        if (
            client is not None
            and (user := getattr(client, "_startup_user", None)) is not None
        ):
            users[client] = user
            client._startup_user = None
    token = _module_users.set(users)
    try:
        yield
    finally:
        users.clear()
        _module_users.reset(token)


try:
    from telethon import TelegramClient as _TelegramClient, events
except Exception as e:
    print(f"\033[93m⚠  Degraded: telethon import failed in client.py: {e}\033[0m")
    TelegramClient = None
    events = None
else:

    class TelegramClient(_TelegramClient):
        """Keep Telethon-MCUB handler ownership without loading frame source."""

        async def get_me(self, input_peer: bool = False):
            users = _module_users.get()
            if not input_peer and users and self in users and self.is_connected():
                user = users[self]
                if user.id == self._self_id:
                    return deepcopy(user)
            return await super().get_me(input_peer=input_peer)

        def _get_caller_module(self) -> str | None:
            frame = sys._getframe(1)
            while frame is not None:
                name = frame.f_globals.get("__name__")
                if isinstance(name, str) and not name.startswith("telethon"):
                    module = sys.modules.get(name)
                    if getattr(module, "__dict__", None) is frame.f_globals:
                        return name
                frame = frame.f_back
            return None


if TYPE_CHECKING:
    from kernel import Kernel

DEVICE_MODELS = [
    "Samsung Galaxy S23 Ultra",
    "Samsung Galaxy S22",
    "Samsung Galaxy A54",
    "Xiaomi Redmi Note 12",
    "Xiaomi 13 Pro",
    "Xiaomi Poco F5",
    "OnePlus 11",
    "OnePlus Nord 3",
    "Google Pixel 8 Pro",
    "Google Pixel 7a",
    "Nothing Phone 2",
    "Realme GT 5",
    "Vivo X90 Pro",
    "Oppo Find X6",
    "Huawei P60 Pro",
    "Sony Xperia 1 V",
    "Asus ROG Phone 7",
    "Motorola Edge 40",
    "Nokia X30",
    "Fairphone 5",
    "MacBook Pro 16",
    "MacBook Pro 14",
    "MacBook Air M2",
    "MacBook Air M1",
    "MacBook Pro M3",
    "iMac 24",
    "iMac 27",
    "Mac Studio",
    "Mac Mini",
    "Dell XPS 15",
    "Dell XPS 13",
    "Dell Inspiron 15",
    "Lenovo ThinkPad X1",
    "Lenovo ThinkPad T14",
    "Lenovo IdeaPad 5",
    "HP Spectre x360",
    "HP Pavilion 15",
    "HP EliteBook 840",
    "ASUS ROG Zephyrus G14",
    "ASUS ROG Strix G15",
    "ASUS ZenBook 14",
    "Acer Aspire 5",
    "Acer Swift 3",
    "Microsoft Surface Laptop 5",
    "Microsoft Surface Pro 9",
    "Microsoft Surface Go 3",
    "MSI Stealth 15",
    "Razer Blade 15",
    "Gigabyte AERO 15",
]

SYSTEM_VERSIONS = [
    "Android 14",
    "Android 13",
    "Android 12",
    "MIUI 14",
    "MIUI 13",
    "OxygenOS 14",
    "OxygenOS 13",
    "One UI 6",
    "One UI 5",
    "ColorOS 14",
    "ColorOS 13",
    "Funtouch 14",
    "HarmonyOS 4",
    "iOS 17",
    "iOS 16",
    "Windows 11",
    "Windows 10",
    "Windows 8.1",
    "macOS 14",
    "macOS 13",
    "macOS 12",
    "Ubuntu 24.04",
    "Ubuntu 22.04",
    "Ubuntu 20.04",
    "Debian 12",
    "Debian 11",
    "Fedora 40",
    "Fedora 39",
    "Arch Linux",
    "Linux Mint 21",
    "Linux Mint 20",
    "Manjaro 24",
    "Gentoo 13",
]


class ClientManager:
    """Manages the user Telegram client and the optional inline bot."""

    def __init__(self, kernel: Kernel) -> None:
        self.k = kernel
        self._inline_bot_lock = asyncio.Lock()
        self._inline_bot_token: str | None = None
        self._inline_bot_client = None
        self._inline_bot_task: asyncio.Task | None = None
        self._inline_handlers = None

    def _get_session_path(self, name: str) -> str:
        """Get session path in ~/.MCUB/{hash}/sessions/."""
        from mcub_utils.utils.security import get_sessions_dir

        name = session_name(self.k, name)
        api_id = getattr(self.k, "API_ID", None)
        api_hash = getattr(self.k, "API_HASH", None)

        if api_id and api_hash:
            sessions_dir = get_sessions_dir(api_id, api_hash)
            return f"{sessions_dir}/{name}"
        return name

    async def init_client(self) -> bool:
        """Create, configure, and authorize the main TelegramClient.

        Returns:
            True when the client is authorized and ready.
        """
        from telethon.sessions import SQLiteSession

        from mcub_utils.utils.platform import PlatformDetector, get_platform_name
        from mcub_utils.utils.security import (
            ensure_locked_after_write,
            migrate_sessions_and_db,
        )

        k = self.k

        api_id = getattr(k, "API_ID", None)
        api_hash = getattr(k, "API_HASH", None)

        if api_id and api_hash and not is_test_backend(k):
            migrated = migrate_sessions_and_db(api_id, api_hash, k.logger)
            if migrated:
                k.logger.info("Migrated sessions/DB to ~/.MCUB/")

        platform = PlatformDetector()
        detected_platform = platform.detect()
        proxy_enabled = bool(k.config.get("proxy"))
        if proxy_enabled:
            proxy = k.config["proxy"]
            if isinstance(proxy, dict):
                required_keys = {"proxy_type", "addr", "port"}
                missing = required_keys - set(proxy.keys())
                if missing:
                    k.logger.error(
                        "Proxy config missing required keys: %s. "
                        "Expected: proxy_type, addr, port. "
                        "Proxy will be ignored.",
                        missing,
                    )
                    proxy = None
                else:
                    known_types = {"socks5", "socks4", "http", 1, 2, 3}
                    if proxy.get("proxy_type") not in known_types:
                        k.logger.error(
                            "Unknown proxy_type=%r. Expected one of: %s. "
                            "Proxy will be ignored.",
                            proxy.get("proxy_type"),
                            "socks5, socks4, http",
                        )
                        proxy = None
            elif not isinstance(proxy, (tuple, list)):
                k.logger.error(
                    "Proxy config must be a dict or tuple, got %s. Proxy will be ignored.",
                    type(proxy).__name__,
                )
                proxy = None
        else:
            proxy = None
        k.logger.info(
            f"Initializing MCUB on {get_platform_name()} "
            f"(Python {sys.version_info.major}.{sys.version_info.minor})..."
        )
        k.logger.debug(
            "Preparing Telegram client session=%r platform=%r proxy_enabled=%s version=%s",
            "user_session",
            detected_platform,
            proxy_enabled,
            k.VERSION,
        )

        session_path = self._get_session_path("user_session")

        device_model = random.choice(DEVICE_MODELS)
        system_version = random.choice(SYSTEM_VERSIONS)
        arch = "64-bit" if sys.maxsize > 2**32 else "32-bit"
        app_version = f"{k.VERSION} {arch}"

        k.client = TelegramClient(
            (
                open_test_session(session_path)
                if is_test_backend(k)
                else SQLiteSession(session_path)
            ),
            k.API_ID,
            k.API_HASH,
            proxy=proxy,
            connection_retries=999999,
            request_retries=3,
            flood_sleep_threshold=30,
            device_model=device_model,
            system_version=system_version,
            app_version=app_version,
            lang_code="en",
            system_lang_code="en-US",
            base_logger=None,
            catch_up=False,
            auto_reconnect=True,
        )

        try:
            k.logger.debug("Starting Telegram client authorization phone=%r", k.PHONE)
            k.client.set_protection_mode("off")
            await k.client.start(phone=k.PHONE, max_attempts=3)

            session_file = f"{session_path}.session"
            ensure_locked_after_write(session_file, k.logger)

            authorized = await k.client.is_user_authorized()
            k.logger.debug("Telegram client authorized=%s", authorized)
            if not authorized:
                k.logger.error("Authorization failed")
                return False

            me = await k.client.get_me()
            if not me or not hasattr(me, "id"):
                k.logger.error("Invalid user data received")
                return False

            k.client._startup_user = me
            k.ADMIN_ID = me.id
            k.logger.debug(
                "Telegram client ready admin_id=%s first_name=%r",
                me.id,
                getattr(me, "first_name", None),
            )
            k.logger.info(f"Authorized as: {me.first_name} (ID: {me.id})")
            k.premium_user = True if me.premium else False

            if not k.premium_user:
                k.client.convert_emoji = True
                k.logger.debug("convert emoji on: %s", k.client.convert_emoji)
            return True

        except Exception as e:
            k.logger.error(f"Client init error: {e}")
            traceback.print_exc()
            return False

    async def _invalidate_session_on_token_change(
        self, session_path: str, token: str
    ) -> None:
        """Delete old session files when the bot token has changed.

        Compares a SHA-256 hash of *token* against a ``.token_marker`` file
        stored next to the session.  If they differ the token has been
        rotated and the stale session must be removed so that Telethon
        re-authorises with the new credentials.
        """
        k = self.k
        marker_path = f"{session_path}.token_marker"

        current_hash = hashlib.sha256(token.encode()).hexdigest()

        stored_hash = ""
        try:
            with open(marker_path, encoding="utf-8") as f:
                stored_hash = f.read().strip()
        except FileNotFoundError:
            pass

        if stored_hash == current_hash:
            return  # token unchanged, keep session

        k.logger.info(
            "Bot token changed (hash mismatch) - removing stale session files"
        )
        for suffix in (".session", ".session-journal"):
            fpath = f"{session_path}{suffix}"
            if os.path.exists(fpath):
                os.remove(fpath)
                k.logger.debug("Removed stale session file: %s", fpath)

        # Write the new marker right away so a subsequent failure
        # will not cause repeated deletion on the next attempt.
        try:
            with open(marker_path, "w", encoding="utf-8") as f:
                f.write(current_hash)
        except OSError as exc:
            k.logger.warning("Could not write token marker: %s", exc)

    async def setup_inline_bot(self) -> bool:
        """Compatibility wrapper for starting the shared inline runtime."""
        return await self.start_inline_bot() is not None

    async def start_inline_bot(self) -> TelegramClient | None:
        """Return the running inline client, starting it once when necessary."""
        from mcub_utils.utils.security import ensure_locked_after_write

        k = self.k
        token = config_value(k.config, bot_token_key(k))
        if not token:
            k.logger.warning("Inline bot not configured (no token)")
            return None

        async with self._inline_bot_lock:
            current = self._inline_bot_client
            if (
                current is not None
                and current.is_connected()
                and self._inline_bot_task is not None
                and not self._inline_bot_task.done()
                and self._inline_bot_token == token
            ):
                return current

            if current is not None:
                await self._stop_inline_bot_locked()

            k.logger.info("Starting inline bot...")
            session_path = self._get_session_path("inline_bot_session")
            await self._invalidate_session_on_token_change(session_path, token)
            session = (
                open_test_session(session_path) if is_test_backend(k) else session_path
            )
            bot_client = TelegramClient(
                session,
                k.API_ID,
                k.API_HASH,
                timeout=30,
                connection_retries=-1,
                auto_reconnect=True,
            )
            k.bot_client = bot_client
            self._inline_bot_client = bot_client

            try:
                k.logger.debug("Authorizing inline bot client")
                await bot_client.start(bot_token=token)
                ensure_locked_after_write(f"{session_path}.session", k.logger)

                bot_me = await bot_client.get_me()
                bot_client._startup_user = bot_me
                k.config["inline_bot_username"] = bot_me.username
                k.inline_bot_user_id = getattr(bot_me, "id", None)
                k.inline_bot_username = bot_me.username

                if not is_test_backend(k):
                    with open(k.CONFIG_FILE, "w", encoding="utf-8") as f:
                        json.dump(k.config, f, ensure_ascii=False, indent=2)
                    ensure_locked_after_write(k.CONFIG_FILE, k.logger)

                from core_inline.handlers import InlineHandlers

                handlers = InlineHandlers(k, bot_client)
                self._inline_handlers = handlers
                await handlers.register_handlers()
                self._register_inline_bot_command_dispatcher(bot_client)

                dispatcher = getattr(k, "dispatcher", None)
                if dispatcher is not None and hasattr(dispatcher, "register_guest"):
                    dispatcher.register_guest(bot_client)

                if not getattr(k, "premium_user", False):
                    bot_client.convert_emoji = True

                self._inline_bot_token = token
                self._inline_bot_task = asyncio.create_task(
                    bot_client.run_until_disconnected()
                )
                k.logger.info("Inline bot started: @%s", bot_me.username)
                return bot_client
            except asyncio.CancelledError:
                await self._stop_inline_bot_locked()
                raise
            except Exception as e:
                k.logger.error("Inline bot startup failed: %s", e, exc_info=True)
                await self._stop_inline_bot_locked()
                return None

    def _register_inline_bot_command_dispatcher(self, bot_client) -> None:
        """Register one dynamic dispatcher for commands loaded at any time."""
        if events is None:
            return

        @bot_client.on(events.NewMessage(pattern="/"))
        async def bot_command_handler(event) -> None:
            try:
                await self.k.process_bot_command(event)
            except Exception as exc:
                await self.k.handle_error(
                    exc,
                    source="bot_command_handler",
                    event=event,
                )
                strings = self.k._get_strings()
                from telethon.errors import RPCError

                safe_command = html.escape(event.text or "")
                try:
                    if isinstance(exc, RPCError):
                        await event.edit(
                            strings(
                                "call_failed",
                                cmd=safe_command,
                                rpc_msg=html.escape(str(exc)),
                            ),
                            parse_mode="html",
                        )
                    else:
                        await event.edit(
                            f"<b>{strings('error')}: {safe_command}</b>",
                            parse_mode="html",
                        )
                except Exception:
                    self.k.logger.debug(
                        "Could not send bot command error response", exc_info=True
                    )

    async def stop_inline_bot(self) -> None:
        """Stop the owned inline client and its handler resources."""
        async with self._inline_bot_lock:
            await self._stop_inline_bot_locked()

    async def _stop_inline_bot_locked(self) -> None:
        task = self._inline_bot_task
        self._inline_bot_task = None
        if task is not None:
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                self.k.logger.debug(
                    "Inline bot runtime task ended with an error", exc_info=True
                )

        handlers = self._inline_handlers
        self._inline_handlers = None
        if handlers is not None:
            try:
                await handlers.close()
            except Exception:
                self.k.logger.debug("Inline handler cleanup failed", exc_info=True)

        bot_client = self._inline_bot_client
        self._inline_bot_client = None
        if bot_client is not None:
            try:
                await bot_client.disconnect()
            except Exception:
                self.k.logger.debug("Inline bot disconnect failed", exc_info=True)
            if getattr(self.k, "bot_client", None) is bot_client:
                self.k.bot_client = None

        self._inline_bot_token = None

    async def safe_connect(self) -> bool:
        """Attempt to (re-)connect the client with exponential back-off.

        Uses kernel attributes: reconnect_attempts, max_reconnect_attempts,
        reconnect_delay, shutdown_flag. Set max_reconnect_attempts=-1 for infinite.

        Returns:
            True when connected and authorized.
        """
        k = self.k
        infinite = k.max_reconnect_attempts < 0

        while infinite or k.reconnect_attempts < k.max_reconnect_attempts:
            if k.shutdown_flag:
                k.logger.debug("safe_connect aborted: shutdown flag is set")
                return False
            try:
                if k.client.is_connected():
                    k.logger.debug("safe_connect skipped: client already connected")
                    return True
                k.logger.debug(
                    "safe_connect attempt=%d max_attempts=%s",
                    k.reconnect_attempts + 1,
                    "infinite" if infinite else k.max_reconnect_attempts,
                )
                await k.client.connect()
                authorized = await k.client.is_user_authorized()
                k.logger.debug(
                    "safe_connect post-connect connected=%s authorized=%s",
                    k.client.is_connected(),
                    authorized,
                )
                if authorized:
                    k.reconnect_attempts = 0
                    if hasattr(k, "_log") and k._log:
                        await k._log.log_network("Client reconnected successfully")
                    return True
                k.logger.debug("safe_connect connected but authorization missing")
            except Exception as e:
                k.reconnect_attempts += 1
                if hasattr(k, "_log") and k._log:
                    if k.reconnect_attempts <= 3 or k.reconnect_attempts % 10 == 0:
                        await k._log.log_network(
                            f"Connection attempt {k.reconnect_attempts} failed: {type(e).__name__}: {e}"
                        )
                    elif k.reconnect_attempts == 4:
                        await k._log.log_network(
                            "⚠️ Connection unstable - reconnection attempts will continue silently (logged every 10 attempts)"
                        )
                delay = k.reconnect_delay * min(k.reconnect_attempts, 10)
                k.logger.debug(
                    "safe_connect failed attempt=%d error=%s delay=%s",
                    k.reconnect_attempts,
                    type(e).__name__,
                    delay,
                )
                await asyncio.sleep(delay)
        k.logger.debug(
            "safe_connect exhausted attempts total_attempts=%d max_attempts=%s",
            k.reconnect_attempts,
            "infinite" if infinite else k.max_reconnect_attempts,
        )
        return False
