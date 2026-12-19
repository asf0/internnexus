"""PDF and text extraction for uploaded resumes.

This module is what the PDF parser child process imports (``spawn`` imports
the module that defines the worker function). It must stay free of FastAPI,
SQLAlchemy and settings imports: pulling those in made every upload start a
~120 MB process before it parsed a single page.
"""

from __future__ import annotations

import io
import logging
import multiprocessing
from typing import BinaryIO

logger = logging.getLogger(__name__)

# Resource limits for PDF parsing to prevent crafted-file exhaustion.
MAX_PDF_PAGES = 50
# Far above any real resume (a dense 10-page CV is ~40k characters).
MAX_EXTRACTED_TEXT_LENGTH = 200_000
# Address-space ceiling for the parser child. Compressed streams in a small
# PDF can expand enormously (a 700 KB file inflating to 700 MB was measured);
# without a ceiling one upload could exhaust the backend container's 512 MB
# and get the API process OOM-killed. A normal resume peaks around 70 MB.
PDF_WORKER_ADDRESS_SPACE_BYTES = 300 * 1024 * 1024
EXTRACTED_TEXT_TOO_LONG = "Extracted text is too long"
PDF_EXTRACTION_ERROR = "Could not extract text from PDF. Please upload a text-based PDF or TXT file."


class ResumeProcessingError(Exception):
    """Raised when resume parsing or crypto operations fail."""


def _limit_worker_memory() -> None:
    """Cap this (child) process's address space; a no-op where unsupported."""
    try:
        import resource

        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = PDF_WORKER_ADDRESS_SPACE_BYTES
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    except (ImportError, OSError, ValueError):
        logger.warning("Could not apply the PDF parser memory limit", exc_info=True)


def decode_text_bytes(file_content: bytes) -> str:
    return file_content.decode("utf-8", errors="ignore").strip()


def checked_extracted_text(text: str) -> str:
    if len(text) > MAX_EXTRACTED_TEXT_LENGTH:
        raise ResumeProcessingError(EXTRACTED_TEXT_TOO_LONG)
    return text


def _extract_with_pypdf(file_obj: BinaryIO, errors: list[str]) -> str | None:
    try:
        from pypdf import PdfReader

        file_obj.seek(0)
        reader = PdfReader(file_obj)
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ResumeProcessingError(f"PDF has too many pages (max {MAX_PDF_PAGES})")
        text_parts = [(page.extract_text() or "") for page in reader.pages]
        text = "\n".join(text_parts).strip()
        if text:
            return checked_extracted_text(text)
    except ResumeProcessingError:
        raise
    except Exception as exc:  # noqa: BLE001  # any pypdf failure falls through to next parser
        logger.debug("pypdf failed to extract resume text", exc_info=exc)
        errors.append("pypdf parser failed")
    return None


def _extract_with_pdfminer(file_obj: BinaryIO, errors: list[str]) -> str | None:
    try:
        from pdfminer.high_level import extract_text as pdfminer_extract

        file_obj.seek(0)
        pdf_bytes = file_obj.read()
        text = (pdfminer_extract(io.BytesIO(pdf_bytes), maxpages=MAX_PDF_PAGES) or "").strip()
        if text:
            return checked_extracted_text(text)
    except ResumeProcessingError:
        raise
    except ImportError:
        errors.append("pdfminer: not installed")
    except Exception as exc:  # noqa: BLE001  # any pdfminer failure falls through to next parser
        logger.debug("pdfminer failed to extract resume text", exc_info=exc)
        errors.append("pdfminer parser failed")
    return None


def _extract_with_text_fallback(file_obj: BinaryIO, errors: list[str]) -> str | None:
    try:
        file_obj.seek(0)
        content = file_obj.read()
        if isinstance(content, bytes) and content.lstrip().startswith(b"%PDF"):
            # Decoding raw PDF bytes yields object syntax, not resume text.
            errors.append("no extractable text")
            return None
        if isinstance(content, bytes):
            decoded = decode_text_bytes(content)
            printable = "".join(c for c in decoded if c.isprintable() or c in "\n\r\t ")
            if len(printable.strip()) > 100:
                return checked_extracted_text(printable.strip())
    except ResumeProcessingError:
        raise
    except Exception as exc:  # noqa: BLE001  # any text fallback failure is recorded for the final error
        logger.debug("text fallback failed to extract resume text", exc_info=exc)
        errors.append("text fallback failed")
    return None


def extract_text_from_pdf(file_obj: BinaryIO) -> str:
    errors: list[str] = []

    for extractor in (_extract_with_pypdf, _extract_with_pdfminer, _extract_with_text_fallback):
        text = extractor(file_obj, errors)
        if text:
            return text

    raise ResumeProcessingError(
        "Could not extract text from PDF. " + ("; ".join(errors) if errors else "Unknown parser error")
    )


def pdf_parse_worker(file_content: bytes, result_queue: multiprocessing.Queue) -> None:
    """Child-process entry point: parse one PDF and put (status, payload) on the queue."""
    _limit_worker_memory()
    try:
        text = extract_text_from_pdf(io.BytesIO(file_content))
    except MemoryError:
        # The address-space ceiling was hit: a decompression bomb or a
        # pathological file. Report it like any other unparseable PDF.
        result_queue.put(("resume_error", PDF_EXTRACTION_ERROR))
        return
    except ResumeProcessingError as exc:
        result_queue.put(("resume_error", str(exc)))
    except Exception:  # noqa: BLE001  # raw parser errors are intentionally hidden from clients
        logger.exception("Unexpected PDF parser worker failure")
        result_queue.put(("error", PDF_EXTRACTION_ERROR))
    else:
        result_queue.put(("ok", text))
