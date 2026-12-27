from __future__ import annotations

import base64
import hashlib
import io
import sys
import time
from types import SimpleNamespace
from types import ModuleType
from unittest.mock import AsyncMock

from cryptography.fernet import Fernet
import pytest

import app.services.users.resume as resume_service
from app.services.users.resume import (
    ResumeProcessingError,
    decrypt_resume_text,
    decrypt_resume_text_dedicated,
    encrypt_resume_text,
    extract_resume_text,
    extract_text_from_pdf,
    read_resume_upload,
    resume_processing_client_message,
)


def test_resume_encryption_writes_with_dedicated_key(monkeypatch: pytest.MonkeyPatch) -> None:
    key = Fernet.generate_key()
    settings = SimpleNamespace(resume_encryption_key=key.decode(), auth_secret="legacy-secret", previous_resume_encryption_keys=[])
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)

    ciphertext = encrypt_resume_text("resume text")

    assert decrypt_resume_text_dedicated(ciphertext) == "resume text"
    assert decrypt_resume_text(ciphertext) == "resume text"


def test_resume_decryption_retains_legacy_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    key = Fernet.generate_key()
    auth_secret = "legacy-secret"
    settings = SimpleNamespace(
        resume_encryption_key=key.decode(), auth_secret=auth_secret, previous_resume_encryption_keys=[]
    )
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)
    legacy_key = base64.urlsafe_b64encode(hashlib.sha256(auth_secret.encode()).digest())
    ciphertext = Fernet(legacy_key).encrypt(b"legacy resume").decode()

    assert decrypt_resume_text(ciphertext) == "legacy resume"
    with pytest.raises(ResumeProcessingError):
        decrypt_resume_text_dedicated(ciphertext)


def test_resume_encryption_requires_dedicated_key(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = SimpleNamespace(resume_encryption_key="", auth_secret="legacy-secret", previous_resume_encryption_keys=[])
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)

    with pytest.raises(ResumeProcessingError, match="RESUME_ENCRYPTION_KEY"):
        encrypt_resume_text("resume text")


@pytest.mark.asyncio
async def test_resume_upload_read_is_bounded() -> None:
    upload = AsyncMock()
    upload.read.return_value = b"resume"

    assert await read_resume_upload(upload) == b"resume"
    upload.read.assert_awaited_once_with(resume_service.MAX_RESUME_FILE_BYTES + 1)


@pytest.mark.asyncio
async def test_resume_upload_rejects_size_sentinel() -> None:
    upload = AsyncMock()
    upload.read.return_value = b"x" * (resume_service.MAX_RESUME_FILE_BYTES + 1)

    with pytest.raises(ResumeProcessingError, match="File too large"):
        await read_resume_upload(upload)


def test_pdf_parser_failures_do_not_include_raw_exception_details(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingPdfReader:
        def __init__(self, _file_obj: object) -> None:
            raise RuntimeError("secret parser path /srv/private/resume.pdf")

    pypdf_module = ModuleType("pypdf")
    pypdf_module.PdfReader = FailingPdfReader

    pdfminer_module = ModuleType("pdfminer")
    pdfminer_high_level = ModuleType("pdfminer.high_level")

    def failing_pdfminer_extract(_file_obj: object, **_kwargs: object) -> str:
        raise RuntimeError("database host internal-db.local")

    pdfminer_high_level.extract_text = failing_pdfminer_extract

    monkeypatch.setitem(sys.modules, "pypdf", pypdf_module)
    monkeypatch.setitem(sys.modules, "pdfminer", pdfminer_module)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", pdfminer_high_level)

    with pytest.raises(ResumeProcessingError) as exc_info:
        extract_text_from_pdf(io.BytesIO(b"%PDF short invalid content"))

    raw_message = str(exc_info.value)
    client_message = resume_processing_client_message(exc_info.value)

    assert "secret parser path" not in raw_message
    assert "internal-db.local" not in raw_message
    assert "secret parser path" not in client_message
    assert "internal-db.local" not in client_message
    assert client_message == "Could not extract text from PDF. Please upload a text-based PDF or TXT file."


def test_unknown_resume_processing_error_maps_to_generic_client_message() -> None:
    error = ResumeProcessingError("Unexpected parser stack trace: /private/tmp/file.pdf")

    assert resume_processing_client_message(error) == "Could not process resume. Please upload a valid PDF or TXT file."


def test_pdf_with_too_many_pages_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    class ManyPagesPdfReader:
        def __init__(self, _file_obj: object) -> None:
            pass

        @property
        def pages(self) -> list:
            return [None] * 100  # 100 pages, exceeds limit of 50

    pypdf_module = ModuleType("pypdf")
    pypdf_module.PdfReader = ManyPagesPdfReader
    monkeypatch.setitem(sys.modules, "pypdf", pypdf_module)

    pdfminer_module = ModuleType("pdfminer")
    pdfminer_high_level = ModuleType("pdfminer.high_level")
    pdfminer_high_level.extract_text = lambda _f: ""
    monkeypatch.setitem(sys.modules, "pdfminer", pdfminer_module)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", pdfminer_high_level)

    with pytest.raises(ResumeProcessingError, match="too many pages"):
        extract_text_from_pdf(io.BytesIO(b"%PDF fake content"))


def test_pdf_with_oversized_text_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    huge_text = "x" * 2_000_000  # 2MB, exceeds limit of 1MB

    class SinglePagePdfReader:
        def __init__(self, _file_obj: object) -> None:
            pass

        @property
        def pages(self) -> list:
            class Page:
                def extract_text(self) -> str:
                    return huge_text
            return [Page()]

    pypdf_module = ModuleType("pypdf")
    pypdf_module.PdfReader = SinglePagePdfReader
    monkeypatch.setitem(sys.modules, "pypdf", pypdf_module)

    pdfminer_module = ModuleType("pdfminer")
    pdfminer_high_level = ModuleType("pdfminer.high_level")
    pdfminer_high_level.extract_text = lambda _f: ""
    monkeypatch.setitem(sys.modules, "pdfminer", pdfminer_module)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", pdfminer_high_level)

    with pytest.raises(ResumeProcessingError, match="too long"):
        extract_text_from_pdf(io.BytesIO(b"%PDF fake content"))


def test_pdfminer_fallback_is_limited_to_max_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingPdfReader:
        def __init__(self, _file_obj: object) -> None:
            raise RuntimeError("pypdf cannot parse this fixture")

    pypdf_module = ModuleType("pypdf")
    pypdf_module.PdfReader = FailingPdfReader
    monkeypatch.setitem(sys.modules, "pypdf", pypdf_module)

    captured_kwargs: dict[str, object] = {}
    pdfminer_module = ModuleType("pdfminer")
    pdfminer_high_level = ModuleType("pdfminer.high_level")

    def pdfminer_extract(_file_obj: object, **kwargs: object) -> str:
        captured_kwargs.update(kwargs)
        return "valid resume text"

    pdfminer_high_level.extract_text = pdfminer_extract
    monkeypatch.setitem(sys.modules, "pdfminer", pdfminer_module)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", pdfminer_high_level)

    assert extract_text_from_pdf(io.BytesIO(b"%PDF fake content")) == "valid resume text"
    assert captured_kwargs["maxpages"] == 50


def test_text_fallback_rejects_oversized_printable_pdf_text(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingPdfReader:
        def __init__(self, _file_obj: object) -> None:
            raise RuntimeError("pypdf cannot parse this fixture")

    pypdf_module = ModuleType("pypdf")
    pypdf_module.PdfReader = FailingPdfReader
    monkeypatch.setitem(sys.modules, "pypdf", pypdf_module)

    pdfminer_module = ModuleType("pdfminer")
    pdfminer_high_level = ModuleType("pdfminer.high_level")
    pdfminer_high_level.extract_text = lambda _file_obj, **_kwargs: ""
    monkeypatch.setitem(sys.modules, "pdfminer", pdfminer_module)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", pdfminer_high_level)

    huge_printable_text = b"x" * 2_000_000
    with pytest.raises(ResumeProcessingError, match="too long"):
        extract_text_from_pdf(io.BytesIO(huge_printable_text))


def test_text_fallback_does_not_accept_pdf_object_syntax(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingPdfReader:
        def __init__(self, _file_obj: object) -> None:
            raise RuntimeError("pypdf cannot parse this fixture")

    pypdf_module = ModuleType("pypdf")
    pypdf_module.PdfReader = FailingPdfReader
    monkeypatch.setitem(sys.modules, "pypdf", pypdf_module)
    pdfminer_high_level = ModuleType("pdfminer.high_level")
    pdfminer_high_level.extract_text = lambda _file_obj, **_kwargs: ""
    monkeypatch.setitem(sys.modules, "pdfminer", ModuleType("pdfminer"))
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", pdfminer_high_level)

    broken_pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n" * 5
    with pytest.raises(ResumeProcessingError, match="Could not extract text from PDF"):
        extract_text_from_pdf(io.BytesIO(broken_pdf))


def _large_payload_worker(_file_content: bytes, result_queue: object) -> None:
    # Module level so the spawn start method can import the target.
    result_queue.put(("ok", "x" * 1_000_000))


@pytest.mark.asyncio
async def test_pdf_parse_large_result_does_not_deadlock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resume_service, "_PDF_PARSE_TIMEOUT_SECONDS", 20.0)
    monkeypatch.setattr(resume_service, "_pdf_parse_worker", _large_payload_worker)

    text = await extract_resume_text("resume.pdf", b"%PDF fake content")

    assert len(text) == 1_000_000


def _slow_pdf_worker(_file_content: bytes, _result_queue: object) -> None:
    # Module level so the forkserver start method (the 3.14 default) can
    # pickle the process target; local closures cannot be pickled.
    time.sleep(2)


@pytest.mark.asyncio
async def test_pdf_parse_timeout_is_client_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resume_service, "_PDF_PARSE_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(resume_service, "_pdf_parse_worker", _slow_pdf_worker)

    with pytest.raises(ResumeProcessingError, match="timed out") as exc_info:
        await extract_resume_text("resume.pdf", b"%PDF fake content")

    assert resume_processing_client_message(exc_info.value) == "PDF parsing timed out"


@pytest.fixture
def fresh_pdf_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    # The semaphore binds to the first event loop that waits on it.
    monkeypatch.setattr(resume_service, "_pdf_slots", None)


@pytest.mark.asyncio
async def test_pdf_parses_run_one_at_a_time(monkeypatch: pytest.MonkeyPatch, fresh_pdf_slots: None) -> None:
    import asyncio

    running = 0
    peak = 0

    async def _fake_worker(_content: bytes) -> str:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return "text"

    monkeypatch.setattr(resume_service, "_run_pdf_worker", _fake_worker)

    results = await asyncio.gather(*(extract_resume_text("cv.pdf", b"%PDF x") for _ in range(6)))

    assert results == ["text"] * 6
    assert peak == 1


@pytest.mark.asyncio
async def test_pdf_parse_reports_busy_instead_of_queueing_forever(
    monkeypatch: pytest.MonkeyPatch, fresh_pdf_slots: None
) -> None:
    import asyncio

    release = asyncio.Event()

    async def _stuck_worker(_content: bytes) -> str:
        await release.wait()
        return "text"

    monkeypatch.setattr(resume_service, "_run_pdf_worker", _stuck_worker)
    monkeypatch.setattr(resume_service, "_PDF_SLOT_WAIT_SECONDS", 0.05)

    first = asyncio.create_task(extract_resume_text("cv.pdf", b"%PDF x"))
    await asyncio.sleep(0)
    with pytest.raises(ResumeProcessingError) as exc_info:
        await extract_resume_text("cv.pdf", b"%PDF x")
    assert "busy" in resume_processing_client_message(exc_info.value)

    release.set()
    assert await first == "text"
    # The slot was released: the next upload goes straight through.
    assert await extract_resume_text("cv.pdf", b"%PDF x") == "text"


def test_pdf_parser_child_imports_no_web_or_database_stack() -> None:
    """The child is spawned per upload; importing the app stack cost ~120 MB each."""
    import subprocess
    import sys

    code = (
        "import sys; import app.services.users.pdf_extract as m; "
        "heavy = [n for n in ('fastapi', 'sqlalchemy', 'pydantic', 'app.infra.config') if n in sys.modules]; "
        "print(heavy); assert m.pdf_parse_worker.__module__ == 'app.services.users.pdf_extract'"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert result.stdout.strip() == "[]"
    assert resume_service._pdf_parse_worker.__module__ == "app.services.users.pdf_extract"


def test_pdf_parser_child_caps_its_address_space() -> None:
    import subprocess
    import sys

    code = (
        "import resource; from app.services.users import pdf_extract as m; m._limit_worker_memory(); "
        "print(resource.getrlimit(resource.RLIMIT_AS)[0] == m.PDF_WORKER_ADDRESS_SPACE_BYTES)\n"
        "try:\n    bytearray(2 * m.PDF_WORKER_ADDRESS_SPACE_BYTES)\n    print('allocated')\n"
        "except MemoryError:\n    print('refused')"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert result.stdout.split() == ["True", "refused"]


def test_resume_survives_a_key_change_when_the_old_key_is_listed_as_previous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_key, new_key = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings = SimpleNamespace(
        resume_encryption_key=old_key, auth_secret="legacy-secret", previous_resume_encryption_keys=[]
    )
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)
    ciphertext = encrypt_resume_text("resume text")

    # The key is replaced without keeping the old one: the documented procedure used to do this.
    settings.resume_encryption_key = new_key
    with pytest.raises(ResumeProcessingError):
        decrypt_resume_text(ciphertext)

    settings.previous_resume_encryption_keys = [old_key]
    assert decrypt_resume_text(ciphertext) == "resume text"
    rotated = encrypt_resume_text(decrypt_resume_text(ciphertext))
    assert decrypt_resume_text_dedicated(rotated) == "resume text"


def test_legacy_blobs_decrypt_without_a_dedicated_key(monkeypatch: pytest.MonkeyPatch) -> None:
    auth_secret = "legacy-secret"
    settings = SimpleNamespace(resume_encryption_key="", auth_secret=auth_secret, previous_resume_encryption_keys=[])
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)
    legacy_key = base64.urlsafe_b64encode(hashlib.sha256(auth_secret.encode()).digest())

    assert decrypt_resume_text(Fernet(legacy_key).encrypt(b"legacy resume").decode()) == "legacy resume"


def test_first_upload_race_is_a_conflict_not_a_server_error() -> None:
    from sqlalchemy.exc import IntegrityError, OperationalError

    from app.api.users.resume import _map_first_upload_commit_error

    mapped = _map_first_upload_commit_error(IntegrityError("insert", {}, Exception("unique")))
    assert mapped is not None and mapped.status_code == 409
    assert _map_first_upload_commit_error(OperationalError("x", {}, Exception("down"))) is None


def test_no_legacy_key_is_derived_from_an_empty_auth_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """sha256("") would be the same "secret" key on every deployment."""
    well_known = Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"").digest()))
    forged = well_known.encrypt(b"forged").decode()
    key = Fernet.generate_key().decode()
    settings = SimpleNamespace(resume_encryption_key=key, auth_secret="", previous_resume_encryption_keys=[])
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)

    with pytest.raises(ResumeProcessingError):
        decrypt_resume_text(forged)
    assert decrypt_resume_text(encrypt_resume_text("mine")) == "mine"

    settings.resume_encryption_key = ""
    with pytest.raises(ResumeProcessingError):
        decrypt_resume_text(forged)


def test_busy_parser_is_a_retryable_503_not_a_bad_file() -> None:
    from app.services.users.resume import ResumeParserBusyError, resume_rejection

    busy = resume_rejection(ResumeParserBusyError())
    assert busy.status_code == 503
    assert busy.headers == {"Retry-After": "20"}
    assert "busy" in busy.detail

    bad_file = resume_rejection(ResumeProcessingError("Could not extract text from PDF. pypdf parser failed"))
    assert bad_file.status_code == 400
    assert "pypdf" not in bad_file.detail


def test_only_one_resume_per_user_is_processed_at_a_time() -> None:
    from uuid import uuid4

    from app.services.users.resume import ResumeInProgressError, resume_processing_slot, resume_rejection

    user, other = uuid4(), uuid4()
    with resume_processing_slot(user):
        with pytest.raises(ResumeInProgressError) as refused:
            with resume_processing_slot(user):
                pass
        with resume_processing_slot(other):
            pass
        # The refused attempt must not have released the running one's slot.
        with pytest.raises(ResumeInProgressError):
            with resume_processing_slot(user):
                pass

    response = resume_rejection(refused.value)
    assert (response.status_code, response.headers) == (429, {"Retry-After": "10"})

    with pytest.raises(ValueError):
        with resume_processing_slot(user):
            raise ValueError
    with resume_processing_slot(user):
        pass


class _FakeWorker:
    """A stand-in for the child process whose start takes as long as the test wants."""

    def __init__(self) -> None:
        import threading

        self.may_start = threading.Event()
        self.started_in: object = None
        self.alive = False
        self.terminated = False

    def start(self) -> None:
        import threading

        self.started_in = threading.current_thread()
        assert self.may_start.wait(5)
        self.alive = True

    def is_alive(self) -> bool:
        return self.alive

    def terminate(self) -> None:
        self.terminated = True
        self.alive = False

    def join(self, _timeout: float | None = None) -> None:
        pass


@pytest.fixture
def fake_worker(monkeypatch: pytest.MonkeyPatch) -> _FakeWorker:
    import queue

    worker = _FakeWorker()

    class _Queue(queue.Queue):
        def close(self) -> None:
            pass

        def join_thread(self) -> None:
            pass

    context = SimpleNamespace(Queue=lambda maxsize: _Queue(maxsize), Process=lambda target, args: worker)
    monkeypatch.setattr(resume_service.multiprocessing, "get_context", lambda _method: context)
    return worker


async def test_starting_the_parser_does_not_block_the_event_loop(fake_worker: _FakeWorker) -> None:
    import asyncio
    import threading

    parse = asyncio.create_task(resume_service._run_pdf_worker(b"%PDF"))
    await asyncio.sleep(0.05)  # only returns if start() is not running on the loop
    assert fake_worker.started_in is not None
    assert fake_worker.started_in is not threading.main_thread()

    fake_worker.may_start.set()
    parse.cancel()
    with pytest.raises(asyncio.CancelledError):
        await parse


@pytest.mark.parametrize("cancellations", [1, 2])
async def test_a_request_cancelled_while_the_parser_starts_leaves_no_process(
    fake_worker: _FakeWorker, cancellations: int
) -> None:
    import asyncio

    parse = asyncio.create_task(resume_service._run_pdf_worker(b"%PDF"))
    await asyncio.sleep(0.05)
    for _ in range(cancellations):
        parse.cancel()
        await asyncio.sleep(0.01)
    assert not fake_worker.terminated

    fake_worker.may_start.set()
    with pytest.raises(asyncio.CancelledError):
        await parse
    for _ in range(100):
        if fake_worker.terminated:
            break
        await asyncio.sleep(0.01)
    assert fake_worker.terminated and not fake_worker.alive


def test_legacy_content_hash_migration_shim_is_removed() -> None:
    """Pre-squash user_resumes.content_hash shim must not remain or leak CLI commands."""
    assert not hasattr(resume_service, "RESUME_SCHEMA_ERROR_DETAIL")
    assert not hasattr(resume_service, "is_resume_schema_error")
    assert not hasattr(resume_service, "map_resume_schema_commit_error")
