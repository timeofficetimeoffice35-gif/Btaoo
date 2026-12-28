"""
BTAOo  (LAN messenger: peer-to-peer + Super Admin approval)
-----------------------------------------------------------
Install:   pip install pillow
Run:       python lan_messenger.py
Make .ico: python lan_messenger.py --make-icon

Run the PC that will be the Super Admin first, then the others.
No PC joins the messenger without the admin's approval.
"""
import colorsys
import hashlib
import hmac
import io
import json
import os
import queue
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import traceback
import uuid
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog, messagebox
from tkinter import font as tkfont

from PIL import Image, ImageTk, ImageGrab, ImageDraw

try:  # Correct screen scaling / inches on Windows
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

# ------------------------------------------------------------ settings
APP_NAME = "BTAOo"                # <- app name shown everywhere (change here to rename)
PRIMARY = "#123c8c"               # main brand colour
PRIMARY_DARK = "#0b2a66"
ACCENT = "#19c37d"
BG = "#eef1f7"
BODY_PT = 12                      # chat text size (bigger = easier to read)
HEAD_PT = 11                      # sender name / time size
DOCK_INCHES = 2.5                 # window width (docked on the right side of the screen)
CHECKBOX_NEEDS_PASSWORD = True    # If True, changing the auto-open checkbox also asks for the password
DISCOVERY_PORT = 50500
ADMIN_PORT = 50501
PEER_TIMEOUT = 15   # was 9s; too tight for Wi-Fi, caused peers to look "offline" after one lost beacon
MAX_FILE = 500 * 1024 * 1024

APP_DIR = os.path.join(os.path.expanduser("~"), ".lan_messenger")
RECV_DIR = os.path.join(APP_DIR, "received")
CFG_FILE = os.path.join(APP_DIR, "config.json")
DB_FILE = os.path.join(APP_DIR, "history.db")
LOG_FILE = os.path.join(APP_DIR, "error.log")
os.makedirs(RECV_DIR, exist_ok=True)

FONT_PREF = ["Segoe UI", "Arial", "Times New Roman", "Courier New", "Georgia", "Verdana",
             "Comic Sans MS", "Trebuchet MS", "Tahoma", "Calibri", "Consolas", "Cambria",
             "Palatino Linotype", "Book Antiqua", "Century Gothic", "Lucida Console",
             "Candara", "Constantia", "Corbel", "Franklin Gothic Medium"]
COLORS = ["#1a4fa0", "#0b7a3b", "#b5179e", "#d35400", "#6a1b9a", "#00838f",
          "#c62828", "#5d4037", "#2e7d32", "#ad1457", "#283593", "#ef6c00"]


# -------------------------------------------------------------------- icon
def make_icon(size=256):
    """Draw the BTAOo app icon (no external file needed)."""
    S = 1024
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    c1, c2 = (18, 60, 140), (25, 195, 125)
    for y in range(S):
        t = y / (S - 1)
        gd.line([(0, y), (S, y)], fill=tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=230, fill=255)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    im.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(im)
    # back bubble (soft)
    d.rounded_rectangle([420, 190, 880, 520], radius=110, fill=(255, 255, 255, 110))
    d.polygon([(780, 500), (850, 600), (700, 520)], fill=(255, 255, 255, 110))
    # main bubble
    d.rounded_rectangle([140, 330, 740, 760], radius=130, fill=(255, 255, 255, 255))
    d.polygon([(220, 740), (170, 880), (350, 760)], fill=(255, 255, 255, 255))
    # typing dots
    for cx in (290, 440, 590):
        d.ellipse([cx - 42, 545 - 42, cx + 42, 545 + 42], fill=(18, 60, 140, 255))
    return im.resize((size, size), Image.LANCZOS)


def write_ico(path="btaoo.ico"):
    make_icon(256).save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


# ----------------------------------------------------------------- helpers
def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def open_path(path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        messagebox.showerror("Error", str(e))


def save_unique(filename, data):
    filename = os.path.basename(filename) or "file"
    base, ext = os.path.splitext(filename)
    path = os.path.join(RECV_DIR, filename)
    n = 1
    while os.path.exists(path):
        path = os.path.join(RECV_DIR, f"{base}_{n}{ext}")
        n += 1
    with open(path, "wb") as f:
        f.write(data)
    return path


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def recvn(conn, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(min(1 << 16, n - len(buf)))
        if not chunk:
            raise ConnectionError("closed")
        buf.extend(chunk)
    return bytes(buf)


def send_frame(sock, header, payload=b""):
    h = json.dumps(header).encode()
    sock.sendall(struct.pack("!IQ", len(h), len(payload)) + h)
    if payload:
        sock.sendall(payload)


def recv_header(sock):
    hl, pl = struct.unpack("!IQ", recvn(sock, 12))
    if hl > 4 * 1024 * 1024 or pl > MAX_FILE + 1024:
        raise ValueError("too big")
    return json.loads(recvn(sock, hl)), pl


def discard(sock, n):
    """Read and throw away n bytes without keeping them in memory."""
    while n > 0:
        chunk = sock.recv(min(1 << 16, n))
        if not chunk:
            raise ConnectionError("closed")
        n -= len(chunk)


def recv_frame(sock):
    header, pl = recv_header(sock)
    payload = recvn(sock, pl) if pl else b""
    return header, payload


def work_area(root):
    """Usable screen area (without the taskbar): x, y, w, h"""
    try:
        from ctypes import wintypes
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def set_autostart(on):
    if not sys.platform.startswith("win"):
        return
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        if on:
            if getattr(sys, "frozen", False):          # running as a built .exe
                cmd = f'"{sys.executable}"'
            else:
                exe = sys.executable
                pyw = exe.replace("python.exe", "pythonw.exe")
                if os.path.exists(pyw):
                    exe = pyw
                cmd = f'"{exe}" "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
            try:
                winreg.DeleteValue(k, "LANMessenger")      # old name
            except FileNotFoundError:
                pass
        else:
            for nm in (APP_NAME, "LANMessenger"):
                try:
                    winreg.DeleteValue(k, nm)
                except FileNotFoundError:
                    pass
        winreg.CloseKey(k)
    except Exception as e:
        log(f"autostart: {e}")


# ---------------------------------------------------------------- password
def derive(pw, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt_hex), 100000).hex()


def make_pw(pw):
    salt = secrets.token_hex(16)
    return {"salt": salt, "hash": derive(pw, salt)}


def check_pw(pw, info):
    return bool(info) and hmac.compare_digest(derive(pw, info["salt"]), info["hash"])


def verify_install(admin_ip, password):
    """Client install: verify the password online with the admin PC (challenge-response)."""
    with socket.create_connection((admin_ip, ADMIN_PORT), timeout=6) as s:
        s.settimeout(10)
        send_frame(s, {"type": "hello_install"})
        h, _ = recv_frame(s)
        key = derive(password, h["salt"])
        proof = hmac.new(bytes.fromhex(key), bytes.fromhex(h["nonce"]), "sha256").hexdigest()
        send_frame(s, {"type": "proof", "proof": proof})
        r, _ = recv_frame(s)
    return bool(r.get("ok")), {"salt": h["salt"], "hash": key}


# ----------------------------------------------------------------- network
class Net:
    def __init__(self, me_id, me_name, role, admin_ip, q):
        self.me_id, self.me_name, self.role, self.admin_ip, self.q = me_id, me_name, role, admin_ip, q
        self.peers = {}
        self.approved = {}
        self.pw_cb = lambda: None
        self.lock = threading.Lock()
        self.tries = {}   # ip -> (count, first attempt time)
        self.my_ips = self.detect_ips()
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("", ADMIN_PORT if role == "admin" else 0))
        self.srv.listen(50)
        self.port = self.srv.getsockname()[1]
        for fn in (self.accept_loop, self.beacon_loop, self.listen_loop):
            threading.Thread(target=fn, daemon=True).start()

    def detect_ips(self):
        ips = set()
        try:
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not ip.startswith("127."):
                    ips.add(ip)
        except OSError:
            pass
        for target in (self.admin_ip, "10.255.255.255"):
            if not target:
                continue
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect((target, 9))
                ips.add(s.getsockname()[0])
                s.close()
                break
            except OSError:
                pass
        return ips

    @property
    def primary_ip(self):
        return sorted(self.my_ips)[0] if self.my_ips else "?"

    def allowed(self, ip):
        return (ip.startswith("127.") or ip in self.my_ips or ip in self.approved
                or (self.role != "admin" and ip == self.admin_ip))

    # --- discovery
    def broadcast_addrs(self):
        addrs = {"255.255.255.255"}
        for ip in self.my_ips:
            addrs.add(ip.rsplit(".", 1)[0] + ".255")
        return addrs

    def beacon_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        tick = 0
        while True:
            msg = json.dumps({"app": "lanmsg", "id": self.me_id, "name": self.me_name,
                              "port": self.port, "role": self.role}).encode()
            for a in self.broadcast_addrs():
                try:
                    s.sendto(msg, (a, DISCOVERY_PORT))
                except OSError:
                    pass
            tick += 1
            if tick % 10 == 0:
                # Re-detect our own IP every ~30s: if this PC itself changed network
                # (Wi-Fi reconnect, new DHCP lease, docked/undocked), the stale address
                # used to make this machine fail its own "is this ip mine/admin" checks.
                fresh = self.detect_ips()
                if fresh and fresh != self.my_ips:
                    self.my_ips = fresh
            now, changed = time.time(), False
            with self.lock:
                for pid in list(self.peers):
                    if now - self.peers[pid]["last"] > PEER_TIMEOUT:
                        del self.peers[pid]
                        changed = True
            if changed:
                self.q.put(("peers",))
            time.sleep(3)

    def listen_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("", DISCOVERY_PORT))
        except OSError:
            return
        while True:
            try:
                data, addr = s.recvfrom(2048)
                d = json.loads(data)
                if d.get("app") != "lanmsg" or d["id"] == self.me_id:
                    continue
            except Exception:
                continue
            with self.lock:
                old = self.peers.get(d["id"])
                new = old is None or old["name"] != d["name"] or old["ip"] != addr[0]
                if old and old["ip"] != addr[0] and old["ip"] in self.approved:
                    # This device's IP changed (new DHCP lease, Wi-Fi roam, sleep/wake, etc.).
                    # The old build kept the approval under the old IP, so a previously
                    # approved contact would silently stop being able to deliver messages
                    # the moment their address changed. Carry the approval over to the
                    # new address so delivery keeps working without re-approving them.
                    self.approved[addr[0]] = self.approved.pop(old["ip"])
                    self.q.put(("ip_migrated", old["ip"], addr[0]))
                self.peers[d["id"]] = {"name": d["name"], "ip": addr[0], "port": d["port"],
                                       "role": d.get("role", "user"), "last": time.time()}
            if new:
                self.q.put(("peers",))

    # --- messages
    def accept_loop(self):
        while True:
            try:
                conn, _ = self.srv.accept()
                threading.Thread(target=self.handle, args=(conn,), daemon=True).start()
            except OSError:
                return

    def handle(self, conn):
        try:
            conn.settimeout(30)
            with conn:
                ip = conn.getpeername()[0]
                h, pl = recv_header(conn)
                t = h.get("type")
                if t in ("hello_install", "sync") and pl:
                    return
                if t == "hello_install":
                    if self.role == "admin":
                        self.install_challenge(conn)
                    return
                if t == "sync":
                    if self.role != "admin" and ip == self.admin_ip:
                        self.q.put(("sync", h))
                    return
                if self.allowed(ip):
                    payload = recvn(conn, pl) if pl else b""
                    self.q.put(("msg", h, payload, ip))
                    try:
                        send_frame(conn, {"ok": True})
                    except OSError:
                        pass
                else:
                    discard(conn, pl)
                    log(f"dropped incoming {t!r} from {ip} (not approved)")
                    try:
                        send_frame(conn, {"ok": False, "reason": "not_approved"})
                    except OSError:
                        pass
        except Exception:
            log(traceback.format_exc())

    def install_challenge(self, conn):
        info = self.pw_cb()
        if not info:
            return
        ip = conn.getpeername()[0]
        with self.lock:
            count, since = self.tries.get(ip, (0, time.time()))
            if time.time() - since > 300:
                count, since = 0, time.time()
            if count >= 5:
                log(f"too many password attempts from {ip}")
                return
            self.tries[ip] = (count + 1, since)
        nonce = secrets.token_hex(16)
        send_frame(conn, {"salt": info["salt"], "nonce": nonce})
        h, _ = recv_frame(conn)
        exp = hmac.new(bytes.fromhex(info["hash"]), bytes.fromhex(nonce), "sha256").hexdigest()
        ok = hmac.compare_digest(exp, str(h.get("proof", "")))
        if ok:
            with self.lock:
                self.tries.pop(ip, None)
        else:
            time.sleep(1)
        send_frame(conn, {"ok": ok})

    def send(self, pid, header, payload=b"", force=False):
        with self.lock:
            p = self.peers.get(pid)
        if not p or (not force and not self.allowed(p["ip"])):
            return False
        # "sync" has its own one-way protocol (no ack expected on handle()'s side);
        # every other message type now gets a real ok/not-ok reply, so we can tell
        # a message that was *silently dropped on arrival* (e.g. we were no longer
        # approved there) apart from one that genuinely never got through.
        wait_ack = header.get("type") != "sync"
        # Retry a couple of times before giving up: a single refused/timed-out
        # connection attempt (peer briefly busy, ARP/Wi-Fi hiccup) used to drop
        # the message for good.
        for attempt in range(3):
            try:
                with socket.create_connection((p["ip"], p["port"]), timeout=5) as s:
                    send_frame(s, header, payload)
                    if wait_ack:
                        s.settimeout(5)
                        resp, _ = recv_frame(s)
                        if resp.get("ok") is False:
                            # Delivered, but the receiver explicitly refused it - retrying
                            # the same connection again will not change that.
                            return False
                return True
            except OSError:
                if attempt < 2:
                    time.sleep(0.5)
        return False


# --------------------------------------------------------------------- app
class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.cfg = {}
        if os.path.exists(CFG_FILE):
            try:
                self.cfg = json.load(open(CFG_FILE, encoding="utf-8"))
            except Exception:
                self.cfg = {}
        self.init_fonts()
        if not self.cfg.get("role"):
            if not self.first_run():
                self.root.destroy()
                sys.exit(0)
        self.role = self.cfg["role"]
        self.me_id, self.me_name = self.cfg["id"], self.cfg["name"]
        self.approved = self.cfg.setdefault("approved", {})

        self.db = sqlite3.connect(DB_FILE)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS contacts(id TEXT PRIMARY KEY, name TEXT, ip TEXT);
            CREATE TABLE IF NOT EXISTS groups(id TEXT PRIMARY KEY, name TEXT, members TEXT, owner TEXT);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat TEXT, sender TEXT, sname TEXT, ts REAL, kind TEXT, body TEXT, path TEXT);
            CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT,
                pid TEXT, header TEXT, payload BLOB, ts REAL, attempts INTEGER DEFAULT 0);
        """)
        for alter in ("ALTER TABLE contacts ADD COLUMN ip TEXT", "ALTER TABLE groups ADD COLUMN owner TEXT"):
            try:
                self.db.execute(alter)
            except sqlite3.OperationalError:
                pass

        self.q = queue.Queue()
        try:
            self.net = Net(self.me_id, self.me_name, self.role, self.cfg.get("admin_ip", ""), self.q)
        except OSError as e:
            messagebox.showerror("Network", f"Could not bind the port (is the messenger already running?)\n{e}")
            sys.exit(1)
        self.net.approved = self.approved
        self.net.pw_cb = lambda: self.cfg.get("pw")

        self.current = None
        self.view = "list"
        self.unread = {}
        self.photos = []
        self.viewers = {}
        self.sharing = False
        self.retrying = False
        self.link_n = 0
        self.refreshing = False
        self.ppi = self.root.winfo_fpixels("1i")
        self.win_w = int(DOCK_INCHES * self.ppi)

        self.dedupe_contacts()
        self.build_ui()
        self.root.deiconify()
        self.dock()
        self.update_state()
        self.refresh_tree()
        self.root.after(100, self.poll)
        self.root.after(5000, self.admin_tick)
        self.root.after(4000, self.retry_loop)

    # ---------------------------------------------------- config / fonts
    def save_cfg(self):
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f)

    def init_fonts(self):
        fams = set(tkfont.families(self.root))
        pool = [f for f in FONT_PREF if f in fams]
        if len(pool) < 8:
            pool += [f for f in sorted(fams) if f not in pool and not f.startswith("@")][:20]
        self.font_pool = pool or ["TkDefaultFont"]

    def style_of(self, sid):
        info = None
        if sid == self.me_id:
            if self.role == "admin":
                info = self.cfg.get("admin_style")
            else:
                info = next((self.approved.get(ip) for ip in self.net.my_ips if ip in self.approved), None)
        elif sid == self.cfg.get("admin_id"):
            info = self.cfg.get("admin_style")
        else:
            r = self.db.execute("SELECT ip FROM contacts WHERE id=?", (sid,)).fetchone()
            info = self.approved.get(r[0]) if r and r[0] else None
        h = int(hashlib.md5(sid.encode()).hexdigest(), 16)
        if info and info.get("font"):
            return info["font"], info.get("color") or COLORS[h % len(COLORS)]
        return self.font_pool[h % len(self.font_pool)], COLORS[h % len(COLORS)]

    def next_style(self):
        used = {v.get("font") for v in self.approved.values()}
        used.add((self.cfg.get("admin_style") or {}).get("font"))
        fam = next((f for f in self.font_pool if f not in used), None)
        n = len(self.approved) + 1
        used_c = {v.get("color") for v in self.approved.values()}
        used_c.add((self.cfg.get("admin_style") or {}).get("color"))
        col = next((c for c in COLORS if c not in used_c), None)
        k = 0
        while not col:                                   # more users than preset colours: make a new distinct one
            k += 1
            r, g, b = colorsys.hsv_to_rgb((k * 0.61803) % 1.0, 0.75, 0.55)
            cand = "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))
            if cand not in used_c:
                col = cand
        return {"font": fam or self.font_pool[n % len(self.font_pool)], "color": col}

    # ------------------------------------------------------- first install
    def first_run(self):
        r, cfg = self.root, self.cfg
        name = simpledialog.askstring("Installation", "Enter your name / this PC's name:", parent=r)
        if not name:
            return False
        is_admin = messagebox.askyesno(
            "Installation",
            "Is this PC the SUPER ADMIN?\n(Only one admin per network)\n\n"
            "Yes = Super Admin\nNo = Normal user", parent=r)
        cfg.update(id=cfg.get("id") or uuid.uuid4().hex, name=name.strip(), auto_open=True, approved={})
        if is_admin:
            while True:
                p1 = simpledialog.askstring("Installation", "Set the admin password (at least 4 characters):",
                                            show="*", parent=r)
                if p1 is None:
                    return False
                if len(p1) < 4:
                    messagebox.showwarning("Password", "Password is too short.", parent=r)
                    continue
                p2 = simpledialog.askstring("Installation", "Re-enter the password:", show="*", parent=r)
                if p2 is None:
                    return False
                if p1 != p2:
                    messagebox.showwarning("Password", "The passwords do not match.", parent=r)
                    continue
                break
            cfg.update(role="admin", admin_ip="", pw=make_pw(p1), admin_id=cfg["id"],
                       admin_style={"font": self.font_pool[0], "color": COLORS[0]})
        else:
            ip = simpledialog.askstring("Installation", "Enter the Super Admin PC's IP address\n(e.g. 192.168.1.10):",
                                        parent=r)
            if not ip:
                return False
            ok, info = False, None
            for _ in range(3):
                pw = simpledialog.askstring("Installation Password",
                                            "Enter the installation password (the admin's password):",
                                            show="*", parent=r)
                if pw is None:
                    return False
                try:
                    ok, info = verify_install(ip.strip(), pw)
                except Exception as e:
                    messagebox.showerror("Admin", f"Could not connect to the admin PC.\nThe admin's messenger must be running.\n\n{e}",
                                         parent=r)
                    return False
                if ok:
                    break
                messagebox.showerror("Password", "Wrong password.", parent=r)
            if not ok:
                return False
            cfg.update(role="user", admin_ip=ip.strip(), pw=info)
        if messagebox.askyesno("Installation", "Start the messenger automatically when Windows starts?", parent=r):
            set_autostart(True)
            cfg["autostart"] = True
        self.save_cfg()
        return True

    # ------------------------------------------------------------ passwords
    def ask_password(self, why="Password"):
        pw = simpledialog.askstring(why, "Enter password:", show="*", parent=self.root)
        if pw is None:
            return False
        if check_pw(pw, self.cfg.get("pw")):
            return True
        messagebox.showerror("Password", "Wrong password.", parent=self.root)
        return False

    # ------------------------------------------------------------ database
    def name_of(self, pid):
        p = self.net.peers.get(pid)
        if p:
            return p["name"]
        r = self.db.execute("SELECT name FROM contacts WHERE id=?", (pid,)).fetchone()
        return r[0] if r else pid[:6]

    def get_group(self, gid):
        r = self.db.execute("SELECT name, members, owner FROM groups WHERE id=?", (gid,)).fetchone()
        return {"name": r[0], "members": json.loads(r[1]), "owner": r[2]} if r else None

    def put_group(self, gid, name, members, owner):
        self.db.execute("INSERT OR REPLACE INTO groups(id,name,members,owner) VALUES(?,?,?,?)",
                        (gid, name, json.dumps(members), owner))
        self.db.commit()

    def drop_group(self, gid):
        """Delete a group (and its messages) from this PC and remember it, so old messages cannot bring it back."""
        self.db.execute("DELETE FROM groups WHERE id=?", (gid,))
        self.db.execute("DELETE FROM messages WHERE chat=?", (gid,))
        self.db.commit()
        gone = self.cfg.setdefault("gone_groups", [])
        if gid not in gone:
            gone.append(gid)
        self.save_cfg()
        self.unread.pop(gid, None)
        if self.current == gid:
            self.back_to_list()
        self.refresh_tree()

    # --- contacts: one entry per PC (a reinstalled PC gets a new id; the old entry is merged, not duplicated)
    def merge_contact(self, old, new):
        if old == new:
            return
        d = self.db
        d.execute("UPDATE messages SET chat=? WHERE chat=?", (new, old))
        d.execute("UPDATE messages SET sender=? WHERE sender=?", (new, old))
        d.execute("UPDATE groups SET owner=? WHERE owner=?", (new, old))
        for gid, mem in d.execute("SELECT id, members FROM groups").fetchall():
            m = json.loads(mem)
            if old in m:
                m = list(dict.fromkeys(new if x == old else x for x in m))
                d.execute("UPDATE groups SET members=? WHERE id=?", (json.dumps(m), gid))
        d.execute("DELETE FROM contacts WHERE id=?", (old,))
        if old in self.unread:
            self.unread[new] = self.unread.get(new, 0) + self.unread.pop(old)
        if self.current == old:
            self.current = new

    def upsert_contact(self, pid, name, ip):
        if ip:
            with self.net.lock:
                online = set(self.net.peers)
            for (old,) in self.db.execute("SELECT id FROM contacts WHERE ip=? AND id!=?", (ip, pid)).fetchall():
                if old not in online:
                    self.merge_contact(old, pid)
        self.db.execute("INSERT OR REPLACE INTO contacts VALUES(?,?,?)", (pid, name, ip))

    def dedupe_contacts(self):
        rows = self.db.execute("SELECT id,name,ip FROM contacts WHERE ip IS NOT NULL AND ip!='' ORDER BY rowid").fetchall()
        keep = {}
        for cid, name, ip in rows:                       # newest entry per (ip, name) wins
            keep[(ip, (name or "").strip().lower())] = cid
        for cid, name, ip in rows:
            k = keep[(ip, (name or "").strip().lower())]
            if k != cid:
                self.merge_contact(cid, k)
        self.db.commit()

    def add_row(self, chat, sender, sname, ts, kind, body, path=""):
        self.db.execute("INSERT INTO messages(chat,sender,sname,ts,kind,body,path) VALUES(?,?,?,?,?,?,?)",
                        (chat, sender, sname, ts, kind, body, path))
        self.db.commit()
        if chat == self.current and self.view == "chat":
            self.render(dict(sender=sender, sname=sname, ts=ts, kind=kind, body=body, path=path))

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        r = self.root
        r.title(f"{APP_NAME} - {self.me_name}")
        r.bind("<FocusIn>", lambda e: r.title(f"{APP_NAME} - {self.me_name}"))
        r.protocol("WM_DELETE_WINDOW", self.on_close)
        r.resizable(False, False)
        r.configure(bg=BG)
        try:
            self.app_icon = ImageTk.PhotoImage(make_icon(64))
            r.iconphoto(True, self.app_icon)
        except Exception as e:
            log(f"icon: {e}")
        st = ttk.Style(r)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Treeview", rowheight=34, font=("Segoe UI", 11), background="white",
                     fieldbackground="white", borderwidth=0)
        st.map("Treeview", background=[("selected", PRIMARY)], foreground=[("selected", "white")])
        st.configure("TButton", font=("Segoe UI", 9), padding=4)
        st.configure("Accent.TButton", background=PRIMARY, foreground="white",
                     font=("Segoe UI", 10, "bold"), padding=7)
        st.map("Accent.TButton", background=[("active", PRIMARY_DARK)])
        self.container = tk.Frame(r, bg=BG)
        self.container.pack(fill="both", expand=True)
        wrap = self.win_w - 24

        # ---- list view
        self.list_view = tk.Frame(self.container, bg=BG)
        hdr = tk.Frame(self.list_view, bg=PRIMARY)
        hdr.pack(fill="x")
        self.logo_img = ImageTk.PhotoImage(make_icon(256).resize((40, 40), Image.LANCZOS))
        tk.Label(hdr, image=self.logo_img, bg=PRIMARY).pack(side="left", padx=(10, 8), pady=10)
        tb = tk.Frame(hdr, bg=PRIMARY)
        tb.pack(side="left")
        tk.Label(tb, text=APP_NAME, font=("Segoe UI", 18, "bold"), fg="white", bg=PRIMARY).pack(anchor="w")
        tk.Label(tb, text="Office LAN Chat", font=("Segoe UI", 8), fg="#aebfe8", bg=PRIMARY).pack(anchor="w")
        tk.Frame(self.list_view, bg=ACCENT, height=3).pack(fill="x")

        card = tk.Frame(self.list_view, bg="white", highlightbackground="#d5dbe8", highlightthickness=1)
        card.pack(fill="x", padx=8, pady=(10, 4))
        av = tk.Canvas(card, width=38, height=38, bg="white", highlightthickness=0)
        av.create_oval(1, 1, 37, 37, fill=PRIMARY, outline="")
        av.create_text(19, 19, text=(self.me_name[:1] or "?").upper(), fill="white", font=("Segoe UI", 13, "bold"))
        av.pack(side="left", padx=8, pady=8)
        info = tk.Frame(card, bg="white")
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=self.me_name, bg="white", anchor="w", wraplength=max(60, wrap - 80),
                 font=("Segoe UI", 10, "bold")).pack(fill="x")
        if self.role == "admin":
            tk.Label(info, text=" 👑 Super Admin ", bg="#fff3cd", fg="#7a5600",
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(2, 0))
        else:
            tk.Label(info, text=" ● User ", bg="#e3f6ec", fg="#0b6b3a",
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(2, 0))

        row = tk.Frame(self.list_view, bg=BG)
        row.pack(fill="x", padx=6, pady=4)
        ttk.Button(row, text="+ Group", width=8, command=self.new_group).pack(side="left", padx=2)
        ttk.Button(row, text="⚙ Settings", width=10, command=self.open_settings).pack(side="left", padx=2)
        if self.role == "admin":
            ttk.Button(row, text="👑", width=3, command=self.admin_panel).pack(side="left", padx=2)
        tk.Label(self.list_view, text="CHATS", bg=BG, fg="#6b7690", anchor="w",
                 font=("Segoe UI", 8, "bold")).pack(fill="x", padx=10, pady=(6, 0))
        self.tree = ttk.Treeview(self.list_view, show="tree", selectmode="browse")
        self.tree.pack(fill="both", expand=True, padx=8, pady=4)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.auto_var = tk.BooleanVar(value=self.cfg.get("auto_open", True))
        tk.Checkbutton(self.list_view, text="Auto-open window\non new message", variable=self.auto_var,
                       command=self.on_auto_toggle, bg=BG, activebackground=BG, justify="left",
                       anchor="w").pack(fill="x", padx=6, pady=(2, 8))

        # ---- chat view
        self.chat_view = tk.Frame(self.container)
        top = tk.Frame(self.chat_view, bg=PRIMARY)
        top.pack(fill="x")
        tk.Button(top, text="←", width=3, command=self.back_to_list, bg=PRIMARY, fg="white", bd=0,
                  activebackground=PRIMARY_DARK, activeforeground="white", cursor="hand2",
                  font=("Segoe UI", 11, "bold")).pack(side="left", padx=2, pady=6)
        self.grp_btn = tk.Button(top, text="👥 Members", command=lambda: self.group_dialog(self.current), bg=PRIMARY,
                                 fg="white", bd=0, activebackground=PRIMARY_DARK, activeforeground="white",
                                 cursor="hand2", font=("Segoe UI", 9, "bold"))
        self.title_lbl = tk.Label(top, text="", anchor="w", font=("Segoe UI", 11, "bold"), fg="white",
                                  bg=PRIMARY, wraplength=wrap - 110)
        self.title_lbl.pack(side="left", fill="x", expand=True)
        ttk.Button(self.chat_view, text="Send  ➤", style="Accent.TButton", command=self.send_text).pack(side="bottom", fill="x", padx=4, pady=3)
        self.input = tk.Text(self.chat_view, height=3, font=("Segoe UI", BODY_PT), wrap="word")
        self.input.pack(side="bottom", fill="x", padx=4)
        self.input.bind("<Return>", self.on_enter)
        self.input.bind("<Control-v>", self.on_paste)
        self.input.bind("<Control-V>", self.on_paste)
        bar = tk.Frame(self.chat_view)
        bar.pack(side="bottom", fill="x", padx=2, pady=2)
        for txt, cmd in (("📎", self.pick_file), ("🖼", self.pick_image), ("✂", self.crop_send)):
            tk.Button(bar, text=txt, width=2, command=cmd).pack(side="left", padx=1)
        self.share_btn = tk.Button(bar, text="🖥", width=2, command=self.toggle_share)
        self.share_btn.pack(side="left", padx=1)
        tk.Button(bar, text="📁", width=2, command=lambda: open_path(RECV_DIR)).pack(side="left", padx=1)
        mid = tk.Frame(self.chat_view)
        mid.pack(fill="both", expand=True)
        self.text = tk.Text(mid, state="disabled", wrap="word", font=("Segoe UI", BODY_PT),
                            padx=6, pady=4, bd=0, bg="#ffffff", width=1)
        sb = ttk.Scrollbar(mid, command=self.text.yview)
        self.text.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)

        # ---- pending view
        self.pending_view = tk.Frame(self.container)
        tk.Label(self.pending_view, text=f"{APP_NAME}\n⏳ Waiting for admin approval", wraplength=wrap,
                 font=("Segoe UI", 12, "bold"), fg=PRIMARY, pady=20).pack()
        self.pending_lbl = tk.Label(self.pending_view, wraplength=wrap, justify="left")
        self.pending_lbl.pack(padx=8)
        ttk.Button(self.pending_view, text="⚙ Settings", command=self.open_settings).pack(pady=14)
        self.show_view("list")

    def show_view(self, name):
        for v in (self.list_view, self.chat_view, self.pending_view):
            v.pack_forget()
        {"list": self.list_view, "chat": self.chat_view, "pending": self.pending_view}[name].pack(
            fill="both", expand=True)
        self.view = name
        if name == "pending":
            self.pending_lbl.config(
                text=f"Your IP: {self.net.primary_ip}\nAdmin IP: {self.cfg.get('admin_ip', '-')}\n\n"
                     "Once the Super Admin approves your IP, the messenger will start working automatically.")

    def dock(self):
        """Dock the window to the right edge of the screen, 2.5 inches wide."""
        r = self.root
        x0, y0, ww, wh = work_area(r)
        w = self.win_w
        r.geometry(f"{w}x{max(300, wh - 50)}+{x0 + ww - w - 16}+{y0}")
        r.update()
        dx = max(0, min(30, r.winfo_rootx() - r.winfo_x()))
        dy = max(0, min(80, r.winfo_rooty() - r.winfo_y()))
        r.geometry(f"{w}x{max(300, wh - dy - dx)}+{x0 + ww - w - 2 * dx}+{y0}")

    def show_window(self):
        r = self.root
        r.deiconify()
        try:
            r.state("normal")
        except tk.TclError:
            pass
        self.dock()
        r.lift()
        r.attributes("-topmost", True)
        r.after(400, lambda: r.attributes("-topmost", False))
        r.focus_force()

    def on_auto_toggle(self):
        if CHECKBOX_NEEDS_PASSWORD and not self.ask_password("Password required to change this setting"):
            self.auto_var.set(not self.auto_var.get())
            return
        self.cfg["auto_open"] = self.auto_var.get()
        self.save_cfg()

    def on_close(self):
        if self.ask_password("Password required to exit the messenger"):
            self.sharing = False
            self.root.destroy()
            os._exit(0)
        else:
            self.root.iconify()

    # -------------------------------------------------------------- tree
    def label(self, text, cid):
        n = self.unread.get(cid, 0)
        return f"{text}  ({n})" if n else text

    def refresh_tree(self):
        self.refreshing = True
        self.tree.delete(*self.tree.get_children())
        for gid, name in self.db.execute("SELECT id,name FROM groups ORDER BY name"):
            self.tree.insert("", "end", iid=gid, text=self.label("👥 " + name, gid))
        with self.net.lock:
            online = {pid: p for pid, p in self.net.peers.items() if self.net.allowed(p["ip"])}
        for pid, p in sorted(online.items(), key=lambda x: x[1]["name"].lower()):
            self.tree.insert("", "end", iid=pid, text=self.label("🟢 " + p["name"], pid))
        for pid, name, ip in self.db.execute("SELECT id,name,ip FROM contacts ORDER BY name"):
            if pid not in online and pid != self.me_id and ip and self.net.allowed(ip):
                self.tree.insert("", "end", iid=pid, text=self.label("⚫ " + name, pid))
        self.refreshing = False

    def on_select(self, _e=None):
        if self.refreshing:
            return
        sel = self.tree.selection()
        if sel:
            self.open_chat(sel[0])

    def back_to_list(self):
        self.current = None
        self.show_view("list")
        self.refreshing = True
        self.tree.selection_remove(self.tree.selection())
        self.refreshing = False
        self.refresh_tree()

    def open_chat(self, cid):
        self.current = cid
        self.unread[cid] = 0
        g = self.get_group(cid)
        self.title_lbl.config(text=("👥 " + g["name"]) if g else self.name_of(cid))
        self.grp_btn.pack_forget()
        if g:
            self.grp_btn.pack(side="right", padx=4, before=self.title_lbl)
        self.show_view("chat")
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")
        self.photos.clear()
        rows = self.db.execute(
            "SELECT sender,sname,ts,kind,body,path FROM messages WHERE chat=? ORDER BY id DESC LIMIT 200",
            (cid,)).fetchall()
        for s, sn, ts, k, b, p in reversed(rows):
            self.render(dict(sender=s, sname=sn, ts=ts, kind=k, body=b, path=p))
        self.input.focus_set()

    # ------------------------------------------------------------- render
    def ensure_tags(self, sid):
        fam, col = self.style_of(sid)
        self.text.tag_config("b_" + sid, font=(fam, BODY_PT), foreground=col)
        self.text.tag_config("h_" + sid, font=(fam, HEAD_PT, "bold"), foreground=col)
        return "b_" + sid, "h_" + sid, fam

    @staticmethod
    def parse_table(tsv):
        return [r.split("\t") for r in tsv.strip("\r\n").replace("\r", "").split("\n")]

    def render(self, row):
        t = self.text
        t.config(state="normal")
        sid = row["sender"]
        btag, htag, fam = self.ensure_tags(sid)
        tm = time.strftime("%d-%b %H:%M", time.localtime(row["ts"]))
        t.insert("end", f"{'You' if sid == self.me_id else row['sname']}   {tm}\n", htag)
        k = row["kind"]
        if k == "text":
            t.insert("end", row["body"] + "\n\n", btag)
        elif k == "table":
            self.render_table(row["body"], fam)
            t.insert("end", "\n\n")
        elif k == "image":
            try:
                im = Image.open(row["path"])
                im.thumbnail((self.win_w - 70, 220))
                ph = ImageTk.PhotoImage(im)
                self.photos.append(ph)
                lbl = tk.Label(t, image=ph, cursor="hand2", bd=1, relief="solid")
                lbl.bind("<Button-1>", lambda e, p=row["path"]: open_path(p))
                t.window_create("end", window=lbl)
                t.insert("end", "\n\n")
            except Exception:
                t.insert("end", "[picture not found]\n\n", btag)
        elif k == "file":
            size = ""
            if row["path"] and os.path.exists(row["path"]):
                size = f"  ({human_size(os.path.getsize(row['path']))})"
            self.link_n += 1
            tag = f"lnk{self.link_n}"
            t.tag_config(tag, foreground="#0645ad", underline=True)
            t.tag_bind(tag, "<Button-1>", lambda e, p=row["path"]: open_path(p))
            t.tag_bind(tag, "<Enter>", lambda e: t.config(cursor="hand2"))
            t.tag_bind(tag, "<Leave>", lambda e: t.config(cursor=""))
            t.insert("end", f"📎 {row['body']}{size}", (btag, tag))
            t.insert("end", "\n\n")
        t.config(state="disabled")
        t.see("end")

    def render_table(self, tsv, fam):
        rows = self.parse_table(tsv)
        outer = tk.Frame(self.text)
        fr = tk.Frame(outer, bg="#999999", bd=1)
        fr.pack(anchor="w")
        for i, row in enumerate(rows[:4]):
            for j, cell in enumerate(row[:3]):
                tk.Label(fr, text=cell[:14], anchor="w", bg="#ffffff" if i else "#e8f0fe",
                         font=(fam, BODY_PT - 2, "bold" if i == 0 else "normal"), padx=4).grid(
                    row=i, column=j, sticky="nsew", padx=1, pady=1)
        more = len(rows) > 4 or max(len(r) for r in rows) > 3
        if more:
            tk.Label(outer, text=f"({len(rows)} rows)", font=(fam, BODY_PT - 3)).pack(anchor="w")
        b = tk.Frame(outer)
        b.pack(anchor="w", pady=2)
        ttk.Button(b, text="Full table", width=10, command=lambda: self.open_table(tsv)).pack(side="left")
        ttk.Button(b, text="Copy", width=6, command=lambda: self.copy_table(tsv)).pack(side="left", padx=2)
        self.text.window_create("end", window=outer)

    def copy_table(self, tsv):
        self.root.clipboard_clear()
        self.root.clipboard_append(tsv)
        messagebox.showinfo("Copied", "Cells copied. Press Ctrl+V in Excel.")

    def open_table(self, tsv):
        rows = self.parse_table(tsv)
        n = max(len(r) for r in rows)
        w = tk.Toplevel(self.root)
        w.title("Table")
        w.geometry("720x420")
        cols = [f"c{j}" for j in range(n)]
        tv = ttk.Treeview(w, columns=cols, show="headings")
        for j, c in enumerate(cols):
            tv.heading(c, text=chr(65 + j) if j < 26 else str(j + 1))
            tv.column(c, width=110)
        for r in rows:
            tv.insert("", "end", values=r + [""] * (n - len(r)))
        ys = ttk.Scrollbar(w, orient="vertical", command=tv.yview)
        xs = ttk.Scrollbar(w, orient="horizontal", command=tv.xview)
        tv.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ttk.Button(w, text="Copy (for Excel)", command=lambda: self.copy_table(tsv)).pack(side="bottom", pady=4)
        xs.pack(side="bottom", fill="x")
        ys.pack(side="right", fill="y")
        tv.pack(fill="both", expand=True)

    # ------------------------------------------------------------ sending
    def targets(self, chat):
        g = self.get_group(chat)
        if g:
            return ([m for m in g["members"] if m != self.me_id],
                    {"id": chat, "name": g["name"], "members": g["members"], "owner": g.get("owner")})
        return [chat], None

    def send_item(self, kind, body="", data=b"", filename="", path=""):
        chat = self.current
        if not chat or self.view != "chat":
            messagebox.showinfo("Chat", "Please select a chat from the list first.")
            return
        tg, ginfo = self.targets(chat)
        ts = time.time()
        hdr = {"type": kind, "from": self.me_id, "name": self.me_name, "ts": ts,
               "text": body, "filename": filename, "group": ginfo}
        if kind == "image" and not path:
            path = save_unique(f"sent_{int(ts)}_{filename}", data)
        shown = body if kind in ("text", "table") else filename
        self.add_row(chat, self.me_id, self.me_name, ts, kind, shown, path)

        def work():
            failed = []
            for pid in tg:
                if not self.net.send(pid, hdr, data):
                    failed.append(pid)
                    self.q.put(("queue", pid, hdr, data))
            if failed:
                self.q.put(("fail", failed))
        threading.Thread(target=work, daemon=True).start()

    def queue_outbox(self, pid, header, payload=b""):
        """Message couldn't be delivered right now: keep it and keep retrying
        (even across restarts) until the recipient is reachable again."""
        try:
            self.db.execute("INSERT INTO outbox(pid, header, payload, ts) VALUES(?,?,?,?)",
                             (pid, json.dumps(header), payload, time.time()))
            self.db.commit()
        except Exception:
            log(traceback.format_exc())

    def retry_outbox(self):
        if self.retrying:
            return
        try:
            with self.net.lock:
                online = set(self.net.peers)
            rows = [r for r in self.db.execute("SELECT id, pid, header, payload FROM outbox ORDER BY id")
                    if r[1] in online]
        except Exception:
            log(traceback.format_exc())
            return
        if not rows:
            return
        self.retrying = True

        def work():
            blocked = set()                     # keep message order per person
            try:
                for rid, pid, header_json, payload in rows:
                    if pid in blocked:
                        continue
                    ok = self.net.send(pid, json.loads(header_json), payload or b"")
                    if not ok:
                        blocked.add(pid)
                    self.q.put(("sent", rid, ok))
            except Exception:
                log(traceback.format_exc())
            finally:
                self.q.put(("retry_done",))
        threading.Thread(target=work, daemon=True).start()

    def retry_loop(self):
        self.retry_outbox()
        self.root.after(4000, self.retry_loop)

    def on_enter(self, e):
        if e.state & 0x1:
            return None
        self.send_text()
        return "break"

    def send_text(self):
        txt = self.input.get("1.0", "end").strip()
        if txt:
            self.send_item("text", body=txt)
            self.input.delete("1.0", "end")

    def pick_file(self):
        for p in filedialog.askopenfilenames():
            self.send_file(p)

    def send_file(self, p):
        if os.path.getsize(p) > MAX_FILE:
            messagebox.showwarning("File", "File is larger than 500 MB.")
            return
        with open(p, "rb") as f:
            data = f.read()
        self.send_item("file", data=data, filename=os.path.basename(p), path=p)

    def pick_image(self):
        for p in filedialog.askopenfilenames(filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.webp")]):
            with open(p, "rb") as f:
                self.send_item("image", data=f.read(), filename=os.path.basename(p))

    def on_paste(self, _e=None):
        text = None
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            pass
        if text and text.strip():
            if "\t" in text:                      # Excel cells
                rows = text.strip("\r\n").replace("\r", "").split("\n")
                if messagebox.askyesno("Excel cells", f"Send {len(rows)} row(s) as a table?"):
                    self.send_item("table", body=text.strip("\r\n"))
                return "break"
            return None
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            clip = None
        if isinstance(clip, Image.Image):
            if messagebox.askyesno("Picture", "Send the picture from the clipboard?"):
                buf = io.BytesIO()
                clip.save(buf, "PNG")
                self.send_item("image", data=buf.getvalue(), filename="pasted.png")
            return "break"
        if isinstance(clip, list) and clip:
            if messagebox.askyesno("Files", f"Send {len(clip)} file(s)?"):
                for p in clip:
                    if os.path.isfile(p):
                        self.send_file(p)
            return "break"
        return None

    # ------------------------------------------------------- screen crop
    def crop_send(self):
        if not self.current or self.view != "chat":
            messagebox.showinfo("Chat", "Please open a chat first.")
            return
        self.root.withdraw()
        self.root.update()
        time.sleep(0.4)
        try:
            shot = ImageGrab.grab()
        except Exception as e:
            self.root.deiconify()
            messagebox.showerror("Screenshot", str(e))
            return
        ov = tk.Toplevel(self.root)
        ov.attributes("-fullscreen", True)
        ov.attributes("-topmost", True)
        sw, sh = ov.winfo_screenwidth(), ov.winfo_screenheight()
        ph = ImageTk.PhotoImage(shot.resize((sw, sh)))
        cv = tk.Canvas(ov, width=sw, height=sh, highlightthickness=0, cursor="cross")
        cv.pack()
        cv.create_image(0, 0, image=ph, anchor="nw")
        cv.image = ph
        cv.create_text(sw // 2, 30, fill="red", font=("Segoe UI", 16, "bold"),
                       text="Drag with the mouse to select an area   |   Esc = cancel")
        st = {}

        def press(e):
            st["x"], st["y"] = e.x, e.y
            st["r"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=2)

        def drag(e):
            if "r" in st:
                cv.coords(st["r"], st["x"], st["y"], e.x, e.y)

        def cancel(_e=None):
            ov.destroy()
            self.root.deiconify()

        def release(e):
            if "r" not in st:
                return cancel()
            x1, x2 = sorted((st["x"], e.x))
            y1, y2 = sorted((st["y"], e.y))
            cancel()
            if x2 - x1 > 5 and y2 - y1 > 5:
                kx, ky = shot.width / sw, shot.height / sh
                crop = shot.crop((int(x1 * kx), int(y1 * ky), int(x2 * kx), int(y2 * ky)))
                buf = io.BytesIO()
                crop.save(buf, "PNG")
                self.send_item("image", data=buf.getvalue(), filename="screenshot.png")

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", drag)
        cv.bind("<ButtonRelease-1>", release)
        ov.bind("<Escape>", cancel)
        ov.focus_force()

    # ----------------------------------------------------- screen sharing
    def toggle_share(self):
        if self.sharing:
            self.sharing = False
            self.share_btn.config(text="🖥")
            return
        if not self.current or self.view != "chat":
            messagebox.showinfo("Chat", "Please open a chat first.")
            return
        tg, _ = self.targets(self.current)
        self.sharing = True
        self.share_btn.config(text="⏹")
        threading.Thread(target=self.share_loop, args=(tg,), daemon=True).start()

    def share_loop(self, tg):
        def hdr(t):
            return {"type": t, "from": self.me_id, "name": self.me_name, "ts": time.time()}
        for pid in tg:
            self.net.send(pid, hdr("screen_start"))
        while self.sharing:
            try:
                im = ImageGrab.grab().convert("RGB")
                im.thumbnail((1280, 720))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=55)
                data = buf.getvalue()
                for pid in tg:
                    self.net.send(pid, hdr("screen_frame"), data)
            except Exception:
                pass
            time.sleep(0.25)
        for pid in tg:
            self.net.send(pid, hdr("screen_stop"))

    def open_viewer(self, sid, name):
        if sid in self.viewers:
            return
        w = tk.Toplevel(self.root)
        w.title(f"{name}'s screen (live)")
        lbl = tk.Label(w)
        lbl.pack()
        w.protocol("WM_DELETE_WINDOW", lambda: self.close_viewer(sid))
        self.viewers[sid] = (w, lbl)

    def close_viewer(self, sid):
        v = self.viewers.pop(sid, None)
        if v:
            v[0].destroy()

    def show_frame(self, sid, data):
        v = self.viewers.get(sid)
        if not v:
            return
        try:
            ph = ImageTk.PhotoImage(Image.open(io.BytesIO(data)))
            v[1].config(image=ph)
            v[1].image = ph
        except Exception:
            pass

    # ------------------------------------------------------------- groups
    def new_group(self):
        contacts = [(pid, n) for pid, n, ip in self.db.execute("SELECT id,name,ip FROM contacts")
                    if pid != self.me_id and ip and self.net.allowed(ip)]
        if not contacts:
            messagebox.showinfo("Group", "No approved users found yet.")
            return
        w = tk.Toplevel(self.root)
        w.title("New Group")
        w.geometry("300x380")
        tk.Label(w, text="Group name:").pack(pady=(10, 0))
        name = tk.Entry(w)
        name.pack(fill="x", padx=10)
        tk.Label(w, text="Select members (Ctrl+click):").pack(pady=(10, 0))
        lb = tk.Listbox(w, selectmode="multiple", exportselection=False)
        lb.pack(fill="both", expand=True, padx=10, pady=4)
        for _, n in contacts:
            lb.insert("end", n)

        def ok():
            idx = lb.curselection()
            if not name.get().strip() or not idx:
                return
            gid = uuid.uuid4().hex
            members = [contacts[i][0] for i in idx] + [self.me_id]
            self.put_group(gid, name.get().strip(), members, self.me_id)
            w.destroy()
            self.open_chat(gid)
        ttk.Button(w, text="Create", command=ok).pack(pady=8)

    # ------------------------------------------------------ group management
    def can_edit_group(self, g):
        return self.role == "admin" or not g.get("owner") or g["owner"] == self.me_id

    def send_group_ctl(self, kind, group, targets):
        hdr = {"type": kind, "from": self.me_id, "name": self.me_name, "ts": time.time(),
               "text": "", "filename": "", "group": group}
        tg = [t for t in dict.fromkeys(targets) if t != self.me_id]

        def work():
            failed = [pid for pid in tg if not self.net.send(pid, hdr)]
            for pid in failed:
                self.q.put(("queue", pid, hdr, b""))
            if failed:
                self.q.put(("fail", failed))
        threading.Thread(target=work, daemon=True).start()

    def group_candidates(self, g):
        """Everyone who can be in a group: approved contacts (one per PC) plus current members."""
        out = {}
        for pid, n, ip in self.db.execute("SELECT id,name,ip FROM contacts ORDER BY name"):
            if pid != self.me_id and ip and self.net.allowed(ip):
                out[pid] = n
        for m in g["members"]:
            if m != self.me_id:
                out.setdefault(m, self.name_of(m))
        return sorted(out.items(), key=lambda x: x[1].lower())

    def group_dialog(self, gid):
        g = self.get_group(gid)
        if not g:
            return
        edit = self.can_edit_group(g)
        w = tk.Toplevel(self.root)
        w.title("Group members")
        w.geometry("320x460")
        w.transient(self.root)
        tk.Label(w, text="Group name:").pack(pady=(10, 0))
        name = tk.Entry(w, state="normal")
        name.insert(0, g["name"])
        name.pack(fill="x", padx=10)
        cands = self.group_candidates(g)
        owner_name = "you" if g.get("owner") == self.me_id else (self.name_of(g["owner"]) if g.get("owner") else "-")
        tk.Label(w, text=("Members (tick = in group):" if edit else f"Members  (only {owner_name} / Super Admin can change)"),
                 wraplength=290).pack(pady=(10, 0))
        lb = tk.Listbox(w, selectmode="multiple", exportselection=False)
        lb.pack(fill="both", expand=True, padx=10, pady=4)
        for i, (pid, n) in enumerate(cands):
            lb.insert("end", n)
            if pid in g["members"]:
                lb.selection_set(i)
        if not edit:
            name.config(state="disabled")
            lb.config(state="disabled")

        def save():
            nm = name.get().strip()
            sel = [cands[i][0] for i in lb.curselection()]
            if not nm or not sel:
                messagebox.showinfo("Group", "Enter a name and keep at least one member.", parent=w)
                return
            members = sel + [self.me_id]
            owner = g.get("owner") or self.me_id
            self.put_group(gid, nm, members, owner)
            self.send_group_ctl("group_update", {"id": gid, "name": nm, "members": members, "owner": owner},
                                list(g["members"]) + members)
            self.title_lbl.config(text="👥 " + nm)
            self.refresh_tree()
            w.destroy()

        def leave():
            if not messagebox.askyesno("Leave group", f"Leave '{g['name']}'?", parent=w):
                return
            rest = [m for m in g["members"] if m != self.me_id]
            owner = g.get("owner")
            if owner == self.me_id or owner not in rest:
                owner = rest[0] if rest else None
            if rest:
                self.send_group_ctl("group_update", {"id": gid, "name": g["name"], "members": rest, "owner": owner}, g["members"])
            w.destroy()
            self.drop_group(gid)

        def delete_all():
            if not messagebox.askyesno("Delete group", f"Delete '{g['name']}' for everyone?\nIts chat history is removed.", parent=w):
                return
            self.send_group_ctl("group_delete", {"id": gid, "name": g["name"], "members": g["members"],
                                                 "owner": g.get("owner")}, g["members"])
            w.destroy()
            self.drop_group(gid)
        row = tk.Frame(w)
        row.pack(pady=8)
        if edit:
            ttk.Button(row, text="Save", command=save).pack(side="left", padx=4)
            ttk.Button(row, text="🗑 Delete group", command=delete_all).pack(side="left", padx=4)
        ttk.Button(row, text="Leave group", command=leave).pack(side="left", padx=4)

    def on_group_update(self, h, sid):
        g = h.get("group") or {}
        gid = g.get("id")
        if not gid:
            return
        local = self.get_group(gid)
        members = g.get("members", [])
        if local is None:                                # I was added to a group
            if self.me_id in members:
                gone = self.cfg.get("gone_groups", [])
                if gid in gone:
                    gone.remove(gid)
                    self.save_cfg()
                self.put_group(gid, g.get("name", "Group"), members, g.get("owner"))
                self.refresh_tree()
            return
        if sid not in local["members"] and sid != self.cfg.get("admin_id"):
            return
        if self.me_id not in members:                    # I was removed
            self.drop_group(gid)
            return
        self.put_group(gid, g.get("name") or local["name"], members, g.get("owner") or local.get("owner"))
        if self.current == gid:
            self.title_lbl.config(text="👥 " + (g.get("name") or local["name"]))
        self.refresh_tree()

    def on_group_delete(self, h, sid):
        g = h.get("group") or {}
        local = self.get_group(g.get("id", ""))
        if not local:
            return
        if sid == local.get("owner") or sid == self.cfg.get("admin_id") or sid in local["members"]:
            self.drop_group(g["id"])

    # ------------------------------------------------------ admin features
    def push_sync(self):
        if self.role != "admin":
            return
        approved = json.loads(json.dumps(self.approved))
        pw = self.cfg.get("pw")
        style = self.cfg.get("admin_style")
        with self.net.lock:
            peers = dict(self.net.peers)

        def work():
            for pid, p in peers.items():
                ok = p["ip"] in approved
                hdr = {"type": "sync", "from": self.me_id, "name": self.me_name,
                       "approved": approved if ok else {}, "pw": pw if ok else None,
                       "admin_style": style if ok else None}
                self.net.send(pid, hdr, force=True)
        threading.Thread(target=work, daemon=True).start()

    def admin_tick(self):
        self.push_sync()
        self.root.after(8000, self.admin_tick)

    def approve(self, ip, name):
        if ip in self.approved:
            return
        st = self.next_style()
        if ip in self.cfg.get("rejected", []):
            self.cfg["rejected"].remove(ip)
        self.approved[ip] = {"name": name, "font": st["font"], "color": st["color"]}
        self.save_cfg()
        self.push_sync()
        self.refresh_tree()

    def remove_ip(self, ip):
        self.approved.pop(ip, None)
        self.save_cfg()
        self.push_sync()
        self.refresh_tree()

    def admin_panel(self):
        if not self.ask_password("Password required to open the Admin Panel"):
            return
        w = tk.Toplevel(self.root)
        w.title("Super Admin - IP Approval")
        w.geometry("560x640")
        w.minsize(520, 560)
        btns = tk.Frame(w)                       # buttons are packed first (at the bottom) so they are never cut off
        btns.pack(side="bottom", fill="x", pady=(4, 10))
        tk.Label(w, text="New systems (waiting for approval):", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=8, pady=(8, 0))
        pend = ttk.Treeview(w, columns=("ip", "name"), show="headings", height=5)
        pend.heading("ip", text="IP")
        pend.heading("name", text="Name")
        pend.pack(fill="both", expand=True, padx=8)
        tk.Label(w, text="Approved systems:", font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=8, pady=(12, 0))
        appr = ttk.Treeview(w, columns=("ip", "name", "font"), show="headings", height=6)
        for c, t in (("ip", "IP"), ("name", "Name"), ("font", "Font")):
            appr.heading(c, text=t)
        appr.pack(fill="both", expand=True, padx=8)
        last = {"sig": None}

        def refresh():
            seen, plist = set(), []
            with self.net.lock:
                peers = list(self.net.peers.values())
            for p in peers:
                if (p["ip"] not in self.approved and p["ip"] not in seen and p["ip"] not in self.net.my_ips
                        and p["ip"] not in self.cfg.get("rejected", [])):
                    seen.add(p["ip"])
                    plist.append((p["ip"], p["name"]))
            alist = [(ip, i["name"], i["font"]) for ip, i in sorted(self.approved.items())]
            sig = (tuple(plist), tuple(alist))
            if sig == last["sig"]:
                return
            last["sig"] = sig
            pend.delete(*pend.get_children())
            appr.delete(*appr.get_children())
            for ip, n in plist:
                pend.insert("", "end", iid=ip, values=(ip, n))
            for ip, n, f in alist:
                appr.insert("", "end", iid=ip, values=(ip, n, f))

        def do_approve():
            for iid in pend.selection():
                ip, n = pend.item(iid, "values")
                self.approve(ip, n)
            refresh()

        def do_remove():
            sel = appr.selection()
            if sel and messagebox.askyesno("Remove", "Remove this IP from the messenger?", parent=w):
                for ip in sel:
                    self.remove_ip(ip)
                refresh()

        def do_reject():
            sel = pend.selection()
            if sel:
                rej = self.cfg.setdefault("rejected", [])
                for iid in sel:
                    if iid not in rej:
                        rej.append(iid)
                self.save_cfg()
                last["sig"] = None
                refresh()

        ttk.Button(btns, text="✔ Approve selected", command=do_approve).pack(side="left", padx=8, expand=True)
        ttk.Button(btns, text="✖ Reject selected", command=do_reject).pack(side="left", padx=8, expand=True)
        ttk.Button(btns, text="🗑 Remove approved IP", command=do_remove).pack(side="left", padx=8, expand=True)
        man = tk.Frame(w)
        man.pack(side="bottom", pady=6)
        tk.Label(man, text="IP:").grid(row=0, column=0)
        e_ip = tk.Entry(man, width=16)
        e_ip.grid(row=0, column=1, padx=4)
        tk.Label(man, text="Name:").grid(row=0, column=2)
        e_nm = tk.Entry(man, width=14)
        e_nm.grid(row=0, column=3, padx=4)

        def add_manual():
            ip = e_ip.get().strip()
            try:
                socket.inet_aton(ip)
            except OSError:
                messagebox.showerror("IP", "Invalid IP address.", parent=w)
                return
            self.approve(ip, e_nm.get().strip() or ip)
            e_ip.delete(0, "end")
            e_nm.delete(0, "end")
            refresh()
        ttk.Button(man, text="Add IP", command=add_manual).grid(row=0, column=4, padx=4)

        def tick():
            if w.winfo_exists():
                refresh()
                w.after(2000, tick)
        tick()

    def change_password_dialog(self, parent):
        d = tk.Toplevel(parent)
        d.title("Change admin password")
        d.configure(bg=BG)
        d.transient(parent)
        d.resizable(False, False)
        fields = {}
        for key, text in (("old", "Current password"), ("new", "New password (min 4 characters)"),
                          ("new2", "Confirm new password")):
            tk.Label(d, text=text, bg=BG, anchor="w").pack(fill="x", padx=16, pady=(10, 0))
            e = tk.Entry(d, show="*", width=32)
            e.pack(padx=16)
            fields[key] = e
        msg = tk.Label(d, text="", fg="#c62828", bg=BG, wraplength=260, justify="left")
        msg.pack(padx=16, pady=(8, 0))

        def save(_e=None):
            old, p1, p2 = (fields[k].get() for k in ("old", "new", "new2"))
            if not check_pw(old, self.cfg.get("pw")):
                msg.config(text="Current password is wrong.")
            elif len(p1) < 4:
                msg.config(text="New password is too short (min 4 characters).")
            elif p1 != p2:
                msg.config(text="New passwords do not match.")
            elif p1 == old:
                msg.config(text="New password must be different from the current one.")
            else:
                self.cfg["pw"] = make_pw(p1)
                self.save_cfg()
                self.push_sync()
                messagebox.showinfo("Password", "Password changed.", parent=d)
                d.destroy()
        row = tk.Frame(d, bg=BG)
        row.pack(pady=12)
        ttk.Button(row, text="Save", style="Accent.TButton", command=save).pack(side="left", padx=4)
        ttk.Button(row, text="Cancel", command=d.destroy).pack(side="left", padx=4)
        d.bind("<Return>", save)
        d.bind("<Escape>", lambda _e: d.destroy())
        d.update_idletasks()
        d.geometry(f"+{parent.winfo_rootx() + 20}+{parent.winfo_rooty() + 40}")
        d.lift()
        d.focus_force()
        fields["old"].focus_set()
        d.grab_set()

    # ------------------------------------------------------------ settings
    def open_settings(self):
        if not self.ask_password("Password required to change settings"):
            return
        w = tk.Toplevel(self.root)
        w.title("Settings")
        w.geometry("360x470")
        pad = dict(padx=10, pady=4, anchor="w")
        tk.Label(w, text="Your name:").pack(**pad)
        e_name = tk.Entry(w, width=30)
        e_name.insert(0, self.me_name)
        e_name.pack(padx=10, anchor="w")

        def save_name():
            n = e_name.get().strip()
            if n:
                self.me_name = self.cfg["name"] = self.net.me_name = n
                self.save_cfg()
                self.root.title(f"{APP_NAME} - {n}")
                messagebox.showinfo("Saved", "Name updated.", parent=w)
        ttk.Button(w, text="Save name", command=save_name).pack(**pad)

        auto = tk.BooleanVar(value=self.cfg.get("autostart", False))

        def tog_auto():
            self.cfg["autostart"] = auto.get()
            set_autostart(auto.get())
            self.save_cfg()
        tk.Checkbutton(w, text="Start automatically with Windows", variable=auto, command=tog_auto).pack(**pad)

        if self.role == "admin":
            def change_pw():
                self.change_password_dialog(w)
            ttk.Button(w, text="Change admin password", command=change_pw).pack(**pad)
        else:
            tk.Label(w, text="Admin PC IP:").pack(**pad)
            e_ip = tk.Entry(w, width=20)
            e_ip.insert(0, self.cfg.get("admin_ip", ""))
            e_ip.pack(padx=10, anchor="w")

            def save_ip():
                self.cfg["admin_ip"] = e_ip.get().strip()
                self.save_cfg()
                messagebox.showinfo("Saved", "Restart the messenger for the new IP to take effect.", parent=w)
            ttk.Button(w, text="Save admin IP", command=save_ip).pack(**pad)
            tk.Label(w, text="Password sirf Super Admin PC se change hota hai;\nyahan khud-ba-khud sync ho jata hai.",
                     justify="left", fg="#555555").pack(**pad)

        def uninstall():
            if not messagebox.askyesno("Uninstall", "All messenger data (history, files, config) will be deleted.\n"
                                       "Continue?", parent=w):
                return
            if not self.ask_password("Password required to uninstall"):
                return
            set_autostart(False)
            self.sharing = False
            try:
                self.db.close()
            except Exception:
                pass
            shutil.rmtree(APP_DIR, ignore_errors=True)
            messagebox.showinfo("Uninstall", "Data deleted.\nPlease delete the program file (exe or .py) yourself.")
            os._exit(0)
        tk.Button(w, text="🗑 Uninstall (delete data)", fg="white", bg="#c62828", command=uninstall).pack(
            padx=10, pady=16, anchor="w")

    # ------------------------------------------------------ incoming events
    def i_am_approved(self):
        return self.role == "admin" or any(ip in self.net.approved for ip in self.net.my_ips)

    def update_state(self):
        ok = self.i_am_approved()
        if not ok and self.view != "pending":
            self.current = None
            self.show_view("pending")
        elif ok and self.view == "pending":
            self.show_view("list")

    def poll(self):
        frames = {}
        try:
            while True:
                ev = self.q.get_nowait()
                try:
                    kind = ev[0]
                    if kind == "msg":
                        h, payload, ip = ev[1], ev[2], ev[3]
                        if h.get("type") == "screen_frame":
                            frames[h["from"]] = payload
                        else:
                            self.handle_msg(h, payload, ip)
                    elif kind == "peers":
                        self.sync_peers()
                    elif kind == "sync":
                        self.handle_sync(ev[1])
                    elif kind == "ip_migrated":
                        # A previously-approved contact's IP changed; Net already
                        # carried the approval over in memory, so just persist it
                        # and (if we're admin) push the corrected list out to everyone.
                        self.save_cfg()
                        self.refresh_tree()
                        if self.role == "admin":
                            self.push_sync()
                    elif kind == "queue":
                        self.queue_outbox(*ev[1:])
                    elif kind == "sent":
                        sql = ("DELETE FROM outbox WHERE id=?" if ev[2]
                               else "UPDATE outbox SET attempts=attempts+1 WHERE id=?")
                        self.db.execute(sql, (ev[1],))
                        self.db.commit()
                    elif kind == "retry_done":
                        self.retrying = False
                    elif kind == "fail":
                        names = ", ".join(self.name_of(p) for p in ev[1])
                        messagebox.showwarning("Not delivered", f"Could not deliver to: {names}\nIt will be retried automatically.")
                except Exception:
                    log(traceback.format_exc())
        except queue.Empty:
            pass
        for sid, data in frames.items():
            self.show_frame(sid, data)
        self.root.after(100, self.poll)

    def sync_peers(self):
        with self.net.lock:
            peers = list(self.net.peers.items())
        for pid, p in peers:
            self.upsert_contact(pid, p["name"], p["ip"])
        self.db.commit()
        if self.role == "admin":
            self.push_sync()
        self.refresh_tree()

    def handle_sync(self, h):
        self.approved = h.get("approved") or {}
        self.net.approved = self.approved
        self.cfg["approved"] = self.approved
        if h.get("pw"):
            self.cfg["pw"] = h["pw"]
        if h.get("admin_style"):
            self.cfg["admin_style"] = h["admin_style"]
        self.cfg["admin_id"] = h["from"]
        self.save_cfg()
        self.update_state()
        self.refresh_tree()

    def play_beep(self):
        def run():
            try:
                import winsound
                winsound.Beep(1000, 180)
                winsound.Beep(1300, 180)
            except Exception:
                try:
                    self.root.bell()
                except Exception:
                    pass
        threading.Thread(target=run, daemon=True).start()

    def handle_msg(self, h, payload, ip):
        t, sid, sname = h["type"], h["from"], h["name"]
        self.upsert_contact(sid, sname, ip)
        self.db.commit()
        if t == "group_update":
            self.on_group_update(h, sid)
            return
        if t == "group_delete":
            self.on_group_delete(h, sid)
            return
        if t == "screen_start":
            self.open_viewer(sid, sname)
            return
        if t == "screen_stop":
            self.close_viewer(sid)
            return
        g = h.get("group")
        if g:
            local = self.get_group(g["id"])
            if local is None:                            # first message of a new group
                if self.me_id not in g["members"] or g["id"] in self.cfg.get("gone_groups", []):
                    return
                self.put_group(g["id"], g["name"], g["members"], g.get("owner"))
            elif sid not in local["members"]:            # sender was removed from this group
                return
            chat = g["id"]
        else:
            chat = sid
        path, body = "", h.get("text", "")
        if t in ("image", "file"):
            body = os.path.basename(h.get("filename") or "file")
            path = save_unique(body, payload)
        self.add_row(chat, sid, sname, h["ts"], t, body, path)

        self.play_beep()                                     # always beep
        visible = (self.view == "chat" and self.current == chat and self.root.state() == "normal")
        if self.auto_var.get():                              # auto-open window
            self.show_window()
            if self.view == "list" or self.current is None:
                self.open_chat(chat)
            elif chat != self.current:
                self.unread[chat] = self.unread.get(chat, 0) + 1
        elif not visible:
            self.unread[chat] = self.unread.get(chat, 0) + 1
            preview = {"text": body, "table": "📊 Table", "image": "🖼 Picture",
                       "file": f"📎 {body}"}.get(t, body)
            self.notify(sname if not g else f"{sname} ({g['name']})", preview, chat)
        self.refresh_tree()

    def notify(self, title, text, chat):
        self.root.title(f"● New message - {title}")
        pop = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
        pop.geometry(f"280x70+{sw - 300}+{sh - 130}")
        fr = tk.Frame(pop, bg="#323232", cursor="hand2")
        fr.pack(fill="both", expand=True)
        tk.Label(fr, text=title, fg="white", bg="#323232", font=("Segoe UI", 10, "bold"),
                 anchor="w").pack(fill="x", padx=10, pady=(8, 0))
        tk.Label(fr, text=text[:60], fg="#dddddd", bg="#323232", anchor="w").pack(fill="x", padx=10)

        def click(_e=None):
            pop.destroy()
            self.show_window()
            self.open_chat(chat)
        for w in (fr, *fr.winfo_children()):
            w.bind("<Button-1>", click)
        pop.after(4000, lambda: pop.winfo_exists() and pop.destroy())

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if "--make-icon" in sys.argv:
        write_ico()
        print("btaoo.ico created")
    else:
        App().run()
