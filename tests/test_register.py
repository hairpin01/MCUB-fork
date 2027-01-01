# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

"""
Tests for Register class
"""

import asyncio
import sys
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


class TestRegisterClass:
    """Test Register functionality"""

    def test_register_initialization(self):
        """Test Register initialization"""
        kernel = MagicMock()
        from core.lib.loader.register import Register

        register = Register(kernel)
        assert register is not None
        assert register.kernel is kernel


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("admin_id", "override", "expected"),
    [(10, None, "!"), (None, None, "!"), (10, "@", "@")],
)
async def test_invoke_resolves_outgoing_account_prefix(admin_id, override, expected):
    from core.lib.kernel_lifecycle import KernelLifecycleMixin
    from core.lib.loader.register import Register

    sent = SimpleNamespace(sender_id=10)
    client = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(id=10)),
        send_message=AsyncMock(return_value=sent),
    )
    kernel = SimpleNamespace(
        ADMIN_ID=admin_id,
        client=client,
        custom_prefix="M",
        owner_prefixes={"10": "!", "42": "??"},
        process_command=AsyncMock(),
    )
    kernel.get_prefix_for_sender = partial(
        KernelLifecycleMixin.get_prefix_for_sender, kernel
    )
    original_event = SimpleNamespace(sender_id=42)

    assert (
        await Register(kernel).invoke(
            "ping",
            args="arg",
            chat_id=123,
            prefix=override,
            original_event=original_event,
        )
        is sent
    )

    client.send_message.assert_awaited_once_with(
        123, f"{expected}ping arg", reply_to=None, parse_mode=None
    )
    kernel.process_command.assert_awaited_once()
    assert kernel.process_command.call_args.args[0].sender_id == 10
    assert client.get_me.await_count == (1 if admin_id is None else 0)


class TestCommandDocs:
    """Test command documentation registration."""

    def _kernel(self):
        kernel = MagicMock()
        kernel.custom_prefix = "."
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.command_docs = {}
        kernel.bot_command_handlers = {}
        kernel.bot_command_owners = {}
        kernel.bot_command_docs = {}
        kernel.aliases = {}
        kernel.system_modules = {}
        kernel.current_loading_module = "test_module"
        return kernel

    def test_command_accepts_arbitrary_doc_locale_kwargs(self):
        from core.lib.loader.register import Register

        kernel = self._kernel()
        register = Register(kernel)

        @register.command(
            "install",
            doc={"en": "old install", "ru": "cтapoe oпиcaниe"},
            doc_linux="man mcub-install",
            doc_rofl="paткo ycтaнoвкa",
        )
        async def install(event):
            pass

        assert kernel.command_docs["install"] == {
            "en": "old install",
            "ru": "cтapoe oпиcaниe",
            "linux": "man mcub-install",
            "rofl": "paткo ycтaнoвкa",
        }

    def test_bot_command_accepts_arbitrary_doc_locale_kwargs(self):
        from core.lib.loader.register import Register

        kernel = self._kernel()
        register = Register(kernel)

        @register.bot_command(
            "start",
            doc_en="start bot",
            doc_ru="cтapт бoтa",
            doc_linux="systemctl start mcub-bot",
        )
        async def start(event):
            pass

        assert kernel.bot_command_docs["start"] == {
            "en": "start bot",
            "ru": "cтapт бoтa",
            "linux": "systemctl start mcub-bot",
        }


class TestCommandPrefixHandling:
    """Test command prefix handling - Bug fix for lstrip regex issue"""

    def test_strips_prefix_correctly(self):
        """Test that prefix is stripped correctly, not via lstrip"""
        kernel = MagicMock()
        kernel.custom_prefix = "."
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.current_loading_module = "test_module"

        from core.lib.loader.register import Register

        register = Register(kernel)

        @register.command("test")
        async def test_handler(event):
            pass

        assert "test" in kernel.command_handlers

    def test_strips_prefix_with_anchor(self):
        """Test stripping prefix with ^ anchor"""
        kernel = MagicMock()
        kernel.custom_prefix = "."
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.current_loading_module = "test_module"

        from core.lib.loader.register import Register

        register = Register(kernel)

        @register.command("^.test")
        async def test_handler(event):
            pass

        assert "test" in kernel.command_handlers

    def test_strips_escaped_prefix(self):
        """Test stripping escaped prefix"""
        kernel = MagicMock()
        kernel.custom_prefix = "."
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.current_loading_module = "test_module"

        from core.lib.loader.register import Register

        register = Register(kernel)

        @register.command("\\.test")
        async def test_handler(event):
            pass

        assert "test" in kernel.command_handlers

    def test_dollar_sign_removed(self):
        """Test that $ is removed from pattern"""
        kernel = MagicMock()
        kernel.custom_prefix = "."
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.current_loading_module = "test_module"

        from core.lib.loader.register import Register

        register = Register(kernel)

        @register.command("test$")
        async def test_handler(event):
            pass

        assert "test" in kernel.command_handlers

    def test_special_prefix_characters(self):
        """Test handling of special regex characters in prefix"""
        kernel = MagicMock()
        kernel.custom_prefix = "?"
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.current_loading_module = "test_module"

        from core.lib.loader.register import Register

        register = Register(kernel)

        @register.command("test")
        async def test_handler(event):
            pass

        assert "test" in kernel.command_handlers


class TestGetOrCreateRegister:
    """Test _get_or_create_register method"""

    def test_creates_register_object(self):
        """Test that register object is created if not exists"""
        from core.lib.loader.register import Register

        module = MagicMock()
        del module.register

        Register._get_or_create_register(module)

        assert hasattr(module, "register")

    def test_returns_existing_register(self):
        """Test that existing register is returned"""
        from core.lib.loader.register import Register

        existing = MagicMock()
        module = MagicMock()
        module.register = existing

        reg = Register._get_or_create_register(module)

        assert reg is existing


class TestEnsureList:
    """Test _ensure_list method"""

    def test_creates_list_if_not_exists(self):
        """Test that list is created if attribute doesn't exist"""
        from core.lib.loader.register import Register

        reg = MagicMock()
        del reg.test_list

        result = Register._ensure_list(reg, "test_list")

        assert isinstance(result, list)

    def test_returns_existing_list(self):
        """Test that existing list is returned"""
        from core.lib.loader.register import Register

        existing = ["item1", "item2"]
        reg = MagicMock()
        reg.test_list = existing

        result = Register._ensure_list(reg, "test_list")

        assert result is existing


class TestInfiniteLoop:
    """Test InfiniteLoop class"""

    @pytest.mark.asyncio
    async def test_loop_starts_and_stops(self):
        """Test loop can be started and stopped"""
        from core.lib.loader.register import InfiniteLoop

        async def dummy_func(kernel):
            await asyncio.sleep(0.01)

        loop = InfiniteLoop(dummy_func, interval=1, autostart=False, wait_before=False)
        loop._kernel = MagicMock()

        loop.start()
        await asyncio.sleep(0.05)

        assert loop.status is True

        loop.stop()
        assert loop.status is False

    @pytest.mark.asyncio
    async def test_loop_not_started_twice(self):
        """Test that loop doesn't start if already running"""
        from core.lib.loader.register import InfiniteLoop

        async def dummy_func(kernel):
            await asyncio.sleep(10)

        loop = InfiniteLoop(dummy_func, interval=1, autostart=False, wait_before=False)
        loop._kernel = MagicMock()

        loop.start()
        first_task = loop._task

        loop.start()
        second_task = loop._task

        assert first_task is second_task

        loop.stop()

    def test_loop_repr(self):
        """Test loop string representation"""
        from core.lib.loader.register import InfiniteLoop

        async def my_func(kernel):
            pass

        loop = InfiniteLoop(my_func, interval=60, autostart=True, wait_before=False)

        repr_str = repr(loop)

        assert "my_func" in repr_str
        assert "60" in repr_str

    @pytest.mark.asyncio
    async def test_loop_tracks_runtime_metadata_and_restart(self):
        """Test loop metadata helpers exposed on InfiniteLoop."""
        from core.lib.loader.register import InfiniteLoop

        async def failing_func(kernel):
            raise RuntimeError("boom")

        loop = InfiniteLoop(
            failing_func, interval=0.01, autostart=False, wait_before=False
        )
        loop._kernel = MagicMock()

        loop.start()
        await asyncio.sleep(0.03)

        assert loop.is_running is True
        assert loop.last_run is not None
        assert isinstance(loop.last_error, RuntimeError)
        assert loop.fail_count >= 1

        loop.stop()
        loop.restart()
        await asyncio.sleep(0.02)
        assert loop.is_running is True

        loop.stop()


class TestWatcherFilters:
    """Test _watcher_passes_filters function"""

    def test_out_filter_true(self):
        """Test outgoing message filter with out=True"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = True
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = ""
        event.message = msg

        assert _watcher_passes_filters(event, {"out": True}) is True

    def test_out_filter_true_rejects_incoming(self):
        """Test that out=True rejects incoming messages"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = False
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = ""
        event.message = msg

        assert _watcher_passes_filters(event, {"out": True}) is False

    def test_incoming_filter_true(self):
        """Test incoming message filter with incoming=True"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = False
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = ""
        event.message = msg

        assert _watcher_passes_filters(event, {"incoming": True}) is True

    def test_incoming_filter_true_rejects_outgoing(self):
        """Test that incoming=True rejects outgoing messages"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = True
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = ""
        event.message = msg

        assert _watcher_passes_filters(event, {"incoming": True}) is False

    def test_regex_filter(self):
        """Test regex text filter"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = False
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = "Hello world"
        event.message = msg

        assert _watcher_passes_filters(event, {"regex": r"Hello"}) is True
        assert _watcher_passes_filters(event, {"regex": r"goodbye"}) is False

    def test_startswith_filter(self):
        """Test startswith text filter"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = False
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = "Hello world"
        event.message = msg

        assert _watcher_passes_filters(event, {"startswith": "Hello"}) is True
        assert _watcher_passes_filters(event, {"startswith": "world"}) is False

    def test_endswith_filter(self):
        """Test endswith text filter"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = False
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = "Hello world"
        event.message = msg

        assert _watcher_passes_filters(event, {"endswith": "world"}) is True
        assert _watcher_passes_filters(event, {"endswith": "Hello"}) is False

    def test_contains_filter(self):
        """Test contains text filter"""
        from core.lib.loader.register import _watcher_passes_filters

        event = MagicMock()
        msg = MagicMock()
        msg.out = False
        msg.media = None
        msg.fwd_from = None
        msg.reply_to = None
        msg.text = "Hello world"
        event.message = msg

        assert _watcher_passes_filters(event, {"contains": "lo"}) is True
        assert _watcher_passes_filters(event, {"contains": "xyz"}) is False


class TestUnregisterCommand:
    """Test unregister_command method"""

    def test_unregister_existing_command(self):
        """Test unregistering existing command"""
        kernel = MagicMock()
        kernel.command_handlers = {"test": MagicMock()}
        kernel.command_owners = {"test": "module1"}
        kernel.command_metadata = {"test": {}}
        kernel.aliases = {"t": "test"}

        from core.lib.loader.register import Register

        register = Register(kernel)

        result = register.unregister_command("test")

        assert result is True
        assert "test" not in kernel.command_handlers

    def test_unregister_nonexistent_command(self):
        """Test unregistering non-existent command"""
        kernel = MagicMock()
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.command_metadata = {}
        kernel.aliases = {}

        from core.lib.loader.register import Register

        register = Register(kernel)

        result = register.unregister_command("nonexistent")

        assert result is False

    def test_unregister_removes_aliases(self):
        """Test that aliases are removed when command is unregistered"""
        kernel = MagicMock()
        kernel.command_handlers = {"test": MagicMock()}
        kernel.command_owners = {"test": "module1"}
        kernel.command_metadata = {"test": {}}
        kernel.aliases = {"t": "test", "tt": "test"}

        from core.lib.loader.register import Register

        register = Register(kernel)

        register.unregister_command("test")

        assert "t" not in kernel.aliases
        assert "tt" not in kernel.aliases


class TestCommandHijackProtection:
    """Guard command ownership against accidental hijacks."""

    def _kernel(self):
        kernel = MagicMock()
        kernel.custom_prefix = "."
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.system_modules = {}
        kernel.current_loading_module = "user_module"
        kernel.logger = MagicMock()
        return kernel

    def test_system_command_conflict_keeps_original_owner(self):
        from core.lib.loader.register import Register
        from core.lib.utils.exceptions import CommandConflictError

        kernel = self._kernel()
        kernel.command_handlers = {"restart": MagicMock()}
        kernel.command_owners = {"restart": "core_restart"}
        kernel.system_modules = {"core_restart": object()}
        register = Register(kernel)

        async def replacement(event):
            return None

        with pytest.raises(CommandConflictError) as exc_info:
            register.command("restart")(replacement)

        assert exc_info.value.command == "restart"
        assert exc_info.value.conflict_type == "system"
        assert kernel.command_owners["restart"] == "core_restart"
        assert kernel.command_handlers["restart"] is not replacement

    def test_user_command_conflict_keeps_original_owner(self):
        from core.lib.loader.register import Register
        from core.lib.utils.exceptions import CommandConflictError

        kernel = self._kernel()
        kernel.command_handlers = {"ping": MagicMock()}
        kernel.command_owners = {"ping": "first_user_module"}
        register = Register(kernel)

        async def replacement(event):
            return None

        with pytest.raises(CommandConflictError) as exc_info:
            register.command("ping")(replacement)

        assert exc_info.value.command == "ping"
        assert exc_info.value.conflict_type == "user"
        assert kernel.command_owners["ping"] == "first_user_module"
        assert kernel.command_handlers["ping"] is not replacement


class TestGetRegisteredMethods:
    """Test get_registered_methods method"""

    def test_returns_copy_of_methods(self):
        """Test that a copy is returned"""
        kernel = MagicMock()

        from core.lib.loader.register import Register

        register = Register(kernel)
        register._methods = {"method1": lambda: None}

        result = register.get_registered_methods()

        assert "method1" in result
        assert result is not register._methods


class TestWatcherManagement:
    """Test watcher metadata and enable/disable helpers."""

    def test_get_watchers_returns_module_and_method(self):
        kernel = MagicMock()
        kernel.client = MagicMock()
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.loaded_modules = {}
        kernel.system_modules = {}
        kernel.current_loading_module = __name__

        from core.lib.loader.register import Register

        register = Register(kernel)
        module_obj = sys.modules[__name__]
        previous_register = getattr(module_obj, "register", None)
        kernel.loaded_modules[__name__] = module_obj

        try:

            @register.watcher(incoming=True)
            async def sample_watcher(event):
                pass

            watchers = register.get_watchers()

            assert watchers
            assert watchers[0]["module"] == __name__
            assert watchers[0]["method"] == "sample_watcher"
            assert watchers[0]["enabled"] is True
        finally:
            if previous_register is None:
                delattr(module_obj, "register")
            else:
                module_obj.register = previous_register

    def test_disable_and_enable_watcher(self):
        kernel = MagicMock()
        kernel.client = MagicMock()
        kernel.command_handlers = {}
        kernel.command_owners = {}
        kernel.aliases = {}
        kernel.loaded_modules = {}
        kernel.system_modules = {}
        kernel.current_loading_module = __name__

        from core.lib.loader.register import Register

        register = Register(kernel)
        module_obj = sys.modules[__name__]
        previous_register = getattr(module_obj, "register", None)
        kernel.loaded_modules[__name__] = module_obj

        try:

            @register.watcher()
            async def managed_watcher(event):
                pass

            assert register.disable_watcher(__name__, "managed_watcher") is True
            watcher = next(
                item
                for item in register.get_watchers()
                if item["method"] == "managed_watcher"
            )
            assert watcher["enabled"] is False

            assert register.enable_watcher(__name__, "managed_watcher") is True
            watcher = next(
                item
                for item in register.get_watchers()
                if item["method"] == "managed_watcher"
            )
            assert watcher["enabled"] is True
        finally:
            if previous_register is None:
                delattr(module_obj, "register")
            else:
                module_obj.register = previous_register
