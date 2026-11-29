# Tìm sách từ bìa trong PDF

Ứng dụng Python xử lý mỗi trang PDF như một bìa sách riêng:

1. Render trang PDF thành ảnh rõ hơn.
2. Dùng PaddleOCR nhận dạng chữ tiếng Việt và tiếng Anh; phân loại góc và thử xoay trang khi OCR nhận được quá ít chữ.
3. Dùng KeyBERT với mô hình đa ngôn ngữ để rút các cụm từ khóa.
4. Tìm tối đa 5 kết quả Google, rồi chọn link có tiêu đề và mô tả khớp từ khóa nhất; thứ hạng Google cũng được tính đến.
5. Lưu một link theo số trang vào `ket_qua.txt`.

## Yêu cầu

- Windows 64-bit và Python 3.10 64-bit.
- Kết nối Internet ổn định khi cài thư viện và khi chạy tìm kiếm. Lần đầu chạy, PaddleOCR và KeyBERT sẽ tải mô hình học sâu về máy; cần đủ dung lượng trống và có thể phải chờ lâu.
- Đồ án chạy trên CPU; 30 trang có thể mất vài phút. Google có thể giới hạn tần suất truy vấn.

## Cài đặt trên Windows PowerShell

Mở terminal tại thư mục đồ án và chạy:

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version
python -c "import struct; print(struct.calcsize('P') * 8)"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Hai dòng kiểm tra cần hiện Python 3.10.x và `64`. Nếu không đúng, dừng tại đây và tạo lại `.venv` bằng Python 3.10 64-bit.

Nếu PowerShell không cho kích hoạt môi trường ảo, có thể bỏ qua bước Activate và gọi trực tiếp Python trong `.venv`:

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -c "import struct; print(struct.calcsize('P') * 8)"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Nếu bước cài `paddlepaddle` báo lỗi, cài bản CPU từ kho chính thức rồi cài lại các gói còn lại:

```powershell
.\.venv\Scripts\python.exe -m pip install paddlepaddle==2.6.2 -i https://www.paddlepaddle.org.cn/packages/stable/cpu/
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Chạy giao diện

Tại thư mục dự án:

```powershell
streamlit run app.py
```

Trình duyệt sẽ mở giao diện. Chọn `anh.pdf` (hoặc một PDF khác), nhấn **Bắt đầu tìm sách**, rồi tải `ket_qua.txt`.

## Chạy bằng terminal

`manguon.py` mặc định đọc `anh.pdf` và ghi `ket_qua.txt`:

```powershell
python manguon.py
```

Có thể truyền PDF và tên file đầu ra khác:

```powershell
python manguon.py "anh.pdf" --output "ket_qua.txt"
```

## Cách đọc kết quả và giới hạn

Mỗi dòng trong `ket_qua.txt` gắn một link với số trang tương ứng. Ứng dụng so khớp từ khóa với tiêu đề và mô tả của tối đa 5 kết quả Google. Google có thể giới hạn truy vấn; OCR cũng có thể nhầm chữ nếu bìa quá mờ, nhỏ hoặc chụp nghiêng nhiều. Mô hình PaddleOCR được dùng theo yêu cầu đồ án, nhưng chất lượng nhận dấu tiếng Việt có thể thay đổi theo ảnh và mô hình; hãy mở link để xác nhận đúng tên sách. Xoay trang 90/270 độ được thử lại khi lượt OCR đầu tiên nhận ra quá ít chữ.

File `ket_qua.txt` được tạo tự động khi xử lý xong. Các gói thư viện và mô hình được cài đặt hoặc tải riêng, không nằm trong các file của dự án. PDF `anh.pdf` là dữ liệu đầu vào cục bộ và không được đưa vào Git; khi clone dự án, hãy tải PDF lên giao diện hoặc cung cấp đường dẫn PDF khi chạy terminal.
