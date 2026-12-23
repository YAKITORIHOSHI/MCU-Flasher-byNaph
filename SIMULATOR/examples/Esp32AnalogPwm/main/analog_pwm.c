#include <stdio.h>
#include "driver/ledc.h"
#include "esp_adc/adc_oneshot.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if CONFIG_IDF_TARGET_ESP32S3
#define LED_PIN 47
#define SERVO_PIN 40
#define ADC1_CHANNEL ADC_CHANNEL_4  // GPIO 5
#define ADC2_CHANNEL ADC_CHANNEL_1  // GPIO 12
#define LED_MODE LEDC_LOW_SPEED_MODE
#define SERVO_CHANNEL LEDC_CHANNEL_1
#define TIMER_CLOCK LEDC_USE_XTAL_CLK
#elif CONFIG_IDF_TARGET_ESP32C3
#define LED_PIN 7
#define SERVO_PIN 10
#define ADC1_CHANNEL ADC_CHANNEL_4  // GPIO 4
#define ADC2_CHANNEL ADC_CHANNEL_0  // GPIO 5
#define LED_MODE LEDC_LOW_SPEED_MODE
#define SERVO_CHANNEL LEDC_CHANNEL_1
#define TIMER_CLOCK LEDC_USE_XTAL_CLK
#else
#define LED_PIN 23
#define SERVO_PIN 18
#define ADC1_CHANNEL ADC_CHANNEL_6  // GPIO 34
#define ADC2_CHANNEL ADC_CHANNEL_8  // GPIO 25
#define LED_MODE LEDC_HIGH_SPEED_MODE
#define SERVO_CHANNEL LEDC_CHANNEL_0
#define TIMER_CLOCK LEDC_USE_APB_CLK
#endif

static adc_oneshot_unit_handle_t setup_adc(adc_unit_t unit, adc_channel_t channel)
{
    adc_oneshot_unit_handle_t handle;
    adc_oneshot_unit_init_cfg_t init = { .unit_id = unit };
    adc_oneshot_chan_cfg_t input = { .bitwidth = ADC_BITWIDTH_12, .atten = ADC_ATTEN_DB_12 };
    ESP_ERROR_CHECK(adc_oneshot_new_unit(&init, &handle));
    ESP_ERROR_CHECK(adc_oneshot_config_channel(handle, channel, &input));
    return handle;
}

static void setup_pwm(ledc_mode_t mode, ledc_timer_t timer, ledc_channel_t channel,
                      int pin, unsigned frequency, ledc_timer_bit_t resolution)
{
    ledc_timer_config_t clock = { .speed_mode = mode, .timer_num = timer, .freq_hz = frequency,
                                  .duty_resolution = resolution, .clk_cfg = TIMER_CLOCK };
    ledc_channel_config_t output = { .gpio_num = pin, .speed_mode = mode, .channel = channel,
                                     .timer_sel = timer };
    ESP_ERROR_CHECK(ledc_timer_config(&clock));
    ESP_ERROR_CHECK(ledc_channel_config(&output));
}

void app_main(void)
{
    adc_oneshot_unit_handle_t adc1 = setup_adc(ADC_UNIT_1, ADC1_CHANNEL);
    adc_oneshot_unit_handle_t adc2 = setup_adc(ADC_UNIT_2, ADC2_CHANNEL);
    setup_pwm(LED_MODE, LEDC_TIMER_0, LEDC_CHANNEL_0, LED_PIN, 5000, LEDC_TIMER_8_BIT);
    setup_pwm(LEDC_LOW_SPEED_MODE, LEDC_TIMER_1, SERVO_CHANNEL, SERVO_PIN, 50, LEDC_TIMER_14_BIT);

    int previous1 = -1;
    int previous2 = -1;
    for (;;) {
        int raw1, raw2;
        ESP_ERROR_CHECK(adc_oneshot_read(adc1, ADC1_CHANNEL, &raw1));
        ESP_ERROR_CHECK(adc_oneshot_read(adc2, ADC2_CHANNEL, &raw2));
        if (raw1 != previous1 || raw2 != previous2) {
            unsigned pulse_us = 900 + raw2 * 1200 / 4095;
            ESP_ERROR_CHECK(ledc_set_duty(LED_MODE, LEDC_CHANNEL_0, raw1 * 255 / 4095));
            ESP_ERROR_CHECK(ledc_update_duty(LED_MODE, LEDC_CHANNEL_0));
            ESP_ERROR_CHECK(ledc_set_duty(LEDC_LOW_SPEED_MODE, SERVO_CHANNEL,
                                         (pulse_us * (1 << 14) + 10000) / 20000));
            ESP_ERROR_CHECK(ledc_update_duty(LEDC_LOW_SPEED_MODE, SERVO_CHANNEL));
            printf("ADC1=%d ADC2=%d\n", raw1, raw2);
            previous1 = raw1;
            previous2 = raw2;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}
