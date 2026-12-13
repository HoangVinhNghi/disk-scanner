#!/usr/bin/env python3
"""DiskSpace - lõi quét của Disk Scanner: tìm thứ đang chiếm chỗ trên ổ đĩa, xuất báo cáo HTML.

Chỉ đọc, không xoá gì. Giao diện: diskscanner.pyw. Dòng lệnh:
    python diskspace.py              # ổ C
    python diskspace.py C E          # nhiều ổ, một báo cáo
    python diskspace.py all          # toàn bộ máy
    python diskspace.py D:\\Data      # một thư mục
"""
import argparse, ctypes, datetime, html, json, os, re, shutil, stat, subprocess, sys, time, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
A_REPARSE = 0x400
A_OFFLINE = 0x1000
A_RECALL_ON_OPEN = 0x40000
A_RECALL_ON_DATA = 0x400000
TAG_MOUNT_POINT = 0xA0000003   # junction / ổ gắn vào thư mục
TAG_SYMLINK = 0xA000000C
GB = 1024 ** 3
MB = 1024 ** 2


class Cancelled(Exception):
    pass


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def human(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024


def list_drives():
    """Ổ cứng trong máy và ổ USB (bỏ ổ mạng, ổ CD)."""
    k32 = ctypes.windll.kernel32
    mask = k32.GetLogicalDrives()
    out = []
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = chr(65 + i) + ":\\"
        kind = k32.GetDriveTypeW(root)
        if kind not in (2, 3):          # 2 = tháo rời, 3 = cố định
            continue
        try:
            du = shutil.disk_usage(root)
        except OSError:
            continue
        buf = ctypes.create_unicode_buffer(261)
        k32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
        out.append(dict(root=root, letter=root[0], label=buf.value, removable=kind == 2,
                        total=du.total, used=du.used, free=du.free))
    return out


def resolve_target(t):
    t = t.strip().strip('"')
    if re.fullmatch(r"[A-Za-z]:?[\\/]?", t):
        return t[0].upper() + ":\\"
    return os.path.abspath(t)


# ---------------------------------------------------------------- quét

def scan(root, min_bytes, recent_days, progress=None, cancel=None):
    """Duyệt cây thư mục. Thư mục cha luôn có chỉ số nhỏ hơn thư mục con.
    progress(số_file, số_thư_mục, số_byte) được gọi khoảng 4 lần mỗi giây."""
    paths, parent, own, nfiles, recent = [root], [-1], [0], [0], [0]
    big, ext, denied = [], {}, []
    cutoff = time.time() - recent_days * 86400
    stack, count, nbytes, last = [0], 0, 0, 0.0
    while stack:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        i = stack.pop()
        try:
            it = os.scandir(paths[i])
        except OSError:
            denied.append(paths[i])
            continue
        o = n = r = 0
        with it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                attrs = getattr(st, "st_file_attributes", 0)
                if stat.S_ISDIR(st.st_mode):
                    if attrs & A_REPARSE:
                        tag = getattr(st, "st_reparse_tag", 0)
                        if tag in (0, TAG_MOUNT_POINT, TAG_SYMLINK):
                            continue        # junction/symlink: đã đếm ở chỗ thật
                    paths.append(e.path); parent.append(i); own.append(0); nfiles.append(0); recent.append(0)
                    stack.append(len(paths) - 1)
                    continue
                if e.is_symlink():
                    continue
                sz = st.st_size
                if attrs & (A_OFFLINE | A_RECALL_ON_OPEN | A_RECALL_ON_DATA):
                    sz = 0                  # file chỉ có trên mây (OneDrive...), không chiếm ổ
                o += sz; n += 1
                if st.st_mtime >= cutoff:
                    r += sz
                x = os.path.splitext(e.name)[1].lower() or "(không đuôi)"
                a = ext.get(x)
                if a is None:
                    ext[x] = [sz, 1]
                else:
                    a[0] += sz; a[1] += 1
                if sz >= min_bytes:
                    big.append((sz, e.path, st.st_mtime))
        own[i], nfiles[i], recent[i] = o, n, r
        count += n; nbytes += o
        if progress and time.time() - last > 0.25:
            progress(count, len(paths), nbytes)
            last = time.time()
    if progress:
        progress(count, len(paths), nbytes)

    # cộng dồn từ con lên cha
    total, files, rec = own[:], nfiles[:], recent[:]
    depth = [0] * len(paths)
    for k in range(1, len(paths)):
        depth[k] = depth[parent[k]] + 1
    for k in range(len(paths) - 1, 0, -1):
        p = parent[k]
        total[p] += total[k]; files[p] += files[k]; rec[p] += rec[k]
    return dict(paths=paths, parent=parent, own=own, total=total, files=files, recent=rec, depth=depth,
                big=sorted(big, reverse=True), ext=ext, denied=denied)


# ---------------------------------------------------------------- các chỗ hay phình to

SYSTEM_HOGS = [
    ("hiberfil.sys", "File ngủ đông (Hibernate)",
     "Nếu không dùng Hibernate/Fast Startup: CMD quyền admin, chạy <code>powercfg /h off</code> (file tự mất)."),
    ("pagefile.sys", "Bộ nhớ ảo (pagefile)",
     "Windows tự quản lý. Có thể giới hạn trong System Properties &gt; Advanced &gt; Performance &gt; Virtual memory. Không xoá tay."),
    ("swapfile.sys", "Swapfile cho ứng dụng Store", "Windows tự quản lý, không xoá tay."),
    ("Windows\\MEMORY.DMP", "File dump khi máy bị lỗi màn hình xanh", "Xoá được (Disk Cleanup &gt; System error memory dump files)."),
    ("Windows\\Minidump", "Dump lỗi nhỏ", "Xoá được bằng Disk Cleanup."),
    ("Windows\\LiveKernelReports", "Báo cáo lỗi driver/kernel", "Xoá được các file .dmp bên trong (cần quyền admin)."),
    ("Windows\\SoftwareDistribution\\Download", "Bản cập nhật Windows đã tải",
     "Disk Cleanup &gt; Clean up system files &gt; Windows Update Cleanup."),
    ("Windows\\WinSxS", "Kho thành phần Windows (WinSxS)",
     "Không xoá tay. CMD admin: <code>Dism /Online /Cleanup-Image /StartComponentCleanup</code>. Số đo thường to hơn thực tế vì nhiều file là hard link dùng chung với System32."),
    ("Windows\\Installer", "Bộ cài MSI của phần mềm đã cài", "Không xoá tay. Gỡ phần mềm không dùng nữa."),
    ("Windows\\Temp", "File tạm của hệ thống", "Settings &gt; System &gt; Storage &gt; Temporary files."),
    ("Windows.old", "Bản Windows cũ sau khi nâng cấp", "Settings &gt; System &gt; Storage &gt; Temporary files &gt; Previous Windows installation(s)."),
    ("$Recycle.Bin", "Thùng rác", "Mở Recycle Bin, kiểm tra rồi Empty Recycle Bin."),
    ("System Volume Information", "Điểm khôi phục hệ thống (System Restore)",
     "Cần quyền admin để đo. Giảm dung lượng: System Properties &gt; System Protection &gt; Configure &gt; Max Usage."),
    ("ProgramData\\Package Cache", "Bộ cài Visual Studio / .NET / C++ đã lưu", "Không xoá tay; gỡ bớt bộ Visual Studio/SDK không dùng."),
    ("ProgramData\\Microsoft\\Windows\\WER", "Báo cáo lỗi Windows", "Settings &gt; Storage &gt; Temporary files &gt; Windows error reports."),
    ("ProgramData\\NVIDIA Corporation\\Downloader", "Bộ cài driver NVIDIA đã tải", "Xoá được các thư mục con bên trong."),
    ("ProgramData\\Docker", "Dữ liệu Docker", "<code>docker system prune -a</code>, hoặc dọn trong Docker Desktop."),
    ("Program Files (x86)\\Steam\\steamapps", "Game Steam", "Gỡ game không chơi, hoặc chuyển thư viện Steam sang ổ khác."),
    ("Program Files\\Epic Games", "Game Epic", "Gỡ game không chơi, hoặc cài sang ổ khác."),
]

USER_HOGS = [
    ("AppData\\Local\\Temp", "File tạm của người dùng", "Đóng các app rồi Settings &gt; System &gt; Storage &gt; Temporary files."),
    ("Downloads", "Thư mục Downloads", "Xem lại bộ cài, video, file nén đã tải; chuyển hoặc xoá bớt."),
    ("Desktop", "Desktop", "Dữ liệu cá nhân: cân nhắc chuyển sang ổ khác."),
    ("Documents", "Documents", "Dữ liệu cá nhân: cân nhắc chuyển sang ổ khác (chuột phải thư mục &gt; Properties &gt; Location)."),
    ("Videos", "Videos", "Dữ liệu cá nhân: cân nhắc chuyển sang ổ khác."),
    ("Pictures", "Pictures", "Dữ liệu cá nhân: cân nhắc chuyển sang ổ khác."),
    ("OneDrive", "OneDrive (bản trên máy)", "OneDrive &gt; chuột phải thư mục ít dùng &gt; Free up space."),
    ("AppData\\Local\\CapCut\\User Data\\Cache", "Cache CapCut", "Đóng CapCut rồi xoá được; CapCut > Cài đặt có mục dọn cache."),
    ("AppData\\Roaming\\ZaloData", "Dữ liệu Zalo (ảnh, video, file nhận)", "Zalo PC &gt; Cài đặt &gt; Dữ liệu: dọn bớt hoặc đổi thư mục lưu sang ổ khác."),
    ("AppData\\Local\\ZaloPC", "Zalo PC", "Zalo PC &gt; Cài đặt &gt; Dữ liệu."),
    ("Documents\\Zalo Received Files", "File nhận qua Zalo", "Xem lại và chuyển sang ổ khác."),
    ("AppData\\Roaming\\Telegram Desktop", "Telegram Desktop", "Telegram &gt; Settings &gt; Advanced &gt; Manage local storage."),
    ("Downloads\\Telegram Desktop", "File tải qua Telegram", "Xem lại và xoá bớt."),
    ("AppData\\Local\\Google\\Chrome\\User Data", "Dữ liệu Chrome", "Chrome &gt; Settings &gt; Privacy &gt; Delete browsing data &gt; Cached images and files."),
    ("AppData\\Local\\Microsoft\\Edge\\User Data", "Dữ liệu Edge", "Edge &gt; Settings &gt; Privacy &gt; Clear browsing data."),
    ("AppData\\Local\\CocCoc\\Browser\\User Data", "Dữ liệu Cốc Cốc", "Cốc Cốc &gt; Cài đặt &gt; Xoá dữ liệu duyệt web."),
    ("AppData\\Local\\Microsoft\\Teams", "Microsoft Teams (cũ)", "Thoát Teams rồi xoá cache."),
    ("AppData\\Local\\Packages", "Dữ liệu ứng dụng Store (gồm ổ ảo WSL)",
     "Xem thư mục con trong cây. WSL: gỡ distro không dùng (<code>wsl --unregister</code>) hoặc <code>wsl --manage &lt;distro&gt; --set-sparse true</code>."),
    ("AppData\\Local\\Docker", "Docker Desktop (ổ ảo)", "<code>docker system prune -a</code>, hoặc Docker Desktop &gt; Troubleshoot &gt; Clean / Purge data."),
    ("AppData\\Local\\npm-cache", "Cache npm", "<code>npm cache clean --force</code>"),
    ("AppData\\Local\\pip\\Cache", "Cache pip", "<code>pip cache purge</code>"),
    ("AppData\\Local\\uv\\cache", "Cache uv", "<code>uv cache clean</code>"),
    ("AppData\\Local\\ms-playwright", "Trình duyệt của Playwright", "Xoá được, sẽ tải lại khi cần."),
    (".cache", "Cache chung (model AI HuggingFace...)", "Xem thư mục con; model tải về thường ở .cache\\huggingface."),
    (".gradle", "Cache Gradle", "Xoá <code>.gradle\\caches</code> được, lần build sau tự tải lại."),
    (".m2", "Cache Maven", "Xoá <code>.m2\\repository</code> được, lần build sau tự tải lại."),
    (".nuget\\packages", "Cache NuGet", "<code>dotnet nuget locals all --clear</code>"),
    ("AppData\\Local\\Android\\Sdk", "Android SDK", "Gỡ system image / platform không dùng trong SDK Manager."),
    (".android\\avd", "Máy ảo Android", "Xoá máy ảo không dùng trong Device Manager của Android Studio."),
    ("AppData\\Local\\CrashDumps", "File crash dump của ứng dụng", "Xoá được."),
    ("AppData\\Roaming\\Apple Computer\\MobileSync\\Backup", "Bản sao lưu iPhone", "Xoá bản sao lưu cũ trong iTunes / Apple Devices."),
    ("AppData\\Local\\Microsoft\\Outlook", "Dữ liệu Outlook (.ost)", "Giảm số tháng đồng bộ thư offline trong Outlook."),
]


def find_hogs(root, r):
    index = {p.lower(): k for k, p in enumerate(r["paths"])}
    bigfiles = {p.lower(): sz for sz, p, _ in r["big"]}
    items = [(os.path.join(root, rel), label, tip) for rel, label, tip in SYSTEM_HOGS]
    users = os.path.join(root, "Users")
    try:
        names = [d.name for d in os.scandir(users) if d.is_dir(follow_symlinks=False)]
    except OSError:
        names = []
    for u in names:
        if u.lower() in ("public", "default", "default user", "all users"):
            continue
        for rel, label, tip in USER_HOGS:
            items.append((os.path.join(users, u, rel), f"{label} <span class=mut>({html.escape(u)})</span>", tip))
    out = []
    for path, label, tip in items:
        k = index.get(path.lower())
        if k is not None:
            size = r["total"][k]
        elif path.lower() in bigfiles:
            size = bigfiles[path.lower()]
        else:
            try:
                st = os.stat(path)
                size = st.st_size if not stat.S_ISDIR(st.st_mode) else 0
            except OSError:
                continue
        out.append(dict(path=path, label=label, tip=tip, size=size))
    return sorted(out, key=lambda h: -h["size"])


def specific_dirs(r, metric, min_bytes, top):
    """Chọn thư mục cụ thể nhất: đi từ sâu lên nông, bỏ thư mục cha nếu các thư mục con
    đã chọn chiếm từ nửa dung lượng của nó trở lên."""
    m = r[metric]; par = r["parent"]; d = r["depth"]
    covered = [0] * len(m)
    chosen = []
    for k in range(len(m) - 1, 0, -1):
        if m[k] >= min_bytes and d[k] >= 2 and covered[k] < 0.5 * m[k]:
            chosen.append(k)
            covered[par[k]] += m[k]
        else:
            covered[par[k]] += min(covered[k], m[k])
    chosen.sort(key=lambda k: -m[k])
    return chosen[:top]


def build_tree(r, min_bytes, max_depth=12):
    keep = {k for k, t in enumerate(r["total"]) if t >= min_bytes and r["depth"][k] <= max_depth}
    keep.add(0)
    kids = {}
    for k in sorted(keep):
        if k:
            kids.setdefault(r["parent"][k], []).append(k)

    def make(k):
        name = r["paths"][k] if k == 0 else os.path.basename(r["paths"][k])
        node = {"n": name, "s": r["total"][k], "f": r["files"][k], "r": r["recent"][k]}
        ch = sorted(kids.get(k, []), key=lambda c: -r["total"][c])
        if ch:
            node["c"] = [make(c) for c in ch]
        return node

    sys.setrecursionlimit(10000)
    return make(0)


def shadow_storage():
    try:
        out = subprocess.run(["vssadmin", "list", "shadowstorage"], capture_output=True, timeout=30,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return out.stdout.decode("utf-8", "replace").strip() or out.stderr.decode("utf-8", "replace").strip()
    except Exception as e:
        return f"Không chạy được vssadmin: {e}"


def analyze(root, min_mb=100, days=7, top=50, admin=None, progress=None, cancel=None):
    """Quét một ổ/thư mục và rút ra kết luận. Trả về ctx để ghi báo cáo."""
    admin = is_admin() if admin is None else admin
    du = shutil.disk_usage(root)
    t0 = time.time()
    r = scan(root, min_mb * MB, days, progress, cancel)
    secs = time.time() - t0
    is_drive = len(root) == 3

    try:
        buf = ctypes.create_unicode_buffer(261)
        ctypes.windll.kernel32.GetVolumeInformationW(root[:3], buf, 261, None, None, None, None, 0)
        label = buf.value
    except Exception:
        label = ""

    hogs = find_hogs(root, r) if is_drive else []
    findings = []
    for h in hogs:
        if h["size"] >= 1 * GB:
            findings.append(dict(path=h["path"], label=h["label"], tip=h["tip"], size=h["size"],
                                 lvl="" if h["size"] >= 5 * GB else "mid"))
    if is_drive:
        gap = du.used - r["total"][0]
        if gap >= 2 * GB:
            findings.append(dict(path=root, size=gap, lvl="mid", label="Phần đã dùng nhưng không đo được",
                                 tip=("Thường là điểm khôi phục hệ thống (System Volume Information) hoặc thư mục bị chặn quyền. "
                                      + ("Xem mục Shadow copy bên dưới." if admin else "Quét lại với quyền Quản trị viên để đo đủ."))))
    for sz, p, mt in r["big"][:10]:
        if sz >= 2 * GB and not any(p.lower() == f["path"].lower() or p.lower().startswith(f["path"].lower().rstrip("\\") + "\\")
                                    for f in findings):
            findings.append(dict(path=p, size=sz, lvl="low", label="File rất lớn",
                                 tip=f"Sửa lần cuối {datetime.datetime.fromtimestamp(mt):%d/%m/%Y}. Kiểm tra còn cần không, hoặc chuyển sang ổ khác."))
    findings.sort(key=lambda f: -f["size"])

    tree_min = max(50 * MB, int(r["total"][0] * 0.001))
    return dict(root=root, label=label, r=r, du=du, admin=admin, secs=secs, days=days, top=top, min_mb=min_mb,
                is_drive=is_drive, hogs=hogs, findings=findings,
                recent_dirs=specific_dirs(r, "recent", 200 * MB, 15),
                heavy_dirs=specific_dirs(r, "total", 500 * MB, 30),
                tree=build_tree(r, tree_min), tree_min=tree_min,
                shadow=shadow_storage() if admin and is_drive else "")


def plain(s):
    return re.sub(r"<[^>]+>", "", html.unescape(s))


# ---------------------------------------------------------------- báo cáo

CSS = """
body{font:14px/1.5 Segoe UI,system-ui,sans-serif;margin:0;background:#f6f7f9;color:#1d2129}
main{max-width:1150px;margin:0 auto;padding:24px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:20px;margin:40px 0 4px;padding-top:12px;border-top:2px solid #d0d5dd}
h3{font-size:16px;margin:26px 0 10px}
.mut{color:#6b7280}.cards{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0}
.card{background:#fff;border:1px solid #e3e6ea;border-radius:8px;padding:10px 16px;min-width:130px}
.card b{display:block;font-size:20px}.warn{color:#b42318}.ok{color:#067647}
.meter{height:14px;background:#e6e8ec;border-radius:7px;overflow:hidden;margin:6px 0 2px}
.meter i{display:block;height:100%;background:#2563eb}.meter i.full{background:#d92d20}
td .meter{width:160px;height:10px;margin:5px 0}
table{border-collapse:collapse;width:100%;background:#fff;border:1px solid #e3e6ea;border-radius:8px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #eef0f3;vertical-align:top}
th{background:#f0f2f5;font-weight:600}td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
td.p{word-break:break-all;font-family:Consolas,monospace;font-size:12.5px}
code{background:#eef1f5;padding:1px 4px;border-radius:3px;font-size:12.5px}
.finding{background:#fff;border:1px solid #e3e6ea;border-left:4px solid #d92d20;border-radius:6px;padding:8px 12px;margin:8px 0}
.finding.mid{border-left-color:#f79009}.finding.low{border-left-color:#98a2b3}
.nav a{margin-right:14px}
details{margin-left:18px}details>summary{cursor:pointer;list-style:none;padding:2px 0;white-space:nowrap}
details>summary::-webkit-details-marker{display:none}
details>summary:before{content:'▸';display:inline-block;width:14px;color:#6b7280}
details[open]>summary:before{content:'▾'}details.leaf>summary:before{content:'';}
.tree>details{margin-left:0}.rest{margin-left:32px;color:#6b7280;padding:2px 0}
.bar{display:inline-block;width:120px;height:9px;background:#e6e8ec;border-radius:4px;margin-right:8px;vertical-align:middle;overflow:hidden}
.bar i{display:block;height:100%;background:#2563eb}
.sz{display:inline-block;width:78px;text-align:right;margin-right:8px;font-variant-numeric:tabular-nums;font-weight:600}
.tree{background:#fff;border:1px solid #e3e6ea;border-radius:8px;padding:10px;overflow-x:auto}
pre{background:#fff;border:1px solid #e3e6ea;padding:10px;border-radius:6px;white-space:pre-wrap;font-size:12px}
"""

JS = r"""
const D=JSON.parse(document.getElementById('data').textContent);
function fmt(n){const u=['B','KB','MB','GB','TB'];let i=0;while(n>=1024&&i<4){n/=1024;i++}return (i<2?n.toFixed(0):n.toFixed(1))+' '+u[i]}
function esc(s){return s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function join(a,b){return a.endsWith('\\')?a+b:a+'\\'+b}
function node(d,path,open,base){
  const el=document.createElement('details');const pct=Math.max(0.5,100*d.s/base);
  if(!d.c)el.className='leaf';
  const s=document.createElement('summary');s.title=path;
  s.innerHTML=`<span class="sz">${fmt(d.s)}</span><span class="bar"><i style="width:${pct}%"></i></span>${esc(d.n)} <span class="mut">· ${d.f.toLocaleString('vi')} file${d.r>=D.recentMin?' · <span class=warn>+'+fmt(d.r)+' trong '+D.days+' ngày</span>':''}</span>`;
  el.appendChild(s);let done=false;
  const fill=()=>{if(done||!d.c)return;done=true;let sum=0;
    for(const c of d.c){sum+=c.s;el.appendChild(node(c,join(path,c.n),false,base))}
    const rest=d.s-sum;if(rest>base*0.0005){const r=document.createElement('div');r.className='rest';
      r.textContent=fmt(rest)+' nằm trong file trực tiếp và các thư mục nhỏ';el.appendChild(r)}};
  el.addEventListener('toggle',fill);if(open){el.open=true;fill()}
  return el}
D.trees.forEach((t,i)=>document.getElementById('tree'+i).appendChild(node(t,t.n,true,Math.max(t.s,1))));
"""


def esc(s):
    return html.escape(str(s))


def meter(used, total):
    pct = 100 * used / total if total else 0
    return f"<div class=meter><i class='{'full' if pct > 90 else ''}' style='width:{pct:.1f}%'></i></div>"


def finding_html(f, a):
    a(f"<div class='finding {f['lvl']}'><b>{human(f['size'])}</b> — {f['label']}<br>"
      f"<span class=mut>{esc(f['path'])}</span><br>{f['tip']}</div>")


def section(ctx, i, a, multi):
    r = ctx["r"]; du = ctx["du"]; root = ctx["root"]
    name = f"Ổ {root}" if ctx["is_drive"] else root
    if ctx["label"] and ctx["is_drive"]:
        name += f" <span class=mut>({esc(ctx['label'])})</span>"
    a(f"<h2 id=d{i}>{name}</h2>" if multi else "")
    a(f"<div class=mut>Quét mất {ctx['secs']:.0f} giây</div><div class=cards>")
    a(f"<div class=card>Tổng<b>{human(du.total)}</b></div>")
    a(f"<div class=card>Đã dùng<b>{human(du.used)}</b></div>")
    a(f"<div class=card>Còn trống<b class={'warn' if du.free < 0.1 * du.total else 'ok'}>{human(du.free)}</b></div>")
    a(f"<div class=card>Đếm được<b>{human(r['total'][0])}</b><span class=mut>{r['files'][0]:,} file</span></div>")
    a(f"<div class=card>Không đọc được<b>{len(r['denied']):,}</b><span class=mut>thư mục</span></div></div>")
    a(meter(du.used, du.total) + f"<div class=mut>{100 * du.used / du.total:.0f}% đã dùng</div>")
    if ctx["is_drive"] and r["total"][0] > du.used:
        a("<p class=mut>Số đếm được lớn hơn phần đã dùng vì Windows dùng hard link (một file thật có nhiều tên, "
          "nhất là trong WinSxS) và nén file; tool cộng mỗi tên một lần. Thứ tự to nhỏ vẫn đúng.</p>")

    a("<h3>Nguyên nhân chính</h3>")
    if not ctx["findings"]:
        a("<p class=mut>Không thấy chỗ nào đặc biệt phình to. Xem cây thư mục bên dưới.</p>")
    for f in ctx["findings"]:
        finding_html(f, a)

    hogs = [h for h in ctx["hogs"] if h["size"] >= 100 * MB]
    if hogs:
        a("<h3>Các chỗ hay phình to</h3><table><tr><th>Dung lượng</th><th>Là gì</th><th>Cách dọn an toàn</th></tr>")
        for h in hogs:
            a(f"<tr><td class=n>{human(h['size'])}</td><td>{h['label']}<br><span class='mut p'>{esc(h['path'])}</span></td><td>{h['tip']}</td></tr>")
        a("</table>")

    if ctx["recent_dirs"]:
        a(f"<h3>Tăng nhiều trong {ctx['days']} ngày qua</h3><p class=mut>Tổng dung lượng các file mới tạo hoặc sửa trong {ctx['days']} ngày: "
          f"<b>{human(r['recent'][0])}</b> (gồm cả phần mềm tự cập nhật).</p><table><tr><th>Mới thêm</th><th>Cả thư mục</th><th>Thư mục</th></tr>")
        for k in ctx["recent_dirs"]:
            a(f"<tr><td class=n>{human(r['recent'][k])}</td><td class=n>{human(r['total'][k])}</td><td class=p>{esc(r['paths'][k])}</td></tr>")
        a("</table>")

    if ctx["heavy_dirs"]:
        a("<h3>Thư mục nặng nhất</h3><p class=mut>Thư mục cụ thể nhất đang chiếm nhiều chỗ (không lặp lại thư mục cha).</p>"
          "<table><tr><th>Dung lượng</th><th>Số file</th><th>Thư mục</th></tr>")
        for k in ctx["heavy_dirs"]:
            a(f"<tr><td class=n>{human(r['total'][k])}</td><td class=n>{r['files'][k]:,}</td><td class=p>{esc(r['paths'][k])}</td></tr>")
        a("</table>")

    a(f"<h3>Cây thư mục</h3><p class=mut>Bấm để mở. Chỉ hiện thư mục từ {human(ctx['tree_min'])} trở lên.</p>"
      f"<div class=tree id=tree{i}></div>")

    a("<h3>File lớn nhất</h3><table><tr><th>Dung lượng</th><th>Sửa lần cuối</th><th>File</th></tr>")
    for sz, p, mt in r["big"][:ctx["top"]]:
        a(f"<tr><td class=n>{human(sz)}</td><td class=n>{datetime.datetime.fromtimestamp(mt):%d/%m/%Y}</td><td class=p>{esc(p)}</td></tr>")
    if not r["big"]:
        a(f"<tr><td colspan=3 class=mut>Không có file nào từ {ctx['min_mb']} MB trở lên.</td></tr>")
    a("</table>")

    a("<h3>Theo loại file</h3><table><tr><th>Đuôi</th><th>Dung lượng</th><th>Số file</th></tr>")
    for x, (sz, n) in sorted(r["ext"].items(), key=lambda kv: -kv[1][0])[:25]:
        a(f"<tr><td>{esc(x)}</td><td class=n>{human(sz)}</td><td class=n>{n:,}</td></tr>")
    a("</table>")

    if ctx["shadow"]:
        a(f"<h3>Điểm khôi phục / Shadow copy</h3><pre>{esc(ctx['shadow'])}</pre>")
    if r["denied"]:
        a(f"<h3>Không đọc được ({len(r['denied']):,} thư mục)</h3><pre>{esc(chr(10).join(r['denied'][:40]))}"
          f"{chr(10) + '...' if len(r['denied']) > 40 else ''}</pre>")


def write_report(ctxs, path):
    admin = ctxs[0]["admin"]
    multi = len(ctxs) > 1
    rows = []
    a = rows.append
    title = "Disk Scanner — " + (", ".join(c["root"] for c in ctxs) if len(ctxs) <= 4 else f"{len(ctxs)} ổ")
    a(f"<!DOCTYPE html><html lang=vi><head><meta charset=utf-8><title>{esc(title)}</title><style>{CSS}</style></head><body><main>")
    head = "Dung lượng " + ctxs[0]["root"] if not multi else "Dung lượng toàn bộ đã chọn"
    a(f"<h1>{esc(head)}</h1><div class=mut>Quét lúc {datetime.datetime.now():%d/%m/%Y %H:%M} · "
      f"{'quyền Quản trị viên' if admin else 'quyền Người dùng (một số thư mục hệ thống không đo được)'}</div>")

    if multi:
        a("<h3>Tổng quan</h3><table><tr><th>Ổ</th><th>Tổng</th><th>Đã dùng</th><th>Còn trống</th><th></th><th>Nguyên nhân lớn nhất</th></tr>")
        for i, c in enumerate(ctxs):
            du = c["du"]
            top = c["findings"][0] if c["findings"] else None
            a(f"<tr><td><a href=#d{i}><b>{esc(c['root'])}</b></a> <span class=mut>{esc(c['label'])}</span></td>"
              f"<td class=n>{human(du.total)}</td><td class=n>{human(du.used)}</td>"
              f"<td class='n {'warn' if du.free < 0.1 * du.total else ''}'>{human(du.free)}</td>"
              f"<td>{meter(du.used, du.total)}</td>"
              f"<td>{(human(top['size']) + ' — ' + top['label']) if top else '<span class=mut>—</span>'}</td></tr>")
        a("</table>")
        allf = sorted(((c, f) for c in ctxs for f in c["findings"]), key=lambda cf: -cf[1]["size"])[:12]
        if allf:
            a("<h3>Nguyên nhân lớn nhất trên các ổ</h3>")
            for c, f in allf:
                finding_html(f, a)

    for i, c in enumerate(ctxs):
        section(c, i, a, multi)

    data = {"trees": [c["tree"] for c in ctxs], "days": ctxs[0]["days"], "recentMin": 100 * MB}
    a("<p class=mut>Disk Scanner chỉ đọc, không xoá gì trên ổ.</p></main>")
    a("<script type=application/json id=data>" + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>")
    a(f"<script>{JS}</script></body></html>")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(rows))


def report_path(out_dir, ctxs):
    os.makedirs(out_dir, exist_ok=True)
    tag = "".join(c["root"][0] for c in ctxs) if all(c["is_drive"] for c in ctxs) else "folder"
    return os.path.join(out_dir, f"DiskScan_{tag}_{datetime.datetime.now():%Y%m%d-%H%M%S}.html")


def open_file(path):
    try:
        os.startfile(path)
    except Exception:
        webbrowser.open("file:///" + path.replace("\\", "/"))


# ---------------------------------------------------------------- dòng lệnh

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Tìm thứ đang chiếm chỗ trên ổ đĩa và xuất báo cáo HTML (chỉ đọc).")
    ap.add_argument("targets", nargs="*", default=["C"], help="ổ (C, E:), thư mục, hoặc all = toàn bộ máy; mặc định C")
    ap.add_argument("--top", type=int, default=50, help="số file lớn nhất hiện ra (mặc định 50)")
    ap.add_argument("--min-mb", type=int, default=100, help="file từ bao nhiêu MB thì tính là lớn (mặc định 100)")
    ap.add_argument("--days", type=int, default=7, help="xem thứ gì tăng trong bao nhiêu ngày qua (mặc định 7)")
    ap.add_argument("--out", default=os.path.join(HERE, "reports"), help="thư mục chứa báo cáo")
    ap.add_argument("--no-open", action="store_true", help="không tự mở báo cáo")
    a = ap.parse_args()

    if any(t.lower() == "all" for t in a.targets):
        roots = [d["root"] for d in list_drives()]
    else:
        roots = [resolve_target(t) for t in a.targets]
    for root in roots:
        if not os.path.isdir(root):
            sys.exit(f"Không tìm thấy {root}")

    admin = is_admin()
    ctxs = []
    for root in roots:
        du = shutil.disk_usage(root)
        print(f"Quét {root}  (dùng {human(du.used)} / {human(du.total)}, trống {human(du.free)})"
              + ("" if admin else "  [quyền Người dùng]"))
        prog = lambda c, nd, b: print(f"\r  {c:,} file, {nd:,} thư mục, {human(b)}...   ", end="", flush=True)
        ctx = analyze(root, a.min_mb, a.days, a.top, admin, prog)
        print(f"\r  {ctx['r']['files'][0]:,} file, {human(ctx['r']['total'][0])}, {ctx['secs']:.0f} giây.           ")
        for f in ctx["findings"][:8]:
            print(f"    {human(f['size']):>9}  {plain(f['label'])}  ->  {f['path']}")
        ctxs.append(ctx)

    path = report_path(a.out, ctxs)
    write_report(ctxs, path)
    print(f"\nBáo cáo: {path}")
    if not a.no_open:
        open_file(path)


if __name__ == "__main__":
    main()
