"""Start one of the app's helper windows (label, laser) as a process of its own."""

import sys


def command(module: str, *args: str) -> list[str]:
    """Inside the built exe there is no "python -m", so the exe starts the helper itself."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--child", module, *args]
    return [sys.executable, "-m", module, *args]


def run(module: str, args: list[str]) -> None:
    """The exe's side of command()."""
    if module == "gearvr.label":
        from gearvr import label
        label.main(args)
    elif module == "gearvr.laser":
        from gearvr import laser
        laser.main(args)
    else:
        raise SystemExit(f"unknown helper {module!r}")
