"""Type an ASCII path into the focused field and press Enter."""
import ctypes
import sys
import time

u = ctypes.windll.user32
SHIFT = 0x10
BS = chr(92)


def press(vk, shift=False, d=0.03):
    if shift:
        u.keybd_event(SHIFT, 0, 0, 0)
    u.keybd_event(vk, 0, 0, 0)
    time.sleep(0.015)
    u.keybd_event(vk, 0, 2, 0)
    if shift:
        u.keybd_event(SHIFT, 0, 2, 0)
    time.sleep(d)


def typ(s):
    for ch in s:
        if ch.isalpha():
            press(ord(ch.upper()))
        elif ch.isdigit():
            press(ord(ch))
        elif ch == ".":
            press(0xBE)
        elif ch == BS:
            press(0xDC)
        elif ch == ":":
            press(0xBA, True)
        elif ch == " ":
            press(0x20)


if __name__ == "__main__":
    text = sys.argv[1]
    typ(text)
    time.sleep(0.4)
    u.keybd_event(0x0D, 0, 0, 0)
    u.keybd_event(0x0D, 0, 2, 0)
    time.sleep(0.5)
