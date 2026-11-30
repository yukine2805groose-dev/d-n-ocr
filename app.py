"""Giao dien Streamlit cho ung dung tim sach tu anh bia trong PDF."""

from pathlib import Path

import streamlit as st

from manguon import format_results, process_pdf


st.set_page_config(
    page_title="Tìm sách từ bìa",
    page_icon="📚",
    layout="centered",
)

st.title("📚 Tìm sách từ ảnh bìa")
st.write(
    "Tải PDF chứa các bìa sách lên. Ứng dụng nhận dạng chữ, trích từ khóa và "
    "tìm một link phù hợp nhất cho từng bìa bằng Bing/DuckDuckGo."
)

with st.sidebar:
    st.header("Cách dùng")
    st.markdown(
        "1. Chọn file PDF.\n"
        "2. Nhấn **Bắt đầu tìm sách**.\n"
        "3. Tải `ket_qua.txt` sau khi chạy xong."
    )
    st.caption("PDF đầu vào được chia theo lưới 3 cột × 2 hàng; mỗi ô là một bìa sách.")

uploaded_pdf = st.file_uploader("Chọn PDF bìa sách", type=["pdf"])

if uploaded_pdf is not None:
    st.info(f"Đã chọn: {uploaded_pdf.name} ({uploaded_pdf.size / 1024:.0f} KB)")

    if st.button("Bắt đầu tìm sách", type="primary", disabled=uploaded_pdf is None):
        progress_bar = st.progress(0, text="Đang chuẩn bị...")
        status = st.empty()

        def update_progress(current: int, total: int, message: str) -> None:
            progress_bar.progress(current / total, text=message)
            status.write(message)

        try:
            with st.spinner("Đang xử lý từng bìa. Lần chạy đầu có thể cần tải mô hình OCR."):
                results = process_pdf(
                    uploaded_pdf.getvalue(),
                    Path("ket_qua.txt"),
                    update_progress,
                )

            links_found = sum(bool(item.link) for item in results)
            st.success(f"Hoàn tất: tìm được {links_found}/{len(results)} link.")
            st.dataframe(
                [
                    {
                        "Bìa": item.cover_number,
                        "Trang PDF": item.page_number,
                        "Vị trí": f"Hàng {item.row}, cột {item.column}",
                        "Link sách": item.link,
                        "Ghi chú": item.note,
                    }
                    for item in results
                ],
                hide_index=True,
                use_container_width=True,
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
    st.caption("PDF hiện có trong thư mục dự án là `anh.pdf`; bạn cũng có thể chọn file đó ở đây.")
