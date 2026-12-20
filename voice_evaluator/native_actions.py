"""Listen only to the prepared Chrome process. Never read text or the clipboard."""

from contextlib import ExitStack
import ctypes as c
import threading
import time

from .desktop_selectors import CHROME_LABELS
from .live_support import now_ms


_KEY_DOWN = 10
_MOUSE = (1, 2, 3, 4, 25, 26)
_COMMAND = 1 << 20
_LISTEN_ONLY = 1
_P = c.c_void_p
_CALLBACK = c.CFUNCTYPE(_P, _P, c.c_uint32, _P, _P)


class _Point(c.Structure):
    _fields_ = [("x", c.c_double), ("y", c.c_double)]


def _uptime_ns():
    # CGEvent timestamps use Mac system uptime. Python 3.9 monotonic time
    # on Darwin can instead start at interpreter launch.
    return time.clock_gettime_ns(time.CLOCK_UPTIME_RAW)


def _classify(code, modifiers):
    if code in (36, 76):
        return "enter"
    if code in (48, 116, 121, 123, 124, 125, 126):
        return "possible_suggestion"
    if code == 9 and modifiers & _COMMAND:
        return "paste"
    return None


def _lib(name):
    return c.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")


def _bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class _Mac:
    def __init__(self):
        ax, cg, cf = map(_lib, ("ApplicationServices", "CoreGraphics", "CoreFoundation"))
        u, i, b, pp = c.c_uint32, c.c_int, c.c_bool, c.POINTER(_P)
        self.trusted = _bind(ax, "AXIsProcessTrusted", b)
        self.listen = _bind(cg, "CGPreflightListenEventAccess", b)
        self.secure = _bind(_lib("Carbon"), "IsSecureEventInputEnabled", b)
        self.app = _bind(ax, "AXUIElementCreateApplication", _P, i)
        self.timeout = _bind(ax, "AXUIElementSetMessagingTimeout", i, _P, c.c_float)
        self.attr = _bind(ax, "AXUIElementCopyAttributeValue", i, _P, _P, pp)
        self.window = _bind(ax, "_AXUIElementGetWindow", i, _P, c.POINTER(u))
        self.hit = _bind(ax, "AXUIElementCopyElementAtPosition", i, _P, c.c_float, c.c_float, pp)
        self.string = _bind(cf, "CFStringCreateWithCString", _P, _P, c.c_char_p, u)
        self.equal = _bind(cf, "CFEqual", b, _P, _P)
        self.release = _bind(cf, "CFRelease", None, _P)
        self.mode = _P.in_dll(cf, "kCFRunLoopDefaultMode")
        self.loop = _bind(cf, "CFRunLoopGetCurrent", _P)
        self.add = _bind(cf, "CFRunLoopAddSource", None, _P, _P, _P)
        self.remove = _bind(cf, "CFRunLoopRemoveSource", None, _P, _P, _P)
        self.run = _bind(cf, "CFRunLoopRunInMode", i, _P, c.c_double, b)
        self.source = _bind(cf, "CFMachPortCreateRunLoopSource", _P, _P, _P, c.c_long)
        self.invalidate = _bind(cf, "CFMachPortInvalidate", None, _P)
        self.tap = _bind(cg, "CGEventTapCreateForPid", _P, i, u, u, c.c_uint64, _CALLBACK, _P)
        self.enabled = _bind(cg, "CGEventTapIsEnabled", b, _P)
        self.field = _bind(cg, "CGEventGetIntegerValueField", c.c_int64, _P, u)
        self.flags = _bind(cg, "CGEventGetFlags", c.c_uint64, _P)
        self.location = _bind(cg, "CGEventGetLocation", _Point, _P)
        self.timestamp = _bind(cg, "CGEventGetTimestamp", c.c_uint64, _P)

    def own(self, stack, obj):
        if not obj:
            raise RuntimeError("native resource unavailable")
        stack.callback(self.release, obj)
        return obj

    def on_bar(self, app, window_id, point):
        with ExitStack() as stack:
            def string(value):
                return self.own(stack, self.string(None, value.encode(), 0x08000100))

            def attr(node, name):
                result = _P()
                if self.attr(node, string(name), c.byref(result)):
                    return None
                return self.own(stack, result)

            win = attr(app, "AXFocusedWindow")
            number = c.c_uint32()
            if not win or self.window(win, c.byref(number)) or number.value != window_id:
                return None
            if point is None:
                node = attr(app, "AXFocusedUIElement")
            else:
                node = _P()
                if self.hit(app, point.x, point.y, c.byref(node)):
                    return None
                self.own(stack, node)
            if not node:
                return None
            field_window = attr(node, "AXWindow")
            if not field_window or not self.equal(win, field_window):
                return None
            role = attr(node, "AXRole")
            if not role or not self.equal(role, string("AXTextField")):
                return False
            if not any(value and self.equal(value, string(label.capitalize()))
                       for value in (attr(node, "AXTitle"), attr(node, "AXDescription"))
                       for label in CHROME_LABELS):
                return False
            # Reject a same-named HTML input in the page.
            for _ in range(12):
                node = attr(node, "AXParent")
                role = attr(node, "AXRole") if node else None
                if not role:
                    return None
                if self.equal(role, string("AXToolbar")):
                    return True
                if self.equal(role, string("AXWebArea")):
                    return False
            return None


class NativeActions:
    def __init__(self, pid, window_id):
        self.pid, self.window_id = pid, window_id
        self._ready, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._start = self._end = self._reason = self._result = None
        self._events = []

    def _gap(self, reason):
        self._reason = self._reason or reason

    def start(self):
        if self._thread.ident is None and not self._stop.is_set():
            self._thread.start()
            if not self._ready.wait(1):
                self._gap("native action startup timeout")
                self._stop.set()
        return self

    @property
    def ready(self):
        return self._start is not None and self._reason is None and not self._stop.is_set()

    def finish(self):
        if self._result is None:
            self._stop.set()
            if self._thread.ident is not None:
                self._thread.join(0.5)
            if self._thread.is_alive() or self._end is None:
                self._gap("native action coverage incomplete")
            self._result = dict(start_ms=self._start, end_ms=self._end, complete=self._reason is None,
                                reason=self._reason, events=self._events.copy())
        return self._result

    def _observe(self, mac, app, event_type, event):
        if event_type not in (_KEY_DOWN, *_MOUSE) or not event:
            self._gap("event tap interrupted")
            self._stop.set()
            return
        if self._start is None:
            return
        pointer = event_type in _MOUSE
        kind = "possible_suggestion" if pointer else _classify(mac.field(event, 9), mac.flags(event))
        if kind is None:
            return
        event_ns = mac.timestamp(event)
        delay = _uptime_ns() - event_ns
        if not 0 <= delay <= 100_000_000:
            self._gap("native event timestamp uncertain")
            return
        at = now_ms() - delay / 1_000_000
        confirmed = mac.on_bar(app, self.window_id, mac.location(event) if pointer else None)
        if confirmed is None or (not pointer and not confirmed):
            self._gap("address bar scope unconfirmed")
            return
        if pointer and confirmed:
            kind = "bar_click"
        self._events.append({"time_ms": at, "kind": kind})

    def _run(self):
        try:
            if any(type(n) is not int or not 0 < n < 2**31 for n in (self.pid, self.window_id)):
                self._gap("invalid Chrome identity")
                return
            mac = _Mac()
            if not mac.trusted() or not mac.listen():
                self._gap("runner lacks Accessibility or Input Monitoring")
                return
            with ExitStack() as stack:
                app = mac.own(stack, mac.app(self.pid))
                if mac.timeout(app, 0.05):
                    self._gap("cannot bound accessibility reads")
                    return

                @_CALLBACK
                def receive(proxy, event_type, event, context):
                    try:
                        self._observe(mac, app, event_type, event)
                    except Exception:
                        self._gap("event observation failed")
                    return event

                taps = []
                # macOS can silently strip keys from a combined tap mask.
                for mask in (1 << _KEY_DOWN, sum(1 << n for n in _MOUSE)):
                    tap = mac.own(stack, mac.tap(self.pid, 0, _LISTEN_ONLY, mask, receive, None))
                    stack.callback(mac.invalidate, tap)
                    source = mac.own(stack, mac.source(None, tap, 0))
                    mac.add(mac.loop(), source, mac.mode)
                    stack.callback(mac.remove, mac.loop(), source, mac.mode)
                    taps.append(tap)
                while True:
                    if mac.secure() or not all(mac.enabled(t) for t in taps):
                        self._gap("secure input or disabled event tap")
                        break
                    if self._stop.is_set():
                        break
                    if self._start is None:
                        self._start = now_ms()
                        self._ready.set()
                    if mac.run(mac.mode, 0.04, False) != 3:  # kCFRunLoopRunTimedOut
                        self._gap("event loop interrupted")
                        break
                self._end = now_ms()
        except Exception:
            self._gap("native action monitor unavailable")
        finally:
            self._ready.set()
