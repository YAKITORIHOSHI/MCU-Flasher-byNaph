# Skill: Arduino C sketches

- When the sketch's main file is a `.c` (Arduino C), everything remains 100% C, with no C++ dependencies,
  because it builds the way PlatformIO builds a bare AVR C project. Keep to C: no classes, templates,
  references, `new`, `Arduino.h`, `String`, `Serial`, `delay()` or other Arduino C++ library calls.
- Use avr-libc: `<avr/io.h>` for registers, `<util/delay.h>` for `_delay_ms()`, `<avr/interrupt.h>` for
  `ISR()`. Drive pins through their registers (`DDRB |= (1 << PB5);`, `PORTB ^= (1 << PB5);`).
- The main file keeps `int main(void)` with its `while (1)` loop. New source files are `.c` in `src/c` and
  headers are `.h` in `src/h`.
- When the main file is a `.ino` (Arduino C++), these limits do not apply.
