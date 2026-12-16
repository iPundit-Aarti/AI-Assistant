"""Task 11.2 Check, DESIGN §19.1 "Harmful uploads": size and ZIP limits, file type checks,
parsing in a separate worker process with memory and time limits.

New in 11.2: request size limits before a body is read (`lumen/api/body_limit.py`) and the
picture size check for GIF and WEBP chat images. The ZIP, type and process limits come
from tasks 1.9, 1.10 and 5.4; their tests are run here too."""

# The imported tests are collected and run here as well.
# ruff: noqa: F401

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from lumen.api.body_limit import MB, BodySizeLimit, _content_length
from lumen.app import create_app
from lumen.chat.files import MAX_DOCUMENT_BYTES, UnsupportedFile, file_type, first_frame_png
from lumen.config import Settings
from lumen.connectors.base import ItemRejected
from lumen.connectors.upload import MAX_ZIP_FILES, UploadConnector
from lumen.ingest.filetypes import check_content

from ..unit.test_pool_limits import (
    fresh_pool,
    test_a_crashed_process_is_replaced,
    test_a_stuck_call_is_stopped_at_its_time_limit,
    test_memory_is_capped_per_process_on_linux,
)

# --- Request size limits (new) ----------------------------------------------------------------


async def echo_size(request: Request) -> JSONResponse:
    return JSONResponse({"size": len(await request.body())})


async def http_error(_: Request, error: Exception) -> JSONResponse:
    """The API's error shape, as `lumen/api/errors.py` gives it in the real app; a bare
    Starlette app would answer an HTTPException as plain text."""
    assert isinstance(error, HTTPException)
    code = {413: "request_too_large"}.get(error.status_code, "http_error")
    body = {"code": code, "message": str(error.detail), "details": {}}
    return JSONResponse(body, status_code=error.status_code)


def small_app(max_request_mb: int = 1, max_upload_mb: int = 2) -> TestClient:
    routes = [
        Route("/api/echo", echo_size, methods=["POST"]),
        Route("/api/admin/sources/{source_id}/upload", echo_size, methods=["POST"]),
        Route("/api/conversations/{conversation_id}/files", echo_size, methods=["POST"]),
    ]
    inner = Starlette(routes=routes, exception_handlers={HTTPException: http_error})
    app = BodySizeLimit(inner, max_request_mb=max_request_mb, max_upload_mb=max_upload_mb)
    return TestClient(app)


def test_a_request_within_its_limit_goes_through() -> None:
    response = small_app().post("/api/echo", content=b"x" * 1000)
    assert response.status_code == 200
    assert response.json() == {"size": 1000}


def test_a_request_saying_it_is_too_big_is_refused_before_it_is_read() -> None:
    response = small_app().post("/api/echo", content=b"x" * (MB + 1))
    assert response.status_code == 413
    body = response.json()
    assert body["code"] == "request_too_large"
    assert body["details"] == {"limit_mb": 1}


def test_a_chunked_request_is_stopped_when_it_passes_the_limit() -> None:
    def parts() -> Any:
        for _ in range(3):
            yield b"x" * (MB // 2)

    # No Content-Length: the body is counted while it is read.
    response = small_app().post("/api/echo", content=parts())
    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"


def test_admin_uploads_and_chat_files_have_their_own_limits() -> None:
    client = small_app(max_request_mb=1, max_upload_mb=2)
    bigger_than_json = b"x" * (MB + MB // 2)
    assert client.post("/api/admin/sources/s1/upload", content=bigger_than_json).status_code == 200
    assert client.post("/api/conversations/c1/files", content=bigger_than_json).status_code == 200
    assert client.post("/api/admin/sources/s1/upload", content=b"x" * (2 * MB + 1)).status_code == (
        413
    )
    limits = BodySizeLimit(Starlette(), max_request_mb=1, max_upload_mb=2)
    assert limits.limit_for("/api/conversations/c1/files") > MAX_DOCUMENT_BYTES
    assert limits.limit_for("/api/admin/datasets/d1/import") == 2 * MB
    assert limits.limit_for("/api/conversations/c1/messages") == MB


def test_a_content_length_that_is_not_a_number_counts_as_too_big() -> None:
    def length(value: bytes) -> int | None:
        return _content_length({"headers": [(b"content-length", value)]})

    assert length(b"1024") == 1024
    assert (length(b"lots") or 0) > 10**12
    assert (length(b"-5") or 0) > 10**12
    assert _content_length({"headers": []}) is None


def test_the_app_refuses_big_requests_before_signing_in(lumen_home: Path) -> None:
    # No database and no session: the size is checked before anything else runs.
    client = TestClient(create_app(Settings(), start_worker=False))
    response = client.post(
        "/api/auth/login",
        content=b"{" + b" " * (3 * MB) + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"
    assert response.headers["x-content-type-options"] == "nosniff"  # security headers too


def test_the_limits_come_from_the_settings(lumen_home: Path) -> None:
    settings = Settings.model_validate({"security": {"max_request_mb": 1, "max_upload_mb": 5}})
    client = TestClient(create_app(settings, start_worker=False))
    response = client.post(
        "/api/admin/sources/00000000-0000-0000-0000-000000000000/upload",
        content=b"x" * (6 * MB),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 413
    assert response.json()["details"] == {"limit_mb": 5}


# --- ZIP limits (task 1.9) --------------------------------------------------------------------


def zip_info(name: str, size: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.file_size = size
    return info


def test_a_zip_with_too_many_files_is_refused() -> None:
    members = [zip_info(f"f{n}.txt", 10) for n in range(MAX_ZIP_FILES + 1)]
    problem = UploadConnector._zip_problem(members)
    assert problem is not None and "files" in problem


def test_a_zip_that_unpacks_to_more_than_1_gb_is_refused() -> None:
    problem = UploadConnector._zip_problem([zip_info("bomb.txt", 1024**3 + 1)])
    assert problem is not None and "unpacks" in problem


def test_a_normal_zip_is_accepted() -> None:
    assert UploadConnector._zip_problem([zip_info("a.txt", 100), zip_info("b.pdf", 2000)]) is None


# --- File type checks (task 1.10) --------------------------------------------------------------


def test_a_program_renamed_to_pdf_is_refused() -> None:
    with pytest.raises(ItemRejected, match="renamed"):
        check_content("report.pdf", "application/pdf", b"MZ\x90\x00 a Windows program")


def test_a_renamed_file_cant_be_attached_in_chat() -> None:
    with pytest.raises(UnsupportedFile):
        file_type("photo.png", b"MZ\x90\x00 a Windows program")
    with pytest.raises(UnsupportedFile):
        file_type("tool.exe", b"MZ\x90\x00")


def test_a_word_file_must_be_a_real_office_file() -> None:
    docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("not-office.txt", "hello")
    with pytest.raises(ItemRejected):
        check_content("letter.docx", docx, archive.getvalue())


# --- Image bombs (new) --------------------------------------------------------------------------


def gif_claiming(width: int, height: int) -> bytes:
    """A tiny GIF whose header claims a picture of width x height."""
    from PIL import Image

    output = io.BytesIO()
    Image.new("P", (1, 1)).save(output, format="GIF")
    data = bytearray(output.getvalue())
    data[6:10] = struct.pack("<HH", width, height)  # logical screen size
    return bytes(data)


def test_a_small_gif_claiming_a_huge_picture_is_refused() -> None:
    data = gif_claiming(7000, 7000)  # 49 million pixels, a few dozen bytes
    assert len(data) < 1000
    with pytest.raises(UnsupportedFile, match="too large"):
        first_frame_png(data)


def test_a_normal_gif_is_converted() -> None:
    assert first_frame_png(gif_claiming(1, 1)).startswith(b"\x89PNG")


def test_a_broken_gif_is_refused_plainly() -> None:
    with pytest.raises(UnsupportedFile):
        first_frame_png(b"GIF89a" + b"\x00" * 3)
