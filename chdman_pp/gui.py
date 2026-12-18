"""Modern dark GUI for chdman++ built with CustomTkinter."""

from __future__ import annotations

import os
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import __version__
from .converter import ConversionMode, convert_image
from .detector import SUPPORTED_EXTENSIONS, ImageInfo, group_input_paths, inspect_image
from .tools import find_chdman, get_chdman_version

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

MODE_LABELS = {
    "Распаковать (Готовые образы)": ConversionMode.EXTRACT_READY,
    "PS2 OPL (ISO -> DVD / CD)": ConversionMode.PS2_OPL,
    "Сжать в CHD (архив)": ConversionMode.COMPRESS_CHD,
}


@dataclass
class QueueRowWidgets:
    frame: ctk.CTkFrame
    platform_lbl: ctk.CTkLabel
    status_lbl: ctk.CTkLabel
    progress_bar: ctk.CTkProgressBar


class ChdmanPlusPlusApp(ctk.CTk):
    """Main desktop window for batch disc image detection and conversion."""

    def __init__(self) -> None:
        super().__init__()
        self.title(f"chdman++ v{__version__}  —  Batch Disc Image Converter")
        self.geometry("1040x700")
        self.minsize(880, 580)
        self.configure(fg_color="#111215")

        self.chdman_path: Path | None = find_chdman()
        self.items: list[ImageInfo] = []
        self.row_widgets: dict[Path, QueueRowWidgets] = {}
        self.ui_queue: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.is_running = False
        self.output_dir: Path | None = None

        self._build_ui()
        self._refresh_chdman_badge()
        self.after(100, self._poll_ui_queue)

    def _build_ui(self) -> None:
        # Top Header
        header = ctk.CTkFrame(self, fg_color="#181A20", corner_radius=12)
        header.pack(fill="x", padx=16, pady=(14, 8))

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.pack(side="left", padx=16, pady=12)
        ctk.CTkLabel(
            title_box,
            text="chdman++",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#F3F4F6",
        ).pack(side="left")
        ctk.CTkLabel(
            title_box,
            text="  PS2 / Dreamcast / PS1 / Saturn Batch Tool",
            font=ctk.CTkFont(size=13),
            text_color="#9CA3AF",
        ).pack(side="left", padx=(6, 0), pady=(4, 0))

        chd_box = ctk.CTkFrame(header, fg_color="transparent")
        chd_box.pack(side="right", padx=16, pady=10)
        self.chd_badge = ctk.CTkLabel(
            chd_box,
            text="chdman: checking...",
            font=ctk.CTkFont(size=12, weight="bold"),
            corner_radius=8,
            padx=10,
            pady=4,
        )
        self.chd_badge.pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            chd_box,
            text="Указать chdman",
            width=120,
            height=30,
            fg_color="#2A2D37",
            hover_color="#373B48",
            command=self._browse_chdman,
        ).pack(side="left")

        # Controls Bar
        controls = ctk.CTkFrame(self, fg_color="#181A20", corner_radius=12)
        controls.pack(fill="x", padx=16, pady=6)

        row1 = ctk.CTkFrame(controls, fg_color="transparent")
        row1.pack(fill="x", padx=14, pady=(12, 6))

        ctk.CTkButton(
            row1,
            text="+ Добавить файлы",
            width=150,
            height=34,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            command=self._add_files,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row1,
            text="+ Добавить папку",
            width=150,
            height=34,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            command=self._add_folder,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row1,
            text="Очистить",
            width=100,
            height=34,
            fg_color="#2A2D37",
            hover_color="#3F282B",
            command=self._clear_queue,
        ).pack(side="left")

        self.mode_var = ctk.StringVar(value="PS2 OPL (ISO -> DVD / CD)")
        ctk.CTkOptionMenu(
            row1,
            values=list(MODE_LABELS.keys()),
            variable=self.mode_var,
            width=260,
            height=34,
            fg_color="#22252E",
            button_color="#2F3442",
        ).pack(side="right")
        ctk.CTkLabel(row1, text="Режим:", text_color="#9CA3AF").pack(side="right", padx=(0, 8))

        row2 = ctk.CTkFrame(controls, fg_color="transparent")
        row2.pack(fill="x", padx=14, pady=(4, 12))

        ctk.CTkLabel(row2, text="Папка вывода:", text_color="#9CA3AF").pack(side="left")
        self.out_label = ctk.CTkLabel(
            row2,
            text="Рядом с исходниками (папка output/)",
            text_color="#D1D5DB",
            font=ctk.CTkFont(size=12),
        )
        self.out_label.pack(side="left", padx=(8, 10))
        ctk.CTkButton(
            row2,
            text="Выбрать...",
            width=95,
            height=28,
            fg_color="#2A2D37",
            hover_color="#373B48",
            command=self._choose_output_dir,
        ).pack(side="left")

        self.delete_src_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            row2,
            text="Удалять исходники после успеха",
            variable=self.delete_src_var,
            font=ctk.CTkFont(size=12),
        ).pack(side="right", padx=(12, 0))

        self.workers_var = ctk.StringVar(value=str(min(2, max(1, (os.cpu_count() or 2) // 2))))
        ctk.CTkOptionMenu(
            row2,
            values=["1", "2", "3", "4"],
            variable=self.workers_var,
            width=64,
            height=28,
            fg_color="#22252E",
            button_color="#2F3442",
        ).pack(side="right")
        ctk.CTkLabel(row2, text="Потоки:", text_color="#9CA3AF", font=ctk.CTkFont(size=12)).pack(
            side="right", padx=(0, 6)
        )

        # Queue Header
        q_header = ctk.CTkFrame(self, fg_color="#181A20", corner_radius=8, height=32)
        q_header.pack(fill="x", padx=16, pady=(6, 2))
        q_header.pack_propagate(False)
        ctk.CTkLabel(q_header, text="Файл", width=360, anchor="w", text_color="#9CA3AF", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=(14, 6))
        ctk.CTkLabel(q_header, text="Формат", width=70, anchor="w", text_color="#9CA3AF", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=6)
        ctk.CTkLabel(q_header, text="Платформа", width=180, anchor="w", text_color="#9CA3AF", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=6)
        ctk.CTkLabel(q_header, text="Размер", width=85, anchor="w", text_color="#9CA3AF", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=6)
        ctk.CTkLabel(q_header, text="Статус / Прогресс", anchor="w", text_color="#9CA3AF", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=6)

        # Scrollable Queue List
        self.queue_scroll = ctk.CTkScrollableFrame(self, fg_color="#15171C", corner_radius=12)
        self.queue_scroll.pack(fill="both", expand=True, padx=16, pady=4)

        # Bottom Bar: Progress + Start/Stop + Log
        bottom = ctk.CTkFrame(self, fg_color="#181A20", corner_radius=12)
        bottom.pack(fill="x", padx=16, pady=(6, 14))

        action_row = ctk.CTkFrame(bottom, fg_color="transparent")
        action_row.pack(fill="x", padx=14, pady=(10, 6))

        self.start_btn = ctk.CTkButton(
            action_row,
            text="▶ Запустить конвертацию",
            width=210,
            height=38,
            fg_color="#10B981",
            hover_color="#059669",
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._start_batch,
        )
        self.start_btn.pack(side="left", padx=(0, 8))

        self.stop_btn = ctk.CTkButton(
            action_row,
            text="⏹ Стоп",
            width=95,
            height=38,
            fg_color="#EF4444",
            hover_color="#DC2626",
            state="disabled",
            command=self._stop_batch,
        )
        self.stop_btn.pack(side="left", padx=(0, 14))

        self.global_progress = ctk.CTkProgressBar(action_row, height=14)
        self.global_progress.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.global_progress.set(0)

        self.summary_lbl = ctk.CTkLabel(action_row, text="Очередь пуста", text_color="#9CA3AF", width=160, anchor="e")
        self.summary_lbl.pack(side="right")

        self.log_box = ctk.CTkTextbox(bottom, height=90, fg_color="#111215", text_color="#D1D5DB", font=ctk.CTkFont(family="Menlo", size=11))
        self.log_box.pack(fill="x", padx=14, pady=(0, 12))
        self._log("Готов к работе. Добавь .chd / .mdf / .bin / .cue / .iso файлы или папку.")

    def _log(self, msg: str) -> None:
        self.log_box.insert("end", f"{msg}\n")
        self.log_box.see("end")

    def _refresh_chdman_badge(self) -> None:
        if self.chdman_path and self.chdman_path.is_file():
            ver = get_chdman_version(self.chdman_path) or self.chdman_path.name
            self.chd_badge.configure(text=f"✓ {ver[:34]}", fg_color="#064E3B", text_color="#6EE7B7")
        else:
            self.chd_badge.configure(
                text="⚠ chdman не найден (нужен для .chd)",
                fg_color="#7F1D1D",
                text_color="#FCA5A5",
            )

    def _browse_chdman(self) -> None:
        chosen = filedialog.askopenfilename(title="Выбери chdman / chdman.exe")
        if chosen:
            self.chdman_path = Path(chosen)
            self._refresh_chdman_badge()
            self._log(f"Установлен путь к chdman: {self.chdman_path}")

    def _choose_output_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Папка для готовых образов")
        if chosen:
            self.output_dir = Path(chosen)
            self.out_label.configure(text=str(self.output_dir))

    def _add_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS))
        chosen = filedialog.askopenfilenames(
            title="Выбери образы игр",
            filetypes=[("Disc Images", exts), ("All files", "*.*")],
        )
        if chosen:
            self._enqueue_paths([Path(p) for p in chosen])

    def _add_folder(self) -> None:
        chosen = filedialog.askdirectory(title="Выбери папку с образами")
        if not chosen:
            return
        folder = Path(chosen)
        found = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
        self._enqueue_paths(found)

    def _enqueue_paths(self, raw_paths: list[Path]) -> None:
        grouped = group_input_paths(raw_paths)
        existing = {item.primary_path.resolve() for item in self.items}
        new_paths = [p for p in grouped if p.resolve() not in existing]
        if not new_paths:
            return

        self._log(f"Сканирую {len(new_paths)} файл(ов)...")

        def _worker() -> None:
            for p in new_paths:
                info = inspect_image(p, self.chdman_path)
                self.ui_queue.put(("add_row", info))

        threading.Thread(target=_worker, daemon=True).start()

    def _render_row(self, info: ImageInfo) -> None:
        if info.primary_path in self.row_widgets:
            return
        self.items.append(info)

        row = ctk.CTkFrame(self.queue_scroll, fg_color="#1D2028", corner_radius=8, height=40)
        row.pack(fill="x", pady=3, padx=4)
        row.pack_propagate(False)

        name = info.primary_path.name
        short_name = name if len(name) <= 44 else name[:41] + "..."
        ctk.CTkLabel(row, text=short_name, width=360, anchor="w", text_color="#F3F4F6").pack(side="left", padx=(10, 6))
        ctk.CTkLabel(row, text=info.input_format.upper(), width=70, anchor="w", text_color="#93C5FD", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=6)
        plat_lbl = ctk.CTkLabel(row, text=info.platform, width=180, anchor="w", text_color="#D1D5DB")
        plat_lbl.pack(side="left", padx=6)
        ctk.CTkLabel(row, text=info.size_human, width=85, anchor="w", text_color="#9CA3AF").pack(side="left", padx=6)

        bar = ctk.CTkProgressBar(row, width=110, height=10)
        bar.pack(side="left", padx=(6, 8))
        bar.set(0)

        status_lbl = ctk.CTkLabel(row, text="В очереди", anchor="w", text_color="#9CA3AF", font=ctk.CTkFont(size=12))
        status_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.row_widgets[info.primary_path] = QueueRowWidgets(row, plat_lbl, status_lbl, bar)
        self.summary_lbl.configure(text=f"В очереди: {len(self.items)}")

    def _clear_queue(self) -> None:
        if self.is_running:
            return
        for rw in self.row_widgets.values():
            rw.frame.destroy()
        self.row_widgets.clear()
        self.items.clear()
        self.global_progress.set(0)
        self.summary_lbl.configure(text="Очередь пуста")

    def _start_batch(self) -> None:
        if not self.items:
            messagebox.showinfo("chdman++", "Сначала добавь образы в очередь.")
            return
        if self.is_running:
            return

        mode = MODE_LABELS[self.mode_var.get()]
        needs_chdman = mode == ConversionMode.COMPRESS_CHD or any(i.input_format == "chd" for i in self.items)
        if needs_chdman and not (self.chdman_path and self.chdman_path.is_file()):
            messagebox.showwarning(
                "Нужен chdman",
                "В очереди есть .chd (или выбран режим сжатия в CHD), но chdman не найден.\n"
                "Укажи путь к chdman / chdman.exe кнопкой в правом верхнем углу.",
            )
            return

        self.is_running = True
        self.cancel_event.clear()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.global_progress.set(0)

        workers = int(self.workers_var.get())
        delete_src = self.delete_src_var.get()
        items_snapshot = list(self.items)

        def _batch_worker() -> None:
            done_count = 0
            ok_count = 0
            total = len(items_snapshot)

            def _run_one(info: ImageInfo) -> None:
                nonlocal done_count, ok_count
                if self.cancel_event.is_set():
                    return
                out_dir = self.output_dir or (info.primary_path.parent / "output")

                def _pcb(pct: float, stage: str) -> None:
                    self.ui_queue.put(("row_progress", info.primary_path, pct / 100.0, stage))

                res = convert_image(
                    info=info,
                    output_dir=out_dir,
                    mode=mode,
                    chdman_path=self.chdman_path,
                    delete_source=delete_src,
                    progress_cb=_pcb,
                    cancel_event=self.cancel_event,
                )
                done_count += 1
                if res.success:
                    ok_count += 1
                self.ui_queue.put(("row_done", info.primary_path, res, done_count, total))

            with ThreadPoolExecutor(max_workers=workers) as pool:
                for info in items_snapshot:
                    pool.submit(_run_one, info)

            self.ui_queue.put(("batch_done", ok_count, total))

        threading.Thread(target=_batch_worker, daemon=True).start()

    def _stop_batch(self) -> None:
        self.cancel_event.set()
        self._log("Остановка... завершаю текущие процессы.")

    def _poll_ui_queue(self) -> None:
        try:
            while True:
                event = self.ui_queue.get_nowait()
                kind = event[0]

                if kind == "add_row":
                    self._render_row(event[1])

                elif kind == "row_progress":
                    _, path, frac, stage = event
                    rw = self.row_widgets.get(path)
                    if rw:
                        rw.progress_bar.set(frac)
                        rw.status_lbl.configure(text=f"{int(frac * 100)}% • {stage}", text_color="#93C5FD")

                elif kind == "row_done":
                    _, path, res, done_count, total = event
                    rw = self.row_widgets.get(path)
                    if rw:
                        rw.platform_lbl.configure(text=res.detected_platform)
                        rw.progress_bar.set(1.0 if res.success else 0.0)
                        color = "#6EE7B7" if res.success else "#FCA5A5"
                        rw.status_lbl.configure(text=res.message, text_color=color)
                    self.global_progress.set(done_count / max(total, 1))
                    self.summary_lbl.configure(text=f"Готово: {done_count} / {total}")
                    self._log(f"[{'OK' if res.success else 'ERR'}] {path.name}: {res.message}")

                elif kind == "batch_done":
                    _, ok_count, total = event
                    self.is_running = False
                    self.start_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self._log(f"Завершено: {ok_count} из {total} успешно.")

        except queue.Empty:
            pass
        self.after(100, self._poll_ui_queue)


def run_gui() -> None:
    app = ChdmanPlusPlusApp()
    app.mainloop()
