"""Unit tests for platform detection, file grouping, and raw MDF/BIN -> ISO conversion."""

from __future__ import annotations

from pathlib import Path

from chdman_pp.converter import SYNC_PATTERN, ConversionMode, convert_image, raw_image_to_iso
from chdman_pp.detector import detect_platform_from_bytes, group_input_paths, inspect_image


def test_detect_platforms() -> None:
    ps2_header = b"\x00" * 100 + b"BOOT2 = cdrom0:\\SLUS_200.00;1"
    assert detect_platform_from_bytes(ps2_header, 2 * 1024**3) == ("PS2 DVD", "DVD")
    assert detect_platform_from_bytes(ps2_header, 500 * 1024**2) == ("PS2 CD", "CD")

    ps1_header = b"\x00" * 64 + b"PLAYSTATION  BOOT = CDROM:\\SLES_000.01"
    assert detect_platform_from_bytes(ps1_header, 400 * 1024**2) == ("PS1", "CD")

    dc_header = b"SEGA SEGAKATANA SEGA ENTERPRISES"
    assert detect_platform_from_bytes(dc_header, 1024**3) == ("Dreamcast", "GD-ROM")


def test_group_input_paths_deduplicates_pairs(tmp_path: Path) -> None:
    mdf = tmp_path / "game.mdf"
    mds = tmp_path / "game.mds"
    cue = tmp_path / "cd.cue"
    bin_f = tmp_path / "cd.bin"
    mdf.write_bytes(b"a")
    mds.write_bytes(b"b")
    bin_f.write_bytes(b"c")
    cue.write_text('FILE "cd.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n', encoding="utf-8")

    grouped = group_input_paths([mdf, mds, cue, bin_f])
    assert set(grouped) == {mdf.resolve(), cue.resolve()}


def test_raw_2352_mdf_to_iso_and_ps2_opl_sort(tmp_path: Path) -> None:
    # Build synthetic 4-sector Mode1/2352 .mdf containing PS2 BOOT2 signature
    payload = (b"BOOT2 = cdrom0:\\SCES_500.01;1" + b"\x00" * 2048)[:2048]
    sector_hdr = SYNC_PATTERN + b"\x00\x02\x00\x01"  # 16 bytes, Mode 1
    edc_ecc = b"\xaa" * (2352 - 16 - 2048)
    raw_sector = sector_hdr + payload + edc_ecc
    assert len(raw_sector) == 2352

    mdf_path = tmp_path / "TestGame.mdf"
    mdf_path.write_bytes(raw_sector * 4)

    iso_out = tmp_path / "direct.iso"
    raw_image_to_iso(mdf_path, iso_out)
    assert iso_out.stat().st_size == 2048 * 4
    assert iso_out.read_bytes()[: len(payload)] == payload

    info = inspect_image(mdf_path)
    assert info.platform == "PS2 CD"

    opl_out = tmp_path / "opl_out"
    res = convert_image(info, opl_out, ConversionMode.PS2_OPL, chdman_path=None)
    assert res.success
    assert res.output_paths == [opl_out / "CD" / "TestGame.iso"]
    assert res.output_paths[0].is_file()
