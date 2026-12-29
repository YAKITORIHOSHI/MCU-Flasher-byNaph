// For a sketch without a main() of its own: setup() once, then loop() for ever, as people know it from Arduino.
#include "MicroBit.h"

void setup() __attribute__((weak));
void loop() __attribute__((weak));

int main()
{
    if (setup)
        setup();
    while (loop) {
        loop();
        schedule();
    }
    release_fiber();
}
