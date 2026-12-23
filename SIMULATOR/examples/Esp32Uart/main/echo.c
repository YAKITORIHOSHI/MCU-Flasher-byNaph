#include <stdint.h>
#include <stdio.h>
#include "driver/gpio.h"
#include "driver/uart.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if CONFIG_IDF_TARGET_ESP32S3
#define LED_PIN GPIO_NUM_47
#define BUTTON_PIN GPIO_NUM_42
#elif CONFIG_IDF_TARGET_ESP32C3
#define LED_PIN GPIO_NUM_5
#define BUTTON_PIN GPIO_NUM_6
#else
#define LED_PIN GPIO_NUM_13
#define BUTTON_PIN GPIO_NUM_32
#endif

static void button_to_led(void *argument)
{
    for (;;) {
        gpio_set_level(LED_PIN, !gpio_get_level(BUTTON_PIN));
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}

void app_main(void)
{
    ESP_ERROR_CHECK(gpio_set_direction(LED_PIN, GPIO_MODE_OUTPUT));
    ESP_ERROR_CHECK(gpio_set_direction(BUTTON_PIN, GPIO_MODE_INPUT));
    ESP_ERROR_CHECK(gpio_pullup_en(BUTTON_PIN));
    xTaskCreate(button_to_led, "button-to-led", 2048, NULL, 1, NULL);
    ESP_ERROR_CHECK(uart_driver_install(UART_NUM_0, 256, 0, 0, NULL, 0));
    puts(CONFIG_IDF_TARGET " UART0 ready. Type a line to echo it.");
    puts("Hold the circuit pushbutton to light the LED.");
    uint8_t line[96];
    size_t length = 0;
    for (;;) {
        uint8_t byte;
        if (uart_read_bytes(UART_NUM_0, &byte, 1, portMAX_DELAY) != 1) {
            continue;
        }
        if (byte == '\r' || byte == '\n') {
            if (length) {
                printf("Echo: %.*s\n", (int)length, (const char *)line);
                length = 0;
            }
        } else if (length < sizeof(line)) {
            line[length++] = byte;
        }
    }
}
