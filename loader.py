"""Downloads data.txt from GitHub Pages and runs the app. The last good copy is cached for offline use."""
import base64, json, os, sys, time, traceback, urllib.request, zlib
# Everything lan_messenger.py imports must be listed here so PyInstaller puts it in the exe.
import colorsys, hashlib, hmac, io, queue, secrets, shutil, socket, sqlite3, struct, subprocess, threading, uuid
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog, messagebox, font
from PIL import Image, ImageTk, ImageGrab, ImageDraw
if sys.platform.startswith("win"):
    import ctypes, ctypes.wintypes, winreg, winsound

CODE_URL = "https://timeofficetimeoffice35-gif.github.io/Btaoo/data.txt"
CACHE = os.path.join(os.path.expanduser("~"), ".lan_messenger", "data.cache")


def unpack(text):
    return json.loads(zlib.decompress(base64.b64decode(text)).decode("utf-8"))


def fetch():
    try:
        req = urllib.request.Request(f"{CODE_URL}?t={int(time.time())}", headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=8) as r:
            text = r.read().decode("ascii")
        code = unpack(text)  # reject broken downloads before caching
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w") as f:
            f.write(text)
        return code
    except Exception:
        if not os.path.isfile(CACHE):
            raise RuntimeError("Could not download the app. Connect to the internet and open it again.")
        with open(CACHE) as f:
            return unpack(f.read())


def main():
    code = fetch()
    if "__disabled__" in code:
        raise RuntimeError("This app has been disabled by the administrator.")
    g = {"__name__": "__main__", "__file__": os.path.abspath(__file__)}
    exec(compile(code["lan_messenger.py"], "lan_messenger.py", "exec"), g)


if __name__ == "__main__":
    if "--make-icon" in sys.argv:  # used only by the build; errors go to the build log
        main()
    else:
        try:
            main()
        except Exception as e:
            traceback.print_exc()
            tk.Tk().withdraw()
            messagebox.showerror("BTAOo", str(e))
