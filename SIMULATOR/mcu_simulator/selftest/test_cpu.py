"""Headless engine selftests: CPU core, timers, USART, ADC, pins.

Run:  <runtime-python> selftest/test_cpu.py
No Qt, no hardware, no toolchain (test firmware is assembled locally).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sim.avr.machine import ATmega328P, BOARD_PINS
from sim.avr import peripherals as p
from sim.pinhub import MCU
from sim.tools import AvrAssembler, AsmError

FREQ = 16_000_000
PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok    {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def run_asm(source: str, cycles: int, reset: bool = True) -> ATmega328P:
    asm = AvrAssembler()
    image = asm.assemble_to_bytes(source, 32768)
    machine = ATmega328P(image)
    machine.cpu.run(cycles)
    return machine


def run_words(words: list[int], cycles: int) -> ATmega328P:
    image = bytearray(32768)
    for i, w in enumerate(words):
        image[2 * i] = w & 0xFF
        image[2 * i + 1] = (w >> 8) & 0xFF
    machine = ATmega328P(image)
    machine.cpu.run(cycles)
    return machine


# ── arithmetic + flags ────────────────────────────────────────────────────────

def test_arithmetic():
    print("arithmetic")
    m = run_asm("""
        ldi r16, 100
        ldi r17, 155
        add r16, r17      ; 255
        sts 0x200, r16
        ldi r18, 1
        add r16, r18      ; 0, C=1 Z=1
        sts 0x201, r16
        ldi r19, 200
        subi r19, 100     ; 100
        sts 0x202, r19
        ldi r20, 0x80
        lsl r20           ; 0x00, C=1
        sts 0x203, r20
        ldi r21, 0x0F
        swap r21          ; 0xF0
        sts 0x204, r21
        ldi r22, 0
        inc r22
        dec r22
        sts 0x205, r22
    """, 200)
    d = m.cpu.data
    check("add 100+155=255", d[0x200] == 255, f"got {d[0x200]}")
    check("carry wraps to 0", d[0x201] == 0)
    check("subi 200-100=100", d[0x202] == 100)
    check("lsl shifts into C", d[0x203] == 0)
    check("swap nibbles", d[0x204] == 0xF0)
    check("inc/dec", d[0x205] == 0)


def test_flags():
    print("sreg flags")
    m = run_asm("""
        ldi r16, 0x7F
        ldi r17, 0x01
        add r16, r17      ; 0x80: N=1 V=1 H=1, S=N^V=0, C=0, Z=0
        in r18, 0x3F      ; SREG
        sts 0x210, r18
    """, 100)
    sreg = m.cpu.data[0x210]
    check("N+V set on 0x7F+1", sreg & 0x0C == 0x0C, f"sreg={sreg:#04x}")
    check("half-carry set on 0x7F+1", sreg & 0x20 == 0x20, f"sreg={sreg:#04x}")
    check("sign = N^V cleared", sreg & 0x10 == 0, f"sreg={sreg:#04x}")


def test_calls():
    print("calls and stack")
    m = run_asm("""
        ldi r16, 5
        call double
        sts 0x300, r16
        rjmp done
    double:
        lsl r16
        ret
    done:
        rjmp done
    """, 300)
    check("call/lsl/ret", m.cpu.data[0x300] == 10, f"got {m.cpu.data[0x300]}")
    sp = m.cpu.data[93] | (m.cpu.data[94] << 8)
    check("stack restored", sp == 0x8FF, f"sp={sp:#05x}")


def test_indexed_sram():
    print("indexed SRAM with distinct Y and Z bases")
    machine = run_asm("""
        ldi r28, 0
        ldi r29, 2
        ldi r30, 0
        ldi r31, 3
        ldi r16, 0xA5
        .word 0x8b00       ; std Z+16, r16
        ldi r17, 0x5A
        .word 0xaf1f       ; std Y+63, r17
        .word 0x8920       ; ldd r18, Z+16
        .word 0xad3f       ; ldd r19, Y+63
    done:
        rjmp done
    """, 100)
    data = machine.cpu.data
    check("Z+16 uses Z for both store and load", data[0x310] == data[18] == 0xA5 and data[0x200] == 0)
    check("Y+63 uses the full displacement", data[0x23F] == data[19] == 0x5A)


def test_rjmp_loop_cycle_count():
    print("cycle accuracy")
    # 2-cycle rjmp loop: N cycles executed exactly
    m = run_asm("loop: rjmp loop", 1000)
    check("rjmp loops burn 2 cycles each", m.cpu.cycles == 1000, f"cycles={m.cpu.cycles}")


# ── GPIO ─────────────────────────────────────────────────────────────────────

def test_gpio_output():
    print("gpio output")
    m = run_asm("""
        sbi 0x24, 5        ; DDRB |= (1<<5)  (D13)
        sbi 0x25, 5        ; PORTB |= (1<<5)
    """, 100)
    check("D13 driven high", m.pin_info(13)["level"] == 1, str(m.pin_info(13)))
    m2 = run_asm("""
        sbi 0x24, 5
        sbi 0x25, 5
        cbi 0x25, 5
    """, 100)
    check("D13 driven low", m2.pin_info(13)["level"] == 0)


def test_gpio_input_pullup():
    print("gpio input + pullup (through the pin hub)")
    from sim.engine import SimulatorEngine
    from sim.parts import create_part

    src = """
        cbi 0x04, 2        ; DDRD2 = input (D2)
        sbi 0x0B, 2        ; PORTD2 = pullup
        nop
        nop
        lds r16, 0x29      ; PIND
        sts 0x300, r16
    spin:
        rjmp spin
    """
    asm = AvrAssembler()
    image = asm.assemble_to_bytes(src, 32768)
    eng = SimulatorEngine()
    eng._build_machine(eng.unos[MCU], image)
    button = create_part("button", "btn1")
    eng.add_part(button)
    eng.set_wires([(("btn1", "P"), ("mcu", 2))])
    eng.run_slice(500)
    # floating net + MCU pullup → reads high
    check("pullup reads high", eng.machine.cpu.data[0x300] & 0x04,
          f"PIND={eng.machine.cpu.data[0x300]:#04x}")
    # press the button: line pulled low
    eng.press("btn1", True)
    eng.run_slice(200)
    eng.machine.cpu.data[0x300] = 0
    # rerun the read portion: easiest is a second engine with the button held
    eng2 = SimulatorEngine()
    eng2._build_machine(eng2.unos[MCU], image)
    button2 = create_part("button", "btn1", {"pressed": True})
    eng2.add_part(button2)
    eng2.set_wires([(("btn1", "P"), ("mcu", 2))])
    eng2.run_slice(500)
    check("button press reads low", (eng2.machine.cpu.data[0x300] & 0x04) == 0,
          f"PIND={eng2.machine.cpu.data[0x300]:#04x}")


def test_external_interrupt():
    print("external interrupt INT0")
    src = """
        jmp main            ; word 0: RESET slot
        jmp main            ; word 2: INT0 slot (patched below)
    main:
        ldi r17, 0x02
        sts 0x69, r17       ; EICRA (mem 0x69) first: INT0 = falling edge
        ldi r16, 0x01
        out 0x1D, r16       ; then EIMSK (io 0x1D): INT0 enable
        ldi r20, 0
        sts 0x300, r20
        sei
    loop:
        rjmp loop
    handler:
        lds r21, 0x300
        inc r21
        sts 0x300, r21
        reti
    """
    asm = AvrAssembler()
    words = asm.assemble(src)
    image = bytearray(32768)
    for i, w in enumerate(words):
        image[2 * i] = w & 0xFF
        image[2 * i + 1] = (w >> 8) & 0xFF
    handler_word = asm.labels["handler"]
    jmp_lo = 0x940C | ((handler_word & 0x1F0000) >> 13) | ((handler_word & 0x10000) >> 16)
    image[4] = jmp_lo & 0xFF
    image[5] = (jmp_lo >> 8) & 0xFF
    image[6] = handler_word & 0xFF
    image[7] = (handler_word >> 8) & 0xFF
    m = ATmega328P(image)
    m.run_cycles(1000)
    m.set_external_input(2, True)    # line idle high
    m.run_cycles(1000)
    m.set_external_input(2, False)   # falling edge on D2
    m.run_cycles(1000)
    check("INT0 falling edge increments counter", m.cpu.data[0x300] == 1,
          f"count={m.cpu.data[0x300]}")


# ── timers ───────────────────────────────────────────────────────────────────

def test_timer0_overflow():
    print("timer0 overflow interrupt (millis)")
    src = "\n".join(["        jmp main"] * 16) + """
        jmp t0ovf          ; word 32: TIMER0_OVF slot (16 jmp slots = words 0-31)
    main:
        ldi r24, 0x01
        sts 0x6E, r24      ; TIMSK0 = TOIE0
        ldi r25, 0x04
        out 0x25, r25      ; TCCR0B (io 0x25): CS=100 → prescale 256
        ldi r20, 0
        sts 0x300, r20
        sei
    loop:
        rjmp loop
    t0ovf:
        lds r21, 0x300
        inc r21
        sts 0x300, r21
        reti
    """
    asm = AvrAssembler()
    words = asm.assemble(src)
    image = bytearray(32768)
    for i, w in enumerate(words):
        image[2 * i] = w & 0xFF
        image[2 * i + 1] = (w >> 8) & 0xFF
    m = ATmega328P(image)
    # 16e6 / 256 = 62500 ticks/s → OVF every 256 ticks = 4.096 ms = 65536 cycles
    cycles = 65536 * 5
    m.run_cycles(cycles)
    count = m.cpu.data[0x300]
    check("timer0 ovf ~5 in 5 periods", 3 <= count <= 6, f"count={count}")


def test_timer0_pwm_duty():
    print("timer0 fast PWM (analogWrite)")
    src = """
        sbi 0x0A, 6        ; DDRD bit 6 → D6 output (as pinMode does)
        ldi r24, 0x83
        out 0x24, r24      ; TCCR0A (io 0x24): COM0A1 | WGM01 | WGM00 → fast PWM
        ldi r25, 0x01
        out 0x25, r25      ; TCCR0B (io 0x25): prescale 1
        ldi r26, 77
        out 0x27, r26      ; OCR0A (io 0x27) = 77 → duty ≈ 78/256
    loop:
        rjmp loop
    """
    m = run_asm(src, 5000)
    info = m.pin_info(6)  # D6 = OC0A
    duty = info.get("duty")
    check("OC0A duty ≈ 78/256", duty is not None and abs(duty - 78 / 256) < 0.02,
          f"duty={duty}")


def test_timer0_reads():
    """The core answers most timer 0 reads itself. A sketch must see the same numbers as without that shortcut."""
    print("timer0 reads (delay and micros)")
    src = "\n".join(["jmp main"] * 16) + """
        jmp t0ovf
    main:
        ldi r24, 0x03
        out 0x24, r24      ; TCCR0A: fast PWM, as the Arduino core sets it
        ldi r25, 0x03
        out 0x25, r25      ; TCCR0B: prescale 64
        ldi r24, 0x01
        sts 0x6E, r24      ; TIMSK0 = TOIE0
        sei
    loop:
        in r16, 0x26       ; TCNT0
        in r17, 0x15       ; TIFR0
        add r20, r16
        add r20, r17
        eor r21, r20
        inc r18
        brne loop
        inc r19
        out 0x27, r19      ; OCR0A
        cpi r19, 40
        brne loop
        out 0x26, r19      ; a sketch may set the counter
        ldi r19, 0
        eor r25, r24       ; and change the prescaler
        out 0x25, r25
        rjmp loop
    t0ovf:
        inc r22
        in r23, 0x26
        add r21, r23
        reti
    """
    machines, reads = [], []
    for shared in (True, False):
        machine = ATmega328P(AvrAssembler().assemble_to_bytes(src, 32768))
        timer = next(timer for timer in machine.timers if timer.number == 0)
        if not shared:
            timer._share = lambda: None
        asked, read = [], timer._read_tcnt_low
        machine.cpu.read_hooks[p.TCNT0] = lambda addr, asked=asked, read=read: asked.append(1) or read(addr)
        for step in (1, 700, 40_000, 3_000_000):
            machine.run_cycles(step)
        machines.append((machine.cpu.cycles, bytes(machine.cpu.data)))
        reads.append(len(asked))
    check("the shortcut changes nothing that a sketch can see", machines[0] == machines[1] and machines[0][1][22] > 5,
          f"overflows={machines[0][1][22]}")
    check("the shortcut is used", reads[0] * 20 < reads[1], f"reads={reads}")


def test_timer1_normal_compare():
    print("timer1 normal compare interrupt (Servo)")
    src = "\n".join(["jmp main"] * (p.VEC["TIMER1_COMPA"] // 2)) + """
        jmp compare
    main:
        sei
    loop:
        rjmp loop
    compare:
        lds r21, 0x300
        inc r21
        sts 0x300, r21
        reti
    """
    cpu = run_asm(src, 16).cpu
    cpu.write_data(p.TCNT1H, 0xFF)
    cpu.write_data(p.TCNT1L, 0xF8)
    cpu.write_data(p.TCCR1B, 0x02)
    cpu.write_data(p.TIMSK1, 0x02)
    cpu.run(256)
    check("OCR1A=0 fires when Timer1 wraps during a CPU batch", cpu.data[0x300] == 1)
    cpu.write_data(p.OCR1AL, 80)
    cpu.run(1024)
    check("updating OCR1A reschedules the compare event", cpu.data[0x300] == 2)


def test_timer2_tone_toggle():
    print("timer2 CTC toggle (tone)")
    src = """
        sbi 0x04, 3        ; DDRB bit 3 → D11 output
        ldi r24, 0x42
        sts 0xB0, r24      ; TCCR2A (mem 0xB0): COM2A0 toggle | WGM21 → CTC
        ldi r25, 0x02
        sts 0xB1, r25      ; TCCR2B: prescale 8
        ldi r26, 100
        sts 0xB3, r26      ; OCR2A=100 → freq = 16e6/(2*8*101) ≈ 9901 Hz
    loop:
        rjmp loop
    """
    m = run_asm(src, 5000)
    info = m.pin_info(11)  # D11 = OC2A
    freq = info.get("freq")
    check("OC2A toggle freq ≈ 9901 Hz", freq is not None and abs(freq - 9900.99) < 5,
          f"freq={freq}")


# ── USART ────────────────────────────────────────────────────────────────────

def test_sleep_and_watchdog():
    print("sleep modes and the watchdog")
    nap = """
    .org 0
    rjmp start
    .org 0x0C            ; WDT: vector 6
    ldi r24, 0x40
    sts 0x60, r24        ; WDTCSR: interrupt mode again, 16 ms
    inc r17
    reti
    .org 0x40
start:
    ldi r24, 0x18
    sts 0x60, r24
    ldi r24, 0x40
    sts 0x60, r24
    ldi r24, 1
    out 0x25, r24        ; timer 0 runs without a prescaler
    ldi r24, MODE
    out 0x33, r24        ; SMCR
    sei
loop:
    sleep
    inc r16
    rjmp loop
"""
    down = run_asm(nap.replace("MODE", "0x05"), 1_000_000)
    check("power-down stops the program until the watchdog's interrupt", down.cpu.data[16] == down.cpu.data[17] == 3,
          (down.cpu.data[16], down.cpu.data[17]))
    count = lambda: down.cpu.read_hooks[p.TCNT0](p.TCNT0)
    before = count()
    down.cpu.run(20_000)
    after = count()
    check("the timers stand still in power-down", before == after, (before, after))
    idle = run_asm(nap.replace("MODE", "0x01"), 1_000_000)
    check("idle wakes at the same interrupts", idle.cpu.data[16] == 3, idle.cpu.data[16])
    awake = run_asm(nap.replace("MODE", "0x04"), 100_000)
    check("sleep does nothing without its enable bit", awake.cpu.data[16] > 100, awake.cpu.data[16])


def test_usart_tx():
    print("usart transmit")
    sent = []
    src = """
        ldi r24, 0x68      ; UBRR0L = 103 → 9600 baud
        out 0x0C, r24      ; UBRR0L io addr = 0xC4-0x20 = 0xA4? careful: IN/OUT use io space
        ; UBRR0L mem 0xC4 → io 0xA4 — beyond 0x3F! Use sts.
        ldi r24, 0x00
        ldi r25, 0x68
        sts 0xC4, r25      ; UBRR0L = 103
        ldi r24, 0x18
        sts 0xC1, r24      ; UCSR0B: TXEN|RXEN
        ldi r24, 0x06
        sts 0xC2, r24      ; UCSR0C: 8N1
        ; wait UDRE then send 'A'
    wait:
        lds r24, 0xC0
        sbrs r24, 5        ; UDRE
        rjmp wait
        ldi r24, 65
        sts 0xC6, r24      ; UDR0
    spin:
        rjmp spin
    """
    asm = AvrAssembler()
    words = asm.assemble(src)
    image = bytearray(32768)
    for i, w in enumerate(words):
        image[2 * i] = w & 0xFF
        image[2 * i + 1] = (w >> 8) & 0xFF
    m = ATmega328P(image)
    m.usart.on_byte_tx = lambda b: sent.append(b)
    m.run_cycles(200000)  # 9600 baud char = ~104us*16 = 1667 cycles; plenty
    check("byte 'A' transmitted", sent and sent[0] == 65, f"sent={sent}")


def test_usart_rx_interrupt():
    print("usart receive")
    got = []
    src = """
        jmp main
        .org 0
    """
    # Build with a real vector table: USART_RX vector at word 36
    words = []
    # helper: build program manually with jmp slots
    asm = AvrAssembler()
    main_src = """
    main:
        ldi r24, 0x68
        sts 0xC4, r24
        ldi r24, 0x90
        sts 0xC1, r24      ; RXEN | RXCIE
        sei
    loop:
        rjmp loop
    rx_isr:
        lds r24, 0xC6      ; UDR0
        sts 0x300, r24
        inc r20
        sts 0x301, r20
        reti
    """
    words = asm.assemble("jmp main\n" * 37 + main_src)
    rx_word = asm.labels["rx_isr"]
    main_word = asm.labels["main"]
    # vector slots: word n for vector n → jmp rx_word at word 36
    image = bytearray(32768)
    for i, w in enumerate(words):
        image[2 * i] = w & 0xFF
        image[2 * i + 1] = (w >> 8) & 0xFF
    def put_jmp(word_index, target):
        lo = 0x940C | ((target & 0x1F0000) >> 13) | ((target & 0x10000) >> 16)
        image[2 * word_index] = lo & 0xFF
        image[2 * word_index + 1] = (lo >> 8) & 0xFF
        image[2 * word_index + 2] = target & 0xFF
        image[2 * word_index + 3] = (target >> 8) & 0xFF
    put_jmp(0, main_word)
    put_jmp(36, rx_word)
    m = ATmega328P(image)
    m.run_cycles(100)
    m.usart.feed(0x55)
    m.run_cycles(50000)
    check("rx byte delivered to RAM", m.cpu.data[0x300] == 0x55, f"got {m.cpu.data[0x300]:#04x}")
    check("rx isr ran once", m.cpu.data[0x301] == 1, f"count={m.cpu.data[0x301]}")


# ── ADC ──────────────────────────────────────────────────────────────────────

def test_adc():
    print("adc conversion")
    src = """
        ldi r24, 0xC7
        sts 0x7A, r24      ; ADCSRA: ADEN|ADSC|prescale128
        ldi r24, 0x00
        sts 0x7C, r24      ; ADMUX = ADC0
    wait:
        lds r24, 0x7A
        sbrc r24, 6
        rjmp wait
        lds r25, 0x78      ; ADCL
        lds r26, 0x79      ; ADCH
        sts 0x300, r25
        sts 0x301, r26
    spin:
        rjmp spin
    """
    asm = AvrAssembler()
    image = asm.assemble_to_bytes(src, 32768)
    m = ATmega328P(image)
    m.adc.read_analog = lambda ch: 2.5 if ch == 0 else 0.0
    m.cpu.run(20000)
    value = m.cpu.data[0x300] | (m.cpu.data[0x301] << 8)
    expected = int(round(2.5 / 5.0 * 1023))
    check("ADC 2.5V ≈ 512", abs(value - expected) < 4, f"value={value} expected≈{expected}")


# ── firmware loaders ─────────────────────────────────────────────────────────

def test_firmware_loaders():
    print("firmware loaders")
    from sim.firmware import load_ihex, load_elf
    # tiny ihex: two bytes 0x0C 0x94 at 0x0000 (checksum 0x5E)
    ihex = ":020000000C945E\n:00000001FF\n"
    img = load_ihex(ihex, 32768)
    check("ihex loads word", img[0] == 0x0C and img[1] == 0x94, f"{img[0]:#04x} {img[1]:#04x}")
    check("ihex keeps checksum bytes out of flash", len(img) == 32768 and img[2] == 0xFF)  # as in an erased chip
    # tiny elf: header + 1 PT_LOAD with 4 bytes
    import struct
    ehsize, phentsize, phnum = 52, 32, 1
    data_len = 4
    phoff = ehsize
    data = b"\x0c\x94\x0a\x00"
    blob = bytearray(ehsize + phentsize + data_len)
    # e_ident(16) + e_type, e_machine, version, entry, phoff, shoff, flags,
    # ehsize, phentsize, phnum
    struct.pack_into("<4s5B7xHHIIIIIHHH", blob, 0,
                     b"\x7fELF", 1, 1, 1, 0, 0,
                     2, 83, 1, 0, phoff, 0, 0, ehsize, phentsize, phnum)
    struct.pack_into("<IIIIII", blob, phoff, 1, ehsize + phentsize, 0, 0, data_len, data_len)
    blob[ehsize + phentsize:ehsize + phentsize + data_len] = data
    img2 = load_elf(bytes(blob), 32768)
    check("elf loads segment", img2[0:4] == data, f"{img2[0:4].hex()}")


def test_interrupt_waits():
    """After interrupts are allowed, one more instruction runs before the first of them. avr-gcc moves the stack pointer on it:
    without that, an interrupt now and then lands between its two halves and writes over the sketch's variables."""
    print("one instruction between allowing interrupts and the first one")
    for name, allow in ("SEI", "sei"), ("OUT to SREG", "out 0x3F, r18"):
        src = "\n".join(["        jmp main"] * 14) + f"""
        jmp compare        ; word 28: TIMER0_COMPA
    main:
        ldi r24, 0x02
        sts 0x6E, r24      ; OCIE0A
        ldi r24, 0x01
        out 0x25, r24      ; TCCR0B: no prescale, so an interrupt every 256 cycles
        ldi r18, 0x80
        ldi r17, 0
    loop:
        cli
        ldi r16, 1         ; the ISR must never see this
        nop
        {allow}
        ldi r16, 0
        nop
        rjmp loop
    compare:
        or r17, r16
        inc r19
        adiw r26, 1
        reti
        """
        machine = run_asm(src, 0)
        machine.run_cycles(400_000)
        cpu = machine.cpu
        count = cpu.data[26] | cpu.data[27] << 8
        check(f"none comes right after {name}", count > 1000 and cpu.data[17] == 0, f"count={count} r17={cpu.data[17]}")


def main() -> int:
    tests = [
        test_arithmetic, test_flags, test_calls, test_indexed_sram, test_rjmp_loop_cycle_count,
        test_gpio_output, test_gpio_input_pullup, test_external_interrupt,
        test_timer0_overflow, test_timer0_pwm_duty, test_timer0_reads, test_timer1_normal_compare, test_timer2_tone_toggle,
        test_interrupt_waits, test_sleep_and_watchdog, test_usart_tx, test_usart_rx_interrupt, test_adc, test_firmware_loaders,
    ]
    for t in tests:
        try:
            t()
        except Exception as exc:
            global FAIL
            FAIL += 1
            import traceback
            traceback.print_exc()
            print(f"  FAIL  {t.__name__} raised {exc}")
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
