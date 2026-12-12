<p align="center"><img src="logo.png" width="196" alt="EpubCrawler"></p>

# EpubCrawler

Tải truyện từ website thành sách EPUB để đọc ngoại tuyến. Bạn chọn truyện trong tiện ích Edge, đọc thử một chương rồi quyết định có tải cả bộ hay không. [Thư viện trên máy](http://localhost:5000/dashboard) cho phép theo dõi tiến trình, đọc và chỉnh sửa sách.

## Bắt đầu với bản Windows 2.0

1. Thoát phiên bản chạy bằng Python nếu đang mở. Chạy **EpubCrawler-Setup-2.0.0.exe** trong thư mục `dist` của bản đã đóng gói. Máy cần có Edge hoặc Chrome.
2. Mở **EpubCrawler** từ Start. Trang [Thiết lập](http://localhost:5000/setup) có nút sao chép đường dẫn tiện ích. Mở `edge://extensions` hoặc `chrome://extensions` **trong cửa sổ tải truyện**, bật chế độ nhà phát triển, bấm **Load unpacked** rồi chọn thư mục vừa sao chép. Nếu đang dùng bản tiện ích cũ thì tắt bản đó để tránh hai nút nổi.
3. Ghim biểu tượng con vịt, mở mục lục và [tải truyện đầu tiên](#tải-truyện-đầu-tiên). Bạn cũng có thể bấm **Nhập EPUB** trên [thư viện](http://localhost:5000/dashboard) để mở sách sẵn có, không cần AI.
4. Đóng tab vẫn giữ ứng dụng chạy. Bấm chuột phải biểu tượng con vịt trong khay hệ thống để xem tiến trình, mở thư mục sách hoặc thoát.

Bản cài Windows lưu thư viện riêng trong `%LOCALAPPDATA%\EpubCrawler`. Bản mã nguồn mặc định lưu trong thư mục dự án. Để dùng chung, đặt biến môi trường `WEBTOEPUB_DATA_DIR` trỏ tới thư mục chứa `history.sqlite3` trước khi mở ứng dụng. Chỉ chạy một bản tại một thời điểm.

Trong **Cài đặt và cập nhật**, bạn có thể bật tự kiểm tra phiên bản khi khởi động. Sau khi có bản phát hành GitHub kèm bộ cài Windows và mã SHA-256 hợp lệ, bấm tải để xác minh rồi thoát ứng dụng và tự mở bộ cài. Ứng dụng không tự chạy file vừa tải.

## Chạy từ mã nguồn trên Windows

Bạn cần Microsoft Edge và [Python](https://www.python.org/downloads/windows/) 3.11 hoặc 3.12. Nếu tải dự án dạng ZIP, hãy giải nén trước.

1. Mở thư mục có file `server.py`. Gõ `powershell` vào thanh địa chỉ của File Explorer và nhấn Enter.
2. Chạy lần lượt các lệnh sau. Chờ mỗi lệnh hoàn tất trước khi chạy lệnh tiếp theo.

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m playwright install chromium
   ```

3. Nhấp đúp **start_chrome_cdp.bat**. Dù tên file có chữ Chrome, chương trình sẽ mở **Edge** với hồ sơ riêng và khởi động dịch vụ tải trên máy. Giữ cửa sổ Edge này và dịch vụ chạy trong lúc tải.
4. Trong **cửa sổ Edge vừa mở**, vào `edge://extensions`, bật **Chế độ nhà phát triển** (Developer mode), chọn **Tải tiện ích đã giải nén** (Load unpacked) và chọn thư mục **extension** chứa `manifest.json`.
5. Ghim **EpubCrawler** lên thanh công cụ. Mở [Thư viện truyện](http://localhost:5000/dashboard) để kiểm tra. Lần đầu thư viện sẽ trống.

## Tải truyện đầu tiên

1. **Chọn truyện.** Mở trang liệt kê các chương, bấm biểu tượng con vịt → **Bắt đầu tải truyện** → **Lấy địa chỉ tab đang mở**.
2. **Chọn mục lục và nội dung.** Vào **Thiết lập bằng AI**, chọn ChatGPT hoặc Gemini rồi bấm **Kiểm tra kết nối**. Nếu cần, đăng nhập trong cửa sổ Edge riêng và kiểm tra lại.
   - Khi đang ở **mục lục**, bấm **Phân tích mục lục đang mở**. Kiểm tra tên sách, tác giả và bìa nếu AI tìm được.
   - Mở **một chương có nội dung** của cùng truyện rồi bấm **Phân tích chương đang mở**.
   - Bấm **Tiếp tục kiểm tra và đọc thử**. Xem tổng số chương, chương đầu, chương cuối và ngoại truyện. Nếu số lượng bất thường, chỉnh lại vùng chọn trước khi tải.
3. **Đọc thử.** Bấm **Tạo bản đọc thử đầy đủ**. Kiểm tra tiêu đề, chữ, ảnh và phần cuối chương. Đóng bản đọc thử rồi tích **Tôi đã xem bản đọc thử và nội dung đúng** nếu kết quả đạt yêu cầu.
4. **Tải sách.** Bấm **Tải toàn bộ chương**. Trang tiến trình tự mở. Bạn có thể đọc các chương đã lưu, dừng tải hoặc thử lại các chương bị bỏ qua. Khi hoàn tất, tải file EPUB hoặc chọn **Đọc EPUB** trong thư viện.

> Khi dùng AI, tiện ích gửi bản tóm tắt trang đang phân tích cho dịch vụ bạn chọn. Nếu muốn tự chọn hoặc không muốn gửi dữ liệu cho AI, dùng **Chọn tay (hỗ trợ)**.

### Chọn bằng chuột hoặc sửa kết quả AI

- Trên mục lục, bấm **Chọn danh sách chương**, chọn vùng bao quanh tất cả các cột rồi bấm vài chương mẫu. Chọn thêm mẫu ngoại truyện nếu có.
- Trong một chương, bấm **Chọn phần nội dung truyện** rồi chọn vùng chữ. Chọn riêng tiêu đề nếu nó nằm bên ngoài. Dùng **Bỏ phần thừa** cho từng vùng quảng cáo, nút chia sẻ hoặc nội dung thừa.
- Chọn **Quay lại các bước tải truyện** → **Tìm và kiểm tra các chương** (không cần quay lại trang mục lục nếu địa chỉ mục lục đã được lưu sẵn; chỉ bấm **Lấy địa chỉ tab đang mở** khi muốn đổi sang truyện khác). Đọc thử lại sau mỗi lần sửa.

### Chỉ tải một chương

Sau khi thiết lập vùng nội dung, mở chương cần tải. Trong **Tải truyện → Tùy chọn nâng cao và tải chương lẻ**, chọn **Lấy địa chỉ chương đang mở** rồi **Chỉ tải chương ở địa chỉ trên**.

## Đọc và sửa sách

Sau khi lưu bản chỉnh sửa, các nút **Đọc EPUB**, **Đọc chương** và **Tải file** dùng nội dung đã sửa. EPUB được tạo lại khi cần theo phiên bản đã lưu. Quay lại tab đọc để nhận bản cập nhật. **Xuất EPUB mới** vẫn tạo thêm một phiên bản trong lịch sử.

- **Nhập EPUB** lưu một bản sao vào thư viện. Giới hạn mỗi tệp là 50 MiB, tối đa 200 MiB sau giải nén và 5.000 mục. Sách mã hóa, cấu trúc hỏng hoặc chứa khai báo XML không được hỗ trợ có thể bị từ chối.
- **Kiểm tra chất lượng** hiển thị chương ngắn, liên kết hoặc nội dung trùng và các mục cần xem lại. Với sách nhập, báo cáo còn kiểm tra ảnh bị thiếu. Đây là gợi ý để bạn xem lại, các chương ngắn không tự bị xóa.
- Trong **Đọc EPUB**, chọn **Xuất TXT** để lấy văn bản hoặc **Xuất PDF** và chọn **Lưu dưới dạng PDF** trong hộp thoại in. Sách dài, nhiều ảnh có thể cần thêm bộ nhớ khi in. Chế độ tối được dùng chung giữa thư viện, trang tiến trình và trình đọc.

Trong [thư viện](http://localhost:5000/dashboard), mỗi truyện có lịch sử tải và đọc thử riêng. Chọn **Chỉnh sửa sách** để đổi bìa, tên, tác giả, sửa chữ, thêm ảnh hoặc sắp xếp lại chương.

Để xóa dòng lặp, mở **Dọn chữ lặp**, nhập đoạn cần bỏ và chọn phạm vi. Nếu dòng này đứng riêng, dùng chế độ khớp cả dòng để tránh xóa nhầm chữ trong câu. Xem các ví dụ trước và sau rồi mới áp dụng. Công cụ này chỉ xử lý chữ, không xóa dấu đã nằm trong ảnh.

Bản nháp tự lưu. **Xuất EPUB mới** tạo một bản riêng và giữ nguyên sách gốc.

## Hàng đợi và tiếp tục tải (v1.1)

- Các lượt tải toàn bộ chạy lần lượt trong hàng đợi. Ở bước 4, bấm **Chuẩn bị truyện khác để thêm vào hàng đợi**. Mở mục lục tiếp theo và làm lại từ bước 1. Hủy lượt chờ trong thư viện nếu cần.
- Nếu lượt tải bị dừng hoặc gián đoạn, vào bảng điều khiển hoặc thư viện và chọn **Tiếp tục tải**. Chương đã lưu được dùng lại, nên chỉ các chương còn thiếu mới được tải.
- Để cập nhật sách đã tải xong, chọn **Cập nhật chương mới** để quét lại mục lục bằng thiết lập đã lưu. Các URL chương mới sẽ được tải thành một phiên bản sách mới; những phiên bản sách trước vẫn được giữ nguyên.
- Với sách đã chỉnh sửa, chương mới được thêm ở cuối bản nháp để giữ thứ tự bạn đã sắp xếp. Sau khi khởi động lại, các lượt chờ cũng cần bấm **Tiếp tục tải**. Bạn có thể cần đăng nhập lại trên Edge.

## Khi gặp vấn đề

| Hiện tượng | Cách xử lý |
| --- | --- |
| Không thấy biểu tượng con vịt | Kiểm tra tiện ích đã được cài trong đúng cửa sổ Edge riêng. Sau khi cập nhật, vào `edge://extensions` bấm tải lại tiện ích rồi làm mới trang truyện. |
| Không kết nối được | Mở lại dịch vụ nếu đã tắt. Kiểm tra [thư viện](http://localhost:5000/dashboard) rồi vào **Kết nối → Kiểm tra kết nối lại**. |
| Thiếu chương hoặc lặp trang đầu | Kiểm tra vùng chọn và phân trang của website. Giới hạn **0** cho phép quét tất cả trang mục lục tìm được. |
| Trang có chữ nhưng bản đọc thử trống | Kiểm tra vùng nội dung và vùng đã loại bỏ. Nếu trang tải chữ chậm, thử bật **Dùng trình duyệt để đọc nội dung tải bằng JavaScript** trong tùy chọn nâng cao. |
| Máy chậm khi tải | Vào **Kết nối → Kết nối trình duyệt (nâng cao)** và giảm số tab tải đồng thời xuống 1 hoặc 2. |
| Dịch vụ bị tắt giữa chừng | Mở lại thư viện và chọn lượt tải cũ. **Xuất lại từ chương đã lưu** chỉ dùng các chương thành công. Lượt tải bị ngắt không tự chạy tiếp. |

## Dữ liệu và quyền riêng tư

- Chỉ tải nội dung bạn có quyền sao chép. Đăng nhập website trong cửa sổ Edge riêng nếu cần. Chỉ sử dụng dịch vụ trên máy hoặc mạng tin cậy, tránh công khai cổng 5000 và 9222.
- Trước khi chuyển máy, tắt dịch vụ rồi sao lưu `history.sqlite3`, `checkpoints/`, `output/`, `edits/`, `logs/` và `sites_config.json`. Cấu hình website được ghi vào thư mục dữ liệu. Nếu chưa có, ứng dụng sẽ đọc cấu hình mẫu đi kèm.

## Chạy từ mã nguồn trên macOS và Linux

Cài Python 3.11 hoặc 3.12 và trình duyệt Edge, Chrome hoặc Chromium. Chạy các lệnh sau từ thư mục dự án trong Terminal.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-desktop.txt
.venv/bin/python desktop.py
```

Mở [Thiết lập](http://localhost:5000/setup) để cài tiện ích như trên Windows. Nếu ứng dụng không tìm thấy trình duyệt, đặt `EPUBCRAWLER_BROWSER` trỏ đến tệp thực thi. Với Linux không hỗ trợ khay hệ thống, giữ Terminal mở và dùng Ctrl+C để thoát. Luồng mã nguồn này chưa được xác minh trên máy macOS hoặc Linux thực.

<details>
<summary>Dành cho người phát triển</summary>

Đóng gói trên Windows bằng Python và Inno Setup 6. Chạy các lệnh sau sau khi đã tạo môi trường ảo.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
.\.venv\Scripts\python.exe build_desktop.py
```

Thư mục ứng dụng và bộ cài nằm trong `dist/`. Khi không có Inno Setup, lệnh chỉ tạo thư mục ứng dụng. Để kiểm tra riêng bản đóng gói, dùng `--self-test` với `WEBTOEPUB_DATA_DIR` trỏ đến thư mục trống.

Chạy riêng dịch vụ hoặc xem các tùy chọn dòng lệnh trong PowerShell.

```powershell
.\.venv\Scripts\python.exe server.py
.\.venv\Scripts\python.exe web_to_epub.py --help
```

Kiểm thử thư viện, trình sửa sách và luồng tiện ích với dữ liệu mô phỏng.

```powershell
.\.venv\Scripts\python.exe -B -m unittest test_queue test_draft_update test_book_editor test_editor_api test_library test_content_validation test_text_encoding test_import_api test_updater
.\.venv\Scripts\python.exe -B test_guided_ui.py
```

</details>
