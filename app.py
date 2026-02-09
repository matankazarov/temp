from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any

from splitter import (
    DEFAULT_ROWS_PER_FILE,
    MAX_ROWS_PER_FILE,
    SplitCancelled,
    SplitResult,
    split_csv_file,
)

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    BaseWindow = TkinterDnD.Tk
    DRAG_AND_DROP_AVAILABLE = True
except Exception:  # noqa: BLE001
    DND_FILES = "DND_Files_Not_Available"
    BaseWindow = tk.Tk
    DRAG_AND_DROP_AVAILABLE = False


class CsvSplitterApp(BaseWindow):
    def __init__(self) -> None:
        super().__init__()
        self.title("CSV Splitter")
        self.geometry("860x720")
        self.minsize(760, 640)

        self.file_path_var = tk.StringVar()
        self.output_dir_var = tk.StringVar(value=str(Path.cwd()))
        self.rows_per_file_var = tk.StringVar(value=str(DEFAULT_ROWS_PER_FILE))
        self.include_header_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Ready")
        self.progress_details_var = tk.StringVar(value="Chunks: 0 | Rows: 0")
        self.progress_percent_var = tk.DoubleVar(value=0.0)

        self.cancel_event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()

        self._build_ui()
        self._setup_drag_and_drop()
        self.after(120, self._process_ui_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=14)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(5, weight=1)

        title_label = ttk.Label(
            root,
            text="CSV Chunk Splitter",
            font=("Segoe UI", 16, "bold"),
        )
        title_label.grid(row=0, column=0, sticky="w")

        subtitle = ttk.Label(
            root,
            text="Drop a CSV file, choose options, and split without loading the whole file into memory.",
        )
        subtitle.grid(row=1, column=0, sticky="w", pady=(0, 10))

        drop_group = ttk.LabelFrame(root, text="Input CSV", padding=10)
        drop_group.grid(row=2, column=0, sticky="nsew")
        drop_group.columnconfigure(0, weight=1)

        self.drop_area = tk.Label(
            drop_group,
            text="Drop CSV here",
            relief="groove",
            borderwidth=2,
            font=("Segoe UI", 14, "bold"),
            anchor="center",
            background="#f4f4f4",
            height=6,
        )
        self.drop_area.grid(row=0, column=0, sticky="ew", padx=2, pady=(0, 8))

        browse_row = ttk.Frame(drop_group)
        browse_row.grid(row=1, column=0, sticky="ew")
        browse_row.columnconfigure(0, weight=1)

        self.file_entry = ttk.Entry(
            browse_row,
            textvariable=self.file_path_var,
            state="readonly",
        )
        self.file_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.browse_button = ttk.Button(
            browse_row,
            text="Browse...",
            command=self._browse_input_file,
        )
        self.browse_button.grid(row=0, column=1, sticky="e")

        options_group = ttk.LabelFrame(root, text="Options", padding=10)
        options_group.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        options_group.columnconfigure(1, weight=1)

        ttk.Label(options_group, text="Rows per file:").grid(row=0, column=0, sticky="w")
        self.rows_entry = ttk.Entry(options_group, textvariable=self.rows_per_file_var, width=20)
        self.rows_entry.grid(row=0, column=1, sticky="w")
        ttk.Label(
            options_group,
            text=f"(1 to {MAX_ROWS_PER_FILE:,}, default {DEFAULT_ROWS_PER_FILE:,})",
        ).grid(row=0, column=2, sticky="w", padx=(8, 0))

        self.include_header_checkbox = ttk.Checkbutton(
            options_group,
            text="Include header in every chunk",
            variable=self.include_header_var,
        )
        self.include_header_checkbox.grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 0))

        ttk.Label(options_group, text="Output folder:").grid(row=2, column=0, sticky="w", pady=(10, 0))

        output_row = ttk.Frame(options_group)
        output_row.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        output_row.columnconfigure(0, weight=1)

        self.output_entry = ttk.Entry(
            output_row,
            textvariable=self.output_dir_var,
            state="readonly",
        )
        self.output_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.output_browse_button = ttk.Button(
            output_row,
            text="Choose...",
            command=self._choose_output_folder,
        )
        self.output_browse_button.grid(row=0, column=1, sticky="e")

        action_row = ttk.Frame(root)
        action_row.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        action_row.columnconfigure(1, weight=1)

        self.start_button = ttk.Button(action_row, text="Start", command=self._start_split)
        self.start_button.grid(row=0, column=0, sticky="w")

        self.cancel_button = ttk.Button(
            action_row,
            text="Cancel",
            command=self._cancel_split,
            state="disabled",
        )
        self.cancel_button.grid(row=0, column=1, sticky="w", padx=(8, 0))

        progress_group = ttk.LabelFrame(root, text="Progress", padding=10)
        progress_group.grid(row=5, column=0, sticky="nsew", pady=(10, 0))
        progress_group.columnconfigure(0, weight=1)
        progress_group.rowconfigure(3, weight=1)

        self.status_label = ttk.Label(progress_group, textvariable=self.status_var)
        self.status_label.grid(row=0, column=0, sticky="w")

        self.progress_bar = ttk.Progressbar(
            progress_group,
            orient="horizontal",
            mode="determinate",
            maximum=100,
            variable=self.progress_percent_var,
        )
        self.progress_bar.grid(row=1, column=0, sticky="ew", pady=(8, 4))

        self.progress_details_label = ttk.Label(progress_group, textvariable=self.progress_details_var)
        self.progress_details_label.grid(row=2, column=0, sticky="w")

        self.log_text = ScrolledText(progress_group, height=14, state="disabled", wrap="word")
        self.log_text.grid(row=3, column=0, sticky="nsew", pady=(8, 0))

        self._append_log("App ready.")
        if DRAG_AND_DROP_AVAILABLE:
            self._append_log("Drag & drop enabled (tkinterdnd2).")
        else:
            self._append_log("Drag & drop unavailable. Use Browse... instead.")
            self.drop_area.configure(text="Drop CSV here\n(Drag & drop unavailable - use Browse...)")

    def _setup_drag_and_drop(self) -> None:
        if not DRAG_AND_DROP_AVAILABLE:
            return
        self.drop_area.drop_target_register(DND_FILES)
        self.drop_area.dnd_bind("<<Drop>>", self._on_drop)

    def _append_log(self, message: str) -> None:
        timestamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{timestamp}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _parse_rows_per_file(self) -> int:
        value = self.rows_per_file_var.get().strip()
        try:
            rows = int(value)
        except ValueError as exc:
            raise ValueError("Rows per file must be an integer.") from exc

        if rows < 1 or rows > MAX_ROWS_PER_FILE:
            raise ValueError(f"Rows per file must be between 1 and {MAX_ROWS_PER_FILE:,}.")
        return rows

    def _set_file_path(self, candidate: str | Path) -> None:
        path = Path(candidate)
        self.file_path_var.set(str(path))
        if path.parent.exists():
            self.output_dir_var.set(str(path.parent))

    def _browse_input_file(self) -> None:
        selected = filedialog.askopenfilename(
            title="Select a CSV file",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if selected:
            self._set_file_path(selected)
            self._append_log(f"Selected input file: {selected}")

    def _choose_output_folder(self) -> None:
        selected = filedialog.askdirectory(
            title="Choose output folder",
            initialdir=self.output_dir_var.get() or str(Path.cwd()),
        )
        if selected:
            self.output_dir_var.set(selected)
            self._append_log(f"Selected output folder: {selected}")

    def _on_drop(self, event: Any) -> None:
        try:
            dropped_items = self.tk.splitlist(event.data)
        except tk.TclError:
            raw = str(getattr(event, "data", "")).strip()
            if raw.startswith("{") and raw.endswith("}"):
                raw = raw[1:-1]
            dropped_items = [raw] if raw else []

        if not dropped_items:
            self._append_log("Drop ignored: no file detected.")
            return

        csv_candidate = None
        for item in dropped_items:
            if Path(item).suffix.lower() == ".csv":
                csv_candidate = item
                break
        if csv_candidate is None:
            csv_candidate = dropped_items[0]

        self._set_file_path(csv_candidate)
        self._append_log(f"Dropped file: {csv_candidate}")

    def _set_running_state(self, running: bool) -> None:
        if running:
            self.start_button.configure(state="disabled")
            self.cancel_button.configure(state="normal")
            self.browse_button.configure(state="disabled")
            self.output_browse_button.configure(state="disabled")
            self.rows_entry.configure(state="disabled")
            self.include_header_checkbox.configure(state="disabled")
        else:
            self.start_button.configure(state="normal")
            self.cancel_button.configure(state="disabled")
            self.browse_button.configure(state="normal")
            self.output_browse_button.configure(state="normal")
            self.rows_entry.configure(state="normal")
            self.include_header_checkbox.configure(state="normal")

    def _start_split(self) -> None:
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return

        try:
            input_path = Path(self.file_path_var.get().strip())
            if not input_path.exists() or not input_path.is_file():
                raise ValueError("Please choose a valid CSV file.")
            if input_path.suffix.lower() != ".csv":
                raise ValueError("Only .csv files are allowed.")

            output_path = Path(self.output_dir_var.get().strip())
            if not output_path:
                raise ValueError("Please choose an output folder.")
            output_path.mkdir(parents=True, exist_ok=True)

            rows_per_file = self._parse_rows_per_file()
            include_header = self.include_header_var.get()
        except ValueError as exc:
            messagebox.showerror("Invalid input", str(exc))
            self._append_log(f"Input error: {exc}")
            return

        self.cancel_event.clear()
        self.status_var.set("Processing...")
        self.progress_percent_var.set(0)
        self.progress_details_var.set("Chunks: 0 | Rows: 0")
        self._append_log(
            f"Starting split: file={input_path.name}, rows_per_file={rows_per_file:,}, "
            f"include_header={include_header}"
        )
        self._set_running_state(True)

        self.worker_thread = threading.Thread(
            target=self._worker_split,
            args=(input_path, output_path, rows_per_file, include_header),
            daemon=True,
        )
        self.worker_thread.start()

    def _cancel_split(self) -> None:
        if self.worker_thread is None or not self.worker_thread.is_alive():
            return
        self.cancel_event.set()
        self.status_var.set("Cancelling...")
        self._append_log("Cancel requested.")

    def _worker_split(
        self,
        input_path: Path,
        output_path: Path,
        rows_per_file: int,
        include_header: bool,
    ) -> None:
        started_at = time.time()

        def emit_progress(payload: dict[str, int | str]) -> None:
            self.ui_queue.put(("progress", payload))

        def emit_log(message: str) -> None:
            self.ui_queue.put(("log", message))

        try:
            result = split_csv_file(
                input_csv_path=input_path,
                output_dir=output_path,
                rows_per_file=rows_per_file,
                include_header=include_header,
                progress_callback=emit_progress,
                log_callback=emit_log,
                cancel_event=self.cancel_event,
            )
            elapsed_seconds = time.time() - started_at
            self.ui_queue.put(("done", {"result": result, "elapsed_seconds": elapsed_seconds}))
        except SplitCancelled as exc:
            self.ui_queue.put(("cancelled", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.ui_queue.put(("error", str(exc)))
        finally:
            self.ui_queue.put(("finished", None))

    def _handle_done(self, result: SplitResult, elapsed_seconds: float) -> None:
        self.progress_percent_var.set(100)
        self.status_var.set("Completed.")
        self.progress_details_var.set(
            f"Chunks: {result.chunks_created:,} | Rows: {result.rows_processed:,}"
        )
        self._append_log(
            "Success. "
            f"Created {result.chunks_created:,} file(s) and processed {result.rows_processed:,} row(s) "
            f"in {elapsed_seconds:.1f}s."
        )
        self._append_log(f"Output folder: {self.output_dir_var.get()}")
        if result.used_encoding_fallback:
            self._append_log("Note: latin-1 encoding fallback was used.")
        messagebox.showinfo(
            "Done",
            (
                f"Split complete.\n\n"
                f"Chunks created: {result.chunks_created:,}\n"
                f"Rows processed: {result.rows_processed:,}\n"
                f"Delimiter: {repr(result.delimiter)}\n"
                f"Output: {self.output_dir_var.get()}"
            ),
        )

    def _process_ui_queue(self) -> None:
        while True:
            try:
                event_name, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break

            if event_name == "log":
                self._append_log(str(payload))
            elif event_name == "progress":
                progress_data = payload if isinstance(payload, dict) else {}
                percent = float(progress_data.get("percent", 0))
                rows = int(progress_data.get("rows_processed", 0))
                chunks = int(progress_data.get("chunks_created", 0))
                message = str(progress_data.get("message", "Processing..."))

                self.progress_percent_var.set(percent)
                self.progress_details_var.set(f"Chunks: {chunks:,} | Rows: {rows:,}")
                self.status_var.set(message)
            elif event_name == "done":
                data = payload if isinstance(payload, dict) else {}
                result = data.get("result")
                elapsed_seconds = float(data.get("elapsed_seconds", 0.0))
                if isinstance(result, SplitResult):
                    self._handle_done(result, elapsed_seconds)
            elif event_name == "cancelled":
                reason = str(payload) if payload else "Split cancelled by user."
                self.status_var.set("Cancelled.")
                self._append_log(reason)
                messagebox.showinfo("Cancelled", "Operation cancelled.")
            elif event_name == "error":
                error_message = str(payload) if payload else "Unknown error."
                self.status_var.set("Failed.")
                self._append_log(f"Error: {error_message}")
                messagebox.showerror("Error", error_message)
            elif event_name == "finished":
                self._set_running_state(False)

        self.after(120, self._process_ui_queue)

    def _on_window_close(self) -> None:
        if self.worker_thread is not None and self.worker_thread.is_alive():
            should_close = messagebox.askyesno(
                "Exit",
                "A split operation is running. Cancel and exit?",
            )
            if not should_close:
                return
            self.cancel_event.set()
        self.destroy()


def main() -> None:
    app = CsvSplitterApp()
    app.mainloop()


if __name__ == "__main__":
    main()
