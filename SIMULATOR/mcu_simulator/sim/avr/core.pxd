# Compile the existing Python instruction handlers without maintaining a second implementation.
cimport cython

cdef class AVRCPU:
    cdef dict __dict__
    cdef public int pc, pc_mask, _next_irq_addr
    cdef public long long cycles, timer_start, timer_end, irq_from
    cdef public int timer_div, timer_count, timer_flags
    cdef public bint sleeping
    cdef public bytearray data
    cdef unsigned char* regs  # the bytes of data, for registers: see build_avr.py
    cdef public dict read_hooks, write_hooks, pending
    cdef public list code, _events
    cdef public bytes ops
    cpdef int read_data(self, int addr)
    cpdef void write_data(self, int addr, int value, int mask=*)
    cpdef void _take_interrupt(self, int addr)
    @cython.locals(end=cython.longlong, due=cython.longlong, check=int)
    cpdef long long run(self, long long cycle_budget)

# noexcept: these only work on registers and cannot fail. Without it C asks Python for an error after each of them.
cpdef void _h_adc(AVRCPU cp, int d, int r) noexcept
cpdef void _h_add(AVRCPU cp, int d, int r) noexcept
cpdef void _h_adiw(AVRCPU cp, int d, int k) noexcept
cpdef void _h_and(AVRCPU cp, int d, int r) noexcept
cpdef void _h_andi(AVRCPU cp, int d, int k) noexcept
cpdef void _h_asr(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_bclr(AVRCPU cp, int s, int _b) noexcept
cpdef void _h_bset(AVRCPU cp, int s, int _b) noexcept
cpdef void _h_bld(AVRCPU cp, int d, int b) noexcept
cpdef void _h_bst(AVRCPU cp, int d, int b) noexcept
cpdef void _h_brbc(AVRCPU cp, int k, int s) noexcept
cpdef void _h_brbs(AVRCPU cp, int k, int s) noexcept
cpdef void _h_call(AVRCPU cp, int k, int _b)
cpdef void _h_jmp(AVRCPU cp, int k, int _b) noexcept
cpdef void _h_cbi(AVRCPU cp, int a, int b)
cpdef void _h_sbi(AVRCPU cp, int a, int b)
cpdef void _h_com(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_cp(AVRCPU cp, int d, int r) noexcept
cpdef void _h_cpc(AVRCPU cp, int d, int r) noexcept
cpdef void _h_cpi(AVRCPU cp, int d, int k) noexcept
cpdef void _h_cpse(AVRCPU cp, int packed, int skip) noexcept
cpdef void _h_dec(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_inc(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_eor(AVRCPU cp, int d, int r) noexcept
cpdef void _h_or(AVRCPU cp, int d, int r) noexcept
cpdef void _h_ori(AVRCPU cp, int d, int k) noexcept
cpdef void _h_sub(AVRCPU cp, int d, int r) noexcept
cpdef void _h_subi(AVRCPU cp, int d, int k) noexcept
cpdef void _h_sbc(AVRCPU cp, int d, int r) noexcept
cpdef void _h_sbci(AVRCPU cp, int d, int k) noexcept
cpdef void _h_in(AVRCPU cp, int d, int a)
cpdef void _h_out(AVRCPU cp, int r, int a)
cpdef void _h_ldi(AVRCPU cp, int d, int k) noexcept
cpdef void _h_nop(AVRCPU cp, int _a, int _b) noexcept
cpdef void _h_lds(AVRCPU cp, int d, int k)
cpdef void _h_sts(AVRCPU cp, int d, int k)
cpdef void _h_ld(AVRCPU cp, int d, int m)
cpdef void _h_st(AVRCPU cp, int r, int m)
cpdef void _h_ldx(AVRCPU cp, int d, int m)
cpdef void _h_stx(AVRCPU cp, int r, int m)
cpdef void _h_ldy(AVRCPU cp, int d, int m)
cpdef void _h_sty(AVRCPU cp, int r, int m)
cpdef void _h_ldz(AVRCPU cp, int d, int m)
cpdef void _h_stz(AVRCPU cp, int r, int m)
cpdef void _h_lpm(AVRCPU cp, int d, int inc)
cpdef void _h_mov(AVRCPU cp, int d, int r) noexcept
cpdef void _h_movw(AVRCPU cp, int d, int r) noexcept
cpdef void _h_mul(AVRCPU cp, int d, int r) noexcept
cpdef void _h_muls(AVRCPU cp, int d, int r) noexcept
cpdef void _h_mulsu(AVRCPU cp, int d, int r) noexcept
cpdef void _h_fmul(AVRCPU cp, int d, int r) noexcept
cpdef void _h_neg(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_pop(AVRCPU cp, int d, int _b)
cpdef void _h_push(AVRCPU cp, int d, int _b)
cpdef void _h_rcall(AVRCPU cp, int k, int _b)
cpdef void _h_ret(AVRCPU cp, int _a, int _b)
cpdef void _h_reti(AVRCPU cp, int _a, int _b)
cpdef void _h_rjmp(AVRCPU cp, int k, int _b) noexcept
cpdef void _h_ijmp(AVRCPU cp, int _a, int _b) noexcept
cpdef void _h_icall(AVRCPU cp, int _a, int _b)
cpdef void _h_lsr(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_ror(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_sbiw(AVRCPU cp, int d, int k) noexcept
cpdef void _h_sbic(AVRCPU cp, int a, int packed)
cpdef void _h_sbis(AVRCPU cp, int a, int packed)
cpdef void _h_sbrc(AVRCPU cp, int packed, int bit) noexcept
cpdef void _h_sbrs(AVRCPU cp, int packed, int bit) noexcept
cpdef void _h_swap(AVRCPU cp, int d, int _b) noexcept
cpdef void _h_sleep(AVRCPU cp, int _a, int _b)
cpdef void _h_wdr(AVRCPU cp, int _a, int _b)
cpdef void _h_break(AVRCPU cp, int _a, int _b)
cpdef void _h_xch(AVRCPU cp, int d, int _b)
cpdef void _h_lac(AVRCPU cp, int d, int _b)
cpdef void _h_las(AVRCPU cp, int d, int _b)
cpdef void _h_lat(AVRCPU cp, int d, int _b)
cpdef void _h_undefined(AVRCPU cp, int _a, int _b)
