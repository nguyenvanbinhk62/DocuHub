"""Test máy chủ DocuHub. Chỉ dùng thư mục tạm, không đụng dữ liệu thật.

  python test_server.py api        phân quyền, chặn thoát thư mục, thao tác file, real-time
  python test_server.py browser    giao diện thật bằng Chrome/Edge ẩn
  python test_server.py link       đổi IP, tự chạy, tường lửa
  python test_server.py open       mở file bằng ứng dụng trên máy và lưu ngược lên máy chủ
  python test_server.py start      bật, khởi động lại, dừng, quyền thư mục data, đặt lại mật khẩu admin
"""
import http.client
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

import server as srv

sys.stdout.reconfigure(encoding="utf-8")
TMP = Path(os.path.realpath(tempfile.mkdtemp(prefix="dr_test_")))
A, B, OUT = TMP / "KhoA", TMP / "KhoB", TMP / "ngoai"
RESULTS = []


def test(f):
    t = time.time()
    try:
        f()
        err = None
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    RESULTS.append(err is None)
    print(f"[{'LỖI' if err else 'ĐẠT'}] {f.__doc__} ({int((time.time() - t) * 1000)} ms)" + (f"\n      {err}" if err else ""), flush=True)


def eq(a, b, m=""):
    assert a == b, f"{m}: nhận {a!r}, cần {b!r}"


class Web:
    def __init__(self, cid="test"):
        self.cookie, self.cid = "", cid

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", srv.PORT, timeout=20)
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        h = {"X-App": "1", "X-Client": self.cid, "Cookie": self.cookie, **(headers or {})}
        c.request(method, path, data, {k: v for k, v in h.items() if v is not None})
        r = c.getresponse()
        raw = r.read()
        if r.getheader("Set-Cookie"):
            self.cookie = r.getheader("Set-Cookie").split(";")[0]
        self.head = r.headers
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw

    def ok(self, *a, **k):
        s, j = self.req(*a, **k)
        assert s in (200, 206), f"{a[:2]} -> {s} {j}"
        return j

    def denied(self, code, *a, **k):
        s, j = self.req(*a, **k)
        assert s == code, f"{a[:2]} -> {s}, cần {code}: {j}"

    def login(self, u, p):
        return self.ok("POST", "/api/login", {"u": u, "p": p})

    def ls(self, p=""):
        j = self.ok("GET", "/api/ls?p=" + quote(p))
        return sorted(j["dirs"]) + sorted(f[0] for f in j["files"])

    def listen(self):
        q, c = queue.Queue(), http.client.HTTPConnection("127.0.0.1", srv.PORT, timeout=30)
        c.request("GET", "/api/events?c=" + self.cid, headers={"Cookie": self.cookie})
        r = c.getresponse()
        assert r.status == 200, r.status

        def run():
            try:
                for line in r:
                    if line.startswith(b"data: "):
                        q.put((time.time(), json.loads(line[6:])))
            except OSError:
                pass
            q.put((time.time(), None))
        threading.Thread(target=run, daemon=True).start()
        return q


def f(p):
    return "/api/file?p=" + quote(p)


def wait_ev(q, pred, sec=8):
    end = time.time() + sec
    while time.time() < end:
        try:
            t, m = q.get(timeout=max(0.01, end - time.time()))
        except queue.Empty:
            break
        if pred(m):
            return t, m
    raise AssertionError("không nhận được tin real-time")


def setup():
    for p, t in {A / "Chung" / "doc.txt": "xin chào", A / "Kế toán" / "lương.txt": "bí mật", A / "Kế toán" / "Mở" / "mo.txt": "mở",
                 A / "Phòng IT" / "vpn.txt": "hướng dẫn vpn", B / "b.txt": "b", OUT / "ngoai.txt": "ngoài"}.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(t, encoding="utf-8")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(A / "Chung" / "loi"), str(OUT)], check=True, stdout=subprocess.DEVNULL)
    srv.DATA_DIR = str(TMP / "data")


def configure(w):
    c = w.ok("GET", "/api/me")["cfg"]
    c["users"].append({"u": "lan", "name": "Lan", "role": "user", "groups": ["IT"], "off": False, "pw": "matkhau-lan"})
    c["mounts"] = [{"name": "KhoA", "path": str(A), "link": ""}, {"name": "KhoB", "path": str(B), "link": ""}]
    c["rules"] = [{"path": "", "who": "*", "level": 2}, {"path": "KhoA/Kế toán", "who": "*", "level": 0},
                  {"path": "KhoA/Phòng IT", "who": "g:it", "level": 3}, {"path": "KhoB", "who": "*", "level": 0}]
    return w.ok("PUT", "/api/cfg", c)


def first_password():
    return Path(srv.first_pw_path()).read_text(encoding="utf-8").split("Mật khẩu: ")[1].split("\n")[0]


def api():
    s = srv.start("127.0.0.1", 0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    ad, lan, anon = Web("ad"), Web("lan"), Web("anon")

    @test
    def _():
        "Chưa đăng nhập thì không đọc, ghi hay nghe được gì"
        eq(anon.ok("GET", "/api/me")["user"], None)
        for m, p in srv.ROUTES:
            if srv.ROUTES[m, p].__name__ not in srv.OPEN:
                anon.denied(401, m, p, None if m == "GET" else {})

    @test
    def _():
        "Mật khẩu lần đầu là ngẫu nhiên, dùng được ngay; đổi thì file mật khẩu tự xóa"
        pw = first_password()
        assert len(pw) >= 12 and ad.login("admin", pw)["user"]["role"] == "admin"
        eq(ad.ls(), [])
        assert os.path.exists(srv.first_pw_path())
        ad.denied(400, "POST", "/api/password", {"old": pw, "new": "ngan"})
        ad.ok("POST", "/api/password", {"old": pw, "new": "matkhau-admin"})
        assert not os.path.exists(srv.first_pw_path())
        eq(ad.ls(), [])

    @test
    def _():
        "Quản trị thêm nhiều thư mục, máy chủ từ chối đường dẫn sai"
        configure(ad)
        eq(ad.ls(), ["KhoA", "KhoB"])
        for bad in ("tuong\\doi", "Z:\\khong\\co", srv.APP_DIR, srv.DATA_DIR, "\\\\?\\C:\\"):
            ad.denied(400, "POST", "/api/check", {"path": bad})
        r = ad.ok("POST", "/api/check", {"path": str(A)})
        eq((r["dirs"], r["writable"]), (3, True))
        assert any(d["path"] == "C:\\" for d in ad.ok("GET", "/api/drives")["drives"])
        assert "Chung" in ad.ok("GET", "/api/browse?path=" + quote(str(A)))["dirs"]

    @test
    def _():
        "Nhân viên chỉ thấy đúng phần được cấp, không thấy bí mật cấu hình"
        me = lan.login("LAN", "matkhau-lan")
        eq((lan.ls(), lan.ls("KhoA")), (["KhoA"], ["Chung", "Phòng IT"]))
        txt = json.dumps(me, ensure_ascii=False)
        for x in ("hash", "salt", "admin", "KhoB", str(A).replace("\\", "\\\\")):
            assert x not in txt, "lộ " + x
        paths = [i[0] for i in lan.ok("GET", "/api/index")["items"]]
        assert "KhoA/Chung/doc.txt" in paths and not any("Kế toán" in p or "KhoB" in p for p in paths), paths

    @test
    def _():
        "Máy chủ chặn đọc thư mục cấm, kể cả bằng chữ hoa hoặc tên ngắn"
        for p in ("KhoA/Kế toán", "KhoB", "khob"):
            lan.denied(403, "GET", "/api/ls?p=" + quote(p))
        for p in ("KhoA/Kế toán/lương.txt", "KHOA/KẾ TOÁN/lương.txt", "KhoB/b.txt"):
            lan.denied(403, "GET", f(p))
        short = subprocess.run(["cmd", "/c", f'for %I in ("{A / "Kế toán"}") do @echo %~nsI'], capture_output=True).stdout.decode("ascii", "ignore").strip()
        if "~" in short:
            lan.denied(404, "GET", f(f"KhoA/{short}/lương.txt"))

    @test
    def _():
        "Không thoát ra ngoài thư mục gốc (.., ổ khác, junction, ADS)"
        for p in ("KhoA/../ngoai/ngoai.txt", "KhoA/Chung/..\\..\\ngoai\\ngoai.txt", "KhoA/C:/Windows/win.ini", "KhoA/Chung/doc.txt::$DATA", "KhoA//Chung/doc.txt"):
            ad.denied(400, "GET", f(p))
        ad.denied(404, "GET", f("KhoA/Chung/loi/ngoai.txt"))
        assert "loi" not in ad.ls("KhoA/Chung")

    @test
    def _():
        "Quyền xem không ghi, quyền sửa không xóa, nhân viên không vào quản trị"
        lan.denied(403, "PUT", f("KhoA/Chung/moi.txt"), b"x")
        lan.denied(403, "POST", "/api/delete", {"p": "KhoA/Chung/doc.txt"})
        lan.ok("PUT", f("KhoA/Phòng IT/moi.txt"), b"x")
        lan.denied(403, "POST", "/api/delete", {"p": "KhoA/Phòng IT/moi.txt"})
        lan.denied(403, "POST", "/api/rename", {"p": "KhoA/Phòng IT", "to": "x"})
        for m, p in srv.ROUTES:
            if srv.ROUTES[m, p].__name__ in srv.ADMIN:
                lan.denied(403, m, p, None if m == "GET" else {})
        lan.denied(403, "POST", "/api/mkdir", {"p": "KhoA/Phòng IT/csrf"}, headers={"X-App": None})

    @test
    def _():
        "Tải lên: trùng tên, giữ cả hai, bỏ qua, ghi đè, phát hiện sửa chồng"
        p = f("KhoA/Phòng IT/t.txt")
        m = lan.ok("PUT", p, b"1")["mtime"]
        lan.denied(409, "PUT", p, b"2")
        eq(lan.ok("PUT", p + "&mode=keep", b"2")["path"], "KhoA/Phòng IT/t (2).txt")
        assert lan.ok("PUT", p + "&mode=skip", b"3")["skipped"]
        time.sleep(0.02)
        lan.ok("PUT", p + f"&mode=over&ifm={m}", b"4")
        lan.denied(409, "PUT", p + f"&mode=over&ifm={m}", b"5")
        eq((A / "Phòng IT" / "t.txt").read_bytes(), b"4")
        assert not list(A.rglob(".dr_*"))

    @test
    def _():
        "File bị giữ trong chốc lát thì vẫn lưu được, giữ lâu thì báo lỗi và không mất bản cũ"
        real = A / "Phòng IT" / "t.txt"
        h = open(real, "rb")
        threading.Timer(0.6, h.close).start()
        lan.ok("PUT", f("KhoA/Phòng IT/t.txt") + "&mode=over", b"6")
        eq(real.read_bytes(), b"6")
        with open(real, "rb"):
            lan.denied(423, "PUT", f("KhoA/Phòng IT/t.txt") + "&mode=over", b"7")
        eq(real.read_bytes(), b"6")
        assert not list(A.rglob(".dr_*"))

    @test
    def _():
        "Đọc từng đoạn, tải xuống đúng tên và không chạy được như trang web"
        (A / "Chung" / "x.html").write_text("<script>1</script>")
        eq(lan.ok("GET", f("KhoA/Chung/x.html"), headers={"Range": "bytes=1-6"}), b"script")
        eq((lan.head["Content-Type"], lan.head["Content-Disposition"][:10]), ("application/octet-stream", "attachment"))
        lan.ok("GET", f("KhoA/Chung/doc.txt") + "&dl=1")

    @test
    def _():
        "Đổi tên và xóa thư mục thì phân quyền đi theo"
        ad.ok("POST", "/api/rename", {"p": "KhoA/Kế toán", "to": "Tài chính"})
        lan.denied(403, "GET", "/api/ls?p=" + quote("KhoA/Tài chính"))
        ad.denied(409, "POST", "/api/rename", {"p": "KhoA/Tài chính", "to": "Chung"})
        ad.denied(400, "POST", "/api/delete", {"p": "KhoA"})
        ad.ok("POST", "/api/delete", {"p": "KhoA/Tài chính"})
        assert not (A / "Tài chính").exists() and not any("Tài chính" in r["path"] for r in srv.CFG["rules"])

    ql, qa = lan.listen(), ad.listen()

    @test
    def _():
        "Real-time: thao tác trong ứng dụng tới người khác dưới 2 giây"
        t = time.time()
        ad.ok("POST", "/api/mkdir", {"p": "KhoA/Chung/Mới"})
        t2, m = wait_ev(ql, lambda m: m and m["t"] == "fs" and any(a["path"] == "KhoA/Chung/Mới" for a in m["acts"]))
        assert "KhoA/Chung" in m["dirs"] and t2 - t < 2, t2 - t

    @test
    def _():
        "Real-time: file tạo bằng Explorer cũng được báo, chỉ một lần"
        t = time.time()
        (A / "Chung" / "ngoài.txt").write_text("abc")
        t2, m = wait_ev(ql, lambda m: m and m["t"] == "fs" and any(a["path"] == "KhoA/Chung/ngoài.txt" for a in m["acts"]))
        assert t2 - t < 2, t2 - t
        eq([a["act"] for a in m["acts"] if a["path"].endswith("ngoài.txt")], ["add"])

    @test
    def _():
        "Real-time không lộ thay đổi trong thư mục cấm"
        (B / "mat.txt").write_text("x")
        wait_ev(qa, lambda m: m and m["t"] == "fs" and "KhoB" in m["dirs"])
        time.sleep(0.5)
        while not ql.empty():
            assert "KhoB" not in json.dumps(ql.get()[1])
        assert "KhoB" not in json.dumps(lan.ok("GET", "/api/activity"))

    @test
    def _():
        "Quét dự phòng bắt được thay đổi khi ổ đĩa không tự báo"
        keep = srv.is_network
        srv.is_network = lambda p: True
        w = srv.WATCH[("KhoA", str(A))]
        h, w.handle = w.handle, lambda evs: None
        try:
            lan.ls("KhoA/Phòng IT")
            time.sleep(3.5)
            (A / "Phòng IT" / "tu-nas.txt").write_text("x")
            wait_ev(ql, lambda m: m and m["t"] == "fs" and "KhoA/Phòng IT" in m["dirs"])
        finally:
            srv.is_network, w.handle = keep, h

    @test
    def _():
        "Nội dung thừa không làm hỏng yêu cầu kế tiếp trên cùng kết nối"
        c = http.client.HTTPConnection("127.0.0.1", srv.PORT, timeout=10)
        for m, p, b in (("POST", "/api/logout", b"{}"), ("GET", "/api/me", b"thua"), ("GET", "/api/me", None)):
            c.request(m, p, b, {"X-App": "1", "Cookie": ad.cookie if m == "GET" else ""})
            r = c.getresponse()
            r.read()
            assert r.status == (401 if m == "POST" else 200), f"{m} {p} -> {r.status}"

    @test
    def _():
        "Hai quản trị viên lưu cùng lúc: người sau không ghi đè"
        c = ad.ok("GET", "/api/me")["cfg"]
        ad.ok("PUT", "/api/cfg", c)
        ad.denied(409, "PUT", "/api/cfg", c)

    @test
    def _():
        "Khóa tài khoản thì bị đẩy ra ngay"
        c = ad.ok("GET", "/api/me")["cfg"]
        next(u for u in c["users"] if u["u"] == "lan")["off"] = True
        ad.ok("PUT", "/api/cfg", c)
        lan.denied(401, "GET", "/api/ls")
        wait_ev(ql, lambda m: m is None)
        anon.denied(403, "POST", "/api/login", {"u": "lan", "p": "matkhau-lan"})

    def raw(data):
        with srv.socket.create_connection(("127.0.0.1", srv.PORT), timeout=5) as x:
            x.sendall(data)
            out = b""
            while chunk := x.recv(65536):
                out += chunk
            return out

    @test
    def _():
        "Dung lượng khai báo sai hoặc chunked thì bị từ chối và đóng kết nối ngay"
        for h in (b"Content-Length: -1", b"Content-Length: abc", b"Content-Length: 2\r\nContent-Length: 9", b"Transfer-Encoding: chunked"):
            t = time.time()
            r = raw(b"POST /api/login HTTP/1.1\r\nHost: x\r\nX-App: 1\r\n" + h + b"\r\n\r\n{}")
            assert r.startswith(b"HTTP/1.1 400") and r.count(b"HTTP/1.1") == 1 and time.time() - t < 3, (h, r[:80])
        anon.denied(413, "POST", "/api/login", {"u": "admin", "p": "x" * 70000})
        anon.denied(400, "POST", "/api/login", b"[" * 60000)

    @test
    def _():
        "LFI, RFI, SQL Injection: chuỗi tấn công chỉ là dữ liệu, không đọc được gì"
        for p in ("../../data/config.json", "..%2f..%2fdata%2fconfig.json", "KhoA/%2e%2e/data/config.json", "KhoA\\..\\data\\config.json", "\\\\127.0.0.1\\C$\\Windows\\win.ini",
                  "C:/Windows/win.ini", "http://127.0.0.1/x", "file:///C:/Windows/win.ini", "KhoA/Chung/doc.txt\0.png", "KhoA/' OR '1'='1"):
            for q in (quote(p), p.replace("\\", "%5C").replace(" ", "%20").replace("\0", "%00")):
                s, j = ad.req("GET", "/api/file?p=" + q)
                assert s in (400, 404), f"{p} -> {s} {j}"
        for u in ("admin' OR '1'='1", "admin'--", "' UNION SELECT 1--"):
            Web().denied(403, "POST", "/api/login", {"u": u, "p": "' OR '1'='1"})
        for p in ("/server.py", "/data/config.json", "/../data/config.json", "/%2e%2e/server.py"):
            anon.denied(404, "GET", p)

    @test
    def _():
        "Mọi câu trả lời có header bảo mật; trang chính không cho script lạ"
        for w, p in ((anon, "/"), (anon, "/api/me"), (anon, "/khong-co"), (ad, f("KhoA/Chung/doc.txt"))):
            w.req("GET", p)
            for k in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Permissions-Policy", "Content-Security-Policy"):
                eq(len(w.head.get_all(k) or []), 1, f"{p} {k}")
        anon.req("GET", "/")
        code = anon.head["Content-Security-Policy"].split("script-src")[1].split(";")[0]
        assert "'sha256-" in code and "'unsafe-inline'" not in code, code

    @test
    def _():
        "API key đã lưu không bị gửi sang địa chỉ khác, kể cả qua chuyển hướng"
        seen = []

        class Ai(srv.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                seen.append((self.path, self.headers.get("Authorization")))
                if self.path.startswith("/di/"):
                    self.send_response(302)
                    self.send_header("Location", "/bay")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                out = b'{"choices":[{"message":{"content":"OK"}}]}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                self.send_error(404)

            def log_message(self, *a):
                pass

        fake = srv.ThreadingHTTPServer(("127.0.0.1", 0), Ai)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{fake.server_port}"
        ask = {"system": "", "msgs": [{"role": "user", "content": "hi"}]}

        def save(**ai):
            c = ad.ok("GET", "/api/me")["cfg"]
            c["ai"] = {"mode": "openai", "model": "m", **ai}
            return ad.ok("PUT", "/api/cfg", c)["cfg"]["ai"]
        try:
            assert save(url=base + "/v1", key="bi-mat")["hasKey"]
            eq(ad.ok("POST", "/api/llm", ask)["text"], "OK")
            eq(seen.pop(), ("/v1/chat/completions", "Bearer bi-mat"))
            ad.ok("POST", "/api/llm", {**ask, "ai": {"mode": "openai", "url": base + "/khac", "model": "m"}})
            eq(seen.pop(), ("/khac/chat/completions", None))
            assert save(url=base + "/v1", mode="offline")["hasKey"] and save(url=base + "/v1")["hasKey"], "tắt rồi bật lại phải còn key"
            assert not save(url=base + "/di")["hasKey"], "đổi địa chỉ thì phải nhập lại key"
            save(url=base + "/di", key="bi-mat")
            ad.denied(502, "POST", "/api/llm", ask)
            eq([p for p, _ in seen], ["/di/chat/completions"], "không được đi theo chuyển hướng")
            ad.denied(400, "POST", "/api/llm", {**ask, "msgs": [{"role": "system", "content": "x"}]})
        finally:
            save(mode="offline", url="")
            fake.shutdown()

    @test
    def _():
        "Người khác không cắt được kênh real-time bằng cách dùng lại mã kết nối"
        c = ad.ok("GET", "/api/me")["cfg"]
        c["users"].append({"u": "an2", "name": "", "role": "user", "groups": [], "off": False, "pw": "matkhau-an2"})
        ad.ok("PUT", "/api/cfg", c)
        an = Web("ad")
        an.login("an2", "matkhau-an2")
        an.denied(409, "GET", "/api/events?c=ad")

    @test
    def _():
        "Mật khẩu dễ đoán bị từ chối; dò mật khẩu cũ bị giới hạn; đăng nhập được ghi nhật ký"
        an = Web()
        an.login("an2", "matkhau-an2")
        for bad in ("12345678", "Password1", "aaaaaaaa"):
            an.denied(400, "POST", "/api/password", {"old": "matkhau-an2", "new": bad})
        for _ in range(7):
            an.denied(403, "POST", "/api/password", {"old": "sai", "new": "matkhau-an3"})
        an.denied(429, "POST", "/api/password", {"old": "matkhau-an2", "new": "matkhau-an3"})
        log = (TMP / "data" / "activity.log").read_text(encoding="utf-8")
        assert '"act": "login", "user": "an2"' in log and '"act": "login_fail"' in log and "matkhau" not in log

    @test
    def _():
        "Quét virus: chặn tải lên, chặn mở file có sẵn, báo file chép từ Explorer, tắt là mở lại được"
        keep = srv.amsi_scan, srv.av_engine, srv.AV_CHUNK
        srv.amsi_scan, srv.AV_CHUNK = lambda data, name: b"VIRUS-GIA" in data, 1 << 20
        chung, do = A / "Chung", lambda x: ad.ok("POST", "/api/machine", {"do": x})
        av = lambda: ad.ok("GET", "/api/machine")["av"]

        def until(fn, what):
            end = time.time() + 8
            while not fn():
                assert time.time() < end, "quá thời gian chờ: " + what
                time.sleep(0.05)
        (chung / "cu.txt").write_bytes(b"x VIRUS-GIA")
        (chung / "goc").mkdir()
        try:
            srv.av_engine = lambda: ""
            ad.denied(400, "POST", "/api/machine", {"do": "av_on"})
            srv.av_engine = lambda: "Thử"
            ad.ok("GET", f("KhoA/Chung/cu.txt"))
            do("av_on")
            q = ad.listen()
            ad.denied(403, "GET", f("KhoA/Chung/cu.txt"))
            ad.denied(403, "GET", f("KhoA/Chung/cu.txt") + "&dl=1", headers={"Range": "bytes=0-1"})
            ad.ok("GET", f("KhoA/Chung/doc.txt"))
            for mode in ("new", "over", "keep"):  # mẫu nằm vắt qua ranh giới hai lần đọc
                ad.denied(422, "PUT", f("KhoA/Chung/len.txt") + "&mode=" + mode, b"a" * ((1 << 20) - 4) + b"VIRUS-GIA")
            assert not (chung / "len.txt").exists() and not list(A.rglob(".dr_*")), "file có virus còn sót"
            ad.ok("PUT", f("KhoA/Chung/len.txt"), b"sach")
            (chung / "chep.txt").write_bytes(b"VIRUS-GIA")
            wait_ev(q, lambda m: m and any(a["act"] == "virus" and a["path"] == "KhoA/Chung/chep.txt" for a in m.get("acts", [])))
            nguon = TMP / "nguon"
            (nguon / "trong").mkdir(parents=True)
            (nguon / "trong" / "sau.txt").write_bytes(b"VIRUS-GIA")
            os.rename(nguon, chung / "goc" / "nguon")
            until(lambda: "KhoA/Chung/goc/nguon/trong/sau.txt" in av()["bad"], "thư mục được chép vào")
            ad.ok("POST", "/api/rename", {"p": "KhoA/Chung/chep.txt", "to": "ten-khac.txt"})
            ad.denied(403, "GET", f("KhoA/Chung/ten-khac.txt"))
            ad.ok("POST", "/api/delete", {"p": "KhoA/Chung/ten-khac.txt"})
            (B / "ngu.txt").write_bytes(b"VIRUS-GIA")
            do("av_scan")
            until(lambda: not av()["job"]["running"], "quét toàn bộ")
            s1 = av()
            assert s1["job"]["done"] == s1["job"]["total"] > 0 and s1["stopped"] == 3 and s1["errors"] == 0, s1
            eq(s1["bad"], ["KhoA/Chung/cu.txt", "KhoA/Chung/goc/nguon/trong/sau.txt", "KhoB/ngu.txt"])
            srv.av_engine = lambda: ""
            (chung / "cu.txt").write_bytes(b"x VIRUS-GIA 2")
            ad.ok("GET", f("KhoA/Chung/cu.txt"))
            assert av()["errors"] and not av()["engine"], "phải báo là không quét được"
            c = ad.ok("GET", "/api/me")["cfg"]
            ad.ok("PUT", "/api/cfg", c)
            assert srv.av_on(), "lưu cấu hình khác không được làm tắt quét virus"
            srv.av_engine = lambda: "Thử"
            do("av_off")
            ad.ok("GET", f("KhoA/Chung/cu.txt"))
            log = (TMP / "data" / "activity.log").read_text(encoding="utf-8")
            assert '"act": "virus_upload"' in log and '"act": "machine:av_off"' in log
        finally:
            srv.amsi_scan, srv.av_engine, srv.AV_CHUNK = keep

    @test
    def _():
        "Phần mềm diệt virus thật trên máy này trả lời được và báo sạch với file sạch"
        if srv.av_engine():
            eq(srv.scan_file(str(A / "Chung" / "doc.txt"), "doc.txt"), False)
        else:
            print("      (bỏ qua: máy này không có phần mềm diệt virus nào đang chạy)")

    @test
    def _():
        "Một máy mở quá nhiều kết nối thì phần dư bị từ chối, đóng bớt là dùng lại được"
        keep, srv.MAX_CONN_IP = srv.MAX_CONN_IP, s.conns["127.0.0.1"] + 5
        held = []
        try:
            for _ in range(12):
                held.append(srv.socket.create_connection(("127.0.0.1", srv.PORT), timeout=5))
            time.sleep(0.3)
            assert s.conns["127.0.0.1"] <= srv.MAX_CONN_IP
            for x in held:
                x.close()
            time.sleep(0.5)
            anon.ok("GET", "/api/me")
        finally:
            srv.MAX_CONN_IP = keep

    @test
    def _():
        "Chặn dò mật khẩu, cấu hình không chứa mật khẩu gốc"
        for i in range(10):
            anon.denied(403, "POST", "/api/login", {"u": "admin", "p": "sai"})
            if i == 5:
                Web().login("an2", "matkhau-an2")  # đăng nhập đúng tài khoản khác không được xóa số lần dò admin
        anon.denied(429, "POST", "/api/login", {"u": "admin", "p": "matkhau-admin"})
        assert "matkhau" not in (TMP / "data" / "config.json").read_text(encoding="utf-8")


HEAD_JS = """<script>window.__errs=[];addEventListener('error',e=>__errs.push('error: '+(e.message||e.type)),true);
addEventListener('unhandledrejection',e=>__errs.push('rejection: '+(e.reason?.message||e.reason)));
document.addEventListener('securitypolicyviolation',e=>__errs.push('csp: '+e.violatedDirective+' '+e.blockedURI));
{const o=console.error;console.error=(...a)=>{__errs.push('console: '+a.map(x=>x?.message||String(x)).join(' '));o.apply(console,a)}}</script>"""

TEST_JS = r"""<script>(async()=>{
const R=[],sleep=ms=>new Promise(r=>setTimeout(r,ms)),ok=(c,m)=>{if(!c)throw Error(m)},all=(s,r=document)=>[...r.querySelectorAll(s)];
async function until(f,m,ms=9000){const e=Date.now()+ms;for(;;){const v=await f();if(v)return v;if(Date.now()>e)throw Error('Quá thời gian chờ: '+m+' | '+$('#toast').textContent+' | '+($('#gate .err')?.textContent||''));await sleep(25)}}
async function test(name,f){const t=Date.now();let err;try{await f()}catch(e){err=e.message}R.push([name,err||'',Date.now()-t]);if(err)all('dialog,.menu').forEach(d=>d.remove())}
const btn=(t,r=document)=>{const b=all('button',r).filter(b=>b.textContent.trim()===t).at(-1)||all('button',r).find(b=>b.textContent.includes(t));if(!b)throw Error('Không thấy nút '+t);return b};
const names=()=>all('#list .it').map(r=>r.title),row=n=>until(()=>all('#list .it').find(r=>r.title===n),'mục '+n),gone=n=>until(()=>!names().includes(n),n+' biến mất');
const dl=n=>until(()=>{const d=all('dialog');return d.length>=n&&d.at(-1)},'hộp thoại '+n),none=()=>until(()=>!$('dialog'),'đóng hộp thoại');
const disk=(op,p,t='')=>fetch('/__disk',{method:'POST',body:JSON.stringify([op,p,t])}).then(r=>r.text());
const menuPick=async(m,i)=>{btn(m,$('#menubar')).click();btn(i,await until(()=>$('.menu'),'menu')).click()};
const gate=()=>all('#gate input'),login=async(u,p)=>{await until(()=>gate().length===2,'form đăng nhập');gate()[0].value=u;gate()[1].value=p;btn('Đăng nhập',$('#gate')).click()};
const acr=(d,p)=>all('.acr',d).find(r=>r.dataset.p===p),sl=(d,p)=>acr(d,p)?.querySelector('select'),setLv=async(d,p,v)=>{const s=await until(()=>sl(d,p),'dòng '+p);s.value=v;s.dispatchEvent(new Event('change'));await until(()=>sl(d,p)&&sl(d,p)!==s&&sl(d,p).value===v,'đặt quyền '+p)},dispatchEvent0=(k,c)=>document.body.dispatchEvent(new KeyboardEvent('keydown',{key:k,ctrlKey:!!c,bubbles:true,cancelable:true}));
const news=t=>until(()=>all('#news button').some(b=>b.textContent.includes(t)),'thông báo '+t);
await test('Mở trang là thấy đăng nhập, không phải chọn thư mục',async()=>{ok(!isSecureContext,'Cần chạy như máy khác trong mạng');await until(()=>gate().length===2,'form');ok(!/Chọn thư mục/.test($('#gate').textContent),'Còn nút chọn thư mục');ok(document.title==='DocuHub'&&$('#gate .logo').naturalWidth===324&&$('link[rel=icon]').href.startsWith('data:image/png'),'Thiếu tên hoặc logo')});
await test('Script bị chèn vào trang thì trình duyệt không chạy',async()=>{const n=__errs.length,s=document.createElement('script');s.textContent='window.__xss=1';document.body.append(s);const d=document.createElement('div');d.innerHTML='<img src=x: onerror="window.__xss=1">';document.body.append(d);await sleep(200);s.remove();d.remove();ok(!window.__xss,'Script chèn đã chạy');ok(__errs.splice(n).some(e=>e.startsWith('csp: script-src')),'Không thấy CSP chặn')});
await test('Đăng nhập lần đầu vào thẳng ứng dụng, đổi mật khẩu khi muốn',async()=>{await login('admin',window.__pw);await until(()=>!$('#app').hidden,'giao diện');await dl(1);pwDlg();const d=await dl(2),i=all('input',d);i[0].value=__pw;i[1].value=i[2].value='matkhau-admin';btn('Đổi mật khẩu',d.querySelector('.df')).click();await until(()=>all('dialog').length===1,'đổi xong')});
await test('Quản trị thêm thư mục bằng hộp Chọn và Kiểm tra',async()=>{btn('Thêm thư mục hoặc ổ đĩa',await dl(1)).click();const d=await dl(2),i=all('input',d);i[0].value=__root;btn('Chọn…',d).click();const b=await dl(3);await until(()=>b.textContent.includes('KhoA'),'danh sách thư mục');btn('KhoA',b.querySelector('.brw')).click();await until(()=>b.querySelector('.path').textContent.endsWith('KhoA'),'mở KhoA');
  btn('..',b.querySelector('.brw')).click();await until(()=>b.querySelector('.path').textContent===__root,'lên một cấp');btn('KhoA',b.querySelector('.brw')).click();await until(()=>b.querySelector('.path').textContent.endsWith('KhoA'),'mở lại KhoA');btn('Chọn thư mục này',b).click();await until(()=>i[0].value.endsWith('KhoA')&&i[1].value==='KhoA','điền đường dẫn');
  btn('Kiểm tra',d).click();await until(()=>d.textContent.includes('Máy chủ ghi được'),'kết quả kiểm tra');btn('Lưu',d).click();await until(()=>all('dialog').length===1&&$('dialog').textContent.includes(__root),'đã lưu');btn('Đóng',$('dialog .df')).click();await none();await row('KhoA')});
await test('Hộp chọn hiện các ổ đĩa của máy chủ',async()=>{await menuPick('Quản trị','Thư mục và ổ đĩa');btn('Thêm thư mục hoặc ổ đĩa',await dl(1)).click();btn('Chọn…',await dl(2)).click();const b=await dl(3);await until(()=>b.textContent.includes('C:\\'),'ổ C');all('dialog').reverse().forEach(d=>btn('✕',d).click());await none()});
await test('Thêm người dùng',async()=>{await menuPick('Quản trị','Người dùng');btn('Thêm người dùng',await dl(1)).click();const d=await dl(2),i=all('input',d);i[0].value='lan';i[1].value='Lan';i[2].value='matkhau-lan';btn('Lưu',d).click();const a=await until(()=>all('dialog').find(d=>d.querySelector('.acc')),'mở phân quyền');await setLv(a,'KhoA','1');acr(a,'KhoA').querySelector('.tg').click();await until(()=>acr(a,'KhoA/Phòng IT'),'thư mục con');ok(sl(a,'KhoA/Phòng IT').options[0].textContent==='Kế thừa: Chỉ xem','Không kế thừa: '+sl(a,'KhoA/Phòng IT').options[0].textContent);await setLv(a,'KhoA/Phòng IT','3');btn('Lưu',a.querySelector('.df')).click();await until(()=>!document.querySelector('.acc'),'lưu quyền');
  btn('Thêm người dùng',$('dialog')).click();const e=await dl(2),j=all('input',e);j[0].value='an';j[2].value='matkhau-an';btn('Lưu',e).click();const b=await until(()=>all('dialog').find(d=>d.querySelector('.acc')),'phân quyền An');ok(b.querySelector('select').value==='u:an','Sai tài khoản');const w=b.querySelector('select');w.value='*';w.dispatchEvent(new Event('change'));await until(()=>acr(b,'KhoA'),'cây');if(!acr(b,'KhoA/Chung'))acr(b,'KhoA').querySelector('.tg').click();await until(()=>acr(b,'KhoA/Chung'),'Chung');await setLv(b,'KhoA/Chung','2');
  w.value='u:lan';w.dispatchEvent(new Event('change'));await until(()=>sl(b,'KhoA/Chung')?.options[0].textContent.includes('Chia sẻ chung: Xem và tải xuống'),'Lan thấy quyền chung');btn('Lưu',b.querySelector('.df')).click();await until(()=>!document.querySelector('.acc'),'lưu');btn('Đóng',$('dialog .df')).click();await none();
  const lv=(u,p)=>level(p,S.cfg.users.find(x=>x.u===u));ok(lv('lan','KhoA')===1&&lv('lan','KhoA/Phòng IT/x')===3&&lv('lan','KhoA/Chung')===2&&lv('an','KhoA')===0&&lv('an','KhoA/Chung')===2,'Quyền sai')});
await test('Phân quyền thư mục: chọn từng tài khoản rồi thêm, gỡ, tạo mới',async()=>{const P='KhoA/Phòng IT',lv=(u,p)=>level(p,S.cfg.users.find(x=>x.u===u)),tr=(d,w)=>all('.own tr',d).find(r=>r.dataset.w===w),add=async(d,w,l)=>{const[a,b]=all('select',d);a.value=w;ok(a.value===w,'Không có '+w);b.value=l;btn('Thêm',d).click();await until(()=>tr(d,w),'dòng '+w)};
  permDlg(P);let d=await dl(1);ok(tr(d,'u:lan')&&!tr(d,'u:an'),'Danh sách ban đầu sai');ok(!d.textContent.includes('[object')&&all('table:not(.own) td',d).some(t=>t.textContent==='an'),'Bảng tài khoản còn lại sai');ok(all('option',d).some(o=>o.value==='u:lan'&&o.disabled),'Thêm trùng được');await add(d,'u:an','1');await add(d,'*','0');ok(lv('an',P)===0,'Áp dụng khi chưa lưu');btn('Lưu',d.querySelector('.df')).click();await none();ok(lv('an',P)===1&&lv('lan',P)===3,'Sai quyền sau khi lưu');
  permDlg(P);d=await dl(1);btn('Gỡ',tr(d,'u:an')).click();btn('Gỡ',tr(d,'*')).click();btn('Tạo tài khoản mới…',d).click();const u=await dl(2),i=all('input',u);i[0].value='moi';i[2].value='matkhau-moi';btn('Lưu',u.querySelector('.df')).click();await until(()=>tr(d,'u:moi'),'tài khoản mới');const[a,b]=all('select',d);a.value='g:x';a.value='u:an';b.value='2';btn('Lưu',d.querySelector('.df')).click();await none();ok(lv('an',P)===2&&lv('moi',P)===2-1&&!S.cfg.rules.some(r=>r.who==='*'&&r.path===P),'Sai: '+JSON.stringify(S.cfg.rules));
  permDlg(P);d=await dl(1);btn('Gỡ',tr(d,'u:an')).click();btn('Lưu',d.querySelector('.df')).click();await none();ok(lv('an',P)===0,'Chưa gỡ')});
await test('Trợ lý AI: robot, gợi ý, Ctrl+K, chấm đỏ',async()=>{ok($('#fab img').naturalWidth>50,'Thiếu ảnh robot');$('#fab').click();ok(!$('#ai').hidden,'Không mở');btn('Có những thư mục nào',$('#msgs')).click();await until(()=>!aiRun&&all('#msgs .src').some(s=>s.textContent.includes('Phòng IT')),'liệt kê thư mục');askAi('Cách tải file lên');await until(()=>all('#msgs .ai').at(-1).textContent.includes('biểu tượng tải lên'),'hướng dẫn');
  askAi('hướng dẫn vpn');dispatchEvent0('Escape');ok($('#ai').hidden,'Esc không đóng');await until(()=>!$('#fab i').hidden,'chấm đỏ');dispatchEvent0('k',true);ok(!$('#ai').hidden&&$('#fab i').hidden,'Ctrl+K không mở');await until(()=>all('#msgs .src').at(-1).textContent.includes('vpn.txt'),'kết quả vpn');$('#ainew').click();ok($('.hi'),'Không về lời chào');$('#aimin').click()});
await test('Xem trước văn bản, ảnh, Word',async()=>{(await row('KhoA')).click();(await row('Chung')).click();(await row('doc.txt')).click();await until(()=>$('#pv pre')?.textContent==='xin chào','txt');
  await classic('zip');const z=new JSZip();z.file('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>');z.file('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>');z.file('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Biên bản bàn giao</w:t></w:r></w:p></w:body></w:document>');
  $('#b6').click();const d=await dl(1),i=d.querySelector('input[type=file]'),t=new DataTransfer();t.items.add(new File([await z.generateAsync({type:'blob'})],'bb.docx'));t.items.add(new File(['<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"/>'],'a.svg'));i.files=t.files;i.dispatchEvent(new Event('change'));btn('Tải lên',d.querySelector('.df')).click();await none();
  (await row('bb.docx')).click();await until(()=>$('#pv section.docx')?.textContent.includes('Biên bản'),'docx');(await row('a.svg')).click();await until(()=>$('#pv img')?.naturalWidth>0,'svg')});
await test('Mở bằng ứng dụng: mở ngay không hỏi, chưa cài thì mới hướng dẫn, đã ghép máy thì không qua trình duyệt',async()=>{const x={path:'KhoA/Chung/doc.txt',name:'doc.txt'},L=[],claim=(t,device)=>post('/api/open/start',{t,device});launch=u=>L.push(u.slice(15));WAIT=1;ok(acts(x).some(b=>b.textContent==='Mở bằng ứng dụng'&&!b.disabled),'Thiếu nút');
  let p=openApp(x);await until(()=>L.length===1,'gửi vé');ok(!$('dialog'),'Hỏi trước khi mở');ok(/^[\w-]{43}$/.test(L[0]),L[0]);let d=await dl(1);ok(d.textContent.includes('Tải chương trình'),'Không hướng dẫn cài');LIMIT=1;await sleep(1500);ok($('dialog'),'Hộp hướng dẫn tự đóng khi chưa cài xong');LIMIT=170;btn('Đã cài, mở file',d).click();await until(()=>L.length===2,'vé mới');const key=(await claim(L[1])).device;await p;await none();
  const w=fetch('/api/open/wait',{headers:{'X-Device':key}}).then(r=>r.json());await sleep(200);WAIT=9;p=openApp(x);const{t}=await w;ok(t&&L.length===2,'Vẫn qua trình duyệt');await claim(t,key);await p;ok(!$('dialog')&&L.length===2,'Còn hỏi')});
await test('Sửa file rồi lưu xuống ổ đĩa',async()=>{(await row('doc.txt')).dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));const d=await dl(1);btn('Sửa nội dung',d).click();const ta=await until(()=>d.querySelector('textarea.ed'),'ô sửa');ta.value='đã sửa';ta.dispatchEvent(new Event('input'));btn('Lưu (Ctrl+S)',d).click();await until(async()=>await disk('read','KhoA/Chung/doc.txt')==='đã sửa','ghi đĩa');btn('✕',d).click();await none()});
await test('Real-time: file mới từ Explorer tự hiện và có thông báo',async()=>{await until(()=>$('#net').textContent==='Trực tuyến','kết nối');await disk('write','KhoA/Chung/từ explorer.txt','1');await row('từ explorer.txt');await news('từ explorer.txt')});
await test('Real-time: file đang xem tự cập nhật nội dung',async()=>{(await row('từ explorer.txt')).click();await until(()=>$('#pv pre')?.textContent==='1','bản cũ');await disk('write','KhoA/Chung/từ explorer.txt','bản mới');await until(()=>$('#pv pre')?.textContent==='bản mới','bản mới')});
await test('Real-time: xóa bên ngoài thì mục biến mất',async()=>{await disk('del','KhoA/Chung/từ explorer.txt');await gone('từ explorer.txt');await until(()=>$('#pv').textContent.includes('Chọn một file'),'đóng xem trước')});
await test('Tìm theo tên và nội dung',async()=>{$('#q').value='vpn';$('#q').dispatchEvent(new Event('input'));await row('vpn.txt');$('#qm').value='all';$('#q').value='huong dan';await search();ok(names().includes('vpn.txt'),'Không tìm thấy theo nội dung');$('#qm').value='name';await go('KhoA')});
await test('Bảy cấp thư mục có bảy màu khác nhau',async()=>{const l=all('#lv i').map(i=>getComputedStyle(i).backgroundColor);ok(l.length===7&&new Set(l).size===7,'Chú thích: '+l);let p='KhoA/Chung';for(let i=3;i<=7;i++){p+='/Cấp '+i;await post('/api/mkdir',{p})}await go(p);await until(()=>all('#tree .rw').some(r=>r.dataset.p===p),'cây 7 cấp');const seg=p.split('/'),c=seg.map((_,i)=>{const r=all('#tree .rw').find(r=>r.dataset.p===seg.slice(0,i+1).join('/'));return getComputedStyle(r.querySelector('.fi')).color});ok(new Set(c).size===7&&c.join()===l.join(),'Màu cây: '+c);await post('/api/delete',{p:'KhoA/Chung/Cấp 3'});await go('KhoA')});
await test('Tạo, đổi tên, xóa thư mục',async()=>{const enterName=async(v,b)=>{const d=await dl(1);d.querySelector('input').value=v;btn(b,d).click();await none()};$('#b5').click();await enterName('Dự án','Tạo');await row('Dự án');guard(ren)(S.items.find(x=>x.name==='Dự án'));await enterName('Dự án 2','Đổi tên');await row('Dự án 2');guard(del)(S.items.find(x=>x.name==='Dự án 2'));btn('Xóa vĩnh viễn',await dl(1)).click();await gone('Dự án 2');ok(!all('#news button').some(b=>b.textContent.includes('Dự án')),'Tự báo cho chính mình')});
await test('Hoạt động gần đây',async()=>{$('#bell').click();const d=await dl(1);ok(d.textContent.includes('Dự án 2')&&d.textContent.includes('từ explorer.txt'),'Thiếu lịch sử');btn('✕',d).click();await none()});
await test('Địa chỉ theo IP và file mở nhanh trong Quản trị',async()=>{await menuPick('Quản trị','Tên kho và địa chỉ');const d=await dl(1);ok(d.querySelector('.path').textContent===S.url&&/\/\/\d/.test(S.url)&&!/\/\/\d/.test(S.alt),'Địa chỉ đầu không theo IP');const i=all('input',d);i[0].value='Kho thử';i[1].value=__root+'\\KhoB';btn('Lưu',d.querySelector('.df')).click();await none();ok((await disk('read','KhoB/Mở DocuHub.html')).includes('Kho thử'),'Không có file')});
await test('Hộp Máy chủ trong Quản trị',async()=>{await menuPick('Quản trị','Máy chủ');const d=await dl(1),l=t=>all('.db>div>div',d).find(x=>x.textContent.includes(t));ok(l('Tường lửa')&&l('Dừng máy chủ'),'Thiếu mục');btn('Bật',l('Tự chạy')).click();await until(()=>l('Tự chạy').textContent.includes('Đang bật'),'bật');btn('Tắt',l('Tự chạy')).click();await until(()=>l('Tự chạy').textContent.includes('Đang tắt'),'tắt');btn('Bật',l('Quét virus')).click();await until(()=>l('Quét virus').textContent.includes('Đang bật, dùng Thử'),'bật quét');btn('Quét ngay',l('Quét toàn bộ')).click();await until(()=>l('Quét toàn bộ').textContent.includes('Lần gần nhất'),'quét xong');btn('Tắt',l('Quét virus')).click();btn('Tắt',(await dl(2)).querySelector('.df')).click();await until(()=>l('Quét virus').textContent.includes('Đang tắt'),'tắt quét');btn('Dừng',l('Dừng máy chủ')).click();const c=await dl(2);ok(c.textContent.includes('Mo_May_Chu.pyw'),'Không chỉ cách bật lại');btn('Hủy',c).click();btn('✕',d).click();await none()});
await test('Mất kết nối khi mở bằng IP thì gợi ý địa chỉ theo tên máy',async()=>{ok(!byIp(),'Đang mở bằng tên');MOVED=50;moved(false);await sleep(120);ok(!$('#moved'),'Gợi ý thừa');});
await test('Tải lại trang vẫn giữ đăng nhập; đăng xuất về form',async()=>{ok((await getJ('/api/me')).user.u==='admin','Mất phiên');await menuPick('Tệp','Đăng xuất');await until(()=>gate().length===2,'form');ok(!(await getJ('/api/me')).user,'Phiên còn sống')});
await test('An chỉ thấy mục chia sẻ chung; Lan sửa được đúng một thư mục',async()=>{await login('an','matkhau-an');(await row('KhoA')).click();await row('Chung');ok(names().join()==='Chung','An thấy: '+names());await menuPick('Tệp','Đăng xuất');await login('lan','matkhau-lan');(await row('KhoA')).click();(await row('Phòng IT')).click();await until(()=>S.cur==='KhoA/Phòng IT'&&!$('#b5').disabled,'được sửa Phòng IT');await go('KhoA/Chung');ok($('#b5').disabled,'Sửa được Chung');
  let e1;try{await post('/api/mkdir',{p:'KhoA/Chung/x'})}catch(e){e1=e}ok(e1,'Máy chủ cho ghi');await menuPick('Tệp','Đăng xuất')});
await test('Nhân viên đăng nhập, đang xem thì bị thu hồi quyền',async()=>{await login('lan','matkhau-lan');await until(()=>!$('#app').hidden,'giao diện');ok(!all('#menubar button').some(b=>b.textContent==='Quản trị'),'Thấy menu Quản trị');await row('KhoA');ok($('#b5').disabled,'Tạo được ở gốc');(await row('KhoA')).click();(await row('Kế toán')).click();await row('lương.txt');await disk('ban','KhoA/Kế toán');await until(()=>S.cur==='KhoA','bị đưa ra ngoài');await gone('Kế toán')});
await test('Không có lỗi script hay vi phạm CSP',async()=>ok(!__errs.length,__errs.join(' | ')));
await fetch('/__result',{method:'POST',body:JSON.stringify(R)});
})()</script>"""


def chrome():
    return str(next(p for e in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData") for r in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe")
                    if (p := Path(os.environ.get(e, "")) / r).is_file()))


def fake_machine():
    """Test không được đụng registry thật hay hộp hỏi quyền của Windows."""
    srv.RUN_KEY = "Software\\dr_test_" + srv.secrets.token_hex(4)
    asked = []
    srv.elevate = lambda exe, params: asked.append(params) or False
    return asked


def link():
    asked = fake_machine()
    hits = queue.Queue()

    class H(srv.Handler):
        def do_GET(self):
            if self.path == "/":
                hits.put(self.headers["Host"])
            super().do_GET()

    class Fake(srv.BaseHTTPRequestHandler):  # máy khác nhận lại IP cũ
        def do_GET(self):
            hits.put("GIẢ " + self.path) if self.path == "/" else None
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'{"id":"kho-khac"}')

        def log_message(self, *a):
            pass

    srv.Handler, srv.LINK_EVERY = H, 0.3
    s = srv.start("127.0.0.1", 0)
    fake = srv.Server(("127.0.0.1", 0), Fake)
    for x in (s, fake):
        threading.Thread(target=x.serve_forever, daemon=True).start()
    ad, share = Web(), TMP / "chung"
    share.mkdir()
    pw = first_password()
    ad.login("admin", pw)
    ad.ok("POST", "/api/password", {"old": pw, "new": "matkhau-admin"})
    configure(ad)
    file = share / srv.LINK_NAME
    real_urls, P = srv.all_urls, srv.PORT

    def open_link(tag, *rules):
        p = subprocess.Popen([chrome(), "--headless=new", f"--user-data-dir={TMP / ('p' + tag)}", "--no-first-run", "--disable-extensions", "--disable-background-networking",
                              "--host-resolver-rules=" + " , ".join([*rules, "MAP * ~NOTFOUND", "EXCLUDE 127.0.0.1"]), file.as_uri()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            return hits.get(timeout=20)
        finally:
            p.terminate()
            p.wait(10)

    @test
    def _():
        "IP đang dùng đứng đầu danh sách địa chỉ, rồi tên máy, rồi IP phụ; HTTPS hoặc mất mạng thì tên máy đứng đầu"
        u, host, ip = real_urls(), srv.socket.gethostname(), srv.main_ip()
        by_name, by_ip = f"http://{host}:{P}", f"http://{ip}:{P}"
        eq(u[:2] if ip else u[:1], [by_ip, by_name] if ip else [by_name])
        eq(len(u), len(set(u)), "địa chỉ trùng")
        me = Web().ok("GET", "/api/me")
        eq(me["url"], u[0])
        assert "alt" not in me, "chưa đăng nhập thì không cần biết tên máy"
        eq(ad.ok("GET", "/api/me")["alt"], by_name)
        real_ip = srv.main_ip
        try:
            srv.SCHEME = "https"
            eq(real_urls()[0], f"https://{host}:{P}")
            srv.SCHEME, srv.main_ip = "http", lambda: ""
            eq(real_urls()[0], by_name)
        finally:
            srv.SCHEME, srv.main_ip = "http", real_ip

    @test
    def _():
        "Quản trị chọn thư mục chung thì file mở nhanh được tạo, không lộ gì ngoài địa chỉ"
        c = ad.ok("GET", "/api/me")["cfg"]
        ad.denied(400, "PUT", "/api/cfg", {**c, "shortcut": str(TMP / "khong-co")})
        ad.ok("PUT", "/api/cfg", {**c, "shortcut": str(share)})
        t = file.read_text(encoding="utf-8")
        assert srv.CFG["id"] in t and "hash" not in t and "KhoA" not in t and "lan" not in t.split("const D=")[1].split(";")[0]
        eq(ad.ok("GET", "/api/drives")["linkError"], "")
        lan = Web("lan")
        assert "shortcut" not in lan.login("lan", "matkhau-lan")["cfg"]

    @test
    def _():
        "Đổi IP: file tự cập nhật; mở ra bỏ qua địa chỉ chết và máy khác chiếm IP cũ"
        before, rev = file.read_text(encoding="utf-8"), srv.CFG["rev"]
        srv.all_urls = lambda: [f"http://may-khong-thay.test:{P}", f"http://127.0.0.1:{fake.server_port}", f"http://127.0.0.1:{P}"]
        end = time.time() + 5
        while file.read_text(encoding="utf-8") == before and time.time() < end:
            time.sleep(0.05)
        assert f"127.0.0.1:{P}" in file.read_text(encoding="utf-8"), "file không cập nhật"
        eq(open_link("1"), f"127.0.0.1:{P}")
        eq(srv.CFG["rev"], rev, "cấu hình phải giữ nguyên")

    @test
    def _():
        "Đổi IP nhưng tên máy còn dùng được: vào bằng tên, quyền giữ nguyên"
        srv.all_urls = lambda: [f"http://tenmay.test:{P}", f"http://127.0.0.1:{P}"]
        time.sleep(1)
        eq(open_link("2", "MAP tenmay.test 127.0.0.1"), f"tenmay.test:{P}")
        lan = Web("lan")
        lan.login("lan", "matkhau-lan")
        eq(lan.ls("KhoA"), ["Chung", "Phòng IT"])

    @test
    def _():
        "File bị xóa thì tạo lại; không ghi đè file lạ trùng tên; thư mục mất thì báo lỗi"
        file.unlink()
        end = time.time() + 5
        while not file.exists() and time.time() < end:
            time.sleep(0.05)
        file.write_text("của người khác", encoding="utf-8")
        time.sleep(0.8)
        eq(file.read_text(encoding="utf-8"), "của người khác")
        assert ad.ok("GET", "/api/drives")["linkError"]
        shutil.rmtree(share)
        time.sleep(0.8)
        assert ad.ok("GET", "/api/drives")["linkError"]

    @test
    def _():
        "Chép dữ liệu sang bản khác thì tài khoản và quyền vẫn còn"
        old, users = srv.CFG, [u["u"] for u in srv.CFG["users"]]
        shutil.copytree(srv.DATA_DIR, TMP / "data2")
        keep, srv.DATA_DIR = srv.DATA_DIR, str(TMP / "data2")
        try:
            srv.load_cfg()
            eq(srv.CFG, old)
            eq([u["u"] for u in srv.CFG["users"]], users)
        finally:
            srv.DATA_DIR = keep

    @test
    def _():
        "Quản trị máy chủ: bật và tắt tự chạy cùng Windows"
        try:
            eq([ad.ok("GET", "/api/machine")[k] for k in ("auto", "autoOther", "local")], [False, False, True])
            ad.ok("POST", "/api/machine", {"do": "auto_on"})
            v = srv.auto_value()
            assert "pythonw.exe" in v and "Mo_May_Chu.pyw" in v and "--auto" in v and len(v) <= 260, v
            assert ad.ok("GET", "/api/machine")["auto"]
            ad.ok("POST", "/api/machine", {"do": "auto_off"})
            eq(srv.auto_value(), "")
        finally:
            srv.winreg.DeleteKey(srv.winreg.HKEY_CURRENT_USER, srv.RUN_KEY)
        ad.denied(400, "POST", "/api/machine", {"do": "format"})

    @test
    def _():
        "Tường lửa: đọc đúng luật, chỉ mở cổng cho mạng nội bộ, từ chối yêu cầu từ máy khác"
        base, exe = "v2.10|Action=Allow|Active=TRUE|Dir=In|", srv.python_exe()
        rules = [base + rf"Protocol=6|Profile=Public|App={exe.upper()}|Name=python.exe|", base + r"Protocol=6|LPort=80|Name=web|", base + r"Protocol=17|App=" + exe + "|",
                 base + r"Protocol=6|App=C:\khac.exe|", "v2.10|Action=Allow|Active=FALSE|Dir=In|Protocol=6|App=" + exe + "|"]
        k, srv.fw_rules = srv.fw_rules, lambda: rules
        try:
            eq(srv.fw_state(), {"known": True, "open": ["Public"], "blocked": [], "ours": False})
            ad.denied(403, "POST", "/api/machine", {"do": "fw_on"})
            eq(len(asked), 1)
            assert f"localport={P} remoteip=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16" in asked[0], asked
            rules.append(base + f"Protocol=6|LPort={P}|Name=Quan ly tai lieu {P}|")
            eq(srv.fw_state()["open"], ["Domain", "Private", "Public"])
            ad.ok("POST", "/api/machine", {"do": "fw_on"})
            rules.append(rf"v2.10|Action=Block|Active=TRUE|Dir=In|Protocol=6|Profile=Public|App={exe}|")
            eq(srv.fw_state()["open"], ["Domain", "Private"])
            keep, srv.Handler.is_local = srv.Handler.is_local, lambda self: False
            try:
                ad.denied(403, "POST", "/api/machine", {"do": "fw_off"})
            finally:
                srv.Handler.is_local = keep
            eq(len(asked), 1, "không được hỏi quyền khi từ máy khác")
        finally:
            srv.fw_rules = k
        assert srv.fw_state()["known"]

    @test
    def _():
        "Đường dẫn \\\\IP\\share được nhận ra để đổi sang tên máy"
        eq(srv.unc_by_name("D:\\TaiLieu"), "")
        k1, k2 = srv.socket.gethostbyaddr, srv.os.path.isdir
        srv.socket.gethostbyaddr, srv.os.path.isdir = lambda i: ("MAY-A", [], [i]), lambda p: p == "\\\\MAY-A\\Share\\x"
        try:
            eq(srv.unc_by_name("\\\\10.1.2.3\\Share\\x"), "\\\\MAY-A\\Share\\x")
            eq(srv.unc_by_name("\\\\10.1.2.3\\Khac"), "")
        finally:
            srv.socket.gethostbyaddr, srv.os.path.isdir = k1, k2


def start():
    @test
    def _():
        "Bật bằng Mo_May_Chu.pyw, data được khóa quyền, khởi động lại rồi dừng, đặt lại mật khẩu admin"
        with srv.socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            port = x.getsockname()[1]
        data, keep = TMP / "data3", srv.PORT
        subprocess.run([srv.python_exe("pythonw.exe"), "-B", srv.STARTER, "--auto", "--host", "127.0.0.1", "--port", str(port), "--data", str(data)], timeout=40, check=True)
        w, pid = Web(), 0
        srv.PORT = port
        try:
            pw = (data / "MAT_KHAU_ADMIN_LAN_DAU.txt").read_text(encoding="utf-8").split("Mật khẩu: ")[1].split("\n")[0]
            acl = subprocess.run(["icacls", str(data)], capture_output=True).stdout
            assert b"(I)" not in acl and acl.count(b"(F)") == 3, acl
            w.login("admin", pw)
            again = subprocess.run([srv.python_exe(), "-B", str(Path(srv.APP_DIR) / "server.py"), "--reset-admin", "--port", str(port), "--data", str(data)], capture_output=True)
            assert again.returncode == 1 and pw in (data / "MAT_KHAU_ADMIN_LAN_DAU.txt").read_text(encoding="utf-8"), "không được đặt lại khi máy chủ đang chạy"
            w.ok("POST", "/api/password", {"old": pw, "new": "matkhau-admin"})
            pid = w.ok("GET", "/api/machine")["pid"]
            w.ok("POST", "/api/machine", {"do": "restart"})
            end, new = time.time() + 20, 0
            while time.time() < end and new in (0, pid):
                time.sleep(0.3)
                try:
                    w.login("admin", "matkhau-admin")
                    new = w.ok("GET", "/api/machine")["pid"]
                except (OSError, AssertionError, http.client.HTTPException):
                    pass
            assert new not in (0, pid), "không khởi động lại"
            pid = new
            w.ok("POST", "/api/machine", {"do": "stop"})
            time.sleep(1.5)
            assert not srv.alive(f"http://127.0.0.1:{port}"), "chưa dừng"
            pid = 0
            old = json.loads((data / "config.json").read_text(encoding="utf-8"))
            subprocess.run([srv.python_exe(), "-B", str(Path(srv.APP_DIR) / "server.py"), "--reset-admin", "--port", str(port), "--data", str(data)], capture_output=True, check=True)
            new, pw = json.loads((data / "config.json").read_text(encoding="utf-8")), (data / "MAT_KHAU_ADMIN_LAN_DAU.txt").read_text(encoding="utf-8").split("Mật khẩu: ")[1].split("\n")[0]
            u = new["users"][0]
            eq(srv.hash_pw(pw, u["salt"], u["it"])["hash"], u["hash"], "mật khẩu trong file phải đúng")
            eq({k: v for k, v in new.items() if k not in ("users", "rev")}, {k: v for k, v in old.items() if k not in ("users", "rev")})
        finally:
            srv.PORT = keep
            if pid:
                os.kill(pid, 9)


    @test
    def _():
        "Chạy như dịch vụ: khởi động lại, bị tắt đột ngột thì tự bật lại, dừng hẳn, mất tiến trình giám sát thì thoát theo"
        with srv.socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            port = x.getsockname()[1]
        data, keep, w = TMP / "data4", srv.PORT, Web()
        cmd = [srv.python_exe(), "-E", "-s", "-B", str(Path(srv.APP_DIR) / "server.py"), "--host", "127.0.0.1", "--port", str(port), "--data", str(data), "--supervise"]
        srv.PORT, sup = port, subprocess.Popen(cmd)

        def pid(old=0):
            end = time.time() + 25
            while time.time() < end:
                try:
                    w.login("admin", (data / "MAT_KHAU_ADMIN_LAN_DAU.txt").read_text(encoding="utf-8").split("Mật khẩu: ")[1].split("\n")[0])
                    m = w.ok("GET", "/api/machine")
                    if m["pid"] != old:
                        assert m["service"]
                        return m["pid"]
                except (OSError, AssertionError, http.client.HTTPException):
                    pass
                time.sleep(0.2)
            raise AssertionError("máy chủ không chạy lại")
        try:
            a = pid()
            w.denied(400, "POST", "/api/machine", {"do": "auto_on"})
            w.ok("POST", "/api/machine", {"do": "restart"})
            b = pid(a)
            os.kill(b, 9)
            pid(b)
            w.ok("POST", "/api/machine", {"do": "stop"})
            eq(sup.wait(10), 0)
            sup = subprocess.Popen(cmd)
            pid()
            sup.kill()
            sup.wait(5)
            end = time.time() + 8
            while srv.port_used("127.0.0.1", port):
                assert time.time() < end, "máy chủ con còn chạy"
                time.sleep(0.2)
        finally:
            srv.PORT = keep
            sup.kill()

    @test
    def _():
        "Bộ cài khóa quyền: bỏ hết tài khoản cũ, data chỉ còn hai nhóm, chương trình người khác chỉ đọc"
        me = srv.re.search(rb"S-1-[0-9-]+", srv.sys_tool("whoami.exe", "/user", "/fo", "csv", "/nh").stdout)[0].decode()
        app = TMP / "Doc Hub"
        (app / "data").mkdir(parents=True)
        for x in (app / "server.py", app / "data" / "config.json"):
            x.write_text("x")
            srv.must_run("", "icacls.exe", str(x), "/grant", "*S-1-1-0:F")
        srv.must_run("", "icacls.exe", str(app / "data"), "/inheritance:r", "/grant:r", f"*{me}:(OI)(CI)F", "*S-1-5-11:(OI)(CI)M")
        srv.must_run("", "icacls.exe", str(app), "/grant", "*S-1-5-11:(OI)(CI)M")
        keep = srv.ADMINS_SID, srv.APP_DIR, srv.DATA_DIR
        srv.ADMINS_SID, srv.APP_DIR, srv.DATA_DIR = me, str(app), str(app / "data")  # tài khoản đang test đóng vai nhóm Administrators
        try:
            for _ in range(2):  # cài lại lần nữa cũng phải ra đúng như vậy
                srv.lock_all()
                got = {x.name: set(srv.other_sids(str(x))) for x in (app, app / "server.py", app / "data", app / "data" / "config.json")}
                eq(got, {"Doc Hub": {srv.USERS_SID}, "server.py": {srv.USERS_SID}, "data": set(), "config.json": set()})
            assert b"(RX)" in srv.sys_tool("icacls.exe", str(app / "server.py")).stdout
        finally:
            srv.ADMINS_SID, srv.APP_DIR, srv.DATA_DIR = keep

    @test
    def _():
        "Bộ cài: từ chối khi chưa an toàn, tác vụ hợp lệ, đọc đúng ai có quyền trên thư mục"
        import xml.etree.ElementTree as ET
        pf = os.environ["ProgramFiles"] + r"\Python\python.exe"
        free = ("127.0.0.1", 0)
        assert "Program Files" in srv.install_problem(r"C:\Python315\python.exe", r"D:\DocuHub", *free)
        assert "thư mục riêng" in srv.install_problem(pf, "C:\\", *free) and "thư mục riêng" in srv.install_problem(pf, r"\\may\chung\DocuHub", *free)
        eq(srv.install_problem(pf, r"C:\DocuHub", *free), "")
        with srv.socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            assert "đang được dùng" in srv.install_problem(pf, r"C:\DocuHub", *x.getsockname())
        t = srv.task_xml(["--data", r"D:\A & B\data"])
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        r = ET.fromstring(t.encode("utf-16"))
        eq([r.find(p, ns).text for p in (".//t:UserId", ".//t:ExecutionTimeLimit", ".//t:Command")], ["S-1-5-18", "PT0S", srv.python_exe()])
        assert r.find(".//t:Arguments", ns).text.endswith(r'--data "D:\A & B\data" --supervise')
        (TMP / "task.xml").write_text(t, encoding="utf-16")
        ps = f"$s=New-Object -ComObject Schedule.Service;$s.Connect();$d=$s.NewTask(0);$d.XmlText=[IO.File]::ReadAllText('{TMP / 'task.xml'}');$d.Settings.ExecutionTimeLimit"
        eq(subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.strip(), "PT0S", "Windows không nhận tác vụ")
        d = TMP / "quyen"
        d.mkdir()
        me = srv.re.search(rb"S-1-[0-9-]+", srv.sys_tool("whoami.exe", "/user", "/fo", "csv", "/nh").stdout)[0].decode()
        srv.must_run("", "icacls.exe", str(d), "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", f"*{me}:(OI)(CI)F", "*S-1-5-11:(OI)(CI)M", "*S-1-5-32-545:RX")
        eq(set(srv.other_sids(str(d))), {me, "S-1-5-11", "S-1-5-32-545"})
        srv.must_run("", "icacls.exe", str(d), "/remove", "*S-1-5-11")
        eq(set(srv.other_sids(str(d))), {me, "S-1-5-32-545"})
        if not srv.is_admin():
            out = subprocess.run([srv.python_exe(), "-B", str(Path(srv.APP_DIR) / "server.py"), "--install", "--data", str(TMP / "data5")], capture_output=True)
            assert out.returncode == 1 and "Administrator" in out.stdout.decode("utf-8") and not (TMP / "data5").exists()


def opener():
    s = srv.start("127.0.0.1", 0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    ad, lan, app = Web("ad"), Web("lan"), Web("app")
    ad.login("admin", first_password())
    configure(ad)
    lan.login("lan", "matkhau-lan")
    srv.all_urls = lambda: ["http://127.0.0.1:9", f"http://127.0.0.1:{srv.PORT}"]
    it, vpn = A / "Phòng IT", A / "Phòng IT" / "vpn.txt"

    def ticket(w, p):
        return w.ok("POST", "/api/open", {"p": p})["t"]

    def key(w, p):
        return app.ok("POST", "/api/open/start", {"t": ticket(w, p)})

    @test
    def _():
        "Vé mở file: đúng quyền, dùng một lần, chỉ chạm được đúng một file"
        (it / "chay.EXE").write_bytes(b"MZ")
        lan.denied(403, "POST", "/api/open", {"p": "KhoA/Kế toán/lương.txt"})
        lan.denied(400, "POST", "/api/open", {"p": "KhoA/Phòng IT/chay.EXE"})
        lan.denied(404, "POST", "/api/open", {"p": "KhoA/Phòng IT"})
        lan.denied(400, "POST", "/api/open", {"p": "KhoA/../ngoai/ngoai.txt"})
        t = ticket(lan, "KhoA/Phòng IT/vpn.txt")
        assert not lan.ok("GET", "/api/open?t=" + t)["claimed"]
        k = app.ok("POST", "/api/open/start", {"t": t})
        eq((k["name"], k["write"]), ("vpn.txt", True))
        app.denied(401, "POST", "/api/open/start", {"t": t})
        assert lan.ok("GET", "/api/open?t=" + t)["claimed"] and not ad.ok("GET", "/api/open?t=" + t)["claimed"]
        h = {"X-Ticket": k["key"]}
        eq(app.ok("GET", f("KhoA/Kế toán/lương.txt"), headers=h), "hướng dẫn vpn".encode())  # tham số p bị bỏ qua
        for m, p in srv.ROUTES:
            if (m, p) not in (("GET", "/api/file"), ("PUT", "/api/file")):
                app.denied(403, m, p, None if m == "GET" else {}, headers=h)
        for q in ("", "?mode=over", "?mode=new", "?mode=skip"):
            app.denied(403, "PUT", "/api/file" + q, b"x", headers=h)
        app.denied(401, "GET", "/api/file", headers={"X-Ticket": "sai"})
        app.denied(401, "GET", "/api/file", headers={"X-Ticket": t})
        v = key(lan, "KhoA/Chung/doc.txt")
        assert not v["write"]
        app.denied(403, "PUT", "/api/file?mode=keep", b"x", headers={"X-Ticket": v["key"]})

    @test
    def _():
        "Khóa mất tác dụng ngay khi thu quyền hoặc khóa tài khoản"
        c = ad.ok("GET", "/api/me")["cfg"]
        c["users"].append({"u": "tam", "name": "", "role": "user", "groups": ["IT"], "off": False, "pw": "matkhau-tam1"})
        ad.ok("PUT", "/api/cfg", c)
        w = Web()
        w.login("tam", "matkhau-tam1")
        h = {"X-Ticket": key(w, "KhoA/Phòng IT/vpn.txt")["key"]}
        c = ad.ok("GET", "/api/me")["cfg"]
        u = next(x for x in c["users"] if x["u"] == "tam")
        u["groups"] = []
        c = ad.ok("PUT", "/api/cfg", c)["cfg"]
        app.denied(403, "PUT", "/api/file?mode=keep", b"x", headers=h)
        next(x for x in c["users"] if x["u"] == "tam")["off"] = True
        ad.ok("PUT", "/api/cfg", c)
        app.denied(401, "GET", "/api/file", headers=h)

    @test
    def _():
        "Máy chủ tự tạo chương trình, có sẵn địa chỉ máy chủ và biểu tượng"
        exe = lan.ok("GET", "/api/open/app")
        assert exe[:2] == b"MZ" and f"http://127.0.0.1:{srv.PORT}".encode("utf-16-le") in exe and "DOCUHUB_HOME".encode("utf-16-le") not in exe
        t = time.time()
        assert lan.ok("GET", "/api/open/app") == exe and time.time() - t < 0.5, "phải dùng lại bản đã tạo"

    @test
    def _():
        "Mở thẳng qua chương trình chạy ngầm: đúng máy, đúng tài khoản; đổi mật khẩu thì phải ghép lại; máy chủ khởi động lại vẫn nhớ"
        def pair(w, key=""):
            t = ticket(w, "KhoA/Chung/doc.txt")
            k = app.ok("POST", "/api/open/start", {"t": t, "device": key})["device"]
            return k, w.ok("GET", "/api/open?t=" + t)["device"]
        k, i = pair(lan)
        assert k not in (TMP / "data" / "devices.json").read_text() and i != k, "không được lưu khóa gốc"
        eq(pair(lan, k), (k, i))
        assert pair(ad, k)[0] != k, "tài khoản khác không được dùng chung khóa"
        body = {"p": "KhoA/Chung/doc.txt", "device": i}
        assert not lan.ok("POST", "/api/open", body)["sent"], "chưa có ai trực"
        got = queue.Queue()
        threading.Thread(target=lambda: got.put(Web().ok("GET", "/api/open/wait", headers={"X-Device": k})), daemon=True).start()
        time.sleep(0.3)
        assert not ad.ok("POST", "/api/open", body)["sent"], "không được mở file trên máy người khác"
        r = lan.ok("POST", "/api/open", body)
        eq((r["sent"], got.get(timeout=3)), (True, {"t": r["t"]}))
        for bad in ("", "sai", i):
            app.denied(401, "GET", "/api/open/wait", headers={"X-Device": bad})
        srv.load_devices()
        assert srv.device_user(i), "khởi động lại phải còn nhớ"
        u = next(x for x in srv.CFG["users"] if x["u"] == "lan")
        keep, u["hash"] = u["hash"], "khac"
        app.denied(401, "GET", "/api/open/wait", headers={"X-Device": k})
        u["hash"] = keep
        srv.WAITERS.clear()

    home = TMP / "maykhach"
    home.mkdir()
    exe = TMP / "thu.exe"
    exe.write_bytes(srv.build_opener("TEST"))
    env = {**os.environ, "DOCUHUB_HOME": str(home)}
    log = lambda: (home / "log.txt").read_text(encoding="utf-8") if (home / "log.txt").exists() else ""

    def run(p, w=lan):
        return subprocess.Popen([str(exe), "docuhub://open/" + ticket(w, p)], env=env)

    def until(fn, what, sec=15):
        end = time.time() + sec
        while True:
            try:
                r = fn()
            except OSError:
                r = None
            if r:
                return r
            assert time.time() < end, f"quá thời gian chờ: {what} | {log()}"
            time.sleep(0.05)
    local = lambda n: next((home / "Files").glob("*/" + n), None)

    @test
    def _():
        "Chương trình thật: mở, lưu là lên máy chủ, người khác sửa thì lưu riêng, đóng thì dọn bản tạm"
        p = run("KhoA/Phòng IT/vpn.txt")
        try:
            mine = until(lambda: "LAUNCH" in log() and local("vpn.txt"), "mở file")
            eq(mine.read_text(encoding="utf-8"), "hướng dẫn vpn")
            assert "ZoneId=3" in open(str(mine) + ":Zone.Identifier").read()
            mine.write_text("lần 1", encoding="utf-8")
            until(lambda: vpn.read_text(encoding="utf-8") == "lần 1", "đẩy lên")
            until(lambda: "Đã lưu lên máy chủ" in log(), "báo đã lưu")
            q = run("KhoA/Phòng IT/vpn.txt")
            eq(q.wait(15), 0, "mở lại file đang mở thì chỉ đưa ứng dụng lên")
            eq(len(list((home / "Files").iterdir())), 1)
            tmp = mine.with_name("~WRD.tmp")  # kiểu lưu của Office: ghi file tạm rồi thay file cũ
            tmp.write_text("lần 2", encoding="utf-8")
            os.replace(tmp, mine)
            until(lambda: vpn.read_text(encoding="utf-8") == "lần 2", "đẩy lên kiểu Office")
            time.sleep(1.2)
            vpn.write_text("của người khác", encoding="utf-8")
            mine.write_text("lần 3", encoding="utf-8")
            two = it / "vpn (2).txt"
            until(lambda: two.read_text(encoding="utf-8") == "lần 3", "lưu riêng")
            until(lambda: "người khác sửa" in log(), "báo lưu riêng")
            mine.write_text("lần 4", encoding="utf-8")
            until(lambda: two.read_text(encoding="utf-8") == "lần 4", "lưu tiếp vào bản riêng")
            eq(vpn.read_text(encoding="utf-8"), "của người khác")
            time.sleep(1.2)
            (home / "quit").write_text("")
            eq(p.wait(15), 0)
            eq(list((home / "Files").iterdir()), [], "bản tạm phải được dọn")
            assert "ERROR" not in log(), log()
        finally:
            p.kill()
            (home / "quit").unlink(missing_ok=True)

    @test
    def _():
        "Chương trình thật chạy ngầm: bấm là mở, không qua trình duyệt; máy chủ mất kết nối rồi có lại vẫn mở được"
        i = until(lambda: next((k for k, d in srv.DEVICES.items() if d["u"] == "lan" and k in srv.WAITERS and srv.WAITERS[k]["t"] > time.time() - 26), None), "chương trình ngầm kết nối")
        n = log().count("LAUNCH")
        t = time.time()
        assert lan.ok("POST", "/api/open", {"p": "KhoA/Chung/doc.txt", "device": i})["sent"]
        until(lambda: log().count("LAUNCH") == n + 1, "mở thẳng")
        assert time.time() - t < 5, "mở quá chậm"
        eq(subprocess.run([str(exe), "/stop"], env=env, timeout=15).returncode, 0)
        subprocess.Popen([str(exe), "/agent"], env=env)  # như khi Windows khởi động lại
        srv.WAITERS.clear()
        until(lambda: i in srv.WAITERS, "tự kết nối lại")
        assert lan.ok("POST", "/api/open", {"p": "KhoA/Chung/doc.txt", "device": i})["sent"]
        until(lambda: log().count("LAUNCH") == n + 2, "mở thẳng sau khi khởi động lại")
        subprocess.run([str(exe), "/stop"], env=env, timeout=15)
        assert "ERROR" not in log(), log()

    @test
    def _():
        "Chương trình thật: chỉ xem thì mở dạng chỉ đọc; hết quyền thì giữ lại bản đang sửa; liên kết lạ bị từ chối"
        eq(run("KhoA/Chung/doc.txt").wait(15), 0)
        assert not os.access(local("doc.txt"), os.W_OK)
        for bad in ("docuhub://open/../../x", "docuhub://evil.example/" + "a" * 43, "docuhub://open/" + "a" * 43 + "?s=http://evil", "C:\\Windows\\notepad.exe"):
            eq(subprocess.run([str(exe), bad], env=env, timeout=15).returncode, 2, bad)
        eq(subprocess.run([str(exe), "docuhub://open/" + "a" * 43], env=env, timeout=15).returncode, 1)
        p = run("KhoA/Phòng IT/vpn.txt")
        try:
            mine = until(lambda: local("vpn.txt"), "mở file")
            until(lambda: "vpn.txt" in log().split("LAUNCH")[-1], "mở xong")
            srv.OPEN_KEYS.clear()  # như khi máy chủ khởi động lại
            mine.write_text("chưa lưu được", encoding="utf-8")
            eq(p.wait(15), 0)
            eq(mine.read_text(encoding="utf-8"), "chưa lưu được")
            assert "vẫn còn tại" in log(), log()
            q = run("KhoA/Phòng IT/vpn.txt")
            try:
                until(lambda: len(list((home / "Files").glob("*/vpn.txt"))) == 2, "mở bản mới cạnh bản chưa lưu")
                subprocess.run([str(exe), "/stop"], env=env, timeout=15)
                eq(mine.read_text(encoding="utf-8"), "chưa lưu được", "không được xóa bản chưa lưu")
            finally:
                q.kill()
                q.wait(5)
        finally:
            p.kill()
            subprocess.run([str(exe), "/stop"], env=env, timeout=15)


def browser():
    fake_machine()
    srv.av_engine, srv.amsi_scan = lambda: "Thử", lambda data, name: b"VIRUS-GIA" in data
    done, got = threading.Event(), []

    class H(srv.Handler):
        def do_GET(self):
            if self.path != "/":
                return super().do_GET()
            html = (Path(srv.APP_DIR) / "index.html").read_text(encoding="utf-8")
            var = "<script>window.__pw=%s;window.__root=%s</script>" % (json.dumps(PW), json.dumps(str(TMP)))
            a, b = html.rsplit("</body>", 1)
            html = a.replace("<head>", "<head>" + HEAD_JS + var, 1) + TEST_JS + "</body>" + b
            self.reply(200, html.encode(),
                       "text/html; charset=utf-8", {"Content-Security-Policy": srv.csp_for(html.encode())})

        def do_POST(self):
            if not self.path.startswith("/__"):
                return super().do_POST()
            d, out = json.loads(self.rfile.read(int(self.headers["Content-Length"]))), ""
            if self.path == "/__result":
                got.extend(d)
                done.set()
            else:
                op, p, t = d
                real = TMP / p
                if op == "write":
                    real.write_text(t, encoding="utf-8")
                elif op == "del":
                    real.unlink()
                elif op == "read":
                    out = real.read_text(encoding="utf-8")
                elif op == "ban":
                    c = json.loads(json.dumps(srv.CFG))
                    c["rules"].append({"path": p, "who": "*", "level": 0})
                    srv.store_cfg(c)
                    srv.broadcast_cfg()
            self.reply(200, out.encode(), "text/plain")

    srv.Handler = H
    s = srv.start("127.0.0.1", 0)
    PW = first_password()
    threading.Thread(target=s.serve_forever, daemon=True).start()
    proc = subprocess.Popen([chrome(), "--headless=new", f"--user-data-dir={TMP / 'profile'}", "--no-first-run", "--disable-extensions",
                             "--disable-background-networking", "--disable-sync", "--window-size=1400,900",
                             "--host-resolver-rules=MAP maychu.test 127.0.0.1 , MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
                             f"http://maychu.test:{srv.PORT}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        fin = done.wait(60)
    finally:
        proc.terminate()
        proc.wait(10)
        try:
            srv.winreg.DeleteKey(srv.winreg.HKEY_CURRENT_USER, srv.RUN_KEY)
        except OSError:
            pass
    for name, err, ms in got:
        RESULTS.append(not err)
        print(f"[{'LỖI' if err else 'ĐẠT'}] {name} ({ms} ms)" + (f"\n      {err}" if err else ""))
    if not fin:
        RESULTS.append(False)
        print("[LỖI] Trình duyệt không trả kết quả sau 60 giây")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in ("api", "browser", "link", "start", "open"):
        sys.exit(__doc__)
    setup()
    try:
        {"api": api, "browser": browser, "link": link, "start": start, "open": opener}[mode]()
    finally:
        for w in srv.WATCH.values():
            w.stop()
        os.rmdir(A / "Chung" / "loi")  # gỡ junction trước, không đụng thư mục nó trỏ tới
        for _ in range(20):
            shutil.rmtree(TMP, ignore_errors=True)
            if not TMP.exists():
                break
            time.sleep(0.25)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} đạt")
    sys.stdout.flush()
    os._exit(0 if RESULTS and all(RESULTS) else 1)
