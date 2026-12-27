from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import multiprocessing
import re
from collections.abc import Iterator
from contextlib import contextmanager
from queue import Empty
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import HTTPException, UploadFile

from app.infra.config import get_settings
from app.services.users.query_embedding import QueryEmbeddingService
from app.services.users.pdf_extract import (
    EXTRACTED_TEXT_TOO_LONG as _EXTRACTED_TEXT_TOO_LONG,
    MAX_PDF_PAGES as _MAX_PDF_PAGES,
    PDF_EXTRACTION_ERROR as _PDF_EXTRACTION_ERROR,
    ResumeProcessingError,
    checked_extracted_text as _checked_extracted_text,
    decode_text_bytes as _decode_text_bytes,
    extract_text_from_pdf,
    pdf_parse_worker as _pdf_parse_worker,
)

__all__ = ["ResumeProcessingError", "extract_text_from_pdf"]

_WHITESPACE_RE = re.compile(r"\s+")
logger = logging.getLogger(__name__)

_PDF_PARSE_TIMEOUT_SECONDS = 10.0
_PDF_WORKER_SHUTDOWN_SECONDS = 1.0
# One parser process at a time: with the child's memory ceiling this keeps the
# worst case inside the container limit. Uploads are rare and take ~1 s.
_MAX_CONCURRENT_PDF_PARSES = 1
_PDF_SLOT_WAIT_SECONDS = 20.0
_PDF_PARSER_BUSY = "The server is busy processing other resumes. Please try again in a moment."
_pdf_slots: asyncio.Semaphore | None = None
_RESUME_IN_PROGRESS = "Your previous resume is still being processed. Please try again in a moment."
_users_processing: set[UUID] = set()
# Strong references: the event loop keeps only weak ones to running tasks.
_worker_cleanups: set[asyncio.Task[None]] = set()
MAX_RESUME_FILE_BYTES = 10 * 1024 * 1024
_CANNOT_DECRYPT_EMPTY_RESUME_TEXT = "Cannot decrypt empty resume text"
_FAILED_TO_DECRYPT_STORED_RESUME_TEXT = "Failed to decrypt stored resume text"
_RESUME_TEXT_IS_EMPTY = "Resume text is empty"

_SAFE_RESUME_PROCESSING_MESSAGES = {
    "Cannot encrypt empty resume text",
    _CANNOT_DECRYPT_EMPTY_RESUME_TEXT,
    _FAILED_TO_DECRYPT_STORED_RESUME_TEXT,
    _RESUME_TEXT_IS_EMPTY,
    "Invalid PDF file header",
    "Only PDF and TXT files are accepted",
    f"PDF has too many pages (max {_MAX_PDF_PAGES})",
    _EXTRACTED_TEXT_TOO_LONG,
    "PDF parsing timed out",
    _PDF_PARSER_BUSY,
    "File too large (max 10MB)",
}


async def read_resume_upload(file: UploadFile) -> bytes:
    """Read at most the supported resume size plus one sentinel byte."""
    content = await file.read(MAX_RESUME_FILE_BYTES + 1)
    if len(content) > MAX_RESUME_FILE_BYTES:
        raise ResumeProcessingError("File too large (max 10MB)")
    return content


class ResumeParserBusyError(ResumeProcessingError):
    """No parser slot came free in time: the server's condition, not the file's."""

    def __init__(self) -> None:
        super().__init__(_PDF_PARSER_BUSY)


class ResumeInProgressError(ResumeProcessingError):
    """This user already has a resume being read and parsed."""

    def __init__(self) -> None:
        super().__init__(_RESUME_IN_PROGRESS)


@contextmanager
def resume_processing_slot(user_id: UUID) -> Iterator[None]:
    """Allow one resume per user at a time through reading and parsing.

    Parsing has a single slot for the whole server; without this, one user
    sending several files could keep it from everyone else. Enter it before
    reading the upload into memory, so a refused file never is.
    """
    if user_id in _users_processing:
        raise ResumeInProgressError
    _users_processing.add(user_id)
    try:
        yield
    finally:
        _users_processing.discard(user_id)


def resume_rejection(error: ResumeProcessingError) -> HTTPException:
    """The HTTP error for a resume that could not be processed, with a user-safe message."""
    if isinstance(error, ResumeParserBusyError):
        return HTTPException(status_code=503, detail=_PDF_PARSER_BUSY, headers={"Retry-After": "20"})
    if isinstance(error, ResumeInProgressError):
        return HTTPException(status_code=429, detail=_RESUME_IN_PROGRESS, headers={"Retry-After": "10"})
    return HTTPException(status_code=400, detail=resume_processing_client_message(error))


def resume_processing_client_message(error: ResumeProcessingError) -> str:
    """Return a user-safe message for a resume processing failure."""
    message = str(error)
    if message in _SAFE_RESUME_PROCESSING_MESSAGES:
        return message
    if message.startswith("Could not extract text from PDF."):
        return _PDF_EXTRACTION_ERROR
    return "Could not process resume. Please upload a valid PDF or TXT file."


def _dedicated_fernet() -> Fernet:
    settings = get_settings()
    if not settings.resume_encryption_key:
        raise ResumeProcessingError("RESUME_ENCRYPTION_KEY is required for resume encryption")
    return Fernet(settings.resume_encryption_key.encode())


def _legacy_fernet() -> Fernet:
    settings = get_settings()
    key_material = hashlib.sha256(settings.auth_secret.encode("utf-8")).digest()
    legacy_key = base64.urlsafe_b64encode(key_material)
    return Fernet(legacy_key)


def _decryption_fernet() -> MultiFernet:
    """Every key a stored resume may be encrypted under, newest first.

    Previous dedicated keys are included so that replacing
    RESUME_ENCRYPTION_KEY does not orphan existing rows: without them a key
    change made every stored resume undecryptable, with nothing left in the
    configuration that could read it. The current key is optional here so a
    deployment that has lost it can still read (and re-encrypt) older blobs.
    """
    settings = get_settings()
    fernets: list[Fernet] = []
    if settings.resume_encryption_key:
        fernets.append(Fernet(settings.resume_encryption_key.encode()))
    fernets.extend(Fernet(key.encode()) for key in settings.previous_resume_encryption_keys)
    if settings.auth_secret:
        # Never derive the legacy key from an empty secret: that key would be
        # the same for every deployment.
        fernets.append(_legacy_fernet())
    if not fernets:
        raise ResumeProcessingError("No resume decryption key is configured")
    return MultiFernet(fernets)


def encrypt_resume_text(plaintext: str) -> str:
    if not plaintext:
        raise ResumeProcessingError("Cannot encrypt empty resume text")
    token = _dedicated_fernet().encrypt(plaintext.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_resume_text(ciphertext: str) -> str:
    if not ciphertext:
        raise ResumeProcessingError(_CANNOT_DECRYPT_EMPTY_RESUME_TEXT)
    try:
        plaintext = _decryption_fernet().decrypt(ciphertext.encode("utf-8"))
    except InvalidToken as exc:
        raise ResumeProcessingError(_FAILED_TO_DECRYPT_STORED_RESUME_TEXT) from exc
    return plaintext.decode("utf-8")


def decrypt_resume_text_dedicated(ciphertext: str) -> str:
    """Decrypt using only the dedicated key for post-rotation verification."""
    if not ciphertext:
        raise ResumeProcessingError(_CANNOT_DECRYPT_EMPTY_RESUME_TEXT)
    try:
        plaintext = _dedicated_fernet().decrypt(ciphertext.encode("utf-8"))
    except InvalidToken as exc:
        raise ResumeProcessingError(_FAILED_TO_DECRYPT_STORED_RESUME_TEXT) from exc
    return plaintext.decode("utf-8")


def normalize_resume_text(text: str) -> str:
    normalized = _WHITESPACE_RE.sub(" ", text).strip()
    return normalized


def compute_hash(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _terminate_worker(process) -> None:
    process.terminate()
    process.join(_PDF_WORKER_SHUTDOWN_SECONDS)
    if process.is_alive() and hasattr(process, "kill"):
        process.kill()
        process.join(_PDF_WORKER_SHUTDOWN_SECONDS)


async def _extract_text_from_pdf_with_budget(file_content: bytes) -> str:
    """Extract PDF text in a child process so parser timeouts are enforceable.

    The result is read from the queue *before* joining the child: a child that
    puts a large payload on the pipe blocks until the parent drains it, so
    joining first would deadlock on any resume over the pipe buffer size.
    ``spawn`` avoids forking a multi-threaded asyncio process.
    """
    slots = _pdf_parse_slots()
    try:
        await asyncio.wait_for(slots.acquire(), timeout=_PDF_SLOT_WAIT_SECONDS)
    except TimeoutError as exc:
        raise ResumeParserBusyError from exc
    try:
        return await _run_pdf_worker(file_content)
    finally:
        slots.release()


def _pdf_parse_slots() -> asyncio.Semaphore:
    """Limit concurrent parser processes (created lazily, inside the running loop).

    Each child is a separate Python process; an unbounded burst of uploads
    could exhaust the container's memory before any single parse finished.
    """
    global _pdf_slots
    if _pdf_slots is None:
        _pdf_slots = asyncio.Semaphore(_MAX_CONCURRENT_PDF_PARSES)
    return _pdf_slots


async def _run_pdf_worker(file_content: bytes) -> str:
    context = multiprocessing.get_context("spawn")
    result_queue = context.Queue(maxsize=1)
    process = context.Process(target=_pdf_parse_worker, args=(file_content, result_queue))
    # start() writes the whole file to the child's pipe and so blocks until the
    # new interpreter reads it; in a thread, that no longer stalls the event loop.
    starting = asyncio.create_task(asyncio.to_thread(process.start))

    try:
        await asyncio.shield(starting)
        try:
            status, payload = await asyncio.to_thread(
                result_queue.get, True, _PDF_PARSE_TIMEOUT_SECONDS
            )
        except Empty as exc:
            if process.is_alive():
                raise ResumeProcessingError("PDF parsing timed out") from exc
            raise ResumeProcessingError(_PDF_EXTRACTION_ERROR) from exc

        await asyncio.to_thread(process.join, _PDF_WORKER_SHUTDOWN_SECONDS)
        if status == "ok":
            return str(payload)
        raise ResumeProcessingError(str(payload))
    finally:
        # Its own task: a request cancelled again while cleaning up must still
        # not leave the child running.
        cleanup = asyncio.create_task(_stop_pdf_worker(starting, process, result_queue))
        _worker_cleanups.add(cleanup)
        cleanup.add_done_callback(_worker_cleanups.discard)
        await asyncio.shield(cleanup)


async def _stop_pdf_worker(starting: asyncio.Task[None], process, result_queue) -> None:
    """End the child, waiting first for a start that is still under way in its thread."""
    await asyncio.wait({starting})
    if process.is_alive():
        await asyncio.to_thread(_terminate_worker, process)
    result_queue.close()
    result_queue.join_thread()


async def extract_resume_text(file_name: str, file_content: bytes) -> str:
    lower = file_name.lower()
    if lower.endswith(".txt"):
        text = _decode_text_bytes(file_content)
        if not text:
            raise ResumeProcessingError(_RESUME_TEXT_IS_EMPTY)
        return _checked_extracted_text(text)

    if lower.endswith(".pdf"):
        if not file_content.startswith(b"%PDF"):
            raise ResumeProcessingError("Invalid PDF file header")
        text = await _extract_text_from_pdf_with_budget(file_content)
        if not text:
            raise ResumeProcessingError(_RESUME_TEXT_IS_EMPTY)
        return text

    raise ResumeProcessingError("Only PDF and TXT files are accepted")


async def parse_uploaded_resume(
    user_id: UUID,
    file: UploadFile,
    filename: str,
    *,
    empty_detail: str = "Resume text is empty",
) -> tuple[str, str]:
    """Read, extract, hash, and normalize an uploaded resume within the user's processing slot."""
    try:
        with resume_processing_slot(user_id):
            file_content = await read_resume_upload(file)
            extracted_text = await extract_resume_text(filename, file_content)
    except ResumeProcessingError as exc:
        logger.info("Resume upload rejected for user %s: %s", user_id, exc)
        raise resume_rejection(exc) from exc

    normalized_text = normalize_resume_text(extracted_text)
    if not normalized_text:
        raise HTTPException(status_code=400, detail=empty_detail)
    return normalized_text, hashlib.sha256(file_content).hexdigest()


async def embed_resume_text(text: str) -> list[float]:
    """Generate a query embedding for resume text, mapping provider and empty-vector errors to 503."""
    try:
        embedder = QueryEmbeddingService()
        embedding = await embedder.embed(text)
    except Exception as exc:  # noqa: BLE001  # embedding provider failures are surfaced as 503 to the client
        logger.exception("Failed to generate embedding for uploaded resume")
        raise HTTPException(
            status_code=503,
            detail="Embedding service unavailable. Please try again later.",
        ) from exc
    if not embedding:
        raise HTTPException(
            status_code=503,
            detail="Embedding service returned an empty vector",
        )
    return embedding
