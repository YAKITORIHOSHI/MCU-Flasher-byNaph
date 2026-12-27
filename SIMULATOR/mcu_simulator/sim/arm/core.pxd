# The C types that make sim/arm/core.py fast. build_avr.py compiles both. Without it the same file runs as plain Python.
cimport cython

cdef class ARMCPU:
    cdef dict __dict__
    cdef public bytearray flash, ram, registers
    cdef unsigned int* r  # the same bytes as registers, flash and ram: see build_avr.py
    cdef unsigned short* f
    cdef unsigned char* m
    cdef public object peripherals, pending, enabled, lines
    cdef public list _events
    cdef public long long cycles, next_event, counter_at, counter_from, counter_base, counter_div
    cdef public unsigned int other_sp
    cdef public int n, z, c, v, masked, threads_psp, active, level, attention
    cdef public bint sleeping, woken, restart
    @cython.locals(value=cython.longlong, upper=cython.longlong)
    cdef long long load(self, long long address, int size) except? -1
    cdef store(self, long long address, long long value, int size)
    cdef long long counter(self) except? -1
    @cython.locals(r=cython.p_uint, flash=cython.p_ushort, ram=cython.p_uchar, end=cython.longlong, limit=cython.longlong, cycles=cython.longlong,
                   pc=cython.longlong, value=cython.longlong, total=cython.longlong, full=cython.longlong, count=cython.longlong, address=cython.longlong,
                   WORD=cython.longlong, HALF=cython.longlong, EVEN=cython.longlong, TURN=cython.longlong, MAGIC=cython.longlong,
                   TOP=cython.longlong, ODD=cython.longlong, op=int, kind=int, d=int, s=int, n=int, z=int, c=int, v=int, back=int, size=int, loads=int, signed=int, carry=int)
    cpdef long long run(self, long long budget) except? -1
    @cython.locals(r=cython.p_uint, count=int, listed=int, register=int, sp=cython.longlong, value=cython.longlong)
    cdef _stack(self, int op)
    @cython.locals(r=cython.p_uint, base=int, listed=int, loads=int, register=int, address=cython.longlong)
    cdef _several(self, int op)
    @cython.locals(r=cython.p_uint, value=cython.longlong, which=int)
    cdef _special(self, int op, int second)
