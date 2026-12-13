#!/usr/bin/env python3
"""Build the Xbox 360 payload with xsdk, package it, and (with your own game files) make the console's default.xex.

  python3 scripts/build_xbox360.py [--package] [--version 1.2.3.4] [--game DIR] [--jobs N]

Run scripts/setup_xsdk.py once first. docs/xbox360.md has the whole picture; in short:

  build/xbox360/payload/ge360_payload.elf, hooks.json     the payload: no game code or data, what CI builds
  build/xbox360/package/GoldenEye360/...                   with --package: the folder for the console
  build/xbox360/package/goldeneye360-<version>-xbox360.zip

The package's patch_game.py turns your own decrypted default.xex, in its data/ folder, into the GoldenEye360/
default.xex the console starts. --game DIR does that here as well: DIR holds your game's files, default.xex
decrypted among them (docs/xbox360.md, "Your game files"); they're copied into the package's data/ and the .xex is
made. Nothing from --game goes into the zip.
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
The game is not included: it is made from your own default.xex on your PC.

  1. Put your game's files in data/ (the folder the PC build calls assets/). default.xex among them must be
     decrypted and decompressed:  xextool -e u -c u -o data/default.xex <your default.xex>
  2. On your PC:  python3 patch_game.py
     It checks every hook against your default.xex and writes default.xex here, beside data/.
  3. Copy this {folder} folder to a USB drive or the hard disk and start default.xex from Aurora (or any
     dashboard). Needs a console that runs unsigned code (RGH/JTAG, or a softmod such as BadUpdate).

On the console the game finds its files in data/ (the payload points game: there). Back + Start opens the
GoldenEye 360 menu: the hidden debug menu (LB in the game) and the CE level fixes. Settings are kept in ge360.ini
here; the log is default.log.
"""
PATCH_GAME = '''#!/usr/bin/env python3
"""Makes default.xex here from data/default.xex (your own, decrypted) and the payload in ge360/."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "ge360"))
from xex360.patch import main  # noqa: E402

game = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "data" / "default.xex"
if not game.is_file():
    sys.exit(f"patch_game: no {game}; put your decrypted default.xex there (README.txt)")
sys.exit(main([str(game), str(HERE / "ge360" / "ge360_payload.elf"), str(HERE / "ge360" / "hooks.json"),
               str(HERE / "default.xex"), "--report", str(HERE / "ge360_patch_report.txt")]))
'''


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
    (folder / "ge360/xex360").mkdir(parents=True)
    (folder / "data").mkdir()
    shutil.copy2(build / "ge360_payload.elf", folder / "ge360")
    shutil.copy2(build / "hooks.json", folder / "ge360")
    for source in sorted((ROOT / "tools/xex360").glob("*.py")):
        shutil.copy2(source, folder / "ge360/xex360")
    (folder / "patch_game.py").write_text(PATCH_GAME)
    (folder / "README.txt").write_text(README.format(version=args.version, source=source_description(),
                                                     folder=FOLDER))
    (folder / "data/PUT YOUR GAME FILES HERE.txt").write_text(
        "Your GoldenEye 007 files go in this folder, default.xex decrypted among them (../README.txt).\n")
    xsdk_notices = setup_xsdk.EXTERN / "xsdk"
    (folder / "licenses").mkdir()
    for name, source in (("xsdk-LICENSE.txt", xsdk_notices / "LICENSE"),
                         ("xsdk-THIRD_PARTY_NOTICES.txt", xsdk_notices / "THIRD_PARTY_NOTICES.md"),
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
    """Your files into the package's data/, then the patch, as patch_game.py does on your PC."""
    source = Path(game).expanduser().resolve()
    if not (source / "default.xex").is_file():
        sys.exit(f"build_xbox360: no default.xex in {source}")
    shutil.copytree(source, folder / "data", dirs_exist_ok=True)
    run([sys.executable, folder / "patch_game.py"], cwd=folder)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--package", action="store_true", help="make the console folder and its zip")
    parser.add_argument("--version", default="0.0.0.0", help="four numbers, as 1.2.3.0")
    parser.add_argument("--game", help="your game's files, default.xex decrypted: make the console's default.xex")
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
            print(f"\n{folder / 'default.xex'}: copy {folder} to the console (README.txt)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
