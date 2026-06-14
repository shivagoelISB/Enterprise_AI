"""PDF text and image extraction with OCR fallback.

Extracts text directly from each page via pypdf, then runs pytesseract OCR
(ara+eng) on embedded images for pages with insufficient digital text.

Key fixes vs the original:
- CMYK and other non-RGB images are converted to RGB before OCR (was silently
  failing for CMYK-compressed PDFs containing Arabic content).
- Pages where direct text extraction yields fewer than MIN_TEXT_CHARS characters
  (image-heavy / scanned pages) always trigger OCR on their embedded images,
  even if some low-quality digital text was present.
"""

import io
import logging
from dataclasses import dataclass
from typing import List

import pypdf
from PIL import Image

logger = logging.getLogger(__name__)

# Pages with fewer extracted chars than this trigger mandatory OCR
_MIN_TEXT_CHARS = 50

try:
    import pytesseract
    _OCR_AVAILABLE = True
except Exception:
    _OCR_AVAILABLE = False
    logger.warning("pytesseract not available — OCR on embedded images will be skipped.")


@dataclass
class DocumentChunk:
    doc_id: str       # MinIO object name
    chunk_id: str     # unique identifier for this chunk
    page_num: int     # 0-based page index
    text: str
    source: str       # "text" | "ocr"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _split_text(text: str, chunk_size: int, overlap: int) -> List[str]:
    """Split text into word-based chunks with overlap."""
    words = text.split()
    if not words:
        return []
    chunks: List[str] = []
    start = 0
    while start < len(words):
        end = min(start + chunk_size, len(words))
        chunks.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start += chunk_size - overlap
    return chunks


def _to_rgb(image: Image.Image) -> Image.Image:
    """Convert any PIL image mode to RGB so pytesseract can process it.

    CMYK, RGBA, P (palette), LA, and other modes all need normalisation.
    Without this, pytesseract silently fails or raises on non-RGB/L inputs.
    """
    if image.mode in ("RGB", "L"):
        return image
    if image.mode == "CMYK":
        # CMYK → RGB via a plain paste (no ICC profile needed for OCR purposes)
        rgb = Image.new("RGB", image.size, (255, 255, 255))
        rgb.paste(image)
        return rgb
    return image.convert("RGB")


def _images_from_page(page: pypdf.PageObject) -> List[Image.Image]:
    """Extract all decodable images from a PDF page as RGB PIL images."""
    images: List[Image.Image] = []
    try:
        for img_obj in page.images:
            try:
                raw = Image.open(io.BytesIO(img_obj.data))
                images.append(_to_rgb(raw))
            except Exception as exc:
                logger.debug("Could not decode image from page: %s", exc)
    except Exception as exc:
        logger.debug("Could not iterate page images: %s", exc)
    return images


def _ocr_images(
    images: List[Image.Image],
    doc_id: str,
    page_num: int,
    chunk_size: int,
    overlap: int,
) -> List[DocumentChunk]:
    """Run pytesseract (ara+eng) on a list of RGB images and return chunks."""
    chunks: List[DocumentChunk] = []
    for img_idx, image in enumerate(images):
        try:
            ocr_text = pytesseract.image_to_string(image, lang="ara+eng").strip()
            if ocr_text:
                for idx, segment in enumerate(_split_text(ocr_text, chunk_size, overlap)):
                    chunks.append(DocumentChunk(
                        doc_id=doc_id,
                        chunk_id=f"{doc_id}::p{page_num}::ocr{img_idx}_{idx}",
                        page_num=page_num,
                        text=segment,
                        source="ocr",
                    ))
        except Exception as exc:
            logger.debug("OCR failed for image %d on page %d: %s", img_idx, page_num, exc)
    return chunks


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_chunks_from_pdf(
    pdf_bytes: bytes,
    doc_id: str,
    chunk_size: int = 500,
    overlap: int = 50,
) -> List[DocumentChunk]:
    """Return all text + OCR chunks extracted from a PDF byte string.

    Strategy per page:
      1. Direct text extraction via pypdf.
      2. If the page yielded fewer than _MIN_TEXT_CHARS characters (scanned /
         image-based page), run OCR on every embedded image on that page.
         This covers both fully-image PDFs and hybrid PDFs where some pages
         are scanned and others are digital.

    Args:
        pdf_bytes:  Raw PDF content.
        doc_id:     Document identifier (e.g. MinIO object name).
        chunk_size: Words per chunk.
        overlap:    Words shared between consecutive chunks.

    Returns:
        List of DocumentChunk objects ready for embedding and indexing.
    """
    chunks: List[DocumentChunk] = []
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))

    text_pages, ocr_pages = 0, 0

    for page_num, page in enumerate(reader.pages):
        raw_text = (page.extract_text() or "").strip()
        has_enough_text = len(raw_text) >= _MIN_TEXT_CHARS

        # Always add digital text chunks when present
        if raw_text:
            for idx, segment in enumerate(_split_text(raw_text, chunk_size, overlap)):
                chunks.append(DocumentChunk(
                    doc_id=doc_id,
                    chunk_id=f"{doc_id}::p{page_num}::t{idx}",
                    page_num=page_num,
                    text=segment,
                    source="text",
                ))
            text_pages += 1

        # Run OCR when the page is image-heavy or has too little digital text
        if _OCR_AVAILABLE and not has_enough_text:
            images = _images_from_page(page)
            if images:
                ocr_chunks = _ocr_images(images, doc_id, page_num, chunk_size, overlap)
                if ocr_chunks:
                    chunks.extend(ocr_chunks)
                    ocr_pages += 1

    logger.info(
        "Extracted %d chunks from '%s' (%d pages: %d text, %d OCR)",
        len(chunks), doc_id, len(reader.pages), text_pages, ocr_pages,
    )
    return chunks
