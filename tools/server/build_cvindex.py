"""Find where console variables live in one server binary (only needed after a game update).

Optional tool: needs `pip install pyelftools capstone`. The other tools use the JSON it writes.

    python3 build_cvindex.py BINARY names.txt cvindex.json
"""

import json
import struct
import sys


def build(binary, names):
    from capstone import CS_ARCH_X86, CS_MODE_64, Cs
    from elftools.elf.elffile import ELFFile

    with open(binary, "rb") as handle:
        segments = [(s["p_offset"], s["p_filesz"], s["p_vaddr"], s["p_flags"])
                    for s in ELFFile(handle).iter_segments() if s["p_type"] == "PT_LOAD"]
        handle.seek(0)
        data = handle.read()

    def address_of(offset):
        return next((v + offset - a for a, n, v, _ in segments if a <= offset < a + n), None)

    disassembler = Cs(CS_ARCH_X86, CS_MODE_64)
    found = {}
    for name in names:
        needle = b"\0\0" + name.encode("utf-16le") + b"\0\0"
        strings, start, result = [], 0, None
        while (start := data.find(needle, start)) >= 0:
            strings.append(address_of(start + 2))
            start += 2
        # A registration loads the name into esi, then calls the console manager.
        for text in filter(None, strings):
            reference = b"\xbe" + struct.pack("<I", text)
            for offset, size, _, flags in segments:
                position = offset
                while flags & 1 and result is None and (position := data.find(reference, position, offset + size)) >= 0:
                    result = _decode(disassembler, data, position, address_of(position))
                    position += 1
        found[name] = result
    return found


def _decode(disassembler, data, position, address):
    listing = list(disassembler.disasm(data[position:position + 130], address))[:26]
    call = next((i for i in listing if i.mnemonic == "call" and "[rax" in i.op_str), None)
    if call is None:
        return None
    slot = int(call.op_str.split("rax")[1].strip(" +]") or "0", 0)
    before = [i for i in listing if i.address < call.address]
    if slot in (0x28, 0x30, 0x38):  # RegisterConsoleVariableRef(bool/int/float&)
        targets = [int(i.op_str.split(",")[1], 0) for i in before if i.op_str.startswith("edx, 0x")]
        if targets:
            return {"kind": "ref", "type": {0x28: "?", 0x30: "i", 0x38: "f"}[slot], "addr": targets[0]}
    elif slot in (0, 8, 0x10):  # RegisterConsoleVariable(bool/int/float default)
        for number, i in enumerate(listing):
            if (i.address > call.address and i.mnemonic == "call" and number + 1 < len(listing)
                    and i.op_str in ("qword ptr [rax + 0x58]", "qword ptr [rax + 0x60]",
                                     "qword ptr [rax + 0x68]", "qword ptr [rax + 0x70]")
                    and "rip" in listing[number + 1].op_str):
                load = listing[number + 1]
                delta = int(load.op_str.split("rip")[1].split("]")[0].replace(" ", ""), 0)
                return {"kind": "ptr", "type": {0: "?", 8: "i", 0x10: "f"}[slot],
                        "addr": load.address + load.size + delta}
    return None


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    binary, names_file, output = argv
    with open(names_file, encoding="utf-8") as handle:
        names = handle.read().split()
    found = build(binary, names)
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(found, handle, indent=1, sort_keys=True)
        handle.write("\n")
    missing = [name for name, entry in found.items() if not entry]
    print(f"found {len(found) - len(missing)} of {len(found)}; not found: {' '.join(missing)}")


if __name__ == "__main__":
    main(sys.argv[1:])
