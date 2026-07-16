"""
pending_dialog.py

Lists every capture in pending_attachments.py's queue -- Wink couldn't
automatically attach it to Anki after exhausting its own retries (see
capture_common._attach_with_retry) -- with a Retry and Discard button per
row. Opened by clicking pending_overlay.py's warning badge.

Retry re-runs the exact same processing pipeline a live capture would have
used (see ffmpeg_capture.retry_pending_attachment()) on a background
thread, so a slow ffmpeg re-encode or AnkiConnect retry-with-backoff never
blocks the dialog's own UI -- results come back through this dialog's own
small thread-safe queue, the same push/poll pattern window.py uses for the
main window, just scoped to this dialog's own lifetime instead of the
whole app's.

Deferred `import window` (rather than a normal top-of-file import) for
build_titlebar()/_force_foreground()/the dark-theme color constants --
window.py is what opens this dialog, so a module-level import here would
risk a circular import depending on load order. By the time this dialog is
actually instantiated (a user clicking the pending badge, well after
startup), window.py is already fully loaded in sys.modules regardless, so
the deferred import is always cheap and safe.
"""

import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import ffmpeg_capture
import pending_attachments

logger = logging.getLogger("wink")

_MODE_LABELS = {"video": "Video", "audio": "Audio", "everything": "Everything", "screenshot": "Screenshot"}


def _format_ts(ts):
    if not ts:
        return "unknown time"
    try:
        # Strip a leading zero off the hour (Windows' strftime has no
        # portable "%-I") without pulling in a platform-specific format code.
        text = time.strftime("%b %d, %I:%M %p", time.localtime(ts))
        return text[1:] if text.startswith("0") else text
    except Exception:
        return "unknown time"


class PendingDialog(tk.Toplevel):
    def __init__(self, parent, cfg, on_change):
        super().__init__(parent)
        import window as _window  # deferred -- see this module's docstring
        self._window_module = _window

        self.cfg = cfg
        self.on_change = on_change
        self._queue = queue.Queue()
        self._row_widgets = {}  # corr_id -> {"frame", "status_var", "retry_btn", "discard_btn"}
        self._empty_label = None

        self.configure(bg=_window.BG)
        self.overrideredirect(True)
        self.transient(parent)
        self.geometry(f"+{parent.winfo_x() + 40}+{parent.winfo_y() + 40}")

        _window.build_titlebar(self, "Pending Re-insertions", on_close=self.destroy)
        self.body = tk.Frame(self, bg=_window.BG)
        self.body.pack(fill="both", expand=True)

        self._build_form()

        self.update_idletasks()
        height = min(self.winfo_reqheight(), 560)
        self.geometry(f"480x{height}")

        # Same reasoning as SettingsDialog for skipping grab_set() and
        # forcing OS-level foreground focus -- see its docstring in
        # window.py.
        self.deiconify()
        self.wait_visibility()
        self.lift()
        self.focus_force()
        _window._force_foreground(self)
        self.bind("<Button-1>", lambda _e: _window._force_foreground(self))
        self.bind("<FocusIn>", lambda _e: _window._force_foreground(self))

        self.after(100, self._poll_queue)

    def _build_form(self):
        entries = pending_attachments.list_pending()
        if not entries:
            self._show_empty_state()
            return

        ttk.Label(
            self.body,
            text="These captures couldn't be automatically attached to Anki. "
                 "Retry now, or Discard to give up on one for good.",
            style="Muted.TLabel", wraplength=440, justify="left",
        ).pack(anchor="w", padx=16, pady=(14, 8))

        list_frame = ttk.Frame(self.body)
        list_frame.pack(fill="both", expand=True, padx=(16, 0), pady=(0, 12))

        canvas = tk.Canvas(list_frame, bg=self._window_module.BG, highlightthickness=0)
        vscroll = ttk.Scrollbar(list_frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vscroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        vscroll.pack(side="right", fill="y")

        self._rows_frame = ttk.Frame(canvas)
        canvas_window = canvas.create_window((0, 0), window=self._rows_frame, anchor="nw")

        def _on_frame_configure(_e):
            canvas.configure(scrollregion=canvas.bbox("all"))
        self._rows_frame.bind("<Configure>", _on_frame_configure)

        def _on_canvas_configure(e):
            canvas.itemconfig(canvas_window, width=e.width)
        canvas.bind("<Configure>", _on_canvas_configure)

        for entry in entries:
            self._build_row(self._rows_frame, entry)

    def _show_empty_state(self):
        self._empty_label = ttk.Label(
            self.body, text="Nothing pending -- every capture has been attached.", style="Muted.TLabel",
        )
        self._empty_label.pack(padx=16, pady=20)

    def _build_row(self, parent, entry):
        corr_id = entry["corr_id"]
        row = ttk.Frame(parent, style="Panel.TFrame")
        row.pack(fill="x", pady=(0, 8), padx=(0, 16))

        mode_label = _MODE_LABELS.get(entry["mode"], entry["mode"])
        header = f"{mode_label} -- {_format_ts(entry.get('created_ts'))}"
        ttk.Label(row, text=header, style="Panel.TLabel", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=10, pady=(8, 0)
        )

        note_bit = f"Note {entry['note_id']}" if entry.get("note_id") else "Note not yet resolved"
        attempts = entry.get("attempts", 1)
        meta_text = f"{note_bit}  ·  {attempts} attempt{'s' if attempts != 1 else ''} so far"
        ttk.Label(row, text=meta_text, style="PanelMuted.TLabel").pack(anchor="w", padx=10)

        error_text = (entry.get("last_error") or entry.get("error") or "").strip()
        if len(error_text) > 200:
            error_text = error_text[:197] + "..."
        ttk.Label(row, text=error_text, style="PanelMuted.TLabel", wraplength=380, justify="left").pack(
            anchor="w", padx=10, pady=(2, 6)
        )

        status_var = tk.StringVar(value="")
        ttk.Label(row, textvariable=status_var, style="PanelMuted.TLabel", wraplength=380, justify="left").pack(
            anchor="w", padx=10
        )

        btn_row = ttk.Frame(row, style="Panel.TFrame")
        btn_row.pack(anchor="w", padx=10, pady=(4, 10))
        retry_btn = ttk.Button(btn_row, text="Retry", command=lambda: self._retry(corr_id))
        retry_btn.pack(side="left")
        discard_btn = ttk.Button(btn_row, text="Discard", command=lambda: self._discard(corr_id))
        discard_btn.pack(side="left", padx=(8, 0))

        self._row_widgets[corr_id] = {
            "frame": row, "status_var": status_var, "retry_btn": retry_btn, "discard_btn": discard_btn,
        }

    def _retry(self, corr_id):
        widgets = self._row_widgets.get(corr_id)
        if not widgets:
            return

        entries = {e["corr_id"]: e for e in pending_attachments.list_pending()}
        entry = entries.get(corr_id)
        if entry is None:
            widgets["status_var"].set("This entry no longer exists (already resolved elsewhere).")
            return

        widgets["retry_btn"].config(state="disabled")
        widgets["discard_btn"].config(state="disabled")
        widgets["status_var"].set("Retrying...")

        cfg = self.cfg

        def worker():
            try:
                note_id = ffmpeg_capture.retry_pending_attachment(cfg, entry)
                self._queue.put(("retry_result", (corr_id, True, note_id)))
            except Exception as e:
                logger.warning("[%s] Manual retry failed: %s", corr_id, e)
                self._queue.put(("retry_result", (corr_id, False, str(e))))

        threading.Thread(target=worker, daemon=True).start()

    def _discard(self, corr_id):
        pending_attachments.remove_pending(corr_id)
        self._remove_row(corr_id)
        self.on_change()

    def _remove_row(self, corr_id):
        widgets = self._row_widgets.pop(corr_id, None)
        if widgets:
            widgets["frame"].destroy()
        if not self._row_widgets and self._empty_label is None:
            for child in self.body.winfo_children():
                child.destroy()
            self._show_empty_state()

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "retry_result":
                    corr_id, success, detail = payload
                    widgets = self._row_widgets.get(corr_id)
                    if widgets is None:
                        continue
                    if success:
                        widgets["status_var"].set(f"Attached to note {detail}." if detail else "Attached.")
                        self._remove_row(corr_id)
                        self.on_change()
                    else:
                        short = (detail or "").strip()
                        if len(short) > 200:
                            short = short[:197] + "..."
                        widgets["status_var"].set(f"Failed again: {short}")
                        widgets["retry_btn"].config(state="normal")
                        widgets["discard_btn"].config(state="normal")
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(150, self._poll_queue)
