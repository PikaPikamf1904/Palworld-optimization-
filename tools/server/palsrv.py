"""Create, start, query and stop a disposable Palworld dedicated server (Linux).

Safety rule: every function that writes or starts anything first calls check_disposable(),
so this code can only act on a copy that make_server() created.
"""

import base64
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

MARKER = ".palbench-disposable.json"
BINARY = "Pal/Binaries/Linux/PalServer-Linux-Shipping"
CONFIG = "Pal/Saved/Config/LinuxServer"
LINK_ABOVE = 1 << 20  # only large game files are hard-linked; everything else is copied


class ServerError(RuntimeError):
    """The server could not be made, started or queried."""


def _private(relative, size):
    """True when the server may write to this file, so it must be a real copy."""
    return "Saved" in relative.parts or relative.name == "steam_appid.txt" or size <= LINK_ABOVE


def make_server(pristine, dest, level=None, players=(), owner=None):
    """Copy a clean server install to `dest` and optionally put a copy of a world in it."""
    pristine, dest = Path(pristine).resolve(), Path(dest).absolute()
    if not (pristine / BINARY).is_file():
        raise ServerError(f"{pristine} is not a dedicated server install")
    if dest.exists():
        raise ServerError(f"{dest} already exists; choose a new folder")
    resolved = dest.parent.resolve() / dest.name
    if resolved == pristine or pristine in resolved.parents or resolved in pristine.parents:
        raise ServerError("the disposable copy must be outside the clean install")
    dest = resolved
    created = []
    dest.mkdir()
    created.append(dest)
    for folder, names, files in os.walk(pristine):
        relative_folder = Path(folder).relative_to(pristine)
        # Never carry over an existing world, logs or crash dumps.
        names[:] = [n for n in names if n not in ("SaveGames", "Logs", "Crashes", ".sentry-native")]
        for name in names:
            (dest / relative_folder / name).mkdir(exist_ok=True)
            created.append(dest / relative_folder / name)
        for name in files:
            source, relative = Path(folder) / name, relative_folder / name
            target = dest / relative
            if source.is_symlink():
                continue
            if _private(relative, source.stat().st_size):
                shutil.copy2(source, target)
                created.append(target)
            else:
                try:
                    os.link(source, target)
                except OSError:
                    shutil.copy2(source, target)
                    created.append(target)
    world = uuid.uuid4().hex.upper()
    config = dest / CONFIG
    config.mkdir(parents=True, exist_ok=True)
    _set_world_name(config / "GameUserSettings.ini", world)
    save = dest / "Pal/Saved/SaveGames/0" / world
    (save / "Players").mkdir(parents=True)
    created += [save.parent.parent, save.parent, save, save / "Players", config]
    if level:
        shutil.copyfile(level, save / "Level.sav")
        created.append(save / "Level.sav")
    for player in players:
        shutil.copyfile(player, save / "Players" / Path(player).name)
        created.append(save / "Players" / Path(player).name)
    marker = {"root": str(dest), "pristine": str(pristine), "token": secrets.token_hex(16), "world": world,
              "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (dest / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    created.append(dest / MARKER)
    if owner:
        for path in created:  # never chown a hard link: it shares its owner with the clean install
            shutil.chown(path, owner, owner)
    return dest


def _set_world_name(path, world):
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else "[/Script/Pal.PalGameLocalSettings]\n"
    if re.search(r"(?m)^DedicatedServerName=", text):
        text = re.sub(r"(?m)^DedicatedServerName=.*$", f"DedicatedServerName={world}", text)
    else:
        text = text.replace("[/Script/Pal.PalGameLocalSettings]", f"[/Script/Pal.PalGameLocalSettings]\nDedicatedServerName={world}", 1)
    path.write_text(text, encoding="utf-8")


def check_disposable(root):
    """Return the marker of a copy made by make_server, or refuse."""
    path = Path(root)
    if path.is_symlink():
        raise ServerError(f"refusing {root}: it is a symbolic link")
    real = path.resolve()
    try:
        marker = json.loads((real / MARKER).read_text(encoding="utf-8"))
        inside, pristine = marker["root"], Path(marker["pristine"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ServerError(f"refusing {root}: it is not a disposable copy made by this tool") from error
    if inside != str(real):
        raise ServerError(f"refusing {root}: its marker belongs to {inside}")
    if real == pristine or pristine in real.parents or real in pristine.parents:
        raise ServerError(f"refusing {root}: it overlaps the clean install")
    saved = real / "Pal/Saved"
    for folder, _, files in os.walk(saved):
        for name in files:
            status = os.lstat(os.path.join(folder, name))
            if status.st_nlink > 1:
                raise ServerError(f"refusing {root}: {name} under Saved is shared with another folder")
    if saved.is_symlink() or not saved.is_dir():
        raise ServerError(f"refusing {root}: Pal/Saved is missing or is a link")
    return marker


def destroy(root):
    check_disposable(root)
    shutil.rmtree(Path(root).resolve())


# --- configuration -------------------------------------------------------

def set_ini_section(text, section, values):
    """Return `text` with `key=value` lines of one section set, keeping everything else."""
    lines = text.splitlines()
    header = f"[{section}]"
    if header not in lines:
        lines += ["", header]
    start = lines.index(header) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("[")), len(lines))
    body = [line for line in lines[start:end] if line.split("=", 1)[0].strip() not in values]
    body += [f"{key}={value}" for key, value in values.items()]
    return "\n".join(lines[:start] + body + lines[end:]) + "\n"


def set_world_options(text, changes):
    """Change keys inside PalWorldSettings' one-line OptionSettings=(...)."""
    match = re.search(r"OptionSettings=\((.*)\)\s*$", text, re.M)
    if not match:
        raise ServerError("OptionSettings line not found")
    body = match.group(1)
    for key, value in changes.items():
        if not re.fullmatch(r"[A-Za-z0-9_]+", key) or any(c in str(value) for c in "\r\n"):
            raise ServerError(f"bad world setting {key!r}")
        pattern = rf'(^|,){key}=("[^"]*"|\([^()]*\)|[^,()]*)'
        if re.search(pattern, body):
            body = re.sub(pattern, lambda m: f"{m.group(1)}{key}={value}", body, count=1)
        else:
            body += f",{key}={value}"
    return text[:match.start()] + f"OptionSettings=({body})\n" + text[match.end():]


def configure(root, rest_port, cvars=None, world=None, sections=None, keep_telemetry=False):
    """Write this run's settings. Returns the random admin password."""
    marker = check_disposable(root)
    root = Path(root).resolve()
    pristine = Path(marker["pristine"])
    password = secrets.token_hex(12)

    engine = root / CONFIG / "Engine.ini"
    original = pristine / CONFIG / "Engine.ini"
    text = original.read_text(encoding="utf-8-sig") if original.is_file() else ""
    if cvars:
        text = set_ini_section(text, "ConsoleVariables", cvars)
    for section, values in (sections or {}).items():
        text = set_ini_section(text, section, values)
    if not keep_telemetry:  # test runs should not report synthetic workloads to the developer
        text = set_ini_section(text, "/Script/Sentry.SentrySettings", {"InitAutomatically": "False"})
    engine.write_text(text, encoding="utf-8")

    settings = root / CONFIG / "PalWorldSettings.ini"
    base = pristine / CONFIG / "PalWorldSettings.ini"
    if not base.is_file() or "OptionSettings=" not in base.read_text(encoding="utf-8-sig"):
        base = pristine / "DefaultPalWorldSettings.ini"
    options = {"AdminPassword": f'"{password}"', "RESTAPIEnabled": "True", "RESTAPIPort": rest_port,
               "RCONEnabled": "False"}
    options.update(world or {})
    settings.write_text(set_world_options(base.read_text(encoding="utf-8-sig"), options), encoding="utf-8")
    return password


# --- process -------------------------------------------------------------

def port_free(port, kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as probe:
        if kind == socket.SOCK_STREAM:  # ignore closed connections lingering from the last run
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


class Server:
    """A running disposable server that this process started."""

    def __init__(self, root, rest_port=8214, game_port=8231, args=(), user=None, cpus=None,
                 cvars=None, world=None, sections=None, env=None, keep_telemetry=False, log=None):
        check_disposable(root)
        self.root = Path(root).resolve()
        self.rest_port = rest_port
        if not port_free(rest_port) or not port_free(game_port, socket.SOCK_DGRAM):
            raise ServerError(f"port {rest_port} or {game_port} is already in use")
        self.password = configure(self.root, rest_port, cvars, world, sections, keep_telemetry)
        if user:
            for name in ("Engine.ini", "PalWorldSettings.ini"):
                shutil.chown(self.root / CONFIG / name, user, user)
        command = [str(self.root / BINARY), "Pal", f"-port={game_port}", "-stdout", "-FullStdOutLogOutput", *args]
        environment = {"HOME": str(Path(f"~{user}").expanduser() if user else Path.home()),
                       "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"}
        environment.update(env or {})
        options = {}
        if user:
            options = {"user": user, "group": user, "extra_groups": []}
        self.log_path = Path(log) if log else self.root / "server.log"
        self.log = open(self.log_path, "wb")

        def pin():
            if cpus:
                os.sched_setaffinity(0, cpus)

        self.launched = time.monotonic()
        self.process = subprocess.Popen(command, cwd=self.root, env=environment, stdout=self.log,
                                        stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=pin, **options)
        self.pid = self.process.pid

    def rest(self, endpoint, body=None, post=False, timeout=5):
        token = base64.b64encode(f"admin:{self.password}".encode()).decode()
        headers = {"Authorization": f"Basic {token}"}
        data = None
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        elif post:
            data = b""
        request = urllib.request.Request(f"http://127.0.0.1:{self.rest_port}/v1/api/{endpoint}", data, headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as reply:
            raw = reply.read()
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    def wait_ready(self, timeout=90):
        """Return seconds from launch until the REST API answers."""
        while time.monotonic() - self.launched < timeout:
            if self.process.poll() is not None:
                raise ServerError(f"server exited with {self.process.returncode}; see {self.log_path}")
            try:
                self.rest("metrics", timeout=1)
                return time.monotonic() - self.launched
            except (OSError, urllib.error.URLError):
                time.sleep(0.25)
        raise ServerError(f"server did not answer within {timeout} s; see {self.log_path}")

    def stop(self, save=False, timeout=30):
        """Shut down. Returns True when the server exited by itself."""
        clean = False
        if self.process.poll() is None:
            try:
                if save:
                    self.rest("save", post=True, timeout=30)
                self.rest("shutdown", {"waittime": 1, "message": "test over"})
                self.process.wait(timeout)
                clean = True
            except (OSError, urllib.error.URLError, subprocess.TimeoutExpired):
                pass
        # The group holds only what this server started (for example its crash handler).
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.pid, sig)
            except ProcessLookupError:
                break
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                continue
            time.sleep(0.2)
        self.log.close()
        return clean

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()
