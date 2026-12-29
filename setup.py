from setuptools import find_packages, setup

found = find_packages(
    include=["core*", "core_inline*", "utils*", "modules*"],
    exclude=[
        "tests*",
        "downloads*",
        "logs*",
        "img*",
        "data*",
        "debugger*",
        "gemini_data*",
        "modules_loaded*",
        "tmp*",
    ],
)

setup(
    packages=[f"mcub_fork.{pkg}" for pkg in found],
    package_dir={
        "mcub_fork.core": "core",
        "mcub_fork.core_inline": "core_inline",
        "mcub_fork.utils": "utils",
        "mcub_fork.modules": "modules",
    },
)