# The types that make C of `core.py`. See `build_avr.py`.
cimport cython

cdef class Core:
    cdef public int size, count, sources, places, curved, stores, amplifies, negative, pieces, watched
    cdef public int traced, traces, jumps, quiet
    cdef public long long time, step, tries
    cdef public double solved, error
    cdef public int[::1] kind, mate, on, row_a, from_a, row_b, from_b
    cdef public int[::1] order, lower_from, lower_row, lower_slot, upper_from, upper_col, upper_slot, targets, diagonal, spots
    cdef public int[::1] watch_row, watch_from, watch_other, watch_other_from, shape, trace_row
    cdef public double[::1] p, g, gx, push, steep, volts, amps, x, y, one, two, old_one, old_two, kept, nodes, right, hold
    cdef public double[::1] base, rest, given, level, slope, high, width, period, gate_width, gate_period, begin, trace_time, trace_volts, saved
    cdef public double[::1] matrix, sum_v, sum_a, lengths, loss, watch_gain, watch_volts, watch_side, watch_was

    cpdef void resist(self, int k, double siemens, double volts)
    @cython.locals(row=int)
    cpdef void hang(self, int rows, double siemens, double volts)
    cpdef void number(self, int k, int at, double value)
    cpdef void switch(self, int k, int on)
    @cython.locals(at=int, kind=int, m=int, x=double, y=double, rise=double, amps=double, slope=double, fall=double, a=double,
                   slope_a=double, over=double, soft=double, slope_b=double, most=double, b=double, left=double, right=double, wide=double,
                   turn=double, wants=double, gain=double, load=double, root=double, per=double, drag=double,
                   share=double, moved=double, coil=double, p="double[::1]")
    cdef void _bend(self, int k, double tau) noexcept
    @cython.locals(p="double[::1]", at=int, j=int, x=double, y=double, wide=double, forward=double, backward=double, g_f=double,
                   g_r=double, early=double, d_early=double, crowd=double, charge=double, dq_x=double, dq_y=double,
                   through=double, dt_x=double, dt_y=double, broken=double, base=double, db_x=double, db_y=double,
                   collector=double, dc_x=double, dc_y=double, r_b=double, r_c=double, r_e=double, m_xx=double, m_xy=double,
                   m_yx=double, m_yy=double, bottom=double, i_xx=double, i_xy=double, i_yx=double, i_yy=double, u=double, v=double)
    cdef void _bend_bipolar(self, int k) noexcept
    @cython.locals(p="double[::1]", at=int, x=double, y=double, turned=bint, wide=double, over=double, open_=double,
                   d_open=double, grown=double, longer=double, amps=double, by_x=double, by_y=double, r_s=double, r_all=double,
                   share=double)
    cdef void _bend_mosfet(self, int k) noexcept
    @cython.locals(p="double[::1]", at=int, kind=int, j=int, volts=double, amps=double, new=double, old=double, wide=double,
                   to=double, base=double, new_x=double, new_y=double, old_x=double, old_y=double, knee=double, x=double,
                   y=double, moved=double, start=double, most=double, reach=double, before=double, after=double, edge=double,
                   low=double, high=double, outside=bint, share=double, aims=double, beyond=bint, side=int, slope=double, over=double)
    cdef double _look(self, int k, double tau) noexcept
    @cython.locals(matrix="double[::1]", spots="int[::1]", place=int, row=int, k=int, g=double, at=int)
    cdef void _fill(self, double tie) noexcept
    @cython.locals(matrix="double[::1]", target=int, step=int, pivot=double, first=int, last=int, low=int, factor=double, up=int)
    cdef bint _eliminate(self) noexcept
    @cython.locals(right="double[::1]", matrix="double[::1]", given="double[::1]", nodes="double[::1]", row=int, k=int,
                   push=double, step=int, value=double, low=int, up=int)
    cdef void _substitute(self, double tie) noexcept
    @cython.locals(fresh=bint, k=int, turn=int, worst=double, moved=double)
    cdef bint _agree(self, double tau, double tie) noexcept
    @cython.locals(kept="double[::1]", count=int, k=int, row=int)
    cdef void _keep(self) noexcept
    @cython.locals(kept="double[::1]", count=int, k=int, row=int)
    cdef void _return(self, bint stores) noexcept
    @cython.locals(row=int, k=int, tie=double, good=int, turn=int, still=bint)
    cdef bint _settle(self, double tau) noexcept
    @cython.locals(k=int)
    cpdef void settle(self, bint steady=*)
    @cython.locals(k=int, row=int, lost=bint)
    cdef void _recover(self) noexcept
    @cython.locals(count=int, saved="double[::1]", at=int, k=int, row=int)
    cpdef void save(self, int slot)
    @cython.locals(count=int, saved="double[::1]", at=int, k=int, row=int)
    cpdef void load(self, int slot)
    @cython.locals(p="double[::1]", worst=double, k=int, kind=int, at=int, volts=double, pull=double, gap=double)
    cpdef double restless(self)
    @cython.locals(p="double[::1]", at=int, kind=int)
    cpdef double drift(self, int k, bint second)
    @cython.locals(now="long long", source=int, k=int, on=int, shape=int, turn=double)
    cdef void _sources(self, double passed) noexcept
    @cython.locals(found=double, number=int, k=int, period=double, width=double, at=double, left=double)
    cdef double _edge(self) noexcept
    @cython.locals(p="double[::1]", at=int, kind=int)
    cdef void _store(self, int k, double tau) noexcept
    @cython.locals(p="double[::1]", count=int, seconds=double, tau=double, k=int, kept="double[::1]", half=int, first=double, kind=int,
                   before=double, before_two=double, bent=double, top=double, allowed=double)
    cdef bint _go(self, long long cycles) noexcept
    @cython.locals(count=int, kept="double[::1]", half=int, k=int, at=int)
    cdef void _note(self, long long cycles) noexcept
    @cython.locals(count=int, sum_v="double[::1]", sum_a="double[::1]", lengths="double[::1]", total=double, piece=int, a=int, b=int,
                   apart=double, k=int, most=double, into=int, to=int, first=double, second=double)
    cdef void _merge(self) noexcept
    @cython.locals(count=int, sum_v="double[::1]", sum_a="double[::1]", lengths="double[::1]", least=double, into=int, other=int,
                   first=int, second=int, a=int, b=int, last=int, k=int, apart=double)
    cpdef void gather(self, int most)
    @cython.locals(at=int, number=int)
    cdef void _trace(self) noexcept
    @cython.locals(total=double, piece=int, k=int)
    cpdef flows(self)
    cpdef void wait(self, int w, int row, int source, int other, int other_source, double gain, double volts, double side)
    @cython.locals(row=int, other=int, volts=double)
    cdef double _over(self, int w) noexcept
    @cython.locals(w=int)
    cdef int _crossed(self) noexcept
    cpdef int beyond(self)
    @cython.locals(left="long long", step="long long", planned="long long", edge=double, found=bint, hit=int, at=int, w=int)
    cpdef int advance(self, long long until, long long longest, bint whole)

cdef double _grown(double exponent) noexcept
cdef double _climb(double new, double old, double wide, double knee) noexcept
