# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

"""Session and credential selection for Telegram's test backend."""


def config_value(config: dict, key: str) -> str:
    value = config.get(key)
    return value.strip() if isinstance(value, str) else ""


def is_test_backend(kernel) -> bool:
    return getattr(kernel, "test_backend", False) is True


def bot_token_key(kernel) -> str:
    return "test_bot_token" if is_test_backend(kernel) else "inline_bot_token"


def session_name(kernel, name: str) -> str:
    return f"test_{name}" if is_test_backend(kernel) else name


def open_test_session(path: str):
    from telethon.sessions import SQLiteSession

    session = SQLiteSession(path)
    if not session.server_address:
        session.set_dc(2, "149.154.167.40", 80)
        session.save()
    return session


def bot_api_base(kernel, token: str) -> str:
    suffix = "/test" if is_test_backend(kernel) else ""
    return f"https://api.telegram.org/bot{token}{suffix}"
