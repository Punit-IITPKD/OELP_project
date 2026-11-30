from __future__ import annotations

import csv
import hashlib
import io
import multiprocessing
import os
import re
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from openpyxl import load_workbook
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from api.platform.database import database_session
from api.platform.models import IngestionSession, Job, StagedUpload, User, Workspace
from api.platform.security import Actor
from api.platform.storage import PlatformStorageUnavailable, delete_private, upload_private
from src.phase10.ingestion import MAX_SOURCE_FILE_BYTES


def _bounded_limit(name: str, default: int, maximum: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer.") from error
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} is outside the permitted range.")
    return value


# Keep older deployment settings usable while enforcing the profiling ceiling.
MAX_UPLOAD_BYTES = min(MAX_SOURCE_FILE_BYTES, _bounded_limit(
    "OELP_MAX_UPLOAD_BYTES", MAX_SOURCE_FILE_BYTES, 50 * 1024 * 1024, minimum=1024
))
MAX_REQUEST_BYTES = _bounded_limit(
    "OELP_MAX_REQUEST_BYTES", 50 * 1024 * 1024, 100 * 1024 * 1024, minimum=1024
)
MAX_FILES_PER_REQUEST = _bounded_limit("OELP_MAX_FILES_PER_REQUEST", 5, 10)
MAX_FILES_PER_ACCOUNT = _bounded_limit("OELP_MAX_FILES_PER_ACCOUNT", 20, 100)
MAX_ACCOUNT_STORAGE_BYTES = _bounded_limit(
    "OELP_MAX_ACCOUNT_STORAGE_BYTES", 100 * 1024 * 1024, 1024 * 1024 * 1024
)
MAX_CONCURRENT_UPLOADS = _bounded_limit("OELP_MAX_CONCURRENT_UPLOADS", 1, 2)
MAX_REQUEST_PARSE_SECONDS = _bounded_limit("OELP_MAX_REQUEST_PARSE_SECONDS", 20, 120)
MAX_CSV_FIELD_BYTES = _bounded_limit("OELP_MAX_CSV_FIELD_BYTES", 64 * 1024, 1024 * 1024)
MAX_ROWS_PER_SHEET = _bounded_limit("OELP_MAX_ROWS_PER_SHEET", 100_000, 250_000)
MAX_COLUMNS_PER_SHEET = _bounded_limit("OELP_MAX_COLUMNS_PER_SHEET", 300, 1_000)
MAX_TOTAL_CELLS = _bounded_limit("OELP_MAX_TOTAL_CELLS", 1_000_000, 5_000_000)
MAX_EXPANDED_XLSX_BYTES = _bounded_limit(
    "OELP_MAX_EXPANDED_XLSX_BYTES", 100 * 1024 * 1024, 250 * 1024 * 1024
)
MAX_XLSX_COMPRESSION_RATIO = _bounded_limit("OELP_MAX_XLSX_COMPRESSION_RATIO", 100, 200)
MAX_WORKSHEETS = _bounded_limit("OELP_MAX_WORKSHEETS", 20, 50)
MAX_PARSE_SECONDS = _bounded_limit("OELP_MAX_PARSE_SECONDS", 10, 60)
MAX_PARSE_MEMORY_BYTES = _bounded_limit(
    "OELP_MAX_PARSE_MEMORY_BYTES", 512 * 1024 * 1024, 1024 * 1024 * 1024
)
STAGING_TTL_HOURS = _bounded_limit("OELP_STAGING_TTL_HOURS", 24, 168)
ALLOWED_EXTENSIONS = {".csv", ".xlsx"}
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class UploadRejected(ValueError):
    pass


@dataclass(frozen=True)
class UploadMetadata:
    format: str
    headers: list[str]
    row_count: int
    column_count: int
    worksheet_names: list[str]


def _display_name(filename: str) -> str:
    clean_name = Path(filename.replace("\\", "/")).name
    clean_name = _CONTROL_CHARS.sub("", clean_name).strip()
    if not clean_name or clean_name in {".", ".."}:
        return "uploaded-data"
    return clean_name[:120]


def _validate_headers(headers: list[str]) -> None:
    if not headers or len(headers) > MAX_COLUMNS_PER_SHEET:
        raise UploadRejected("The file has no usable header row or exceeds the column limit.")
    normalized: set[str] = set()
    for header in headers:
        value = str(header).strip()
        if not value or len(value.encode("utf-8")) > MAX_CSV_FIELD_BYTES:
            raise UploadRejected("The file contains an invalid header.")
        key = value.casefold()
        if key in normalized:
            raise UploadRejected("The file contains duplicate column names.")
        normalized.add(key)


def _inspect_csv(data: bytes, started: float) -> UploadMetadata:
    try:
        csv.field_size_limit(MAX_CSV_FIELD_BYTES)
        stream = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline="")
        reader = csv.reader(stream, strict=True)
        headers = next(reader, None)
        if headers is None:
            raise UploadRejected("The CSV file is empty.")
        _validate_headers(headers)
        rows = 0
        for row in reader:
            if time.monotonic() - started > MAX_PARSE_SECONDS:
                raise UploadRejected("The file could not be validated within the allowed time.")
            if len(row) != len(headers):
                raise UploadRejected("The CSV file has rows with inconsistent column counts.")
            rows += 1
            if rows > MAX_ROWS_PER_SHEET:
                raise UploadRejected("The file exceeds the row limit.")
        if time.monotonic() - started > MAX_PARSE_SECONDS:
            raise UploadRejected("The file could not be validated within the allowed time.")
        return UploadMetadata(
            format="csv",
            headers=[str(header).strip() for header in headers],
            row_count=rows,
            column_count=len(headers),
            worksheet_names=[],
        )
    except UploadRejected:
        raise
    except (UnicodeDecodeError, csv.Error, StopIteration, ValueError) as error:
        raise UploadRejected("The CSV file could not be safely validated.") from error


def _inspect_xlsx(data: bytes, started: float) -> UploadMetadata:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            expanded_size = sum(entry.file_size for entry in entries)
            compressed_size = max(1, sum(entry.compress_size for entry in entries))
            if expanded_size > MAX_EXPANDED_XLSX_BYTES:
                raise UploadRejected("The spreadsheet expands beyond the allowed size.")
            if expanded_size / compressed_size > MAX_XLSX_COMPRESSION_RATIO:
                raise UploadRejected("The spreadsheet compression ratio exceeds the allowed limit.")
            names = [entry.filename.casefold() for entry in entries]
            if any(
                name.endswith("vbaproject.bin")
                or name.startswith("xl/externallinks/")
                or name == "xl/connections.xml"
                for name in names
            ):
                raise UploadRejected("Macros, external links, and data connections are not allowed.")
        workbook = load_workbook(
            io.BytesIO(data),
            read_only=True,
            data_only=False,
            keep_links=True,
        )
        try:
            if len(workbook.worksheets) < 1 or len(workbook.worksheets) > MAX_WORKSHEETS:
                raise UploadRejected("The spreadsheet worksheet count is outside the allowed range.")
            if getattr(workbook, "_external_links", []):
                raise UploadRejected("External links are not allowed.")
            first_headers: list[str] | None = None
            first_row_count = 0
            total_cells = 0
            names = [sheet.title[:120] for sheet in workbook.worksheets]
            for sheet_index, sheet in enumerate(workbook.worksheets):
                if sheet.max_row > MAX_ROWS_PER_SHEET + 1 or sheet.max_column > MAX_COLUMNS_PER_SHEET:
                    raise UploadRejected("A worksheet exceeds the row or column limit.")
                sheet_rows = 0
                for row_index, row in enumerate(sheet.iter_rows(values_only=False)):
                    if time.monotonic() - started > MAX_PARSE_SECONDS:
                        raise UploadRejected("The file could not be validated within the allowed time.")
                    values = [cell.value for cell in row]
                    total_cells += len(values)
                    if total_cells > MAX_TOTAL_CELLS:
                        raise UploadRejected("The spreadsheet exceeds the cell limit.")
                    if any(cell.data_type == "f" for cell in row):
                        raise UploadRejected("Spreadsheet formulas are not allowed.")
                    if row_index == 0:
                        headers = [str(value).strip() if value is not None else "" for value in values]
                        while headers and not headers[-1]:
                            headers.pop()
                        _validate_headers(headers)
                        if sheet_index == 0:
                            first_headers = headers
                    else:
                        if any(value is not None for value in values):
                            sheet_rows += 1
                            if sheet_rows > MAX_ROWS_PER_SHEET:
                                raise UploadRejected("A worksheet exceeds the row limit.")
                if sheet_index == 0:
                    first_row_count = sheet_rows
            if first_headers is None:
                raise UploadRejected("The spreadsheet has no usable header row.")
            if time.monotonic() - started > MAX_PARSE_SECONDS:
                raise UploadRejected("The file could not be validated within the allowed time.")
            return UploadMetadata(
                format="xlsx",
                headers=first_headers,
                row_count=first_row_count,
                column_count=len(first_headers),
                worksheet_names=names,
            )
        finally:
            workbook.close()
    except UploadRejected:
        raise
    except (zipfile.BadZipFile, OSError, ValueError, KeyError) as error:
        raise UploadRejected("The spreadsheet file could not be safely validated.") from error


def inspect_uploads(files: list[tuple[str, bytes]]) -> list[tuple[str, UploadMetadata]]:
    if not files:
        raise UploadRejected("Select at least one file.")
    normalized: list[tuple[str, bytes]] = []
    for filename, data in files:
        display_name = _display_name(filename)
        extension = Path(display_name).suffix.casefold()
        if extension not in ALLOWED_EXTENSIONS:
            raise UploadRejected("Only CSV and XLSX files are supported.")
        if not data:
            raise UploadRejected("The uploaded file is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise UploadRejected("The file exceeds the configured upload limit.")
        normalized.append((display_name, data))

    receiver, sender = multiprocessing.get_context("spawn").Pipe(duplex=False)
    process = multiprocessing.get_context("spawn").Process(
        target=_inspect_uploads_child,
        args=(sender, normalized),
    )
    started = time.monotonic()
    try:
        process.start()
        sender.close()
        if not receiver.poll(MAX_PARSE_SECONDS + 2):
            process.terminate()
            process.join(timeout=2)
            raise UploadRejected("The file could not be safely validated within the allowed resource limits.")
        success, result = receiver.recv()
        process.join(timeout=2)
        if process.is_alive():
            process.terminate()
            process.join(timeout=2)
        if time.monotonic() - started > MAX_PARSE_SECONDS + 2:
            raise UploadRejected("The file could not be safely validated within the allowed resource limits.")
        if success is False and isinstance(result, str) and 0 < len(result) <= 240:
            # Only the validator's explicit UploadRejected messages are placed
            # in the failure response. Unexpected exceptions use fixed text.
            raise UploadRejected(result)
        if (
            not success
            or not isinstance(result, list)
            or len(result) != len(normalized)
            or any(
                not isinstance(item, tuple)
                or len(item) != 2
                or not isinstance(item[0], str)
                or not isinstance(item[1], UploadMetadata)
                for item in result
            )
        ):
            raise UploadRejected("The file could not be safely validated.")
        return result
    except UploadRejected:
        raise
    except Exception as error:
        if process.is_alive():
            process.terminate()
            process.join(timeout=2)
        raise UploadRejected("The file could not be safely validated.") from error
    finally:
        receiver.close()
        sender.close()


def inspect_upload(filename: str, data: bytes) -> tuple[str, UploadMetadata]:
    return inspect_uploads([(filename, data)])[0]


def _inspect_uploads_child(
    connection,
    files: list[tuple[str, bytes]],
) -> None:
    try:
        if os.name == "nt":
            from .windows_job import restrict_current_process

            restrict_current_process(MAX_PARSE_MEMORY_BYTES, MAX_PARSE_SECONDS)
        else:
            import resource

            resource.setrlimit(
                resource.RLIMIT_AS, (MAX_PARSE_MEMORY_BYTES, MAX_PARSE_MEMORY_BYTES),
            )
            resource.setrlimit(
                resource.RLIMIT_CPU, (MAX_PARSE_SECONDS, MAX_PARSE_SECONDS + 1),
            )
        started = time.monotonic()
        inspected: list[tuple[str, UploadMetadata]] = []
        for filename, data in files:
            extension = Path(filename).suffix.casefold()
            if extension not in ALLOWED_EXTENSIONS:
                raise UploadRejected("Only CSV and XLSX files are supported.")
            metadata = (
                _inspect_csv(data, started)
                if extension == ".csv"
                else _inspect_xlsx(data, started)
            )
            inspected.append((filename, metadata))
        connection.send((True, inspected))
    except UploadRejected as error:
        connection.send((False, str(error)))
    except Exception:
        connection.send((False, "The file could not be safely validated."))
    finally:
        connection.close()


def stage_uploads(
    db: Session,
    actor: Actor,
    files: list[tuple[str, bytes]],
    ingestion_session_id: str | None = None,
) -> dict:
    if actor.workspace_id is None:
        raise UploadRejected("An active workspace is required.")
    if not files or len(files) > MAX_FILES_PER_REQUEST:
        raise UploadRejected("The upload file count is outside the configured limit.")
    request_size = sum(len(data) for _, data in files)
    if request_size > MAX_REQUEST_BYTES:
        raise UploadRejected("The combined upload size exceeds the configured request limit.")

    started = time.monotonic()
    parsed_files = inspect_uploads(files)
    inspected = [
        (filename, data, display_name, metadata)
        for (filename, data), (display_name, metadata) in zip(files, parsed_files, strict=True)
    ]
    if time.monotonic() - started > MAX_REQUEST_PARSE_SECONDS:
        raise UploadRejected("The files could not be validated within the request time limit.")

    workspace_uuid = UUID(actor.workspace_id)
    owner_uuid = UUID(actor.user_id)
    owner = db.scalar(select(User).where(User.id == owner_uuid).with_for_update())
    workspace = db.scalar(
        select(Workspace).where(
            Workspace.id == workspace_uuid,
            Workspace.deleted_at.is_(None),
        )
    )
    if owner is None:
        raise UploadRejected("The authenticated account is unavailable.")
    if workspace is None:
        raise UploadRejected("The active workspace is unavailable.")
    now = datetime.now(timezone.utc)
    if ingestion_session_id:
        ingestion_uuid = UUID(ingestion_session_id)
        ingestion = db.scalar(
            select(IngestionSession)
            .where(
                IngestionSession.id == ingestion_uuid,
                IngestionSession.workspace_id == workspace_uuid,
                IngestionSession.owner_user_id == owner_uuid,
                IngestionSession.status == "staging",
                IngestionSession.expires_at > now,
            )
            .with_for_update()
        )
        if ingestion is None:
            raise UploadRejected("The ingestion session is unavailable or expired.")
        ingestion.expires_at = now + timedelta(hours=STAGING_TTL_HOURS)
    else:
        ingestion = IngestionSession(
            workspace_id=workspace_uuid,
            owner_user_id=owner_uuid,
            status="staging",
            created_at=now,
            expires_at=now + timedelta(hours=STAGING_TTL_HOURS),
        )
        db.add(ingestion)
        db.flush()

    retained_statuses = ("staged", "deletion_queued")
    used_bytes = db.scalar(
        select(func.coalesce(func.sum(StagedUpload.size_bytes), 0)).where(
            StagedUpload.owner_user_id == owner_uuid,
            StagedUpload.status.in_(retained_statuses),
        )
    ) or 0
    file_count = db.scalar(
        select(func.count()).select_from(StagedUpload).where(
            StagedUpload.owner_user_id == owner_uuid,
            StagedUpload.status.in_(retained_statuses),
        )
    ) or 0
    if file_count + len(files) > MAX_FILES_PER_ACCOUNT:
        raise UploadRejected("This account has reached its staged file limit.")
    if used_bytes + request_size > MAX_ACCOUNT_STORAGE_BYTES:
        raise UploadRejected("This account has reached its private staging storage limit.")

    staged_records = []
    for filename, data, display_name, metadata in inspected:
        upload_id = uuid4()
        object_key = (
            f"oelp-platform/{workspace_uuid}/staged/{ingestion.id}/{upload_id}.{metadata.format}"
        )
        cleanup_job_id = uuid4()
        cleanup_job = Job(
            id=cleanup_job_id,
            workspace_id=None,
            owner_user_id=None,
            kind="cleanup_object",
            status="queued",
            payload={"object_key": object_key},
            progress_stage="queued",
            attempt_count=0,
            max_attempts=5,
            run_after=now + timedelta(hours=1),
            created_at=now,
            updated_at=now,
        )
        with database_session(
            cleanup_enqueue_mode=True,
            cleanup_job_id=str(cleanup_job_id),
        ) as cleanup_db:
            cleanup_db.add(cleanup_job)
            cleanup_db.flush()
        db.info.setdefault("rollback_callbacks", []).append(
            lambda key=object_key: delete_private(key)
        )
        upload_private(object_key, data)
        record = StagedUpload(
            id=upload_id,
            workspace_id=workspace_uuid,
            owner_user_id=owner_uuid,
            ingestion_session_id=ingestion.id,
            display_name=display_name,
            object_key=object_key,
            format=metadata.format,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            row_count=metadata.row_count,
            column_count=metadata.column_count,
            headers=metadata.headers,
            worksheet_names=metadata.worksheet_names,
            status="staged",
            created_at=now,
            expires_at=now + timedelta(hours=STAGING_TTL_HOURS),
        )
        db.add(record)
        db.flush()
        db.execute(
            text("SELECT set_config('app.cleanup_job_id', :value, true)"),
            {"value": str(cleanup_job_id)},
        )
        pending_cleanup = db.get(Job, cleanup_job_id)
        if pending_cleanup is not None:
            db.delete(pending_cleanup)
        staged_records.append(record)
    return {
        "ingestion_session_id": str(ingestion.id),
        "uploads": [
            {
                "id": str(record.id),
                "ingestion_session_id": str(record.ingestion_session_id),
                "file_name": record.display_name,
                "format": record.format,
                "size_bytes": record.size_bytes,
                "sha256": record.sha256,
                "row_count": record.row_count,
                "column_count": record.column_count,
                "headers": record.headers,
                "worksheet_names": record.worksheet_names,
                "status": record.status,
                "created_at": record.created_at.isoformat(),
                "expires_at": record.expires_at.isoformat(),
                "analysis_available": False,
                "analysis_message": "Analysis is unavailable until the approved data contract is integrated.",
            }
            for record in staged_records
        ],
    }
