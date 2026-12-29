# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

# Core package init

from __future__ import annotations

import sys

import mcub_utils.utils as _utils


# Legacy modules import the utility package as ``utils``.
sys.modules["utils"] = _utils
