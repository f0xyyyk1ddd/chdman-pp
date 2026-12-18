"""Core batch conversion engine for CHD, MDF/MDS, BIN/CUE, GDI, and ISO images."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from .detector import (
    CD_SIZE_THRESHOLD_BYTES,
    ImageInfo,
    _read_header_chunk,
    detect_platform_from_bytes,
)

SYNC_PATTERN = b"\x00" + b"\xff" * 10 + b"\x00"
SECTOR_2048 = 2048
SECTOR_2352 = 2352
SECTOR_2448 = 2448
CHUNK_SECTORS = 4096

ProgressCallback = Callable[[float, str], None]


class ConversionMode(str, Enum):
    EXTRACT_READY = "extract_ready"
    PS2_OPL = "ps2_opl"
    COMPRESS_CHD = "compress_chd"


@dataclass(slots=True)
class ConversionResult:
    success: bool
    output_paths: list[Path]
    detected_platform: str
    message: str


def _detect_raw_sector_layout(sample: bytes, total_size: int) -> tuple[int, int]:
    """Return (sector_size, user_data_offset) for raw disc images (.mdf / .bin)."""
    if len(sample) >= 24 and sample[:12] == SYNC_PATTERN:
        mode = sample[15]
        data_offset = 16 if mode == 1 else 24
        if total_size % SECTOR_2448 == 0:
            return SECTOR_2448, data_offset
        if total_size % SECTOR_2352 == 0:
            return SECTOR_2352, data_offset
        return SECTOR_2352, data_offset

    if total_size % SECTOR_2048 == 0:
        return SECTOR_2048, 0
    if total_size % SECTOR_2352 == 0:
        return SECTOR_2352, 16
    if total_size % SECTOR_2448 == 0:
        return SECTOR_2448, 16
    return SECTOR_2048, 0


def raw_image_to_iso(
    src_path: Path,
    dst_path: Path,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    """Stream-convert an .mdf or single-track .bin image into a clean 2048-byte .iso."""
    total_size = src_path.stat().st_size
    if total_size == 0:
        raise ValueError(f"Empty image file: {src_path.name}")

    with src_path.open("rb") as fh:
        sample = fh.read(64)
    sector_size, data_offset = _detect_raw_sector_layout(sample, total_size)

    dst_path.parent.mkdir(parents=True, exist_ok=True)

    # Fast path for already-clean 2048-byte DVD/ISO dumps
    if sector_size == SECTOR_2048 and data_offset == 0:
        buf_size = 4 * 1024 * 1024
        copied = 0
        with src_path.open("rb") as fin, dst_path.open("wb") as fout:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled by user")
                buf = fin.read(buf_size)
                if not buf:
                    break
                fout.write(buf)
                copied += len(buf)
                if progress_cb:
                    progress_cb(min(100.0, copied * 100.0 / total_size), f"Copying {src_path.name}")
        return

    # Raw 2352 / 2448 byte sector extraction -> 2048 byte user data
    read_chunk_bytes = sector_size * CHUNK_SECTORS
    processed = 0
    with src_path.open("rb") as fin, dst_path.open("wb") as fout:
        while True:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")
            buf = fin.read(read_chunk_bytes)
            if not buf:
                break
            usable_len = (len(buf) // sector_size) * sector_size
            mv = memoryview(buf)
            out_chunks = [
                mv[off + data_offset : off + data_offset + SECTOR_2048]
                for off in range(0, usable_len, sector_size)
            ]
            fout.write(b"".join(out_chunks))
            processed += len(buf)
            if progress_cb:
                progress_cb(min(100.0, processed * 100.0 / total_size), f"Converting {src_path.name}")


def _run_chdman(
    chdman_path: Path,
    args: list[str],
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    stage_label: str = "Running chdman",
) -> None:
    """Run chdman subprocess and parse live percentage progress."""
    cmd = [str(chdman_path), *args]
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "bufsize": 1,
        "errors": "replace",
    }
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]

    proc = subprocess.Popen(cmd, **kwargs)
    last_lines: list[str] = []
    pct_re = re.compile(r"(\d+(?:\.\d+)?)%")

    try:
        assert proc.stdout is not None
        while True:
            if cancel_event and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise InterruptedError("Cancelled by user")

            chunk = proc.stdout.readline()
            if not chunk and proc.poll() is not None:
                break
            if not chunk:
                continue

            line = chunk.strip()
            if line:
                last_lines.append(line)
                if len(last_lines) > 20:
                    last_lines.pop(0)

            m = pct_re.search(line)
            if m and progress_cb:
                progress_cb(min(99.9, float(m.group(1))), stage_label)

        rc = proc.wait()
        if rc != 0:
            tail = "\n".join(last_lines[-5:])
            raise RuntimeError(f"chdman failed (code {rc}): {tail}")
    finally:
        if proc.stdout:
            proc.stdout.close()


def _resolve_ps2_opl_target(output_root: Path, filename: str, iso_path: Path) -> Path:
    """Place PS2/generic ISO into DVD/ or CD/ subfolder for OPL / MX4SIO."""
    size_bytes = iso_path.stat().st_size if iso_path.exists() else 0
    header = _read_header_chunk(iso_path)
    _, media = detect_platform_from_bytes(header, size_bytes)
    sub = "DVD" if media == "DVD" or size_bytes > CD_SIZE_THRESHOLD_BYTES else "CD"
    target = output_root / sub / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _safe_move(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    shutil.move(str(src), str(dst))
    return dst


def convert_image(
    info: ImageInfo,
    output_dir: Path,
    mode: ConversionMode,
    chdman_path: Path | None,
    delete_source: bool = False,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ConversionResult:
    """Convert a single queued image according to the selected mode."""
    src = info.primary_path
    stem = src.stem
    output_dir.mkdir(parents=True, exist_ok=True)
    produced: list[Path] = []
    detected_platform = info.platform

    try:
        if mode == ConversionMode.COMPRESS_CHD:
            if not chdman_path:
                raise RuntimeError("chdman not found. Configure path to chdman / chdman.exe.")
            if info.input_format == "chd":
                return ConversionResult(True, [src], detected_platform, "Already CHD (skipped)")

            dst_chd = output_dir / f"{stem}.chd"
            if dst_chd.exists():
                dst_chd.unlink()

            with tempfile.TemporaryDirectory(prefix="chdmanpp_") as tmp:
                tmp_dir = Path(tmp)
                source_for_chd = src
                use_dvd = info.media_type == "DVD" or info.size_bytes > CD_SIZE_THRESHOLD_BYTES

                if info.input_format == "mdf":
                    temp_iso = tmp_dir / f"{stem}.iso"
                    raw_image_to_iso(src, temp_iso, progress_cb, cancel_event)
                    source_for_chd = temp_iso
                    use_dvd = temp_iso.stat().st_size > CD_SIZE_THRESHOLD_BYTES

                subcmd = "createdvd" if (use_dvd and source_for_chd.suffix.lower() == ".iso") else "createcd"
                _run_chdman(
                    chdman_path,
                    [subcmd, "-i", str(source_for_chd), "-o", str(dst_chd), "-f"],
                    progress_cb,
                    cancel_event,
                    f"Compressing {src.name}",
                )
            produced.append(dst_chd)

        else:
            # EXTRACT_READY or PS2_OPL
            want_opl = mode == ConversionMode.PS2_OPL

            if info.input_format == "chd":
                if not chdman_path:
                    raise RuntimeError("chdman not found. Configure path to chdman / chdman.exe.")

                if info.chd_type == "dvd" or info.media_type == "DVD":
                    with tempfile.TemporaryDirectory(prefix="chdmanpp_") as tmp:
                        tmp_iso = Path(tmp) / f"{stem}.iso"
                        _run_chdman(
                            chdman_path,
                            ["extractdvd", "-i", str(src), "-o", str(tmp_iso), "-f"],
                            progress_cb,
                            cancel_event,
                            f"Extracting DVD {src.name}",
                        )
                        header = _read_header_chunk(tmp_iso)
                        detected_platform, _ = detect_platform_from_bytes(header, tmp_iso.stat().st_size)
                        final_dst = (
                            _resolve_ps2_opl_target(output_dir, f"{stem}.iso", tmp_iso)
                            if want_opl
                            else output_dir / f"{stem}.iso"
                        )
                        produced.append(_safe_move(tmp_iso, final_dst))

                elif info.chd_type == "gdrom" or info.media_type == "GD-ROM":
                    dc_dir = output_dir / stem
                    dc_dir.mkdir(parents=True, exist_ok=True)
                    dst_gdi = dc_dir / f"{stem}.gdi"
                    _run_chdman(
                        chdman_path,
                        ["extractcd", "-i", str(src), "-o", str(dst_gdi), "-f"],
                        progress_cb,
                        cancel_event,
                        f"Extracting Dreamcast {src.name}",
                    )
                    produced.append(dst_gdi)

                else:
                    # CD CHD: extract to temp .cue/.bin, and if single-track data -> convert to clean .iso
                    with tempfile.TemporaryDirectory(prefix="chdmanpp_") as tmp:
                        tmp_dir = Path(tmp)
                        tmp_cue = tmp_dir / f"{stem}.cue"
                        _run_chdman(
                            chdman_path,
                            ["extractcd", "-i", str(src), "-o", str(tmp_cue), "-f"],
                            progress_cb,
                            cancel_event,
                            f"Extracting CD {src.name}",
                        )
                        bins = sorted(tmp_dir.glob("*.bin"))
                        if info.track_count <= 1 and len(bins) == 1:
                            tmp_iso = tmp_dir / f"{stem}_clean.iso"
                            raw_image_to_iso(bins[0], tmp_iso, progress_cb, cancel_event)
                            header = _read_header_chunk(tmp_iso)
                            detected_platform, _ = detect_platform_from_bytes(header, tmp_iso.stat().st_size)
                            final_dst = (
                                _resolve_ps2_opl_target(output_dir, f"{stem}.iso", tmp_iso)
                                if want_opl
                                else output_dir / f"{stem}.iso"
                            )
                            produced.append(_safe_move(tmp_iso, final_dst))
                        else:
                            # Multi-track CD (PS1 / Saturn): keep .cue + .bin in subfolder
                            cd_dir = output_dir / stem
                            cd_dir.mkdir(parents=True, exist_ok=True)
                            for f in tmp_dir.iterdir():
                                if f.is_file():
                                    produced.append(_safe_move(f, cd_dir / f.name))

            elif info.input_format in ("mdf", "bin"):
                with tempfile.TemporaryDirectory(prefix="chdmanpp_") as tmp:
                    tmp_iso = Path(tmp) / f"{stem}.iso"
                    raw_image_to_iso(src, tmp_iso, progress_cb, cancel_event)
                    header = _read_header_chunk(tmp_iso)
                    detected_platform, _ = detect_platform_from_bytes(header, tmp_iso.stat().st_size)
                    final_dst = (
                        _resolve_ps2_opl_target(output_dir, f"{stem}.iso", tmp_iso)
                        if want_opl
                        else output_dir / f"{stem}.iso"
                    )
                    produced.append(_safe_move(tmp_iso, final_dst))

            elif info.input_format == "cue":
                if info.track_count <= 1 and len(info.companion_paths) == 1:
                    with tempfile.TemporaryDirectory(prefix="chdmanpp_") as tmp:
                        tmp_iso = Path(tmp) / f"{stem}.iso"
                        raw_image_to_iso(info.companion_paths[0], tmp_iso, progress_cb, cancel_event)
                        header = _read_header_chunk(tmp_iso)
                        detected_platform, _ = detect_platform_from_bytes(header, tmp_iso.stat().st_size)
                        final_dst = (
                            _resolve_ps2_opl_target(output_dir, f"{stem}.iso", tmp_iso)
                            if want_opl
                            else output_dir / f"{stem}.iso"
                        )
                        produced.append(_safe_move(tmp_iso, final_dst))
                else:
                    return ConversionResult(
                        True,
                        [src],
                        detected_platform,
                        "Multi-track CUE+BIN is already ready",
                    )

            elif info.input_format == "iso":
                if want_opl:
                    final_dst = _resolve_ps2_opl_target(output_dir, src.name, src)
                    if src.resolve() != final_dst.resolve():
                        shutil.copy2(src, final_dst)
                    produced.append(final_dst)
                else:
                    return ConversionResult(True, [src], detected_platform, "Already ISO (ready)")

            else:
                return ConversionResult(True, [src], detected_platform, f"Already {info.input_format.upper()} (ready)")

        if delete_source and produced:
            for p in [src, *info.companion_paths]:
                if p.exists() and p.resolve() not in {o.resolve() for o in produced}:
                    p.unlink()

        if progress_cb:
            progress_cb(100.0, "Done")
        out_names = ", ".join(p.name for p in produced[:2])
        return ConversionResult(True, produced, detected_platform, f"-> {out_names}")

    except InterruptedError:
        return ConversionResult(False, produced, detected_platform, "Cancelled")
    except Exception as exc:
        return ConversionResult(False, produced, detected_platform, f"Error: {exc}")
