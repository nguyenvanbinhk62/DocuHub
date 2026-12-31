# Chuyển DocuHub sang chạy trên file server

Dành cho người có quyền Administrator trên file server. Sau khi xong:

- DocuHub tự chạy từ lúc mở máy, không cần ai đăng nhập Windows.
- Thư mục `data` chỉ SYSTEM và nhóm Administrators vào được, không phụ thuộc tài khoản Windows của ai.
- Tài khoản, mật khẩu và phân quyền trong DocuHub giữ nguyên.

Các ví dụ dưới đây dùng `D:\DocuHub` cho chương trình và `D:\TaiLieu` cho tài liệu. Thay bằng đường dẫn thật của bạn.

## 1. Chuẩn bị file server

- Windows Server 2016 trở lên, hoặc Windows 10/11.
- Đặt IP cố định cho máy.
- Cài **Python 3.12 trở lên** từ python.org. Chọn **Customize installation**, rồi đánh dấu **Install Python for all users**. Python phải nằm trong `C:\Program Files\Python3xx`; bộ cài sẽ từ chối nếu Python nằm chỗ khác, vì người dùng thường có thể sửa được nó.
- Bật Microsoft Defender hoặc phần mềm diệt virus của công ty.

## 2. Dừng DocuHub ở máy cũ

1. Đăng nhập DocuHub bằng `admin`, vào **Quản trị > Máy chủ**.
2. **Tự chạy cùng Windows**: bấm **Tắt**, để máy cũ không tự chạy lại.
3. **Dừng máy chủ**: bấm **Dừng**.

## 3. Chép chương trình

1. Chép cả thư mục chương trình, **kèm thư mục `data`**, sang `D:\DocuHub` trên file server.
2. Không đặt `D:\DocuHub` bên trong thư mục đang Share cho mọi người.
3. `data` chứa mật khẩu đã băm và cấu hình. Nếu chép qua USB hoặc thư mục chung, xóa bản trung gian sau khi chép xong.

## 4. Cài

1. Mở `D:\DocuHub`, bấm chuột phải vào `Cai_Dat_File_Server.cmd`, chọn **Run as administrator**.
2. Chờ tới khi hiện **XONG** kèm địa chỉ web. Nếu hiện **CHƯA CÀI** hoặc **LỖI** thì làm theo dòng thông báo rồi chạy lại.

Bộ cài làm bốn việc:

| Việc | Chi tiết |
|---|---|
| Khóa quyền thư mục | `data`: chỉ SYSTEM và Administrators. Chương trình: chỉ hai nhóm này được sửa, người khác chỉ đọc |
| Tạo tác vụ Windows `DocuHub` | Chạy bằng SYSTEM lúc mở máy, tự bật lại khi gặp lỗi |
| Mở tường lửa | Cổng 8765, chỉ cho mạng nội bộ |
| Bật DocuHub | Và kiểm tra trang web đã trả lời |

## 5. Trỏ lại thư mục tài liệu

1. Mở địa chỉ vừa hiện, đăng nhập `admin`.
2. Vào **Quản trị > Thư mục và ổ đĩa**. Sửa đường dẫn từng mục sang vị trí trên file server, ví dụ `D:\TaiLieu`, rồi bấm **Kiểm tra** và **Lưu**.
3. **Giữ nguyên tên** của từng mục. Phân quyền đi theo tên này; đổi tên thì phải phân quyền lại.
4. Dùng đường dẫn trên ổ đĩa của chính file server. Ổ mạng như `H:` không dùng được khi chạy bằng SYSTEM. Đường dẫn `\\máy-khác\share` chỉ dùng được nếu máy đó cấp quyền cho tài khoản máy của file server.

> **Lưu ý về quyền:** SYSTEM thường đọc được mọi file trên máy, kể cả thư mục mà NTFS đang chặn nhân viên. Người dùng vào qua DocuHub chỉ bị giới hạn bởi **phân quyền trong DocuHub**. Chỉ thêm những thư mục cần chia sẻ, và xem lại **Quản trị > Phân quyền theo tài khoản** trước khi báo cho mọi người.

## 6. Kiểm tra trước khi báo cho mọi người

- [ ] Từ một máy khác, mở được địa chỉ web và đăng nhập được.
- [ ] Đăng nhập bằng một tài khoản nhân viên: chỉ thấy đúng thư mục được cấp.
- [ ] Tải lên và xóa thử một file nhỏ.
- [ ] Khởi động lại file server, không đăng nhập Windows, rồi mở trang web từ máy khác: vẫn vào được.
- [ ] Nếu cần, bật **Quản trị > Máy chủ > Quét virus real-time** rồi bấm **Quét ngay**.

## 7. Báo cho mọi người

- Gửi địa chỉ mới, hoặc tải lại file **Mở DocuHub.html** ở **Quản trị > Tên kho và địa chỉ truy cập** rồi gửi cho mọi người. File cũ còn trỏ về máy cũ.
- Mọi người cần đăng nhập lại.
- Ai đang dùng **Mở bằng ứng dụng** thì tải và cài lại **DocuHub Mở File** từ trang web mới, vì bản cũ chỉ nhận file từ máy chủ cũ.
- Khi bản mới chạy ổn vài ngày, xóa thư mục DocuHub ở máy cũ, nhất là `data`.

## Dùng hằng ngày

| Việc | Cách làm |
|---|---|
| Dừng, khởi động lại | **Quản trị > Máy chủ** trên trang web |
| Bật lại sau khi dừng | Bấm đúp `Mo_May_Chu.pyw` trên file server và chọn Yes, hoặc mở **Task Scheduler**, chọn `DocuHub`, bấm **Run** |
| Sao lưu | Chép thư mục `D:\DocuHub\data` bằng quyền Administrator, cất ở nơi riêng |
| Cập nhật chương trình | Dừng DocuHub, chép đè các file mới (**không** đè thư mục `data`), chạy lại `Cai_Dat_File_Server.cmd` |
| Quên mật khẩu admin | Dừng DocuHub. Mở **Command Prompt** bằng Run as administrator, gõ `cd /d D:\DocuHub`, rồi `python server.py --reset-admin`. Bật lại DocuHub |
| Gỡ | Trong Command Prompt quyền Administrator: `python server.py --uninstall`. Dữ liệu giữ nguyên |

Nếu lệnh `python` không chạy, dùng đường dẫn đầy đủ, ví dụ `"C:\Program Files\Python312\python.exe"`.

**Xem file trong `data`:** mở Notepad bằng **Run as administrator** rồi chọn File > Open. Đừng mở thư mục `data` bằng Explorer rồi bấm **Continue**, vì Windows sẽ thêm tài khoản của bạn vào quyền của thư mục. Nếu lỡ bấm, chạy lại `Cai_Dat_File_Server.cmd` khi DocuHub đã dừng để đặt lại quyền.

## Chạy HTTPS (nên làm nếu có chứng chỉ)

Đặt chứng chỉ vào `D:\DocuHub\data`, dừng DocuHub, rồi chạy trong Command Prompt quyền Administrator:

```
cd /d D:\DocuHub
python server.py --cert data\docuhub.crt --key data\docuhub.key --install
```

Sau này cập nhật chương trình thì chạy lại đúng lệnh này thay cho `Cai_Dat_File_Server.cmd`.

## Khi gặp lỗi

| Hiện tượng | Cách xử lý |
|---|---|
| Cài báo cổng 8765 đang được dùng | DocuHub đang chạy: dừng nó trong **Quản trị > Máy chủ** rồi cài lại |
| Vào được trên file server nhưng máy khác không vào được | Kiểm tra tường lửa của phần mềm diệt virus và tường lửa mạng giữa các VLAN có cho cổng TCP 8765 không |
| Máy khác báo `DNS_PROBE_FINISHED_NXDOMAIN` | Dùng địa chỉ IP, hoặc nhờ bộ phận mạng thêm tên máy vào DNS nội bộ |
| Thư mục hiện trống hoặc báo không truy cập được | Kiểm tra lại đường dẫn ở **Thư mục và ổ đĩa**, và SYSTEM có quyền trên thư mục đó |
| Không bật được | Xem `data\server.log` bằng Notepad quyền Administrator |
