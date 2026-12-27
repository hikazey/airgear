"""Load the settings: the user's file on top of config.example.toml."""

import re
import tomllib
from pathlib import Path

from .decode import BUTTONS

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"

SWIPES = ("swipe_left", "swipe_right", "swipe_up", "swipe_down")
HOLDS = tuple(f"{name}_hold" for name in BUTTONS)
CHOICES = {"pad": ("pointer", "swipe", "none"), "method": ("edge", "hold", "off")}


class ConfigError(Exception):
    pass


def load(path: Path | None) -> dict:
    config = _read(EXAMPLE)
    if path:
        _merge(config, _read(path), "")
    _check(config)
    return config


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e


def _merge(base: dict, extra: dict, where: str) -> None:
    """Copy extra into base, rejecting misspelled names and wrong types."""
    for key, value in extra.items():
        name = f"{where}{key}"
        if where == "profiles." and isinstance(value, dict):
            base.setdefault(key, {"pad": "pointer", "color": "#555555"}).update(value)
            continue
        if key not in base:
            raise ConfigError(f"unknown setting {name}")
        old = base[key]
        number = isinstance(old, (int, float)) and not isinstance(old, bool)
        if isinstance(value, bool) or not number:
            valid = type(value) is type(old)
        else:
            valid = isinstance(value, (int, float))
        if not valid:
            raise ConfigError(f"{name} has the wrong type: {value!r}")
        if isinstance(value, dict):
            _merge(old, value, f"{name}.")
        else:
            base[key] = value


def _check(config: dict) -> None:
    def choice(name: str, value, allowed) -> None:
        if value not in allowed:
            raise ConfigError(f"{name} is {value!r}, expected one of: {', '.join(allowed)}")

    def color(name: str, value: str) -> None:
        if not re.fullmatch("#[0-9a-fA-F]{6}", value):
            raise ConfigError(f'{name} must look like "#2f6fde"')

    color("air.color", config["air"]["color"])
    color("laser.color", config["laser"]["color"])
    if not 0 <= config["battery"]["warn_below"] <= 100:
        raise ConfigError("battery.warn_below must be between 0 and 100")
    if config["battery"]["idle_minutes"] < 0:
        raise ConfigError("battery.idle_minutes must be 0 or more")
    color("drag.color", config["drag"]["color"])
    choice("drag.button", config["drag"]["button"], (*BUTTONS, "none"))
    choice("profile", config["profile"], config["profiles"])
    choice("switch.button", config["switch"]["button"], (*BUTTONS, "none"))
    if not config["switch"]["profiles"]:
        raise ConfigError("switch.profiles is empty")
    for name in config["switch"]["profiles"]:
        choice("a name in switch.profiles", name, list(config["profiles"]))
    choice("scroll.method", config["scroll"]["method"], CHOICES["method"])
    choice("scroll.hold_button", config["scroll"]["hold_button"], BUTTONS)
    for section, name in (("scroll", "edge_degrees"), ("scroll", "hold_distance"),
                          ("air", "scroll_degrees")):
        if config[section][name] <= 0:
            raise ConfigError(f"{section}.{name} must be more than 0")
    for profile, settings in config["profiles"].items():
        for key, value in settings.items():
            choice(f"a setting in profiles.{profile}", key,
                   ("pad", "color", *BUTTONS, *SWIPES, *HOLDS))
            if key == f"{config['switch']['button']}_hold":
                raise ConfigError(f"profiles.{profile}.{key}: holding that button already "
                                  "changes the profile, see [switch]")
            if not isinstance(value, str):
                raise ConfigError(f"profiles.{profile}.{key} must be text in quotes")
        choice(f"profiles.{profile}.pad", settings["pad"], CHOICES["pad"])
        color(f"profiles.{profile}.color", settings["color"])
