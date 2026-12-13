"""Disk Scanner - giao diện chọn ổ (hoặc toàn bộ máy) và quyền chạy, rồi quét bằng diskspace.py.

Chạy: pythonw diskscanner.pyw   (hoặc bấm đúp shortcut trên Desktop)
"""
import ctypes, os, queue, sys, threading, traceback
import tkinter as tk
from tkinter import ttk, messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import diskspace as ds  # noqa: E402

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass


def pythonw():
    w = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return w if os.path.exists(w) else sys.executable


class App:
    def __init__(self, win, preselect=None, autostart=False):
        self.win = win
        self.admin = ds.is_admin()
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.report = None

        win.title("Disk Scanner" + (" — Quản trị viên" if self.admin else ""))
        win.minsize(640, 560)
        style = ttk.Style(win)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))
        style.configure("Mut.TLabel", foreground="#6b7280")
        style.configure("Full.Horizontal.TProgressbar", troughcolor="#e6e8ec", background="#d92d20")
        style.configure("Ok.Horizontal.TProgressbar", troughcolor="#e6e8ec", background="#2563eb")

        pad = dict(padx=16)
        ttk.Label(win, text="Disk Scanner", style="Title.TLabel").pack(anchor="w", pady=(14, 0), **pad)
        ttk.Label(win, text="Tìm thứ đang chiếm chỗ trên ổ đĩa. Chỉ đọc, không xoá gì.",
                  style="Mut.TLabel").pack(anchor="w", **pad)

        # --- chọn ổ
        box = ttk.LabelFrame(win, text=" Chọn ổ cần quét ")
        box.pack(fill="x", pady=(12, 0), **pad)
        self.all_var = tk.BooleanVar()
        ttk.Checkbutton(box, text="Toàn bộ máy", variable=self.all_var, command=self.toggle_all).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=10, pady=(6, 4))
        self.drives = ds.list_drives()
        self.vars = []
        pre = {p.upper() for p in (preselect or [])}
        for i, d in enumerate(self.drives, start=1):
            v = tk.BooleanVar(value=(d["letter"] in pre) if pre else d["letter"] == "C")
            v.trace_add("write", lambda *_: self.sync_all())
            self.vars.append(v)
            name = f"{d['letter']}:  {d['label'] or ('Ổ USB' if d['removable'] else 'Ổ đĩa')}"
            ttk.Checkbutton(box, text=name, variable=v, width=22).grid(row=i, column=0, sticky="w", padx=(28, 6), pady=2)
            pct = 100 * d["used"] / d["total"] if d["total"] else 0
            cv = tk.Canvas(box, width=170, height=12, highlightthickness=0, bg="#e6e8ec")
            cv.create_rectangle(0, 0, int(170 * pct / 100), 12, width=0, fill="#d92d20" if pct > 90 else "#2563eb")
            cv.grid(row=i, column=1, padx=6)
            ttk.Label(box, text=f"dùng {ds.human(d['used'])} / {ds.human(d['total'])}  ·  trống {ds.human(d['free'])}",
                      style="Mut.TLabel").grid(row=i, column=2, sticky="w", padx=(6, 10))
        ttk.Frame(box, height=6).grid(row=len(self.drives) + 1, column=0)
        self.sync_all()

        # --- quyền chạy
        perm = ttk.LabelFrame(win, text=" Quyền chạy ")
        perm.pack(fill="x", pady=(10, 0), **pad)
        self.mode = tk.StringVar(value="admin" if self.admin else "user")
        self.rb_user = ttk.Radiobutton(perm, text="Người dùng — chạy ngay, không cần xác nhận",
                                       variable=self.mode, value="user")
        self.rb_user.pack(anchor="w", padx=10, pady=(6, 2))
        ttk.Radiobutton(perm, text="Quản trị viên — đo đủ thư mục hệ thống và điểm khôi phục (Windows sẽ hỏi xác nhận)",
                        variable=self.mode, value="admin").pack(anchor="w", padx=10, pady=(2, 6))
        if self.admin:
            self.rb_user.state(["disabled"])
            ttk.Label(perm, text="Đang chạy với quyền Quản trị viên.", style="Mut.TLabel").pack(anchor="w", padx=10, pady=(0, 6))

        # --- nút
        btns = ttk.Frame(win)
        btns.pack(fill="x", pady=(12, 0), **pad)
        self.b_start = ttk.Button(btns, text="Bắt đầu quét", command=self.start)
        self.b_start.pack(side="left")
        self.b_stop = ttk.Button(btns, text="Dừng", command=self.stop, state="disabled")
        self.b_stop.pack(side="left", padx=6)
        self.b_open = ttk.Button(btns, text="Mở báo cáo", command=self.open_report, state="disabled")
        self.b_open.pack(side="left")
        ttk.Button(btns, text="Thư mục báo cáo", command=self.open_folder).pack(side="right")

        # --- tiến độ
        self.status = tk.StringVar(value="Chọn ổ rồi bấm Bắt đầu quét.")
        ttk.Label(win, textvariable=self.status).pack(anchor="w", pady=(12, 2), **pad)
        self.bar = ttk.Progressbar(win, maximum=1000, style="Ok.Horizontal.TProgressbar")
        self.bar.pack(fill="x", **pad)

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, pady=(10, 14), **pad)
        self.log = tk.Text(frame, height=10, wrap="word", font=("Consolas", 9), relief="solid", borderwidth=1)
        sb = ttk.Scrollbar(frame, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

        win.protocol("WM_DELETE_WINDOW", self.close)
        win.after(150, self.poll)
        if autostart:
            win.after(400, self.start)

    # ---------- chọn ổ
    def toggle_all(self):
        for v in self.vars:
            v.set(self.all_var.get())

    def sync_all(self):
        self.all_var.set(bool(self.vars) and all(v.get() for v in self.vars))

    def selected(self):
        return [d for d, v in zip(self.drives, self.vars) if v.get()]

    # ---------- chạy
    def write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self):
        sel = self.selected()
        if not sel:
            messagebox.showinfo("Disk Scanner", "Chọn ít nhất một ổ để quét.")
            return
        if self.mode.get() == "admin" and not self.admin:
            letters = ",".join(d["letter"] for d in sel)
            args = f'"{os.path.abspath(__file__)}" --drives {letters} --autostart'
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", pythonw(), args, HERE, 1)
            if rc <= 32:
                messagebox.showwarning("Disk Scanner", "Không lấy được quyền Quản trị viên (có thể anh đã bấm No).\n"
                                                       "Có thể quét với quyền Người dùng.")
                return
            self.win.destroy()          # cửa sổ quyền admin sẽ tự quét tiếp
            return

        self.cancel.clear()
        self.report = None
        self.b_start.state(["disabled"]); self.b_stop.state(["!disabled"]); self.b_open.state(["disabled"])
        self.log.configure(state="normal"); self.log.delete("1.0", "end"); self.log.configure(state="disabled")
        self.bar["value"] = 0
        self.worker = threading.Thread(target=self.run, args=(sel,), daemon=True)
        self.worker.start()

    def run(self, sel):
        q = self.q
        try:
            total_used = sum(d["used"] for d in sel) or 1
            done_used = 0
            ctxs = []
            for n, d in enumerate(sel, 1):
                q.put(("drive", n, len(sel), d))

                def prog(c, nd, b, d=d, base=done_used):
                    q.put(("prog", n, len(sel), d, c, (base + min(b, d["used"])) / total_used))

                ctx = ds.analyze(d["root"], admin=self.admin, progress=prog, cancel=self.cancel)
                ctxs.append(ctx)
                done_used += d["used"]
                q.put(("drive_done", ctx))
            q.put(("writing",))
            path = ds.report_path(os.path.join(HERE, "reports"), ctxs)
            ds.write_report(ctxs, path)
            q.put(("done", path))
        except ds.Cancelled:
            q.put(("cancelled",))
        except Exception:
            q.put(("error", traceback.format_exc()))

    def poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                kind = m[0]
                if kind == "drive":
                    _, n, tot, d = m
                    self.write(f"Quét {d['root']} ({n}/{tot}) — đã dùng {ds.human(d['used'])}...")
                elif kind == "prog":
                    _, n, tot, d, c, frac = m
                    self.bar["value"] = min(frac, 0.99) * 1000
                    self.status.set(f"Đang quét {d['root']} ({n}/{tot})  ·  {c:,} file  ·  {frac * 100:.0f}%")
                elif kind == "drive_done":
                    ctx = m[1]
                    self.write(f"  xong: {ctx['r']['files'][0]:,} file trong {ctx['secs']:.0f} giây. Nguyên nhân chính:")
                    for f in ctx["findings"][:6]:
                        self.write(f"    {ds.human(f['size']):>9}  {ds.plain(f['label'])}  ->  {f['path']}")
                    if not ctx["findings"]:
                        self.write("    (không có chỗ nào đặc biệt phình to)")
                elif kind == "writing":
                    self.status.set("Đang ghi báo cáo...")
                elif kind == "done":
                    self.report = m[1]
                    self.bar["value"] = 1000
                    self.status.set("Xong. Báo cáo đã mở trên trình duyệt.")
                    self.write(f"\nBáo cáo: {self.report}")
                    self.finish()
                    ds.open_file(self.report)
                elif kind == "cancelled":
                    self.status.set("Đã dừng.")
                    self.write("Đã dừng quét.")
                    self.finish()
                elif kind == "error":
                    self.status.set("Có lỗi, xem chi tiết bên dưới.")
                    self.write(m[1])
                    self.finish()
        except queue.Empty:
            pass
        self.win.after(150, self.poll)

    def finish(self):
        self.b_start.state(["!disabled"]); self.b_stop.state(["disabled"])
        if self.report:
            self.b_open.state(["!disabled"])

    def stop(self):
        self.cancel.set()
        self.status.set("Đang dừng...")

    def open_report(self):
        if self.report:
            ds.open_file(self.report)

    def open_folder(self):
        p = os.path.join(HERE, "reports")
        os.makedirs(p, exist_ok=True)
        os.startfile(p)

    def close(self):
        self.cancel.set()
        self.win.destroy()


def main():
    pre, auto = None, False
    argv = sys.argv[1:]
    if "--drives" in argv:
        i = argv.index("--drives")
        if i + 1 < len(argv):
            pre = [x.strip()[:1] for x in argv[i + 1].split(",") if x.strip()]
    auto = "--autostart" in argv
    win = tk.Tk()
    try:
        win.iconbitmap(default=os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cleanmgr.exe"))
    except Exception:
        pass
    App(win, pre, auto)
    win.mainloop()


if __name__ == "__main__":
    main()
