# AirGear

Use a Samsung Gear VR Controller (ET-YO324) as a mouse, air mouse or remote for a
computer.

## Install

On Windows, download AirGear-windows.zip from the releases page, unzip it anywhere
and run AirGear.exe. It needs no Python. Put `config.toml` next to the exe to
change the settings; `airgear.log` is written there too.

To run it from source instead, you need Python 3.11 or newer.

    python -m venv .venv
    .venv\Scripts\activate          (Windows)
    source .venv/bin/activate       (macOS, Linux)
    pip install -r requirements.txt

## Set up the controller

To make it pairable, hold Home for a few seconds until its light blinks.
It sleeps when idle, so press a button to wake it before connecting.

**Windows:** pair it in Settings > Bluetooth & devices. It is fine if Windows
shows it as paired but not connected; the app opens the connection itself.

**macOS** (untested): allow your terminal under Privacy & Security > Bluetooth.
The mouse and keyboard output also needs Privacy & Security > Accessibility. macOS shows a
generated UUID instead of the controller's Bluetooth address.

**Linux** (untested): needs BlueZ. In `bluetoothctl`, run `scan on`, then
`pair <address>` and `trust <address>`. If the app cannot find the controller,
run `disconnect <address>` so it starts advertising again.

## Find the controller

    python main.py --scan

Lists nearby devices, plus paired ones on Windows, and marks the controller.

## Use it

    python main.py

Press a button to wake the controller. Ctrl+C stops the app, or Quit in its tray menu.

**Tray icon:** by the clock, coloured like the current profile, with a red centre when
the battery is low. Its menu shows the connection and battery, changes the profile, and
has **Start with Windows**, which then starts the app at login without a console
window. Only one copy runs at a time; a second one says so and stops.

After 3 minutes unused, the app disconnects so that the controller can sleep, which
saves its batteries (two AAAs, rated for about 80 hours of use). The app then leaves it
alone for a minute, or up to 5 if it finds it still awake. After that, press any button
to wake it and the app reconnects by itself. To connect sooner, restart the app.
`idle_minutes` under `[battery]` changes the 3 minutes; 0 turns this off.

What the app shows while connecting and reconnecting is also written, with the time,
to `airgear.log` next to `main.py`.

| | mouse | presentation | media |
|---|---|---|---|
| Slide on the pad | move the cursor | left: next, right: previous | left/right: previous/next track |
| Pad click | left click | next | play/pause |
| Trigger | hold and swipe to scroll | hold: laser pointer | play/pause |
| Back | right click | previous | Alt+Left |
| Hold Back | voice typing (Win+H) | | voice typing |
| Home | Windows/Cmd key | | Windows/Cmd key |
| Volume +/- | volume | next/previous | volume |

**Selecting and dragging:** tap the trigger to hold the left mouse button down, and tap
it again to let go. In between, swipe as often as you like. Sideways swipes stay on one
row; swipe clearly up or down to change it. To fine-tune selected text, click the pad's
edges: left and right change it by a letter, up and down by a line. That uses Shift and
the arrow keys, which a few programs ignore. A click in the centre ends it.

For a short drag you can also keep the pad pressed while moving.

**Air mouse:** in the mouse profile, press the trigger and the pad together, then turn
the controller to move the cursor. The buttons work as before, and holding the trigger
also scrolls when you tilt the controller. Rest a finger on the pad to pause the cursor
while you re-aim. Press the trigger and the pad together again to go back to the touchpad.

If the air mouse drifts by itself, put the controller down for a second: the gyro
recalibrates whenever it lies still.

**Laser pointer:** in the presentation profile, hold the trigger and point the controller
at the screen. A red dot appears at the cursor and follows the controller; the cursor
itself stays put. `[laser]` sets its colour, size and speed. Windows only.

**Voice typing:** hold Back to open Windows' dictation, then speak. Any button can get
an action for holding it, like `back_hold = "cmd+h"`; its normal action then happens when
it is let go quickly.

**Talk mode:** hold Home for a second in the mouse profile. Hold the trigger, speak, and
let go. Dictation starts as soon as you press, and uses the Claude desktop app's own
(Ctrl+D). The words go into Claude, whichever window you are in: from another one, Claude
comes to the front for a moment to start and to stop. Nothing is sent for you. The pad and
other buttons work as in the mouse profile, but the trigger has no drag lock or scrolling,
and there is no air mouse.
Press the top third of the pad to send the message (Enter in Claude); elsewhere it
clicks.
Back deletes the last word (Ctrl+Backspace), and keeps deleting while you hold it.
Windows only.

**Battery:** the level is read when the controller connects and every 5 minutes. Below
15% a red label warns you, at most once an hour. `[battery]` changes the 15%.

Hold Home for a second to change to the next profile, or start with one:

    python main.py --profile presentation

Let go once the profile changes: holding Home for about 4 seconds puts the
controller in pairing mode and erases its pairing, so you would have to remove it
in the Bluetooth settings and pair it again.

A colored label shows the new profile, or "air", for two seconds. `[label]` in the
settings turns it off, and each one has its own `color`.

`switch.profiles` in the settings sets which profiles Home goes through.

On Windows, the app cannot control programs that run as administrator unless it
does too. On Linux, pynput needs X11; Wayland support is limited.

## Change the settings

Copy `config.example.toml` to `config.toml` and edit the copy. It explains every
setting: cursor speed, scrolling, and what each button does in each profile. You
can also add profiles of your own. Restart the app after a change.

## Check the decoding

    python main.py --dump

Prints raw packets with the decoded values below them. Press Ctrl+C to stop and
see how often each button was seen, the touchpad range and the packet rate.
It reconnects by itself if the connection drops.

- `--all` prints every packet instead of about 5 per second
- `--save FILE` also writes every raw packet to a file; it works without `--dump` too
- `--address ADDRESS` picks one controller if you have several

## Tests

    pip install pytest
    python -m pytest

## Build the exe

    pip install pyinstaller
    pyinstaller --noconfirm airgear.spec

The app ends up in `dist\AirGear`.

## Credits

The protocol comes from
[jsyang/gearvr-controller-webbluetooth](https://github.com/jsyang/gearvr-controller-webbluetooth),
[uutzinger/gearVRC](https://github.com/uutzinger/gearVRC) and
[rdady/gear-vr-controller-linux](https://github.com/rdady/gear-vr-controller-linux).

MIT license.
