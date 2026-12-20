# Bundled after the fixed native bindings. No imports from the checkout.
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys


def save(name, data):
    with (directory / name).open("x", encoding="utf-8") as out:
        json.dump(data, out)


def check_profile(pid, window_id):
    command = subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", "args="], text=True, timeout=2)
    root = Path.cwd() / ".cache/browser-address-live"
    profile = re.escape(str(root)) + r"/codex-voice-address-\d{8}-\d{6}-[a-f0-9]{8}/chrome "
    if not re.search(" --user-data-dir=" + profile, command) or "--remote-debugging-address=127.0.0.1" not in command:
        raise ValueError("Not the dedicated Chrome profile.")
    mac = _Mac()
    with ExitStack() as stack:
        app = mac.own(stack, mac.app(pid))
        attr = mac.own(stack, mac.string(None, b"AXMainWindow", 0x08000100))
        window, number = _P(), c.c_uint32()
        if mac.attr(app, attr, c.byref(window)) or mac.window(mac.own(stack, window), c.byref(number)):
            raise ValueError("Cannot bind Chrome window.")
        if number.value != window_id:
            raise ValueError("Chrome window identity changed.")
        if mode == "restore":
            ax, cf = _lib("ApplicationServices"), _lib("CoreFoundation")
            set_attr = _bind(ax, "AXUIElementSetAttributeValue", c.c_int, _P, _P, _P)
            key = mac.own(stack, mac.string(None, b"AXMinimized", 0x08000100))
            if set_attr(window, key, _P.in_dll(cf, "kCFBooleanFalse")):
                raise ValueError("Cannot restore the test window.")


def run():
    pid = int(sys.argv[3])
    if mode == "click":
        label = sys.argv[4].encode()
        x, y, w, h, expires = map(float, sys.argv[5:])
        if not all(map(math.isfinite, (x, y, w, h, expires))) or not (0 < w <= 160 and 0 < h <= 120):
            raise ValueError("Invalid button bounds.")
        if not 0 < expires - now_ms() <= 3000:
            raise ValueError("Expired button selection.")
        click_dictate(pid, dict(x=x, y=y, width=w, height=h), label)
        return {"clicked": True}

    window_id = int(sys.argv[4])
    check_profile(pid, window_id)
    if mode == "restore":
        return {"restored": True}
    monitor = NativeActions(pid, window_id).start()
    try:
        save("ready.json", {"ready": monitor.ready})
        until = time.monotonic() + 75
        while monitor.ready and time.monotonic() < until and directory.is_dir() and not (directory / "stop").exists():
            time.sleep(.04)
    finally:
        result = monitor.finish()
    return result


mode, directory = sys.argv[1], Path(sys.argv[2])
try:
    save("result.json", run())
except Exception as error:
    save("result.json", {"error": str(error)})
