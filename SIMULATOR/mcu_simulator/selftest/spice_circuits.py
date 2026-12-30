"""Circuits for `test_accuracy.py`, each as parts of the Simulator and as a netlist of ngspice, a free SPICE.

Run this file on a computer with ngspice after a change to a circuit or to one of the numbers here. It solves all of them and
writes the answers to ``spice_circuits.json``. The test itself only needs that file.

A part is (kind, properties, "PIN:node PIN:node"). The numbers of the diodes and transistors come from the makers' own models or
data sheets, and those of the lamps, motors and coils from the Simulator's parts.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from bisect import bisect
from concurrent.futures import ThreadPoolExecutor
from math import exp, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory

ANSWERS = Path(__file__).with_name("spice_circuits.json")

VT = .025852
MODELS = """
.model D4007 D(IS=7.02767n RS=0.0341512 N=1.80803 CJO=10p TT=1n BV=1000 IBV=50n)
.model D4148 D(IS=2.52n RS=0.568 N=1.752 CJO=4p M=.4 TT=1n BV=100 IBV=100u)
.model D5819 D(IS=31.7u RS=0.051 N=1.373 CJO=110p M=.35 BV=40 IBV=1m)
.model Q2222 NPN(IS=1E-14 VAF=100 BF=200 IKF=0.3 BR=3 RB=10 RC=.3 RE=.2 CJC=8p CJE=25p TF=.4n)
.model Q2907 PNP(IS=1E-14 VAF=120 BF=250 IKF=0.3 BR=3 RB=10 RC=.3 RE=.2 CJC=8p CJE=30p TF=.4n)
.model QTIPD NPN(IS=2E-14 VAF=100 BF=70 IKF=2 BR=2 RB=5 RC=.2 RE=.05)
.model QTIPP NPN(IS=2E-13 VAF=100 BF=60 IKF=6 BR=2 RB=.5 RC=.08 RE=.03)
.model DBODY D(IS=1E-11 RS=.01 N=1.1)
.model MIRLZ NMOS(LEVEL=1 VTO=2.02 KP=50 LAMBDA=.0026)
.model M7000 NMOS(LEVEL=1 VTO=2.1 KP=.25 LAMBDA=.005)
.model M9540 PMOS(LEVEL=1 VTO=-3.4 KP=8 LAMBDA=.01)
.model M250 PMOS(LEVEL=1 VTO=-2.3 KP=.056 LAMBDA=.01)
.subckt tip120 b c e
Q1 c b m QTIPD
Q2 c m e QTIPP
R1 b m 8k
R2 m e 120
D1 e c DBODY
.ends
.subckt opamp plus minus out vp vn
Rin plus minus 2meg
Rp vp vn 6k
B1 vn x I=8m*tanh(V(plus,minus)/80m)
R1 x vn 2meg
C1 x vn 16n
B3 x vn I=max(V(x,vn)-V(vp,vn)+1,0)*.5-max(1-V(x,vn),0)*.5
E1 y vn x vn 1
Ro y out 75
.ends
.model SHIGH SW(VT=.5 VH=.1 RON=1 ROFF=1e10)
.model SLOW SW(VT=.5 VH=.1 RON=10 ROFF=1e10)
.model SDIS SW(VT=.5 VH=.1 RON=15 ROFF=1e10)
.model SPULL SW(VT=.5 VH=.1 RON=35 ROFF=1e10)
.model D555 D(IS=7.8357e-17 RS=3.5 N=1.60079)
* A 555 after the block diagram of its data sheet: two comparators, a latch that TRIG sets first, and what is at its pins
.subckt timer trig out reset ctrl thres dis vcc
R1 vcc ctrl 5k
R2 ctrl half 5k
R3 half 0 5k
B1 s 0 V=V(reset)<.7 ? 0 : (V(trig)<V(half) ? 1 : (V(thres)>V(ctrl) ? 0 : (V(q)>.5 ? 1 : 0)))
R4 s q 1k
C1 q 0 50p
E1 n 0 VALUE={1-V(q)}
S1 dis 0 n 0 SDIS
S2 vcc h q 0 SHIGH
D1 h out D555
S3 out 0 n 0 SLOW
R5 out 0 20k
.ends
.subckt comparator plus minus out
B1 s 0 V=V(minus)>V(plus) ? 1 : 0
R1 s q 1k
C1 q 0 20p
S1 out 0 q 0 SPULL
.ends
* An inverter with a Schmitt trigger, from 0 to 5 V
.subckt schmitt in out
B1 s 0 V=V(q)>2.5 ? (V(in)>5*2.38/4.5 ? 0 : 5) : (V(in)<5*1.4/4.5 ? 5 : 0)
R1 s q 1k
C1 q 0 20p
B2 out 0 V=V(q)>2.5 ? 5 : 0
.ends
"""


def led(volts, n, rs):
    """A LED's saturation current, so that 13.6 mA need ``volts``."""
    return .0136 / (exp((volts - .0136 * rs) / (n * VT)) - 1)


LEDS = {"red": (2.0, 1.9, 5.0), "green": (3.0, 3.0, 15.0), "blue": (3.0, 3.0, 15.0), "white": (3.0, 3.0, 15.0),
        "yellow": (2.1, 1.9, 5.0), "infrared": (1.4, 1.7, 2.0)}


def pins(text) -> dict:
    return dict(pair.split(":") for pair in text.split())


def spice(pid, kind, props, wiring):
    """The lines of the netlist for one part."""
    n, props = pins(wiring), props or {}
    if kind == "resistor":
        return f"R{pid} {n['1']} {n['2']} {props['ohms']}"
    if kind.startswith("capacitor"):
        a, b = n.values()
        unit, esr, usual = {"capacitor-ceramic": (1e-9, .05, 100), "capacitor-film": (1e-9, .02, 100), "capacitor-electrolytic": (1e-6, .2, 100)}[kind]
        return f"R{pid}e {a} {pid}i {esr}\nC{pid} {pid}i {b} {props.get('capacitance', usual) * unit}"
    if kind == "inductor":
        henry = props["inductance"] * {"uH": 1e-6, "mH": 1e-3, "H": 1}[props["unit"]]
        return f"R{pid}w {n['1']} {pid}i {max(1e-3, 20 * sqrt(henry) / props.get('rating', 1))}\nL{pid} {pid}i {n['2']} {henry}"
    if kind == "dc-supply":
        return f"V{pid} {n['V+']} {n['GND']} PULSE(0 {props['voltage']} 0 1n 1n 1e6 2e6)"
    if kind == "ac-supply":
        return f"V{pid} {n['V~']} {n['GND']} SIN(0 {props['voltage'] * sqrt(2)} {props.get('frequency', 60)})"
    if kind == "function-generator":
        f, a, o = props["frequency"], props["amplitude"], props["offset"]
        shape = {"sine": f"SIN({o} {a / 2} {f})", "square": f"PULSE({o - a / 2} {o + a / 2} 0 10n 10n {.5 / f} {1 / f})",
                 "triangle": f"PULSE({o - a / 2} {o + a / 2} {-.25 / f} {.5 / f} {.5 / f} 1n {1 / f})"}[props["waveform"]]
        return f"V{pid} {pid}i {n['GND']} {shape}\nR{pid} {pid}i {n['V~']} 50"
    if kind.startswith("battery"):
        volts, ohms = {"battery-9v": (9, 1.7), "battery-aa": (1.5, .15), "battery-cr2032": (3, 15)}[kind]
        return f"V{pid} {pid}i {n['GND']} {volts}\nR{pid} {pid}i {n['V+']} {ohms}"
    if kind in ("diode", "diode-signal", "diode-schottky"):
        return f"D{pid} {n['A']} {n['K']} {dict(diode='D4007').get(kind) or {'diode-signal': 'D4148', 'diode-schottky': 'D5819'}[kind]}"
    if kind == "diode-zener":
        volts, amps = props["voltage"], .25 / props["voltage"]  # 1N4728 to 1N4764: that voltage at a quarter of a watt
        ohms, width = {3.3: (6 - .16 / amps, .16), 5.1: (4 - .06 / amps, .06)}[volts]
        return (f".model Z{pid} D(IS=2n RS=.05 N=1.8)\nD{pid} {n['A']} {n['K']} Z{pid}\n"
                f".model Y{pid} D(IS={amps * exp(-10)} RS={ohms} N={width / VT})\nD{pid}b {n['K']} {pid}y Y{pid}\nV{pid}y {pid}y {n['A']} {volts - amps * ohms - 10 * width}")
    if kind == "led":
        volts, em, rs = LEDS[props.get("color", "red")]
        return f".model L{pid} D(IS={led(volts, em, rs)} N={em} RS={rs})\nD{pid} {n['A']} {n['K']} L{pid}"
    if kind in ("npn", "pnp"):
        return f"Q{pid} {n['C']} {n['B']} {n['E']} {'Q2222' if kind == 'npn' else 'Q2907'}"
    if kind == "tip120":
        return f"X{pid} {n['B']} {n['C']} {n['E']} tip120"
    if kind in ("nmos", "nmos-small", "pmos", "pmos-small"):
        model, rs, rd = {"nmos": ("MIRLZ", .012, .001), "nmos-small": ("M7000", .3, .2), "pmos": ("M9540", .05, .03), "pmos-small": ("M250", 3, 3)}[kind]
        a, k = (n['S'], n['D']) if kind[0] == "n" else (n['D'], n['S'])
        return f"M{pid} {pid}d {n['G']} {pid}s {pid}s {model} L=1u W=1u\nR{pid}d {pid}d {n['D']} {rd}\nR{pid}s {pid}s {n['S']} {rs}\nR{pid}g {n['G']} {n['S']} 100meg\nD{pid} {a} {k} DBODY"
    if kind == "ic-lm741":
        return f"X{pid} {n['3']} {n['2']} {n['6']} {n['VCC']} {n['GND']} opamp"
    if kind == "ic-ne555":
        return f"X{pid} {' '.join(n.get(pin, pid + pin) for pin in ('2', '3', '4', '5', '6', '7'))} {n['VCC']} timer"
    if kind == "ic-ne556":
        return "\n".join(f"X{pid}{half} {' '.join(n.get(pin, pid + pin) for pin in legs)} {n['VCC']} timer" for half, legs in enumerate(
            (("6", "5", "4", "3", "2", "1"), ("8", "9", "10", "11", "12", "13"))))
    if kind == "ic-lm393":
        return f"X{pid} {n['3']} {n['2']} {n['1']} comparator"
    if kind == "ic-74hc14":
        return f"X{pid} {n['1']} {n['2']} schmitt"
    if kind == "lm317":
        return (f"C{pid} {n['OUT']} 0 1u\nB{pid} {n['IN']} {n['OUT']} I=1.2*tanh(max(V({n['IN']},{n['OUT']}),0)/.5)*(1+tanh((1.25-V({n['OUT']},{n['ADJ']}))*200))/2\n"
                f"I{pid} {n['IN']} {n['ADJ']} 50u")
    if kind in ("lm7805", "l7812", "ld1117v33"):
        volts, drop = {"lm7805": (5, 2), "l7812": (12, 2), "ld1117v33": (3.3, 1.1)}[kind]
        return f"B{pid} {n['V+']} {n['GND']} V=min({volts},max(V({n['VCC']},{n['GND']})-{drop},0))"
    if kind == "dc-motor":  # 5 ohms, 1 A at a standstill, 100 mA running at 5 V, 30 ms to get going, 1.5 mH
        return (f"R{pid} {n['M+']} {pid}a 5\nL{pid} {pid}a {pid}e 1.5m\nC{pid} {pid}e {n['M-']} 6m\n"
                f"B{pid} {pid}e {n['M-']} I=.1*tanh(V({pid}e,{n['M-']})/.05)")
    if kind == "relay-spdt":
        return f"R{pid} {n['COIL1']} {pid}i 69\nL{pid} {pid}i {n['COIL2']} .2\nR{pid}a {n['COIL1']} {n['COIL2']} 1meg"
    if kind == "light-bulb":
        return f"R{pid} {n['1']} {n['2']} {props['volts'] ** 2 / props['watts']}"
    raise KeyError(kind)


S5, S12 = ("dc-supply", {"voltage": 5}, "V+:v GND:0"), ("dc-supply", {"voltage": 12}, "V+:v GND:0")
R = lambda ohms, a, b: ("resistor", {"ohms": ohms, "watts": 50.0}, f"1:{a} 2:{b}")
CE = lambda nf, a, b: ("capacitor-ceramic", {"capacitance": nf}, f"1:{a} 2:{b}")
EL = lambda uf, a, b: ("capacitor-electrolytic", {"capacitance": uf, "rating": 63.0}, f"+:{a} -:{b}")
L = lambda size, unit, a, b, rating=1.0: ("inductor", {"inductance": size, "unit": unit, "rating": rating}, f"1:{a} 2:{b}")
D = lambda a, k, kind="diode": (kind, None, f"A:{a} K:{k}")
Z = lambda volts, a, k: ("diode-zener", {"voltage": volts}, f"A:{a} K:{k}")
LED = lambda color, a, k: ("led", {"color": color}, f"A:{a} K:{k}")
Q = lambda b, c, e, kind="npn": (kind, None, f"B:{b} C:{c} E:{e}")
M = lambda g, d, s, kind="nmos": (kind, None, f"G:{g} D:{d} S:{s}")
AC = lambda volts, a="v", hertz=60: ("ac-supply", {"voltage": volts, "frequency": hertz, "current_limit": 10.0}, f"V~:{a} GND:0")
FG = lambda wave, hertz, amp, offset, a="v": ("function-generator", {"waveform": wave, "frequency": hertz, "amplitude": amp, "offset": offset}, f"V~:{a} GND:0")
OP = lambda plus, minus, out, vcc="v", gnd="0": ("ic-lm741", None, f"3:{plus} 2:{minus} 6:{out} VCC:{vcc} GND:{gnd}")

T = lambda trig, out, thres, dis, ctrl="k": ("ic-ne555", None, f"VCC:v GND:0 4:v 2:{trig} 3:{out} 6:{thres} 7:{dis} 5:{ctrl}")
T2 = lambda one, two: ("ic-ne556", None, "VCC:v GND:0 4:v 10:v " + " ".join(f"{pin}:{node}" for legs, nodes in (("65213", one), (("8", "9", "12", "13", "11"), two))
                                                                              for pin, node in zip(legs, nodes)))  # TRIG, OUT, THRES, DISCH and CTRL of each half
CMP = lambda plus, minus, out: ("ic-lm393", None, f"VCC:v GND:0 3:{plus} 2:{minus} 1:{out}")
SERVO = lambda knob: dict(s=S5, a=R(270e3, "v", "d"), b=R(6800, "d", "c"), c=CE(100, "c", "0"), k=CE(10, "k", "0"), u=T2(("c", "o", "c", "d", "k"), ("o", "q", "w", "w", "m")),
                          r=R(22000, "v", "w"), f=CE(100, "w", "0"), g=CE(10, "m", "0"), h=R(1000, "v", "m"), l=R(910, "m", "0"), p=R(1600, "m", "x"),
                          y=R(max(.1, 100 * (100 - knob)), "v", "x"), z=R(max(.1, 100 * knob), "x", "0"))  # the owner's servo tester, with its knob at so many percent

# name: (parts, what to look at). A steady circuit looks at "v(node)" and "i(part)", waves at (reading, node, from, to) with rms, mean, max, min, pp, hertz, width or at.
STEADY = {
    "LED red 220R 5V": (dict(s=S5, r=R(220, "v", "a"), d=LED("red", "a", "0")), "v(a) i(r)"),
    "LED red 1k 5V": (dict(s=S5, r=R(1000, "v", "a"), d=LED("red", "a", "0")), "v(a) i(r)"),
    "LED red 10k 5V": (dict(s=S5, r=R(10000, "v", "a"), d=LED("red", "a", "0")), "v(a) i(r)"),
    "LED red 1M 5V": (dict(s=S5, r=R(1e6, "v", "a"), d=LED("red", "a", "0")), "v(a) i(r)"),
    "LED blue 100R 5V": (dict(s=S5, r=R(100, "v", "a"), d=LED("blue", "a", "0")), "v(a) i(r)"),
    "LED blue 1k on 3V cell": (dict(s=("battery-cr2032", None, "V+:v GND:0"), r=R(47, "v", "a"), d=LED("blue", "a", "0")), "v(a) i(r)"),
    "LED white straight on 3V cell": (dict(s=("battery-cr2032", None, "V+:v GND:0"), d=LED("white", "v", "0")), "v(v) i(d)"),
    "two LEDs in parallel, red and blue": (dict(s=S5, r=R(220, "v", "a"), d=LED("red", "a", "0"), e=LED("blue", "a", "0")), "v(a) i(d) i(e)"),
    "three red LEDs in series 9V": (dict(s=("battery-9v", None, "V+:v GND:0"), r=R(220, "v", "a"), d=LED("red", "a", "b"), e=LED("red", "b", "c"), f=LED("red", "c", "0")), "v(a) i(r)"),
    "divider 10k 20k": (dict(s=S5, a=R(10000, "v", "m"), b=R(20000, "m", "0")), "v(m) i(a)"),
    "bridge": (dict(s=S12, a=R(1000, "v", "m"), b=R(2200, "m", "0"), c=R(3300, "v", "n"), d=R(1000, "n", "0"), e=R(470, "m", "n")), "v(m) v(n) i(e)"),
    "1N4007 at 1mA": (dict(s=S5, r=R(4300, "v", "a"), d=D("a", "0")), "v(a)"),
    "1N4007 at 1A": (dict(s=S12, r=R(11.1, "v", "a"), d=D("a", "0")), "v(a)"),
    "1N4148 at 10uA": (dict(s=S5, r=R(470000, "v", "a"), d=D("a", "0", "diode-signal")), "v(a)"),
    "1N4148 at 5mA": (dict(s=S5, r=R(860, "v", "a"), d=D("a", "0", "diode-signal")), "v(a)"),
    "1N4148 at 100mA": (dict(s=S5, r=R(41, "v", "a"), d=D("a", "0", "diode-signal")), "v(a)"),
    "1N5819 at 10mA": (dict(s=S5, r=R(480, "v", "a"), d=D("a", "0", "diode-schottky")), "v(a)"),
    "1N5819 at 1A": (dict(s=S5, r=R(4.6, "v", "a"), d=D("a", "0", "diode-schottky")), "v(a)"),
    "Zener 5V1, 12V, 330R": (dict(s=S12, r=R(330, "v", "a"), d=Z(5.1, "0", "a")), "v(a) i(r)"),
    "Zener 5V1 with 470R load": (dict(s=S12, r=R(330, "v", "a"), d=Z(5.1, "0", "a"), l=R(470, "a", "0")), "v(a) i(r)"),
    "Zener 3V3 at 1mA": (dict(s=S5, r=R(1800, "v", "a"), d=Z(3.3, "0", "a")), "v(a)"),
    "Zener under its voltage": (dict(s=S5, r=R(1000, "v", "a"), d=Z(5.1, "0", "a")), "v(a) i(r)"),
    "NPN switch, LED": (dict(s=S5, rb=R(10000, "v", "b"), rc=R(220, "v", "x"), d=LED("red", "x", "c"), q=Q("b", "c", "0")), "v(b) v(c) i(rc)"),
    "NPN switch 100mA": (dict(s=S5, rb=R(1000, "v", "b"), rc=R(47, "v", "c"), q=Q("b", "c", "0")), "v(b) v(c)"),
    "NPN common emitter bias": (dict(s=S12, r1=R(47000, "v", "b"), r2=R(10000, "b", "0"), rc=R(4700, "v", "c"), re=R(1000, "e", "0"), q=Q("b", "c", "e")), "v(b) v(c) v(e)"),
    "NPN emitter follower": (dict(s=S12, r1=R(10000, "v", "b"), r2=R(10000, "b", "0"), re=R(1000, "e", "0"), q=Q("b", "v", "e")), "v(b) v(e)"),
    "NPN base from 1M": (dict(s=S5, rb=R(1e6, "v", "b"), rc=R(1000, "v", "c"), q=Q("b", "c", "0")), "v(b) v(c)"),
    "NPN current source": (dict(s=S12, r1=R(4700, "v", "b"), d1=D("b", "m", "diode-signal"), d2=D("m", "0", "diode-signal"), re=R(68, "e", "0"), rl=R(330, "v", "c"), q=Q("b", "c", "e")), "v(e) i(rl)"),
    "NPN current mirror": (dict(s=S12, r1=R(10000, "v", "b"), q1=Q("b", "b", "0"), q2=Q("b", "c", "0"), rl=R(4700, "v", "c")), "v(b) i(r1) i(rl)"),
    "PNP switch": (dict(s=S5, rb=R(4700, "b", "0"), rc=R(100, "c", "0"), q=Q("b", "c", "v", "pnp")), "v(b) v(c)"),
    "two NPN as Darlington": (dict(s=S12, rb=R(1e6, "v", "b"), q1=Q("b", "c", "m"), q2=Q("m", "c", "0"), rc=R(1000, "v", "c")), "v(b) v(c)"),
    "TIP120 0.5A": (dict(s=S12, rb=R(2200, "v", "b"), rc=R(22, "v", "c"), q=Q("b", "c", "0", "tip120")), "v(b) v(c)"),
    "NMOS IRLZ44N on 5V gate, 2A": (dict(s=S12, g=("dc-supply", {"voltage": 5}, "V+:g GND:0"), r=R(6, "v", "d"), q=M("g", "d", "0")), "v(d)"),
    "NMOS IRLZ44N at 2.3V gate": (dict(s=S12, g=("dc-supply", {"voltage": 2.3}, "V+:g GND:0"), r=R(6, "v", "d"), q=M("g", "d", "0")), "v(d)"),
    "2N7000 on 5V gate": (dict(s=S5, r=R(100, "v", "d"), q=M("v", "d", "0", "nmos-small")), "v(d)"),
    "2N7000 on 3V gate": (dict(s=S5, g=("dc-supply", {"voltage": 3}, "V+:g GND:0"), r=R(100, "v", "d"), q=M("g", "d", "0", "nmos-small")), "v(d)"),
    "IRF9540N high side 12V 1A": (dict(s=S12, r=R(12, "d", "0"), q=M("0", "d", "v", "pmos")), "v(d)"),
    "BS250 high side": (dict(s=S5, r=R(100, "d", "0"), q=M("0", "d", "v", "pmos-small")), "v(d)"),
    "op-amp follower with load": (dict(s=S12, a=R(10000, "v", "p"), b=R(10000, "p", "0"), u=OP("p", "o", "o"), l=R(1000, "o", "0")), "v(o)"),
    "op-amp amplifier x3": (dict(s=S12, a=R(10000, "v", "p"), b=R(2000, "p", "0"), u=OP("p", "n", "o"), f=R(20000, "o", "n"), g=R(10000, "n", "0")), "v(o) v(n)"),
    "op-amp driving 100R to its limit": (dict(s=S12, a=R(10000, "v", "p"), b=R(10000, "p", "0"), u=OP("p", "o", "o"), l=R(100, "o", "0")), "v(o)"),
    "two op-amps, difference": (dict(s=S12, a=R(10000, "v", "p"), b=R(10000, "p", "0"), u=OP("p", "x", "x"), f=R(10000, "x", "n"), g=R(10000, "n", "o"), c=R(30000, "v", "q"), d=R(10000, "q", "0"), w=OP("q", "n", "o")), "v(x) v(o)"),
    "L7805 with 100R": (dict(s=S12, u=("lm7805", None, "VCC:v GND:0 V+:o"), r=R(100, "o", "0")), "v(o)"),
    "LM317 to 5V": (dict(s=S12, u=("lm317", None, "IN:v OUT:o ADJ:j"), a=R(240, "o", "j"), b=R(720, "j", "0"), l=R(100, "o", "0")), "v(o)"),
    "battery 9V with 47R": (dict(s=("battery-9v", None, "V+:v GND:0"), r=R(47, "v", "0")), "v(v)"),
    "generator 5V DC into 50R": (dict(s=FG("square", 1, 0, 5), r=R(50, "v", "0")), "v(v)"),
}

WAVES = {
    "RC charge 10k 100uF": (dict(s=S5, r=R(10000, "v", "c"), c=EL(100, "c", "0")), 3, [("at", "c", .5, 0), ("at", "c", 1, 0), ("at", "c", 3, 0)]),
    "two RC in a row": (dict(s=S5, r=R(1000, "v", "a"), c=EL(10, "a", "0"), q=R(1000, "a", "b"), d=EL(10, "b", "0")), .1, [("at", "a", .01, 0), ("at", "b", .01, 0), ("at", "b", .03, 0)]),
    "RL charge 10mH 10R": (dict(s=S5, r=R(10, "v", "a"), l=L(10, "mH", "a", "0")), .01, [("at", "a", .0005, 0), ("at", "a", .001, 0)]),
    "LC ring 10mH 100uF": (dict(s=S5, r=R(1, "v", "a"), l=L(10, "mH", "a", "b", 10.0), c=EL(100, "b", "0")), .03, [("max", "b", 0, .03), ("at", "b", .003, 0), ("at", "b", .006, 0), ("at", "b", .012, 0)]),
    "LC ring 1mH 1uF (5 kHz)": (dict(s=S5, r=R(5, "v", "a"), l=L(1, "mH", "a", "b", 5.0), c=CE(1000, "b", "0")), .002, [("max", "b", 0, .002), ("at", "b", .0001, 0), ("at", "b", .0003, 0)]),
    "RC low-pass 1 kHz sine at its corner": (dict(s=FG("sine", 1000, 4, 0), r=R(1540, "v", "c"), c=CE(100, "c", "0")), .02, [("pp", "c", .015, .02), ("rms", "c", .015, .02)]),
    "RC high-pass 200 Hz sine": (dict(s=FG("sine", 200, 4, 0), c=CE(100, "v", "o"), r=R(10000, "o", "0")), .05, [("rms", "o", .03, .05)]),
    "RC low-pass 10 kHz square": (dict(s=FG("square", 10000, 5, 2.5), r=R(1000, "v", "c"), c=CE(100, "c", "0")), .005, [("mean", "c", .004, .005), ("pp", "c", .004, .005)]),
    "RC low-pass 100 kHz square": (dict(s=FG("square", 100000, 5, 2.5), r=R(1000, "v", "c"), c=CE(10, "c", "0")), .0005, [("mean", "c", .0004, .0005), ("pp", "c", .0004, .0005)]),
    "half-wave rectifier, no capacitor": (dict(s=AC(12), d=D("v", "o"), r=R(1000, "o", "0")), .1, [("rms", "o", .05, .1), ("mean", "o", .05, .1), ("max", "o", .05, .1)]),
    "half-wave 100uF 1k": (dict(s=AC(12), d=D("v", "o"), c=EL(100, "o", "0"), r=R(1000, "o", "0")), .3, [("mean", "o", .2, .3), ("pp", "o", .2, .3), ("max", "o", .2, .3)]),
    "bridge rectifier 470uF 100R": (dict(s=("ac-supply", {"voltage": 12, "frequency": 60, "current_limit": 10.0}, "V~:v GND:w"), d1=D("v", "o"), d2=D("w", "o"), d3=D("0", "v"), d4=D("0", "w"), c=EL(470, "o", "0"), r=R(100, "o", "0")), .3, [("mean", "o", .2, .3), ("pp", "o", .2, .3)]),
    "voltage doubler": (dict(s=AC(6), c1=EL(100, "a", "v"), d1=D("0", "a"), d2=D("a", "o"), c2=EL(100, "o", "0"), r=R(4700, "o", "0")), 1, [("mean", "o", .9, 1)]),
    "RL load on AC": (dict(s=AC(12), r=R(10, "v", "a"), l=L(20, "mH", "a", "0", 5.0)), .1, [("rms", "a", .05, .1)]),
    "clipper with two 1N4148": (dict(s=FG("sine", 100, 10, 0), r=R(1000, "v", "o"), a=D("o", "0", "diode-signal"), b=D("0", "o", "diode-signal")), .05, [("max", "o", .02, .05), ("rms", "o", .02, .05)]),
    "NPN amplifier, 10 mV at 1 kHz": (dict(s=S12, g=FG("sine", 1000, .1, 0, "i"), ga=R(4700, "i", "j"), gb=R(470, "j", "0"), ci=EL(10, "j", "b"), r1=R(47000, "v", "b"), r2=R(10000, "b", "0"), rc=R(4700, "v", "c"), re=R(1000, "e", "0"), ce=EL(100, "e", "0"), q=Q("b", "c", "e")), .3, [("pp", "c", .29, .3), ("mean", "c", .29, .3)]),
    "NPN astable multivibrator": (dict(s=S5, r1=R(1000, "v", "a"), r2=R(1000, "v", "b"), r3=R(47000, "v", "x"), r4=R(33000, "v", "y"), c1=EL(1, "a", "y"), c2=EL(1, "b", "x"), q1=Q("x", "a", "0"), q2=Q("y", "b", "0")), .5, [("hertz", "a", .2, .5), ("mean", "a", .2, .5)]),
    "flyback spike, 10mH, no diode": (dict(s=S12, g=FG("square", 100, 5, 2.5, "g"), l=L(10, "mH", "v", "d"), r=R(1000, "v", "d"), q=M("g", "d", "0", "nmos-small"), k=R(100, "v", "v2")), .02, [("max", "d", 0, .02)]),
    "flyback with diode": (dict(s=S12, g=FG("square", 100, 5, 2.5, "g"), l=L(10, "mH", "v", "e"), r=R(100, "e", "d"), f=D("d", "v", "diode-schottky"), q=M("g", "d", "0", "nmos-small")), .02, [("max", "d", 0, .02), ("mean", "d", .01, .02)]),
    "relay coil and transistor, diode": (dict(s=S5, g=FG("square", 10, 5, 2.5, "g"), rb=R(1000, "g", "b"), q=Q("b", "c", "0"), k=("relay-spdt", None, "COIL1:v COIL2:c"), f=D("c", "v")), .2, [("max", "c", 0, .2), ("at", "c", .052, 0)]),
    "motor starts": (dict(s=S5, r=R(1, "v", "m"), m=("dc-motor", None, "M+:m M-:0")), .3, [("min", "m", 0.0005, .3), ("at", "m", .03, 0), ("at", "m", .3, 0)]),
    "motor runs down, voltage it makes": (dict(s=S5, g=FG("square", 2, 10, 0, "g"), q=M("g", "m", "0", "nmos"), m=("dc-motor", None, "M+:v M-:m"), f=D("m", "v")), .5, [("at", "m", .26, 0), ("at", "m", .35, 0)]),
    "op-amp square-wave oscillator": (dict(s=S12, a=R(10000, "v", "p"), b=R(10000, "p", "0"), h=R(10000, "o", "p"), r=R(10000, "o", "n"), c=CE(100, "n", "0"), u=OP("p", "n", "o")), .05, [("hertz", "o", .02, .05), ("pp", "n", .02, .05)]),
    "op-amp integrator, 1 kHz square": (dict(s=S12, g=FG("square", 1000, 2, 5, "i"), a=R(14000, "v", "p"), b=R(10000, "p", "0"), r=R(10000, "i", "n"), c=CE(10, "n", "o"), rf=R(1e6, "n", "o"), u=OP("p", "n", "o")), .1, [("pp", "o", .09, .1)]),
    "op-amp low-pass, two poles 1 kHz": (dict(s=S12, g=FG("sine", 1000, 2, 5, "i"), r1=R(10000, "i", "a"), r2=R(10000, "a", "p"), c1=CE(22, "a", "o"), c2=CE(11, "p", "0"), u=OP("p", "o", "o")), .02, [("pp", "o", .015, .02), ("mean", "o", .015, .02)]),
    "555 astable": (dict(s=S5, a=R(1000, "v", "d"), b=R(47000, "d", "c"), c=CE(100, "c", "0"), k=CE(10, "k", "0"), u=T("c", "o", "c", "d")), .2, [("hertz", "o", .05, .2), ("mean", "o", .05, .2), ("pp", "c", .05, .2)]),
    "555 on a 9 V battery with an LED": (dict(s=("battery-9v", None, "V+:v GND:0"), a=R(1000, "v", "d"), b=R(47000, "d", "c"), c=CE(100, "c", "0"), k=CE(10, "k", "0"), u=T("c", "o", "c", "d"), r=R(100, "o", "x"), l=LED("red", "x", "0")), .3, [("hertz", "o", .15, .3), ("max", "x", .15, .3), ("min", "v", .15, .3)]),
    "555 through 10uF into 100R": (dict(s=S5, a=R(1000, "v", "d"), b=R(10000, "d", "c"), c=CE(100, "c", "0"), k=CE(10, "k", "0"), u=T("c", "o", "c", "d"), q=EL(10, "o", "p"), z=R(100, "p", "0")), .1, [("hertz", "o", .02, .1), ("max", "p", .06, .1), ("min", "p", .06, .1)]),
    "556, one half moves the other's CTRL": (dict(s=S5, a=R(10000, "v", "d"), b=R(68000, "d", "c"), c=EL(.1, "c", "0"), k=CE(10, "k", "0"), u=T2(("c", "o", "c", "d", "k"), ("w", "q", "w", "y", "m")), g=R(10000, "o", "m"), e=EL(1, "m", "0"), h=R(10000, "v", "y"), j=R(100000, "y", "w"), f=CE(10, "w", "0")), .2, [("hertz", "o", .04, .2), ("pp", "m", .1, .2), ("hertz", "q", .1, .2)]),
    "556 servo tester, knob at 0": (SERVO(0), .3, [("hertz", "q", .05, .3), ("width", "q", .05, .3)]),
    "556 servo tester, knob at 100": (SERVO(100), .3, [("hertz", "q", .05, .3), ("width", "q", .05, .3)]),
    "555 one-shot started through 10nF": (dict(s=S5, g=FG("square", 100, 5, 2.5, "g"), t=CE(10, "g", "t"), p=R(10000, "v", "t"), d=D("t", "v", "diode-signal"), a=R(33000, "v", "w"), c=CE(100, "w", "0"), k=CE(10, "k", "0"), u=T("t", "o", "w", "w")), .1, [("hertz", "o", .02, .1), ("mean", "o", .02, .1)]),
    "LM393 oscillator": (dict(s=S5, a=R(10000, "v", "p"), b=R(10000, "p", "0"), h=R(10000, "o", "p"), l=R(1000, "v", "o"), r=R(10000, "o", "n"), c=CE(100, "n", "0"), u=CMP("p", "n", "o")), .05, [("hertz", "o", .01, .05), ("pp", "n", .01, .05)]),
    "LM393 cuts a triangle": (dict(s=S5, g=FG("triangle", 400, 3, 2.5, "t"), a=R(10000, "v", "p"), b=R(12000, "p", "0"), l=R(1000, "v", "o"), u=CMP("p", "t", "o")), .05, [("hertz", "o", .01, .05), ("mean", "o", .01, .05)]),
    "74HC14 oscillator": (dict(s=S5, u=("ic-74hc14", None, "VCC:v GND:0 1:c 2:o"), r=R(10000, "o", "c"), c=CE(100, "c", "0")), .03, [("hertz", "o", .005, .03), ("mean", "o", .005, .03), ("pp", "c", .005, .03)]),
}


SWITCHING = {"ic-ne555", "ic-ne556", "ic-lm393", "ic-74hc14"}  # chips that act at a threshold, so both sides look at them more often


def netlist(parts, control):
    lines = ["* circuit", ".options reltol=1e-4 abstol=1e-13 vntol=1e-8 gmin=1e-13", MODELS] + [spice(pid, *part) for pid, part in parts.items()]
    return "\n".join([*lines, ".control", control, ".endc", ".end", ""])


def run(text):
    """What ngspice prints, and the rows that it writes."""
    with TemporaryDirectory() as folder:
        file = Path(folder, "c.cir")
        file.write_text(text)
        done = subprocess.run(["ngspice", "-b", str(file)], capture_output=True, text=True, cwd=folder, timeout=120)
        out = Path(folder, "w.txt")
        return done.stdout + done.stderr, [list(map(float, line.split())) for line in out.read_text().splitlines()] if out.exists() else []


def reading(rows, how, start, end):
    """One number about the volts from ``start`` to ``end``. Rows are (time, volts)."""
    if how == "at":
        k = bisect(rows, (start, 1e99))
        (a, x), (b, y) = rows[k - 1], rows[min(k, len(rows) - 1)]
        return x if b == a else x + (y - x) * (start - a) / (b - a)
    rows = [row for row in rows if start <= row[0] <= end]
    if how == "max":
        return max(v for _, v in rows)
    if how == "min":
        return min(v for _, v in rows)
    if how == "pp":
        return max(v for _, v in rows) - min(v for _, v in rows)
    span = rows[-1][0] - rows[0][0]
    if how == "mean":
        return sum((b - a) * (x + y) / 2 for (a, x), (b, y) in zip(rows, rows[1:])) / span
    if how == "rms":
        return (sum((b - a) * (x * x + x * y + y * y) / 3 for (a, x), (b, y) in zip(rows, rows[1:])) / span) ** .5
    middle = (max(v for _, v in rows) + min(v for _, v in rows)) / 2
    rises = [a for (a, x), (b, y) in zip(rows, rows[1:]) if x <= middle < y]
    if how == "width":  # of its pulses, in milliseconds on average
        falls = [a for (a, x), (b, y) in zip(rows, rows[1:]) if x > middle >= y and a > rises[0]]
        return 1000 * sum(fall - rise for rise, fall in zip(rises, falls)) / min(len(rises), len(falls))
    return (len(rises) - 1) / (rises[-1] - rises[0]) if len(rises) > 1 else 0  # hertz


def branch(parts, pid):
    """The current into the first pin of a part, as an ngspice expression."""
    kind = parts[pid][0]
    if kind == "resistor":
        n = dict(p.split(":") for p in parts[pid][2].split())
        a, b = (f"v({x})" if x != "0" else "0" for x in (n["1"], n["2"]))
        return f"({a}-{b})/{parts[pid][1]['ohms']}"
    return f"@d{pid}[id]"


def solve_steady(item):
    name, (parts, look) = item
    wanted = look.split()
    save = "save all " + " ".join(f"@d{x[2:-1]}[id]" for x in wanted if x[0] == "i" and parts[x[2:-1]][0] != "resistor")
    looks = "\n".join(f"let q{k} = {x if x[0] == 'v' else branch(parts, x[2:-1])}\nlet z{k} = q{k}[length(q{k})-1]\nprint z{k}" for k, x in enumerate(wanted))
    # A supply that comes on, and two seconds after it: an op-amp or a latch has no other way to where it ends up.
    log, _ = run(netlist(parts, f"{save}\ntran 20m 2 1.9 uic\n{looks}"))
    found = [float(m) for m in re.findall(r"^z\d+ = (\S+)", log, re.M)]
    if len(found) != len(wanted):
        sys.exit(f"{name}: {log[-1500:]}")
    return name, dict(zip(wanted, found))


def solve_wave(item):
    name, (parts, seconds, looks) = item
    nodes = list(dict.fromkeys(look[1] for look in looks))
    fast = min([seconds / 4000, *(1 / p[1]["frequency"] / 200 for p in parts.values() if p[0] == "function-generator")])
    if any(kind in SWITCHING for kind, *_ in parts.values()):
        fast = min(fast, 1e-6)
    log, rows = run(netlist(parts, f"tran {fast} {seconds} 0 {fast} uic\nset wr_singlescale\nwrdata w.txt " + " ".join(f"v({n})" for n in nodes)))
    if not rows or rows[-1][0] < seconds * .999:
        sys.exit(f"{name}: {log[-1500:]}")
    return name, [reading([(row[0], row[1 + nodes.index(node)]) for row in rows], how, a, b) for how, node, a, b in looks]


if __name__ == "__main__":
    with ThreadPoolExecutor() as pool:
        found = {"steady": dict(pool.map(solve_steady, STEADY.items())), "waves": dict(pool.map(solve_wave, WAVES.items()))}
    rows = [f'"{kind}": {{\n' + ",\n".join(f"{json.dumps(name)}: {json.dumps(value)}" for name, value in answers.items()) + "\n}"
            for kind, answers in found.items()]
    ANSWERS.write_text("{" + ",\n".join(rows) + "}\n", "utf-8")
    print(f"{len(found['steady'])} steady circuits and {len(found['waves'])} waves solved")
