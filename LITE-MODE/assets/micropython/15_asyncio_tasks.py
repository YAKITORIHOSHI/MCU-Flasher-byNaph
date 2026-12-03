# asyncio: several jobs at once, without threads
#
# Each task runs until it awaits; the others get their turn meanwhile.

import asyncio
from machine import Pin

led = Pin(2, Pin.OUT)
button = Pin(0, Pin.IN, Pin.PULL_UP)  # BOOT button


async def blink(period_ms):
    while True:
        led.toggle()
        await asyncio.sleep_ms(period_ms)


async def watch_button():
    while True:
        if button.value() == 0:
            print("Button pressed")
            while button.value() == 0:  # Wait for release
                await asyncio.sleep_ms(20)
        await asyncio.sleep_ms(20)


async def report():
    seconds = 0
    while True:
        await asyncio.sleep(5)
        seconds += 5
        print("Running for", seconds, "s")


async def main():
    asyncio.create_task(blink(300))
    asyncio.create_task(watch_button())
    await report()  # Runs forever; the other tasks keep running beside it


try:
    asyncio.run(main())
finally:
    asyncio.new_event_loop()  # Clear the tasks, so the next run starts clean
