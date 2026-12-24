#!/usr/bin/env python3
"""Sample a running disposable server with perf and name what can be named.

The shipping binary has no symbols, so names come from the live process itself:
  * virtual functions, from the vtable of every live UObject class,
  * script entry points, from each UFunction,
  * other functions, from a readable string they reference (needs capstone).
Function boundaries come from .eh_frame_hdr. Labels are hints, not proof.
"""

import argparse
import bisect
import collections
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mem  # noqa: E402

UFUNCTION_FUNC = 0xD8  # offset of UFunction::Func in UE 5.1


class Binary:
    def __init__(self, path):
        self.data = Path(path).read_bytes()
        head = self.data
        table, size, count = struct.unpack_from("<Q", head, 32)[0], *struct.unpack_from("<HH", head, 54)
        self.segments = []
        for number in range(count):
            kind, flags, offset, address, _, length = struct.unpack_from("<IIQQQQ", head, table + number * size)
            if kind == 1:
                self.segments.append((offset, length, address, flags))
        self.sections = self._sections()
        offset, address, _ = self.sections[".eh_frame_hdr"]
        if head[offset] != 1 or head[offset + 3] != 0x3B:
            raise ValueError("unexpected .eh_frame_hdr encoding")
        entries = struct.unpack_from("<I", head, offset + 8)[0]
        self.starts = [address + struct.unpack_from("<i", head, offset + 12 + i * 8)[0] for i in range(entries)]
        _, self.text, self.text_size = self.sections[".text"]

    def _sections(self):
        head = self.data
        table = struct.unpack_from("<Q", head, 40)[0]
        size, count, names_at = struct.unpack_from("<HHH", head, 58)
        rows = [struct.unpack_from("<IIQQQQ", head, table + i * size) for i in range(count)]
        names = rows[names_at][4]
        out = {}
        for name, _, _, address, offset, length in rows:
            text = head[names + name:head.index(b"\0", names + name)].decode()
            out[text] = (offset, address, length)
        return out

    def offset(self, address):
        for offset, length, start, _ in self.segments:
            if start <= address < start + length:
                return offset + address - start
        return None

    def function(self, address):
        index = bisect.bisect_right(self.starts, address) - 1
        return self.starts[index] if index >= 0 and self.text <= address < self.text + self.text_size else None

    def string(self, address):
        offset = self.offset(address)
        if offset is None:
            return None
        raw = self.data[offset:offset + 200]
        for text in (raw.decode("utf-16le", "ignore").split("\0")[0], raw.split(b"\0")[0].decode("latin-1")):
            if len(text) >= 8 and all(32 <= ord(c) < 127 for c in text):
                return text
        return None

    def hint(self, start):
        """The most descriptive string a function refers to, if capstone is installed."""
        try:
            from capstone import CS_ARCH_X86, CS_MODE_64, Cs
        except ImportError:
            return None
        index = bisect.bisect_right(self.starts, start)
        end = min(self.starts[index] if index < len(self.starts) else start + 4096, start + 6000)
        found = []
        offset = self.offset(start)
        for instruction in Cs(CS_ARCH_X86, CS_MODE_64).disasm(self.data[offset:offset + end - start], start):
            match = re.search(r"\[rip \+ (0x[0-9a-f]+)\]", instruction.op_str)
            if match:
                target = instruction.address + instruction.size + int(match.group(1), 16)
            else:
                match = re.search(r"^e\w\w, (0x[0-9a-f]{6,})$", instruction.op_str)
                if not match or instruction.mnemonic != "mov":
                    continue
                target = int(match.group(1), 16)
            text = self.string(target)
            if text:
                found.append(text)
        return max(found, key=len)[:90] if found else None


def live_names(process, binary):
    """{function start: label} from vtables and UFunctions of the running server."""
    objects = mem.Objects(process)
    vtables, functions = {}, {}
    for address, chain in objects:
        native = next((name for name in chain if not name.endswith("_C")), chain[0])
        depth = len(chain)
        try:
            table = process.value(address, "Q")
            if "Function" in chain:
                target = process.value(address + UFUNCTION_FUNC, "Q")
                if binary.function(target) == target:
                    outer = process.value(address + 0x20, "Q")
                    functions[target] = f"exec {objects.name(process.value(outer + 0x18, 'i'))}." \
                                        f"{objects.name(process.value(address + 0x18, 'i'))}"
        except OSError:
            continue
        if table not in vtables or depth < vtables[table][0]:
            vtables[table] = (depth, native)
    owners = {}
    for table, (depth, name) in vtables.items():
        for slot in range(700):
            try:
                target = process.value(table + slot * 8, "Q")
            except OSError:
                break
            if binary.function(target) != target:
                break
            if target not in owners or depth < owners[target][0]:
                owners[target] = (depth, f"{name}::vf{slot}")
    names = {target: label for target, (_, label) in owners.items()}
    names.update(functions)
    return names


def parse_perf(text):
    """`perf script -F comm,ip,dso` with call chains -> [(thread, [(address, dso)...])]."""
    samples, thread, chain = [], None, []
    for line in text.splitlines():
        if not line.strip():
            if thread is not None:
                samples.append((thread, chain))
            thread, chain = None, []
        elif not line[0].isspace():
            thread = line.strip()
        else:
            parts = line.split(None, 1)
            chain.append((int(parts[0], 16), parts[1].strip("() ") if len(parts) > 1 else "?"))
    if thread is not None:
        samples.append((thread, chain))
    return samples


def rank(samples, binary, names, top=30):
    """Self and inclusive sample shares per function."""
    own, inclusive, threads = collections.Counter(), collections.Counter(), collections.Counter()
    per_thread = collections.defaultdict(collections.Counter)
    for thread, chain in samples:
        threads[thread] += 1
        seen = set()
        for depth, (address, dso) in enumerate(chain):
            start = binary.function(address) if mem.BINARY_NAME in dso else None
            key = start if start else (address if mem.BINARY_NAME in dso else dso.rsplit("/", 1)[-1])
            if depth == 0:
                own[key] += 1
                per_thread[thread][key] += 1
            if key not in seen:
                inclusive[key] += 1
                seen.add(key)
    total = sum(threads.values()) or 1

    def label(key):
        if not isinstance(key, int):
            return key
        if key in names:
            return names[key]
        hint = binary.hint(key)
        return f"{key:#x}" + (f' "{hint}"' if hint else "")

    def table(counter):
        return [{"pct": round(100.0 * n / total, 2), "function": f"{k:#x}" if isinstance(k, int) else k,
                 "label": label(k)} for k, n in counter.most_common(top)]

    return {"samples": total, "threads": {k: round(100.0 * v / total, 2) for k, v in threads.most_common()},
            "self": table(own), "inclusive": table(inclusive),
            "by_thread": {name: table(per_thread[name])[:15] for name, _ in threads.most_common(4)}}


def capture(pid, seconds, output, frequency=499, perf="perf"):
    # The binary has no frame pointers, so call chains are unwound from .eh_frame ("dwarf").
    subprocess.run([perf, "record", "-e", "cpu-clock", "-F", str(frequency), "--call-graph=dwarf,16384", "-p", str(pid), "-o", str(output),
                    "--", "sleep", str(seconds)], check=True, capture_output=True, timeout=seconds + 60)


def script(data, perf="perf"):
    return subprocess.run([perf, "script", "-i", str(data), "-F", "comm,ip,dso", "--no-inline"], check=True,
                          capture_output=True, text=True, timeout=600).stdout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pid", type=int, help="a disposable server you started")
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--out", required=True)
    parser.add_argument("--perf", default="perf", help="path to the perf program")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    capture(args.pid, args.seconds, out / "perf.data", perf=args.perf)
    binary = Binary(f"/proc/{args.pid}/exe")
    names = live_names(mem.Process(args.pid), binary)
    result = rank(parse_perf(script(out / "perf.data", args.perf)), binary, names, top=40)
    (out / "profile.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"samples": result["samples"], "threads": result["threads"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
