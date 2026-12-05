#!/usr/bin/env python3
import pathlib
import struct
import sys

EM_ARM = 40
SET_MIXER_MIC = 0xC0044106
OLD_MOV = 0xE3A03001  # mov r3, #1
NEW_MOV = 0xE3A03002  # mov r3, #2
ADD_R2_SP_12 = 0xE28D200C
MOV_R0_R5 = 0xE1A00005
STR_R3_SP_12 = 0xE58D300C


def fail(msg):
    raise SystemExit(msg)


def parse_load_segments(data):
    if len(data) < 52 or data[:4] != b"\x7fELF":
        fail("not an ELF file")
    if data[4] != 1 or data[5] != 1:
        fail("expected ELF32 little-endian")
    if struct.unpack_from("<H", data, 18)[0] != EM_ARM:
        fail("expected EM_ARM ELF")
    phoff = struct.unpack_from("<I", data, 28)[0]
    phentsize = struct.unpack_from("<H", data, 42)[0]
    phnum = struct.unpack_from("<H", data, 44)[0]
    if phentsize < 32 or phoff + phentsize * phnum > len(data):
        fail("invalid ELF program-header table")
    segs = []
    for i in range(phnum):
        off = phoff + i * phentsize
        p_type, p_offset, p_vaddr, _paddr, p_filesz, _memsz, _flags, _align = struct.unpack_from("<IIIIIIII", data, off)
        if p_type == 1 and p_filesz:
            segs.append((p_vaddr, p_vaddr + p_filesz, p_offset))
    if not segs:
        fail("ELF has no file-backed PT_LOAD segments")
    return segs


def va_to_offset(va, segs, size, file_size):
    for start, end, file_off in segs:
        if start <= va and va + size <= end:
            result = file_off + (va - start)
            if result + size <= file_size:
                return result
    fail(f"cannot map virtual address 0x{va:08x} to file data")


def is_ldr_r1_pc(word):
    return (word & 0xFFFFF000) == 0xE59F1000


def is_bl(word):
    return (word & 0xFF000000) == 0xEB000000


def main():
    if len(sys.argv) != 2:
        fail(f"usage: {sys.argv[0]} <majestic-elf>")
    path = pathlib.Path(sys.argv[1])
    data = bytearray(path.read_bytes())
    segs = parse_load_segments(data)

    matches = []
    for off in range(0, len(data) - 24 + 1, 4):
        w = struct.unpack_from("<6I", data, off)
        if (w[1] & 0xFFFFF000) != 0xE59F1000:
            continue
        if w[2:] [0] != ADD_R2_SP_12 or w[3] != MOV_R0_R5 or w[4] != STR_R3_SP_12 or not is_bl(w[5]):
            continue
        if w[0] not in (OLD_MOV, NEW_MOV):
            continue

        ldr = w[1]
        imm = ldr & 0xFFF
        ldr_va = None
        for start, end, file_off in segs:
            if file_off <= off + 4 < file_off + (end - start):
                ldr_va = start + ((off + 4) - file_off)
                break
        if ldr_va is None:
            continue
        literal_va = ldr_va + 8 + imm
        try:
            literal_off = va_to_offset(literal_va, segs, 4, len(data))
        except SystemExit:
            continue
        literal = struct.unpack_from("<I", data, literal_off)[0]
        if literal == SET_MIXER_MIC:
            matches.append((off, w[0]))

    if len(matches) != 1:
        details = ", ".join(f"0x{o:x}:{'patched' if v == NEW_MOV else 'original'}" for o, v in matches) or "none"
        fail(f"expected exactly one verified SET_MIXER_MIC call site; found {len(matches)} ({details}); refusing to modify binary")

    off, current = matches[0]
    if current == NEW_MOV:
        print(f"{path}: already patched (IN_D), feature at file offset 0x{off:x}")
        return 0

    struct.pack_into("<I", data, off, NEW_MOV)
    path.write_bytes(data)
    print(f"{path}: patched IN1 -> IN_D; feature located at file offset 0x{off:x}")
    return 0


if __name__ == "__main__":
    main()
