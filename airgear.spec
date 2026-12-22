# Build the Windows app:  .venv\Scripts\pyinstaller airgear.spec
# The result is the folder dist\AirGear, with AirGear.exe in it.
from PyInstaller.utils.hooks import collect_submodules

hidden = [
    *collect_submodules("bleak.backends.winrt"),
    *collect_submodules("winrt"),
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "pystray._win32",
]

a = Analysis(
    ["main.py"],
    datas=[("config.example.toml", "."), ("README.md", "."), ("LICENSE", ".")],
    hiddenimports=hidden,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="AirGear",
    icon="assets/airgear.ico",
    console=False,  # a tray app; its messages go to airgear.log
)
coll = COLLECT(exe, a.binaries, a.datas, name="AirGear")
