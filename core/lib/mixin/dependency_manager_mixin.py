# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Шмэлькa | @hairpin01

from __future__ import annotations

import asyncio
import importlib.metadata
import importlib.util
import re
import sys
import traceback
from typing import TYPE_CHECKING, Any

from .module_utils import parse_requires

if TYPE_CHECKING:
    pass

_IMPORT_TO_PIP: dict[str, str] = {
    "PIL": "Pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "yaml": "PyYAML",
    "dotenv": "python-dotenv",
    "google.generativeai": "google-generativeai",
    "speech_recognition": "SpeechRecognition",
    "dateutil": "python-dateutil",
    "Crypto": "pycryptodome",
    "usb": "pyusb",
    "gi": "PyGObject",
    "wx": "wxPython",
    "Image": "Pillow",
    "pkg_resources": "setuptools",
}

_PIP_TO_IMPORTS: dict[str, list[str]] = {}
for _import_name, _pip_name in _IMPORT_TO_PIP.items():
    _PIP_TO_IMPORTS.setdefault(_pip_name.lower().replace("-", "_"), []).append(
        _import_name
    )

_NON_INSTALLABLE: set[str] = {
    "os",
    "sys",
    "re",
    "io",
    "math",
    "time",
    "json",
    "uuid",
    "html",
    "http",
    "urllib",
    "email",
    "logging",
    "hashlib",
    "hmac",
    "base64",
    "struct",
    "socket",
    "ssl",
    "threading",
    "multiprocessing",
    "asyncio",
    "inspect",
    "traceback",
    "importlib",
    "pathlib",
    "shutil",
    "tempfile",
    "glob",
    "fnmatch",
    "collections",
    "itertools",
    "functools",
    "operator",
    "copy",
    "pprint",
    "textwrap",
    "string",
    "enum",
    "typing",
    "dataclasses",
    "abc",
    "contextlib",
    "warnings",
    "weakref",
    "gc",
    "random",
    "statistics",
    "decimal",
    "fractions",
    "datetime",
    "calendar",
    "zlib",
    "gzip",
    "bz2",
    "lzma",
    "zipfile",
    "tarfile",
    "csv",
    "sqlite3",
    "xml",
    "ftplib",
    "imaplib",
    "smtplib",
    "unittest",
    "doctest",
    "pdb",
    "profile",
    "timeit",
    "signal",
    "platform",
    "sysconfig",
    "site",
    "builtins",
    "tokenize",
    "ast",
    "dis",
    "code",
    "codeop",
    "compileall",
    "py_compile",
}


class DependencyManagerMixin:
    """Mixin for managing module dependencies and auto-installation."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        # Cache for importlib.util.find_spec results to avoid redundant I/O
        self._find_spec_cache: dict[str, bool] = {}

    def resolve_pip_name(self, import_name: str) -> str:
        """Convert import name to pip package name."""
        return _IMPORT_TO_PIP.get(import_name, import_name)

    @staticmethod
    def _normalize_requirement(requirement: str) -> tuple[str, str | None]:
        """Return full pip spec and best-effort import hint."""
        req = (requirement or "").strip()
        if not req:
            return "", None

        if req.startswith(("git+", "http://", "https://")):
            egg = None
            if "#egg=" in req:
                egg = req.split("#egg=", 1)[1].split("&", 1)[0].strip()
            return req, egg or None

        base = req.split(";", 1)[0].strip()
        import_hint = re.split(r"[<>=!~\[]", base)[0].strip()
        return req, import_hint or None

    def is_in_virtualenv(self) -> bool:
        """Check if running inside a virtual environment."""
        return hasattr(sys, "real_prefix") or (
            hasattr(sys, "base_prefix") and sys.base_prefix != sys.prefix
        )

    @staticmethod
    def _extract_dependencies(reqs: list) -> list[str]:
        """Extract valid dependency names from requirements list."""
        deps = []
        for req in reqs:
            req = req.strip()
            if not req:
                continue
            if req.lower() == "requires:":
                continue
            pkg = re.split(r"[<>=!]", req)[0].strip()
            if pkg:
                deps.append(pkg)
        return deps

    @staticmethod
    def _filter_valid_deps(deps: list[str]) -> list[str]:
        """Filter out non-installable modules."""
        return [d for d in deps if d not in _NON_INSTALLABLE]

    def _is_dep_installed(self, dep: str) -> bool:
        """Check if a dependency is installed, using a cache to avoid repeated I/O.

        Checks ``importlib.util.find_spec`` first, then known pip-to-import aliases,
        and finally resolves top-level import names from ``importlib.metadata``
        so distribution names that differ from their import name (e.g. ``Pillow``,
        ``beautifulsoup4``, ``PyYAML``, ``python-dateutil``) do not trigger
        redundant ``pip install`` subprocesses on boot.
        """
        if dep in self._find_spec_cache:
            return self._find_spec_cache[dep]

        def _can_find(name: str) -> bool:
            try:
                return importlib.util.find_spec(name) is not None
            except (ImportError, ValueError):
                return False

        result = _can_find(dep)

        if not result:
            normalized = dep.lower().replace("-", "_")
            candidates: list[str] = [
                name for name in _PIP_TO_IMPORTS.get(normalized, ()) if name != dep
            ]
            if normalized != dep and normalized not in candidates:
                candidates.append(normalized)

            for candidate in candidates:
                if _can_find(candidate):
                    result = True
                    break

        if not result:
            for dist_name in {dep, self.resolve_pip_name(dep)}:
                try:
                    dist = importlib.metadata.distribution(dist_name)
                except importlib.metadata.PackageNotFoundError:
                    continue
                except Exception:
                    continue

                top_levels: list[str] = []
                raw_top = dist.read_text("top_level.txt")
                if raw_top:
                    top_levels.extend(
                        line.strip() for line in raw_top.splitlines() if line.strip()
                    )
                if not top_levels and dist.files:
                    seen: set[str] = set()
                    for p in dist.files:
                        part = p.parts[0] if p.parts else ""
                        if not part or part.endswith((".dist-info", ".data")):
                            continue
                        mod = part[:-3] if part.endswith(".py") else part
                        if mod.isidentifier() and mod not in seen:
                            seen.add(mod)
                            top_levels.append(mod)

                if any(_can_find(mod) for mod in top_levels):
                    result = True
                    break

        self._find_spec_cache[dep] = result
        return result

    def _invalidate_dep_cache(self, dep: str) -> None:
        """Invalidate cache entry for a dep after installation."""
        self._find_spec_cache.pop(dep, None)

    async def _install_dep_if_missing(self, dep: str, module_name: str) -> None:
        """Install a single dep if not already present."""
        k = self.k
        if self._is_dep_installed(dep):
            k.logger.debug(f"[{module_name}] {dep} already installed")
            return
        pip_name = self.resolve_pip_name(dep)
        k.logger.info(f"[{module_name}] Installing: {pip_name}")
        await self._pip_install(pip_name, module_name)
        # Bust the cache so future checks see the freshly installed package
        self._invalidate_dep_cache(dep)

    async def pre_install_requirements(self, code: str, module_name: str) -> None:
        """Parse dependency declarations and install missing packages in parallel."""
        reqs = parse_requires(code)

        if not reqs:
            return

        deps = self._extract_dependencies(reqs)
        deps = self._filter_valid_deps(deps)

        if not deps:
            return

        k = self.k
        k.logger.info(f"[{module_name}] Dependencies found: {deps}")

        # Install all missing deps concurrently instead of one by one
        await asyncio.gather(
            *[self._install_dep_if_missing(dep, module_name) for dep in deps]
        )

    async def install_dependencies_batch(
        self,
        requirements: list[str],
        module_name: str = "module",
        log_fn=None,
    ) -> None:
        """Install dependencies from raw requirement strings."""
        if not requirements:
            return

        k = self.k
        seen: set[str] = set()

        for raw_req in requirements:
            pip_spec, import_hint = self._normalize_requirement(raw_req)
            if not pip_spec or pip_spec in seen:
                continue
            seen.add(pip_spec)

            if import_hint and import_hint in _NON_INSTALLABLE:
                continue

            if import_hint and self._is_dep_installed(import_hint):
                k.logger.debug(
                    f"[{module_name}] dependency already installed: {import_hint}"
                )
                continue

            install_target = pip_spec
            if import_hint and not pip_spec.startswith(("git+", "http://", "https://")):
                install_target = pip_spec.replace(
                    import_hint,
                    self.resolve_pip_name(import_hint),
                    1,
                )

            if log_fn is not None:
                try:
                    log_fn(f"=> Installing dependency: {install_target}")
                except Exception:
                    pass

            await self._pip_install(install_target, module_name)

    async def pre_install_requirements_batch(
        self, modules_code: list[tuple[str, str]]
    ) -> None:
        """Scan all modules at once, collect all deps, install missing ones in ONE call.

        Key optimisation: instead of spawning one pip subprocess per package
        (even concurrently), we collect *all* missing packages across all
        modules and run a single ``pip install pkg1 pkg2 pkg3 -q`` command.
        This is typically 3-10× faster than N parallel subprocesses because:
          - pip resolves the dependency graph once for the whole set
          - subprocess spawn overhead occurs once, not N times
          - pip's index fetch is batched

        Falls back to individual installs only when the batch call fails.

        Args:
            modules_code: List of (module_name, source_code) pairs.
        """
        k = self.k
        # Map dep -> list[module_name] for logging
        dep_owners: dict[str, list[str]] = {}

        for module_name, code in modules_code:
            reqs = parse_requires(code)
            deps = self._extract_dependencies(reqs)
            deps = self._filter_valid_deps(deps)
            for dep in deps:
                dep_owners.setdefault(dep, []).append(module_name)

        if not dep_owners:
            return

        missing = [
            self.resolve_pip_name(dep)
            for dep in dep_owners
            if not self._is_dep_installed(dep)
        ]
        if not missing:
            k.logger.debug("[batch-deps] all dependencies already installed")
            return

        k.logger.info(
            f"[batch-deps] batch-installing {len(missing)} packages: {missing}"
        )

        try:
            await self._pip_install_batch(missing)
            # Bust the spec cache for everything we just installed.
            for dep in dep_owners:
                self._invalidate_dep_cache(dep)
            k.logger.info(f"[batch-deps] batch install done ({len(missing)} packages)")
            return
        except Exception as batch_err:
            k.logger.warning(
                f"[batch-deps] batch install failed ({batch_err}), "
                "falling back to per-package installs"
            )

        # Fallback: individual installs (original behaviour)
        still_missing = [dep for dep in dep_owners if not self._is_dep_installed(dep)]
        results = await asyncio.gather(
            *[
                self._install_dep_if_missing(dep, "/".join(dep_owners[dep][:3]))
                for dep in still_missing
            ],
            return_exceptions=True,
        )

        # Log individual failures but continue - a single failed dep should not
        # block *all* modules from loading.  The per-module loading phase will
        # catch missing deps again and skip affected modules gracefully.
        for dep, result in zip(still_missing, results, strict=False):
            if isinstance(result, Exception):
                k.logger.warning(
                    f"[batch-deps] failed to install '{dep}' "
                    f"(owners: {dep_owners.get(dep, [])}): {result}. "
                    "The module that requires it will be skipped."
                )

    @staticmethod
    def _build_pip_cmd(packages: list[str], *, break_system: bool) -> list[str]:
        """Return a pip install argv for one or more packages."""
        # -q suppresses progress bars and verbose output - significantly
        # reduces subprocess I/O overhead, especially for packages already
        # satisfied by pip's local cache.
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "--disable-pip-version-check",
        ]
        if break_system:
            cmd.append("--break-system-packages")
        cmd.extend(packages)
        return cmd

    async def _pip_install_batch(self, pip_specs: list[str]) -> None:
        """Install multiple pip packages in a SINGLE subprocess call.

        Raises on failure (caller should fall back to per-package installs).
        """
        k = self.k
        in_venv = self.is_in_virtualenv()

        for break_sys in [False, True] if not in_venv else [False]:
            cmd = self._build_pip_cmd(pip_specs, break_system=break_sys)
            k.logger.debug(f"[batch-deps] running: {' '.join(cmd[:6])} ...")
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _out, err = await proc.communicate()
            if proc.returncode == 0:
                return
            last_err = err.decode("utf-8", errors="replace").strip()

        raise ImportError(f"batch pip install failed: {last_err}")

    async def _pip_install(self, pip_name: str, module_name: str) -> None:
        """Install a pip package with multiple fallback strategies."""
        k = self.k
        in_venv = self.is_in_virtualenv()

        strategies: list[list[str]] = []
        if not in_venv:
            strategies.append(self._build_pip_cmd([pip_name], break_system=True))
        strategies.append(self._build_pip_cmd([pip_name], break_system=False))
        # Legacy binary fallbacks
        for binary in ("pip", "pip3"):
            strategies.append([binary, "install", "-q", pip_name])

        for i, cmd in enumerate(strategies):
            try:
                k.logger.debug(
                    f"[{module_name}] Trying pip strategy {i+1}: {' '.join(cmd)}"
                )
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _stdout, stderr = await process.communicate()

                if process.returncode == 0:
                    k.logger.info(
                        f"[{module_name}] Installed '{pip_name}' successfully"
                    )
                    return
                msg = (
                    stderr.decode("utf-8", errors="replace")
                    if stderr
                    else "Unknown error"
                )
                k.logger.debug(f"[{module_name}] Strategy {i+1} failed: {msg}")
            except Exception as e:
                k.logger.debug(f"[{module_name}] Strategy {i+1} exception: {e}")

        raise ImportError(f"Failed to install '{pip_name}' for module '{module_name}'")

    async def _report_load_error(
        self, error: Exception, module_name: str, message: str
    ) -> None:
        """Forward a module load error to the kernel error reporter."""
        k = self.k
        report = getattr(k, "handle_error", None)
        if report is None:
            return
        try:
            await report(error, source=module_name, message=message)
        except Exception as report_error:
            k.logger.debug(f"[{module_name}] handle_error failed: {report_error}")

    async def exec_with_auto_deps(
        self,
        spec,
        module,
        file_path: str,
        module_name: str,
        code: str,
        _retry: int = 0,
        _tried: set | None = None,
    ) -> Any:
        """Execute module with automatic dependency resolution."""
        if _tried is None:
            _tried = set()

        k = self.k
        _tried.add(module_name)

        try:
            spec.loader.exec_module(module)
            return module
        except ImportError as e:
            if _retry > 3:
                raise

            missing_module = self._extract_missing_module(str(e))
            if missing_module is None or missing_module in _tried:
                raise

            original_tb = "".join(
                traceback.format_exception(type(e), e, e.__traceback__)
            )
            pip_name = self.resolve_pip_name(missing_module)
            k.logger.info(f"[{module_name}] Auto-installing: {pip_name}")

            try:
                await self._pip_install(pip_name, module_name)
            except Exception as install_error:
                k.logger.error(
                    f"[{module_name}] Could not install '{pip_name}': "
                    f"{install_error}\nOriginal error:\n{original_tb}"
                )
                await self._report_load_error(
                    e,
                    module_name,
                    f"Failed to install '{pip_name}' for module "
                    f"'{module_name}': {install_error}",
                )
                raise

            k.logger.info(f"[{module_name}] Installed '{pip_name}', reloading...")

            sys.modules.pop(module_name, None)
            new_spec = importlib.util.spec_from_file_location(module_name, file_path)
            if new_spec is None:
                raise ImportError(f"Cannot create spec for {module_name}")

            new_mod = importlib.util.module_from_spec(new_spec)
            new_mod.kernel = k
            new_mod.client = k.client
            new_mod.custom_prefix = k.custom_prefix
            new_mod.__file__ = file_path
            new_mod.__name__ = module_name
            sys.modules[module_name] = new_mod

            return await self.exec_with_auto_deps(
                new_spec, new_mod, file_path, module_name, code, _retry + 1, _tried
            )

    @staticmethod
    def _extract_missing_module(error_msg: str) -> str | None:
        """Extract module name from ImportError message."""
        patterns = [
            r"No module named '([^']+)'",
            r"cannot import name '([^']+)'",
        ]
        for pattern in patterns:
            match = re.search(pattern, error_msg)
            if match:
                return match.group(1).split(".")[0]
        return None

    async def _check_module_compatibility(self, code: str) -> tuple[bool, str]:
        """Check if module is compatible with current kernel version."""
        if not hasattr(self.k, "version_manager"):
            return True, "OK"
        return await self.k.version_manager.check_module_compatibility(code)
