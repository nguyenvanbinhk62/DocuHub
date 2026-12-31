// DocuHub Mở File: mở file trên máy chủ bằng ứng dụng của máy người dùng, và đẩy lên lại mỗi khi lưu.
// Máy chủ tự biên dịch file này (server.py, build_opener) kèm lớp Conf chứa mã kho và địa chỉ máy chủ.
// Trình duyệt chỉ gửi sang một vé dùng một lần. Địa chỉ máy chủ nằm sẵn trong chương trình, nên trang web lạ
// không thể bắt chương trình này tải file từ nơi khác.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

static class Program
{
    public const string Name = "DocuHub Mở File";

    [STAThread]
    static int Main(string[] a)
    {
        ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072;
        ServicePointManager.Expect100Continue = false;
        Application.EnableVisualStyles();
        try
        {
            if (a.Length == 0) return Setup.Install();
            if (a[0] == "/uninstall") return Setup.Uninstall();
            if (a[0] == "/agent") return Agent.Run();
            if (a[0] == "/stop") { Agent.Stop(); return 0; }
            var m = Regex.Match(a[0], @"\Adocuhub://open/([A-Za-z0-9_-]{20,100})/?\z");
            if (a.Length != 1 || !m.Success) { Ui.Error("Liên kết mở file không hợp lệ."); return 2; }
            return new Session().Run(m.Groups[1].Value);
        }
        catch (Exception e) { Ui.Error(e.Message); return 1; }
    }
}

static class Ui
{
#if TEST
    static void Log(string s) { lock (typeof(Ui)) File.AppendAllText(Path.Combine(Session.Home, "log.txt"), s + "\n"); }
    public static void Error(string s) { Log("ERROR " + s); }
    public static bool Ask(string s) { Log("ASK " + s); return true; }
    public static void Info(string s) { Log("INFO " + s); }
#else
    public static void Error(string s) { MessageBox.Show(s, Program.Name, MessageBoxButtons.OK, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button1, MessageBoxOptions.DefaultDesktopOnly); }
    public static bool Ask(string s) { return MessageBox.Show(s, Program.Name, MessageBoxButtons.OKCancel, MessageBoxIcon.Question) == DialogResult.OK; }
    public static void Info(string s) { MessageBox.Show(s, Program.Name, MessageBoxButtons.OK, MessageBoxIcon.Information); }
#endif
}

static class Setup
{
    const string Proto = @"Software\Classes\docuhub", Auto = @"Software\Microsoft\Windows\CurrentVersion\Run", Gone = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\DocuHubMoFile";

    public static int Install()
    {
        if (!Ui.Ask("Cài chương trình để mở file DocuHub bằng ứng dụng trên máy này (Word, Excel, PDF...)?\n\nChỉ nhận file từ máy chủ:\n" + string.Join("\n", Conf.Urls)
            + "\n\nChỉ cài cho tài khoản Windows của bạn, không cần quyền Administrator.")) return 0;
        string exe = Path.Combine(Session.Home, "DocuHub-Mo-File.exe"), me = Application.ExecutablePath;
        Directory.CreateDirectory(Session.Home);
        if (!string.Equals(exe, me, StringComparison.OrdinalIgnoreCase))
        {
            Agent.Stop();
            try { File.WriteAllBytes(exe, File.ReadAllBytes(me)); }
            catch (IOException) { Ui.Error("Đang có file mở bằng DocuHub. Đóng các file đó, chọn Kết thúc ở biểu tượng DocuHub cạnh đồng hồ, rồi cài lại."); return 1; }
        }
        using (var k = Registry.CurrentUser.CreateSubKey(Proto))
        {
            k.SetValue("", "URL:DocuHub");
            k.SetValue("URL Protocol", "");
            using (var i = k.CreateSubKey("DefaultIcon")) i.SetValue("", "\"" + exe + "\",0");
            using (var c = k.CreateSubKey(@"shell\open\command")) c.SetValue("", "\"" + exe + "\" \"%1\"");
        }
        using (var k = Registry.CurrentUser.CreateSubKey(Auto)) k.SetValue("DocuHubMoFile", "\"" + exe + "\" /agent");
        using (var k = Registry.CurrentUser.CreateSubKey(Gone))
        {
            k.SetValue("DisplayName", Program.Name);
            k.SetValue("DisplayIcon", exe);
            k.SetValue("Publisher", "DocuHub");
            k.SetValue("UninstallString", "\"" + exe + "\" /uninstall");
            k.SetValue("NoModify", 1);
            k.SetValue("NoRepair", 1);
        }
        Ui.Info("Đã cài xong. Quay lại trình duyệt và bấm \"Đã cài, mở file\".\n\nRiêng lần đầu, trình duyệt sẽ hỏi có cho mở " + Program.Name + " không: hãy chọn cho phép. Từ lần sau file mở thẳng, không hỏi nữa.");
        return 0;
    }

    public static int Uninstall()
    {
        if (!Ui.Ask("Gỡ " + Program.Name + " khỏi máy này?")) return 0;
        Agent.Stop();
        try { File.Delete(Agent.KeyFile); } catch (IOException) { }
        using (var k = Registry.CurrentUser.CreateSubKey(Auto)) k.DeleteValue("DocuHubMoFile", false);
        Registry.CurrentUser.DeleteSubKeyTree(Proto, false);
        Registry.CurrentUser.DeleteSubKeyTree(Gone, false);
        Ui.Info("Đã gỡ. File chưa kịp lưu lên máy chủ (nếu có) vẫn nằm trong:\n" + Session.Files);
        return 0;
    }
}

/// Chạy ngầm, chờ máy chủ báo có file cần mở. Nhờ vậy trình duyệt không phải hỏi mỗi lần.
static class Agent
{
    public static readonly string KeyFile = Path.Combine(Session.Home, "device.bin");
    static readonly string Id = @"Local\DocuHubMoFile-" + Session.Hash(Encoding.UTF8.GetBytes(Session.Home.ToLowerInvariant())).Substring(0, 16);

    public static string Key()
    {
        try { return Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(KeyFile), null, DataProtectionScope.CurrentUser)); }
        catch (Exception) { return ""; }
    }

    public static void Save(string key)
    {
        if (key != Key()) File.WriteAllBytes(KeyFile, ProtectedData.Protect(Encoding.UTF8.GetBytes(key), null, DataProtectionScope.CurrentUser));
    }

    public static void Start()
    {
        Mutex m;
        if (Mutex.TryOpenExisting(Id, out m)) { m.Dispose(); return; }
        try { Process.Start(new ProcessStartInfo(Application.ExecutablePath, "/agent") { UseShellExecute = false, WorkingDirectory = Session.Home }); } catch (Exception) { }
    }

    public static void Stop()
    {
        EventWaitHandle q;
        if (!EventWaitHandle.TryOpenExisting(Id + "-quit", out q)) return;
        using (q) q.Set();
        for (int i = 0; i < 50; i++)
        {
            Mutex m;
            if (!Mutex.TryOpenExisting(Id, out m)) return;
            m.Dispose();
            Thread.Sleep(100);
        }
    }

    public static int Run()
    {
        bool first;
        using (var one = new Mutex(true, Id, out first))
        {
            if (!first) return 0;
            using (var quit = new EventWaitHandle(false, EventResetMode.ManualReset, Id + "-quit"))
            {
                new Thread(Loop) { IsBackground = true }.Start();
                quit.WaitOne();
            }
        }
        return 0;
    }

    static void Loop()
    {
        string server = null;
        while (true)
        {
            int rest = 0;
            try
            {
                var key = Key();
                if (key == "") { Thread.Sleep(3000); continue; }
                if (server == null) server = Session.FindServer();
                var q = Session.Make("GET", server + "/api/open/wait", null, 60000);
                q.Headers["X-Device"] = key;
                object t;
                using (var h = Session.Send(q))
                    if (Session.Json(h).TryGetValue("t", out t) && Regex.IsMatch(t as string ?? "", @"\A[A-Za-z0-9_-]{20,100}\z"))
                        Process.Start(new ProcessStartInfo(Application.ExecutablePath, "docuhub://open/" + t) { UseShellExecute = false, WorkingDirectory = Session.Home });
            }
            catch (ApiError e)
            {
                // khóa không còn dùng được (đổi mật khẩu, tài khoản bị khóa): bỏ đi, lần mở sau sẽ được cấp lại
                if (e.Code == 401) { try { File.Delete(KeyFile); } catch (IOException) { } }
                rest = 5000;
            }
            catch (Exception) { server = null; rest = 5000; }
            Thread.Sleep(rest);
        }
    }
}

class ApiError : Exception
{
    public int Code; public string Tag;
    public ApiError(int code, string msg, string tag) : base(msg) { Code = code; Tag = tag; }
}

class Session
{
    // Không mở những loại file có thể tự chạy lệnh. Máy chủ cũng chặn cùng danh sách này.
    static readonly HashSet<string> Risky = new HashSet<string>(Conf.Risky, StringComparer.OrdinalIgnoreCase);
    public static readonly string Home =
#if TEST
        Environment.GetEnvironmentVariable("DOCUHUB_HOME");
#else
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "DocuHub");
#endif
    public static readonly string Files = Path.Combine(Home, "Files");

    string server, key, name, dir, meta, file, synced = "", mtime = "", lastSig;
    bool write, dirty, told;
    volatile bool quit;
    FileStream live;
    Process app;
    NotifyIcon tray;
    Control ui;

    // ---------- gọi máy chủ ----------
    public static HttpWebRequest Make(string method, string url, string ticket, int timeout)
    {
        var r = (HttpWebRequest)WebRequest.Create(url);
        r.Method = method; r.Proxy = null; r.AllowAutoRedirect = false; r.Timeout = timeout; r.ReadWriteTimeout = 120000; r.KeepAlive = false;
        r.Headers["X-App"] = "1";
        if (ticket != null) r.Headers["X-Ticket"] = ticket;
        return r;
    }

    public static HttpWebResponse Send(HttpWebRequest r)
    {
        try { return (HttpWebResponse)r.GetResponse(); }
        catch (WebException e)
        {
            var h = e.Response as HttpWebResponse;
            if (h == null) throw;
            using (h)
            {
                string msg = "Máy chủ báo lỗi " + (int)h.StatusCode + ".", tag = null;
                try { var j = Json(h); msg = j["error"] as string ?? msg; tag = j["code"] as string; } catch (Exception) { }
                throw new ApiError((int)h.StatusCode, msg, tag);
            }
        }
    }

    public static Dictionary<string, object> Json(HttpWebResponse h)
    {
        using (var s = new StreamReader(h.GetResponseStream(), Encoding.UTF8))
            return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(s.ReadToEnd());
    }

    public static string FindServer()
    {
        foreach (var u in Conf.Urls)
            try { using (var h = Send(Make("GET", u + "/api/ping", null, 4000))) if ((Json(h)["id"] as string) == Conf.Id) return u; }
            catch (Exception) { }
        throw new Exception("Không kết nối được máy chủ DocuHub. Kiểm tra mạng rồi thử lại. Nếu máy chủ vừa đổi địa chỉ, hãy tải và cài lại " + Program.Name + " từ trang web.");
    }

    // ---------- mở file ----------
    public int Run(string ticket)
    {
        server = FindServer();
        var q = Make("POST", server + "/api/open/start", null, 15000);
        var body = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(new Dictionary<string, string> { { "t", ticket }, { "device", Agent.Key() } }));
        q.ContentType = "application/json"; q.ContentLength = body.Length;
        using (var s = q.GetRequestStream()) s.Write(body, 0, body.Length);
        string path;
        using (var h = Send(q)) { var j = Json(h); key = (string)j["key"]; name = (string)j["name"]; path = (string)j["path"]; write = (bool)j["write"]; Directory.CreateDirectory(Home); Agent.Save((string)j["device"]); }
        Agent.Start();
        if (name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || name.Trim('.', ' ') == "" || Risky.Contains(Path.GetExtension(name).TrimStart('.')))
            throw new Exception("Không mở loại file này bằng ứng dụng vì lý do an toàn. Hãy dùng Tải xuống.");

        CleanOld();
        dir = Path.Combine(Files, Hash(Encoding.UTF8.GetBytes(path.ToLowerInvariant())).Substring(0, 16));
        for (int i = 2; ; i++)
        {
            meta = Path.Combine(dir, ".docuhub"); file = Path.Combine(dir, name);
            if (InUse(meta)) { if (File.Exists(file)) { Launch(); return 0; } }  // file này đang mở rồi: đưa ứng dụng lên trước
            else if (!Directory.Exists(dir) || Remove(dir, meta)) break;
            dir = dir.Split('~')[0] + "~" + i;  // bản cũ chưa kịp lưu lên máy chủ thì để nguyên
        }
        Directory.CreateDirectory(meta);
        File.SetAttributes(meta, FileAttributes.Directory | FileAttributes.Hidden);
        live = new FileStream(Path.Combine(meta, "live"), FileMode.Create, FileAccess.ReadWrite, FileShare.None);
        using (var h = Send(Make("GET", server + "/api/file", key, 60000)))
        {
            mtime = h.Headers["X-Mtime"];
            using (var i = h.GetResponseStream()) using (var o = File.Create(file)) i.CopyTo(o);
            if (h.ContentLength >= 0 && new FileInfo(file).Length != h.ContentLength) throw new Exception("Tải file bị đứt giữa chừng. Hãy mở lại.");
        }
        MarkWeb(file);
        Synced(HashFile(file));
        lastSig = Sig();
        if (!write) File.SetAttributes(file, FileAttributes.ReadOnly);
        Launch();
        if (!write) { live.Dispose(); return 0; }  // chỉ xem: bản tạm được dọn ở lần mở sau
        Tray();
        var t = new Thread(Watch) { IsBackground = true };
        t.Start();
#if TEST
        t.Join();
#else
        Application.Run();
        tray.Visible = false;
#endif
        return 0;
    }

    void Launch()
    {
#if TEST
        Ui.Info("LAUNCH " + file);
#else
        // chương trình chạy ngầm không được đưa cửa sổ ra trước, nên báo cho Windows đây là thao tác của người dùng
        SendInput(1, new INPUT[1], Marshal.SizeOf(typeof(INPUT)));
        AllowSetForegroundWindow(-1);
        try { app = Process.Start(new ProcessStartInfo(file) { UseShellExecute = true, WorkingDirectory = dir }); }
        catch (System.ComponentModel.Win32Exception e)
        {
            if (e.NativeErrorCode == 1223) return;
            Process.Start("rundll32.exe", "shell32.dll,OpenAs_RunDLL " + file);  // chưa có ứng dụng mặc định: hỏi người dùng
        }
#endif
    }

    void Tray()
    {
#if !TEST
        ui = new Control(); ui.CreateControl(); var h = ui.Handle;
        var m = new ContextMenuStrip();
        m.Items.Add("Mở lại file", null, delegate { Launch(); });
        m.Items.Add("Kết thúc", null, delegate { quit = true; });
        var tip = "DocuHub: " + name;
        tray = new NotifyIcon { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath), Text = tip.Length > 60 ? tip.Substring(0, 60) + "…" : tip, ContextMenuStrip = m, Visible = true };
        tray.DoubleClick += delegate { Launch(); };
        Balloon("Mỗi lần bạn lưu (Ctrl+S), file sẽ tự lên máy chủ.", ToolTipIcon.Info);
#endif
    }

    void Balloon(string s, ToolTipIcon i)
    {
#if TEST
        Ui.Info("BALLOON " + s);
#else
        ui.BeginInvoke((Action)delegate { tray.ShowBalloonTip(4000, name, s, i); });
#endif
    }

    // ---------- theo dõi và đẩy lên ----------
    void Watch()
    {
        int stable = 0, missing = 0, busy = 0, free = 0, tick = 0, gone = 0;
        var retry = DateTime.MinValue;
        try
        {
            while (true)
            {
                Thread.Sleep(1000);
                tick++;
#if TEST
                if (File.Exists(Path.Combine(Home, "quit"))) quit = true;
#endif
                var sig = Sig();
                if (sig == null) { if (++missing > 60 || quit) break; continue; }
                missing = 0;
                if (sig != lastSig) { lastSig = sig; dirty = true; stable = 0; free = 0; }
                else stable++;
                if (dirty && (stable >= 1 || quit) && DateTime.UtcNow >= retry)
                {
                    if (!Push()) retry = DateTime.UtcNow.AddSeconds(told ? 10 : 1);
                }
                if (quit)
                {
                    if (!dirty || Ui.Ask("\"" + name + "\" chưa lưu được lên máy chủ. Vẫn kết thúc?\n\nBản của bạn được giữ tại:\n" + file)) break;
                    quit = false;
                }
                if (dirty || tick % 3 != 0) continue;
                // ứng dụng đã đóng file thì tự kết thúc
                if (Locked()) { busy++; free = 0; } else free++;
                bool ended = Ended();
                if (ended) gone++; else gone = 0;
                if (busy >= 2 && free >= 5 && (app == null || ended) || busy == 0 && ended && gone >= 5 && tick > 30) break;
            }
        }
        catch (ApiError e) { Ui.Error("Không lưu được \"" + name + "\" lên máy chủ: " + e.Message + "\n\nBản của bạn vẫn còn tại:\n" + file); }
        catch (Exception e) { Ui.Error("DocuHub ngừng theo dõi \"" + name + "\": " + e.Message + "\n\nBản của bạn vẫn còn tại:\n" + file); }
        live.Dispose();
        try { Remove(dir, meta); } catch (Exception) { }
#if !TEST
        ui.BeginInvoke((Action)Application.ExitThread);
#endif
    }

    /// true: đã lên máy chủ hoặc nội dung không đổi. false: thử lại sau. ApiError: không thể lưu nữa.
    bool Push()
    {
        string snap = Path.Combine(meta, "snap"), hash;
        try
        {
            using (var i = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var o = File.Create(snap)) i.CopyTo(o);
            hash = HashFile(snap);
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        if (hash == synced) { dirty = false; return true; }
        try
        {
            Dictionary<string, object> r;
            string note = "Đã lưu lên máy chủ.";
            try { r = Put(snap, "mode=over&ifm=" + mtime); }
            catch (ApiError e)
            {
                if (e.Tag != "changed") throw;
                r = Put(snap, "mode=keep");
                note = "File trên máy chủ vừa bị người khác sửa hoặc xóa. Bản của bạn được lưu riêng thành \"" + ((string)r["path"]).Split('/').Last() + "\".";
            }
            mtime = Convert.ToString(r["mtime"]);
            Synced(hash);
            dirty = Sig() != lastSig;
            told = false;
            Balloon(note, note.StartsWith("Đã") ? ToolTipIcon.Info : ToolTipIcon.Warning);
            return true;
        }
        catch (ApiError e) { if (e.Code != 423 && e.Code < 500) throw; Later(e.Message); }
        catch (WebException) { Later("Mất kết nối máy chủ."); }
        catch (IOException) { Later("Mất kết nối máy chủ."); }
        return false;
    }

    void Later(string why)
    {
        if (!told) Balloon(why + " Bản của bạn vẫn còn trên máy này, DocuHub sẽ tự thử lại.", ToolTipIcon.Warning);
        told = true;
    }

    Dictionary<string, object> Put(string snap, string query)
    {
        var q = Make("PUT", server + "/api/file?" + query, key, 1800000);
        using (var i = File.OpenRead(snap))
        {
            q.AllowWriteStreamBuffering = false; q.ContentLength = i.Length;
            using (var o = q.GetRequestStream()) i.CopyTo(o);
        }
        using (var h = Send(q)) return Json(h);
    }

    // ---------- file trên máy ----------
    string Sig()
    {
        var f = new FileInfo(file);
        return f.Exists ? f.LastWriteTimeUtc.Ticks + "/" + f.Length : null;
    }

    bool Locked()
    {
        if (File.Exists(Path.Combine(dir, "~$" + name)) || name.Length > 2 && File.Exists(Path.Combine(dir, "~$" + name.Substring(2)))) return true;
        try { using (new FileStream(file, FileMode.Open, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete)) return false; }
        catch (FileNotFoundException) { return false; }
        catch (IOException) { return true; }
        catch (UnauthorizedAccessException) { return false; }
    }

    bool Ended()
    {
        try { return app != null && app.HasExited; } catch (Exception) { return false; }
    }

    void Synced(string hash) { synced = hash; File.WriteAllText(Path.Combine(meta, "synced"), hash + "\n" + name); }

    static bool InUse(string meta)
    {
        var p = Path.Combine(meta, "live");
        if (!File.Exists(p)) return false;
        try { using (new FileStream(p, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) return false; } catch (IOException) { return true; }
    }

    /// Chỉ xóa bản tạm khi nội dung đã có trên máy chủ. Bản chưa lưu được thì không bao giờ tự xóa.
    static bool Remove(string dir, string meta)
    {
        try
        {
            var s = File.ReadAllLines(Path.Combine(meta, "synced"));
            var f = Path.Combine(dir, s[1]);
            if (File.Exists(f))
            {
                if (HashFile(f) != s[0]) return false;
                File.SetAttributes(f, FileAttributes.Normal);
                File.Delete(f);
            }
            if (Directory.GetFiles(dir).Length > 0) return false;
            Directory.Delete(meta, true);
            Directory.Delete(dir);
            return true;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    static void CleanOld()
    {
        if (!Directory.Exists(Files)) return;
        foreach (var d in Directory.GetDirectories(Files))
        {
            var m = Path.Combine(d, ".docuhub");
            if (Directory.Exists(m) && Directory.GetLastWriteTimeUtc(m) < DateTime.UtcNow.AddDays(-1) && !InUse(m)) Remove(d, m);
        }
    }

    public static string Hash(byte[] b) { using (var h = SHA256.Create()) return BitConverter.ToString(h.ComputeHash(b)).Replace("-", ""); }

    static string HashFile(string p)
    {
        using (var h = SHA256.Create()) using (var f = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            return BitConverter.ToString(h.ComputeHash(f)).Replace("-", "");
    }

    [StructLayout(LayoutKind.Sequential)]
    struct INPUT { public int type; public int dx, dy; public uint data, flags, time; public IntPtr extra; }  // toàn số 0: chuột không di chuyển
    [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] i, int size);
    [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateFileW(string n, uint access, uint share, IntPtr sec, uint mode, uint flags, IntPtr t);

    /// Đánh dấu file lấy từ mạng, giống như trình duyệt tải về, để Office vẫn bật Chế độ xem bảo vệ và chặn macro.
    static void MarkWeb(string p)
    {
        using (var h = CreateFileW(p + ":Zone.Identifier", 0x40000000, 0, IntPtr.Zero, 2, 0, IntPtr.Zero))
        {
            if (h.IsInvalid) return;
            var b = Encoding.ASCII.GetBytes("[ZoneTransfer]\r\nZoneId=3\r\n");
            using (var s = new FileStream(h, FileAccess.Write)) s.Write(b, 0, b.Length);
        }
    }
}
