"""Build the Windows and Linux packages from the last commit. The same commit gives the same bytes.

python3 packaging/build.py [--cache FOLDER] [--output FOLDER]
"""

import argparse
import gzip
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import palkit

CONTENT = ("LICENSE", "config", "diagnostics", "docs", "mod/PalkitProbe", "mod/PalkitRuntime", "palkit", "README.md",
           "INSTALL.md", "THIRD_PARTY.md")
# Notes for people who work on the kit. They stay in the repository.
DEVELOPER = ("docs/linux-capture-evidence.md", "docs/native-research.md")
SCRIPTS = {"windows": ("Start-Here.cmd", "palkit.cmd"), "linux": ("palkit.sh",)}
# Hash published in https://www.python.org/ftp/python/index-windows.json
PYTHON = ("https://www.python.org/ftp/python/3.13.17/python-3.13.17-embeddable-amd64.zip",
          "0ba1ee4bfcbdc3a559d27e2e9ce76d04a7839947a23f46375872c755c0d463b8")
# Parts of it that palkit never loads: databases, encryption, XML, background tasks and a second starter.
UNUSED = ("_asyncio.pyd", "_bz2.pyd", "_elementtree.pyd", "_hashlib.pyd", "_lzma.pyd", "_multiprocessing.pyd",
          "_overlapped.pyd", "_sqlite3.pyd", "_ssl.pyd", "_uuid.pyd", "_zoneinfo.pyd", "libcrypto-3.dll", "libssl-3.dll",
          "pyexpat.pyd", "python.cat", "pythonw.exe", "sqlite3.dll")
# Hashes of the files downloaded on 2026-12-23. Intel publishes none.
PRESENTMON = ("https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/PresentMon-2.6.1-x64.exe",
              "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a")
PRESENTMON_TEXT = "https://raw.githubusercontent.com/GameTechDev/PresentMon/v2.6.1/"


def git(*arguments):
    return subprocess.run(["git", "-C", str(ROOT), *arguments], check=True, capture_output=True).stdout


def fetch(url, sha256, cache):
    """Download once, and refuse anything but the exact expected file."""
    path = cache / url.rsplit("/", 1)[1]
    if not path.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as reply:
            path.write_bytes(reply.read())
    data = path.read_bytes()
    found = hashlib.sha256(data).hexdigest()
    if found != sha256:
        raise SystemExit(f"{path} has SHA-256 {found}, expected {sha256}. Delete it and try again.")
    return data


def committed(names):
    """Files of the last commit, with the line endings .gitattributes asks for."""
    names = [name for name in names if git("ls-tree", "--name-only", "HEAD", "--", name).strip()]  # git refuses others
    with tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", "HEAD", *names))) as archive:
        return {member.name: archive.extractfile(member).read() for member in archive if member.isfile()}


def windows_extras(cache):
    files = {}
    with zipfile.ZipFile(io.BytesIO(fetch(*PYTHON, cache))) as archive:
        for name in archive.namelist():
            files[f"runtime/{name}"] = archive.read(name)
    for name in UNUSED:
        del files[f"runtime/{name}"]
    search_path = next(name for name in files if name.endswith("._pth"))
    # This Python ignores PYTHONPATH, so its own list of folders must include ours.
    files[search_path] = files[search_path].replace(b"\r\n.\r\n", b"\r\n.\r\n..\r\n", 1)
    if b"\r\n..\r\n" not in files[search_path]:
        raise SystemExit("the layout of the Python package changed")
    files["tools/" + PRESENTMON[0].rsplit("/", 1)[1]] = fetch(*PRESENTMON, cache)
    for name, digest in json.loads((ROOT / "packaging" / "presentmon-texts.json").read_text()).items():
        files[f"tools/PresentMon-{name}"] = fetch(PRESENTMON_TEXT + name, digest, cache)
    return files


def modules_listed(files):
    """What the manifest says about the runtime modules in the package."""
    data = json.loads(files.get("mod/PalkitRuntime/modules.json", b'{"modules": []}'))
    return [{key: module[key] for key in ("id", "kind", "sides", "experimental")} for module in data["modules"]]


def manifest(system, commit, files):
    settings = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    bundled = {"Python": re.search(r"\d+\.\d+\.\d+", PYTHON[0])[0],
               "PresentMon": re.search(r"\d+\.\d+\.\d+", PRESENTMON[0])[0]} if system == "windows" else {}
    return {
        "name": "palkit", "version": palkit.__version__, "package": system, "commit": commit,
        "game": {"version": palkit.TESTED_GAME_VERSION, "steam_client_builds": list(palkit.TESTED_BUILD_IDS),
                 "checked": "settings read back on the Linux and Windows dedicated servers; no client was tested"},
        "profiles": {name: len(profile["settings"]) for name, profile in settings["profiles"].items()},
        "requires": {"windows": "Windows 10 or 11, 64-bit", "linux": "Python 3.9 or newer and MangoHud"}[system],
        "bundled": bundled, "status": "test package, not released",
        "modules": modules_listed(files), "modules_on_after_install": [],
    }


def write_zip(target, files, stamp):
    with zipfile.ZipFile(target, "w") as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, time.gmtime(stamp)[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[name])


def write_tar(target, files, stamp):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as archive:
        for name in sorted(files):
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(files[name]), stamp, 0o755 if name.endswith(".sh") else 0o644
            archive.addfile(info, io.BytesIO(files[name]))
    target.write_bytes(gzip.compress(raw.getvalue(), mtime=stamp))


def package(system, commit, cache):
    """{name: bytes} of one package."""
    files = committed([*CONTENT, *SCRIPTS[system]])
    for name in list(files):
        # enabled.txt would make UE4SS load the mod as soon as the folder is copied into the game.
        if name in DEVELOPER or name.startswith("mod/PalkitRuntime/") and name.endswith("/enabled.txt"):
            del files[name]
    if system == "windows":
        files |= windows_extras(cache)
    files["manifest.json"] = (json.dumps(manifest(system, commit, files), indent=2) + "\n").encode()
    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files)).encode()
    return files


def build(cache, output):
    if git("status", "--porcelain", "--untracked-files=no").strip():
        raise SystemExit("commit your changes first; packages are built from the last commit")
    commit = git("rev-parse", "HEAD").decode().strip()
    stamp = int(git("log", "-1", "--format=%ct"))
    output.mkdir(parents=True, exist_ok=True)
    made = []
    for system in SCRIPTS:
        files = {f"palkit-{palkit.__version__}/{name}": data for name, data in package(system, commit, cache).items()}
        target = output / f"palkit-{palkit.__version__}-{system}.{'zip' if system == 'windows' else 'tar.gz'}"
        (write_zip if system == "windows" else write_tar)(target, files, stamp)
        made.append(target)
    sums = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in made)
    (output / "SHA256SUMS").write_text(sums, encoding="utf-8")
    return made


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the palkit packages")
    parser.add_argument("--cache", type=Path, default=ROOT / "dist" / "cache")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    options = parser.parse_args()
    for made_file in build(options.cache, options.output):
        print(f"{made_file}  {made_file.stat().st_size / 1e6:.1f} MB")
