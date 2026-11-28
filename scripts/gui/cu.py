"""Tiny Windows UI automation helper (mouse/keyboard via user32)."""
import ctypes
import sys
import time

u = ctypes.windll.user32

VK = {
    "esc": 0x1B, "enter": 0x0D, "tab": 0x09, "space": 0x20, "back": 0x08,
    "del": 0x2E, "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def focus(hwnd: int) -> None:
    u.SetForegroundWindow(hwnd)
    time.sleep(0.15)


def move(x: int, y: int) -> None:
    u.SetCursorPos(int(x), int(y))
    time.sleep(0.05)


def click(x: int, y: int, wait: float = 0.35) -> None:
    move(x, y)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.03)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(wait)


def dclick(x: int, y: int, wait: float = 0.5) -> None:
    move(x, y)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.04)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(wait)


def rclick(x: int, y: int, wait: float = 0.6) -> None:
    move(x, y)
    u.mouse_event(0x0008, 0, 0, 0, 0)
    time.sleep(0.03)
    u.mouse_event(0x0010, 0, 0, 0, 0)
    time.sleep(wait)


def drag(x1: int, y1: int, x2: int, y2: int, steps: int = 12, wait: float = 0.4) -> None:
    move(x1, y1)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.12)
    for i in range(1, steps + 1):
        move(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
        time.sleep(0.02)
    time.sleep(0.08)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(wait)


def wheel(x: int, y: int, notches: int, wait: float = 0.3) -> None:
    move(x, y)
    step = 120 if notches > 0 else -120
    for _ in range(abs(notches)):
        u.mouse_event(0x0800, 0, 0, step, 0)
        time.sleep(0.02)
    time.sleep(wait)


def key(name: str, wait: float = 0.25) -> None:
    vk = VK[name.lower()] if name.lower() in VK else ord(name.upper())
    u.keybd_event(vk, 0, 0, 0)
    time.sleep(0.02)
    u.keybd_event(vk, 0, 2, 0)
    time.sleep(wait)


def combo(*names: str, wait: float = 0.3) -> None:
    vks = [VK[n.lower()] if n.lower() in VK else ord(n.upper()) for n in names]
    for vk in vks:
        u.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
    for vk in reversed(vks):
        u.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)
    time.sleep(wait)


def text(s: str, wait: float = 0.3) -> None:
    import ctypes.wintypes as wt

    for ch in s:
        buf = ctypes.create_unicode_buffer(ch)
        u.SendMessageW(u.GetForegroundWindow(), 0x0102, 1, ctypes.byref(buf))
        time.sleep(0.03)
    time.sleep(wait)


if __name__ == "__main__":
    cmd = sys.argv[1]
    args = sys.argv[2:]
    if cmd == "focus":
        focus(int(args[0]))
    elif cmd == "click":
        click(int(args[0]), int(args[1]))
    elif cmd == "dclick":
        dclick(int(args[0]), int(args[1]))
    elif cmd == "rclick":
        rclick(int(args[0]), int(args[1]))
    elif cmd == "drag":
        drag(int(args[0]), int(args[1]), int(args[2]), int(args[3]))
    elif cmd == "wheel":
        wheel(int(args[0]), int(args[1]), int(args[2]))
    elif cmd == "key":
        key(args[0])
    elif cmd == "combo":
        combo(*args)
    elif cmd == "text":
        text(args[0])
    elif cmd == "script":
        exec(args[0])
