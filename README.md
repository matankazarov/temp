# CSV Splitter Desktop App (Tkinter)

Simple desktop app for splitting a very large CSV into smaller CSV files.

## What it does

- Open app by double-clicking (after packaging)
- Drag and drop a CSV file onto the window (or click **Browse...**)
- Set **rows per file** (default `1,000,000`, allowed `1..5,000,000`)
- Keep header in every chunk (default ON)
- Choose an output folder
- Click **Start** and watch progress

The splitter streams the input line-by-line and writes chunk files incrementally, so it does not load the whole CSV into memory.

## Output naming

For `myfile.csv` the app creates:

- `myfile_part001.csv`
- `myfile_part002.csv`
- ...

## Project files

```text
.
├── app.py
├── splitter.py
├── requirements.txt
└── build_instructions.md
```

## Run from source

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

## Build executable

See `build_instructions.md` for PyInstaller commands.