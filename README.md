# Disk Scanner

Tìm thứ đang chiếm chỗ trên ổ đĩa Windows và xuất báo cáo HTML vào `reports\`. Chỉ đọc, không xoá gì.

## Cách dùng

Bấm đúp shortcut **Disk Scanner** trên Desktop (tức là chạy `pythonw diskscanner.pyw`):

1. Chọn một hoặc nhiều ổ, hoặc tick **Toàn bộ máy**. Mỗi ổ có thanh dung lượng, chuyển màu đỏ khi đã dùng trên 90%.
2. Chọn **Quyền chạy**:
   - **Người dùng**: chạy ngay, nhưng không đo được một số thư mục hệ thống.
   - **Quản trị viên**: Windows hỏi xác nhận, sau đó một cửa sổ mới tự quét tiếp. Cách này đo được đủ thư mục hệ thống và điểm khôi phục (System Restore).
3. Bấm **Bắt đầu quét**. Có thể bấm **Dừng** giữa chừng. Khi quét xong, báo cáo tự mở trên trình duyệt. Nhiều ổ được gộp vào một báo cáo.

Dòng lệnh (`scan.bat` và `scan_as_admin.bat` dùng cách này):

```
python diskspace.py              # ổ C
python diskspace.py C D          # nhiều ổ, một báo cáo
python diskspace.py all          # toàn bộ máy
python diskspace.py D:\Data      # một thư mục
python diskspace.py C --top 100 --min-mb 50 --days 30
```

## Báo cáo có gì

| Mục | Nội dung |
|---|---|
| Tổng quan (khi quét nhiều ổ) | Bảng các ổ kèm thanh dung lượng, nguyên nhân lớn nhất trên từng ổ |
| Nguyên nhân chính | Các chỗ từ 1 GB trở lên, mỗi chỗ kèm cách dọn an toàn |
| Các chỗ hay phình to | Khoảng 50 vị trí quen thuộc: hiberfil, pagefile, WinSxS, Windows Update, Temp, thùng rác, cache Chrome/Edge/Cốc Cốc/CapCut, Zalo, Telegram, Outlook, WSL, Docker, npm/pip/gradle, Android SDK... |
| Tăng nhiều trong N ngày | Thư mục có nhiều file mới tạo hoặc mới sửa (mặc định 7 ngày) |
| Thư mục nặng nhất | Thư mục cụ thể nhất đang chiếm nhiều chỗ, không lặp lại thư mục cha |
| Cây thư mục | Bấm để mở từng cấp |
| File lớn nhất, theo loại file | Mặc định liệt kê file từ 100 MB trở lên |

Danh sách ổ gồm ổ trong máy và ổ USB; không có ổ mạng và ổ CD. Tool không đếm junction/symlink và file OneDrive chỉ có trên mây. File hard link (nhiều trong WinSxS) bị đếm mỗi tên một lần, nên tổng có thể lớn hơn phần "đã dùng".

Cần Python 3.8 trở lên (có sẵn tkinter), không cần cài thêm gói.

## Giấy phép

MIT — xem [LICENSE](LICENSE).
