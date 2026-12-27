import pytest

from gearvr import config


def load(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return config.load(path)


def test_user_file_only_changes_what_it_mentions(tmp_path):
    settings = load(tmp_path, '[pointer]\nsensitivity = 3\n[profiles.mouse]\nback = "alt+left"\n')
    assert settings["pointer"]["sensitivity"] == 3
    assert settings["pointer"]["deadzone"] == 2
    assert settings["profiles"]["mouse"]["back"] == "alt+left"
    assert settings["profiles"]["mouse"]["touchpad"] == "mouse:left"


def test_new_profile(tmp_path):
    settings = load(tmp_path, 'profile = "game"\n[profiles.game]\ntrigger = "a"\n')
    assert settings["profiles"]["game"] == {
        "pad": "pointer", "color": "#555555", "trigger": "a"
    }


@pytest.mark.parametrize("text, message", [
    ("[pointer]\nsensitivty = 3", "pointer.sensitivty"),
    ('[pointer]\nsensitivity = "3"', "wrong type"),
    ("[pointer]\nsensitivity = true", "wrong type"),
    ("[scroll]\nreverse = 1", "wrong type"),
    ('[scroll]\nmethod = "ring"', "scroll.method"),
    ("[scroll]\nedge_degrees = 0", "edge_degrees"),
    ('profile = "nope"', "nope"),
    ('[switch]\nprofiles = ["mouse", "nope"]', "switch.profiles"),
    ("[switch]\nprofiles = []", "switch.profiles"),
    ('[profiles.mouse]\ntriger = "a"', "triger"),
    ("[profiles.mouse]\ntrigger = 1", "quotes"),
    ('[profiles.mouse]\ncolor = "blue"', "profiles.mouse.color"),
    ('[air]\ncolor = "green"', "air.color"),
    ('[profiles.mouse]\nhome_hold = "a"', "changes the profile"),
    ("[battery]\nwarn_below = 120", "battery.warn_below"),
    ("[battery]\nidle_minutes = -1", "battery.idle_minutes"),
    ('[laser]\ncolor = "red"', "laser.color"),
    ("pointer = 3", "wrong type"),
    ("not toml", "config.toml"),
])
def test_mistakes_are_explained(tmp_path, text, message):
    with pytest.raises(config.ConfigError, match=message):
        load(tmp_path, text)
