# MCUB-fork development guidelines

## Python style

- Follow the repository's [Black, isort, and Ruff settings](pyproject.toml). The configured line length is 88 and CI uses Python 3.11. Check the project's declared Python support before adding version-specific syntax or APIs.
- Write developer comments and Python docstrings in English. Keep user-facing text and localized metadata in their intended languages, including `doc_ru`, `doc_uk`, and translated module descriptions.
- Use clear names and straightforward control flow. Type function and handler signatures where the types are known. Remove unused code, discarded expressions, and unreachable checks in the code you change.
- Call methods and read attributes directly when the concrete type or documented interface guarantees them. Use `getattr()` and `hasattr()` for genuinely optional capabilities, dynamic objects, or supported compatibility paths.
- Avoid private wrappers that only forward arguments, read a dictionary entry, or rename an existing call. Keep wrappers that provide a public API, preserve compatibility, or add behavior callers rely on.
- Reuse existing helpers and APIs. When two implementations serve the same purpose, share the behavior in the module or layer that owns it. Check defaults, side effects, return values, and callers before consolidating. Keep a helper local if its use is local.

## Modules and error handling

- Prefer the documented [`ModuleBase` class style](doc/registration/class-style.md) for new native modules. Use the registration decorators and existing module helpers. Preserve the registration style and public entry points of existing modules unless the task changes them.
- Keep `try` blocks narrow. Catch the expected exception around the operation that can fail when the handler can recover or give a specific user-facing response. Let unexpected failures reach the existing error boundary. The normal watcher handles exceptions from `process_command()`. Check direct calls, pipeline steps, and callbacks for their own error boundaries before removing a handler-wide catch.
- Use a fallback only when it can produce a usable result. If a required dependency cannot initialize, fail at that point and preserve the cause. Avoid empty stand-ins for required components and silent defaults that make a failed operation look successful.
- When replacing an exception, use `raise ... from exc` to retain the cause. If an error is handled locally, log unexpected failures with enough context and traceback to diagnose them. If a recovery attempt also fails, preserve both errors. Let normal cancellation propagate unless the code owns the shutdown boundary.
- Keep existing callers, configuration, and stored data compatible unless the task explicitly changes their contract. Keep fixes focused on the requested behavior.

## Verification

- Start with the documentation for the target API version. Read API internals when the documentation leaves a gap, conflicts with observed behavior, or the task asks for an API review.
- Check the changed behavior through its normal entry point. When a debug instance is available for a command change, invoke the command and verify its actual response. Cover relevant edge and error cases and report which checks ran.
- Run relevant existing tests and lint checks for Python changes. CI uses `python tests/run_tests.py`, `ruff check .`, and `pre-commit run --all-files`. See [CI configuration](.github/workflows/ci.yml) for setup.
