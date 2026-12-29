"""Ask Windows which of a computer's graphics cards is the strongest."""

import ctypes
import uuid
from ctypes import byref, c_int32, c_size_t, c_uint32, c_void_p, c_wchar

FACTORY6, ADAPTER1 = "c1b6694f-ff09-44a9-b03c-77900a0a1d17", "29038f61-3839-4626-91fd-086879011a05"
HIGH_PERFORMANCE = 2  # DXGI_GPU_PREFERENCE. What the person chose for a program in Windows' settings goes before it.
SOFTWARE = 2          # DXGI_ADAPTER_FLAG
RELEASE, GET_DESC1, ENUM_ADAPTERS1, ENUM_BY_PREFERENCE = 2, 10, 12, 29  # places in the tables of these interfaces


class _Description(ctypes.Structure):
    _fields_ = [("name", c_wchar * 128), ("vendor", c_uint32), ("device", c_uint32), ("subsystem", c_uint32), ("revision", c_uint32),
                ("own_memory", c_size_t), ("own_system_memory", c_size_t), ("shared_memory", c_size_t),
                ("low", c_uint32), ("high", c_int32), ("flags", c_uint32)]


def _call(this, place, kinds, *values) -> int:
    table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
    return ctypes.WINFUNCTYPE(c_int32, c_void_p, *kinds)(table[place])(this, *values)


def _identity(text):
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def _listed(enumerate_one) -> list[_Description]:
    found = []
    while len(found) < 32:
        card = c_void_p()
        if enumerate_one(len(found), byref(card)) != 0:
            break
        found.append(_Description())
        try:
            if _call(card, GET_DESC1, (c_void_p,), byref(found[-1])) != 0:
                raise OSError("Windows did not describe a graphics card.")
        finally:
            _call(card, RELEASE, ())
    return found


def strongest() -> int:
    """The number of the strongest card in Windows' usual order, which is how Qt counts them. Raises OSError without an answer."""
    factory = c_void_p()
    if ctypes.WinDLL("dxgi").CreateDXGIFactory1(_identity(FACTORY6), byref(factory)) != 0:
        raise OSError("This Windows does not rank graphics cards.")
    try:
        usual = _listed(lambda number, card: _call(factory, ENUM_ADAPTERS1, (c_uint32, c_void_p), number, card))
        ranked = _listed(lambda number, card: _call(factory, ENUM_BY_PREFERENCE, (c_uint32, c_int32, c_void_p, c_void_p),
                                                    number, HIGH_PERFORMANCE, _identity(ADAPTER1), card))
    finally:
        _call(factory, RELEASE, ())
    places = [(card.low, card.high) for card in usual]
    for card in ranked:
        if not card.flags & SOFTWARE and (card.low, card.high) in places:
            return places.index((card.low, card.high))
    raise OSError("Windows has no real graphics card.")
