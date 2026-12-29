"""Firmware loaders: Intel HEX and AVR ELF32.

Both return a flat bytearray of flash image bytes (little-endian word pairs).
No external dependencies — PlatformIO/arduino-cli produce .hex and .elf for
the same sketch; the simulator loads either.
"""

from __future__ import annotations

import struct
from pathlib import Path


class FirmwareError(ValueError):
    """Raised when a firmware file cannot be parsed."""


def load_ihex(text: str, flash_size: int) -> bytearray:
    """Parse Intel HEX text into a flash image of `flash_size` bytes."""
    image = bytearray(b"\xff" * flash_size)  # as an erased chip
    upper = 0  # upper 16 bits of the linear address
    wrote = False
    ended = False
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ended:
            raise FirmwareError(f"line {lineno}: data follows the Intel HEX end record")
        if not line.startswith(":"):
            raise FirmwareError(f"line {lineno}: missing ':' record start")
        body = line[1:]
        if len(body) < 10 or len(body) % 2:
            raise FirmwareError(f"line {lineno}: bad record length")
        try:
            raw_bytes = bytes.fromhex(body)
        except ValueError as exc:
            raise FirmwareError(f"line {lineno}: bad hex digits") from exc
        count, addr_hi, addr_lo, rectype = raw_bytes[0], raw_bytes[1], raw_bytes[2], raw_bytes[3]
        payload = raw_bytes[4:-1]
        if len(payload) != count:
            raise FirmwareError(f"line {lineno}: length field mismatch")
        if (sum(raw_bytes) & 0xFF) != 0:
            raise FirmwareError(f"line {lineno}: checksum mismatch")
        addr = (addr_hi << 8) | addr_lo
        if rectype == 0x00:  # data
            base = upper + addr
            if base >> 28 == 1:
                continue  # settings of a micro:bit's chip beside its flash
            if base + count > flash_size:
                raise FirmwareError(f"line {lineno}: data outside flash")
            image[base : base + count] = payload
            wrote = wrote or bool(payload)
        elif rectype == 0x01:  # end of file
            if count or addr:
                raise FirmwareError(f"line {lineno}: bad Intel HEX end record")
            ended = True
        elif rectype == 0x02:  # extended segment address
            if count != 2:
                raise FirmwareError(f"line {lineno}: bad extended segment address")
            upper = ((payload[0] << 8) | payload[1]) << 4
        elif rectype == 0x04:  # extended linear address
            if count != 2:
                raise FirmwareError(f"line {lineno}: bad extended linear address")
            upper = ((payload[0] << 8) | payload[1]) << 16
        elif rectype == 0x03 or rectype == 0x05:  # start address records
            continue
        else:
            raise FirmwareError(f"line {lineno}: unknown record type 0x{rectype:02x}")
    if not wrote:
        raise FirmwareError("no data records found")
    if not ended:
        raise FirmwareError("missing Intel HEX end record")
    return image


def load_elf(data: bytes, flash_size: int) -> bytearray:
    """Load program segments of a little-endian ELF32 into a flash image."""
    if len(data) < 52 or data[:4] != b"\x7fELF":
        raise FirmwareError("not an ELF file")
    if data[4] != 1:
        raise FirmwareError("not a 32-bit ELF")
    if data[5] != 1:
        raise FirmwareError("not little-endian")
    (e_type, e_machine, _version, _entry, e_phoff, _shoff, _flags,
     _ehsize, e_phentsize, e_phnum) = struct.unpack_from("<HHIIIIIHHH", data, 16)
    if e_machine != 83 and e_machine != 0:  # EM_AVR (83); 0 = generic, be lenient
        # Some toolchains still tag AVR ELFs with machine 83; anything else we
        # refuse: loading an ARM/xtensa image into the AVR core is a hard error.
        raise FirmwareError(f"not an AVR ELF (machine {e_machine})")
    if e_phoff == 0 or e_phnum == 0:
        raise FirmwareError("ELF has no program headers")
    image = bytearray(b"\xff" * flash_size)  # as an erased chip
    wrote = False
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        (p_type, p_offset, p_vaddr, p_paddr, p_filesz,
         p_memsz) = struct.unpack_from("<IIIIII", data, off)
        if p_type != 1 or p_filesz == 0:  # PT_LOAD only
            continue
        # AVR data VMA carries the 0x800000 data-space flag; the load address
        # (LMA) in p_paddr is the real flash address. Accept anything below the
        # data-space flag that fits, so both objcopy styles load correctly.
        flash_addr = p_paddr & 0x0FFFFFFF
        if flash_addr >= 0x800000:
            flash_addr = p_vaddr & 0x0FFFFFFF
        if flash_addr >= 0x800000:
            continue  # pure RAM segment
        if flash_addr + p_filesz > flash_size:
            raise FirmwareError("program segment outside flash")
        image[flash_addr : flash_addr + p_filesz] = data[p_offset : p_offset + p_filesz]
        wrote = True
    if not wrote:
        raise FirmwareError("ELF has no flash segments")
    return image


def load_firmware(path: str | Path, flash_size: int) -> tuple[bytearray, str]:
    """Load a .hex/.elf/.bin firmware file. Returns (image, format name)."""
    path = Path(path)
    suffix = path.suffix.lower()
    data = path.read_bytes()
    if suffix in (".hex", ".ihex"):
        return load_ihex(data.decode("utf-8", "replace"), flash_size), "ihex"
    if suffix in (".elf", ".axf", ".out"):
        return load_elf(data, flash_size), "elf"
    if suffix == ".bin":
        if len(data) > flash_size:
            raise FirmwareError("binary larger than flash")
        image = bytearray(b"\xff" * flash_size)  # as an erased chip
        image[: len(data)] = data
        return image, "bin"
    # Unknown suffix: sniff the content.
    if data[:1] == b":":
        return load_ihex(data.decode("utf-8", "replace"), flash_size), "ihex"
    if data[:4] == b"\x7fELF":
        return load_elf(data, flash_size), "elf"
    raise FirmwareError(f"unsupported firmware format: {path.name}")
