from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable

DEFAULT_ROWS_PER_FILE = 1_000_000
MAX_ROWS_PER_FILE = 5_000_000
SAMPLE_SIZE_BYTES = 128 * 1024
PROGRESS_UPDATE_EVERY_ROWS = 10_000

ProgressCallback = Callable[[dict[str, int | str]], None]
LogCallback = Callable[[str], None]


class SplitCancelled(Exception):
    """Raised when a running split is cancelled."""


@dataclass
class SplitResult:
    chunks_created: int
    rows_processed: int
    output_files: list[Path]
    delimiter: str
    encoding: str
    used_encoding_fallback: bool


def _log(message: str, log_callback: LogCallback | None) -> None:
    if log_callback is not None:
        log_callback(message)


def _progress(
    progress_callback: ProgressCallback | None,
    *,
    percent: int,
    rows_processed: int,
    chunks_created: int,
    message: str,
) -> None:
    if progress_callback is None:
        return
    progress_callback(
        {
            "percent": max(0, min(100, percent)),
            "rows_processed": rows_processed,
            "chunks_created": chunks_created,
            "message": message,
        }
    )


def _detect_encoding(sample_bytes: bytes) -> tuple[str, bool]:
    try:
        sample_bytes.decode("utf-8-sig")
        return "utf-8-sig", False
    except UnicodeDecodeError:
        sample_bytes.decode("latin-1")
        return "latin-1", True


def _detect_dialect(sample_text: str) -> tuple[csv.Dialect | None, str]:
    sniffer = csv.Sniffer()
    try:
        dialect = sniffer.sniff(sample_text, delimiters=",;\t")
        return dialect, getattr(dialect, "delimiter", ",")
    except csv.Error:
        return None, ","


def split_csv_file(
    input_csv_path: str | Path,
    output_dir: str | Path,
    rows_per_file: int = DEFAULT_ROWS_PER_FILE,
    include_header: bool = True,
    *,
    progress_callback: ProgressCallback | None = None,
    log_callback: LogCallback | None = None,
    cancel_event: Event | None = None,
) -> SplitResult:
    input_path = Path(input_csv_path)
    output_path = Path(output_dir)

    if not input_path.exists() or not input_path.is_file():
        raise ValueError("Input file was not found.")
    if input_path.suffix.lower() != ".csv":
        raise ValueError("Only .csv files are allowed.")
    if rows_per_file < 1 or rows_per_file > MAX_ROWS_PER_FILE:
        raise ValueError(f"Rows per file must be between 1 and {MAX_ROWS_PER_FILE:,}.")

    output_path.mkdir(parents=True, exist_ok=True)

    file_size = input_path.stat().st_size
    if file_size == 0:
        raise ValueError("The CSV file is empty.")

    output_files: list[Path] = []
    active_chunk_handle: io.TextIOWrapper | None = None
    active_writer: csv.writer | None = None

    base_name = input_path.stem or "output"
    chunks_created = 0
    rows_in_current_chunk = 0
    rows_processed = 0

    def cleanup_outputs() -> None:
        for file_path in output_files:
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        with input_path.open("rb") as raw_stream:
            sample_bytes = raw_stream.read(SAMPLE_SIZE_BYTES)
            if not sample_bytes:
                raise ValueError("The CSV file is empty.")

            encoding, used_fallback = _detect_encoding(sample_bytes)
            if used_fallback:
                _log("UTF-8 decoding failed. Falling back to latin-1 encoding.", log_callback)

            sample_text = sample_bytes.decode(encoding)
            detected_dialect, detected_delimiter = _detect_dialect(sample_text)
            if detected_dialect is None:
                _log("Could not confidently detect delimiter. Defaulting to comma.", log_callback)
            else:
                _log(f"Detected delimiter: {repr(detected_delimiter)}", log_callback)

            raw_stream.seek(0)
            with io.TextIOWrapper(raw_stream, encoding=encoding, newline="") as text_stream:
                if detected_dialect is not None:
                    reader = csv.reader(text_stream, dialect=detected_dialect)
                else:
                    reader = csv.reader(text_stream, delimiter=detected_delimiter)

                header = next(reader, None)
                while header == []:
                    header = next(reader, None)
                if header is None:
                    raise ValueError("The CSV file is empty.")

                def open_next_chunk() -> None:
                    nonlocal active_chunk_handle
                    nonlocal active_writer
                    nonlocal chunks_created
                    nonlocal rows_in_current_chunk

                    if active_chunk_handle is not None:
                        active_chunk_handle.close()

                    chunks_created += 1
                    chunk_name = f"{base_name}_part{chunks_created:03d}.csv"
                    chunk_file = output_path / chunk_name

                    active_chunk_handle = chunk_file.open("w", encoding="utf-8", newline="")
                    if detected_dialect is not None:
                        active_writer = csv.writer(active_chunk_handle, dialect=detected_dialect)
                    else:
                        active_writer = csv.writer(
                            active_chunk_handle,
                            delimiter=detected_delimiter,
                            quotechar='"',
                            quoting=csv.QUOTE_MINIMAL,
                            lineterminator="\n",
                        )

                    output_files.append(chunk_file)
                    rows_in_current_chunk = 0

                    if include_header:
                        active_writer.writerow(header)

                    _progress(
                        progress_callback,
                        percent=min(99, int((raw_stream.tell() / file_size) * 100)),
                        rows_processed=rows_processed,
                        chunks_created=chunks_created,
                        message=f"Writing chunk {chunks_created}",
                    )

                for row in reader:
                    if cancel_event is not None and cancel_event.is_set():
                        raise SplitCancelled("Split cancelled by user.")
                    if row == []:
                        continue

                    if active_writer is None or rows_in_current_chunk >= rows_per_file:
                        open_next_chunk()

                    active_writer.writerow(row)
                    rows_in_current_chunk += 1
                    rows_processed += 1

                    if rows_processed % PROGRESS_UPDATE_EVERY_ROWS == 0:
                        _progress(
                            progress_callback,
                            percent=min(99, int((raw_stream.tell() / file_size) * 100)),
                            rows_processed=rows_processed,
                            chunks_created=chunks_created,
                            message=f"Processing... ({rows_processed:,} rows)",
                        )

    except SplitCancelled:
        cleanup_outputs()
        raise
    except csv.Error as exc:
        cleanup_outputs()
        raise ValueError(f"CSV parsing error: {exc}") from exc
    except Exception:
        cleanup_outputs()
        raise
    finally:
        if active_chunk_handle is not None:
            active_chunk_handle.close()

    if rows_processed == 0:
        cleanup_outputs()
        raise ValueError("The CSV has only a header row. Add data rows and try again.")

    _progress(
        progress_callback,
        percent=100,
        rows_processed=rows_processed,
        chunks_created=chunks_created,
        message=f"Done. Created {chunks_created} chunk(s).",
    )

    return SplitResult(
        chunks_created=chunks_created,
        rows_processed=rows_processed,
        output_files=output_files,
        delimiter=detected_delimiter,
        encoding=encoding,
        used_encoding_fallback=used_fallback,
    )
