# Classes for an MCU
#
# A class keeps a part's pins and state together and gives it readable actions.

from machine import Pin, PWM
import time


class Led:
    """An LED on one output pin."""

    def __init__(self, pin_number):
        self.pin = Pin(pin_number, Pin.OUT, value=0)
        self.lit = False

    def on(self):
        self.lit = True
        self.show()

    def off(self):
        self.lit = False
        self.show()

    def toggle(self):
        if self.lit:
            self.off()
        else:
            self.on()

    def show(self):
        self.pin.value(self.lit)


class DimmableLed(Led):
    """Inheritance: on(), off() and toggle() come from Led; only show() changes."""

    def __init__(self, pin_number, brightness=30):
        super().__init__(pin_number)
        self.pwm = PWM(self.pin, freq=1000, duty_u16=0)
        self.brightness = brightness  # Percent

    def show(self):
        self.pwm.duty_u16(self.brightness * 65535 // 100 if self.lit else 0)


class Button:
    """A button to GND, read with the internal pull-up."""

    def __init__(self, pin_number):
        self.pin = Pin(pin_number, Pin.IN, Pin.PULL_UP)
        self.was_down = False

    @property
    def is_down(self):
        return self.pin.value() == 0

    def pressed(self):
        """True once for each press, however long it is held."""
        down = self.is_down
        edge = down and not self.was_down
        self.was_down = down
        return edge


led = DimmableLed(2, brightness=40)
button = Button(0)  # BOOT button

while True:
    if button.pressed():
        led.toggle()
        print("LED", "on" if led.lit else "off")
    time.sleep_ms(20)
