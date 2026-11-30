"""Giao dien Streamlit cho ung dung tim sach tu anh bia trong PDF."""

from pathlib import Path

import streamlit as st

from manguon import format_results, process_image, process_pdf


st.set_page_config(
    page_title="Tìm sách từ bìa",
    page_icon="📚",
    layout="centered",
)

st.title("📚 Tìm sách từ ảnh bìa")
st.write(
    "Tải một ảnh bìa hoặc PDF lên. Ứng dụng nhận dạng chữ, trích từ khóa và "
    "tìm một link phù hợp nhất cho từng bìa bằng Bing."
)

with st.sidebar:
    st.header("Cách dùng")
    st.markdown(
        "1. Chọn một ảnh bìa hoặc PDF.\n"
        "2. Nhấn **Bắt đầu tìm sách**.\n"
        "3. Tải `ket_qua.txt` sau khi chạy xong."
    )
    st.caption("PDF được chia theo lưới 3 cột × 2 hàng; ảnh riêng được xử lý như một bìa.")

uploaded_file = st.file_uploader(
    "Chọn ảnh bìa hoặc PDF",
    type=["pdf", "jpg", "jpeg", "png", "webp"],
)

if uploaded_file is not None:
    file_suffix = Path(uploaded_file.name).suffix.lower()
    is_pdf = file_suffix == ".pdf"
    st.info(f"Đã chọn: {uploaded_file.name} ({uploaded_file.size / 1024:.0f} KB)")

    if st.button("Bắt đầu tìm sách", type="primary"):
        progress_bar = st.progress(0, text="Đang chuẩn bị...")
        status = st.empty()

        def update_progress(current: int, total: int, message: str) -> None:
            progress_bar.progress(current / total, text=message)
            status.write(message)

        try:
            with st.spinner("Đang xử lý ảnh. Lần chạy đầu có thể cần tải mô hình OCR."):
                process = process_pdf if is_pdf else process_image
                results = process(uploaded_file.getvalue(), Path("ket_qua.txt"), update_progress)

            links_found = sum(bool(item.link) for item in results)
            st.success(f"Hoàn tất: tìm được {links_found}/{len(results)} link.")
            st.dataframe(
                [
                    {
                        "Bìa": item.cover_number,
                        "Trang PDF": item.page_number if item.page_number is not None else "—",
                        "Vị trí": (
                            f"Hàng {item.row}, cột {item.column}"
                            if item.row is not None else "Ảnh riêng"
                        ),
                        "Link sách": item.link,
                        "Ghi chú": item.note,
                    }
                    for item in results
                ],
                hide_index=True,
                width="stretch",
                column_config={
                    "Link sách": st.column_config.LinkColumn("Link sách", display_text="Mở kết quả")
                },
            )

            result_text = format_results(results)
            st.download_button(
                "Tải kết quả ket_qua.txt",
                data=result_text.encode("utf-8"),
                file_name="ket_qua.txt",
                mime="text/plain; charset=utf-8",
            )
            st.caption("Bản kết quả cũng được lưu trong thư mục dự án dưới tên ket_qua.txt.")
        except Exception as exc:
            st.error(f"Không xử lý được PDF: {exc}")
else:
    st.caption("Bạn có thể tải một ảnh bìa riêng hoặc PDF `anh.pdf` lên để tìm sách.")
