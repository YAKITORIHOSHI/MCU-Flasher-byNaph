# Skill: PLC sketches (AVR assembly)

- A PLC sketch is a Standard Arduino sketch whose main file is a `.S` in its root, named after the sketch
  (`Name.S`). It builds with avr-gcc's assembler, the way PlatformIO builds a bare AVR project, and runs on
  AVR boards only: Uno, Nano and Mega.
- Write AVR assembly only, in GNU as syntax: start with `#include <avr/io.h>` and wrap I/O registers in
  `_SFR_IO_ADDR()`, such as `sbi _SFR_IO_ADDR(DDRB), PB5`. Keep exactly one `.global main` with its `main:`
  label in the main file, and end the program in a loop.
- Don't add C or C++ sources or Arduino library calls to a PLC sketch. Helper routines go in `.S` files in
  `src/S`, each with its own `.global` labels.
- Comments use `;`, `//` or `/* */`. Explain register and timing choices briefly, such as the clock a busy-wait
  delay assumes.
