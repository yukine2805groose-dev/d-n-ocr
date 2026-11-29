"""Xu ly PDF bia sach: OCR, trich tu khoa KeyBERT, tim mot link Google moi trang."""

from __future__ import annotations

import argparse
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageEnhance, ImageFilter


ProgressCallback = Callable[[int, int, str], None]


@dataclass
class PageResult:
    page_number: int
    ocr_text: str
    keywords: list[str]
    link: str
    note: str = ""


def _prepare_page(page: fitz.Page) -> np.ndarray:
    """Render a PDF page clearly and apply gentle contrast/sharpening for OCR."""
    pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    image = ImageEnhance.Contrast(image).enhance(1.25)
    image = image.filter(ImageFilter.SHARPEN)
    return np.asarray(image)


def _make_ocr():
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise RuntimeError(
            "Chua cai PaddleOCR/PaddlePaddle. Hay lam theo phan cai dat trong README.md."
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


def _search_best_link(keywords: list[str], text: str) -> tuple[str, str]:
    if not keywords:
        return "", "Khong co du tu de tim kiem."

    try:
        from googlesearch import search
    except ImportError as exc:
        raise RuntimeError(
            "Chua cai googlesearch-python. Hay lam theo phan cai dat trong README.md."
        ) from exc

    # Keep the query short enough for Google, but preserve likely title and author phrases.
    query_parts: list[str] = []
    for keyword in keywords:
        normalized = re.sub(r"[^\w\s'-]", " ", keyword, flags=re.UNICODE).strip()
        if normalized and normalized.casefold() not in {p.casefold() for p in query_parts}:
            query_parts.append(normalized)
        if len(query_parts) == 5:
            break

    query = " ".join(query_parts)
    if len(query) < 4:
        query = re.sub(r"\s+", " ", text).strip()[:180]
    if not query:
        return "", "Khong tao duoc cau truy van."

    try:
        # Google returns ranked URLs; the first one is used as the best candidate.
        results = list(search(
            query,
            num_results=5,
            lang="vi",
            region="vn",
            sleep_interval=2,
            timeout=15,
            advanced=True,
        ))
        if not results:
            return "", f"Google khong tra ve ket qua cho: {query}"

        # Google gives up to five candidates. Compare their visible titles and snippets
        # with the extracted phrases, while retaining Google's rank as a small signal.
        query_terms = _normalized_terms(" ".join(keywords[:5]))
        if query_terms:
            def relevance(item) -> float:
                title_terms = _normalized_terms(getattr(item, "title", ""))
                description_terms = _normalized_terms(getattr(item, "description", ""))
                url_terms = _normalized_terms(getattr(item, "url", ""))
                title_score = len(query_terms & title_terms) / len(query_terms)
                description_score = len(query_terms & description_terms) / len(query_terms)
                url_score = len(query_terms & url_terms) / len(query_terms)
                rank_bonus = 1 / (results.index(item) + 1)
                return 0.60 * title_score + 0.25 * description_score + 0.10 * url_score + 0.05 * rank_bonus

            best = max(results, key=relevance)
        else:
            best = results[0]
        link = getattr(best, "url", "")
        if not link:
            return "", f"Google khong tra ve ket qua cho: {query}"
        return link, query
    except Exception as exc:  # network blocks/rate limits should not stop the other pages
        return "", f"Tim kiem loi ({type(exc).__name__}): {query}"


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
) -> list[PageResult]:
    """Process each PDF page independently and save one best Google link per page."""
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
    results: list[PageResult] = []
    total = document.page_count

    try:
        for index, page in enumerate(document, start=1):
            if progress_callback:
                progress_callback(index, total, f"Trang {index}/{total}: dang nhan dang chu")
            text = _ocr_page(ocr, _prepare_page(page))

            if text.strip():
                keywords, keyword_model = _extract_keywords(text, keyword_model)
                link, search_info = _search_best_link(keywords, text)
                note = "" if link else search_info
            else:
                keywords, link = [], ""
                note = "OCR khong nhan ra chu tren trang nay."

            results.append(PageResult(index, text, keywords, link, note))
            # Respect Google's rate limits between individual cover searches.
            if index < total:
                time.sleep(1)

    finally:
        document.close()

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(format_results(results), encoding="utf-8")
    return results


def format_results(results: list[PageResult]) -> str:
    lines = ["KET QUA TIM KIEM SACH", "=" * 32, ""]
    for result in results:
        lines.append(f"Trang {result.page_number}: {result.link or 'Khong tim thay link'}")
        if result.note:
            lines.append(f"Ghi chu: {result.note}")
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
