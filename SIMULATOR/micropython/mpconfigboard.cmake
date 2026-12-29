# MicroPython's own generic board for the chip, with the pieces that the emulator needs different.
include(boards/mpconfigboard_${SIMULATOR_CHIP}_common.cmake)
list(APPEND SDKCONFIG_DEFAULTS ${CMAKE_CURRENT_LIST_DIR}/sdkconfig)
set(MICROPY_PY_TINYUSB OFF)
