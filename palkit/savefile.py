"""Read weapons and ammo from a COPY of a Palworld save. Never writes to a save.

The format was checked against worlds saved by the v1.1.1.106792 server.
Properties this module does not need are skipped by their stored size.
"""

import struct
import zlib
from pathlib import Path

ZERO_ID = bytes(16)
MAX_LOADED = 5000
# An item name that contains one of these is ammunition.
AMMO_WORDS = ("bullet", "arrow", "ammo", "shell", "rocket", "missile", "energycartridge", "bolt", "grenadelauncher")


class SaveError(ValueError):
    """The file is not a save this kit can read."""


def decompress(data):
    """Return the raw GVAS bytes of a .sav file."""
    start = 12 if data[8:11] == b"CNK" else 0
    size, packed = struct.unpack_from("<II", data, start) if len(data) >= start + 12 else (0, 0)
    magic, kind, body = data[start + 8:start + 11], data[start + 11:start + 12], data[start + 12:]
    if magic == b"PlZ":
        try:
            raw = zlib.decompress(body)
            if kind == b"2":
                raw = zlib.decompress(raw)
        except zlib.error as error:
            raise SaveError("the save cannot be unpacked; the file is damaged") from error
    elif magic == b"PlM":
        try:
            import ooz
        except ImportError as error:
            raise SaveError("this save uses Oodle compression. Install the free reader once with: "
                            "py -m pip install pyooz") from error
        raw = ooz.decompress(body[:packed], size)
    else:
        raise SaveError("not a Palworld save, or the file is damaged")
    if len(raw) != size or raw[:4] != b"GVAS":
        raise SaveError("the save did not unpack to its stated size; the file may be damaged")
    return raw


class Reader:
    def __init__(self, data, at=0):
        self.data, self.at = data, at

    def take(self, size):
        if size < 0 or self.at + size > len(self.data):
            raise SaveError("the save ends in the middle of a value")
        self.at += size
        return self.data[self.at - size:self.at]

    def unpack(self, form):
        return struct.unpack("<" + form, self.take(struct.calcsize("<" + form)))[0]

    def text(self):
        size = self.unpack("i")
        if size == 0:
            return ""
        if size < 0:
            return self.take(-size * 2)[:-2].decode("utf-16-le", "replace")
        return self.take(size)[:-1].decode("utf-8", "replace")

    def tag(self):
        """Read a property tag. Returns (name, type, inner types, size) or None at the end of a list."""
        name = self.text()
        if name in ("None", ""):
            return None
        kind, size, _ = self.text(), self.unpack("i"), self.unpack("i")
        inner = ()
        if kind == "StructProperty":
            inner = (self.text(),)
            self.take(16)
        elif kind == "MapProperty":
            inner = (self.text(), self.text())
        elif kind in ("ArrayProperty", "SetProperty", "EnumProperty", "ByteProperty"):
            inner = (self.text(),)
        elif kind == "BoolProperty":
            inner = (self.unpack("B"),)
        if self.unpack("B"):
            self.take(16)
        return name, kind, inner, size

    def properties(self):
        """Yield (name, type, inner types, Reader at the value) and skip to the next property."""
        while (tag := self.tag()) is not None:
            name, kind, inner, size = tag
            end = self.at + size
            if size < 0 or end > len(self.data):
                raise SaveError(f"'{name}' has an impossible size")
            yield name, kind, inner, Reader(self.data, self.at)
            self.at = end

    def struct_array(self):
        """Read an array of structs; yields one property list per element."""
        count = self.unpack("I")
        self.text(), self.text(), self.take(8), self.text(), self.take(17)
        for _ in range(count):
            yield self.properties()


def _root(raw):
    reader = Reader(raw)
    reader.take(4 + 12 + 6 + 4)
    reader.text()
    reader.take(4)
    reader.take(20 * reader.unpack("I"))
    reader.text()
    return reader


def _find(properties, wanted):
    for name, _, _, value in properties:
        if name == wanted:
            return value
    raise SaveError(f"'{wanted}' is missing from the save")


def _bytes(value):
    return value.take(value.unpack("I"))


def _record(blob, at):
    """One entry of DynamicItemSaveData: a weapon, armor, egg, or something newer."""
    reader = Reader(blob)
    record = {"id": reader.take(32), "item": reader.text(), "at": at, "kind": "unknown"}
    if record["item"].startswith("PalEgg"):
        return dict(record, kind="egg")
    if len(blob) - reader.at == 12:
        return dict(record, kind="armor")
    try:
        reader.take(4)
        durability, bullets_at, bullets = reader.unpack("f"), at + reader.at, reader.unpack("i")
        skills = [reader.text() for _ in range(min(reader.unpack("I"), 64))]
        reader.text()
        reader.take(4)
    except SaveError:
        return record
    if reader.at != len(blob):
        return record
    return dict(record, kind="weapon", durability=durability, bullets=bullets, skills=skills, bullets_at=bullets_at)


def _slot(blob, at):
    reader = Reader(blob)
    slot = {"slot": reader.unpack("i"), "count": reader.unpack("i"), "item": reader.text(), "at": at}
    slot["id_at"] = at + reader.at
    if len(blob) - reader.at < 32:
        raise SaveError("this save is from before v1.0. Load and save it once in the current game first")
    slot["id"] = reader.take(32)
    return slot


def read_world(raw):
    """Return {"records": [...], "slots": [...]} from decompressed Level.sav bytes."""
    world = _find(_root(raw).properties(), "worldSaveData")
    records, slots, seen = [], [], set()
    for name, _, _, value in world.properties():
        if name == "DynamicItemSaveData":
            seen.add(name)
            for element in value.struct_array():
                for field, _, _, inner in element:
                    if field == "RawData":
                        blob = _bytes(inner)
                        if blob:
                            records.append(_record(blob, inner.at - len(blob)))
        elif name == "ItemContainerSaveData":
            seen.add(name)
            value.take(4)
            for _ in range(value.unpack("I")):
                container = next((v.take(16) for n, _, _, v in list(value.properties()) if n == "ID"), None)
                for field, _, _, inner in value.properties():
                    if field != "Slots":
                        continue
                    for element in inner.struct_array():
                        for part, _, _, data in element:
                            if part == "RawData":
                                blob = _bytes(data)
                                if blob:
                                    slots.append(dict(_slot(blob, data.at - len(blob)), container=container))
    if len(seen) != 2:
        raise SaveError("the save has no item data")
    return {"records": records, "slots": slots}


def read_player_containers(raw):
    """Map container id -> plain name for one player file."""
    names = {"WeaponLoadOutContainerId": "equipped weapons", "CommonContainerId": "inventory",
             "PlayerEquipArmorContainerId": "equipped armor", "EssentialContainerId": "key items",
             "FoodEquipContainerId": "food bag", "DropSlotContainerId": "drop slot"}
    found = {}

    def walk(properties):
        for name, kind, inner, value in properties:
            if name in names:
                container = _find(value.properties(), "ID")
                found[container.take(16)] = names[name]
            elif kind == "StructProperty" and name in ("SaveData", "InventoryInfo", "inventoryInfo"):
                walk(value.properties())
    walk(_root(raw).properties())
    return found


def is_ammo(item):
    lowered = item.lower()
    return any(word in lowered for word in AMMO_WORDS) and not lowered.startswith(("blueprint", "skillcard"))


def find_problems(world):
    """List records that do not fit together: {"item", "text", "container"} (None = not in a container)."""
    problems = []

    def add(item, text, container=None):
        problems.append({"item": item, "text": text, "container": container})

    holder = {slot["id"]: slot["container"] for slot in world["slots"]}
    by_id = {}
    for record in world["records"]:
        if record["id"] in by_id:
            add(record["item"], "two records share one item id", holder.get(record["id"]))
        by_id[record["id"]] = record
        if record["kind"] == "weapon" and not 0 <= record["bullets"] <= MAX_LOADED:
            add(record["item"], f"its record says {record['bullets']} rounds are loaded", holder.get(record["id"]))
    weapons = {r["item"].lower() for r in world["records"] if r["kind"] == "weapon"}
    used = set()
    for slot in world["slots"]:
        item, where = slot["item"], slot["container"]
        if slot["count"] <= 0 and item not in ("", "None"):
            add(item, f"a stack holds {slot['count']} items", where)
        if slot["id"][16:] == ZERO_ID:
            if item.lower() in weapons:
                add(item, "this weapon has no record, so its ammo cannot be stored", where)
            continue
        record = by_id.get(slot["id"])
        if record is None:
            add(item, "the item points to a record that does not exist", where)
        elif record["item"].lower() != item.lower():
            add(item, f"its record belongs to another item ({record['item']})", where)
        if slot["id"] in used:
            add(item, "two items share one record", where)
        used.add(slot["id"])
    return problems


def summarize(world, containers=None):
    """Weapons and ammo that matter to a player. With no player file, everything is included."""
    containers = containers or {}
    by_id = {r["id"]: r for r in world["records"]}
    weapons, ammo = [], {}
    for slot in world["slots"]:
        place = containers.get(slot["container"], "" if containers else "world")
        if not place:
            continue
        record = by_id.get(slot["id"])
        if record and record["kind"] == "weapon":
            weapons.append({"item": slot["item"], "place": place, "id": slot["id"].hex(),
                            "loaded": record["bullets"], "durability": round(record["durability"], 1)})
        elif is_ammo(slot["item"]):
            ammo[slot["item"]] = ammo.get(slot["item"], 0) + slot["count"]
    return {"weapons": sorted(weapons, key=lambda w: (w["place"], w["item"], w["id"])), "ammo": ammo}


def load(path):
    return decompress(Path(path).read_bytes())
