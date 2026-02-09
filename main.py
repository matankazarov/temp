import csv
import io
import shutil
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

app = FastAPI(title="CSV Splitter")

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
JOBS_DIR = BASE_DIR / "output"
JOBS_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_ROWS_PER_FILE = 1_000_000
MAX_ROWS_PER_FILE = 5_000_000
UPLOAD_READ_CHUNK_SIZE = 1024 * 1024
STATUS_UPDATE_EVERY_ROWS = 10_000

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

jobs_lock = threading.Lock()
jobs: dict[str, dict[str, Any]] = {}


def _safe_filename(filename: str | None) -> str:
    candidate = Path(filename or "uploaded.csv").name
    return candidate or "uploaded.csv"


def _is_csv_filename(filename: str) -> bool:
    return Path(filename).suffix.lower() == ".csv"


def _calculate_progress_percent(bytes_read: int, total_size: int) -> int:
    if total_size <= 0:
        return 0
    return min(99, int((bytes_read / total_size) * 100))


def _detect_dialect(sample_text: str) -> csv.Dialect:
    sniffer = csv.Sniffer()
    try:
        return sniffer.sniff(sample_text, delimiters=",;\t|")
    except csv.Error:
        return csv.get_dialect("excel")


def _update_job(job_id: str, **updates: Any) -> None:
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(updates)


def _get_job(job_id: str) -> dict[str, Any] | None:
    with jobs_lock:
        job = jobs.get(job_id)
        return dict(job) if job is not None else None


async def _save_upload(upload: UploadFile, destination: Path) -> None:
    with destination.open("wb") as out_file:
        while True:
            chunk = await upload.read(UPLOAD_READ_CHUNK_SIZE)
            if not chunk:
                break
            out_file.write(chunk)
    await upload.close()


def _split_csv_and_zip(
    job_id: str,
    source_path: Path,
    original_filename: str,
    rows_per_file: int,
    include_header: bool,
) -> None:
    base_name = Path(original_filename).stem or "output"
    file_size = source_path.stat().st_size

    chunks_dir = source_path.parent / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)

    chunk_paths: list[Path] = []
    chunk_file_handle: io.TextIOWrapper | None = None
    chunk_writer: Any | None = None
    chunk_index = 0
    rows_in_current_chunk = 0
    total_rows_written = 0

    def open_chunk(header_row: list[str], dialect: csv.Dialect) -> None:
        nonlocal chunk_file_handle, chunk_writer, chunk_index, rows_in_current_chunk
        if chunk_file_handle is not None:
            chunk_file_handle.close()

        chunk_index += 1
        chunk_name = f"{base_name}_part{chunk_index:03d}.csv"
        chunk_path = chunks_dir / chunk_name

        chunk_file_handle = chunk_path.open("w", encoding="utf-8", newline="")
        chunk_writer = csv.writer(chunk_file_handle, dialect=dialect)
        if include_header:
            chunk_writer.writerow(header_row)

        rows_in_current_chunk = 0
        chunk_paths.append(chunk_path)
        _update_job(
            job_id,
            chunks_created=chunk_index,
            message=f"Processing chunk {chunk_index}",
        )

    try:
        with source_path.open("rb") as raw_stream:
            text_stream = io.TextIOWrapper(raw_stream, encoding="utf-8-sig", newline="")
            sample_text = text_stream.read(64 * 1024)
            if sample_text == "":
                raise ValueError("The uploaded CSV is empty.")
            text_stream.seek(0)

            dialect = _detect_dialect(sample_text)
            reader = csv.reader(text_stream, dialect)

            header = next(reader, None)
            while header == []:
                header = next(reader, None)
            if header is None:
                raise ValueError("The uploaded CSV is empty.")

            _update_job(
                job_id,
                state="processing",
                message="Processing...",
                progress_percent=0,
            )

            for row in reader:
                if row == []:
                    continue

                if chunk_writer is None or rows_in_current_chunk >= rows_per_file:
                    open_chunk(header, dialect)

                chunk_writer.writerow(row)
                rows_in_current_chunk += 1
                total_rows_written += 1

                if total_rows_written % STATUS_UPDATE_EVERY_ROWS == 0:
                    _update_job(
                        job_id,
                        rows_processed=total_rows_written,
                        chunks_created=chunk_index,
                        progress_percent=_calculate_progress_percent(raw_stream.tell(), file_size),
                        message=f"Processing... ({total_rows_written:,} rows)",
                    )

    finally:
        if chunk_file_handle is not None:
            chunk_file_handle.close()

    if total_rows_written == 0:
        shutil.rmtree(chunks_dir, ignore_errors=True)
        raise ValueError("The CSV has only a header row. Add data rows and try again.")

    _update_job(
        job_id,
        rows_processed=total_rows_written,
        chunks_created=chunk_index,
        progress_percent=99,
        message="Creating ZIP archive...",
    )

    zip_path = source_path.parent / f"{base_name}_split.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for chunk_path in chunk_paths:
            archive.write(chunk_path, arcname=chunk_path.name)

    _update_job(
        job_id,
        state="completed",
        message="Completed",
        rows_processed=total_rows_written,
        chunks_created=chunk_index,
        progress_percent=100,
        zip_path=str(zip_path),
        zip_filename=zip_path.name,
    )


def _run_split_job(job_id: str) -> None:
    job = _get_job(job_id)
    if job is None:
        return

    include_header_raw = job.get("include_header", True)
    if isinstance(include_header_raw, bool):
        include_header = include_header_raw
    else:
        include_header = str(include_header_raw).strip().lower() in {"1", "true", "on", "yes"}

    try:
        _split_csv_and_zip(
            job_id=job_id,
            source_path=Path(job["source_path"]),
            original_filename=job["original_filename"],
            rows_per_file=int(job["rows_per_file"]),
            include_header=include_header,
        )
    except UnicodeDecodeError:
        _update_job(
            job_id,
            state="error",
            message="This file is not UTF-8 encoded. Please upload a UTF-8 CSV.",
            error="encoding_error",
        )
    except Exception as exc:  # noqa: BLE001
        _update_job(
            job_id,
            state="error",
            message=str(exc) or "Failed to split CSV.",
            error="split_failed",
        )


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "default_rows_per_file": DEFAULT_ROWS_PER_FILE,
            "max_rows_per_file": MAX_ROWS_PER_FILE,
        },
    )


@app.post("/split")
async def split_csv(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    rows_per_file: int = Form(DEFAULT_ROWS_PER_FILE),
    include_header: bool = Form(True),
) -> dict[str, Any]:
    if rows_per_file < 1 or rows_per_file > MAX_ROWS_PER_FILE:
        raise HTTPException(
            status_code=400,
            detail=f"Rows per file must be between 1 and {MAX_ROWS_PER_FILE:,}.",
        )

    safe_filename = _safe_filename(file.filename)
    if not _is_csv_filename(safe_filename):
        raise HTTPException(status_code=400, detail="Only .csv files are allowed.")

    job_id = uuid.uuid4().hex
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    source_path = job_dir / safe_filename
    await _save_upload(file, source_path)

    if source_path.stat().st_size == 0:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    with jobs_lock:
        jobs[job_id] = {
            "job_id": job_id,
            "state": "queued",
            "message": "Queued",
            "rows_processed": 0,
            "chunks_created": 0,
            "progress_percent": 0,
            "source_path": str(source_path),
            "original_filename": safe_filename,
            "rows_per_file": rows_per_file,
            "include_header": include_header,
            "zip_path": None,
            "zip_filename": None,
            "error": None,
        }

    background_tasks.add_task(_run_split_job, job_id)

    return {"job_id": job_id, "status": "queued"}


@app.get("/status/{job_id}")
def job_status(job_id: str) -> dict[str, Any]:
    job = _get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    response: dict[str, Any] = {
        "job_id": job["job_id"],
        "state": job["state"],
        "message": job["message"],
        "rows_processed": job["rows_processed"],
        "chunks_created": job["chunks_created"],
        "progress_percent": job["progress_percent"],
    }
    if job["state"] == "completed":
        response["zip_filename"] = job["zip_filename"]
        response["download_url"] = f"/download/{job_id}"
    if job["state"] == "error":
        response["error"] = job["message"]
    return response


@app.get("/download/{job_id}")
def download_job(job_id: str) -> FileResponse:
    job = _get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job["state"] != "completed":
        raise HTTPException(status_code=400, detail="Job is not complete yet.")

    zip_path = Path(job["zip_path"] or "")
    if not zip_path.exists():
        raise HTTPException(status_code=404, detail="ZIP file not available.")

    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=job["zip_filename"] or zip_path.name,
    )
