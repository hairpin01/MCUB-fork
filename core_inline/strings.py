# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from mcub_utils.utils.strings import Strings


def get_strings(kernel) -> Strings:
    return Strings(kernel, {"name": "core_inline"})
