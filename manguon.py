"""Xu ly PDF bia sach: tach bia, OCR, trich tu khoa va tim link web."""

from __future__ import annotations

import argparse
import base64
import io
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import parse_qs, urlparse

import pymupdf as fitz
import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps


ProgressCallback = Callable[[int, int, str], None]


@dataclass
class CoverResult:
    cover_number: int
    page_number: int | None
    row: int | None
    column: int | None
    ocr_text: str
    keywords: list[str]
    link: str
    search_results: list[dict[str, str]]
    note: str = ""


def _prepare_page(page: fitz.Page) -> np.ndarray:
    """Render a PDF page clearly and apply gentle contrast/sharpening for OCR."""
    pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    image = ImageEnhance.Contrast(image).enhance(1.25)
    image = image.filter(ImageFilter.SHARPEN)
    return np.asarray(image)


def _prepare_uploaded_image(image_bytes: bytes) -> np.ndarray:
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(image_bytes))).convert("RGB")
    except Exception as exc:
        raise ValueError("Khong doc duoc anh. Hay thu file JPG, PNG hoac WEBP khac.") from exc
    image = ImageEnhance.Contrast(image).enhance(1.25).filter(ImageFilter.SHARPEN)
    return np.asarray(image)


def _split_page_covers(image: np.ndarray) -> list[tuple[int, int, np.ndarray]]:
    """Split this project's 3-column by 2-row cover sheet into six crops."""
    height, width = image.shape[:2]
    rows, columns = 2, 3
    covers: list[tuple[int, int, np.ndarray]] = []

    for row in range(rows):
        y0, y1 = round(row * height / rows), round((row + 1) * height / rows)
        cell_height = y1 - y0
        pad_y = max(2, round(cell_height * 0.012))
        for column in range(columns):
            x0, x1 = round(column * width / columns), round((column + 1) * width / columns)
            cell_width = x1 - x0
            pad_x = max(2, round(cell_width * 0.012))
            crop = image[y0 + pad_y:y1 - pad_y, x0 + pad_x:x1 - pad_x]
            covers.append((row + 1, column + 1, np.ascontiguousarray(crop)))

    return covers


def _make_ocr():
    try:
        # On Windows, Paddle and PyTorch ship native DLLs with overlapping
        # dependencies. Load PyTorch first because KeyBERT uses it later.
        import torch  # noqa: F401
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise RuntimeError(
            "Chua cai PyTorch/PaddleOCR/PaddlePaddle. Hay lam theo phan cai dat trong README.md."
        ) from exc

    # paddleocr 2.x API. Vietnamese model recognizes Latin text, including English.
    # Angle classification helps with sideways/rotated text on photographed covers.
    return PaddleOCR(lang="vi", use_angle_cls=True, show_log=False)


def _read_ocr_result(raw: object) -> list[str]:
    """Normalize PaddleOCR 2.x result to a list of recognized text lines."""
    lines: list[str] = []
    if not raw:
        return lines

    # A single page usually looks like: [[box, ("text", confidence)], ...].
    candidates: Iterable[object] = raw if isinstance(raw, (list, tuple)) else []
    for item in candidates:
        if not isinstance(item, (list, tuple)):
            continue
        # Some PaddleOCR builds wrap all lines in one extra list.
        if len(item) == 2 and isinstance(item[1], (list, tuple)):
            recognized = item[1]
            if recognized and isinstance(recognized[0], str):
                text = recognized[0].strip()
                if text:
                    lines.append(text)
                continue
        for subitem in item:
            if isinstance(subitem, (list, tuple)) and len(subitem) >= 2:
                recognized = subitem[1]
                if isinstance(recognized, (list, tuple)) and recognized:
                    text = str(recognized[0]).strip()
                    if text and text.lower() != "none":
                        lines.append(text)
    return lines


def _ocr_page(ocr, image: np.ndarray) -> str:
    lines = _read_ocr_result(ocr.ocr(image, cls=True))
    best_text = "\n".join(lines)
    # A sideways photo may put the title at 90 degrees. Retry only when the first
    # pass found very little text so normal pages do not pay the extra OCR cost.
    if len(re.sub(r"\s", "", best_text)) < 24:
        for turns in (1, 3):
            rotated = np.ascontiguousarray(np.rot90(image, k=turns))
            candidate = "\n".join(_read_ocr_result(ocr.ocr(rotated, cls=True)))
            if len(re.sub(r"\s", "", candidate)) > len(re.sub(r"\s", "", best_text)):
                best_text = candidate
    return best_text


def _extract_keywords(text: str, model=None) -> tuple[list[str], object]:
    clean_text = re.sub(r"\s+", " ", text).strip()
    if not clean_text:
        return [], model

    try:
        from keybert import KeyBERT
    except ImportError as exc:
        raise RuntimeError("Chua cai KeyBERT. Hay lam theo phan cai dat trong README.md.") from exc

    if model is None:
        # Multilingual model is selected because the covers contain Vietnamese and English.
        model = KeyBERT(model="paraphrase-multilingual-MiniLM-L12-v2")

    extracted = model.extract_keywords(
        clean_text,
        keyphrase_ngram_range=(1, 3),
        stop_words=None,
        top_n=8,
        use_mmr=True,
        diversity=0.35,
    )
    keywords = [phrase.strip() for phrase, _score in extracted if phrase.strip()]
    return keywords, model


def _search_best_link(
    keywords: list[str], text: str
) -> tuple[str, str, list[dict[str, str]]]:
    if not keywords:
        return "", "Khong co du tu de tim kiem.", []

    try:
        import requests
        from bs4 import BeautifulSoup
    except ImportError as exc:
        raise RuntimeError("Chua cai requests/beautifulsoup4. Hay lam theo README.md.") from exc

    # Keep the query short while preserving likely title and author phrases.
    query_parts: list[str] = []
    seen_query_terms: set[str] = set()
    for keyword in keywords:
        normalized = re.sub(r"[^\w\s'-]", " ", keyword, flags=re.UNICODE).strip()
        for token in normalized.split():
            if token.casefold() not in seen_query_terms:
                query_parts.append(token)
                seen_query_terms.add(token.casefold())
            if len(query_parts) >= 6:
                break
        if len(query_parts) >= 6:
            break

    query = " ".join(query_parts)
    if len(query) < 4:
        query = re.sub(r"\s+", " ", text).strip()[:180]
    if not query:
        return "", "Khong tao duoc cau truy van.", []

    try:
        response = requests.get(
            "https://www.bing.com/search",
            params={"q": query, "setlang": "vi-VN", "cc": "VN"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        results = []
        for block in soup.select("li.b_algo")[:5]:
            anchor = block.select_one("h2 a[href]")
            if not anchor:
                continue
            snippet = block.select_one(".b_caption p") or block.select_one("p")
            results.append({
                "title": anchor.get_text(" ", strip=True),
                "href": _unwrap_bing_url(anchor["href"]),
                "body": snippet.get_text(" ", strip=True) if snippet else "",
            })
        if not results:
            return "", f"Bing khong tra ve ket qua cho: {query}", []

        # Compare the five Bing result titles/snippets against extracted phrases.
        query_terms = _normalized_terms(" ".join(keywords[:5]))
        if query_terms:
            def relevance(item: dict, rank: int) -> float:
                title_terms = _normalized_terms(item.get("title", ""))
                description_terms = _normalized_terms(item.get("body", ""))
                url_terms = _normalized_terms(item.get("href", ""))
                title_score = len(query_terms & title_terms) / len(query_terms)
                description_score = len(query_terms & description_terms) / len(query_terms)
                url_score = len(query_terms & url_terms) / len(query_terms)
                rank_bonus = 1 / rank
                return 0.60 * title_score + 0.25 * description_score + 0.10 * url_score + 0.05 * rank_bonus

            ranked = []
            for rank, item in enumerate(results, start=1):
                title_terms = _normalized_terms(item.get("title", ""))
                description_terms = _normalized_terms(item.get("body", ""))
                title_matches = len(query_terms & title_terms)
                all_matches = len(query_terms & (title_terms | description_terms))
                # A single generic word (for example "light" or "home") is not
                # enough evidence that a result identifies the photographed book.
                if title_matches < 2 and all_matches < 3:
                    continue
                ranked.append((relevance(item, rank), item))

            if not ranked:
                return "", f"Bing co ket qua nhung khong khop tu khoa: {query}", results
            _best_score, best = max(ranked, key=lambda pair: pair[0])
        else:
            best = results[0]
        link = best.get("href", "")
        if not link:
            return "", f"Bing khong tra ve link cho: {query}", results
        return link, query, results
    except Exception as exc:  # network blocks/rate limits should not stop the other pages
        details = re.sub(r"\s+", " ", str(exc)).strip()[:180]
        return "", f"Loi tim kiem ({type(exc).__name__}): {details} | Query: {query}", []


def _unwrap_bing_url(url: str) -> str:
    """Decode Bing's tracked redirect URL when it contains an encoded target."""
    parsed = urlparse(url)
    encoded = parse_qs(parsed.query).get("u", [""])[0]
    if encoded.startswith("a1"):
        try:
            padding = "=" * (-len(encoded[2:]) % 4)
            return base64.urlsafe_b64decode(encoded[2:] + padding).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            pass
    return url


def _normalized_terms(value: str) -> set[str]:
    ascii_text = "".join(
        char for char in unicodedata.normalize("NFD", value.casefold())
        if unicodedata.category(char) != "Mn"
    )
    stop_words = {
        "the", "and", "for", "with", "from", "this", "that", "book", "books",
        "cua", "va", "la", "nhung", "mot", "cho", "trong", "ve", "sach",
    }
    return {
        token for token in re.findall(r"[a-z0-9]+", ascii_text)
        if len(token) > 1 and token not in stop_words
    }


def process_pdf(
    pdf_bytes: bytes,
    output_path: str | Path = "ket_qua.txt",
    progress_callback: ProgressCallback | None = None,
) -> list[CoverResult]:
    """Process six covers per page and save OCR, keywords, and Bing results."""
    if not pdf_bytes:
        raise ValueError("File PDF dang rong.")

    try:
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise ValueError("Khong mo duoc PDF. Hay kiem tra file co bi hong khong.") from exc

    if document.page_count == 0:
        raise ValueError("PDF khong co trang nao.")

    ocr = _make_ocr()
    keyword_model = None
    results: list[CoverResult] = []
    total = document.page_count * 6

    try:
        for page_number, page in enumerate(document, start=1):
            page_image = _prepare_page(page)
            for row, column, cover_image in _split_page_covers(page_image):
                cover_number = len(results) + 1
                if progress_callback:
                    progress_callback(
                        cover_number,
                        total,
                        f"Bia {cover_number}/{total} (trang {page_number}, hang {row}, cot {column}): OCR va tim kiem",
                    )
                text = _ocr_page(ocr, cover_image)

                if text.strip():
                    keywords, keyword_model = _extract_keywords(text, keyword_model)
                    link, search_info, search_results = _search_best_link(keywords, text)
                    note = "" if link else search_info
                else:
                    keywords, link, search_results = [], "", []
                    note = "OCR khong nhan ra chu tren bia nay."

                results.append(CoverResult(cover_number, page_number, row, column, text, keywords, link, search_results, note))
                # Space out searches to reduce rate limiting by the provider.
                if cover_number < total:
                    time.sleep(1)

    finally:
        document.close()

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(format_results(results), encoding="utf-8")
    return results


def process_image(
    image_bytes: bytes,
    output_path: str | Path = "ket_qua.txt",
    progress_callback: ProgressCallback | None = None,
) -> list[CoverResult]:
    """Process one uploaded cover and save OCR, keywords, and Bing results."""
    if not image_bytes:
        raise ValueError("File anh dang rong.")

    image = _prepare_uploaded_image(image_bytes)
    if progress_callback:
        progress_callback(1, 1, "Anh 1/1: OCR va tim kiem")

    ocr = _make_ocr()
    text = _ocr_page(ocr, image)
    if text.strip():
        keywords, _keyword_model = _extract_keywords(text)
        link, search_info, search_results = _search_best_link(keywords, text)
        note = "" if link else search_info
    else:
        keywords, link, search_results = [], "", []
        note = "OCR khong nhan ra chu tren anh nay."

    results = [CoverResult(1, None, None, None, text, keywords, link, search_results, note)]
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(format_results(results), encoding="utf-8")
    return results


def format_results(results: list[CoverResult]) -> str:
    lines = ["KẾT QUẢ TÌM KIẾM SÁCH", "=" * 32, ""]
    for result in results:
        if result.page_number is None:
            location = "anh tai rieng"
        else:
            location = (
                f"trang {result.page_number}, hang {result.row}, cot {result.column}"
            )
        lines.append(f"Bìa {result.cover_number:02d} ({location})")
        lines.append("Văn bản OCR:")
        lines.append(result.ocr_text.strip() or "(Không nhận dạng được chữ)")
        lines.append("Từ khóa KeyBERT: " + (", ".join(result.keywords) if result.keywords else "(không có)"))
        lines.append("Link phù hợp nhất: " + (result.link or "(chưa chọn được link phù hợp)"))
        lines.append("Các link Bing tìm được:")
        if result.search_results:
            for index, candidate in enumerate(result.search_results, start=1):
                title = candidate.get("title", "") or "(không có tiêu đề)"
                href = candidate.get("href", "")
                body = candidate.get("body", "")
                lines.append(f"{index}. {title}\n   {href}")
                if body:
                    lines.append(f"   {body}")
        else:
            lines.append("(Không nhận được link kết quả từ Bing)")
        if result.note:
            lines.append(f"Ghi chú: {result.note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Tim link sach tu cac bia trong PDF.")
    parser.add_argument("pdf", nargs="?", default="anh.pdf", help="Duong dan PDF (mac dinh: anh.pdf)")
    parser.add_argument("--output", default="ket_qua.txt", help="File ket qua (mac dinh: ket_qua.txt)")
    args = parser.parse_args()

    source = Path(args.pdf)
    if not source.is_file():
        print(f"Khong tim thay file: {source}", file=sys.stderr)
        return 2

    try:
        results = process_pdf(
            source.read_bytes(),
            args.output,
            lambda current, total, message: print(f"[{current}/{total}] {message}"),
        )
    except Exception as exc:
        print(f"Loi: {exc}", file=sys.stderr)
        return 1

    found = sum(bool(item.link) for item in results)
    print(f"Hoan tat: tim duoc {found}/{len(results)} link. Ket qua: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
