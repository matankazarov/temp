# CSV Splitter Web App (FastAPI)

Small local web app to upload a large CSV, split it into smaller CSV files, and download all chunks as one ZIP file.

## Features

- Upload a CSV from a single-page UI
- Choose rows per file (default: `1,000,000`)
- Optional checkbox to include header in every chunk (default: ON)
- Processing status with progress, processed row count, and chunk count
- Download ZIP when complete
- Streams CSV line-by-line using Python `csv` module (no full-file read into memory)
- Writes temporary chunk files to disk (`./output/<job_id>/chunks`)
- Preserves CSV delimiter/quoting as much as possible via `csv.Sniffer` + shared dialect

## Project structure

```text
.
├── main.py
├── requirements.txt
├── templates/
│   └── index.html
└── output/                  # created at runtime
```

## Requirements

- Python 3.10+ recommended

## Run locally

1. Create and activate a virtual environment:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Start the app:

   ```bash
   uvicorn main:app --reload
   ```

4. Open:

   ```text
   http://127.0.0.1:8000
   ```

## API endpoints

- `GET /`  
  Single-page UI.

- `POST /split`  
  Form fields:
  - `file`: uploaded CSV file
  - `rows_per_file`: integer (1 .. 5,000,000), default 1,000,000
  - `include_header`: boolean (`true`/`false`), default true

  Returns:
  ```json
  {
    "job_id": "abc123...",
    "status": "queued"
  }
  ```

- `GET /status/{job_id}`  
  Returns current job state (`queued`, `processing`, `completed`, `error`) with progress stats.

- `GET /download/{job_id}`  
  Downloads the generated ZIP after completion.

## Output naming

If input file is `myfile.csv`:

- chunk files:
  - `myfile_part001.csv`
  - `myfile_part002.csv`
  - ...
- zip file:
  - `myfile_split.zip`

## Guardrails

- Rejects non-`.csv` uploads
- Rejects empty files
- Friendly error if CSV has only header row and no data rows
- Validates `rows_per_file` range (max `5,000,000`)
- Expects UTF-8 CSV input (supports BOM via `utf-8-sig`)
- Handles Windows newlines via `newline=""` in CSV reader/writer

## Why 1,000,000 rows?

Excel has a row limit of **1,048,576 rows per worksheet**.  
Using **1,000,000** rows per chunk is a practical default that keeps each chunk under Excel’s limit while leaving room for headers and reducing edge-case issues when sharing files.