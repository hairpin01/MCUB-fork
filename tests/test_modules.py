# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

"""
Tests for real modules in the modules/ directory
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest


# Add project root to path
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, project_root)


class TestLoaderModule:
    """Tests for modules/loader.py"""

    def test_import_loader_module(self):
        """Test that loader module can be imported"""
        import core.modules.loader as loader_module

        assert loader_module is not None

    def test_loader_has_custom_emoji(self):
        """Test loader module has CUSTOM_EMOJI"""
        import core.modules.loader as loader_module

        assert hasattr(loader_module, "CUSTOM_EMOJI")
        assert isinstance(loader_module.CUSTOM_EMOJI, dict)
        assert "success" in loader_module.CUSTOM_EMOJI
        assert "error" in loader_module.CUSTOM_EMOJI

    def test_loader_custom_emoji_format(self):
        """Test CUSTOM_EMOJI values have correct format"""
        import core.modules.loader as loader_module

        for key, value in loader_module.CUSTOM_EMOJI.items():
            assert value.startswith("<tg-emoji"), f"{key} should start with <tg-emoji>"

    def test_loader_has_register(self):
        """Test loader module is a ModuleBase subclass"""
        import core.modules.loader as loader_module
        from core.lib.loader.module_base import ModuleBase

        assert hasattr(loader_module, "Loader")
        assert issubclass(loader_module.Loader, ModuleBase)

    def test_loader_has_random_emojis(self):
        """Test loader module has RANDOM_EMOJIS"""
        import core.modules.loader as loader_module

        assert hasattr(loader_module, "RANDOM_EMOJIS")
        assert isinstance(loader_module.RANDOM_EMOJIS, list)
        assert len(loader_module.RANDOM_EMOJIS) > 0

    def test_loader_has_safe_edit(self):
        """Test loader module has safe_edit function"""
        import core.modules.loader as loader_module

        assert hasattr(loader_module, "safe_edit")
        assert callable(loader_module.safe_edit)

    def test_loader_has_module_config(self):
        """Test loader module has ModuleConfig"""
        import core.modules.loader as loader_module

        assert hasattr(loader_module, "ModuleConfig")
        assert hasattr(loader_module, "ConfigValue")
        assert hasattr(loader_module, "Boolean")

    def test_loader_moves_uploaded_alias_to_canonical_path(self, tmp_path):
        """An uploaded alias remains loadable when updating a named module."""
        import core.modules.loader as loader_module

        uploaded_path = tmp_path / "test-custom-cfg.py"
        canonical_path = tmp_path / "test-custom-config.py"
        uploaded_path.write_text("module code", encoding="utf-8")

        loader = object.__new__(loader_module.Loader)
        loader.kernel = SimpleNamespace(
            _loader=SimpleNamespace(
                get_user_module_install_path=lambda _name: str(canonical_path)
            )
        )
        install_log = []

        result = loader._move_module_to_install_path(
            str(uploaded_path), "test-custom-config", install_log.append
        )

        assert result == str(canonical_path)
        assert not uploaded_path.exists()
        assert canonical_path.read_text(encoding="utf-8") == "module code"
        assert "'test-custom-cfg.py' → 'test-custom-config.py'" in install_log[0]


class TestCommandModule:
    """Tests for modules/command.py"""

    def test_import_command_module(self):
        """Test that command module can be imported"""
        import core.modules.command as command_module

        assert command_module is not None

    def test_command_has_register(self):
        """Test command module is a ModuleBase subclass"""
        import core.modules.command as command_module
        from core.lib.loader.module_base import ModuleBase

        assert hasattr(command_module, "CommandModule")
        assert issubclass(command_module.CommandModule, ModuleBase)


class TestConfigModule:
    """Tests for modules/config.py"""

    def test_import_config_module(self):
        """Test that config module can be imported"""
        import core.modules.config as config_module

        assert config_module is not None

    def test_config_has_custom_emoji(self):
        """Test config module has CUSTOM_EMOJI"""
        import core.modules.config as config_module

        assert hasattr(config_module, "CUSTOM_EMOJI")
        assert isinstance(config_module.CUSTOM_EMOJI, dict)

    def test_config_has_register(self):
        """Test config module has register function"""
        import core.modules.config as config_module

        assert hasattr(config_module, "register")
        assert callable(config_module.register)

    def test_config_has_type_emojis(self):
        """Test config module has TYPE_EMOJIS"""
        import core.modules.config as config_module

        assert hasattr(config_module, "TYPE_EMOJIS")
        assert isinstance(config_module.TYPE_EMOJIS, dict)

    def test_module_config_reveal_uses_ephemeral_message(self):
        """Revealed module values are shown and closed in an ephemeral message."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)
        reveal_start = source.index('elif data.startswith("cfg_module_reveal_"):')
        reveal_end = source.index("    def _set_event_command_text", reveal_start)
        reveal_handler = source[reveal_start:reveal_end]
        callback_handler = source[
            source.index("async def config_callback_handler(cb_event):") : reveal_end
        ]

        assert 'await cb_event.answer("Key is empty", alert=True)' in reveal_handler
        assert 'await cb_event.answer("Show in ephemeral")' in reveal_handler
        assert "await cb_event.rich_answer_ephemeral(" in reveal_handler
        assert 'Button.copy("Copy", copy_text=value_text)' in reveal_handler
        assert "html.escape(value_text)" in reveal_handler
        assert 'data=b"cfg_ephemeral_close"' in reveal_handler
        assert "await cb_event.delete()" in callback_handler
        assert 'register_callback_handler("cfg_ephemeral_close"' in source

    def test_config_result_handler_handles_validation_error_in_form(self):
        """ValidationError in inline config result must edit form, not global error."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)
        validation_pos = source.index("except ValidationError as e:")
        generic_pos = source.index('message="Config result handler error"')

        assert "await show_validation_error(e)" in source
        assert validation_pos < generic_pos

    def test_config_group_back_keeps_parent_group_context(self):
        """Grouped module config keys must return Back to their group submenu."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)

        assert "def unpack_module_key_cache(cached):" in source
        assert (
            "cache_module_key_view(key_id, module_name, key, page, group_key)" in source
        )
        assert "parent_group_key=None" in source
        assert 'back_data = f"module_cfg_view_{back_nav_id}".encode()' in source
        assert (
            "module_key_cache_value(module_name, key, page, parent_group_key)" in source
        )
        assert 'data=f"module_cfg_page_{module_name}__{page}"' not in source

    def test_config_ids_are_nonce_based_to_avoid_stale_key_mapping(self):
        """Inline config ids must not be deterministic key/page hashes."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)

        assert "uuid.uuid4().hex[:12]" in source
        assert "hashlib.md5" not in source

    def test_cfg_uses_callback_form_and_module_mode_by_default(self):
        """cfg opens cached module/key callbacks through a self-clicked form."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)

        assert '"💤"' in source
        assert 'Button.inline(" ", data=callback_data)' in source
        assert "await message.click()" in source
        assert "except DataInvalidError:" in source
        assert 'event.chat_id,\n                    "cfg",' in source
        assert 'command_args[0] in {"-k", "--kernel"}' in source
        assert 'f"module_cfg_view_{key_id}".encode()' in source
        assert 'f"cfg_view_{key_id}".encode()' in source

    def test_fcfg_defaults_to_module_set_and_has_kernel_mode(self):
        """fcfg accepts concise module and explicit kernel assignments."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)

        assert 'raw_args[0] in {"-k", "--kernel"}' in source
        assert "module_name, key, value = concise" in source
        assert 'args = ["fcfg", "set", key, value]' in source
        assert 'module_flag = parsed_args.get_kwarg("m")' not in source

    def test_config_multichoice_toggles_list_values(self):
        """MultiChoice UI must toggle list members, not save a scalar choice."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)

        assert "is_multi_choice_validator(validator)" in source
        assert "choice in value" in source
        assert "and not is_multi_choice" in source
        assert "if is_multi_choice:" in source
        assert "new_value = [v for v in current_list if v != choice_value]" in source
        assert "new_value = [*current_list, choice_value]" in source

    def test_config_module_select_uses_custom_handler_before_standard_ui(self):
        """Module list button should allow custom ModuleConfig handler override."""
        import inspect

        import core.modules.config as config_module

        source = inspect.getsource(config_module)
        select_pos = source.index('elif data.startswith("module_select_"):')
        custom_pos = source.index(
            "await run_module_custom_config_handler(cb_event, module_name, page)",
            select_pos,
        )
        standard_pos = source.index(
            "await show_module_config_view(cb_event, module_name, 0)",
            select_pos,
        )

        assert "def build_custom_config_handler_data" in source
        assert "standard_config" in source
        assert "back_to_modules" in source
        assert custom_pos < standard_pos


class TestEvalModule:
    """Tests for modules/eval.py"""

    def test_import_eval_module(self):
        from core.modules.evaluator import EvalModule as eval_module

        assert eval_module is not None

    def test_eval_has_custom_emoji(self):
        import core.modules.evaluator as eval_module

        assert hasattr(eval_module, "CUSTOM_EMOJI")
        assert isinstance(eval_module.CUSTOM_EMOJI, dict)


class TestTrustedModule:
    """Tests for modules/trusted.py"""

    def test_import_trusted_module(self):
        """Test that trusted module can be imported"""
        import core.modules.trusted as trusted_module

        assert trusted_module is not None

    def test_trusted_has_register(self):
        """Test trusted module has register function"""
        import core.modules.trusted as trusted_module

        assert hasattr(trusted_module, "register")
        assert callable(trusted_module.register)

    def test_trusted_has_inline_manager(self):
        """Test trusted module has InlineManager"""
        import core.modules.trusted as trusted_module

        assert hasattr(trusted_module, "InlineManager")


class TestTrModule:
    """Tests for modules/tr.py"""

    def test_import_tr_module(self):
        """Test that tr module can be imported"""
        import core.modules.tr as tr_module

        assert tr_module is not None

    def test_tr_has_module_config(self):
        """Test tr module has ModuleConfig"""
        import core.modules.tr as tr_module

        assert hasattr(tr_module, "ModuleConfig")
        assert hasattr(tr_module, "ConfigValue")


class TestMcubInfoModule:
    """Tests for modules/MCUB_info.py"""

    def test_import_mcub_info_module(self):
        """Test that MCUB_info module can be imported"""
        import core.modules.MCUB_info as mcub_info_module

        assert mcub_info_module is not None

    def test_mcub_info_has_custom_emoji(self):
        """Test MCUB_info module has CUSTOM_EMOJI"""
        import core.modules.MCUB_info as mcub_info_module

        assert hasattr(mcub_info_module, "CUSTOM_EMOJI")
        assert isinstance(mcub_info_module.CUSTOM_EMOJI, dict)


class TestUpdatesModule:
    """Tests for modules/updates.py"""

    def test_import_updates_module(self):
        """Test that updates module can be imported"""
        import core.modules.updates as updates_module

        assert updates_module is not None

    def test_updates_has_module_class(self):
        """Test updates module exposes its ModuleBase class"""
        import core.modules.updates as updates_module

        assert hasattr(updates_module, "UpdatesMod")
        assert callable(updates_module.UpdatesMod)


class TestSettingsModule:
    """Tests for modules/settings.py"""

    def test_import_settings_module(self):
        """Test that settings module can be imported"""
        import core.modules.settings as settings_module

        assert settings_module is not None

    def test_settings_has_register(self):
        """Test settings module is a ModuleBase subclass"""
        import core.modules.settings as settings_module
        from core.lib.loader.module_base import ModuleBase

        assert hasattr(settings_module, "SettingsModule")
        assert issubclass(settings_module.SettingsModule, ModuleBase)

    def test_settings_has_module_config(self):
        """Test settings module has ModuleConfig"""
        import core.modules.settings as settings_module

        assert hasattr(settings_module, "ModuleConfig")


class TestManModule:
    """Tests for modules/man.py"""

    def test_import_man_module(self):
        """Test that man module can be imported"""
        import core.modules.man as man_module

        assert man_module is not None

    def test_man_has_custom_emoji(self):
        """Test man module has CUSTOM_EMOJI"""
        import core.modules.man as man_module

        assert hasattr(man_module, "CUSTOM_EMOJI")
        assert isinstance(man_module.CUSTOM_EMOJI, dict)

    def test_man_has_man_module_class(self):
        """Test man module has ManModule class"""
        import core.modules.man as man_module

        assert hasattr(man_module, "ManModule")


class TestApiProtectionModule:
    """Tests for modules/api_protection.py"""

    def test_import_api_protection_module(self):
        """Test that api_protection module can be imported"""
        import core.modules.api_protection as api_protection_module

        assert api_protection_module is not None

    def test_api_protection_has_register(self):
        """Test api_protection module has register function"""
        import core.modules.api_protection as api_protection_module

        assert hasattr(api_protection_module, "register")
        assert callable(api_protection_module.register)

    def test_api_protection_has_module_config(self):
        """Test api_protection module has ModuleConfig"""
        import core.modules.api_protection as api_protection_module

        assert hasattr(api_protection_module, "ModuleConfig")


class TestTesterModule:
    """Tests for modules/tester.py"""

    def _make_tester(self):
        import copy

        import core.modules.tester as tester_module

        tester = tester_module.TesterMod.__new__(tester_module.TesterMod)
        tester._config = copy.deepcopy(tester_module.TesterMod.config)
        return tester, tester_module

    def test_import_tester_module(self):
        """Test that tester module can be imported"""
        import core.modules.tester as tester_module

        assert tester_module is not None

    def test_tester_has_custom_emoji(self):
        """Test tester module has CUSTOM_EMOJI"""
        import core.modules.tester as tester_module

        assert hasattr(tester_module, "CUSTOM_EMOJI")
        assert isinstance(tester_module.CUSTOM_EMOJI, dict)

    def test_tester_dynamic_start_emoji_is_used_for_initial_ping_edit(self):
        """Dynamic start emoji affects the first .ping edit before latency is known."""
        tester, tester_module = self._make_tester()
        tester.config.from_dict(
            {
                "start_emoji": "✏️",
                "start_emoji_dynamically_enabled": True,
                "start_emoji_dynamically": {
                    "low_emoji": "🛰",
                    "high_emoji": "🐢",
                },
            }
        )

        assert (
            tester._resolve_initial_ping_start_emoji()
            == tester_module.CUSTOM_EMOJI["🛰"]
        )

    def test_tester_dynamic_start_emoji_chooses_against_previous_average(self):
        """Dynamic start emoji picks low/high against previous average ping."""
        tester, tester_module = self._make_tester()
        tester.config.from_dict(
            {
                "start_emoji": "✏️",
                "start_emoji_dynamically_enabled": True,
                "start_emoji_dynamically": {
                    "low_emoji": "🛰",
                    "high_emoji": "🐢",
                },
            }
        )

        assert (
            tester._resolve_dynamic_start_emoji(40.0, 50.0)
            == tester_module.CUSTOM_EMOJI["🛰"]
        )
        assert (
            tester._resolve_dynamic_start_emoji(60.0, 50.0)
            == tester_module.CUSTOM_EMOJI["🐢"]
        )


class TestAllModulesHaveRegister:
    """Test that all modules are loadable as ModuleBase subclasses"""

    MODULES = {
        "loader": "Loader",
        "command": "CommandModule",
        "settings": "SettingsModule",
    }

    @pytest.mark.parametrize("module_name", list(MODULES.keys()))
    def test_module_has_register(self, module_name):
        """Test that module has a ModuleBase subclass"""
        from core.lib.loader.module_base import ModuleBase

        mod = __import__(f"modules.{module_name}", fromlist=[""])
        class_name = self.MODULES[module_name]
        assert hasattr(mod, class_name), f"{module_name} should have {class_name}"
        cls = getattr(mod, class_name)
        assert issubclass(
            cls, ModuleBase
        ), f"{class_name} should be a ModuleBase subclass"


class TestLoaderIntegration:
    """Integration tests for loader module"""

    @pytest.mark.asyncio
    async def test_safe_edit_success(self):
        """Test safe_edit returns msg on success"""
        import core.modules.loader as loader_module

        mock_msg = AsyncMock()
        mock_msg.edit = AsyncMock(return_value=mock_msg)

        await loader_module.safe_edit(mock_msg, "test")
        mock_msg.edit.assert_called_once_with("test")

    @pytest.mark.asyncio
    async def test_safe_edit_returns_msg_on_not_modified(self):
        """Test safe_edit returns msg when content not modified"""
        import core.modules.loader as loader_module

        mock_msg = AsyncMock()
        mock_msg.edit = AsyncMock(
            side_effect=Exception("Content of the message was not modified")
        )

        result = await loader_module.safe_edit(mock_msg, "test")
        assert result == mock_msg


class TestConfigIntegration:
    """Integration tests for config module"""

    def test_type_emojis_mapping(self):
        """Test TYPE_EMOJIS has correct mappings"""
        import core.modules.config as config_module

        assert config_module.TYPE_EMOJIS["str"] == "📝"
        assert config_module.TYPE_EMOJIS["int"] == "🔢"
        assert config_module.TYPE_EMOJIS["bool"] == "☑️"

    def test_custom_emoji_keys(self):
        """Test CUSTOM_EMOJI has expected keys"""
        import core.modules.config as config_module

        assert "📁" in config_module.CUSTOM_EMOJI
        assert "📝" in config_module.CUSTOM_EMOJI
