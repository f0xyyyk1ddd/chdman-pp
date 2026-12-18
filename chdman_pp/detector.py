"""Automatic disc image format and console platform detection."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_EXTENSIONS = {".chd", ".iso", ".mdf", ".mds", ".bin", ".cue", ".gdi", ".cdi"}
CD_SIZE_THRESHOLD_BYTES = 750 * 1024 * 1024  # 750 MiB separates CD from DVD images


@dataclass(slots=True)
class ImageInfo:
    """Detected metadata for a queued disc image."""

    primary_path: Path
    companion_paths: list[Path]
    input_format: str  # chd, iso, mdf, cue, gdi, cdi, bin
    platform: str  # PS2 DVD, PS2 CD, PS1, Dreamcast, Sega Saturn, Sega CD, PSP, GameCube, Wii, Generic DVD, Generic CD
    media_type: str  # DVD, CD, GD-ROM, Unknown
    size_bytes: int
    track_count: int = 1
    chd_type: str = ""  # dvd, cd, gdrom

    @property
    def size_human(self) -> str:
        size = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if size < 1024 or unit == "TB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return f"{self.size_bytes} B"


def _read_header_chunk(path: Path, max_bytes: int = 512 * 1024) -> bytes:
    try:
        with path.open("rb") as fh:
            return fh.read(max_bytes)
    except OSError:
        return b""


def detect_platform_from_bytes(chunk: bytes, size_bytes: int) -> tuple[str, str]:
    """Identify console platform and media type from raw disc header bytes."""
    if not chunk:
        media = "DVD" if size_bytes > CD_SIZE_THRESHOLD_BYTES else "CD"
        return (f"Generic {media}", media)

    # GameCube / Wii magic words at 0x1C and 0x18
    if len(chunk) >= 0x20:
        if chunk[0x1C:0x20] == b"\xc2\x33\x9f\x3d":
            return ("GameCube", "DVD")
        if chunk[0x18:0x1C] == b"\x5d\x1c\x9e\xa3":
            return ("Wii", "DVD")

    upper = chunk.upper()

    if b"SEGA SEGAKATANA" in upper:
        return ("Dreamcast", "GD-ROM")
    if b"SEGA SEGASATURN" in upper:
        return ("Sega Saturn", "CD")
    if b"SEGADISCSYSTEM" in upper:
        return ("Sega CD", "CD")
    if b"PSP GAME" in upper:
        return ("PSP", "DVD")

    # PlayStation 2 vs PlayStation 1
    if b"BOOT2 = CDROM0:" in upper or b"BOOT2=CDROM0:" in upper:
        media = "DVD" if size_bytes > CD_SIZE_THRESHOLD_BYTES else "CD"
        return (f"PS2 {media}", media)

    if b"PLAYSTATION" in upper:
        if b"CD001" in upper and size_bytes > CD_SIZE_THRESHOLD_BYTES:
            return ("PS2 DVD", "DVD")
        if b"BOOT = CDROM:" in upper or b"BOOT=CDROM:" in upper:
            return ("PS1", "CD")
        media = "DVD" if size_bytes > CD_SIZE_THRESHOLD_BYTES else "CD"
        return (f"PS2 {media}" if media == "DVD" else "PS1 / PS2 CD", media)

    media = "DVD" if size_bytes > CD_SIZE_THRESHOLD_BYTES else "CD"
    return (f"Generic {media}", media)


def _inspect_chd(path: Path, chdman_path: Path | None) -> tuple[str, str, int, str]:
    """Query `chdman info` to classify a CHD as DVD, GD-ROM, or CD."""
    size_bytes = path.stat().st_size if path.exists() else 0
    if not chdman_path:
        media = "DVD" if size_bytes > 650 * 1024 * 1024 else "CD"
        return (f"CHD ({media}?)", media, 1, media.lower())

    try:
        kwargs: dict = {"capture_output": True, "text": True, "timeout": 10}
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        proc = subprocess.run([str(chdman_path), "info", "-i", str(path)], **kwargs)
        out = proc.stdout or ""
    except Exception:
        media = "DVD" if size_bytes > 650 * 1024 * 1024 else "CD"
        return (f"CHD ({media}?)", media, 1, media.lower())

    logical_bytes = size_bytes
    m_size = re.search(r"Logical size:\s*([\d,]+)\s*bytes", out)
    if m_size:
        logical_bytes = int(m_size.group(1).replace(",", ""))

    tracks = re.findall(r"TRACK:(\d+)\s+TYPE:([^\s]+)", out)
    track_count = len(tracks) if tracks else 1
    out_upper = out.upper()

    if "GD-ROM" in out_upper or "CHGD" in out_upper or any("GDROM" in t[1].upper() for t in tracks):
        return ("Dreamcast (CHD)", "GD-ROM", track_count, "gdrom")

    if "CHDVD" in out_upper or "TAG='DVD" in out_upper or logical_bytes > CD_SIZE_THRESHOLD_BYTES:
        # PS2 DVD images are the overwhelming majority of >750MB DVD CHDs
        return ("DVD (PS2 / DVD)", "DVD", track_count, "dvd")

    if track_count > 1:
        return ("CD Multi-Track (PS1/Saturn)", "CD", track_count, "cd")

    return ("CD (PS1 / PS2 CD)", "CD", track_count, "cd")


def _parse_cue_tracks(cue_path: Path) -> tuple[list[Path], int]:
    """Return referenced bin files and track count from a .cue sheet."""
    companions: list[Path] = []
    track_count = 0
    try:
        text = cue_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return companions, 1

    for line in text.splitlines():
        stripped = line.strip()
        m_file = re.match(r'^FILE\s+"([^"]+)"', stripped, re.IGNORECASE)
        if not m_file:
            m_file = re.match(r"^FILE\s+(\S+)", stripped, re.IGNORECASE)
        if m_file:
            ref = cue_path.parent / m_file.group(1)
            if ref.exists() and ref not in companions:
                companions.append(ref)
        if re.match(r"^TRACK\s+\d+", stripped, re.IGNORECASE):
            track_count += 1

    return companions, max(track_count, 1)


def _parse_gdi_tracks(gdi_path: Path) -> tuple[list[Path], int]:
    companions: list[Path] = []
    try:
        lines = [ln.strip() for ln in gdi_path.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
    except OSError:
        return companions, 1

    track_count = int(lines[0]) if lines and lines[0].isdigit() else max(len(lines) - 1, 1)
    for ln in lines[1:]:
        parts = re.findall(r'"([^"]+)"|(\S+)', ln)
        tokens = [a or b for a, b in parts]
        if len(tokens) >= 5:
            ref = gdi_path.parent / tokens[4]
            if ref.exists() and ref not in companions:
                companions.append(ref)
    return companions, track_count


def group_input_paths(paths: list[Path]) -> list[Path]:
    """Deduplicate paired disc files (e.g. .mds+.mdf -> .mdf, .cue+.bin -> .cue)."""
    resolved = [p.resolve() for p in paths if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
    by_stem_dir: dict[tuple[Path, str], set[str]] = {}
    for p in resolved:
        by_stem_dir.setdefault((p.parent, p.stem.lower()), set()).add(p.suffix.lower())

    cue_referenced: set[Path] = set()
    for p in resolved:
        if p.suffix.lower() == ".cue":
            bins, _ = _parse_cue_tracks(p)
            cue_referenced.update(b.resolve() for b in bins)
        elif p.suffix.lower() == ".gdi":
            bins, _ = _parse_gdi_tracks(p)
            cue_referenced.update(b.resolve() for b in bins)

    result: list[Path] = []
    seen: set[Path] = set()
    for p in resolved:
        ext = p.suffix.lower()
        key = (p.parent, p.stem.lower())
        siblings = by_stem_dir.get(key, set())

        # Prefer .mdf over .mds when both are selected
        if ext == ".mds" and ".mdf" in siblings:
            continue
        # Prefer .cue / .gdi over .bin/.raw when paired
        if ext == ".bin" and (p in cue_referenced or ".cue" in siblings):
            continue
        if p not in seen:
            seen.add(p)
            result.append(p)
    return result


def inspect_image(path: Path, chdman_path: Path | None = None) -> ImageInfo:
    """Inspect a disc image and return its platform, media type, and companion files."""
    ext = path.suffix.lower()
    size_bytes = path.stat().st_size if path.exists() else 0

    if ext == ".chd":
        platform, media, tracks, chd_type = _inspect_chd(path, chdman_path)
        return ImageInfo(
            primary_path=path,
            companion_paths=[],
            input_format="chd",
            platform=platform,
            media_type=media,
            size_bytes=size_bytes,
            track_count=tracks,
            chd_type=chd_type,
        )

    if ext == ".cue":
        companions, tracks = _parse_cue_tracks(path)
        total_size = sum(c.stat().st_size for c in companions if c.exists()) or size_bytes
        header = _read_header_chunk(companions[0]) if companions else b""
        platform, media = detect_platform_from_bytes(header, total_size)
        return ImageInfo(
            primary_path=path,
            companion_paths=companions,
            input_format="cue",
            platform=platform,
            media_type=media,
            size_bytes=total_size,
            track_count=tracks,
        )

    if ext == ".gdi":
        companions, tracks = _parse_gdi_tracks(path)
        total_size = sum(c.stat().st_size for c in companions if c.exists()) or size_bytes
        return ImageInfo(
            primary_path=path,
            companion_paths=companions,
            input_format="gdi",
            platform="Dreamcast",
            media_type="GD-ROM",
            size_bytes=total_size,
            track_count=tracks,
        )

    if ext == ".mds":
        mdf_peer = path.with_suffix(".mdf")
        if mdf_peer.exists():
            return inspect_image(mdf_peer, chdman_path)

    companions = []
    if ext == ".mdf":
        mds_peer = path.with_suffix(".mds")
        if mds_peer.exists():
            companions.append(mds_peer)

    header = _read_header_chunk(path)
    platform, media = detect_platform_from_bytes(header, size_bytes)
    return ImageInfo(
        primary_path=path,
        companion_paths=companions,
        input_format=ext.lstrip("."),
        platform=platform,
        media_type=media,
        size_bytes=size_bytes,
        track_count=1,
    )
