# Skill: the selected board and its pins

- Write for the board selected in the app, named above. Never assume another; if none is selected or the
  choice matters for wiring, ask.
- Check every pin against that board before using it:
  - ESP32: GPIO 6-11 belong to the flash chip; 34-39 are inputs only, without pull-ups; ADC2 pins cannot read
    while Wi-Fi runs; 0, 2, 5, 12 and 15 are strapping pins. ESP32-S2, S3, C3, C5, C6, H2 and P4 have different
    GPIO maps: do not reuse classic ESP32 numbers on them.
  - NodeMCU (ESP8266): D0=GPIO16, D1=5, D2=4, D3=0, D4=2 (the LED, on when LOW), D5=14, D6=12, D7=13, D8=15.
    GPIO 0, 2 and 15 decide boot mode. One analog input, A0.
  - Uno, Nano, Duemilanove and Pro Mini (ATmega328P): D0 and D1 are the USB serial port; PWM on 3, 5, 6, 9, 10,
    11; I2C on A4 (SDA) and A5 (SCL); A6 and A7 (Nano, Pro Mini) are analog inputs only. The 3.3 V Pro Mini runs
    at 8 MHz.
- Mind logic levels: ESP boards use 3.3 V and are not 5 V tolerant.
- A sketch that uses ArduinoOTA keeps `ArduinoOTA.begin()` in `setup()` and calls `ArduinoOTA.handle()` often in
  `loop()` without long delays, or the next upload needs the USB cable.
