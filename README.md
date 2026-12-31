# DocuHub

Máy chủ quản lý và chia sẻ tài liệu trong mạng nội bộ, chạy trên Windows. DocuHub đưa các thư mục có sẵn trên máy chủ lên trình duyệt và phân quyền theo từng người, từng thư mục. File vẫn nằm nguyên chỗ cũ, không phải nhập vào cơ sở dữ liệu.

## Tính năng
- **Phân quyền từng thư mục** theo tài khoản, nhóm hoặc mọi người, với 5 mức từ không truy cập đến toàn quyền.
- **Cập nhật real-time:** thay đổi từ trình duyệt, Explorer hay Word đều tự hiện cho người đang xem.
- **Xem trước** PDF, Word, Excel, PowerPoint, CSV, ảnh, video, âm thanh và văn bản ngay trên trình duyệt.
- **Mở bằng ứng dụng trên máy** (Word, Excel, AutoCAD...): nhấn Ctrl+S là file tự lưu lên máy chủ.
- **Tìm kiếm** theo tên và nội dung file.
- **Trợ lý AI tùy chọn:** chạy offline (tìm và trích đoạn), hoặc nối với API chuẩn OpenAI (Ollama, LM Studio...) hay Claude.
- **Quét virus real-time tùy chọn** bằng phần mềm diệt virus có sẵn trên máy chủ.
- **Nhật ký** đăng nhập, thay đổi file và thay đổi cấu hình.
- **Chạy như dịch vụ hệ thống** từ lúc mở máy, tự bật lại khi gặp lỗi.

## Yêu cầu
- Windows 10/11 hoặc Windows Server 2016 trở lên. Không chạy trên Linux và macOS.
- Python 3.12 trở lên, không cần cài thêm thư viện.
- Dùng trong mạng nội bộ. Không nên mở thẳng ra Internet.

Phần dưới đây dành cho người quản trị. Người dùng chỉ cần địa chỉ web và tài khoản.

## Cài lần đầu
1. Bấm đúp `Mo_May_Chu.pyw`. Máy chủ chạy ngầm, không có cửa sổ, và trang web tự mở.
2. Sau khi đăng nhập, vào **Quản trị > Máy chủ** để bật **Tự chạy cùng Windows** và **Mở cổng** tường lửa. Mở cổng phải làm trên chính máy chủ, chọn Yes khi Windows hỏi.
3. Đăng nhập `admin` bằng mật khẩu trong `data\MAT_KHAU_ADMIN_LAN_DAU.txt`. Không bắt buộc đổi mật khẩu. Muốn đổi thì vào **Tệp > Đổi mật khẩu**, đổi xong file này tự xóa. Không đổi thì nên chép mật khẩu ra chỗ an toàn rồi xóa file.
4. **Quản trị > Thư mục và ổ đĩa**: thêm thư mục, ổ đĩa hoặc `\\server\share`.
5. **Quản trị > Người dùng**: tạo tài khoản. Bấm Lưu là mở bảng chọn quyền từng thư mục cho tài khoản đó.
6. Đổi quyền sau này ở **Quản trị > Phân quyền theo tài khoản**. Muốn chia sẻ một mục cho tất cả thì chọn đối tượng "Mọi người (chia sẻ chung)".
7. Hoặc bấm chuột phải vào một thư mục, chọn **Phân quyền**, rồi thêm từng tài khoản vào thư mục đó.

## Bật, tắt máy chủ
- **Dừng** và **Khởi động lại** nằm trong **Quản trị > Máy chủ**.
- Khi đã dừng thì trang web không tự bật lại được. Bấm đúp `Mo_May_Chu.pyw` trên máy chủ.
- Tự chạy chỉ có tác dụng sau khi tài khoản Windows đó đăng nhập, không chạy ở màn hình khóa lúc vừa bật máy.
- Không bật được thì xem `data\server.log`.

## Mở bằng ứng dụng trên máy người dùng
- Bấm vào file, chọn **Mở bằng ứng dụng**, file mở thẳng bằng ứng dụng mặc định của máy. Máy chưa cài **DocuHub Mở File** thì trang web hướng dẫn cài: chỉ một lần cho mỗi tài khoản Windows, không cần quyền Administrator.
- Lần đầu trên mỗi trình duyệt, trình duyệt hỏi có cho mở DocuHub không, hãy cho phép. Từ lần sau không hỏi nữa, vì chương trình chạy ngầm cùng Windows và nhận file thẳng từ máy chủ. Đổi mật khẩu thì hỏi lại một lần.
- Mỗi lần lưu, file tự lên máy chủ. Ai chỉ có quyền "Xem và tải xuống" thì mở ra để xem, không lưu lên được.
- Nếu người khác vừa sửa cùng file đó, bản của bạn được lưu riêng thành `tên file (2)`, không ghi đè.
- Mất mạng thì bản đang sửa vẫn nằm trên máy và tự đẩy lên khi có mạng lại. Nếu máy chủ đã khởi động lại hoặc quyền bị thu hồi, chương trình báo nơi giữ bản đó để tải lên bằng tay.
- Đóng ứng dụng thì bản tạm tự xóa sau khi đã lưu lên máy chủ.
- Word, Excel mở file ở **Chế độ xem bảo vệ**, bấm **Enable Editing** để sửa. Macro trong file bị Office chặn, giống như file tải từ trình duyệt.
- Không mở thẳng các loại file có thể tự chạy lệnh (`.exe`, `.bat`, `.ps1`...).
- Chương trình do chính máy chủ này tạo ra và chưa có chữ ký số, nên Windows SmartScreen có thể cảnh báo. Công ty có chặn ứng dụng lạ thì nhờ bộ phận IT cho phép.
- Chương trình chỉ nhận file từ địa chỉ máy chủ lúc tải về. Đổi IP hoặc chuyển máy chủ thì người dùng tải và cài lại.

## Quét virus
- Bật, tắt ở **Quản trị > Máy chủ > Quét virus real-time**. Mặc định là tắt.
- DocuHub dùng phần mềm diệt virus đang chạy trên máy chủ qua AMSI của Windows (Microsoft Defender, Sophos...), không cần cài thêm. Không có phần mềm nào đang chạy thì không bật được.
- Khi bật, file được quét lúc tải lên, lúc mở hoặc tải xuống, và lúc được thêm hoặc sửa trong thư mục chia sẻ. File tải lên có virus thì không được lưu. File có sẵn thì bị chặn mở, tải và hiện trong danh sách để quản trị viên xử lý; DocuHub không tự xóa.
- Bấm **Quét ngay** để kiểm tra các file đã có từ trước.
- Mỗi file chỉ quét 256 MB đầu. File nén có mật khẩu thì không quét được bên trong.
- Phần này bổ sung, không thay thế phần mềm diệt virus. Người mở file thẳng qua Share của Windows chỉ được phần mềm diệt virus bảo vệ.
- Phần mềm diệt virus dừng giữa chừng thì file vẫn mở được, và trang **Máy chủ** hiện cảnh báo chưa quét được.

## Khi máy chủ nhận IP mới (DHCP)
Tài khoản, quyền và thư mục đã cài đặt không phụ thuộc IP. Máy chủ cũng không cần chạy lại. Chỉ địa chỉ mở web theo IP là đổi, ví dụ từ `http://192.168.1.50:8765` sang `http://192.168.1.77:8765`. Xem địa chỉ đang dùng ở **Quản trị > Tên kho và địa chỉ truy cập**. Để người dùng không bị gián đoạn, dùng một trong các cách:

1. **Giữ IP cố định** (DHCP reservation theo địa chỉ MAC) trên router. Đây là cách chắc nhất nếu bộ phận mạng làm được.
2. **File "Mở DocuHub.html"** ở một thư mục chung. Cài ở **Quản trị > Tên kho và địa chỉ truy cập**. File thử IP trước, rồi tới tên máy. Máy chủ tự ghi địa chỉ mới vào file khi IP đổi; bản đã tải về máy riêng thì phải tải lại. Nên để người dùng chỉ được đọc file này.
3. **Địa chỉ theo tên máy**, ví dụ `http://TEN-MAY-CHU:8765`. Chỉ dùng được khi máy của người dùng tra được tên này. Trình duyệt báo `DNS_PROBE_FINISHED_NXDOMAIN` nghĩa là không tra được tên: thử thêm `.local` sau tên máy, dùng địa chỉ IP, hoặc nhờ bộ phận mạng thêm tên vào DNS nội bộ.

Đừng đổi tên máy chủ. Thư mục lấy từ máy khác cũng nên khai báo dạng `\\TÊN-MÁY\share` thay vì `\\IP\share`; nút **Kiểm tra** sẽ gợi ý khi tìm được tên.

## Chuyển sang máy khác
Chuyển lên file server để chạy lâu dài thì làm theo [HUONG_DAN_FILE_SERVER.md](HUONG_DAN_FILE_SERVER.md). Chuyển tạm sang một máy khác: dừng máy chủ, chép cả thư mục này kèm `data`, rồi chạy ở máy mới. Tài khoản và quyền giữ nguyên. Vào **Thư mục và ổ đĩa** sửa lại đường dẫn nếu ổ đĩa khác, và gửi địa chỉ mới cho mọi người.

## Quy tắc phân quyền
- Tài khoản mới chưa thấy gì, trừ các mục đã chia sẻ cho mọi người.
- Thư mục con kế thừa thư mục cha cho tới khi được đặt riêng.
- Quyền đặt ở thư mục gần nhất được dùng. Trên cùng một thư mục: tài khoản, rồi nhóm, rồi mọi người.

## Bảo mật
- **SQL Injection:** không có cơ sở dữ liệu SQL. Tài khoản và quyền nằm trong file JSON, không ghép câu lệnh từ dữ liệu người dùng.
- **Đọc file trái phép (LFI, path traversal):** chặn `..`, đường dẫn tuyệt đối, tên ngắn 8.3, ADS, symlink và junction. Không ai đọc được thư mục chương trình và `data` qua web.
- **XSS, clickjacking:** trình duyệt chỉ chạy script có sẵn trong trang (CSP theo mã băm), không cho nhúng trang vào web khác. File tải lên không chạy được như trang web.
- **CSRF:** cookie `SameSite=Strict`, `HttpOnly`, và mọi thao tác ghi cần header riêng.
- **Dò mật khẩu:** sai 10 lần một tài khoản, hoặc 40 lần từ một máy, thì phải chờ 5 phút. Mật khẩu dễ đoán bị từ chối.
- **API key AI:** key đã lưu chỉ gửi tới đúng địa chỉ nó được nhập cho.
- **Quá tải:** giới hạn số kết nối mỗi máy và dung lượng mỗi yêu cầu.
- **Nhật ký:** đăng nhập đúng và sai, đăng xuất, đổi mật khẩu, đổi cấu hình được ghi vào `data\activity.log`.
- **Việc của người quản trị:** dùng HTTPS nếu có chứng chỉ, chỉ cho quản trị viên sửa thư mục chương trình (quyền NTFS), luôn bật phần mềm diệt virus trên máy chủ.
- **Thư mục `data`:** cài bằng `Cai_Dat_File_Server.cmd` thì chỉ SYSTEM và Administrators vào được. Chạy bằng cách bấm đúp `Mo_May_Chu.pyw` thì có thêm tài khoản Windows đang chạy nó, vì thiếu quyền này máy chủ không đọc được dữ liệu của mình. Không có tên tài khoản nào ghi cứng trong chương trình.

## Cần biết
- Không cần bật Share trong Windows. Share chỉ cần khi muốn dùng nút "Sao chép đường dẫn" để mở thẳng bằng Word hoặc Explorer. Người vào qua Share không bị ứng dụng này kiểm soát, nên phải đặt quyền Share/NTFS riêng.
- Máy chủ mở file bằng tài khoản Windows đang chạy nó. Tài khoản đó không vào được thư mục nào thì ứng dụng cũng không vào được.
- Ổ mạng như `H:` được lưu thành `\\server\share`.
- Xóa trong ứng dụng là xóa thật, không vào Thùng rác.
- Thay đổi từ Explorer, Word cũng được báo. Với ổ mạng, thư mục đang mở được quét lại mỗi 3 giây.
- Tìm trong nội dung và trợ lý AI chỉ đọc 500 file mới nhất.
- Chạy HTTP thì mật khẩu và tài liệu đi trong mạng không mã hóa. Có chứng chỉ thì chạy `python server.py --cert a.crt --key a.key`.

## File
| Đường dẫn | Nội dung |
|---|---|
| `Mo_May_Chu.pyw` | Bấm đúp để bật máy chủ và mở trang web |
| `Cai_Dat_File_Server.cmd` | Cài để chạy bằng SYSTEM từ lúc mở máy, xem `HUONG_DAN_FILE_SERVER.md` |
| `server.py`, `index.html` | Chương trình |
| `DocuHub_Mo_File.cs` | Mã nguồn của DocuHub Mở File, máy chủ tự biên dịch khi có người tải |
| `data\config.json` | Tài khoản (mật khẩu đã băm), phân quyền, thư mục, API key. Cần sao lưu và không chia sẻ |
| `data\activity.log` | Ai làm gì, lúc nào, từ IP nào |
| `test_server.py` | Kiểm tra: `python test_server.py api`, `browser`, `link`, `start` hoặc `open` |

## Quên mật khẩu admin
Nhờ một quản trị viên khác đặt lại trong **Người dùng**. Nếu không còn ai: dừng máy chủ, mở cửa sổ lệnh ở thư mục này và chạy `python server.py --reset-admin`, rồi bật lại máy chủ. Mật khẩu mới nằm trong `data\MAT_KHAU_ADMIN_LAN_DAU.txt`. Tài khoản khác, phân quyền và thư mục giữ nguyên.

## Thư viện đi kèm
Nhúng sẵn trong `index.html`: PDF.js (Apache 2.0), docx-preview (Apache 2.0), JSZip (MIT).
