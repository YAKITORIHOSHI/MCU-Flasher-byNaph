---
name: simulator-parts
description: How each part is wired in practice in MCU Simulator. Covers pull-up and pull-down resistors for push buttons, resistors for LEDs, capacitors beside chips, unused inputs, level shifting between 5 V and 3.3 V, supplies for servos, and which pins of the Uno, the ESP32, the micro:bit and the ATtiny are safe. Read before you place or wire any part, or choose a pin.
---

# Parts, wired as on a real bench

Build every circuit so that it would also work, and last, with real parts. `{sim} parts KIND` repeats the lines for that part.

## Rules for every circuit

1. **Every input has a real resistor or an output that sets its level.** A button, a switch or an open wire alone leaves an input
   floating, and it reads HIGH and LOW at random. Use 10 kΩ to GND (pull-down) or to the supply (pull-up).
2. **Every LED has a resistor of its own**, and so does each color of an RGB LED.
3. **Every chip gets VCC, GND and a 100 nF ceramic capacitor across the two**, and none of its inputs stays open.
4. **One common GND** for all boards and supplies that work together.
5. **Match the voltage.** The pins of an ESP32 take 3.3 V and burn at 5 V. A 5 V signal goes through 1 kΩ to the pin, with 2 kΩ from
   the pin to GND, or through a level shifter.
6. **A pin gives a signal, not power.** Stay below 20 mA on a pin. Servos and other large loads get a supply of their own.
7. **Use values that shops sell**: 220 Ω, 330 Ω, 1 kΩ, 4.7 kΩ, 10 kΩ. A resistor's `watts` is at least twice what it turns into heat.
8. When a real circuit needs something that the Simulator works without, add it where it fits. Else name it when you report.

Go through this list again before `play`, and correct what you find in the circuit that you built. In a circuit that the person
built, tell them first.

## Basic parts

- `button`: always with a 10 kΩ resistor of its own. Pull-down: `P` to the supply (5V on an Uno, 3V3 on an ESP32), `C` to the pin, and
  the resistor from that pin to GND. Pressed reads HIGH. Pull-up: `P` to GND, `C` to the pin, and the resistor from that pin to the
  supply. Pressed reads LOW. Write `pinMode(PIN, INPUT)`. Use `INPUT_PULLUP` instead of a resistor only when the person asks for it.
  `P` and `P2` are one side and `C` and `C2` the other, so use one of each. Real contacts bounce: let the sketch wait 20 to 50 ms
  with `millis()` before it believes a change.
- `led`: `color` is infrared, red, orange, yellow, yellow-green, green, blue, uv-a, white, pink or purple, and brings the usual `forward_volts` and `wavelength` along. In series from 5 V for about 10 mA: 390 Ω for infrared, 330 Ω for red to yellow-green, 220 Ω for green, blue, white, pink and purple, 180 Ω for uv-a. 220 Ω is safe for all of them and gives a red one 14 mA. At 3.3 V green, blue and white only just light. `A` toward the pin, `K` to GND. Two LEDs never share one resistor.
- `rgbled`: three resistors of 220 Ω, on `R`, `G` and `B`, and none on `COM`. `COM` goes to GND, or to the supply with
  `common=anode`, where LOW lights a color. Use PWM pins.
- `resistor`: 10 kΩ for pull-ups and pull-downs, 220 to 330 Ω for an LED, 4.7 kΩ for a bus. Volts times amperes is its heat.
- `pot`: `VCC` and `GND` on the supply of the board's own logic, 3V3 on an ESP32, and `W` to an analog pin. It needs no pull resistor.
- `ldr`: `VCC` to 5V on an Uno or 3V3 on an ESP32, and `S` to an analog pin. This one is a module.
- `photoresistor`: 1 to the board's supply, and 2 to an analog pin with 10 kΩ from there to GND. More light gives a higher reading.
- `slide-switch`: `C` to the pin, 1 to GND and 2 to the supply, so the pin always has a level. Only up to 0.5 A.
- `header-8`: eight sockets in a row for a breadboard. Its pins connect to nothing else.
- `dip-spst-4`, `dip-spst-6`, `dip-dpst`: switches that a click on a lever sets, or `s1=true` and so on. `A1` and `B1` are the two pins of switch 1. Wire
  each like a slide switch: one side to GND, the other to the pin with 10 kΩ to the supply. ON then reads LOW.
- `keypad-4x3`, `keypad-4x4`: a membrane keypad. `R1` to `R4` and `C1` to `C4` (`C3` on the 4x3) each go to a pin of their own, without resistors: the
  library Keypad sets the pull-ups itself. Rows need pins with a pull-up, so not 34 to 39 of an ESP32. `press KEYPAD.5` pushes a key and `hold KEYPAD.A` keeps
  one down. Three keys at the corners of a rectangle read as four, so use at most two at once.
- `button-matrix`: sixteen pushbuttons S1 to S16 on a board, row by row, wired and read like a keypad. `press MATRIX.S7` pushes one.
- `inductor`: `inductance`, `unit` (pH, nH, uH, mH, H, kH, MH, GH) and `rating` in amperes. Whatever switches its current off needs a `diode-schottky` across
  it, `K` to the plus side, or it makes some hundred volts.
- `transformer`: the `ac-supply` on `P1` and `P2`, the load or a rectifier on `S1` and `S2`, with `CT` in the middle of a center tap. Set `type`, `primary`,
  `secondary` and `power`. Direct current does not pass, and burns it.
- `light-bulb`: `volts` and `watts` are its rating. It takes ten times its current at first, so it needs a supply or a transistor, never a pin.
- `usb-cable`: `V+` 5 V and `GND` give 0.5 A. `D-` and `D+` are only drawn, because no board here takes data from it.
- `buzzer`: the passive one. 100 Ω between the pin and `S`, and `tone()` in the sketch: a steady HIGH stays silent.
- `buzzer-active`: it has its own tone, so HIGH is enough. Up to 5.5 V, and 30 mA is much for a pin, so a transistor drives it better.
- `text`: a note or a label on the map, with `text` (write \n for a new line), `size`, `color` and `background`. It has no pins and belongs to no
  circuit. Put one beside something only when the person asks for labels or notes, and leave their own words as they are.
- `image`, `drawing`: only the person makes these, by pasting and by hand. Leave them where they are.
- `breadboard*`: feed each rail with one wire, and take VCC and GND for the parts from the rails.

## Diodes and capacitors

- `diode`, `diode-schottky`, `diode-signal`: the current flows from `A` to `K`. Four make a bridge behind an AC supply. A Schottky loses the
  least voltage, and a 1N4148 (`diode-signal`) is for small signals only.
- `diode-zener`: `K` to the plus side and `A` to GND, always behind a resistor of (input volts - Zener volts) / (load current + 5 mA).
  Give that resistor enough `watts`.
- `diode-tvs`: across a supply input, rated a little above the normal voltage. It takes short peaks, and is no regulator.
- `capacitor-ceramic`: 100 nF from VCC to GND at each chip and module.
- `capacitor-film`: for filters and signals. It has no polarity.
- `capacitor-electrolytic`, `capacitor-tantalum`: `+` to the plus side. The `rating` is at least 1.5 times the voltage, and twice for
  tantalum. Behind a rectifier use 1000 µF or more, and count with 1.4 times the RMS voltage.
- `capacitor-super`: charge it through a resistor, because an empty one is almost a short.

## Transistors, motors and relays

- `npn`: 1 kΩ from the pin to `B`, `E` to GND, and the load from its supply to `C`. A 2N2222 carries 0.6 A and has a gain of about 200.
- `pnp`: `E` to the plus side, the load from `C` to GND, and 1 kΩ to `B`. LOW switches it on. Its supply may not be higher than the pin's own
  HIGH, or it never switches off: then drive it with an `npn`.
- `nmos`: 220 Ω from the pin to `G`, 10 kΩ from `G` to GND, `S` to GND and the load from its supply to `D`. An IRLZ44N opens at 5 V and also at 3.3 V.
- `pmos`: `S` to the plus side, 10 kΩ from `G` to `S`, and the load at `D`. `G` toward GND switches it on. It needs a supply of 9 to 20 V to open fully.
- `tip120`: like the `npn`, with a gain of 1000. 1 kΩ to `B`. It carries 5 A and loses about 1 V, so it gets warm.
- `nmos-small`: a 2N7000, like the `nmos`, up to 0.2 A. It opens well at 5 V and only a little at 3.3 V.
- `pmos-small`: a BS250, like the `pmos`, up to 0.18 A.
- `vibration-motor`: 3 V and 0.1 A when it starts, so through a transistor with a diode across it. `M+` and `M-` may change places.
- `stepper`, `uln2003`: `A` to `D` go to `BLUE`, `PINK`, `YELLOW` and `ORANGE`, and `COM` to `RED`. 5 V on the driver's `VCC` from a supply of 0.5 A or more,
  `GND` joined with the board's, and `IN1` to `IN4` on four pins. With the library Stepper write `Stepper(2048, IN1, IN3, IN2, IN4)` and at most 15 turns a minute.
- `stepper-set`: both in one, so it has only `IN1` to `IN4`, `VCC` and `GND`, wired as the driver.
- `relay-spdt`, `relay-dpdt`: only the relay. `COIL1` to 5 V, `COIL2` to the `C` of an `npn` with 1 kΩ at its base, and a diode across the coil. The second one has
  two contacts, `COM1`, `NO1`, `NC1` and `COM2`, `NO2`, `NC2`.
- `dc-motor`, `gearmotor`: never on a pin. Use a transistor with a `diode-schottky` across the motor, its `K` to the plus side, or an `ic-l293d` to turn
  both ways. The DC motor takes 1.5 to 6 V, 100 mA and 1 A for the first 100 ms, the gearmotor 3 to 6 V, 160 mA and 1.3 A.
  `running_ma` and `stall_ma` change that. PWM sets the speed. Give them a supply of their own.
- `relay`: `VCC` to 5 V, `IN` to a pin. HIGH switches it on, or LOW with `trigger=LOW`. The load goes through `COM` and `NO`. It takes 76 mA while it is on (`coil_ma` and `led_ma`) and nothing while off, which the
  5V pin gives and an I/O pin does not.
- `relay-board`: `channels` is 2 to 16, with `IN1`, `COM1`, `NO1`, `NC1` and so on. LOW switches one on, so set the pins HIGH before `pinMode(PIN, OUTPUT)`.
  More than four coils need a 5 V supply of their own.

## Sensors, displays and servos

- `dht22`: 10 kΩ from `DATA` to `VCC`. Read it every 2 seconds at most. It works with an Uno.
- `dht11`: wired like the DHT22, and read once a second. It knows only whole degrees from 0 to 50 °C and 20 to 90 %. Choose `DHT11`
  in the sketch's library, because the two speak differently.
- `hcsr04`: `VCC` to 5 V. Its `ECHO` gives 5 V, too much for an ESP32 pin without a divider. It works with an Uno. `distance` and `angle` put its target
  somewhere, and it sees 2 to 400 cm and 25° to each side. Out of that `pulseIn` takes 38 ms or runs out, so let the sketch check for it.
- `ping`: the same with one pin. `SIG` is an output for the 5 µs pulse and then an input. It sees 2 to 300 cm.
- `pir`: `VCC` to 5 V and `OUT` to a pin. `OUT` is HIGH for `hold` seconds after the target moved inside `reach` (3 to 7 m) and 50° to each side.
  Change `distance` or `angle` to move it.
- `gas`: `VCC` to 5 V, 160 mA for its heater. `AO` to an analog pin, through a divider on an ESP32. `DO` goes LOW above `threshold`. `ppm` is the gas around it.
- `gas-mq?`, `gas-mq13?`: wired like `gas`, each for its own gas. The MQ-131 counts in ppb, and its `AO` falls with more ozone.
- `gas-mq214`: the bare can. `H1` to 5 V and `H2` to GND heat it with 0.16 A. `A` to 5 V, and `B` to an analog pin with 10 kΩ from there to GND.
- `phototransistor`: `C` to the supply, and `E` to an analog pin with 10 kΩ from there to GND.
- `photodiode`: `K` to the supply, and `A` to the pin with 100 kΩ to GND.
- `tilt`: closed while `tilt` is below 45°. One leg to GND, and the other to the pin with 10 kΩ to the supply.
- `tmp36`: `VCC` to 3.3 or 5 V and `OUT` to an analog pin: °C = (volts - 0.5) × 100. `celsius` sets it.
- `soil`: `VCC` to 3.3 or 5 V and `SIG` to an analog pin. The wetter, the higher. `moisture` sets it.
- `ir-distance`: `VCC` to 5 V and `VO` to an analog pin: cm = 27.7 × volts to the power of -1.2, from 10 to 80 cm. Nearer than 10 cm its voltage falls again.
- `vl53l1x`: `SDA` and `SCL` to the board's I2C pins, 0x29, 4 to 400 cm to the millimetre. It works with the libraries of Pololu and SparkFun. For two on one bus,
  hold `XSHUT` of one at LOW while the other gets a new address.
- `neopixel`, `neopixel-ring-*`, `neopixel-strip-*`: 330 Ω from the pin to `DIN`, 5 V and GND, and 1000 µF across them.
  A light takes up to 36 mA here, so more than eight need a supply of their own. `DOUT` goes to the `DIN` of the next one. Works with Adafruit_NeoPixel and FastLED, on every board.
- `flex`, `force`: 1 to the supply, and 2 to an analog pin with a resistor from there to GND: 47 kΩ for `flex` and 10 kΩ for `force`.
- `ir-receiver`: `VCC` to 3.3 or 5 V, `OUT` to a pin. It works with an Uno and the library IRremote.
- `ir-remote`: no wires. It reaches every `ir-receiver`, with address 0 and the usual 21 keys. A person holds its keys on the map.
- `oled`: the module has its own pull-ups. `SDA` and `SCL` go to the board's I2C pins. Two on one bus need two addresses.
- `lcd-i2c`: 5 V on `VCC`. Its pull-ups lead to 5 V, so a real one needs a level shifter to an ESP32. Say so.
  `contrast_knob` is its trimmer, in volts: .9 is right, above 2.5 the text is gone, and at 0 every cell is a solid block.
- `lcd`: `RW` to GND, `VO` to the wiper of a 10 kΩ potentiometer that you set to `percent=10`, because at 50 the text is invisible. `A`
  through 220 Ω to 5 V and `K` to GND. Four data wires, `D4` to `D7`, are enough. It works with an Uno.
- `seven-segment`: `color` and `forward_volts` as for `led`. 220 Ω for each of `A` to `G` and `DP`, never one for all. `COM` to GND, or to the supply with `common=anode`, where LOW lights a segment.
  `COM` and `COM2` are joined. It shows hexadecimal digits with the right table in the sketch.
- `seven-segment-clock`: four digits and a colon behind an HT16K33, at 0x70. Only `SDA`, `SCL`, 5 V and GND. Works with Adafruit's LED Backpack library.
- `sd-card`: SPI with a `CS` on any digital pin, `VCC` on 5 V or 3.3 V. The module has its own level shifters. The SD library works on every board. The person chooses its size and folder, and its files stay after Stop, in the project's `.components/sd_card`.
- `tft-touch`: three devices on one SPI bus. Join `SCK`, `T_CLK` and `SD_SCK`, then `MOSI`, `T_DIN` and `SD_MOSI`, then `MISO`, `T_DO` and `SD_MISO`, and give `CS`, `T_CS`, `SD_CS`, `DC` and `RESET` a pin each. `VCC` takes 5 V or 3.3 V, and `LED` needs 3.3 V or the screen stays dark. Its signals are 3.3 V, so a real one needs a 74HC4050 on an Uno. Say so. Use Adafruit_ILI9341, XPT2046_Touchscreen and SD. TFT_eSPI does not reach it here.
- `tft-gmt130`: 3.3 V on `VCC`. An Uno's pins give 5 V, so a real one needs a 74HC4050 at 3.3 V in its signals. Say so.
- `servo`, `servo-360`: `VCC` from a `dc-supply` of 5 V with 1 A or more for each servo, its GND joined with the board's, and a 470 µF
  electrolytic capacitor across that supply. Only one servo alone may run from the 5V pin. `SIG` goes straight to a PWM pin.

## Chips

- `ic-*`: `VCC`, `GND` and 100 nF across them. Tie every input that you do not use to GND or VCC, also those of the gates left over. Leave
  unused outputs open, and never join two outputs. A button at an input needs its 10 kΩ, as at a pin. A 74HC chip at 5 V wants 3.5 V
  for HIGH, so beside an ESP32 run it from 3.3 V.
- `ic-74hc595`: /SRCLR (10) to VCC and /OE (13) to GND. Each LED behind it has its own resistor, and all outputs together give 70 mA.
- `ic-74hc165`: /CE (15) to GND, and DS (10) to GND when no other chip follows. Each input with a button has its 10 kΩ.
- `ic-74hc125`, `ic-74ahct125`: an output works while its /OE is at GND. The 74AHCT125 at 5 V turns the 3.3 V of an ESP32 into 5 V.
- `ic-74lvc245`, `ic-74hct245`: /OE (19) to GND. DIR (1) to VCC goes from A to B, and to GND from B to A. The 74LVC245 runs from 3.3 V and
  the 74HCT245 from 5 V.
- `ic-74hc4050`: at 3.3 V it turns 5 V signals into 3.3 V.
- `ic-ne555`, `ic-ne556`: 4.5 to 15 V, RESET to VCC, and 10 nF from CTRL to GND. As a clock: VCC, R1, DISCH, R2, THRES joined with TRIG, C,
  GND. It gives 1.44 / ((R1 + 2 × R2) × C) Hz, with R1 of 1 kΩ or more. For one pulse: a 10 kΩ pull-up and a button to GND at TRIG, R from
  VCC to THRES joined with DISCH, C to GND: 1.1 × R × C seconds. Its HIGH is 1.5 V below VCC. Keep it below 1 kHz, or the circuit runs slowly.
- `ic-74hc73`, `ic-74hc74`: the resets /1R and /2R, and /1S and /2S on the 74HC74, to VCC. A clock button needs its 10 kΩ, and 100 nF against bouncing.
- `ic-74hc75`: follows D while its enable (E12, E34) is HIGH and holds it after that.
- `ic-74hc93`: join QA with /CPB to count to 16. MR1 and MR2 to GND, or to two outputs to start again earlier. It counts on the falling edge.
- `ic-74hc283`: CIN to GND when no carry comes in.
- `ic-74hc4017`: MR and /CE to GND. One output after the other is HIGH, so its LEDs may share one resistor at their cathodes. Q-number to
  MR starts again there.
- `ic-cd4511`: /LT and /BL to VCC, LE to GND. Each segment output has its own 330 Ω, for a display with a common cathode.
- `ic-l293d`: 5 V on VCC1, the motor's supply on VCC2, all four GND pins together, and EN to VCC1 or a PWM pin. It loses about 2 V and has its
  diodes inside.
- `ic-lm741`: it cannot reach its supplies, by 1 to 2 V at either end, so give it 9 V or more, or two supplies for plus and minus. It gives 25 mA at most. Feed back from OUT to IN− for an amplifier.
- `ic-lm393`, `ic-lm339`: the outputs only pull down, so each one needs 10 kΩ to the supply of what reads it. A 100 kΩ from the output to IN+
  stops it from flickering.
- `ic-4n35`: 330 Ω at the LED side for 5 V, a 10 kΩ pull-up at C, and E to GND. The output is upside down. The two sides share no GND.
- `ic-pcf8574`: A0 to A2 set the address 0x20 to 0x27. 4.7 kΩ from SDA and from SCL to VCC. A pin sinks 25 mA but gives almost nothing, so an LED
  goes from VCC through 220 Ω to the pin, and LOW lights it. Write a 1 to a pin before you read it.
- `lm7805`, `ld1117v33`: 7 to 25 V and 4.5 to 12 V at the input, 100 nF at input and output, and 10 µF at the output of the LD1117V33. What they lose
  becomes heat: 9 V to 5 V at 0.5 A is 2 W, which needs a heat sink, and without one it rests when it gets too hot.
- `ic-txs0108e`: 3.3 V on `VCC` (VCCA), 5 V on `VCCB`, and OE (10) to VCCA. It works in both directions by itself. Its outputs are weak: 4 kΩ hold a HIGH, so give it no LED and no resistor to GND below 50 kΩ.

- `l7806`, `l7809`, `l7812`, `l7815`, `l7824`: like the LM7805, for 6, 9, 12, 15 and 24 V. The input is at least 2 V higher, and at most 35 V, or 40 V for the L7824.
- `lm317`: 240 Ω from `OUT` to `ADJ`, and R from `ADJ` to GND, for 1.25 × (1 + R / 240) V: 720 Ω gives 5 V. The input is 3 V higher, up to 40 V.

## Supplies and meters

- `battery-9v`: 0.5 A at most, so no motors or servos. It feeds an Uno at VIN. `chemistry` is `alkaline`, `zinc-carbon` (weak), `lithium`, or one to charge: `NiMH`, `NiCd` (8.4 V), `Li-ion` (7.4 V, 8.4 when full) or `LiFePO4` (9.6 V).
- `battery-aa`: a case with `cells`, 1 to 4 of 1.5 V, and a switch, `enabled`. `joined` is `series`, where four give 6 V, or `parallel`, where they give 1.5 V for up to four times the current.
- `chemistry` of an AA or AAA battery is `alkaline`, `zinc-carbon` (weaker), `NiMH` (1.2 V, and only this one of them can be charged) or `lithium`.
- Every battery runs down: `charged` is the percent that is left, and 100 is a new one. `drain` is `in real time`, `an hour in a minute`, `an hour in a second` to watch it, or `never`. From 20 % it warns.
- `battery-aaa`: the same case for AAA cells, which give half as much: 1.5 A without getting hot.
- `battery-cr2032`: any coin cell. `chemistry` is `CR2032`, `CR2016`, `CR2025` or `CR2450` (3 V), `LIR2032` (3.7 V, can be charged), `LR44` (1.5 V) or `SR44` (1.55 V). It gives only some mA: one LED, but no board and no motor. Batteries in a row, plus to minus, add up.
- `function-generator`: `V~` and `GND`, up to 100 mA. `offset` is the middle and `amplitude` the whole height, so 5 and 2.5 give 0 to 5 V for a pin. Never
  let it go below 0 V at a pin.
- `oscilloscope`: `GND` to the circuit's GND, `CH1` and `CH2` to what you want to see. `time`, `volts1` and `volts2` are for one square, and `trigger` belongs to
  channel 1.

- `dc-supply`: set `voltage` and a sensible `current_limit`, such as 1 or 2 A, before you wire it. Never feed a board's 5V pin while its USB
  is plugged in: `{sim} usb BOARD off`.
- `ac-supply`: 24 V or less, and only through a rectifier to anything that has a plus and a minus.
- `multimeter`: V goes across a part. A and W go in line, and across a supply they are a short.
- `wifi-router`, `ble-phone`: they have no wires.

## Boards and their pins

- `board:uno`: keep 0 and 1 free, because they are the serial line to the computer. PWM is on 3, 5, 6, 9, 10 and 11, I2C on A4 and A5, and SPI on
  11 to 13. All pins together give 200 mA.
- `board:esp32`, `board:esp32-devkit-v4`: 34, 35, 36 and 39 are inputs only and have no internal pull-ups. Avoid 0, 2, 5, 12 and 15, which decide how
  the chip starts, and 1 and 3, the serial line. With WiFi, `analogRead` works on 32 to 39 only.
- `board:esp32s3`: avoid 0, 3, 45 and 46, which decide how the chip starts, 19 and 20 (USB), 35 to 37 (memory), 43 and 44 (serial) and 48 (the RGB LED, a NeoPixel that `rgbLedWrite(RGB_BUILTIN, r, g, b)` lights).
  With WiFi, `analogRead` works on 1 to 10 only.
- `board:esp32c3`: avoid 2, 8 and 9, which decide how the chip starts, 18 and 19 (USB), and 20 and 21 (serial). `analogRead` works on 0 to 4.
- `board:esp32-cam`: a camera board on its USB base. Free are 12 to 15 and 2, which the card slot of a real one shares. Avoid 0 (the camera's clock), 16 (memory), 1 and 3 (serial)
  and 4, which lights the flash. GPIO 33 lights the small red LED when it is LOW. `analogRead` does not work beside WiFi.
- `board:esp32s3-xiao-sense`: a camera board with the pins D0 to D10, which are GPIO 1, 2, 3, 4, 5, 6, 43, 44, 7, 8 and 9. Wire them by their GPIO numbers. Avoid 43 and 44 (serial) and 3.
  GPIO 21 lights the LED when it is LOW. I2C is on 5 (SDA) and 6 (SCL), SPI on 7 (SCK), 8 (MISO) and 9 (MOSI).
- Both camera boards use `esp_camera.h` with the pins of `CAMERA_MODEL_AI_THINKER` and `CAMERA_MODEL_XIAO_ESP32S3`, and see this computer's camera while their sketch runs.
  They have no free pins for it: it is on the board. Show the pictures on a web page, or as RGB565 on a display.
- `board:microbit-breakout`: a micro:bit (version 1) with every pin on a header, at 3.3 V. Free are 0, 1, 2, 8, 12 and 16, and 13 (SCK), 14 (MISO) and 15 (MOSI)
  when no SPI part needs them. Avoid 3, 4, 6, 7, 9 and 10, which light the display, and 5 and 11, the buttons A and B. I2C is on 20 (SDA) and 19 (SCL), which have
  pull-ups and hold the motion sensor (0x1D) and the compass (0x0E). `analogRead` works on 0 to 4 and 10, `analogWrite` on any three pins at once. The 3V pin (`3V3`)
  gives 120 mA together with the board, so motors, servos and long NeoPixel strips need their own supply.
- `board:microbit`: the same board alone. Wires fit on 0, 1, 2, 3V (`3V3`) and GND only.
- `board:attiny85`, `board:attiny45`, `board:attiny25`: a bare chip without USB. VCC (`5V`) gets 2.7 to 5.5 V from a supply or from another board's
  5V or 3V3 pin, with 100 nF to GND. Leave `RES` open or pull it up with 10 kΩ: it is no normal pin, and only the Uno that programs the chip
  uses it. That Uno drives pins 0, 1 and 2 during an upload, so what hangs there must bear it: an LED does, a strong driver does not. PWM is on 0, 1 and 4, `analogRead` on A1 (pin 2),
  A2 (pin 4) and A3 (pin 3), I2C on 0 (SDA) and 2 (SCL), SPI on 0 (in), 1 (out) and 2 (clock), and `Serial` on 0 (TX) and 1 (RX). I2C needs
  4.7 kΩ pull-ups when the module has none. They have 8, 4 and 2 KB for the program: a display library such as Adafruit's does not fit.

---
*Generated automatically by MCU Flash GUI for MCU Simulator assistants.*
