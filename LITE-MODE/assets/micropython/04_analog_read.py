# Analog Read: a potentiometer as a number and a voltage
#
# Wiring: potentiometer ends to 3V3 and GND, middle pin (wiper) to GPIO 34.
# Use an ADC1 pin: ESP32 32-39, ESP32-S3 1-10. ADC2 pins stop working while Wi-Fi is on.

from machine import ADC, Pin
import time

ADC_PIN = 34

adc = ADC(Pin(ADC_PIN))
adc.atten(ADC.ATTN_11DB)  # Measure 0-3.3 V; without it the range ends near 1 V

while True:
    raw = adc.read_u16()  # 0-65535
    volts = adc.read_uv() / 1_000_000  # Calibrated with the chip's factory data
    percent = raw * 100 // 65535
    print(f"raw {raw:5d}   {volts:.2f} V   {percent:3d} %")
    time.sleep_ms(250)
