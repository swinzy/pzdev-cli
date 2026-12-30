"""Sends mouse and keyboard input to the virtual desktop.

rfb.py ACTION...   move:X,Y  click:X,Y  rclick:X,Y  text:STRING  key:NAME  down:NAME  up:NAME  wait:SECONDS
"""
import os, socket, struct, sys, time
KEYS = {"Shift": 0xffe1, "Ctrl": 0xffe3, "Alt": 0xffe9, "Tab": 0xff09, "Return": 0xff0d, "Escape": 0xff1b, "Space": 0x20,
        "BackSpace": 0xff08, "Delete": 0xffff, "Up": 0xff52, "Down": 0xff54, "Left": 0xff51, "Right": 0xff53,
        **{f"F{n}": 0xffbd + n for n in range(1, 13)}}
s = socket.socket(socket.AF_UNIX)
s.connect(os.environ["XDG_RUNTIME_DIR"] + "/vnc.sock")
def read(n):
    data = b""
    while len(data) < n:
        part = s.recv(n - len(data))
        if not part: sys.exit("VNC connection closed")
        data += part
    return data
read(12); s.sendall(b"RFB 003.008\n")
types = read(read(1)[0])
if 1 not in types: sys.exit(f"no password-free access, types {list(types)}")
s.sendall(b"\x01")
if struct.unpack(">I", read(4))[0]: sys.exit("VNC refused")
s.sendall(b"\x01")
w, h = struct.unpack(">HH", read(4)); read(16); read(struct.unpack(">I", read(4))[0])
def pointer(x, y, buttons=0): s.sendall(struct.pack(">BBHH", 5, buttons, x, y)); time.sleep(.08)
def key(sym, down): s.sendall(struct.pack(">BBHI", 4, down, 0, sym)); time.sleep(.04)
def sym(name): return KEYS.get(name) or ord(name)
for action in sys.argv[1:]:
    kind, _, value = action.partition(":")
    if kind in ("move", "click", "rclick"):
        x, y = map(int, value.split(","))
        pointer(x, y)
        if kind != "move": pointer(x, y, 1 if kind == "click" else 4); pointer(x, y)
    elif kind == "text":
        for c in value: key(ord(c), 1); key(ord(c), 0)
    elif kind == "key": key(sym(value), 1); time.sleep(.06); key(sym(value), 0)  # the game looks once per frame
    elif kind in ("down", "up"): key(sym(value), kind == "down")
    elif kind == "wait": time.sleep(float(value))
    else: sys.exit(f"unknown action {action}")
time.sleep(.2)
