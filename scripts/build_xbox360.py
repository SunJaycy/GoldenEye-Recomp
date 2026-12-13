#!/usr/bin/env python3
"""Build the Xbox 360 launcher and payload with xsdk, and package them for the console.

  python3 scripts/build_xbox360.py [--package] [--version 1.2.3.4] [--game DIR] [--jobs N]

Run scripts/setup_xsdk.py once first. docs/xbox360.md has the whole picture; in short:

  build/xbox360/payload/launcher/default.xex     the launcher, the payload and its hook plan built in
  build/xbox360/payload/ge360_payload.elf        the payload alone, for tools/xex360/patch.py on a PC
  build/xbox360/package/GoldenEye360/            with --package: the folder for the console, data/ empty
  build/xbox360/package/goldeneye360-<version>-xbox360.zip

None of it holds game code or data. On the console default.xex patches your game, in data/, and starts it.
--game DIR copies DIR (your game's files, default.xex decrypted among them: docs/xbox360.md, "Your game files")
into the package's data/, so the folder is ready to copy; nothing from it goes into the zip.
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import setup_xsdk  # noqa: E402

FOLDER = "GoldenEye360"
README = """GoldenEye 007 for the Xbox 360 (native), version {version}
Built from {source}.

Your copy of GoldenEye 007, run by the console's own CPU and GPU, with this project's additions: the Community
Edition fixes (doors, armor, golden gun, MP sound, fog, portals, watch volume and more) and the Back + Start menu.
The game is not included: bring your own.

  1. Put your game's files in data/ (the folder the PC build calls assets/). default.xex among them must be
     decrypted and decompressed, once, on a PC:
         xextool -e u -c u -o data/default.xex <your default.xex>
  2. Copy this {folder} folder to a USB drive or the hard disk and start default.xex from Aurora (or any
     dashboard). Needs a console that runs unsigned code (RGH/JTAG, or a softmod such as BadUpdate).

The first start prepares the game for the console: default.xex patches your data/default.xex into goldeneye.xex
here, which takes a few seconds, then starts it. Later starts go straight in, until you update this folder or your
game files. ge360_patch_report.txt says what was done at each hook.

In the game, Back + Start opens the GoldenEye 360 menu: the hidden debug menu (LB in the game) and the CE level
fixes. Settings are kept in ge360.ini here; the logs are default.log and goldeneye.log.
"""

def run(command, env=None, cwd=ROOT):
    print("+ " + " ".join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), cwd=cwd, env=env, check=True)


def source_description():
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, check=True, capture_output=True,
                                text=True).stdout.strip()
        return f"GoldenEye-Recomp {commit}"
    except (OSError, subprocess.CalledProcessError):
        return "GoldenEye-Recomp"


def build_payload(args, toolchain):
    xsdk = setup_xsdk.EXTERN / "xsdk"
    if not (xsdk / "build/libxsdk.a").is_file() or not setup_xsdk.compiler(toolchain).is_file():
        sys.exit("build_xbox360: no xsdk build; run python3 scripts/setup_xsdk.py first")
    build = ROOT / "build/xbox360/payload"
    run(["cmake", "-S", ROOT / "platform/xbox360", "-B", build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
         f"-DCMAKE_TOOLCHAIN_FILE={xsdk / 'cmake/xsdk.cmake'}", f"-DXSDK_TOOLCHAIN={toolchain}",
         f"-DGE360_VERSION={args.version}"])
    run(["cmake", "--build", build, "-j", str(args.jobs)])
    return build


def package(args, build):
    out = ROOT / "build/xbox360/package"
    folder = out / FOLDER
    if folder.exists():
        shutil.rmtree(folder)
    (folder / "data").mkdir(parents=True)
    shutil.copy2(build / "launcher/default.xex", folder / "default.xex")
    (folder / "README.txt").write_text(README.format(version=args.version, source=source_description(),
                                                     folder=FOLDER))
    (folder / "data/PUT YOUR GAME FILES HERE.txt").write_text(
        "Your GoldenEye 007 files go in this folder, default.xex decrypted among them (../README.txt).\n")
    xsdk = setup_xsdk.EXTERN / "xsdk"
    (folder / "licenses").mkdir()
    for name, source in (("xsdk-LICENSE.txt", xsdk / "LICENSE"),
                         ("xsdk-THIRD_PARTY_NOTICES.txt", xsdk / "THIRD_PARTY_NOTICES.md"),
                         ("GoldenEye-Recomp-LICENSE.txt", ROOT / "LICENSE")):
        if source.is_file():
            shutil.copy2(source, folder / "licenses" / name)

    archive = out / f"goldeneye360-{args.version}-xbox360.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for path in sorted(folder.rglob("*")):
            zip_file.write(path, Path(FOLDER) / path.relative_to(folder))
    print(f"\n{archive}")
    return folder


def with_game(folder, game):
    """Your files into the package's data/ (after the zip is made, so none of them go in it)."""
    source = Path(game).expanduser().resolve()
    if not (source / "default.xex").is_file():
        sys.exit(f"build_xbox360: no default.xex in {source}")
    shutil.copytree(source, folder / "data", dirs_exist_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--package", action="store_true", help="make the console folder and its zip")
    parser.add_argument("--version", default="0.0.0.0", help="four numbers, as 1.2.3.0")
    parser.add_argument("--game", help="your game's files, default.xex decrypted: copied into the package's data/")
    parser.add_argument("--toolchain", type=Path, default=setup_xsdk.default_toolchain())
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    args = parser.parse_args(argv)
    if len(args.version.split(".")) != 4:
        sys.exit("build_xbox360: --version wants four numbers, as 1.2.3.0")
    build = build_payload(args, args.toolchain.expanduser().resolve())
    if args.package or args.game:
        folder = package(args, build)
        if args.game:
            with_game(folder, args.game)
            print(f"\n{folder}: ready to copy to the console (README.txt)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
