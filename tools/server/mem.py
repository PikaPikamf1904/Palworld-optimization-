"""Read a running Linux server's memory: console variables, frame counter, object census.

Read-only. Works only on a process you are allowed to inspect (your own child, or root).
The server binary is position-dependent, so addresses inside it are the same every run.
"""

import collections
import os
import struct
import time

BINARY_NAME = "PalServer-Linux-Shipping"


class MemoryError_(RuntimeError):
    """Something expected was not found in the process."""


class Process:
    def __init__(self, pid):
        self.pid = pid
        self.fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)

    def close(self):
        os.close(self.fd)

    def read(self, address, size):
        # A pointer read from an object that was just freed can be any number at all.
        if not 0 <= address < 1 << 63:
            raise OSError(f"not a user address: {address:#x}")
        return os.pread(self.fd, size, address)

    def value(self, address, fmt):
        return struct.unpack("<" + fmt, self.read(address, struct.calcsize("<" + fmt)))[0]

    def data_ranges(self):
        """Writable ranges that belong to the server binary, including its .bss."""
        ranges, last_end = [], None
        with open(f"/proc/{self.pid}/maps", encoding="utf-8") as handle:
            for line in handle:
                parts = line.split()
                start, end = (int(x, 16) for x in parts[0].split("-"))
                name = parts[5] if len(parts) > 5 else ""
                if "w" not in parts[1]:
                    continue
                # .bss is the unnamed (or [heap]-less) mapping right after the file-backed data.
                if name.endswith(BINARY_NAME) or (not name and start == last_end):
                    ranges.append((start, end))
                    last_end = end
        if not ranges:
            raise MemoryError_("server data segment not found")
        return ranges

    def words(self, ranges=None):
        """Yield (address, bytes) blocks of the data ranges."""
        for start, end in ranges or self.data_ranges():
            try:
                yield start, self.read(start, end - start)
            except OSError:
                continue


# --- frame counter -------------------------------------------------------

def frame_counter_candidates(process, seconds=1.0, low=2.0, high=130.0):
    """Find GFrameCounter: a 64-bit global that rises by about one per tick."""
    first = list(process.words())
    t0 = time.monotonic()
    time.sleep(seconds)
    second = list(process.words())
    t1 = time.monotonic()
    time.sleep(seconds)
    third = list(process.words())
    t2 = time.monotonic()
    found = []
    for (base, a), (_, b), (_, c) in zip(first, second, third):
        usable = min(len(a), len(b), len(c)) // 8 * 8
        va = memoryview(a)[:usable].cast("Q")
        vb = memoryview(b)[:usable].cast("Q")
        vc = memoryview(c)[:usable].cast("Q")
        for i, x in enumerate(va):
            y, z = vb[i], vc[i]
            if y == x or x == 0 or not x < y < z or z - x > high * (t2 - t0) * 1.2 or z > 1 << 40:
                continue
            r1, r2 = (y - x) / (t1 - t0), (z - y) / (t2 - t1)
            # A counter that started at boot is also small compared with elapsed time.
            if low <= r1 <= high and low <= r2 <= high and abs(r1 - r2) <= 0.25 * r1 and z < high * 86400:
                found.append((base + i * 8, z, (z - x) / (t2 - t0)))
    if not found:
        raise MemoryError_("frame counter not found; is the server ticking?")
    return found


# --- console variables ---------------------------------------------------

def find_frame_counter(process, seconds=1.0):
    """Address of the frame counter.

    Several globals rise once per tick. The true frame counter is mirrored in more than
    one place, so take the value that the most candidates agree on.
    """
    found = frame_counter_candidates(process, seconds)
    agree = collections.Counter(value for _, value, _ in found)
    best = max(agree.items(), key=lambda item: (item[1], item[0]))[0]
    return min(address for address, value, _ in found if value == best)


def read_cvars(process, index):
    """index: {name: {kind, type, addr}} built for this exact binary. Returns {name: value}."""
    values = {}
    for name, entry in index.items():
        if not entry:
            continue
        try:
            address = process.value(entry["addr"], "Q") if entry["kind"] == "ptr" else entry["addr"]
            value = process.value(address, entry["type"])
            values[name] = round(value, 6) if isinstance(value, float) else int(value)
        except (OSError, struct.error):
            values[name] = None
    return values


# --- UObject census ------------------------------------------------------

CHUNK = 64 * 1024
ITEM = 24


def find_object_array(process):
    """Locate GUObjectArray's chunk table by the arithmetic its four counters must obey."""
    for base, block in process.words():
        usable = len(block) // 8 * 8
        ints = memoryview(block)[:usable].cast("i")
        longs = memoryview(block)[:usable].cast("Q")
        for i in range(0, len(longs) - 3):
            objects = longs[i]
            if not 0x10000 < objects < 1 << 47 or objects % 8:
                continue
            j = i * 2 + 4
            maximum, count, max_chunks, chunks = ints[j], ints[j + 1], ints[j + 2], ints[j + 3]
            if not 10000 < count <= maximum <= 1 << 26:
                continue
            if max_chunks != (maximum + CHUNK - 1) // CHUNK or chunks != (count + CHUNK - 1) // CHUNK:
                continue
            return base + i * 8
    raise MemoryError_("object array not found")


def find_name_pool(process):
    """Locate FNamePool's block table: block 0 starts with 'None' then 'ByteProperty'."""
    for base, block in process.words():
        usable = len(block) // 8 * 8
        longs = memoryview(block)[:usable].cast("Q")
        for i, pointer in enumerate(longs):
            if not 0x10000 < pointer < 1 << 47 or pointer % 2:
                continue
            try:
                head = process.read(pointer, 20)
            except (OSError, OverflowError):
                continue
            if head[2:6] == b"None" and head[8:20] == b"ByteProperty":
                return base + i * 8
    raise MemoryError_("name table not found")


class Objects:
    def __init__(self, process):
        self.p = process
        self.array = find_object_array(process)
        self.names = find_name_pool(process)
        self._blocks = {}
        self._name_cache = {}
        self._class_cache = {}

    def count(self):
        return self.p.value(self.array + 20, "i")

    def name(self, index):
        cached = self._name_cache.get(index)
        if cached is None:
            block = index >> 16
            start = self._blocks.get(block)
            if start is None:
                start = self._blocks[block] = self.p.value(self.names + block * 8, "Q")
            address = start + (index & 0xFFFF) * 2
            header = self.p.value(address, "H")
            length, wide = header >> 6, header & 1
            raw = self.p.read(address + 2, length * (2 if wide else 1))
            cached = self._name_cache[index] = raw.decode("utf-16le" if wide else "latin-1", "replace")
        return cached

    def lineage(self, klass):
        """Class names from `klass` up to UObject (UStruct::SuperStruct is at 0x40 in 5.1)."""
        cached = self._class_cache.get(klass)
        if cached is None:
            chain, current = [], klass
            while current and len(chain) < 32:
                chain.append(self.name(self.p.value(current + 0x18, "i")))
                current = self.p.value(current + 0x40, "Q")
            cached = self._class_cache[klass] = tuple(chain)
        return cached

    def object_name(self, address):
        return self.name(self.p.value(address + 0x18, "i"))

    def property_offset(self, klass, wanted):
        """Byte offset of a reflected property (UStruct::ChildProperties at 0x50 in 5.1)."""
        while klass:
            field = self.p.value(klass + 0x50, "Q")
            while field:
                if self.name(self.p.value(field + 0x28, "i")) == wanted:
                    return self.p.value(field + 0x4C, "i")
                field = self.p.value(field + 0x20, "Q")
            klass = self.p.value(klass + 0x40, "Q")
        raise MemoryError_(f"property {wanted} not found")

    def __iter__(self):
        """Yield (address, class lineage) for every live object."""
        table = self.p.value(self.array, "Q")
        total = self.count()
        for chunk in range((total + CHUNK - 1) // CHUNK):
            items = self.p.read(self.p.value(table + chunk * 8, "Q"), min(CHUNK, total - chunk * CHUNK) * ITEM)
            for offset in range(0, len(items), ITEM):
                address = struct.unpack_from("<Q", items, offset)[0]
                if not address:
                    continue
                try:
                    header = self.p.read(address, 0x20)
                    flags = struct.unpack_from("<I", header, 8)[0]
                    if flags & 0x30:  # class default object or template
                        continue
                    chain = self.lineage(struct.unpack_from("<Q", header, 0x10)[0])
                except (OSError, struct.error):
                    continue
                if chain:  # empty when the object was freed while it was being read
                    yield address, chain


# Groups that answer "what is being simulated?". Matched against any ancestor class name.
GROUPS = {
    "pal_characters": "PalMonsterCharacter",
    "human_npcs": "PalHumanCharacter",
    "players": "PalPlayerCharacter",
    "base_camp_models": "PalBaseCampModel",
    "base_worker_directors": "PalBaseCampWorkerDirector",
    "pal_ai_controllers": "PalAIController",
    "character_handles": "PalIndividualCharacterHandle",
    "map_object_models": "PalMapObjectModel",
    "work_objects": "PalWorkBase",
    "actors": "Actor",
    "static_mesh_components": "StaticMeshComponent",
    "movement_components": "PalCharacterMovementComponent",
}


def census(process, top=0):
    """Count live objects by group (and optionally the most common classes)."""
    objects = Objects(process)
    groups = {key: 0 for key in GROUPS}
    classes = collections.Counter()
    total = 0
    for _, chain in objects:
        total += 1
        classes[chain[0]] += 1
        for key, ancestor in GROUPS.items():
            if ancestor in chain:
                groups[key] += 1
    result = {"objects": total, **groups}
    if top:
        result["top_classes"] = dict(classes.most_common(top))
    return result
