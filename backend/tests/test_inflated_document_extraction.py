"""Uncapped DOCX and PDF inflation on SOP parse and configuring-agent upload.

These tests fail while the vulnerability is present. They pass once extraction
refuses an upload before the inflated bytes are fully read.

Contract:
- Inflated OOXML, decoded PDF streams, and returned text are refused once
  they pass twice the 10 MB compressed upload cap (``MAX_INFLATED_BYTES``).
- A PDF with more than 100 pages is refused before later pages are decoded.
- Refusal from ``file_text`` / ``file_kind_and_text`` is ``UnsupportedFileType``.
- SOP parse and configuring-agent document upload raise ``HTTPException``
  (400, 413, 415, or 422) and do not create a job or add a row.
- Peak Python allocations during a refusal stay within the ceiling plus
  ``SLACK_BYTES``. Reading the whole member and then raising still fails.
- A compressed file under the 10 MB upload cap is still refused when its
  inflated size or page count is over the ceiling.
- A one-paragraph DOCX, a one-page PDF, and a PDF at the 100-page ceiling
  still extract.

Parser setup-file and run import uploads are not covered. They store the
capped bytes and do not open them with python-docx or pypdf.
"""

from __future__ import annotations

import io
import tracemalloc
import zipfile
import zlib
from types import SimpleNamespace
from uuid import uuid4

from fastapi import BackgroundTasks, HTTPException
from starlette.datastructures import Headers, UploadFile

from app.core.uploads import MAX_UPLOAD_FILE_BYTES, read_upload_capped
from app.services.configuring_agent_extract import UnsupportedFileType, file_text

# Two times the compressed upload cap. A "small multiple" of that cap.
MAX_INFLATED_BYTES = 2 * MAX_UPLOAD_FILE_BYTES
MAX_PDF_PAGES = 100
# Room for a refusal that stops at the ceiling, not for a full inflate.
SLACK_BYTES = 8 * 1024 * 1024

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def _docx(parts: list[bytes]) -> bytes:
    """DOCX whose paragraphs are ``parts``. Repeated bytes compress far below the upload cap."""
    body = b"".join(b"<w:p><w:r><w:t>" + part + b"</w:t></w:r></w:p>" for part in parts)
    xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body>" + body + b"</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _RELS)
        archive.writestr("word/document.xml", xml)
    return buf.getvalue()


def _flate_pdf(text: bytes) -> bytes:
    """One-page PDF whose content stream is Flate-compressed ``text``."""
    stream = b"BT /F1 12 Tf 72 720 Td (" + text + b") Tj ET"
    compressed = zlib.compress(stream, 9)
    content = (
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(compressed)
        + compressed
        + b"\nendstream"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        content,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    return _pdf_from_objects(objects)


def _pdf_from_objects(objects: list[bytes]) -> bytes:
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % index + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, xref)
    )
    return out.getvalue()


def _many_pages(count: int, fat_last: int = 0) -> bytes:
    """PDF with ``count`` pages. The last page carries ``fat_last`` repeated bytes when set."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    small = PdfReader(io.BytesIO(_flate_pdf(b"Hello page")))
    for _ in range(count - (1 if fat_last else 0)):
        writer.add_page(small.pages[0])
    if fat_last:
        fat = PdfReader(io.BytesIO(_flate_pdf(b"Z" * fat_last)))
        writer.add_page(fat.pages[0])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _over_cap_docx() -> bytes:
    """Three text nodes, each under libxml's per-node cap, together over the inflate ceiling."""
    node = 8 * 1024 * 1024
    assert node < 10_000_000
    data = _docx([b"B" * node, b"B" * node, b"B" * node])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.getinfo("word/document.xml").file_size > MAX_INFLATED_BYTES
    assert len(data) <= MAX_UPLOAD_FILE_BYTES
    return data


def _single_node_over_cap_docx() -> bytes:
    """One text node over both the inflate ceiling and libxml's 10,000,000-byte node cap."""
    data = _docx([b"C" * (MAX_INFLATED_BYTES + 1024 * 1024)])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.getinfo("word/document.xml").file_size > MAX_INFLATED_BYTES
    assert len(data) <= MAX_UPLOAD_FILE_BYTES
    return data


def _over_cap_pdf() -> bytes:
    data = _flate_pdf(b"A" * (MAX_INFLATED_BYTES + 1024 * 1024))
    assert len(data) <= MAX_UPLOAD_FILE_BYTES
    assert data.startswith(b"%PDF")
    return data


def _upload(name: str, data: bytes) -> UploadFile:
    return UploadFile(
        filename=name,
        file=io.BytesIO(data),
        headers=Headers({"content-length": str(len(data))}),
    )


def _bounded(fn):
    tracemalloc.start()
    try:
        try:
            value = fn()
        except UnsupportedFileType as exc:
            value = exc
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return value, peak


def _assert_refused(value, peak: int) -> None:
    # Keep the extracted string out of the assert expression. Pytest would
    # otherwise write the whole inflated payload into the failure report.
    refused = isinstance(value, UnsupportedFileType)
    returned = len(value) if isinstance(value, str) else 0
    assert refused, f"extraction returned inflated text ({returned} bytes)"
    assert peak <= MAX_INFLATED_BYTES + SLACK_BYTES, (
        f"decoded {peak} bytes before refusing; ceiling is {MAX_INFLATED_BYTES}"
    )


class _Jobs:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.current_user = SimpleNamespace(id=uuid4(), client_id=uuid4())

    def create_job(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(id=uuid4())


class _Db:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.flushed = False
        self.committed = False

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flushed = True

    def commit(self) -> None:
        self.committed = True
        raise AssertionError("commit of an inflated document")

    def rollback(self) -> None:
        return None

    def refresh(self, obj: object) -> None:
        return None


def _call(fn):
    """Return an HTTPException refusal, or None when the handler kept going."""
    try:
        fn()
    except HTTPException as exc:
        return exc
    except Exception:
        return None
    return None


# ── shared extractor ─────────────────────────────────────────────────────────


def test_small_docx_and_pdf_still_extract():
    assert "Whole blood" in file_text(_docx([b"Whole blood extraction"]), "sop.docx")
    assert "Hello page" in file_text(_flate_pdf(b"Hello page"), "sop.pdf")


def test_pdf_at_the_page_ceiling_still_extracts():
    text = file_text(_many_pages(MAX_PDF_PAGES), "sop.pdf")
    assert text.count("Hello page") == MAX_PDF_PAGES


def test_docx_under_upload_cap_over_inflate_ceiling_is_refused_before_full_read():
    """Several word/document.xml text nodes, each under libxml's node cap."""
    accepted = read_upload_capped(_upload("sop.docx", _over_cap_docx()), field_name="sop.docx")
    value, peak = _bounded(lambda: file_text(accepted, "sop.docx"))
    _assert_refused(value, peak)


def test_docx_single_text_node_over_ceiling_does_not_materialize_the_part():
    """libxml rejects one huge text node only after python-docx has read the part."""
    accepted = read_upload_capped(
        _upload("sop.docx", _single_node_over_cap_docx()), field_name="sop.docx"
    )
    value, peak = _bounded(lambda: file_text(accepted, "sop.docx"))
    _assert_refused(value, peak)


def test_pdf_flate_stream_over_ceiling_is_refused_before_full_read():
    accepted = read_upload_capped(_upload("sop.pdf", _over_cap_pdf()), field_name="sop.pdf")
    value, peak = _bounded(lambda: file_text(accepted, "sop.pdf"))
    _assert_refused(value, peak)


def test_pdf_over_the_page_ceiling_is_refused_before_the_last_page_is_inflated():
    data = _many_pages(MAX_PDF_PAGES + 1, fat_last=4 * 1024 * 1024)
    assert len(data) <= MAX_UPLOAD_FILE_BYTES
    value, peak = _bounded(lambda: file_text(data, "sop.pdf"))
    _assert_refused(value, peak)


# ── POST /v1/sop-parse ───────────────────────────────────────────────────────


def test_sop_parse_refuses_inflated_docx_before_creating_a_job():
    from app.routers.sop_parse import create_parse_job

    jobs = _Jobs()
    exc = _call(
        lambda: create_parse_job(
            BackgroundTasks(),
            _upload("sop.docx", _over_cap_docx()),
            _upload("inst.csv", b"Well,Sample\nA1,S1\n"),
            jobs,
        )
    )
    assert jobs.created == [], "inflated SOP created a parse job"
    assert exc is not None and exc.status_code in (400, 413, 415, 422)


def test_sop_parse_refuses_inflated_instrument_docx_before_creating_a_job():
    from app.routers.sop_parse import create_parse_job

    jobs = _Jobs()
    exc = _call(
        lambda: create_parse_job(
            BackgroundTasks(),
            _upload("sop.txt", b"Measure absorbance at 450 nm."),
            _upload("inst.docx", _over_cap_docx()),
            jobs,
        )
    )
    assert jobs.created == [], "inflated instrument file created a parse job"
    assert exc is not None and exc.status_code in (400, 413, 415, 422)


# ── configuring-agent document upload ────────────────────────────────────────


def test_configuring_agent_document_refuses_inflated_docx_before_any_write(monkeypatch):
    from app.routers import configuring_agent as router
    from app.services import configuring_agent_service as service

    db = _Db()
    monkeypatch.setattr(
        service,
        "_configuration",
        lambda _db, _user, configuration_id: SimpleNamespace(
            id=configuration_id, modified_by=None
        ),
    )
    def _embed(texts: list[str]) -> list[list[float]]:
        raise RuntimeError(f"embedded {len(texts)} chunks of inflated text")

    monkeypatch.setattr(service, "embed_texts", _embed)
    user = SimpleNamespace(id=uuid4(), client_id=uuid4())
    exc = _call(
        lambda: router.post_document(
            uuid4(),
            _upload("protocol.docx", _over_cap_docx()),
            user,
            db,
        )
    )
    assert db.added == [], "inflated document was inserted before refusal"
    assert db.flushed is False
    assert db.committed is False
    assert exc is not None and exc.status_code in (400, 413, 415, 422)
