# The simulator's radio, I2C and SPI, as a user module of MicroPython. build-micropython.sh writes the linker's options.
add_library(usermod_simulator INTERFACE)
target_sources(usermod_simulator INTERFACE ${CMAKE_CURRENT_LIST_DIR}/../mcu_simulator/esp32_link/micropython.c)
target_compile_options(usermod_simulator INTERFACE -Wno-unused-function)
target_link_options(usermod_simulator INTERFACE ${SIMULATOR_WRAP})
target_link_libraries(usermod INTERFACE usermod_simulator)
