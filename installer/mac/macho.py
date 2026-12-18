"""Tiny Mach-O reader: dylib deps, rpaths, code signature; thin fat files to one arch."""
import struct

FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF
MH_MAGIC_64 = 0xFEEDFACF
CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_ID_DYLIB = 0xC, 0x80000018, 0x8000001F, 0xD
LC_RPATH, LC_CODE_SIGNATURE, LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX = 0x8000001C, 0x1D, 0x32, 0x24


def kind(data):
    if len(data) < 8:
        return None
    m = struct.unpack(">I", data[:4])[0]
    if m in (FAT_MAGIC, FAT_MAGIC_64):
        n = struct.unpack(">I", data[4:8])[0]
        return "fat" if 0 < n < 20 else None   # 0xCAFEBABE is also a Java class magic
    if struct.unpack("<I", data[:4])[0] == MH_MAGIC_64:
        return "thin"
    return None


def slices(data):
    """[(cputype, offset, size)]"""
    k = kind(data)
    if k == "thin":
        return [(struct.unpack("<i", data[4:8])[0] & 0xFFFFFFFF, 0, len(data))]
    if k != "fat":
        return []
    m, n = struct.unpack(">II", data[:8])
    out = []
    for i in range(n):
        if m == FAT_MAGIC:
            cpu, _sub, off, size, _al = struct.unpack(">iiIII", data[8 + 20 * i: 28 + 20 * i])
        else:
            cpu, _sub, off, size, _al, _r = struct.unpack(">iiQQII", data[8 + 32 * i: 40 + 32 * i])
        out.append((cpu & 0xFFFFFFFF, off, size))
    return out


def thin(data, cpu=CPU_ARM64):
    """The slice for cpu (bytes), or None if absent."""
    for c, off, size in slices(data):
        if c == cpu:
            return data[off:off + size]
    return None


def info(data):
    """{'deps': [...], 'rpaths': [...], 'id': str, 'signed': bool, 'minos': str} for a thin arm64/x86_64 image."""
    magic, cpu, _sub, ftype, ncmds, _size, _flags, _res = struct.unpack("<IiiIIIII", data[:32])
    assert magic == MH_MAGIC_64
    off = 32
    out = {"deps": [], "rpaths": [], "id": "", "signed": False, "minos": "", "filetype": ftype}

    def cstr(o):
        return data[o:data.index(b"\0", o)].decode("utf-8", "replace")

    for _ in range(ncmds):
        cmd, size = struct.unpack("<II", data[off:off + 8])
        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB):
            name_off = struct.unpack("<I", data[off + 8:off + 12])[0]
            out["deps"].append((cstr(off + name_off), cmd == LC_LOAD_WEAK_DYLIB))
        elif cmd == LC_ID_DYLIB:
            out["id"] = cstr(off + struct.unpack("<I", data[off + 8:off + 12])[0])
        elif cmd == LC_RPATH:
            out["rpaths"].append(cstr(off + struct.unpack("<I", data[off + 8:off + 12])[0]))
        elif cmd == LC_CODE_SIGNATURE:
            out["signed"] = True
        elif cmd == LC_BUILD_VERSION:
            _plat, minos = struct.unpack("<II", data[off + 8:off + 16])
            out["minos"] = f"{minos >> 16}.{(minos >> 8) & 0xFF}"
        elif cmd == LC_VERSION_MIN_MACOSX:
            v = struct.unpack("<I", data[off + 8:off + 12])[0]
            out["minos"] = f"{v >> 16}.{(v >> 8) & 0xFF}"
        off += size
    return out
