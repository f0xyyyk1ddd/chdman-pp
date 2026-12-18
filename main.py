"""Entrypoint for chdman++ (GUI by default, optional --cli mode)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from chdman_pp.converter import ConversionMode, convert_image
from chdman_pp.detector import SUPPORTED_EXTENSIONS, group_input_paths, inspect_image
from chdman_pp.tools import find_chdman


def _run_cli(args: argparse.Namespace) -> int:
    raw_paths: list[Path] = []
    for target in args.inputs:
        p = Path(target).expanduser()
        if p.is_dir():
            raw_paths.extend(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS)
        elif p.is_file():
            raw_paths.append(p)

    grouped = group_input_paths(raw_paths)
    if not grouped:
        print("No supported disc images found.")
        return 1

    chdman_path = find_chdman(args.chdman)
    mode = ConversionMode(args.mode)
    out_dir = Path(args.output).expanduser() if args.output else None

    ok = 0
    for idx, img_path in enumerate(grouped, 1):
        info = inspect_image(img_path, chdman_path)
        dst_dir = out_dir or (img_path.parent / "output")
        print(f"[{idx}/{len(grouped)}] {img_path.name} ({info.platform}, {info.size_human})")
        res = convert_image(
            info=info,
            output_dir=dst_dir,
            mode=mode,
            chdman_path=chdman_path,
            delete_source=args.clean,
        )
        print(f"  -> {res.message}")
        if res.success:
            ok += 1

    print(f"Done: {ok}/{len(grouped)} succeeded.")
    return 0 if ok == len(grouped) else 2


def main() -> int:
    parser = argparse.ArgumentParser(description="chdman++ — Batch Disc Image Converter")
    parser.add_argument("inputs", nargs="*", help="Input files or folders (activates CLI mode)")
    parser.add_argument(
        "--mode",
        choices=[m.value for m in ConversionMode],
        default=ConversionMode.PS2_OPL.value,
        help="Conversion mode for CLI",
    )
    parser.add_argument("-o", "--output", help="Output directory")
    parser.add_argument("--chdman", help="Explicit path to chdman / chdman.exe")
    parser.add_argument("--clean", action="store_true", help="Delete source files after success")
    args = parser.parse_args()

    if args.inputs:
        return _run_cli(args)

    from chdman_pp.gui import run_gui

    run_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
