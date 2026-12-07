cmake_minimum_required(VERSION 3.22)
project(mcu_flasher LANGUAGES C)

include(FetchContent)
set(PORT USER_DEFINED)
set(BUILD_SHARED_LIBS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(CMAKE_C_VISIBILITY_PRESET hidden)
# An interrupted USB write can have transmitted some of a SLIP packet.
set(SERIAL_FLASHER_WRITE_BLOCK_RETRIES 1)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

FetchContent_Declare(esp_serial_flasher
    URL https://codeload.github.com/espressif/esp-serial-flasher/tar.gz/refs/tags/v2.1.0
    URL_HASH SHA256=1f59230682414e9cad1384f037fed3a8b946606dada4b5e2c8ced6bb40da93cf
    DOWNLOAD_EXTRACT_TIMESTAMP FALSE
    PATCH_COMMAND "${CMAKE_COMMAND}" -P "${CMAKE_CURRENT_SOURCE_DIR}/remember_flash_size.cmake"
)
FetchContent_MakeAvailable(esp_serial_flasher)
target_compile_options(flasher PRIVATE -ffunction-sections -fdata-sections)

add_library(mcu_flasher SHARED android_port.c)
target_compile_options(mcu_flasher PRIVATE -Wall -Wextra -Werror)
target_link_options(mcu_flasher PRIVATE -Wl,--gc-sections -Wl,--exclude-libs,ALL)
target_link_libraries(mcu_flasher PRIVATE flasher)
