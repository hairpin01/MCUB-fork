# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

"""Setup wizard API."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
import traceback

import aiohttp_jinja2
from aiohttp import web

from . import app_keys

log = logging.getLogger("mcub.web.setup")

_SETUP_SESSION = "_mcub_setup_tmp"


def _has_valid_auth(request: web.Request) -> bool:
    auth_middleware = request.app.get(app_keys.AUTH_MIDDLEWARE)
    if auth_middleware is None or not auth_middleware.auth_enabled:
        return False

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return False

    token = auth_header[7:]
    from .auth import hash_token

    provided_hash = hash_token(token)
    return bool(auth_middleware.token_hash) and secrets.compare_digest(
        provided_hash, auth_middleware.token_hash
    )


def _ensure_setup_or_auth(request: web.Request) -> web.Response | None:
    if request.app.get(app_keys.SETUP_MODE, False):
        return None
    if _has_valid_auth(request):
        return None
    return web.json_response({"error": "Unauthorized"}, status=401)


def _redact(value: object, visible: int = 2) -> str:
    """Return a masked representation for sensitive values in logs."""
    text = str(value or "")
    if not text:
        return "<empty>"
    if len(text) <= visible * 2:
        return "*" * len(text)
    return f"{text[:visible]}***{text[-visible:]}"


def _build_setup_status(app: web.Application) -> dict:
    """Collect setup status shared by /status and /api/setup/state."""
    import json
    import os

    state = app.get(app_keys.SETUP_STATE) or {}

    config_path = "config.json"

    api_id = None
    api_hash = None
    needs_reauth = False

    if os.path.exists(config_path):
        try:
            with open(config_path) as f:
                cfg = json.load(f)
            api_id = cfg.get("api_id")
            api_hash = cfg.get("api_hash")
            if api_id and api_hash and cfg.get("phone"):
                from mcub_utils.utils.security import session_exists

                if not session_exists(api_id, api_hash):
                    needs_reauth = True
        except (OSError, json.JSONDecodeError):
            pass
    else:
        needs_reauth = os.path.exists(config_path) and not os.path.exists(
            "user_session.session"
        )

    return {
        "has_session": "client" in state,
        "awaiting_code": state.get("awaiting_code", False),
        "awaiting_2fa": state.get("awaiting_2fa", False),
        "done": state.get("done", False),
        "needs_reauth": needs_reauth,
    }


def setup_routes(app: web.Application) -> None:
    app.router.add_get("/", index)
    app.router.add_get("/status", status)
    app.router.add_post("/api/setup/send_code", api_send_code)
    app.router.add_post("/api/setup/verify_code", api_verify_code)
    app.router.add_post("/api/setup/qr_login", api_qr_login)
    app.router.add_post("/api/setup/qr_poll", api_qr_poll)
    app.router.add_get("/api/setup/state", api_setup_state)
    app.router.add_get("/setup/reset", setup_reset)
    # Bot management
    app.router.add_get("/bot", bot_page)
    app.router.add_post("/api/bot/verify_token", api_bot_verify_token)
    app.router.add_post("/api/bot/save_token", api_bot_save_token)
    app.router.add_post("/api/bot/start", api_bot_start)
    app.router.add_get("/api/bot/status", api_bot_status)
    app.router.add_post("/api/setup/complete", api_setup_complete)
    app.router.add_post("/api/bot/auto_create", api_bot_auto_create)
    app.router.add_get("/api/setup/prefill", api_setup_prefill)
    # Auth management
    app.router.add_get("/api/auth/status", api_auth_status)
    app.router.add_post("/api/auth/generate_token", api_auth_generate_token)
    # Static files
    app.router.add_static("/static", path="core/web/static", name="static")
    # serve logo from core/web/img/
    import os

    if os.path.isdir("core/web/img"):
        app.router.add_static("/static/img", path="core/web/img", name="img")


async def index(request: web.Request) -> web.Response:
    """Show setup wizard, or re-auth if config exists but session is missing,
    or redirect to dashboard if MCUB is already configured."""
    import json
    import os

    config_path = "config.json"

    has_config = os.path.exists(config_path)

    config_valid = False
    api_id = None
    api_hash = None
    if has_config:
        try:
            with open(config_path) as f:
                cfg = json.load(f)
            api_id = cfg.get("api_id")
            api_hash = cfg.get("api_hash")
            if api_id and api_hash and cfg.get("phone"):
                config_valid = True
        except (OSError, json.JSONDecodeError):
            pass

    from mcub_utils.utils.security import session_exists

    has_session = False
    if api_id and api_hash:
        has_session = session_exists(api_id, api_hash)
    else:
        has_session = os.path.exists("user_session.session")

    if has_config and config_valid and has_session:
        return aiohttp_jinja2.render_template(
            "setup.html", request, {"already_configured": True}
        )

    if has_config and config_valid and not has_session:
        return aiohttp_jinja2.render_template(
            "setup.html", request, {"reauth": True, "show_reauth": True}
        )

    return aiohttp_jinja2.render_template("setup.html", request, {})


async def status(request: web.Request) -> web.Response:
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard
    return web.json_response(_build_setup_status(request.app))


async def api_setup_state(request: web.Request) -> web.Response:
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    return web.json_response(_build_setup_status(request.app))


async def api_send_code(request: web.Request) -> web.Response:
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    log.info("[setup] /api/setup/send_code called")

    try:
        data = await request.json()
    except Exception as exc:
        log.warning("[setup] bad JSON in send_code: %s", exc)
        return _err("Invalid JSON body")

    api_id_raw = str(data.get("api_id", "")).strip()
    api_hash = str(data.get("api_hash", "")).strip()
    phone = str(data.get("phone", "")).strip()

    log.info(
        "[setup] send_code request api_id=%s phone=%s",
        _redact(api_id_raw),
        _redact(phone),
    )

    if not api_id_raw.isdigit():
        return _err("API ID must be a number")
    if not api_hash:
        return _err("API Hash is required")
    if not phone.startswith("+"):
        return _err("Phone must start with + (e.g. +1234567890)")

    api_id = int(api_id_raw)

    state: dict = request.app.setdefault(app_keys.SETUP_STATE, {})
    await _cleanup_state_client(state)
    _remove_session_files(_SETUP_SESSION, api_id, api_hash)

    try:
        from telethon import TelegramClient
        from telethon.errors import FloodWaitError
    except ImportError:
        return _err("telethon is not installed - run: pip install telethon")

    log.debug("[setup] Creating TelegramClient for send_code")

    from mcub_utils.utils.security import get_session_path

    session_path = get_session_path(_SETUP_SESSION, api_id, api_hash)

    client = TelegramClient(
        session_path,
        api_id,
        api_hash,
        connection_retries=5,
        retry_delay=2,
        timeout=30,
    )
    client.set_protection_mode("off")
    try:
        log.debug("[setup] Connecting to Telegram in send_code")
        await client.connect()
        log.debug("[setup] Connected=%s; requesting code", client.is_connected())
        result = await client.send_code_request(phone)
        log.info("[setup] Code sent successfully")

    except FloodWaitError as exc:
        return _err(f"Too many attempts. Wait {exc.seconds} seconds.")

    except Exception as exc:
        tb = traceback.format_exc()
        log.error("[setup] SEND CODE FAILED:\n%s", tb)
        await _disconnect(client)
        return _err(_friendly_error(exc))

    state.clear()
    state.update(
        {
            "client": client,
            "api_id": api_id,
            "api_hash": api_hash,
            "phone": phone,
            "phone_code_hash": result.phone_code_hash,
            "awaiting_code": True,
            "awaiting_2fa": False,
            "done": False,
        }
    )

    return web.json_response({"success": True, "message": "Code sent to Telegram"})


async def api_qr_login(request: web.Request) -> web.Response:
    """Initiate QR login procedure."""
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    log.info("[setup] /api/setup/qr_login called")

    try:
        data = await request.json()
    except Exception as exc:
        log.warning("[setup] bad JSON in qr_login: %s", exc)
        return _err("Invalid JSON body")

    api_id_raw = str(data.get("api_id", "")).strip()
    api_hash = str(data.get("api_hash", "")).strip()

    log.info("[setup] QR login request api_id=%s", _redact(api_id_raw))

    if not api_id_raw.isdigit():
        return _err("API ID must be a number")
    if not api_hash:
        return _err("API Hash is required")

    api_id = int(api_id_raw)

    state: dict = request.app.setdefault(app_keys.SETUP_STATE, {})
    await _cleanup_state_client(state)
    _remove_session_files(_SETUP_SESSION, api_id, api_hash)

    try:
        from telethon import TelegramClient, functions
    except ImportError:
        return _err("telethon is not installed - run: pip install telethon")

    log.debug("[setup] Creating TelegramClient for QR login")

    from mcub_utils.utils.security import get_session_path

    session_path = get_session_path(_SETUP_SESSION, api_id, api_hash)

    client = TelegramClient(
        session_path,
        api_id,
        api_hash,
        connection_retries=5,
        retry_delay=2,
        timeout=30,
    )
    client.set_protection_mode("off")
    try:
        log.debug("[setup] Connecting to Telegram for QR")
        await client.connect()

        # Request login token
        result = await client(
            functions.auth.ExportLoginTokenRequest(
                api_id=int(api_id), api_hash=api_hash, except_ids=[]
            )
        )

        log.debug("[setup] QR token result type: %s", type(result).__name__)

        # Generate QR URL from token
        import base64

        qr_url = "tg://login?token=" + base64.urlsafe_b64encode(result.token).decode(
            "utf-8"
        ).rstrip("=")
        log.debug("[setup] QR URL generated")

    except Exception as exc:
        tb = traceback.format_exc()
        log.error("[setup] QR LOGIN FAILED:\n%s", tb)
        await _disconnect(client)
        return _err(_friendly_error(exc))

    state.clear()
    state.update(
        {
            "client": client,
            "api_id": api_id,
            "api_hash": api_hash,
            "qr_token": result.token,
            "qr_url": qr_url,
            "awaiting_qr": True,
            "awaiting_code": False,
            "awaiting_2fa": False,
            "done": False,
        }
    )

    return web.json_response(
        {
            "success": True,
            "qr_url": qr_url,
            "message": "Scan QR code with your Telegram app",
        }
    )


async def api_qr_poll(request: web.Request) -> web.Response:
    """Poll for QR login completion - manually check token status."""
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    log.debug("[setup] /api/setup/qr_poll called")

    state: dict = request.app.get(app_keys.SETUP_STATE) or {}
    client = state.get("client")
    qr_token = state.get("qr_token")

    if client is None or qr_token is None:
        return _err("No active QR login session")

    try:
        from telethon import functions, types
        from telethon.errors import SessionPasswordNeededError

        if not client.is_connected():
            log.debug("[setup] Reconnecting client for QR poll")
            await client.connect()

        # Manually check token status by calling ExportLoginTokenRequest again
        # If QR was scanned, this will return LoginTokenSuccess
        log.debug("[setup] Checking token status")

        try:
            result = await client(
                functions.auth.ExportLoginTokenRequest(
                    api_id=state["api_id"], api_hash=state["api_hash"], except_ids=[]
                )
            )
            log.debug("[setup] Token check result: %s", type(result).__name__)
        except SessionPasswordNeededError:
            log.info("[setup] 2FA required for QR login")
            state["awaiting_2fa"] = True
            state["awaiting_qr"] = True
            return web.json_response({"requires_2fa": True})
        except Exception as token_err:
            err_str = str(token_err).lower()
            if "password" in err_str or "2fa" in err_str or "two-steps" in err_str:
                log.info("[setup] 2FA required for QR login")
                state["awaiting_2fa"] = True
                state["awaiting_qr"] = True
                return web.json_response({"requires_2fa": True})
            if "expired" in err_str or "invalid" in err_str:
                log.info("[setup] QR token expired, generating new token")
                result = await client(
                    functions.auth.ExportLoginTokenRequest(
                        api_id=state["api_id"],
                        api_hash=state["api_hash"],
                        except_ids=[],
                    )
                )
                import base64

                qr_url = "tg://login?token=" + base64.urlsafe_b64encode(
                    result.token
                ).decode("utf-8").rstrip("=")
                state["qr_token"] = result.token
                state["qr_url"] = qr_url
                return web.json_response(
                    {
                        "success": True,
                        "qr_url": qr_url,
                        "qr_expired": True,
                        "message": "QR code expired, showing new one",
                    }
                )
            raise

        # Check result type
        if isinstance(result, types.auth.LoginTokenSuccess):
            log.info("[setup] QR login success")
            user = result.authorization.user
            phone = (
                getattr(user, "phone", None)
                or getattr(user, "username", None)
                or "+unknown"
            )
            state["phone"] = phone
            state["awaiting_qr"] = False
            return await _finish_setup(request, state, start_kernel=False)

        elif isinstance(result, types.auth.LoginTokenMigrateTo):
            log.info("[setup] Token migrated to DC %s", result.dc_id)
            await client._switch_dc(result.dc_id)
            try:
                result = await client(
                    functions.auth.ImportLoginTokenRequest(result.token)
                )
            except SessionPasswordNeededError:
                log.info("[setup] 2FA required after QR token import")
                state["awaiting_2fa"] = True
                state["awaiting_qr"] = True
                return web.json_response({"requires_2fa": True})
            if isinstance(result, types.auth.LoginTokenSuccess):
                user = result.authorization.user
                phone = (
                    getattr(user, "phone", None)
                    or getattr(user, "username", None)
                    or "+unknown"
                )
                state["phone"] = phone
                state["awaiting_qr"] = False
                return await _finish_setup(request, state, start_kernel=False)

        # Still waiting for scan
        log.debug("[setup] Still waiting for QR scan")
        return web.json_response(
            {"success": True, "waiting": True, "message": "Waiting for QR scan…"}
        )

    except Exception as exc:
        tb = traceback.format_exc()
        log.error("[setup] QR POLL ERROR:\n%s", tb)
        return _err(_friendly_error(exc))


async def api_verify_code(request: web.Request) -> web.Response:
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    log.info("[setup] /api/setup/verify_code called")

    state: dict = request.app.get(app_keys.SETUP_STATE) or {}
    client = state.get("client")
    if client is None:
        return _err("No active session - please go back to step 1")

    try:
        data = await request.json()
    except Exception:
        return _err("Invalid JSON body")

    code = str(data.get("code", "")).strip()
    password = str(data.get("password", "")).strip()
    log.info(
        "[setup] verify_code has_code=%s has_password=%s", bool(code), bool(password)
    )

    from telethon.errors import (
        FloodWaitError,
        PasswordHashInvalidError,
        PhoneCodeExpiredError,
        PhoneCodeInvalidError,
        SessionPasswordNeededError,
    )

    if state.get("awaiting_2fa") and not code:
        if not password:
            return _err("Password is required")
        log.debug("[setup] Signing in with 2FA password")
        try:
            await client.sign_in(password=password)
        except PasswordHashInvalidError:
            return _err("Incorrect 2FA password")
        except Exception as exc:
            return _err(_friendly_error(exc))

        # Get user info after successful 2FA login
        if state.get("awaiting_qr"):
            me = await client.get_me()
            state["phone"] = (
                getattr(me, "phone", None)
                or getattr(me, "username", None)
                or "+unknown"
            )

        # Don't start kernel yet - wait for bot step
        return await _finish_setup(request, state, start_kernel=False)

    # QR login doesn't need code - just continue
    if state.get("awaiting_qr"):
        return _err("Use QR code to login")

    if not code:
        return _err("Code is required")

    if "phone_code_hash" not in state:
        return _err("No pending code request - go back and request a new one")

    phone = state["phone"]
    phone_code_hash = state["phone_code_hash"]
    log.info("[setup] sign_in phone=%s", _redact(phone))

    try:
        await client.sign_in(phone, code, phone_code_hash=phone_code_hash)

    except SessionPasswordNeededError:
        log.info("[setup] 2FA required by account")
        if password:
            try:
                await client.sign_in(password=password)
            except PasswordHashInvalidError:
                return _err("Incorrect 2FA password")
            except Exception as exc:
                return _err(_friendly_error(exc))
        else:
            state["awaiting_2fa"] = True
            return web.json_response({"requires_2fa": True})

    except PhoneCodeInvalidError:
        return _err("Invalid code - please check and try again")

    except PhoneCodeExpiredError:
        return _err("Code expired - go back and request a new one")

    except FloodWaitError as exc:
        return _err(f"Too many attempts - wait {exc.seconds}s", status=429)

    except Exception as exc:
        tb = traceback.format_exc()
        log.error("[setup] sign_in error:\n%s", tb)
        return _err(_friendly_error(exc))

    # Don't start kernel yet - wait for bot step
    return await _finish_setup(request, state, start_kernel=False)


async def _finish_setup(
    request: web.Request, state: dict, start_kernel: bool = True
) -> web.Response:
    log.info("[setup] Auth OK; writing config.json")

    config = {
        "api_id": state["api_id"],
        "api_hash": state["api_hash"],
        "phone": state["phone"],
        "command_prefix": ".",
        "aliases": {},
        "2fa_enabled": state.get("awaiting_2fa", False),
        "healthcheck_interval": 30,
        "developer_chat_id": None,
        "language": "ru",
        "proxy": None,
        "inline_bot_token": None,
        "inline_bot_username": None,
        "db_version": 2,
    }

    with open("config.json", "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    log.info("[setup] config.json written")

    # Only disconnect client when kernel is starting (setup fully complete)
    if start_kernel:
        await _disconnect(state.get("client"))
        _rename_session(_SETUP_SESSION, "user_session")

    state["done"] = True
    state["awaiting_code"] = False
    state["awaiting_2fa"] = False

    # Only start kernel if explicitly requested
    if start_kernel:
        ev: asyncio.Event | None = request.app.get(app_keys.SETUP_EVENT)
        if ev is not None:
            ev.set()
            log.debug("[setup] setup_event fired")

    return web.json_response(
        {
            "success": True,
            "message": "Setup complete! Kernel is starting…",
            "start_kernel": start_kernel,
        }
    )


def _err(msg: str, status: int = 400) -> web.Response:
    log.warning("[setup] error: %s", msg)
    return web.json_response({"error": msg}, status=status)


async def setup_reset(request: web.Request) -> web.Response:
    """Reset the setup and clear config.json and session files."""
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    log.info("[setup] /setup/reset called")

    config_path = "config.json"
    session_files = [
        "user_session.session",
        "user_session.session-journal",
        "_mcub_setup_tmp.session",
        "_mcub_setup_tmp.session-journal",
    ]

    removed = []
    errors = []

    if os.path.exists(config_path):
        try:
            import json

            with open(config_path) as f:
                cfg = json.load(f)
            api_id = cfg.get("api_id")
            api_hash = cfg.get("api_hash")
            if api_id and api_hash:
                from mcub_utils.utils.security import get_sessions_dir

                sessions_dir = get_sessions_dir(api_id, api_hash)
                for sf in session_files:
                    sf_path = os.path.join(sessions_dir, sf)
                    if os.path.exists(sf_path):
                        try:
                            os.remove(sf_path)
                            removed.append(sf_path)
                        except Exception as e:
                            errors.append(f"Failed to remove {sf_path}: {e}")
        except Exception as e:
            errors.append(f"Failed to read config: {e}")

    for sf in session_files:
        if os.path.exists(sf):
            try:
                os.remove(sf)
                removed.append(sf)
            except Exception as e:
                errors.append(f"Failed to remove {sf}: {e}")

    state: dict = request.app.get(app_keys.SETUP_STATE) or {}
    await _cleanup_state_client(state)
    request.app[app_keys.SETUP_STATE] = {}

    log.info("[setup] Reset complete. Removed: %s", removed)
    if errors:
        log.warning("[setup] Reset errors: %s", errors)

    raise web.HTTPFound(location="/")


def _friendly_error(exc: Exception) -> str:
    s = str(exc)
    low = s.lower()
    if "api_id" in low or "api_hash" in low:
        return "Invalid API ID or API Hash"
    if "phone" in low and "invalid" in low:
        return "Invalid phone number"
    if "connection" in low or "connect" in low:
        return f"Connection failed - check your internet. {s}"
    return s or repr(exc)


async def _cleanup_state_client(state: dict) -> None:
    await _disconnect(state.pop("client", None))


async def _disconnect(client) -> None:
    if client is None:
        return
    try:
        if client.is_connected():
            await client.disconnect()
    except Exception:
        pass


def _remove_session_files(
    name: str, api_id: int | None = None, api_hash: str | None = None
) -> None:
    paths = []
    for ext in (".session", ".session-journal"):
        paths.append(name + ext)
        if api_id and api_hash:
            try:
                from mcub_utils.utils.security import get_sessions_dir

                sessions_dir = get_sessions_dir(api_id, api_hash)
                paths.append(os.path.join(sessions_dir, name + ext))
            except Exception as e:
                log.warning("[setup] cannot resolve secure session dir: %s", e)

    for p in dict.fromkeys(paths):
        if os.path.exists(p):
            try:
                os.remove(p)
                log.debug("[setup] removed %s", p)
            except Exception as e:
                log.warning("[setup] cannot remove %s: %s", p, e)


def _rename_session(src: str, dst: str) -> None:
    import json

    config_path = "config.json"

    api_id = None
    api_hash = None
    if os.path.exists(config_path):
        try:
            with open(config_path) as f:
                cfg = json.load(f)
            api_id = cfg.get("api_id")
            api_hash = cfg.get("api_hash")
        except Exception:
            pass

    from mcub_utils.utils.security import get_sessions_dir

    for ext in (".session", ".session-journal"):
        if api_id and api_hash:
            sessions_dir = get_sessions_dir(api_id, api_hash)
            s = os.path.join(sessions_dir, src + ext)
            d = os.path.join(sessions_dir, dst + ext)
        else:
            s, d = src + ext, dst + ext

        if os.path.exists(s):
            if os.path.exists(d):
                os.remove(d)
            os.rename(s, d)
            log.info("[setup] renamed %s -> %s", s, d)


async def bot_page(request: web.Request) -> web.Response:
    kernel = request.app.get(app_keys.KERNEL)
    if kernel is None:
        return aiohttp_jinja2.render_template("setup.html", request, {})
    return aiohttp_jinja2.render_template("setup.html", request, {"bot_page": True})


async def api_bot_status(request: web.Request) -> web.Response:
    kernel = request.app.get(app_keys.KERNEL)
    if kernel is None:
        return web.json_response({"error": "Kernel not ready"}, status=503)

    bot_token = kernel.config.get("inline_bot_token")
    bot_username = kernel.config.get("inline_bot_username")
    bot_running = False

    if hasattr(kernel, "bot_client") and kernel.bot_client:
        try:
            bot_running = kernel.bot_client.is_connected()
        except Exception:
            pass

    return web.json_response(
        {
            "has_token": bool(bot_token),
            "username": bot_username,
            "running": bot_running,
        }
    )


async def api_bot_verify_token(request: web.Request) -> web.Response:
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    token = data.get("token", "").strip()
    if not token:
        return web.json_response({"error": "Token is required"}, status=400)

    try:
        import aiohttp
    except ImportError:
        return web.json_response({"error": "aiohttp not installed"}, status=500)

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"https://api.telegram.org/bot{token}/getMe"
            ) as resp:
                result = await resp.json()
                if result.get("ok"):
                    bot_info = result["result"]
                    return web.json_response(
                        {
                            "valid": True,
                            "username": bot_info.get("username"),
                            "name": bot_info.get("first_name"),
                        }
                    )
                else:
                    return web.json_response(
                        {
                            "valid": False,
                            "error": result.get("description", "Invalid token"),
                        }
                    )
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_bot_save_token(request: web.Request) -> web.Response:
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    token = data.get("token", "").strip()
    if not token:
        return web.json_response({"error": "Token is required"}, status=400)

    kernel = request.app.get(app_keys.KERNEL)

    if kernel is None:
        # Setup wizard mode - persist directly to config.json
        config_path = "config.json"
        if os.path.exists(config_path):
            with open(config_path, encoding="utf-8") as f:
                config = json.load(f)
        else:
            config = {}
        config["inline_bot_token"] = token
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
    else:
        # Kernel already running - update in-memory config and persist
        kernel.config["inline_bot_token"] = token
        if hasattr(kernel, "_cfg") and hasattr(kernel._cfg, "_write_config_atomic"):
            kernel._cfg._write_config_atomic(kernel.CONFIG_FILE, kernel.config)
        else:
            with open(kernel.CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(kernel.config, f, ensure_ascii=False, indent=2)

    return web.json_response({"success": True, "message": "Token saved to config."})


async def api_bot_auto_create(request: web.Request) -> web.Response:
    """Create bot automatically via BotFather."""
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    state: dict = request.app.get(app_keys.SETUP_STATE) or {}
    client = state.get("client")
    kernel = request.app.get(app_keys.KERNEL)

    if client is None:
        if kernel is None:
            return web.json_response({"error": "No client available"}, status=400)
        client = kernel.client

    try:
        from core_inline.bot import InlineBot

        inline_bot = InlineBot(kernel=kernel)
        result = await inline_bot.create_bot_auto_web(client)

        if "error" in result:
            return web.json_response(
                result, status=400 if result.get("manual") else 500
            )

        config_path = "config.json"
        if os.path.exists(config_path):
            with open(config_path, encoding="utf-8") as f:
                config = json.load(f)
        else:
            config = {}

        config["inline_bot_token"] = result["token"]
        config["inline_bot_username"] = result["username"]

        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)

        return web.json_response(
            {
                "success": True,
                "token": result["token"],
                "username": result["username"],
                "message": f"Bot @{result['username']} created! Token saved.",
            }
        )

    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_setup_complete(request: web.Request) -> web.Response:
    """Fire setup_event to start the kernel after bot step."""
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    state: dict = request.app.get(app_keys.SETUP_STATE) or {}
    await _disconnect(state.get("client"))
    _rename_session(_SETUP_SESSION, "user_session")

    ev: asyncio.Event | None = request.app.get(app_keys.SETUP_EVENT)
    if ev is not None:
        ev.set()
        log.debug("setup_event fired (from bot step)")
        return web.json_response({"success": True, "message": "Kernel starting..."})
    return web.json_response({"error": "No setup event pending"}, status=400)


async def api_bot_start(request: web.Request) -> web.Response:
    kernel = request.app.get(app_keys.KERNEL)
    if kernel is None:
        return web.json_response({"error": "Kernel not ready"}, status=503)

    from core.lib.base.telegram_backend import bot_token_key, config_value

    token = config_value(kernel.config, bot_token_key(kernel))
    if not token:
        return web.json_response({"error": "No bot token configured"}, status=400)

    try:
        bot_client = await kernel.start_inline_bot()
        if bot_client is None:
            return web.json_response(
                {"error": "Inline bot failed to start"}, status=503
            )
        return web.json_response({"success": True, "message": "Bot started"})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_setup_prefill(request: web.Request) -> web.Response:
    """Return saved api_id, api_hash, phone for reauth pre-fill."""
    guard = _ensure_setup_or_auth(request)
    if guard is not None:
        return guard

    config_path = "config.json"
    if not os.path.exists(config_path):
        return web.json_response({"ok": False})
    try:
        with open(config_path) as f:
            cfg = json.load(f)
        return web.json_response(
            {
                "ok": True,
                "api_id": cfg.get("api_id", ""),
                "api_hash": "",
                "phone": _redact(cfg.get("phone", ""), visible=2),
            }
        )
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})


def _is_configured(kernel) -> bool:
    if kernel is None:
        return os.path.exists("config.json")
    return bool(getattr(kernel, "config", {}).get("api_id"))


def _fmt_uptime(start_ts) -> str:
    if not start_ts:
        return "N/A"
    h, rem = divmod(int(time.time() - start_ts), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02}"


async def api_auth_status(request: web.Request) -> web.Response:
    """Check if authentication is enabled."""
    auth_middleware = request.app.get(app_keys.AUTH_MIDDLEWARE)
    if auth_middleware is None:
        return web.json_response({"enabled": False, "message": "Auth not configured"})
    return web.json_response({"enabled": auth_middleware.auth_enabled})


async def api_auth_generate_token(request: web.Request) -> web.Response:
    """Generate a new auth token (requires existing auth or setup mode)."""
    auth_middleware = request.app.get(app_keys.AUTH_MIDDLEWARE)

    is_setup = not _is_configured(request.app.get(app_keys.KERNEL))
    has_valid_auth = False

    if auth_middleware:
        has_valid_auth = _has_valid_auth(request)

    if not is_setup and not has_valid_auth:
        return web.json_response({"error": "Unauthorized"}, status=401)

    new_token = secrets.token_urlsafe(32)

    config_path = "config.json"
    config = {}
    if os.path.exists(config_path):
        with open(config_path) as f:
            config = json.load(f)

    from .auth import hash_token

    config.pop("web_panel_token", None)
    config["web_panel_token_hash"] = hash_token(new_token)

    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)

    if auth_middleware:
        auth_middleware.token_hash = hash_token(new_token)
        auth_middleware.auth_enabled = True

    return web.json_response(
        {
            "success": True,
            "token_preview": _redact(new_token, visible=4),
            "message": "New token generated and saved to config.json",
        }
    )
