// The emulated boards have their USB port behind a USB-serial chip, so the prompt is at UART0, as on most real ones.
#include "sdkconfig.h"
#if CONFIG_IDF_TARGET_ESP32
#define MICROPY_HW_BOARD_NAME "Generic ESP32 module"
#define MICROPY_HW_MCU_NAME "ESP32"
#elif CONFIG_IDF_TARGET_ESP32S3
#define MICROPY_HW_BOARD_NAME "Generic ESP32S3 module"
#define MICROPY_HW_MCU_NAME "ESP32-S3"
#define MICROPY_HW_I2C0_SCL (9)
#define MICROPY_HW_I2C0_SDA (8)
#else
#define MICROPY_HW_BOARD_NAME "ESP32C3 module"
#define MICROPY_HW_MCU_NAME "ESP32-C3"
#endif
#define MICROPY_HW_ENABLE_USBDEV (0)
#define MICROPY_HW_ESP_USB_SERIAL_JTAG (0)
#define MICROPY_HW_ENABLE_UART_REPL (1)
