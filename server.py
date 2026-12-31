"""Máy chủ DocuHub (quản lý tài liệu). Chỉ cần Python 3.12+ trên Windows, không cần cài thêm gì.

  Mo_May_Chu.pyw                   bấm đúp để bật ngầm và mở trang web
  python server.py                 chạy trong cửa sổ lệnh, cổng 8765
  python server.py --port 9000     đổi cổng
  python server.py --cert a.crt --key a.key     chạy HTTPS
  python server.py --reset-admin   đặt lại mật khẩu admin (dừng máy chủ trước)
  Cai_Dat_File_Server.cmd          cài để chạy bằng SYSTEM từ lúc mở máy (xem HUONG_DAN_FILE_SERVER.md)

Tài khoản, phân quyền và danh sách thư mục nằm trong data\\config.json.
"""
import argparse
import base64
import copy
import ctypes
import gzip
import hashlib
import hmac
import html
import json
import os
import queue
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
import winreg
from collections import Counter, OrderedDict, deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

APP_DIR = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(APP_DIR, "data")
ITER = 310000
SESSION_IDLE = 12 * 3600
MAX_UPLOAD = 4 * 1024 ** 3
MAX_INDEX = 200_000
MAX_CONN, MAX_CONN_IP = 600, 120
LOCK = threading.RLock()
CFG = {}
SESSIONS = {}
FAILS = {}
PBKDF = threading.Semaphore(4)
ACTS = deque(maxlen=300)
SCHEME, PORT = "http", 8765


class Err(Exception):
    def __init__(self, code, msg, tag=None):
        super().__init__(msg)
        self.code, self.msg, self.tag = code, msg, tag


# ---------- cấu hình, mật khẩu ----------
def hash_pw(pw, salt=None, it=ITER):
    salt = salt or base64.b64encode(secrets.token_bytes(16)).decode()
    with PBKDF:
        d = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), it)
    return {"salt": salt, "it": it, "hash": base64.b64encode(d).decode()}


COMMON_PW = {"12345678", "123456789", "1234567890", "87654321", "password", "password1", "password123", "p@ssw0rd", "qwerty123", "qwertyuiop",
             "abc12345", "abcd1234", "admin123", "admin1234", "admin@123", "matkhau123", "iloveyou", "1q2w3e4r", "docuhub123"}


def check_pw(pw, user):
    if len(pw) < 8:
        raise Err(400, "Mật khẩu cần ít nhất 8 ký tự.")
    if pw.lower() in COMMON_PW or pw.lower() == user or len(set(pw)) < 3:
        raise Err(400, "Mật khẩu này quá dễ đoán. Hãy chọn mật khẩu khác.")


def cfg_path():
    return os.path.join(DATA_DIR, "config.json")


def first_pw_path():
    return os.path.join(DATA_DIR, "MAT_KHAU_ADMIN_LAN_DAU.txt")


def store_cfg(c):
    global CFG
    c["rev"] = c.get("rev", 0) + 1
    tmp = cfg_path() + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, cfg_path())
    CFG = c


def load_cfg():
    global CFG
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(cfg_path()):
        with open(cfg_path(), encoding="utf-8") as f:
            CFG = json.load(f)
        return
    admin = {"u": "admin", "name": "Quản trị", "role": "admin", "groups": [], "off": False, **new_admin_pw()}
    store_cfg({"app": "docregistry-server", "id": secrets.token_hex(8), "name": "DocuHub", "users": [admin],
               "rules": [], "mounts": [], "ai": {"mode": "offline", "url": "", "model": "", "key": ""}, "av": {"on": False}})


def new_admin_pw():
    pw = secrets.token_urlsafe(9)
    with open(first_pw_path(), "w", encoding="utf-8") as f:
        f.write(f"Tài khoản: admin\nMật khẩu: {pw}\n\nMuốn đổi thì vào Tệp > Đổi mật khẩu. Đổi xong thì file này tự xóa.\n")
    return hash_pw(pw)


def reset_admin():
    """Đặt mật khẩu ngẫu nhiên mới cho tài khoản admin, mở khóa nếu đang bị khóa. Tạo lại tài khoản nếu đã bị xóa."""
    load_cfg()
    c = copy.deepcopy(CFG)
    u = next((x for x in c["users"] if x["u"] == "admin"), None)
    if not u:
        u = {"u": "admin", "name": "Quản trị", "groups": []}
        c["users"].insert(0, u)
    u.update(role="admin", off=False, **new_admin_pw())
    store_cfg(c)


def lock_data():
    """Thư mục data mới chỉ kế thừa quyền của ổ đĩa, nên giới hạn lại: chỉ SYSTEM và Administrators.
    Chạy bằng tài khoản thường thì phải thêm chính tài khoản đó, nếu không máy chủ không đọc được dữ liệu của mình."""
    try:
        if b"(I)" not in sys_tool("icacls.exe", DATA_DIR).stdout:
            return  # đã được đặt quyền riêng thì giữ nguyên
        who = [SYSTEM_SID, ADMINS_SID]
        if not is_admin():
            who.append(re.search(rb"S-1-[0-9-]+", sys_tool("whoami.exe", "/user", "/fo", "csv", "/nh").stdout)[0].decode())
        r = sys_tool("icacls.exe", DATA_DIR, "/inheritance:r", "/grant:r", *(f"*{s}:(OI)(CI)F" for s in who))
        if r.returncode:
            raise OSError(r.returncode, "icacls")
    except (OSError, TypeError, subprocess.SubprocessError) as e:
        print("Chưa giới hạn được quyền thư mục data:", e)


BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)
HIDDEN = {"quanlytailieu_server", "quanlytailieu_server_v2", "$recycle.bin", "system volume information", "_docregistry", "thumbs.db", "desktop.ini", ".ds_store"}
JUNK = re.compile(r"^(~.*|\.dr_.*\.tmp|.*\.crswap|.*\.tmp|(?=.*[A-F])[0-9A-F]{8})$", re.I)  # file tạm của Office; giữ lại tên dạng 20261230


def bad_name(n):
    if not n or not n.strip():
        return "Chưa nhập tên."
    if BAD_CHARS.search(n) or n in (".", ".."):
        return 'Tên không được chứa \\ / : * ? " < > |'
    if n[-1] in ". ":
        return "Tên không được kết thúc bằng dấu chấm hoặc khoảng trắng."
    if RESERVED.match(n):
        return "Đây là tên Windows giữ riêng."
    return ""


def hidden(n):
    return n.lower() in HIDDEN or n.startswith("~$") or bool(re.match(r"^(\.dr_.*\.tmp|.*\.crswap)$", n, re.I))


def clean_cfg(new, old, me):
    """Kiểm tra cấu hình quản trị viên gửi lên và ghép với phần bí mật đang lưu."""
    c = copy.deepcopy(old)
    c["name"] = str(new["name"]).strip()[:80] or old["name"]
    prev = {u["u"]: u for u in old["users"]}
    users, seen = [], set()
    for x in new["users"]:
        n = str(x["u"]).lower()
        if not re.fullmatch(r"[a-z0-9._-]{2,32}", n) or n in seen:
            raise Err(400, "Tên tài khoản không hợp lệ hoặc bị trùng.")
        seen.add(n)
        u = dict(prev.get(n, {"u": n}))
        u.update(name=str(x.get("name") or "")[:80], role="admin" if x.get("role") == "admin" else "user",
                 groups=[str(g)[:60] for g in x.get("groups") or []], off=bool(x.get("off")))
        if x.get("pw"):
            check_pw(str(x["pw"]), n)
            u.update(hash_pw(str(x["pw"])))
        if "hash" not in u:
            raise Err(400, f"Tài khoản {n} chưa có mật khẩu.")
        users.append(u)
    if not any(u["role"] == "admin" and not u["off"] for u in users):
        raise Err(400, "Phải còn ít nhất một quản trị viên hoạt động.")
    if me not in seen:
        raise Err(400, "Không thể xóa chính tài khoản đang đăng nhập.")
    c["users"] = users
    c["rules"] = [{"path": str(r["path"]).strip("/"), "who": str(r["who"]), "level": min(4, max(0, int(r["level"])))}
                  for r in new["rules"]]
    known = {(m["name"], m["path"]) for m in old["mounts"]}
    mounts, names = [], set()
    for m in new["mounts"]:
        n = str(m["name"]).strip()
        if bad_name(n):
            raise Err(400, bad_name(n))
        if n.lower() in names:
            raise Err(400, f'Tên "{n}" bị trùng.')
        names.add(n.lower())
        path = m["path"] if (n, m["path"]) in known else norm_mount(m["path"])
        mounts.append({"name": n, "path": path, "link": str(m.get("link") or "").strip().rstrip("\\/")})
    c["mounts"] = mounts
    link = str(new.get("shortcut") or "").strip()
    c["shortcut"] = link if link == old.get("shortcut", "") else norm_mount(link) if link else ""
    a = new["ai"]
    if a.get("mode") not in ("offline", "openai", "claude"):
        raise Err(400, "Chế độ AI không hợp lệ.")
    ai = {"mode": a["mode"], "url": str(a.get("url") or "").rstrip("/"), "model": str(a.get("model") or "")}
    if a.get("key"):
        ai.update(key=str(a["key"]), keyfor=ai_target(ai))
    elif ai["mode"] == "offline":
        ai.update(key=old["ai"].get("key", ""), keyfor=key_owner(old["ai"]))
    else:
        ai.update(key=saved_key(old["ai"], ai), keyfor=ai_target(ai))
    c["ai"] = ai
    return c


def ai_target(a):
    """Nơi sẽ nhận API key."""
    return {"claude": "claude", "openai": "openai:" + str(a.get("url") or "").rstrip("/")}.get(a["mode"], "")


def key_owner(a):
    return a.get("keyfor") or ai_target(a)


def saved_key(old, new):
    """Key đã lưu chỉ được gửi tới đúng nơi nó được nhập cho, để không ai đổi địa chỉ rồi hứng được key."""
    return old.get("key", "") if ai_target(new) and key_owner(old) == ai_target(new) else ""


def public_cfg(u):
    c, admin = CFG, u["role"] == "admin"
    subs = subj(u)
    return {
        "user": {k: u.get(k) for k in ("u", "name", "role", "groups")}, "url": best_url(), "alt": name_url(),
        "cfg": {
            "id": c["id"], "name": c["name"], "rev": c["rev"],
            **({"shortcut": c.get("shortcut", "")} if admin else {}),
            "users": [{k: x.get(k) for k in ("u", "name", "role", "groups", "off")} for x in c["users"]] if admin else [],
            "rules": c["rules"] if admin else [r for r in c["rules"] if r["who"] in subs and (not r["path"] or sees(u, r["path"]))],
            "mounts": [{"name": m["name"], "link": m["link"] or (m["path"] if m["path"].startswith("\\\\") else ""),
                        **({"path": m["path"], "rawLink": m["link"]} if admin else {})}
                       for m in c["mounts"] if sees(u, m["name"])],
            "ai": {"mode": c["ai"]["mode"], "model": c["ai"]["model"],
                   **({"url": c["ai"]["url"], "hasKey": bool(c["ai"]["key"])} if admin else {})},
        }}


# ---------- phân quyền (cùng quy tắc với giao diện) ----------
def parent(p):
    return p.rpartition("/")[0]


def subj(u):
    return ["u:" + u["u"], *("g:" + g.lower() for g in u.get("groups") or []), "*"]


def level(u, p):
    if u["role"] == "admin":
        return 4
    s = subj(u)
    me, groups, q = s[0], s[1:-1], p.lower()
    while True:
        r = {x["who"]: x["level"] for x in CFG["rules"] if x["path"].lower() == q}
        if me in r:
            return r[me]
        g = [r[w] for w in groups if w in r]
        if g:
            return max(g)
        if "*" in r:
            return r["*"]
        if not q:
            return 0
        q = parent(q)


def sees(u, p):
    if level(u, p) > 0:
        return True
    s, pre = subj(u), p.lower() + "/" if p else ""
    return any(r["level"] > 0 and r["path"] and r["who"] in s and r["path"].lower().startswith(pre)
               and level(u, r["path"]) > 0 for r in CFG["rules"])


def rule_under(p):
    p = p.lower()
    return any((r["path"].lower() + "/").startswith(p + "/") for r in CFG["rules"])


def need(u, p, lv):
    if level(u, p) < lv:
        raise Err(403, "Bạn không có quyền làm việc này ở thư mục này.")


# ---------- đường dẫn ----------
def inside(a, b):
    """a nằm trong b (hoặc chính là b)."""
    a, b = os.path.normcase(a), os.path.normcase(b).rstrip("\\")
    return a.rstrip("\\") == b or a.startswith(b + "\\")


def protected(real):
    return any(inside(real, d) for d in (APP_DIR, os.path.realpath(DATA_DIR)))


def holds_app(real):
    return any(inside(d, real) for d in (APP_DIR, os.path.realpath(DATA_DIR)))


def mount_of(p):
    n = p.split("/")[0].lower()
    return next((m for m in CFG["mounts"] if m["name"].lower() == n), None)


def resolve(p):
    """Đường dẫn ảo -> đường dẫn thật. Chặn '..', tên ngắn 8.3, symlink và junction."""
    segs = p.split("/")
    for s in segs:
        if bad_name(s):
            raise Err(400, bad_name(s))
    m = mount_of(p)
    if not m:
        raise Err(404, "Không tìm thấy thư mục này.")
    real = os.path.realpath(os.path.join(m["path"], *segs[1:]))
    want = os.path.join(os.path.realpath(m["path"]), *segs[1:])
    if os.path.normcase(real).rstrip("\\") != os.path.normcase(want).rstrip("\\") or protected(real) \
            or any(s.lower() in HIDDEN for s in segs[1:]):
        raise Err(404, "Không tìm thấy file hoặc thư mục.")
    return real


def vpath(v):
    p = str(v or "").strip("/")
    if "//" in p:
        raise Err(400, "Đường dẫn không hợp lệ.")
    return p


def patient(fn, *args):
    """File hay bị giữ trong tích tắc (người khác đang tải, diệt virus đang quét), nên thử lại khoảng 2 giây."""
    for i in range(20):
        try:
            return fn(*args)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.1)


def scan(real):
    dirs, files = [], []
    with os.scandir(real) as it:
        for e in it:
            if hidden(e.name) or e.is_symlink() or e.is_junction():
                continue
            try:
                if e.is_dir():
                    if not protected(e.path):
                        dirs.append(e.name)
                else:
                    s = e.stat()
                    files.append((e.name, s.st_size, s.st_mtime_ns // 1_000_000))
            except OSError:
                continue
    return dirs, files


# ---------- ổ đĩa của máy chủ ----------
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
mpr = ctypes.WinDLL("mpr")
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                            wintypes.DWORD, wintypes.HANDLE]
k32.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID, wintypes.LPVOID]
k32.CancelIoEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
INVALID = wintypes.HANDLE(-1).value
REMOTE = 4


def unc_of(drive):
    buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    return buf.value if mpr.WNetGetConnectionW(drive, buf, ctypes.byref(n)) == 0 else ""


def is_network(path):
    return path.startswith("\\\\") or k32.GetDriveTypeW(path[:3]) == REMOTE


def list_drives():
    out, mask = [], k32.GetLogicalDrives()
    kinds = {2: "Ổ tháo rời", 3: "Ổ cứng", 4: "Ổ mạng", 5: "Ổ CD/DVD", 6: "RAM disk"}
    for i in range(26):
        if mask >> i & 1:
            d = chr(65 + i) + ":"
            t = k32.GetDriveTypeW(d + "\\")
            label = unc_of(d) if t == REMOTE else ""
            if t == 3:
                buf = ctypes.create_unicode_buffer(261)
                if k32.GetVolumeInformationW(d + "\\", buf, 261, None, None, None, None, 0):
                    label = buf.value
            out.append({"path": d + "\\", "kind": kinds.get(t, "Khác"), "label": label})
    return out


def norm_mount(path):
    path = str(path or "").strip().strip('"').replace("/", "\\")
    if re.fullmatch(r"[A-Za-z]:", path):
        path += "\\"
    if not re.match(r"^([A-Za-z]:\\|\\\\[^\\?.][^\\]*\\[^\\]+)", path):
        raise Err(400, r"Nhập đường dẫn đầy đủ, ví dụ D:\TaiLieu, E:\ hoặc \\server\share.")
    path = os.path.normpath(path)
    if path[1] == ":" and k32.GetDriveTypeW(path[:3]) == REMOTE:  # lưu dạng \\server\share để không phụ thuộc chữ cái ổ
        unc = unc_of(path[:2])
        if unc:
            path = (unc + path[2:]).rstrip("\\")
    if not os.path.isdir(path):
        raise Err(400, f"Máy chủ không mở được {path}. Kiểm tra lại đường dẫn hoặc quyền truy cập.")
    if protected(os.path.realpath(path)):
        raise Err(400, "Không thể chia sẻ thư mục của chính chương trình này.")
    return path


# ---------- real-time ----------
class Client:
    def __init__(self, cid, sid):
        self.cid, self.sid = cid, sid
        self.q = queue.Queue(maxsize=500)
        self.dirs = OrderedDict()

    def send(self, msg):
        try:
            self.q.put_nowait(msg)
        except queue.Full:
            pass


CLIENTS = {}
PEND = {"dirs": set(), "acts": []}
PEND_EV = threading.Event()
TOUCHED = {}


def touch(p, until=None):
    TOUCHED[p.lower()] = until or time.time() + 5


def touched(p):
    now, q = time.time(), p.lower()
    while q:
        if TOUCHED.get(q, 0) > now:
            return True
        q = parent(q)
    return False


def emit(dirs, acts=()):
    with LOCK:
        PEND["dirs"].update(dirs)
        PEND["acts"].extend(acts)
        for d in dirs:
            ix = INDEX.get(d.split("/")[0].lower())
            if ix:
                ix["dirty"] = True
    PEND_EV.set()


def act_visible(u, a):
    return sees(u, a["path"]) if a["dir"] else level(u, parent(a["path"])) > 0


def flusher():
    while True:
        PEND_EV.wait()
        time.sleep(0.25)
        with LOCK:
            PEND_EV.clear()
            dirs, acts = PEND["dirs"], PEND["acts"]
            PEND["dirs"], PEND["acts"] = set(), []
            ACTS.extend(acts)
            clients = list(CLIENTS.values())
            now = time.time()
            for k in [k for k, t in TOUCHED.items() if t < now]:
                del TOUCHED[k]
        if len(dirs) > 300:
            dirs = {d.split("/")[0] + "/*" for d in dirs}
        for c in clients:
            u = session_user(c.sid)
            if not u:
                continue
            try:
                ds = [d for d in dirs if d.endswith("/*") or sees(u, d)]
                xs = [a for a in acts if act_visible(u, a)][-50:]
                if ds or xs:
                    c.send({"t": "fs", "dirs": ds, "acts": xs})
            except Exception:
                traceback.print_exc()


def broadcast_cfg():
    with LOCK:
        for c in CLIENTS.values():
            c.send({"t": "cfg"})


def external(p, kind, is_dir=False, to=None):
    """Thay đổi xảy ra ngoài ứng dụng (Explorer, Word...)."""
    final = to or p
    if touched(final) or touched(p):
        touch(final)
        return []
    touch(final)
    return [{"t": int(time.time() * 1000), "by": "", "act": kind, "path": final, "dir": is_dir, "cid": "",
             **({"from": p.rpartition("/")[2]} if to else {})}]


class Watcher(threading.Thread):
    def __init__(self, m):
        super().__init__(daemon=True)
        self.m, self.ok, self.stopped, self.h = m, False, False, None

    def stop(self):
        self.stopped = True
        if self.h:
            k32.CancelIoEx(self.h, None)

    def run(self):
        first = True
        while not self.stopped:
            h = k32.CreateFileW(self.m["path"], 1, 7, None, 3, 0x02000000, None)
            if h != INVALID:
                self.h, self.ok = h, True
                if not first:
                    emit([self.m["name"] + "/*"])
                try:
                    self.read(h)
                finally:
                    self.h, self.ok = None, False
                    k32.CloseHandle(h)
            first = False
            for _ in range(20):
                if self.stopped:
                    return
                time.sleep(0.5)

    def read(self, h):
        buf, n = (wintypes.DWORD * 16384)(), wintypes.DWORD()
        while not self.stopped:
            if not k32.ReadDirectoryChangesW(h, buf, 65536, True, 0x1B, ctypes.byref(n), None, None):
                return
            if self.stopped:
                return
            if not n.value:  # quá nhiều thay đổi cùng lúc
                emit([self.m["name"] + "/*"])
                continue
            raw, i, evs = bytes(memoryview(buf).cast("B")[:n.value]), 0, []
            while True:
                nxt, action, ln = (int.from_bytes(raw[i + j:i + j + 4], "little") for j in (0, 4, 8))
                evs.append((action, raw[i + 12:i + 12 + ln].decode("utf-16-le", "replace").replace("\\", "/")))
                if not nxt:
                    break
                i += nxt
            try:
                self.handle(evs)
            except Exception:
                traceback.print_exc()

    def handle(self, evs):
        dirs, acts, old, root = set(), [], None, self.m["name"]
        for action, rel in evs:
            full = os.path.join(self.m["path"], rel.replace("/", "\\"))
            segs = rel.split("/")
            if protected(full) or any(hidden(s) for s in segs):
                if action == 4:
                    old = rel
                continue
            p, name = root + "/" + rel, segs[-1]
            dirs.add(parent(p))
            junk = bool(JUNK.match(name))
            if action == 4:
                old = rel
            elif action == 5:
                was_junk = old is None or bool(JUNK.match(old.split("/")[-1]))
                if not junk:
                    if was_junk:
                        acts += external(p, "edit")
                    else:
                        acts += external(root + "/" + old, "ren", os.path.isdir(full), p)
                    av_push(p)
                old = None
            elif junk:
                continue
            elif action == 1:
                av_push(p)
                acts += external(p, "add", os.path.isdir(full))
            elif action == 2:
                acts += external(p, "del")
            elif action == 3 and os.path.isfile(full):
                av_push(p)
                acts += external(p, "edit")
        if dirs:
            emit(dirs, acts)


WATCH = {}


def sync_watchers():
    with LOCK:
        want = {(m["name"], m["path"]): m for m in CFG["mounts"]}
        for k in [k for k in WATCH if k not in want]:
            WATCH.pop(k).stop()
        for k, m in want.items():
            if k not in WATCH:
                WATCH[k] = Watcher(m)
                WATCH[k].start()
        for k in [k for k in INDEX if k not in {m["name"].lower() for m in CFG["mounts"]}]:
            del INDEX[k]


def poller():
    """Ổ mạng không phải lúc nào cũng báo thay đổi, nên quét lại các thư mục đang được mở."""
    last = {}
    while True:
        time.sleep(3)
        try:
            with LOCK:
                opened = {d for c in CLIENTS.values() for d in c.dirs}
                mounts = {m["name"].lower(): m for m in CFG["mounts"]
                          if is_network(m["path"]) or not getattr(WATCH.get((m["name"], m["path"])), "ok", False)}
            opened = {d for d in opened if d.split("/")[0].lower() in mounts}
            for d in list(last):
                if d not in opened:
                    del last[d]
            for d in opened:
                try:
                    dirs, files = scan(resolve(d))
                except (OSError, Err):
                    continue
                now = {**{n: (True, 0, 0) for n in dirs}, **{n: (False, s, t) for n, s, t in files}}
                was, last[d] = last.get(d), now
                if was is None or was == now:
                    continue
                acts = []
                for n in now.keys() | was.keys():
                    if JUNK.match(n) or now.get(n) == was.get(n):
                        continue
                    kind = "add" if n not in was else "del" if n not in now else "edit"
                    acts += external(d + "/" + n, kind, (now.get(n) or was.get(n))[0])
                    if kind != "del":
                        av_push(d + "/" + n)
                emit([d], acts)
        except Exception:
            traceback.print_exc()


# ---------- chỉ mục tìm kiếm ----------
INDEX = {}
WALK = {}


def walk(m):
    out, stack = [], [(m["name"], m["path"])]
    while stack and len(out) < MAX_INDEX:
        v, real = stack.pop()
        try:
            dirs, files = scan(real)
        except OSError:
            continue
        for n in dirs:
            out.append((f"{v}/{n}", 1, 0, 0))
            stack.append((f"{v}/{n}", os.path.join(real, n)))
        out.extend((f"{v}/{n}", 0, s, t) for n, s, t in files)
    return out


def mount_index(m):
    key = m["name"].lower()
    with LOCK:
        lk = WALK.setdefault(key, threading.Lock())
    with lk:
        ix, now = INDEX.get(key), time.time()
        if ix and ix["path"] == m["path"]:
            age = now - ix["t"]
            if age < (10 * ix["took"] if ix["dirty"] else 300 if is_network(m["path"]) else 3600):
                return ix["e"]
        ix = {"path": m["path"], "dirty": False, "t": now, "took": 0, "e": []}
        INDEX[key] = ix  # đặt trước khi quét để thay đổi trong lúc quét vẫn được đánh dấu
        ix["e"] = walk(m)
        ix["t"] = time.time()
        ix["took"] = ix["t"] - now
        return ix["e"]


# ---------- quét virus ----------
# Dùng AMSI của Windows, tức là phần mềm diệt virus đang có trên máy (Microsoft Defender, Sophos...).
AV_MAX, AV_CHUNK, AV_KEEP = 256 << 20, 16 << 20, 24 * 3600
AV_SEM = threading.Semaphore(4)
AV_LOCK = threading.Lock()
AV_CTX = []
AV_ENGINE = {"t": 0, "name": ""}
AV_STAT = {"scanned": 0, "errors": 0, "stopped": 0}
AV_JOB = {"running": False, "done": 0, "total": 0, "t": 0, "stop": False}
VERDICT = {}  # đường dẫn viết thường -> (dấu vết file, có virus, lúc quét, đường dẫn)
AV_PEND = {}


class AvError(Exception):
    pass


def av_engine():
    """Tên phần mềm diệt virus sẽ trả lời AMSI, rỗng nếu không có cái nào đang chạy."""
    if time.time() - AV_ENGINE["t"] < 30:
        return AV_ENGINE["name"]
    names, base = [], r"SOFTWARE\Microsoft\AMSI\Providers"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
            ids = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        ids = []
    for i in ids:
        if i.upper() == "{2781761E-28E0-4109-99FE-B9D127C57AFE}":
            if defender_on():
                names.append("Microsoft Defender")
            continue
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\Classes\\CLSID\\" + i) as k:
                names.append(re.sub(r"\s*AMSI.*$", "", winreg.QueryValueEx(k, "")[0]).strip() or i)
        except OSError:
            names.append(i)
    AV_ENGINE.update(t=time.time(), name=", ".join(names))
    return AV_ENGINE["name"]


def defender_on():
    try:
        out = subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", "sc.exe"), "query", "WinDefend"], capture_output=True,
                             timeout=10, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    if not re.search(rb":\s*4\s", out):
        return False
    for key in (r"SOFTWARE\Microsoft\Windows Defender\Real-Time Protection", r"SOFTWARE\Policies\Microsoft\Windows Defender\Real-Time Protection"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                if winreg.QueryValueEx(k, "DisableRealtimeMonitoring")[0]:
                    return False
        except OSError:
            pass
    return True


def amsi_scan(data, name):
    """True nếu phần mềm diệt virus báo dữ liệu này có hại."""
    with AV_LOCK:
        if not AV_CTX:
            dll, ctx = ctypes.WinDLL(os.path.join(os.environ["SystemRoot"], "System32", "amsi.dll")), ctypes.c_void_p()
            dll.AmsiInitialize.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
            dll.AmsiScanBuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, wintypes.ULONG, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
            dll.AmsiInitialize.restype = dll.AmsiScanBuffer.restype = ctypes.c_long
            if dll.AmsiInitialize("DocuHub", ctypes.byref(ctx)) < 0:
                raise AvError("không khởi động được AMSI")
            AV_CTX.extend((dll, ctx))
    dll, ctx = AV_CTX
    r = ctypes.c_int()
    if dll.AmsiScanBuffer(ctx, data, len(data), name, None, ctypes.byref(r)) < 0:
        raise AvError("phần mềm diệt virus không trả lời")
    return r.value >= 32768


def av_on():
    return bool((CFG.get("av") or {}).get("on"))


def scan_file(real, name):
    """True: có virus. False: sạch. None: chưa quét được vì phần mềm diệt virus lỗi hoặc đã tắt."""
    try:
        if not av_engine():
            raise AvError("không có phần mềm diệt virus nào đang chạy")
        with AV_SEM, open(real, "rb") as f:
            tail, left, bad = b"", AV_MAX, False
            while left > 0 and not bad and (chunk := f.read(min(left, AV_CHUNK))):
                bad = amsi_scan(tail + chunk, name)
                tail, left = chunk[-65536:], left - len(chunk)
    except AvError as e:
        if not AV_STAT["errors"]:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), "Chưa quét được virus:", e, flush=True)
        AV_STAT["errors"] += 1
        return None
    except OSError as e:
        if e.winerror not in (225, 226):  # hai mã này là phần mềm diệt virus tự chặn khi mở file
            raise
        bad = True
    AV_STAT["scanned"] += 1
    return bad


def mark(st):
    return st.st_mtime_ns, st.st_size


def verdict(p, real):
    """Kết quả quét của một file, quét lại khi file đổi hoặc sau 24 giờ. File có virus được báo cho mọi người thấy thư mục đó."""
    sig, key = mark(os.stat(real)), p.lower()
    old = VERDICT.get(key)
    if old and old[0] == sig and time.time() - old[2] < AV_KEEP:
        return old[1]
    bad = scan_file(real, p.rpartition("/")[2])
    if bad is None:
        return False
    if len(VERDICT) > 300_000:
        for k in [k for k, v in list(VERDICT.items()) if not v[1]]:
            VERDICT.pop(k, None)
    VERDICT[key] = (sig, bad, time.time(), p)
    if bad and not (old and old[0] == sig and old[1]):
        audit("", {"act": "virus", "path": p})
        emit([parent(p)], [{"t": int(time.time() * 1000), "by": "", "act": "virus", "path": p, "dir": False, "cid": ""}])
    return bad


def av_push(p, wait=1.0, tries=0):
    if av_on() and len(AV_PEND) < 100_000:
        AV_PEND[p.lower()] = (p, time.time() + wait, tries)


def av_worker():
    """Quét file vừa được thêm hoặc sửa từ Explorer, Word, máy khác..."""
    while True:
        time.sleep(0.3)
        now = time.time()
        for key, (p, due, tries) in list(AV_PEND.items()):
            if due > now:
                continue
            AV_PEND.pop(key, None)
            if not av_on():
                continue
            try:
                real = resolve(p)
                if os.path.isdir(real):  # cả thư mục được chép vào thì Windows chỉ báo thư mục ngoài cùng
                    dirs, files = scan(real)
                    for n in [*dirs, *(f[0] for f in files)]:
                        av_push(f"{p}/{n}", 0)
                else:
                    verdict(p, real)
            except PermissionError:  # file đang được chép dở
                if tries < 10:
                    av_push(p, 3, tries + 1)
            except (OSError, Err):
                pass
            except Exception:
                traceback.print_exc()


def av_full():
    try:
        todo = []
        for m in list(CFG["mounts"]):
            todo += [e[0] for e in walk(m) if not e[1]]
        AV_JOB["total"] = len(todo)
        for p in todo:
            if AV_JOB["stop"] or not av_on():
                break
            try:
                verdict(p, resolve(p))
            except (OSError, Err):
                pass
            AV_JOB["done"] += 1
    except Exception:
        traceback.print_exc()
    finally:
        AV_JOB.update(running=False, t=int(time.time() * 1000))


def av_start():
    with LOCK:
        if AV_JOB["running"]:
            return
        AV_JOB.update(running=True, done=0, total=0, stop=False)
    threading.Thread(target=av_full, daemon=True).start()


def av_state():
    bad = []
    for key, v in list(VERDICT.items()):
        if v[1]:
            try:
                if mark(os.stat(resolve(v[3]))) == v[0]:
                    bad.append(v[3])
                    continue
            except PermissionError:
                bad.append(v[3])
                continue
            except (OSError, Err):
                pass
            VERDICT.pop(key, None)  # đã xóa, đổi tên hoặc sửa: lần mở sau sẽ quét lại
    return {"on": av_on(), "engine": av_engine(), **AV_STAT, "bad": sorted(bad)[:100],
            "job": {k: AV_JOB[k] for k in ("running", "done", "total", "t")}}


def set_av(on):
    if on and not av_engine():
        raise Err(400, "Máy chủ chưa có phần mềm diệt virus nào đang chạy. Hãy bật Microsoft Defender hoặc phần mềm tương đương trước.")
    with LOCK:
        c = copy.deepcopy(CFG)
        c["av"] = {"on": on}
        store_cfg(c)
        VERDICT.clear()
        AV_PEND.clear()
        AV_STAT.update(scanned=0, errors=0, stopped=0)
    broadcast_cfg()


# ---------- mở bằng ứng dụng trên máy người dùng ----------
# Trình duyệt gửi cho DocuHub Mở File một vé dùng một lần; chương trình đổi lấy khóa chỉ dùng được cho đúng một file.
OPEN_LAUNCH, OPEN_KEYS = {}, {}
OPEN_LOCK = threading.Lock()
OPEN_SRC = os.path.join(APP_DIR, "DocuHub_Mo_File.cs")
RISKY = set("exe com scr pif bat cmd ps1 psm1 psd1 vbs vbe js jse wsf wsh ws hta msi msp mst msix msixbundle appx appxbundle lnk url website scf reg inf jar jnlp "
            "cpl dll ocx sys msc chm hlp gadget application appref-ms settingcontent-ms library-ms searchconnector-ms search-ms theme themepack diagcab "
            "py pyw pyz iso img vhd vhdx rdp xll wll sct job".split())


DEVICES, WAITERS = {}, {}  # máy đã cài DocuHub Mở File: mã máy (băm của khóa) -> tài khoản; và hàng chờ của máy đang trực


def devices_path():
    return os.path.join(DATA_DIR, "devices.json")


def load_devices():
    DEVICES.clear()
    try:
        with open(devices_path(), encoding="utf-8") as f:
            DEVICES.update(json.load(f))
    except (OSError, ValueError):
        pass


def device_id(key):
    return hashlib.sha256(str(key).encode()).hexdigest()


def device_user(i):
    """Khóa máy hết tác dụng khi tài khoản bị khóa, đổi mật khẩu, hoặc 90 ngày không mở file nào."""
    d = DEVICES.get(i)
    return ticket_user({**d, "exp": d["t"] + 90 * 86400}) if d else None


def pair_device(key, u):
    """Nhận lại khóa cũ nếu còn dùng được cho đúng tài khoản này, không thì cấp khóa mới."""
    with LOCK:
        i = device_id(key)
        old = device_user(i) if key else None
        if not old or old["u"] != u["u"]:
            key = secrets.token_urlsafe(32)
            i = device_id(key)
        elif time.time() - DEVICES[i]["t"] < 86400:
            return key, i
        DEVICES[i] = {"u": u["u"], "hash": u["hash"], "t": time.time()}
        for k in [k for k in DEVICES if not device_user(k)]:
            del DEVICES[k]
        mine = sorted((k for k, d in DEVICES.items() if d["u"] == u["u"]), key=lambda k: DEVICES[k]["t"])
        for k in mine[:-20]:
            del DEVICES[k]
        tmp = devices_path() + ".new"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(DEVICES, f)
        os.replace(tmp, devices_path())
    return key, i


def make_ticket(box, u, p, life):
    now, t = time.time(), secrets.token_urlsafe(32)
    with LOCK:
        for k in [k for k, v in box.items() if v["exp"] < now]:
            del box[k]
        mine = [k for k, v in box.items() if v["u"] == u["u"]]
        for k in mine[:-199]:
            del box[k]
        box[t] = {"u": u["u"], "hash": u["hash"], "p": p, "exp": now + life, "claimed": False}
    return t


def ticket_user(t):
    """Người giữ vé, nếu vé còn hạn và tài khoản chưa bị khóa hay đổi mật khẩu."""
    if not t or t["exp"] < time.time():
        return None
    u = next((x for x in CFG["users"] if x["u"] == t["u"]), None)
    return u if u and not u["off"] and u["hash"] == t["hash"] else None


def build_opener(define=""):
    """Biên dịch DocuHub Mở File bằng trình biên dịch C# có sẵn trong Windows, kèm địa chỉ của máy chủ này."""
    text = lambda s: json.dumps(s)  # chỉ gồm ASCII và \uXXXX nên cũng là chuỗi C# hợp lệ
    conf = ('using System.Reflection;\n[assembly: AssemblyTitle("DocuHub M\\u1edf File")]\n[assembly: AssemblyProduct("DocuHub")]\n[assembly: AssemblyVersion("1.0.0.0")]\n'
            "static class Conf {\n  public const string Id = %s;\n  public static readonly string[] Urls = { %s };\n  public static readonly string[] Risky = { %s };\n}\n"
            % (text(CFG["id"]), ", ".join(map(text, all_urls())), ", ".join(map(text, sorted(RISKY)))))
    with open(OPEN_SRC, "rb") as f:
        sig = hashlib.sha256(f.read() + conf.encode() + define.encode()).hexdigest()[:16]
    folder = os.path.join(DATA_DIR, "open")
    exe = os.path.join(folder, f"{sig}.exe")
    with OPEN_LOCK:
        if not os.path.exists(exe):
            shutil.rmtree(folder, ignore_errors=True)
            os.makedirs(folder, exist_ok=True)
            net = os.path.join(os.environ["SystemRoot"], "Microsoft.NET")
            csc = next((p for d in ("Framework64", "Framework") if os.path.exists(p := os.path.join(net, d, "v4.0.30319", "csc.exe"))), None)
            if not csc:
                raise Err(503, "Máy chủ thiếu .NET Framework 4 nên chưa tạo được chương trình.")
            with open(os.path.join(folder, "Conf.cs"), "w", encoding="ascii") as f:
                f.write(conf)
            args = [csc, "/nologo", "/target:winexe", "/optimize+", "/codepage:65001", f"/out:{sig}.tmp", "/r:System.Web.Extensions.dll", "/r:System.Security.dll"]
            icon = re.search(rb'<link rel="icon"[^>]*base64,([^"]+)"', page()["raw"])
            if icon:
                png = base64.b64decode(icon[1])
                with open(os.path.join(folder, "app.ico"), "wb") as f:
                    f.write(struct.pack("<HHHBBBBHHII", 0, 1, 1, 64, 64, 0, 0, 1, 32, len(png), 22) + png)
                args.append("/win32icon:app.ico")
            if define:
                args.append("/define:" + define)
            r = subprocess.run([*args, "Conf.cs", OPEN_SRC], cwd=folder, capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
            if r.returncode:
                print("Không tạo được DocuHub Mở File:", r.stdout.decode("oem", "replace"), flush=True)
                raise Err(503, "Máy chủ chưa tạo được chương trình. Quản trị viên xem data\\server.log.")
            os.replace(os.path.join(folder, f"{sig}.tmp"), exe)
        with open(exe, "rb") as f:
            return f.read()


# ---------- phiên đăng nhập ----------
def session_user(sid):
    s = SESSIONS.get(sid)
    if not s or s["exp"] < time.time():
        SESSIONS.pop(sid, None)
        return None
    u = next((x for x in CFG["users"] if x["u"] == s["u"]), None)
    if not u or u["off"] or u["hash"] != s["hash"]:
        SESSIONS.pop(sid, None)
        return None
    return u


def my_ips():
    try:
        ips = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        ips = set()
    return sorted(i for i in ips if not i.startswith(("127.", "169.254.")))


def main_ip():
    """IP của card mạng đang dùng để ra ngoài (không gửi gói tin nào)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return ""


def name_url():
    return f"{SCHEME}://{socket.gethostname()}:{PORT}"


def all_urls():
    """IP đang dùng trước vì máy khác có thể không tra được tên máy, rồi tên máy, rồi các IP còn lại.
    Chạy HTTPS thì tên máy trước, vì chứng chỉ thường cấp theo tên."""
    host, ip = socket.gethostname(), main_ip()
    names = [host] if "." in host else [host, host + ".local"]
    first = [ip] if ip else []
    top = names + first if SCHEME == "https" else first + names
    return [f"{SCHEME}://{h}:{PORT}" for h in top + [i for i in my_ips() if i != ip]]


def best_url():
    return all_urls()[0]


# ---------- file mở nhanh ----------
LINK_NAME = "Mở DocuHub.html"
LINK_EVERY = 15
LINK = {"error": ""}
LINK_HTML = """<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mở DocuHub</title>
<style>body{font:15px/1.5 "Segoe UI",sans-serif;background:#f3f3f3;display:grid;place-items:center;min-height:90vh;margin:0}main{background:#fff;border:1px solid #d5d5d5;border-radius:10px;padding:26px 28px;width:min(430px,86vw)}h1{font-size:21px;margin:0 0 8px}a{display:block;margin:6px 0}button{font:inherit;padding:6px 14px}</style></head>
<body><main><h1></h1><p id="m">Đang tìm máy chủ…</p><div id="l"></div></main><script>/*docregistry-link*/
const D=__DATA__;document.querySelector('h1').textContent=D.name;
const ask=async u=>{const c=new AbortController(),t=setTimeout(()=>c.abort(),4000);try{const r=await fetch(u+'/api/ping',{signal:c.signal,credentials:'omit'});return(await r.json()).id===D.id}catch{return false}finally{clearTimeout(t)}};
(async()=>{const w=D.urls.map(ask);for(let i=0;i<w.length;i++)if(await w[i])return location.replace(D.urls[i]+'/');
document.getElementById('m').textContent='Chưa tìm thấy máy chủ. Kiểm tra máy "'+D.host+'" đang bật và bạn đang ở trong mạng công ty, rồi thử lại. Bạn cũng có thể bấm từng địa chỉ:';const l=document.getElementById('l');
for(const u of D.urls){const a=document.createElement('a');a.href=u;a.textContent=u;l.append(a)}const b=document.createElement('button');b.textContent='Thử lại';b.onclick=()=>location.reload();l.append(b)})()</script></body></html>
"""


def link_html():
    data = {"id": CFG["id"], "name": CFG["name"], "host": socket.gethostname(), "urls": all_urls()}
    return LINK_HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))


def write_link():
    """Ghi lại file mở nhanh khi địa chỉ đổi hoặc file bị mất. Không ghi đè file lạ trùng tên."""
    folder = CFG.get("shortcut")
    if not folder:
        LINK["error"] = ""
        return
    path, text = os.path.join(folder, LINK_NAME), link_html()
    try:
        old = None
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                old = f.read()
            if "/*docregistry-link*/" not in old:
                raise OSError(None, f'đã có file khác tên "{LINK_NAME}" ở đó')
        if old != text:
            tmp = os.path.join(folder, f".dr_{secrets.token_hex(8)}.tmp")
            try:
                with open(tmp, "x", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                patient(os.replace, tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        LINK["error"] = ""
    except OSError as e:
        LINK["error"] = e.strerror or str(e)


def linker():
    while True:
        try:
            write_link()
        except Exception:
            traceback.print_exc()
        time.sleep(LINK_EVERY)


def unc_by_name(path):
    r"""\\IP\share -> \\TÊN\share nếu tìm được tên máy và mở được bằng tên."""
    m = re.match(r"^\\\\(\d+\.\d+\.\d+\.\d+)(\\.+)$", path)
    if not m:
        return ""
    try:
        name = socket.gethostbyaddr(m[1])[0]
    except OSError:
        return ""
    new = "\\\\" + name + m[2]
    return new if not re.match(r"^[\d.]+$", name) and os.path.isdir(new) else ""


# ---------- máy chủ: tự chạy, tường lửa, khởi động lại ----------
ARGS = []
STARTED = time.time()
STARTER = os.path.join(APP_DIR, "Mo_May_Chu.pyw")
RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "QuanLyTaiLieu"
FW_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
PRIVATE_NETS = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"


# ---------- chạy như dịch vụ hệ thống (tác vụ Windows, tài khoản SYSTEM) ----------
TASK = "DocuHub"
SERVICE = False  # True khi được giám sát bởi supervise()
SYSTEM_SID, ADMINS_SID, USERS_SID = "S-1-5-18", "S-1-5-32-544", "S-1-5-32-545"
TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Máy chủ tài liệu DocuHub</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>10</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>%s</Command><Arguments>%s</Arguments><WorkingDirectory>%s</WorkingDirectory></Exec></Actions>
</Task>
"""


def sys_tool(name, *args):
    return subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", name), *args], capture_output=True, timeout=600,
                          creationflags=subprocess.CREATE_NO_WINDOW)


def must_run(what, name, *args):
    r = sys_tool(name, *args)
    if r.returncode:
        raise OSError(r.returncode, f"{what}: {(r.stderr or r.stdout).decode('oem', 'replace').strip()}")


def is_admin():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def supervise(args):
    """Giữ máy chủ luôn chạy: khởi động lại khi được yêu cầu (mã 3) hoặc khi bị lỗi, dừng hẳn khi được yêu cầu (mã 0)."""
    os.makedirs(DATA_DIR, exist_ok=True)
    log = os.path.join(DATA_DIR, "server.log")
    while True:
        mode = "wb" if os.path.exists(log) and os.path.getsize(log) > 2_000_000 else "ab"
        with open(log, mode) as f:  # giữ đầu ghi của stdin: tiến trình này mất thì máy chủ con tự thoát theo
            p = subprocess.Popen([python_exe(), "-E", "-s", "-B", os.path.join(APP_DIR, "server.py"), *args, "--child", "--wait"], cwd=APP_DIR,
                                 stdin=subprocess.PIPE, stdout=f, stderr=f, creationflags=subprocess.CREATE_NO_WINDOW)
            code = p.wait()
        if code == 0:
            return 0
        if code != 3:
            time.sleep(5)


def follow_parent():
    try:
        while os.read(0, 1):
            pass
    except OSError:
        pass
    os._exit(4)


def task_xml(args):
    line = subprocess.list2cmdline(["-E", "-s", "-B", os.path.join(APP_DIR, "server.py"), *args, "--supervise"])
    return TASK_XML % tuple(html.escape(x, quote=False) for x in (python_exe(), line, APP_DIR))


def install_problem(exe, app, host, port):
    """Lý do chưa cài được, rỗng nếu cài được."""
    homes = [os.path.realpath(os.environ[k]) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432") if os.environ.get(k)]
    if not any(inside(os.path.realpath(exe), h) for h in homes):
        return ("Python đang nằm ở nơi người dùng thường sửa được:\n  " + exe + "\nDịch vụ chạy bằng quyền SYSTEM nên Python phải nằm trong Program Files."
                "\nCài lại Python, chọn 'Customize installation' rồi 'Install Python for all users'.")
    if app.startswith("\\\\") or is_network(app) or len(os.path.splitdrive(app)[1].strip("\\")) == 0:
        return "Hãy đặt DocuHub trong một thư mục riêng trên ổ đĩa của máy này, ví dụ D:\\DocuHub."
    if port_used(host, port):
        return f"Cổng {port} đang được dùng. Nếu DocuHub đang chạy, vào Quản trị > Máy chủ > Dừng, rồi cài lại."
    return ""


def lock_all():
    """Chương trình: SYSTEM và Administrators toàn quyền, người khác chỉ đọc. data: chỉ SYSTEM và Administrators."""
    full = [f"*{s}:(OI)(CI)F" for s in (SYSTEM_SID, ADMINS_SID)]
    owner = ("/setowner", "*" + ADMINS_SID, "/T", "/C", "/Q")
    for d in [APP_DIR] + ([] if inside(DATA_DIR, APP_DIR) else [DATA_DIR]):
        must_run("đổi chủ sở hữu", "icacls.exe", d, *owner)
        must_run("đặt quyền", "icacls.exe", d, "/inheritance:r", "/grant:r", *full)
        if os.listdir(d):  # xóa mọi quyền riêng còn sót trên file bên trong, kể cả của tài khoản đã chép file
            must_run("đặt quyền", "icacls.exe", os.path.join(d, "*"), "/reset", "/T", "/C", "/Q")
    must_run("đặt quyền data", "icacls.exe", DATA_DIR, "/inheritance:r", "/grant:r", *full)
    for d in (APP_DIR, DATA_DIR):  # bỏ quyền riêng của tài khoản khác trên chính thư mục này
        for sid in set(other_sids(d)):
            must_run("bỏ quyền cũ", "icacls.exe", d, "/remove", "*" + sid)
    must_run("đặt quyền", "icacls.exe", APP_DIR, "/grant", f"*{USERS_SID}:(OI)(CI)RX")


def other_sids(path):
    """SID có tên trong quyền của thư mục, trừ SYSTEM và Administrators."""
    sd = ctypes.c_void_p()
    adv = ctypes.WinDLL("advapi32")
    if adv.GetNamedSecurityInfoW(ctypes.c_wchar_p(path), 1, 4, None, None, None, None, ctypes.byref(sd)):
        raise OSError(None, "không đọc được quyền của " + path)
    text = ctypes.c_wchar_p()
    try:
        adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 4, ctypes.byref(text), None)
        who = re.findall(r"\(\w+;[^)]*;([^;)]+)\)", text.value or "")
    finally:
        k32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        k32.LocalFree(sd)
    alias = {"BU": USERS_SID, "AU": "S-1-5-11", "WD": "S-1-1-0", "IU": "S-1-5-4", "CO": "S-1-3-0", "CG": "S-1-3-1", "PU": "S-1-5-32-547"}
    return [alias.get(w, w) for w in who if w not in ("SY", "BA", SYSTEM_SID, ADMINS_SID) and (w in alias or w.startswith("S-1-"))]


def install(a, args):
    if not is_admin():
        print("Cần quyền Administrator. Bấm chuột phải vào Cai_Dat_File_Server.cmd, chọn Run as administrator.")
        return 1
    bad = install_problem(python_exe(), APP_DIR, a.host, a.port)
    if bad:
        print("CHƯA CÀI.", bad)
        return 1
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        print("1/4 Khóa quyền thư mục chương trình và data…")
        lock_all()
        print("2/4 Tạo tác vụ Windows chạy bằng SYSTEM lúc mở máy…")
        xml = os.path.join(DATA_DIR, "task.xml")
        with open(xml, "w", encoding="utf-16") as f:
            f.write(task_xml(args))
        try:
            must_run("tạo tác vụ", "schtasks.exe", "/create", "/tn", TASK, "/xml", xml, "/f")
        finally:
            os.remove(xml)
        print("3/4 Mở cổng tường lửa cho mạng nội bộ…")
        if not fw_state()["ours"]:
            must_run("mở cổng", "netsh.exe", *fw_args(True))
        print("4/4 Bật DocuHub…")
        must_run("bật tác vụ", "schtasks.exe", "/run", "/tn", TASK)
    except (OSError, subprocess.SubprocessError) as e:
        print("LỖI:", e.strerror if isinstance(e, OSError) and e.strerror else e)
        return 1
    end = time.time() + 40
    while not alive(f"{SCHEME}://localhost:{PORT}"):
        if time.time() > end:
            print(f"Tác vụ đã tạo nhưng DocuHub chưa trả lời. Xem {os.path.join(DATA_DIR, 'server.log')}")
            return 1
        time.sleep(0.5)
    print(f"\nXONG. DocuHub đang chạy và tự chạy mỗi khi mở máy.\n  Địa chỉ: {best_url()}")
    if os.path.exists(first_pw_path()):
        print(f"  Mật khẩu admin nằm trong: {first_pw_path()}")
    return 0


def uninstall():
    if not is_admin():
        print("Cần quyền Administrator.")
        return 1
    sys_tool("schtasks.exe", "/end", "/tn", TASK)
    if sys_tool("schtasks.exe", "/delete", "/tn", TASK, "/f").returncode:
        print("Không tìm thấy tác vụ DocuHub.")
        return 1
    print("Đã gỡ tác vụ DocuHub. Dữ liệu và quyền thư mục giữ nguyên.")
    return 0


def can_read_data():
    try:
        os.listdir(DATA_DIR)
        return not os.path.exists(cfg_path()) or os.access(cfg_path(), os.R_OK)
    except FileNotFoundError:
        return True
    except OSError:
        return False


def python_exe(name="python.exe"):
    p = os.path.join(os.path.dirname(sys.executable), name)
    return p if os.path.exists(p) else sys.executable


def spawn(args):
    """Chạy máy chủ ngầm, tách khỏi chương trình đang gọi. Lỗi ghi vào data\\server.log."""
    os.makedirs(DATA_DIR, exist_ok=True)
    log = os.path.join(DATA_DIR, "server.log")
    mode = "wb" if os.path.exists(log) and os.path.getsize(log) > 2_000_000 else "ab"
    cmd = [python_exe(), "-B", os.path.join(APP_DIR, "server.py"), *args, "--wait"]
    base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    with open(log, mode) as f:
        kw = {"cwd": APP_DIR, "stdin": subprocess.DEVNULL, "stdout": f, "stderr": f}
        try:
            return subprocess.Popen(cmd, creationflags=base | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
        except PermissionError:
            return subprocess.Popen(cmd, creationflags=base, **kw)


def auto_cmd():
    return subprocess.list2cmdline([python_exe("pythonw.exe"), "-B", STARTER, "--auto", *ARGS])


def auto_value():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0]
    except OSError:
        return ""


def set_auto(on):
    if on:
        cmd = auto_cmd()
        if len(cmd) > 260:
            raise Err(400, "Đường dẫn thư mục chương trình quá dài để Windows tự chạy. Chuyển chương trình sang thư mục ngắn hơn.")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
    elif auto_value():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, RUN_NAME)


def fw_name():
    return f"Quan ly tai lieu {PORT}"


def fw_rules():
    out = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, FW_KEY) as k:
        for i in range(winreg.QueryInfoKey(k)[1]):
            out.append(str(winreg.EnumValue(k, i)[1]))
    return out


def fw_state():
    """Đọc luật tường lửa Windows áp dụng cho cổng và chương trình này."""
    allow, block, ours, exe = set(), set(), False, os.path.normcase(python_exe())
    try:
        rules = fw_rules()
    except OSError:
        return {"known": False, "open": [], "blocked": [], "ours": False}
    for r in rules:
        f = {}
        for x in r.split("|")[1:]:
            a, _, b = x.partition("=")
            f.setdefault(a, []).append(b)
        if f.get("Active") != ["TRUE"] or f.get("Dir") != ["In"] or f.get("Protocol", ["6"]) != ["6"]:
            continue
        if "App" in f and os.path.normcase(os.path.expandvars(f["App"][0])) != exe or "Svc" in f or "AppPkgId" in f:
            continue
        if "LPort" in f and str(PORT) not in f["LPort"] or not ("App" in f or "LPort" in f):
            continue
        (allow if f.get("Action") == ["Allow"] else block).update(f.get("Profile", ["Domain", "Private", "Public"]))
        ours = ours or f.get("Name") == [fw_name()]
    return {"known": True, "open": sorted(allow - block), "blocked": sorted(block), "ours": ours}


def elevate(exe, params):
    """Chạy một lệnh với quyền Administrator. Windows hiện hộp hỏi trên màn hình máy chủ."""
    sh = ctypes.WinDLL("shell32").ShellExecuteW
    sh.restype = ctypes.c_void_p
    sh.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    return (sh(None, "runas", exe, params, None, 0) or 0) > 32


def fw_args(on):
    a = ["advfirewall", "firewall", "add" if on else "delete", "rule", "name=" + fw_name()]
    return a + ["dir=in", "action=allow", "protocol=TCP", f"localport={PORT}", "remoteip=" + PRIVATE_NETS, "profile=any"] if on else a


def set_firewall(on):
    if fw_state()["ours"] == on:
        return
    if is_admin():
        must_run("đổi tường lửa", "netsh.exe", *fw_args(on))
        return
    rule = subprocess.list2cmdline(fw_args(on))
    if not elevate(os.path.join(os.environ["SystemRoot"], "System32", "netsh.exe"), rule):
        raise Err(403, "Chưa thay đổi gì vì hộp hỏi quyền của Windows chưa được đồng ý.")
    for _ in range(40):
        if fw_state()["ours"] == on:
            return
        time.sleep(0.2)
    raise Err(500, "Windows chưa áp dụng thay đổi tường lửa.")


def leave(again):
    """Tắt máy chủ sau khi đã trả lời xong; bật lại nếu cần."""
    time.sleep(0.5)
    if SERVICE:
        os._exit(3 if again else 0)
    try:
        if again:
            spawn(ARGS)
    except OSError:
        traceback.print_exc()
        return  # không bật lại được thì thà giữ bản đang chạy
    os._exit(0)


def options(argv):
    ap = argparse.ArgumentParser(description="Máy chủ DocuHub")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=DATA_DIR)
    ap.add_argument("--cert")
    ap.add_argument("--key")
    ap.add_argument("--reset-admin", action="store_true", help="đặt lại mật khẩu admin rồi thoát")
    ap.add_argument("--install", action="store_true", help="cài để chạy bằng SYSTEM từ lúc mở máy (cần quyền Administrator)")
    ap.add_argument("--uninstall", action="store_true", help="gỡ tác vụ chạy cùng Windows, giữ nguyên dữ liệu")
    ap.add_argument("--supervise", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--wait", action="store_true", help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def port_used(host, port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def alive(url):
    try:
        ctx = ssl._create_unverified_context() if url.startswith("https") else None  # chỉ hỏi chính máy này
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx)).open(url + "/api/ping", timeout=3) as r:
            return bool(json.load(r).get("id"))
    except (OSError, ValueError):
        return False


def launch(argv):
    """Dùng cho Mo_May_Chu.pyw. --auto: Windows tự chạy, không mở trang web."""
    global DATA_DIR
    auto, argv = "--auto" in argv, [x for x in argv if x != "--auto"]
    a = options(argv)
    DATA_DIR = os.path.abspath(a.data)
    url = f"{'https' if a.cert else 'http'}://localhost:{a.port}"
    if not alive(url):
        p, end = None, time.time() + 30
        if can_read_data():
            p = spawn(argv)
        elif auto or not elevate(os.path.join(os.environ["SystemRoot"], "System32", "schtasks.exe"), f"/run /tn {TASK}"):
            if not auto:
                ctypes.windll.user32.MessageBoxW(None, "DocuHub trên máy này chạy bằng tài khoản hệ thống. Hãy nhờ người có quyền Administrator bật.", "DocuHub", 0x10)
            return
        while not alive(url):
            if p and p.poll() is not None or time.time() > end:
                if not auto:
                    ctypes.windll.user32.MessageBoxW(None, f"Chưa bật được máy chủ. Có thể cổng {a.port} đang bị chương trình khác dùng.\n\nChi tiết: {os.path.join(DATA_DIR, 'server.log')}", "DocuHub", 0x10)
                return
            time.sleep(0.3)
    if not auto:
        webbrowser.open(url)


def audit(ip, a):
    path = os.path.join(DATA_DIR, "activity.log")
    try:
        with LOCK:
            if os.path.exists(path) and os.path.getsize(path) > 5_000_000:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ip": ip, **a}, ensure_ascii=False) + "\n")
    except OSError:
        traceback.print_exc()


MEDIA = {"mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "mp3": "audio/mpeg",
         "wav": "audio/wav", "ogg": "audio/ogg", "m4a": "audio/mp4", "flac": "audio/flac", "aac": "audio/aac"}
CSP = ("default-src 'self'; script-src 'self' %s 'wasm-unsafe-eval' blob:; style-src 'self' 'unsafe-inline' "
       "blob: data:; img-src 'self' blob: data:; font-src 'self' blob: data:; media-src 'self' blob:; worker-src blob:; "
       "connect-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
PAGE = {"mtime": None, "raw": b"", "gz": b"", "csp": ""}
SAFE_HEAD = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
             "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}


def csp_for(raw):
    """Chỉ cho chạy đúng các đoạn script có sẵn trong trang (theo mã băm); script bị chèn thêm sẽ bị trình duyệt chặn."""
    code = re.findall(rb"<script>(.*?)</script>", raw.replace(b"\r\n", b"\n"), re.S)
    return CSP % " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(x).digest()).decode()}'" for x in code)


def page():
    path = os.path.join(APP_DIR, "index.html")
    mt = os.path.getmtime(path)
    if PAGE["mtime"] != mt:
        with open(path, "rb") as f:
            raw = f.read()
        PAGE.update(mtime=mt, raw=raw, gz=gzip.compress(raw, 6), csp=csp_for(raw))
    return PAGE


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Không đi theo chuyển hướng, vì API key sẽ bị gửi kèm sang địa chỉ khác."""
    def redirect_request(self, *a):
        return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DocServer"
    sys_version = ""
    timeout = 90

    def log_message(self, *a):
        pass

    # ----- khung -----
    def end_headers(self):
        for k, v in SAFE_HEAD.items():
            self.send_header(k, v)
        super().end_headers()

    def reply(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None, gz=False):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            gz = len(body) > 2000 and "gzip" in self.headers.get("Accept-Encoding", "")
            if gz:
                body = gzip.compress(body, 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        headers = {"Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'", **(headers or {})}
        if gz:
            self.send_header("Content-Encoding", "gzip")
        if self.close_connection:
            self.send_header("Connection", "close")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        self.left, self.started, self.user, self.sid, self.ticket = 0, False, None, "", ""
        size = self.headers.get_all("Content-Length") or ["0"]
        try:
            try:
                if "Transfer-Encoding" in self.headers or len(size) > 1 or not re.fullmatch("[0-9]{1,15}", size[0].strip()):
                    self.close_connection = True  # không biết nội dung dài bao nhiêu thì không đọc tiếp kết nối này
                    raise Err(400, "Yêu cầu không hợp lệ.")
                self.left = int(size[0])
                url = urlsplit(self.path)
                self.query = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
                fn = ROUTES.get((self.command, url.path))
                if not fn:
                    raise Err(404, "Không có trang này.")
                if self.command != "GET" and self.headers.get("X-App") != "1":
                    raise Err(403, "Yêu cầu không hợp lệ.")
                self.sid = next((c.strip()[7:] for c in self.headers.get("Cookie", "").split(";")
                                 if c.strip().startswith("dr_sid=")), "")
                self.ticket = self.headers.get("X-Ticket", "")
                if self.ticket:
                    self.use_ticket(fn.__name__)
                else:
                    self.user = session_user(self.sid)
                if fn.__name__ not in OPEN and not self.ticket:
                    if not self.user:
                        raise Err(401, "Bạn cần đăng nhập.")
                    if fn.__name__ != "events":
                        SESSIONS[self.sid]["exp"] = time.time() + SESSION_IDLE
                    if fn.__name__ in ADMIN and self.user["role"] != "admin":
                        raise Err(403, "Chỉ quản trị viên được làm việc này.")
                fn(self)
                self.drain()
            except Err as e:
                self.fail(e.code, e.msg, e.tag)
            except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as e:
                if self.user:  # người lạ gửi rác thì không để làm đầy server.log
                    traceback.print_exc()
                self.fail(400, f"Yêu cầu không hợp lệ ({type(e).__name__}).")
            except FileExistsError:
                self.fail(409, "Tên này đã có trong thư mục.")
            except FileNotFoundError:
                self.fail(404, "Không tìm thấy file hoặc thư mục, có thể người khác vừa đổi hoặc xóa.")
            except PermissionError:
                self.fail(423, "Máy chủ không có quyền, hoặc file đang được mở ở chương trình khác.")
            except (ConnectionError, TimeoutError):
                raise
            except OSError as e:
                self.fail(503, "Không truy cập được ổ đĩa: " + (e.strerror or str(e)))
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    do_GET = do_POST = do_PUT = handle_any

    def use_ticket(self, fn):
        """Khóa của DocuHub Mở File chỉ đọc và ghi được đúng một file, với đúng quyền hiện tại của người dùng."""
        t = OPEN_KEYS.get(self.ticket)
        self.user = ticket_user(t)
        if not self.user:
            raise Err(401, "Phiên mở file đã hết hoặc máy chủ vừa khởi động lại. Hãy mở lại từ trang web.")
        mode = self.query.get("mode")
        if fn not in ("get_file", "put_file") or fn == "put_file" and mode != "keep" and not (mode == "over" and self.query.get("ifm")):
            raise Err(403, "Yêu cầu không hợp lệ.")
        t["exp"] = time.time() + SESSION_IDLE
        self.query.update(p=t["p"], dl="1")

    def drain(self):
        """Đọc hết phần nội dung chưa dùng, nếu không nó sẽ lẫn vào yêu cầu kế tiếp trên cùng kết nối."""
        if self.left > 8 << 20:
            self.close_connection = True
        while self.left and not self.close_connection:
            n = len(self.rfile.read(min(self.left, 1 << 20)))
            if not n:
                self.close_connection = True
            self.left -= n

    def fail(self, code, msg, tag=None):
        if self.started:
            self.close_connection = True
            return
        self.drain()
        self.reply(code, {"error": msg, "code": tag})

    def body(self, most=4 << 20):
        if self.left > most:
            raise Err(413, "Dữ liệu gửi lên quá lớn.")
        d = self.rfile.read(self.left)
        self.left = 0
        d = json.loads(d or b"{}")
        if not isinstance(d, dict):
            raise ValueError
        return d

    def act(self, kind, p, is_dir=False, frm=None):
        a = {"t": int(time.time() * 1000), "by": self.user.get("name") or self.user["u"], "act": kind, "path": p,
             "dir": is_dir, "cid": self.headers.get("X-Client", "")[:64], **({"from": frm} if frm else {})}
        audit(self.client_address[0], {**a, "user": self.user["u"]})
        emit([parent(p)], [a])

    # ----- vào ra -----
    def index_page(self):
        pg = page()
        gz = "gzip" in self.headers.get("Accept-Encoding", "")
        self.reply(200, pg["gz"] if gz else pg["raw"], "text/html; charset=utf-8",
                   {"Content-Security-Policy": pg["csp"]}, gz)

    def me(self):
        self.reply(200, public_cfg(self.user) if self.user else {"user": None, "name": CFG["name"], "url": best_url()})

    def ping(self):
        """Để file mở nhanh nhận ra đúng máy chủ. Chỉ trả về mã của kho."""
        self.reply(200, {"id": CFG["id"]}, headers={"Access-Control-Allow-Origin": "*"})

    def shortcut(self):
        self.reply(200, link_html().encode(), "text/html; charset=utf-8",
                   {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(LINK_NAME)})

    def cookie(self, sid, age):
        return {"Set-Cookie": f"dr_sid={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"
                              + ("; Secure" if SCHEME == "https" else "")}

    def new_session(self, u):
        sid, now = secrets.token_urlsafe(32), time.time()
        with LOCK:
            for k in [k for k, s in SESSIONS.items() if s["exp"] < now]:
                SESSIONS.pop(k, None)
            SESSIONS[sid] = {"u": u["u"], "hash": u["hash"], "exp": now + SESSION_IDLE}
        return sid

    def attempt(self, *limits):
        """Đếm số lần thử trong 5 phút. Tính trước khi kiểm tra để gửi dồn dập cùng lúc không vượt được giới hạn."""
        now = time.time()
        with LOCK:
            if len(FAILS) > 2000:
                for k in [k for k, v in FAILS.items() if not v or v[-1] < now - 300]:
                    del FAILS[k]
            for k, most in limits:
                FAILS[k] = [t for t in FAILS.get(k, []) if t > now - 300]
                if len(FAILS[k]) >= most:
                    raise Err(429, "Sai quá nhiều lần. Thử lại sau 5 phút.")
            for k, _ in limits:
                FAILS[k].append(now)

    def login(self):
        d, ip = self.body(64 << 10), self.client_address[0]
        n = str(d.get("u") or "").strip().lower()[:64]
        # đăng nhập đúng tài khoản của mình không xóa được số lần dò tài khoản người khác
        self.attempt(((ip, n), 10), ((ip,), 40))
        u = next((x for x in CFG["users"] if x["u"] == n), None)
        ref = u or {"salt": "AAAAAAAAAAAAAAAAAAAAAA==", "it": ITER, "hash": ""}
        got = hash_pw(str(d.get("p") or ""), ref["salt"], ref["it"])["hash"]
        if not hmac.compare_digest(got, ref["hash"]) or not u:
            audit(ip, {"act": "login_fail", "user": n})
            raise Err(403, "Sai tài khoản hoặc mật khẩu.")
        if u["off"]:
            raise Err(403, "Tài khoản đang bị khóa. Liên hệ quản trị viên.")
        with LOCK:
            FAILS.pop((ip, n), None)
            if FAILS.get((ip,)):
                FAILS[(ip,)].pop()
        audit(ip, {"act": "login", "user": n})
        self.reply(200, public_cfg(u), headers=self.cookie(self.new_session(u), SESSION_IDLE))

    def logout(self):
        SESSIONS.pop(self.sid, None)
        audit(self.client_address[0], {"act": "logout", "user": self.user["u"]})
        self.reply(200, {}, headers=self.cookie("", 0))

    def password(self):
        d, me = self.body(64 << 10), self.user
        new = str(d.get("new") or "")
        self.attempt((("pw", me["u"]), 10))
        if not hmac.compare_digest(hash_pw(str(d.get("old") or ""), me["salt"], me["it"])["hash"], me["hash"]):
            raise Err(403, "Mật khẩu hiện tại không đúng.")
        check_pw(new, me["u"])
        FAILS.pop(("pw", me["u"]), None)
        if new == d.get("old"):
            raise Err(400, "Mật khẩu mới phải khác mật khẩu cũ.")
        h = hash_pw(new)
        with LOCK:
            c = copy.deepcopy(CFG)
            u = next(x for x in c["users"] if x["u"] == me["u"])
            u.update(h)
            store_cfg(c)
        if me["u"] == "admin" and os.path.exists(first_pw_path()):
            os.remove(first_pw_path())
        audit(self.client_address[0], {"act": "password", "user": me["u"]})
        self.reply(200, public_cfg(u), headers=self.cookie(self.new_session(u), SESSION_IDLE))
        broadcast_cfg()

    # ----- đọc -----
    def ls(self):
        p, u = vpath(self.query.get("p")), self.user
        if not p:
            return self.reply(200, {"dirs": [m["name"] for m in CFG["mounts"] if sees(u, m["name"])], "files": []})
        if not sees(u, p):
            raise Err(403, "Bạn không có quyền xem thư mục này.")
        dirs, files = scan(resolve(p))
        with LOCK:
            c = CLIENTS.get(self.headers.get("X-Client", ""))
            if c and c.sid == self.sid:
                c.dirs.pop(p, None)
                c.dirs[p] = 1
                while len(c.dirs) > 20:
                    c.dirs.popitem(last=False)
        self.reply(200, {"dirs": [n for n in dirs if sees(u, f"{p}/{n}")], "files": files if level(u, p) > 0 else []})

    def index(self):
        u, out, seen, lv = self.user, [], {}, {}
        for m in CFG["mounts"]:
            if not sees(u, m["name"]):
                continue
            out.append((m["name"], 1, 0, 0))
            for e in mount_index(m):
                d = parent(e[0])
                if u["role"] != "admin":
                    if e[1]:
                        if d not in seen:
                            seen[d] = sees(u, d)
                        if not seen[d] or not sees(u, e[0]):
                            continue
                    else:
                        if d not in lv:
                            lv[d] = level(u, d)
                        if lv[d] < 1:
                            continue
                out.append(e)
        self.reply(200, {"items": out[:MAX_INDEX], "cut": len(out) >= MAX_INDEX})

    def get_file(self):
        p = vpath(self.query.get("p"))
        dl = self.query.get("dl") == "1"
        need(self.user, parent(p), 2 if dl else 1)
        real = resolve(p)
        name = p.rpartition("/")[2]
        if av_on() and os.path.isfile(real) and verdict(p, real):
            raise Err(403, "File này có virus nên đã bị chặn mở và tải. Báo cho quản trị viên.", "virus")
        with open(real, "rb") as f:
            st = os.fstat(f.fileno())
            a, b, code = 0, st.st_size - 1, 200
            rg = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if rg and (rg[1] or rg[2]) and st.st_size:
                if rg[1]:
                    a, b = int(rg[1]), min(int(rg[2] or b), b)
                else:
                    a = max(0, st.st_size - int(rg[2]))
                if a > b:
                    raise Err(416, "Khoảng đọc không hợp lệ.")
                code = 206
            self.started = True
            self.send_response(code)
            ctype = "application/octet-stream" if dl else MEDIA.get(name.rpartition(".")[2].lower(), "application/octet-stream")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(b - a + 1))
            self.send_header("Accept-Ranges", "bytes")
            if code == 206:
                self.send_header("Content-Range", f"bytes {a}-{b}/{st.st_size}")
            self.send_header("X-Mtime", str(st.st_mtime_ns // 1_000_000))
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name))
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            f.seek(a)
            left = b - a + 1
            while left > 0:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    self.close_connection = True
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def activity(self):
        with LOCK:
            acts = [*ACTS, *PEND["acts"]]
        self.reply(200, [a for a in reversed(acts) if act_visible(self.user, a)][:200])

    # ----- ghi -----
    def put_file(self):
        p, mode = vpath(self.query.get("p")), self.query.get("mode", "new")
        d, name = parent(p), p.rpartition("/")[2]
        if not d:
            raise Err(400, "Hãy mở một thư mục trước.")
        need(self.user, d, 3)
        if "Content-Length" not in self.headers:
            raise Err(411, "Thiếu dung lượng file.")
        if self.left > MAX_UPLOAD:
            raise Err(413, "File vượt quá 4 GB.")
        real = resolve(p)
        folder = os.path.dirname(real)
        if not os.path.isdir(folder):
            raise Err(404, "Thư mục không còn tồn tại.")
        if os.path.isdir(real):
            raise Err(409, f'Đã có thư mục tên "{name}".')
        if mode == "skip" and os.path.exists(real):
            while self.left:
                n = len(self.rfile.read(min(self.left, 1 << 20)))
                if not n:
                    raise ConnectionError
                self.left -= n
            return self.reply(200, {"skipped": True})
        tmp = os.path.join(folder, f".dr_{secrets.token_hex(8)}.tmp")
        try:
            with open(tmp, "xb") as f:
                while self.left:
                    chunk = self.rfile.read(min(self.left, 1 << 20))
                    if not chunk:
                        raise ConnectionError
                    self.left -= len(chunk)
                    f.write(chunk)
            clean = scan_file(tmp, name) if av_on() else None
            if clean:
                AV_STAT["stopped"] += 1
                audit(self.client_address[0], {"act": "virus_upload", "path": p, "user": self.user["u"]})
                raise Err(422, f'"{name}" có virus nên không được lưu.', "virus")
            now = ticket_user(OPEN_KEYS.get(self.ticket)) if self.ticket else session_user(self.sid)
            need(now or {"role": "", "u": ""}, d, 3)  # quyền có thể đổi trong lúc tải lên
            existed = os.path.exists(real)
            if mode == "over":
                ifm = self.query.get("ifm")
                if ifm and (not existed or os.stat(real).st_mtime_ns // 1_000_000 != int(ifm)):
                    raise Err(409, "File vừa bị người khác sửa.", "changed")
                touch(p)
                patient(os.replace, tmp, real)
            else:
                stem, ext = os.path.splitext(name)
                i = 1
                while True:
                    touch(p)
                    try:
                        patient(os.rename, tmp, real)
                        break
                    except FileExistsError:
                        if mode != "keep":
                            raise Err(409, f'Đã có "{name}" trong thư mục này.')
                        i += 1
                        p = f"{d}/{stem} ({i}){ext}"
                        real = os.path.join(folder, f"{stem} ({i}){ext}")
                existed = False
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        st = os.stat(real)
        if clean is False:
            VERDICT[p.lower()] = (mark(st), False, time.time(), p)
        if self.ticket in OPEN_KEYS:
            OPEN_KEYS[self.ticket]["p"] = p  # bản lưu riêng thì những lần lưu sau vào đúng bản đó
        self.act("edit" if existed else "add", p)
        self.reply(200, {"path": p, "size": st.st_size, "mtime": st.st_mtime_ns // 1_000_000})

    def open_file(self):
        d = self.body()
        p, dev = vpath(d.get("p")), str(d.get("device") or "")
        need(self.user, parent(p), 2)
        if not os.path.isfile(resolve(p)):
            raise FileNotFoundError
        if p.rpartition(".")[2].lower() in RISKY:
            raise Err(400, "Loại file này có thể tự chạy lệnh nên không mở thẳng được. Hãy dùng Tải xuống.")
        t, w, sent = make_ticket(OPEN_LAUNCH, self.user, p, 180), WAITERS.get(dev), False
        if w and w["t"] > time.time() - 30 and (device_user(dev) or {}).get("u") == self.user["u"]:
            w["q"].put(t)
            sent = True
        self.reply(200, {"t": t, "sent": sent})

    def open_wait(self):
        """DocuHub Mở File trên máy người dùng chờ ở đây; có vé thì nhận ngay, không thì 25 giây hỏi lại một lần."""
        i = device_id(self.headers.get("X-Device", ""))
        if not device_user(i):
            raise Err(401, "Máy này chưa được ghép với tài khoản nào.")
        with LOCK:
            w = WAITERS.setdefault(i, {"q": queue.Queue(), "t": 0})
            w["t"] = time.time()
        end = time.time() + 25
        while (left := end - time.time()) > 0:
            try:
                t = w["q"].get(timeout=left)
            except queue.Empty:
                break
            v = OPEN_LAUNCH.get(t)
            if v and not v["claimed"] and device_user(i) and ticket_user(v):
                return self.reply(200, {"t": t})
        self.reply(200, {})

    def open_state(self):
        t = OPEN_LAUNCH.get(self.query.get("t", ""))
        self.reply(200, {"claimed": bool(t and t["claimed"] and t["u"] == self.user["u"]),
                         "device": t.get("device") if t and t["u"] == self.user["u"] else None})

    def open_start(self):
        """DocuHub Mở File đổi vé lấy khóa. Mỗi vé chỉ đổi được một lần."""
        b = self.body(4096)
        t = OPEN_LAUNCH.get(str(b.get("t") or ""))
        with LOCK:
            u = ticket_user(t) if t and not t["claimed"] else None
            if not u:
                raise Err(401, "Liên kết mở file đã hết hạn. Hãy bấm lại trên trang web.")
            t["claimed"] = True
        d, _, name = t["p"].rpartition("/")
        need(u, d, 2)
        key, t["device"] = pair_device(str(b.get("device") or ""), u)
        audit(self.client_address[0], {"act": "open", "path": t["p"], "user": u["u"]})
        self.reply(200, {"key": make_ticket(OPEN_KEYS, u, t["p"], SESSION_IDLE), "name": name, "path": t["p"], "write": level(u, d) >= 3, "device": key})

    def open_app(self):
        self.reply(200, build_opener(), "application/octet-stream", {"Content-Disposition": 'attachment; filename="DocuHub-Mo-File.exe"'})

    def mkdir(self):
        p = vpath(self.body().get("p"))
        if not parent(p):
            raise Err(400, "Hãy mở một thư mục trước.")
        need(self.user, parent(p), 3)
        real = resolve(p)
        touch(p)
        os.mkdir(real)
        self.act("add", p, True)
        self.reply(200, {})

    def target(self, p, lv):
        """Kiểm tra quyền đổi tên/xóa, trả về đường dẫn thật và có phải thư mục không."""
        if not parent(p):
            raise Err(400, "Thư mục gốc chỉ đổi được trong Quản trị > Thư mục và ổ đĩa.")
        need(self.user, parent(p), lv)
        real = resolve(p)
        if not os.path.exists(real):
            raise FileNotFoundError
        is_dir = os.path.isdir(real)
        if is_dir:
            need(self.user, p, lv)
            if self.user["role"] != "admin" and rule_under(p):
                raise Err(403, "Bên trong có thư mục được phân quyền riêng, chỉ quản trị viên được làm việc này.")
            if holds_app(real):
                raise Err(403, "Thư mục này chứa chương trình máy chủ, không thể đổi tên hoặc xóa.")
        return real, is_dir

    def move_rules(self, p, to):
        if not rule_under(p):
            return
        with LOCK:
            c, q = copy.deepcopy(CFG), p.lower()
            out = []
            for r in c["rules"]:
                if (r["path"].lower() + "/").startswith(q + "/"):
                    if to is None:
                        continue
                    r["path"] = to + r["path"][len(p):]
                out.append(r)
            c["rules"] = out
            store_cfg(c)
        broadcast_cfg()

    def rename(self):
        d = self.body()
        p, to = vpath(d.get("p")), str(d.get("to") or "").strip()
        if bad_name(to):
            raise Err(400, bad_name(to))
        real, is_dir = self.target(p, 3)
        np = parent(p) + "/" + to
        if np.lower() != p.lower():
            resolve(np)
        touch(p)
        touch(np)
        try:
            patient(os.rename, real, os.path.join(os.path.dirname(real), to))
        except OSError:
            TOUCHED.pop(np.lower(), None)
            TOUCHED.pop(p.lower(), None)
            raise
        if is_dir:
            self.move_rules(p, np)
        self.act("ren", np, is_dir, p.rpartition("/")[2])
        self.reply(200, {})

    def delete(self):
        p = vpath(self.body().get("p"))
        real, is_dir = self.target(p, 4)
        touch(p, time.time() + 3600)
        try:
            if is_dir:
                shutil.rmtree(real)
            else:
                patient(os.remove, real)
        except OSError:
            emit([parent(p), p + "/*"])
            raise
        finally:
            touch(p)
        if is_dir:
            self.move_rules(p, None)
        self.act("del", p, is_dir)
        self.reply(200, {})

    # ----- quản trị -----
    def put_cfg(self):
        d = self.body()
        new = clean_cfg(d, CFG, self.user["u"])
        with LOCK:
            if d.get("rev") != CFG["rev"]:
                raise Err(409, "Quản trị viên khác vừa đổi cấu hình. Đã tải bản mới, hãy làm lại thao tác.", "rev")
            store_cfg(new)
            me = next(x for x in new["users"] if x["u"] == self.user["u"])
            if self.sid in SESSIONS:
                SESSIONS[self.sid]["hash"] = me["hash"]
        audit(self.client_address[0], {"act": "cfg", "user": self.user["u"]})
        sync_watchers()
        write_link()
        self.reply(200, public_cfg(me))
        broadcast_cfg()

    def is_local(self):
        ip = self.client_address[0]
        return ip.startswith("127.") or ip in my_ips()

    def machine(self):
        v = auto_value()
        self.reply(200, {"host": socket.gethostname(), "port": PORT, "pid": os.getpid(), "started": int(STARTED * 1000),
                         "account": "SYSTEM" if os.environ.get("USERNAME", "").endswith("$") else os.environ.get("USERNAME", ""), "service": SERVICE, "folder": APP_DIR, "starter": os.path.basename(STARTER),
                         "auto": bool(v) and v == auto_cmd(), "autoOther": bool(v) and v != auto_cmd(),
                         "firewall": fw_state(), "local": self.is_local(), "av": av_state()})

    def machine_do(self):
        do = self.body().get("do")
        if do in ("auto_on", "auto_off"):
            if SERVICE:
                raise Err(400, "DocuHub đang chạy như dịch vụ hệ thống nên đã tự chạy cùng Windows.")
            set_auto(do == "auto_on")
        elif do in ("fw_on", "fw_off"):
            if not self.is_local():
                raise Err(403, "Windows sẽ hỏi quyền trên màn hình máy chủ, nên hãy mở trang này trên chính máy chủ để làm việc này.")
            set_firewall(do == "fw_on")
        elif do in ("av_on", "av_off"):
            set_av(do == "av_on")
        elif do == "av_scan":
            if not av_on() or not av_engine():
                raise Err(400, "Hãy bật quét virus trước.")
            av_start()
        elif do == "av_stop":
            AV_JOB["stop"] = True
        elif do not in ("restart", "stop"):
            raise Err(400, "Không có thao tác này.")
        audit(self.client_address[0], {"act": "machine:" + do, "user": self.user["u"]})
        self.reply(200, {})
        if do in ("restart", "stop"):
            threading.Thread(target=leave, args=(do == "restart",)).start()

    def drives(self):
        self.reply(200, {"host": socket.gethostname(), "drives": list_drives(),
                         "urls": all_urls(), "linkName": LINK_NAME, "linkError": LINK["error"]})

    def browse(self):
        path = self.query.get("path", "")
        if not re.match(r"^([A-Za-z]:\\|\\\\[^\\?.][^\\]*\\[^\\]+)", path):
            raise Err(400, "Đường dẫn không hợp lệ.")
        path = os.path.normpath(path)
        self.reply(200, {"path": path, "dirs": sorted(scan(path)[0], key=str.lower)})

    def check(self):
        path = norm_mount(self.body().get("path"))
        dirs, files = scan(path)
        probe = os.path.join(path, f".dr_{secrets.token_hex(8)}.tmp")
        try:
            with open(probe, "xb"):
                pass
            os.remove(probe)
            writable = True
        except OSError:
            writable = False
        self.reply(200, {"path": path, "dirs": len(dirs), "files": len(files), "writable": writable, "byname": unc_by_name(path)})

    def llm(self):
        d = self.body()
        a = dict(CFG["ai"])
        if d.get("ai"):
            if self.user["role"] != "admin":
                raise Err(403, "Chỉ quản trị viên được thử cấu hình AI.")
            a = {**d["ai"], "key": d["ai"].get("key") or saved_key(a, d["ai"])}
        if any(m["role"] not in ("user", "assistant") for m in d["msgs"]):
            raise Err(400, "Yêu cầu không hợp lệ.")
        msgs = [{"role": m["role"], "content": str(m["content"])} for m in d["msgs"]]
        if a["mode"] == "claude":
            url, head = "https://api.anthropic.com/v1/messages", {"x-api-key": a["key"], "anthropic-version": "2023-06-01"}
            data = {"model": a["model"], "max_tokens": 1500, "system": str(d["system"]), "messages": msgs}
        elif a["mode"] == "openai" and re.match(r"https?://", a["url"]):
            url, head = a["url"] + "/chat/completions", {"Authorization": "Bearer " + a["key"]} if a["key"] else {}
            data = {"model": a["model"], "messages": [{"role": "system", "content": str(d["system"])}, *msgs]}
        else:
            raise Err(400, "chưa cài đặt AI.")
        req = urllib.request.Request(url, json.dumps(data).encode(), {"Content-Type": "application/json", **head})
        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=80) as r:
                j = json.loads(r.read(8 << 20))
        except urllib.error.HTTPError as e:
            raise Err(502, f"máy chủ AI báo lỗi {e.code}: {e.read(300).decode('utf-8', 'replace')}")
        except (OSError, ValueError) as e:
            raise Err(502, f"không gọi được máy chủ AI ({e}).")
        if a["mode"] == "claude":
            text = "".join(c.get("text", "") for c in j.get("content", []) if c.get("type") == "text")
        else:
            text = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if not text:
            raise Err(502, "AI không trả về nội dung.")
        self.reply(200, {"text": text})

    # ----- kênh real-time -----
    def events(self):
        cid = self.query.get("c", "")[:64]
        c = Client(cid, self.sid)
        with LOCK:
            old = CLIENTS.get(cid)
            if old and old.sid != self.sid and session_user(old.sid):
                raise Err(409, "Mã kết nối đang được dùng.")  # không cho cắt kênh real-time của người khác
            if old and old.sid == self.sid:
                c.dirs = old.dirs
            CLIENTS[cid] = c
        self.started = self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            while CLIENTS.get(cid) is c:
                try:
                    msg = c.q.get(timeout=10)
                except queue.Empty:
                    msg = None
                if not session_user(self.sid):
                    break
                self.wfile.write(b": ping\n\n" if msg is None else
                                 b"data: " + json.dumps(msg, ensure_ascii=False).encode() + b"\n\n")
        finally:
            with LOCK:
                if CLIENTS.get(cid) is c:
                    del CLIENTS[cid]


H = Handler
ROUTES = {
    ("GET", "/"): H.index_page, ("GET", "/api/me"): H.me, ("GET", "/api/ping"): H.ping, ("GET", "/api/shortcut"): H.shortcut, ("POST", "/api/login"): H.login, ("POST", "/api/logout"): H.logout,
    ("POST", "/api/password"): H.password, ("GET", "/api/ls"): H.ls, ("GET", "/api/index"): H.index,
    ("GET", "/api/file"): H.get_file, ("PUT", "/api/file"): H.put_file, ("GET", "/api/activity"): H.activity,
    ("POST", "/api/open"): H.open_file, ("GET", "/api/open"): H.open_state, ("POST", "/api/open/start"): H.open_start, ("GET", "/api/open/app"): H.open_app, ("GET", "/api/open/wait"): H.open_wait,
    ("POST", "/api/mkdir"): H.mkdir, ("POST", "/api/rename"): H.rename, ("POST", "/api/delete"): H.delete,
    ("PUT", "/api/cfg"): H.put_cfg, ("GET", "/api/drives"): H.drives, ("GET", "/api/machine"): H.machine, ("POST", "/api/machine"): H.machine_do, ("GET", "/api/browse"): H.browse,
    ("POST", "/api/check"): H.check, ("POST", "/api/llm"): H.llm, ("GET", "/api/events"): H.events,
}
OPEN = {"index_page", "me", "login", "ping", "open_start", "open_wait"}
ADMIN = {"put_cfg", "drives", "browse", "check", "machine", "machine_do"}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # trên Windows, bật cái này sẽ cho hai chương trình cùng chiếm một cổng
    request_queue_size = 64
    tls = None

    def __init__(self, *a):
        self.conns, self.gate = Counter(), threading.Lock()
        super().__init__(*a)

    def process_request(self, request, client_address):
        """Giới hạn số kết nối cùng lúc để một máy không làm nghẽn cả máy chủ."""
        ip = client_address[0]
        with self.gate:
            full = self.conns[ip] >= MAX_CONN_IP or self.conns.total() >= MAX_CONN
            if not full:
                self.conns[ip] += 1
        if full:
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.release(ip)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.release(client_address[0])

    def release(self, ip):
        with self.gate:
            self.conns[ip] -= 1
            if self.conns[ip] <= 0:
                del self.conns[ip]

    def finish_request(self, request, client_address):
        if self.tls:  # bắt tay TLS trong luồng riêng của từng máy
            request.settimeout(20)
            request = self.tls.wrap_socket(request, server_side=True)
        super().finish_request(request, client_address)

    def handle_error(self, request, client_address):
        if not isinstance(sys.exception(), OSError):
            traceback.print_exc()


def start(host, port, cert=None, key=None):
    global SCHEME, PORT
    load_cfg()
    load_devices()
    srv = Server((host, port), Handler)
    PORT = srv.server_port
    if cert:
        srv.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        srv.tls.load_cert_chain(cert, key)
        SCHEME = "https"
    sync_watchers()
    for f in (flusher, poller, linker, av_worker):
        threading.Thread(target=f, daemon=True).start()
    return srv


def main():
    global DATA_DIR, PORT, SCHEME, SERVICE
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    a = options(sys.argv[1:])
    ARGS[:] = [x for x in sys.argv[1:] if x not in ("--wait", "--child", "--supervise", "--install")]
    DATA_DIR = os.path.abspath(a.data)
    if a.install:
        PORT, SCHEME = a.port, "https" if a.cert else "http"
        return install(a, ARGS)
    if a.uninstall:
        return uninstall()
    if not can_read_data():
        print(f"Tài khoản Windows này không có quyền vào {DATA_DIR}. Hãy chạy lại bằng quyền Administrator.")
        return 1
    if a.supervise:
        return supervise(ARGS)
    if a.child:
        SERVICE = True
        threading.Thread(target=follow_parent, daemon=True).start()
    if a.reset_admin:
        if port_used(a.host, a.port):
            print("Máy chủ đang chạy. Hãy dừng máy chủ trước, vì nó sẽ ghi đè mật khẩu mới.")
            return 1
    os.makedirs(DATA_DIR, exist_ok=True)
    lock_data()
    if a.reset_admin:
        reset_admin()
        print(f"Đã đặt lại mật khẩu admin. Mật khẩu mới nằm trong: {first_pw_path()}")
        return 0
    end = time.time() + (15 if a.wait else 0)  # khi khởi động lại, chờ bản cũ nhả cổng
    while True:
        try:
            srv = start(a.host, a.port, a.cert, a.key)
            break
        except OSError as e:
            if time.time() > end:
                print(time.strftime("%Y-%m-%d %H:%M:%S"), f"Không mở được cổng {a.port}: {e}")
                return 1
            time.sleep(0.3)
    print(time.strftime("%Y-%m-%d %H:%M:%S"))
    print("DocuHub đang chạy. Nhấn Ctrl+C để dừng.")
    print(f"  Máy này:   {SCHEME}://localhost:{PORT}")
    if sys.stdout.isatty():  # chạy ngầm thì không ghi IP, tên máy vào server.log
        print(f"  Máy khác:  {best_url()}")
        print(f"  Theo tên:  {name_url()}")
    if os.path.exists(first_pw_path()):
        print(f"\n  Mật khẩu quản trị lần đầu nằm trong: {first_pw_path()}")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
