"""Builds tiny synthetic Palworld saves in the v1.1.1 layout. No real save data."""

import struct
import zlib


def text(value):
    return struct.pack("<i", len(value) + 1) + value.encode() + b"\0" if value else struct.pack("<i", 0)


def prop(name, kind, data, *inner):
    middle = b""
    if kind == "StructProperty":
        middle = text(inner[0]) + bytes(16)
    elif inner:
        middle = b"".join(text(i) for i in inner)
    return text(name) + text(kind) + struct.pack("<ii", len(data), 0) + middle + b"\0" + data


END = text("None")


def raw_data(blob):
    return prop("RawData", "ArrayProperty", struct.pack("<I", len(blob)) + blob, "ByteProperty") + END


def structs(name, elements):
    body = b"".join(elements)
    tag = text(name) + text("StructProperty") + struct.pack("<ii", len(body), 0) + text("X") + bytes(17)
    return prop(name, "ArrayProperty", struct.pack("<I", len(elements)) + tag + body, "StructProperty")


def key(number):
    return bytes(16) + struct.pack("<QQ", 0, number) if number else bytes(32)


def weapon(number, item, bullets, skills=(), durability=100.0):
    return raw_data(key(number) + text(item) + bytes(4) + struct.pack("<fiI", durability, bullets, len(skills))
                    + b"".join(text(s) for s in skills) + text("None") + bytes(4))


def armor(number, item):
    return raw_data(key(number) + text(item) + bytes(4) + struct.pack("<f", 50.0) + bytes(4))


def slot(index, count, item, number=0):
    return raw_data(struct.pack("<ii", index, count) + text(item) + key(number) + bytes(20))


def guid(name, number):
    return prop(name, "StructProperty", struct.pack("<QQ", 7, number), "Guid")


def gvas(save_class, properties):
    head = b"GVAS" + struct.pack("<iiihhhI", 3, 522, 1008, 5, 1, 1, 0) + text("++UE5+Release-5.1")
    return head + struct.pack("<iI", 3, 1) + bytes(20) + text(save_class) + properties + END + bytes(4)


def pack(raw):
    once = zlib.compress(raw)
    return struct.pack("<II", len(raw), len(once)) + b"PlZ2" + zlib.compress(once)


def level(records, containers):
    """`containers` maps a container number to its list of slots."""
    entries = b"".join(guid("ID", number) + END + prop("SlotNum", "IntProperty", struct.pack("<i", len(slots)))
                       + structs("Slots", slots) + END for number, slots in containers.items())
    item_map = prop("ItemContainerSaveData", "MapProperty", struct.pack("<II", 0, len(containers)) + entries,
                    "StructProperty", "StructProperty")
    other = prop("Unrelated", "BoolProperty", b"")[:-1] + b"\1\0"
    world = other + item_map + structs("DynamicItemSaveData", records) + END
    return pack(gvas("/Script/Pal.PalWorldSaveGame", prop("worldSaveData", "StructProperty", world, "X")))


def player(weapons, inventory):
    def container(name, number):
        return prop(name, "StructProperty", guid("ID", number) + END, "PalContainerId")
    info = container("WeaponLoadOutContainerId", weapons) + container("CommonContainerId", inventory) + END
    save = prop("InventoryInfo", "StructProperty", info, "X") + END
    return pack(gvas("/Script/Pal.PalWorldPlayerSaveGame", prop("SaveData", "StructProperty", save, "X")))
