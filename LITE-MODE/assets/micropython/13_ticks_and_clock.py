# Time: ticks for intervals, the RTC for the date
#
# ticks_ms() counts milliseconds and wraps around: compare ticks only with
# ticks_diff(). The RTC keeps the date while the board has power; set it here
# or over Wi-Fi with ntptime.settime().

import time
from machine import RTC

rtc = RTC()
# year, month, day, weekday (0 is Monday), hour, minute, second, subsecond
rtc.datetime((2026, 1, 15, 3, 9, 30, 0, 0))

start = time.ticks_ms()
next_report = time.ticks_add(start, 1000)

while True:
    now = time.ticks_ms()
    if time.ticks_diff(now, next_report) >= 0:  # Once a second, without waiting
        next_report = time.ticks_add(next_report, 1000)
        stamp = "%04d-%02d-%02d %02d:%02d:%02d" % time.localtime()[:6]
        print(stamp, "- running for", time.ticks_diff(now, start) // 1000, "s")
    # Other work runs here between reports.
    time.sleep_ms(10)
