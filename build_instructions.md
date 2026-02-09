# Build instructions (single-file executable)

This app is a desktop GUI (`app.py`) and does not require running a web server.

## 1) Prepare environment

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> On Windows PowerShell:
> `.\.venv\Scripts\Activate.ps1`

## 2) Run locally (optional test before packaging)

```bash
python app.py
```

## 3) Build one-file executable with PyInstaller

### Windows

```bash
pyinstaller --onefile --noconsole --name CsvSplitter app.py
```

### macOS

```bash
pyinstaller --onefile --windowed --name CsvSplitter app.py
```

## 4) Output location

PyInstaller places artifacts in:

- `dist/` (final executable)
- `build/` (build temp files)

Use the binary from `dist/`.

## Notes

- `tkinter` ships with standard Python on most installers.  
- Drag & drop uses `tkinterdnd2` when available; Browse mode still works as fallback if drag & drop is unavailable.
