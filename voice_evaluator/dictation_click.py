"""macOS mouse activation for a verified composer button. No permission prompts."""

import ctypes as c


class Point(c.Structure):
    _fields_ = [("x", c.c_double), ("y", c.c_double)]


def native_click_available():
    """Check the invoking process separately from the signed helper."""
    ax = c.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    ax.AXIsProcessTrusted.restype = cg.CGPreflightPostEventAccess.restype = c.c_bool
    return ax.AXIsProcessTrusted() and cg.CGPreflightPostEventAccess()


def click_dictate(pid, bounds, label):
    from contextlib import ExitStack

    if label not in (b"Dictate", b"Cancel dictation", b"Stop dictation", b"Send"):
        raise ValueError("Unsupported composer action.")
    ax = c.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    ptr = c.c_void_p

    def bind(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
        return fn

    if not native_click_available():
        raise PermissionError("Native Dictate click requires existing Accessibility access.")
    release = bind(cf, "CFRelease", None, ptr)
    system = bind(ax, "AXUIElementCreateSystemWide", ptr)
    hit = bind(ax, "AXUIElementCopyElementAtPosition", c.c_int, ptr, c.c_float, c.c_float, c.POINTER(ptr))
    owner = bind(ax, "AXUIElementGetPid", c.c_int, ptr, c.POINTER(c.c_int))
    attr = bind(ax, "AXUIElementCopyAttributeValue", c.c_int, ptr, ptr, c.POINTER(ptr))
    string = bind(cf, "CFStringCreateWithCString", ptr, ptr, c.c_char_p, c.c_uint32)
    equal = bind(cf, "CFEqual", c.c_bool, ptr, ptr)
    mouse = bind(cg, "CGEventCreateMouseEvent", ptr, ptr, c.c_uint32, Point, c.c_uint32)
    post = bind(cg, "CGEventPost", None, c.c_uint32, ptr)
    field = bind(cg, "CGEventSetIntegerValueField", None, ptr, c.c_uint32, c.c_int64)
    point = Point(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
    with ExitStack() as stack:
        def keep(obj):
            if not obj:
                raise ValueError("Missing native click resource.")
            stack.callback(release, obj)
            return obj

        def matches(key, expected):
            output = ptr()
            if attr(element, keep(string(None, key, 0x08000100)), c.byref(output)):
                return False
            return equal(keep(output), keep(string(None, expected, 0x08000100)))

        element, process = ptr(), c.c_int()
        if hit(keep(system()), point.x, point.y, c.byref(element)):
            raise ValueError("No accessible button at the intended Dictate position.")
        if owner(keep(element), c.byref(process)) or process.value != int(pid):
            raise ValueError("Dictate position is obscured by another application.")
        if not matches(b"AXRole", b"AXButton") or not any(
                matches(key, label) for key in (b"AXTitle", b"AXDescription")):
            raise ValueError("The visible button no longer matches the requested composer action.")
        down, up = [keep(mouse(None, kind, point, 0)) for kind in (1, 2)]
        field(down, 1, 1)
        field(up, 1, 1)
        post(0, down)
        post(0, up)
