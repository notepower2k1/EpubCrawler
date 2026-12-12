<p align="center"><img src="logo.png" width="196" alt="EpubCrawler"></p>

# EpubCrawler

**EpubCrawler** giúp bạn tải truyện từ website về thành file sách **EPUB** gọn đẹp để đọc ngoại tuyến trên máy tính, điện thoại hoặc máy đọc sách (Kindle, Kobo, Boox). Mọi thao tác từ chọn chương, đọc thử đến chỉnh sửa và đọc sách đều diễn ra ngay trên máy của bạn, không cần biết lập trình.

- **Dùng AI tự nhận diện mục lục & nội dung** (ChatGPT hoặc Gemini) — hoặc chọn trực tiếp bằng chuột.
- **Đọc thử trước khi tải** để chắc chắn đúng nội dung, không dính quảng cáo.
- **Thư viện, trình đọc & chỉnh sửa sách ngay trên máy** (sửa chữ, dọn chữ lặp, đổi bìa, xuất TXT/PDF).
- **Tải nhiều bộ theo hàng đợi**, tự lưu từng chương, dừng/tải tiếp hoặc cập nhật chương mới dễ dàng.

![Thư viện truyện EpubCrawler](docs/images/04-library.png)

**Đi nhanh đến mục cần xem:** [Cài đặt trên Windows](#cài-đặt-trên-windows-chỉ-làm-1-lần) · [Tải bộ truyện đầu tiên](#tải-bộ-truyện-đầu-tiên) · [Đọc sách, chỉnh sửa và nhập EPUB](#đọc-sách-chỉnh-sửa-và-nhập-epub) · [Mẹo dùng hằng ngày](#mẹo-dùng-hằng-ngày) · [Xử lý nhanh khi gặp sự cố](#xử-lý-nhanh-khi-gặp-sự-cố) · [Giấy phép & Miễn trừ trách nhiệm](#giấy-phép--tuyên-bố-miễn-trừ-trách-nhiệm)

---

## Cài đặt trên Windows (chỉ làm 1 lần)

1. **Cài ứng dụng:** Tải và chạy `EpubCrawler-Setup-2.0.1.exe`. Nếu bạn đang mở bản cũ thì bấm chuột phải vào biểu tượng con vịt ở khay hệ thống (góc dưới bên phải màn hình) chọn **Thoát EpubCrawler** trước. Máy cần có sẵn **Microsoft Edge** hoặc **Google Chrome**.
2. **Mở EpubCrawler:** Mở **EpubCrawler** từ Start Menu (hoặc biểu tượng trên màn hình nền). Trang **Thiết lập** và cửa sổ trình duyệt tải truyện riêng sẽ tự động mở ra.
3. **Gắn tiện ích con vịt (chỉ làm 1 lần):**
   - Trên trang **Thiết lập**, bấm **Sao chép đường dẫn**.
   - Trong **cửa sổ trình duyệt tải truyện vừa mở**, gõ `edge://extensions` (nếu dùng Edge) hoặc `chrome://extensions` (nếu dùng Chrome) vào thanh địa chỉ.
   - Bật **Chế độ nhà phát triển** (Developer mode) → bấm **Load unpacked** (Tải tiện ích đã giải nén) → dán đường dẫn vừa sao chép và xác nhận.
   - Bấm biểu tượng mảnh ghép trên thanh công cụ trình duyệt để **ghim biểu tượng con vịt** lên thanh công cụ cho dễ bấm.
   - *(Nếu nâng cấp từ bản cũ, hãy vào lại trang tiện ích đó bấm tải lại tiện ích mới hoặc tắt bản cũ để tránh hiện hai nút nổi.)*

![Trang thiết lập lần đầu](docs/images/01-setup.png)

> **Mẹo:** Nếu bạn chỉ muốn **đọc hoặc sửa file `.epub` có sẵn** trên máy, chỉ cần bấm **+ Nhập EPUB** ngay trên trang [Thư viện](http://localhost:5000/dashboard), không cần cài tiện ích hay dùng AI.

---

## Tải bộ truyện đầu tiên

1. **Bước 1 — Chọn truyện:** Mở trang **mục lục** (danh sách các chương) của bộ truyện trong cửa sổ trình duyệt tải truyện → bấm biểu tượng con vịt → chọn **Bắt đầu tải truyện** → bấm **Lấy địa chỉ tab đang mở**.
2. **Bước 2 — Nhờ AI tìm danh sách và nội dung** *(mỗi website chỉ cần làm 1 lần)*:
   - Chuyển sang tab **Thiết lập bằng AI**, chọn **ChatGPT** hoặc **Gemini** rồi bấm **Kiểm tra lại dịch vụ** (nếu chưa đăng nhập, bấm **Mở AI để đăng nhập** trong cửa sổ riêng rồi kiểm tra lại).
   - Khi đang ở **trang mục lục**, bấm **Phân tích mục lục đang mở**. Kiểm tra tên truyện, tác giả và ảnh bìa nếu AI điền sẵn.
   - Mở **một chương bất kỳ** của truyện đó, đợi chữ hiện đủ rồi bấm **Phân tích chương đang mở**.
   - Bấm **Tiếp tục kiểm tra và đọc thử** *(không cần quay lại trang mục lục — tiện ích đã tự nhớ sẵn địa chỉ mục lục)*.

   ![Thiết lập truyện với AI](docs/images/02-ai-setup.png)

   > Khi dùng AI, tiện ích chỉ gửi một phần cấu trúc trang đang phân tích cho dịch vụ AI bạn chọn. Nếu không muốn gửi dữ liệu cho AI, hãy dùng tab **Chọn tay (hỗ trợ)**.

3. **Bước 3 — Kiểm tra số chương & đọc thử:** Xem tổng số chương, chương đầu, chương cuối và ngoại truyện (nếu có). Bấm **Tạo bản đọc thử đầy đủ** để đọc thử một chương hoàn chỉnh xem có sạch chữ và đủ ảnh không. Đóng cửa sổ đọc thử rồi tích **Tôi đã xem bản đọc thử và nội dung đúng**.

   ![Kiểm tra danh sách và xác nhận tải](docs/images/03-crawl-confirm.png)

4. **Bước 4 — Tải toàn bộ chương:** Bấm **Tải ... chương**. Trang tiến trình sẽ tự mở để bạn theo dõi từng chương đang được lưu về máy. Khi hoàn tất, bấm **Đọc EPUB** để đọc ngay hoặc **Tải file về máy** để chép sang điện thoại/máy đọc sách.

<details>
<summary>Chọn vùng bằng chuột (không cần AI) hoặc sửa kết quả AI</summary>

- **Trên trang mục lục:** Bấm **Chọn danh sách chương**, chọn vùng bao quanh các chương rồi bấm vài chương mẫu (chọn thêm mẫu ngoại truyện nếu có).
- **Trên một chương:** Bấm **Chọn phần nội dung truyện** rồi chọn vùng chữ. Chọn riêng tiêu đề nếu tiêu đề nằm bên ngoài vùng chữ; dùng **Bỏ phần thừa** để loại bỏ quảng cáo hoặc nút chia sẻ.
- **Kiểm tra lại:** Chọn **Quay lại các bước tải truyện** → **Tìm và kiểm tra các chương** (không cần quay lại trang mục lục nếu địa chỉ mục lục đã được lưu sẵn; chỉ bấm **Lấy địa chỉ tab đang mở** khi muốn đổi sang truyện khác). Đọc thử lại sau mỗi lần sửa.

</details>

<details>
<summary>Chỉ tải một chương lẻ</summary>

Sau khi đã thiết lập vùng nội dung cho website, hãy mở đúng chương bạn muốn lấy. Vào **Tải truyện → Tùy chọn nâng cao và tải chương lẻ** → bấm **Lấy địa chỉ chương đang mở** → bấm **Chỉ tải chương ở địa chỉ trên**.

</details>

---

## Đọc sách, chỉnh sửa và nhập EPUB

- **Đọc EPUB ngay trên máy:** Bấm **Đọc EPUB** trên thẻ sách trong [Thư viện](http://localhost:5000/dashboard). Bạn có thể tăng/giảm cỡ chữ, bật **Chế độ tối** (đồng bộ giữa thư viện, trang tiến trình và trình đọc), tự nhớ vị trí đang đọc dở, hoặc bấm **Xuất TXT** / **Xuất PDF** (chọn *Lưu dưới dạng PDF* trong hộp thoại in).

  ![Trình đọc EPUB tích hợp](docs/images/05-reader.png)

- **Chỉnh sửa sách & Dọn chữ lặp:** Chọn **Chỉnh sửa sách** để đổi ảnh bìa, sửa tên sách, tác giả, sửa trực tiếp từng chương, chèn ảnh hoặc sắp xếp lại thứ tự chương. Công cụ **Dọn chữ lặp** giúp xóa hoặc thay thế hàng loạt câu quảng cáo/chữ chèn (nên dùng chế độ khớp cả dòng và xem trước ví dụ trước khi áp dụng; không xóa được chữ đã dính vào hình ảnh).
  - Bản nháp **tự động lưu**. Sau khi lưu, các nút **Đọc EPUB**, **Đọc chương** và **Tải file** sẽ dùng ngay nội dung mới nhất (và tự làm mới khi bạn quay lại tab đọc).
  - Nếu bạn lỡ để lại lỗi khiến chưa xuất lại được EPUB (ví dụ thêm một chương trống hoặc bỏ chọn hết chương), ứng dụng sẽ **tạm khóa nút đọc/tải để tránh bạn đọc nhầm bản cũ** và báo rõ chỗ cần sửa.
  - Nút **Xuất EPUB mới** tạo thêm một phiên bản riêng trong lịch sử và vẫn giữ nguyên sách gốc.

  ![Trình chỉnh sửa sách](docs/images/06-editor.png)

- **Nhập EPUB có sẵn & Kiểm tra chất lượng:** Nút **+ Nhập EPUB** trên Thư viện lưu một bản sao vào thư viện để bạn đọc, kiểm tra chất lượng và chỉnh sửa (tối đa 50 MiB mỗi file, 200 MiB sau giải nén, 5.000 mục; không hỗ trợ sách khóa DRM hoặc lỗi cấu trúc). Mục **Kiểm tra chất lượng** gợi ý các chương quá ngắn, trùng nội dung hoặc thiếu ảnh để bạn tự rà soát (không tự ý xóa chương).

---

## Mẹo dùng hằng ngày

- **Tải nhiều truyện nối tiếp (Hàng đợi):** Trong khi một truyện đang tải, bạn có thể quay lại trình duyệt để chuẩn bị truyện tiếp theo và bấm tải — các truyện mới sẽ tự xếp vào hàng đợi và chạy lần lượt.
- **Tạm dừng & tải tiếp:** Khi mất mạng hoặc bấm dừng, các chương đã tải vẫn được giữ nguyên. Vào Thư viện bấm **Tiếp tục tải** để chỉ tải tiếp các chương còn thiếu.
- **Cập nhật chương mới:** Với truyện đang ra, bấm **Cập nhật chương mới** trên thẻ sách để quét lại mục lục và chỉ tải thêm các chương mới; nếu bạn đã chỉnh sửa bản nháp trước đó, chương mới sẽ được nối ở cuối để giữ nguyên phần bạn đã biên tập.
- **Cách tắt ứng dụng & kiểm tra cập nhật:** Đóng tab trình duyệt **không tắt** EpubCrawler — ứng dụng tiếp tục chạy ngầm để hoàn tất việc tải. Hãy nhìn góc dưới bên phải thanh taskbar (khay hệ thống, có thể nằm trong mũi tên `^`), **bấm chuột phải vào biểu tượng con vịt** để mở nhanh Thư viện, mở thư mục sách, mở Thiết lập, hoặc chọn **Thoát EpubCrawler**. Trong [Thiết lập](http://localhost:5000/setup), bạn có thể bật tự kiểm tra phiên bản mới từ GitHub; khi tải xong bộ cài có xác minh SHA-256, hãy **thoát EpubCrawler** trước khi mở bộ cài.

---

## Xử lý nhanh khi gặp sự cố

| Hiện tượng | Cách xử lý |
| --- | --- |
| **Không thấy biểu tượng con vịt** | Kiểm tra tiện ích đã được gắn trong đúng cửa sổ trình duyệt tải truyện (cửa sổ riêng mở bởi EpubCrawler), rồi bấm biểu tượng mảnh ghép để ghim lên thanh công cụ. Nếu vừa nâng cấp, vào `edge://extensions` (hoặc `chrome://extensions`) bấm tải lại tiện ích và làm mới trang truyện. |
| **Báo chưa kết nối dịch vụ** | Đảm bảo EpubCrawler vẫn đang chạy ở khay hệ thống (hoặc mở lại từ Start Menu). Kiểm tra trang [Thư viện](http://localhost:5000/dashboard), sau đó vào **Kết nối → Kiểm tra kết nối lại** trong tiện ích. |
| **Thiếu chương hoặc lặp lại trang đầu** | Kiểm tra lại vùng chọn danh sách chương và cách phân trang của website. Trong thiết lập phân trang, đặt giới hạn **0** để cho phép quét tất cả các trang mục lục tìm được. |
| **Bản đọc thử trống dù web vẫn hiện chữ** | Kiểm tra lại vùng nội dung và các vùng đã loại bỏ. Nếu trang tải chữ chậm bằng script, hãy bật **Dùng trình duyệt để đọc nội dung tải bằng JavaScript** trong phần tùy chọn nâng cao. |
| **Máy bị chậm khi tải** | Vào **Kết nối → Kết nối trình duyệt (nâng cao)** và giảm số tab tải đồng thời xuống **1** hoặc **2**. |
| **Không đọc hoặc tải được sau khi chỉnh sửa sách** | Mở lại **Chỉnh sửa sách** để xem thông báo lỗi — thường do còn chương rỗng chưa nhập chữ hoặc chưa chọn chương nào để xuất. Sửa xong, bản nháp tự lưu và nút đọc/tải sẽ mở lại. |
| **Cài bản cập nhật bị báo đang sử dụng / khóa file** | Chuột phải vào biểu tượng con vịt ở khay hệ thống và chọn **Thoát EpubCrawler** (đóng cả cửa sổ trình duyệt tải truyện nếu đang mở), sau đó chạy lại bộ cài. |
| **Dịch vụ bị tắt giữa chừng** | Mở lại EpubCrawler và vào Thư viện chọn **Tiếp tục tải** cho lượt tải bị ngắt (các lượt chờ cũ cũng cần bấm tiếp tục), hoặc chọn **Xuất lại từ chương đã lưu** để đóng sách với các chương đã tải xong. |

---

## Quyền riêng tư và sao lưu

- Chỉ tải nội dung bạn có quyền lưu trữ hoặc đọc cá nhân. Nếu website yêu cầu tài khoản, hãy đăng nhập ngay trong cửa sổ trình duyệt tải truyện riêng; không mở công khai ứng dụng ra mạng bên ngoài.
- Đường dẫn thư mục lưu toàn bộ sách, bản nháp và lịch sử được hiển thị sẵn ở mục **Dữ liệu của bạn** trên trang [Thiết lập](http://localhost:5000/setup). Trước khi sao lưu hoặc chuyển sang máy khác, nhớ bấm **Thoát EpubCrawler** ở khay hệ thống rồi copy cả thư mục đó.

---

## Giấy phép & Tuyên bố miễn trừ trách nhiệm

- **Chỉ phục vụ học tập, nghiên cứu (Phi thương mại):** Dự án được phát triển và chia sẻ chỉ với mục đích nghiên cứu kỹ thuật, học tập và sử dụng cá nhân phi thương mại. Nghiêm cấm mọi hành vi mua bán, thương mại hóa, kinh doanh dịch vụ hoặc khai thác vì mục đích sinh lợi khi chưa có sự đồng ý bằng văn bản của tác giả.
- **Tôn trọng bản quyền nội dung:** Công cụ không chứa hay cung cấp bất kỳ nội dung truyện nào. Người dùng tự chịu hoàn toàn trách nhiệm trong việc tuân thủ luật bản quyền, quyền sở hữu trí tuệ và điều khoản sử dụng của các trang web; chỉ lưu trữ nội dung bạn có quyền hợp pháp và không phát tán lại tác phẩm có bản quyền.
- **Miễn trừ trách nhiệm:** Phần mềm được cung cấp theo nguyên trạng (*"AS IS"*), không kèm bảo đảm nào. Tác giả không chịu trách nhiệm đối với mọi rủi ro pháp lý hoặc thiệt hại phát sinh từ việc sử dụng sai mục đích. Xem điều khoản đầy đủ trong tệp [LICENSE](LICENSE).

---

<details>
<summary>Dành cho người dùng nâng cao &amp; Lập trình viên</summary>

### Lưu trữ dữ liệu & Biến môi trường

- **Vị trí lưu mặc định:**
  - Bản cài đặt Windows: `%LOCALAPPDATA%\EpubCrawler`
  - Bản chạy từ mã nguồn: ngay trong thư mục gốc của dự án
- **Dùng chung thư mục dữ liệu:** Đặt biến môi trường `WEBTOEPUB_DATA_DIR` trỏ tới thư mục chứa dữ liệu trước khi khởi chạy ứng dụng. Chỉ chạy một phiên bản ứng dụng tại một thời điểm.
- **Cấu trúc tệp & thư mục dữ liệu:**
  - `history.sqlite3` — cơ sở dữ liệu lịch sử tải, đọc thử và hàng đợi
  - `checkpoints/` — dữ liệu chương đã tải để tiếp tục hoặc xuất lại
  - `output/` — tệp EPUB đầu ra và ảnh bìa
  - `edits/` — bản nháp chỉnh sửa sách
  - `logs/` — nhật ký hoạt động của dịch vụ
  - `sites_config.json` — cấu hình bộ chọn website do người dùng lưu (nếu chưa có, ứng dụng đọc cấu hình mẫu đi kèm)

### Giới hạn kỹ thuật, cổng mạng & bảo mật

- **Cổng cục bộ:** Dịch vụ web chạy tại cổng `5000` (`http://localhost:5000`) và trình duyệt điều khiển qua CDP dùng cổng `9222`. Chỉ sử dụng trên máy cá nhân hoặc mạng tin cậy, tránh công khai cổng `5000` và `9222`.
- **Giới hạn nhập EPUB:** Tối đa `50 MiB` mỗi tệp `.epub`, tối đa `200 MiB` sau khi giải nén và `5.000` mục bên trong archive. Sách mã hóa (DRM), cấu trúc hỏng hoặc chứa khai báo XML không được hỗ trợ sẽ bị từ chối.
- **Xuất PDF:** Sách rất dài hoặc nhiều ảnh có thể cần thêm bộ nhớ trình duyệt khi in ra PDF.
- **Cập nhật & xác minh SHA-256:** Khi kiểm tra bản phát hành GitHub có kèm bộ cài Windows và mã SHA-256 hợp lệ, ứng dụng tải về và xác minh SHA-256 trước khi cho phép mở bộ cài. Ứng dụng không tự chạy tệp vừa tải; cần thoát EpubCrawler trước khi cài.

### Chạy từ mã nguồn trên Windows

Yêu cầu Microsoft Edge và [Python](https://www.python.org/downloads/windows/) `3.11` hoặc `3.12`. Nếu tải dự án dạng ZIP, hãy giải nén trước.

1. Mở thư mục chứa `server.py`, gõ `powershell` vào thanh địa chỉ File Explorer và nhấn Enter.
2. Tạo môi trường ảo và cài đặt phụ thuộc:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m playwright install chromium
   ```

3. Nhấp đúp `start_chrome_cdp.bat` (dù tên tệp có chữ Chrome, script sẽ mở **Microsoft Edge** với hồ sơ riêng và khởi động dịch vụ tải trên máy; giữ cả cửa sổ Edge và dịch vụ chạy trong lúc tải).
4. Trong cửa sổ Edge vừa mở, vào `edge://extensions`, bật **Chế độ nhà phát triển** (Developer mode), chọn **Tải tiện ích đã giải nén** (Load unpacked) và trỏ vào thư mục `extension/` chứa `manifest.json`.
5. Ghim tiện ích lên thanh công cụ và mở [http://localhost:5000/dashboard](http://localhost:5000/dashboard) để kiểm tra.

### Chạy từ mã nguồn trên macOS và Linux

Cài Python `3.11` hoặc `3.12` và trình duyệt Edge, Chrome hoặc Chromium, sau đó chạy trong Terminal từ thư mục dự án:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-desktop.txt
.venv/bin/python desktop.py
```

- Mở [http://localhost:5000/setup](http://localhost:5000/setup) để gắn tiện ích tương tự Windows.
- Nếu ứng dụng không tự tìm thấy trình duyệt, đặt biến môi trường `EPUBCRAWLER_BROWSER` trỏ đến tệp thực thi của trình duyệt.
- Trên Linux không hỗ trợ khay hệ thống, giữ Terminal mở và nhấn `Ctrl+C` để thoát.
- *Lưu ý:* Luồng chạy từ mã nguồn này chưa được xác minh trên máy macOS hoặc Linux thực.

### Đóng gói (Windows), CLI & Kiểm thử

**Đóng gói bộ cài Windows** (yêu cầu Python và Inno Setup 6):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
.\.venv\Scripts\python.exe build_desktop.py
```

Thư mục ứng dụng và bộ cài được tạo trong `dist/`. Nếu máy không có Inno Setup, lệnh chỉ tạo thư mục ứng dụng. Để kiểm tra riêng bản đóng gói, chạy tệp thực thi với cờ `--self-test` và đặt `WEBTOEPUB_DATA_DIR` trỏ đến một thư mục trống.

**Chạy riêng dịch vụ hoặc CLI:**

```powershell
.\.venv\Scripts\python.exe server.py
.\.venv\Scripts\python.exe web_to_epub.py --help
```

**Chạy bộ kiểm thử tự động (dữ liệu mô phỏng):**

```powershell
.\.venv\Scripts\python.exe -B -m unittest test_queue test_draft_update test_book_editor test_editor_api test_library test_content_validation test_text_encoding test_import_api test_updater
.\.venv\Scripts\python.exe -B test_guided_ui.py
```

</details>
