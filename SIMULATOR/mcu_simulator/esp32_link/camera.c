
/* ---- The camera of a board that has one ----
 * sim/esp_link.py puts this file behind link.c for such a board. Espressif's own esp32-camera runs as it is, with its
 * driver of the sensor. Only its two ways to the sensor end here: the registers (SCCB) are kept in memory, and a picture
 * comes from the simulator (sim/camera.py), in the size, the format and the quality that the sketch has chosen.
 * Both speak over I2C's messages, with an address that no part can have. */
#include "esp_camera.h"
#include "esp_log.h"
#include <sys/time.h>

#define CAMERA 0x400
#define OV2640 0x30
#define CAMERA_LENGTH 0xffffffff /* asks for the size of the picture, which has none until it is taken */
enum { CAMERA_LOOK, CAMERA_TAKE, CAMERA_GET, CAMERA_OFF };

typedef struct { camera_fb_t fb; volatile bool taken; } picture_t;

static camera_config_t camera;
static int8_t camera_sda, camera_scl;
static picture_t *pictures;
static size_t picture_count, picture_room;
static uint8_t camera_number, sensor_registers[2][256], sensor_bank;

static esp_err_t camera_ask(const void *message, size_t size, void *into, size_t wanted, size_t *count)
{
    return i2c_talk(camera_sda, camera_scl, CAMERA, message, size, into, wanted, count);
}

/* ---- The registers ---- */

int __wrap_SCCB_Init(int sda, int scl)
{
    camera_sda = sda;
    camera_scl = scl;
    return 0;
}

int __wrap_SCCB_Use_Port(int port) { return __wrap_SCCB_Init(i2c_pins[port][0], i2c_pins[port][1]); }

int __wrap_SCCB_Deinit(void) { return 0; }

/* The sensor answers when its clock, its power-down pin and its bus are where this board has them. */
uint8_t __wrap_SCCB_Probe(void)
{
    int8_t look[] = {CAMERA_LOOK, camera.pin_pwdn, camera.pin_xclk, camera_sda, camera_scl, camera.pin_d7, camera.pin_d6,
                     camera.pin_d5, camera.pin_d4, camera.pin_d3, camera.pin_d2, camera.pin_d1, camera.pin_d0,
                     camera.pin_vsync, camera.pin_href, camera.pin_pclk};
    return camera_ask(look, sizeof look, NULL, 0, NULL) == ESP_OK ? OV2640 : 0;
}

uint8_t __wrap_SCCB_Read(uint8_t address, uint8_t reg)
{
    if (address != OV2640) return 0;
    if (reg == 0xff) return sensor_bank;
    if (sensor_bank) /* what an OV2640 says of itself */
        switch (reg) {
        case 0x0a: return 0x26;
        case 0x0b: return 0x42;
        case 0x1c: return 0x7f;
        case 0x1d: return 0xa2;
        }
    return sensor_registers[sensor_bank][reg];
}

int __wrap_SCCB_Write(uint8_t address, uint8_t reg, uint8_t value)
{
    if (address != OV2640) return -1;
    if (reg == 0xff) sensor_bank = value & 1;
    else sensor_registers[sensor_bank][reg] = value;
    return 0;
}

/* Other sensors have registers with longer numbers. */
uint8_t __wrap_SCCB_Read16(uint8_t address, uint16_t reg) { return 0; }
int __wrap_SCCB_Write16(uint8_t address, uint16_t reg, uint8_t value) { return -1; }
uint16_t __wrap_SCCB_Read_Addr16_Val16(uint8_t address, uint16_t reg) { return 0; }
int __wrap_SCCB_Write_Addr16_Val16(uint8_t address, uint16_t reg, uint16_t value) { return -1; }

/* Its clock. The pin stays quiet, because nothing in the simulator counts 20 million times in a second. */
esp_err_t __wrap_camera_enable_out_clock(const camera_config_t *config) { return ESP_OK; }
void __wrap_camera_disable_out_clock(void) { }
esp_err_t __wrap_xclk_timer_conf(int timer, int frequency) { return ESP_OK; }

/* ---- The pictures ---- */

esp_err_t __wrap_cam_init(const camera_config_t *config)
{
    if (!config) return ESP_ERR_INVALID_ARG;
    camera = *config;
    return link_start();
}

esp_err_t __wrap_cam_deinit(void)
{
    if (!pictures) return ESP_FAIL;
    for (size_t i = 0; i < picture_count; i++) free(pictures[i].fb.buf);
    free(pictures);
    pictures = NULL;
    camera_ask((uint8_t[]){CAMERA_OFF}, 1, NULL, 0, NULL);
    return ESP_OK;
}

/* Room for the pictures, as much as the real driver takes, so that a sketch runs out of memory where a board does. */
esp_err_t __wrap_cam_config(const camera_config_t *config, framesize_t size, uint16_t sensor)
{
    size_t dots = resolution[size].width * resolution[size].height;
    switch (config->pixel_format) {
    case PIXFORMAT_JPEG: picture_room = dots / 5; break;
    case PIXFORMAT_GRAYSCALE: picture_room = dots; break;
    case PIXFORMAT_RGB565:
    case PIXFORMAT_YUV422: picture_room = dots * 2; break;
    default:
        ESP_LOGE("cam_hal", "Requested format is not supported");
        return ESP_FAIL;
    }
    picture_count = config->fb_count ? config->fb_count : 1;
    pictures = calloc(picture_count, sizeof *pictures);
    if (!pictures) return ESP_FAIL;
    for (size_t i = 0; i < picture_count; i++) {
        pictures[i].fb.buf = heap_caps_malloc(picture_room, config->fb_location == CAMERA_FB_IN_PSRAM
                                              ? MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT : MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
        if (!pictures[i].fb.buf) {
            ESP_LOGE("cam_hal", "Frame buffer malloc failed");
            __wrap_cam_deinit();
            return ESP_FAIL;
        }
    }
    return ESP_OK;
}

void __wrap_cam_start(void) { }
void __wrap_cam_stop(void) { }

static bool picture_come(camera_fb_t *fb, TickType_t start_tick, TickType_t timeout)
{
    const camera_status_t *now = &esp_camera_sensor_get()->status;
    uint16_t width = resolution[now->framesize].width, height = resolution[now->framesize].height;
    uint32_t room = picture_room, length = 0;
    size_t count = 0;
    uint8_t take[] = {CAMERA_TAKE, ++camera_number, camera.pixel_format, width, width >> 8, height, height >> 8,
                      room, room >> 8, room >> 16, room >> 24, now->quality, now->brightness, now->contrast, now->saturation,
                      now->ae_level, now->special_effect, now->awb_gain ? now->wb_mode : 0, now->hmirror, now->vflip, now->colorbar};
    uint8_t get[] = {CAMERA_GET, camera_number, 0xff, 0xff, 0xff, 0xff};
    if (camera_ask(take, sizeof take, NULL, 0, NULL) != ESP_OK) return false;
    while (!count) {
        if (camera_ask(get, sizeof get, &length, sizeof length, &count) != ESP_OK) return false;
        if (!count) {
            if (xTaskGetTickCount() - start_tick >= timeout) return false;
            vTaskDelay(1);
        }
    }
    if (!length || length > room) return false;
    for (uint32_t at = 0; at < length; at += count) {
        size_t wanted = length - at < I2C_ROOM ? length - at : I2C_ROOM;
        for (int byte = 0; byte < 4; byte++) get[2 + byte] = at >> 8 * byte;
        if (camera_ask(get, sizeof get, fb->buf + at, wanted, &count) != ESP_OK || !count) return false;
    }
    fb->len = length;
    fb->width = width;
    fb->height = height;
    fb->format = camera.pixel_format;
    gettimeofday(&fb->timestamp, NULL);
    return true;
}

/* A sketch that never gives its pictures back waits here, as it does on a board. */
camera_fb_t *__wrap_cam_take(TickType_t timeout)
{
    TickType_t start_tick = xTaskGetTickCount();
    do {
        for (size_t i = 0; pictures && i < picture_count; i++) {
            if (__atomic_exchange_n(&pictures[i].taken, true, __ATOMIC_ACQUIRE)) continue;
            if (picture_come(&pictures[i].fb, start_tick, timeout)) return &pictures[i].fb;
            pictures[i].taken = false;
            start_tick = xTaskGetTickCount() - timeout;
            break;
        }
        vTaskDelay(1);
    } while (pictures && xTaskGetTickCount() - start_tick < timeout);
    ESP_LOGW("cam_hal", "Failed to get the frame on time!");
    return NULL;
}

void __wrap_cam_give(camera_fb_t *fb)
{
    for (size_t i = 0; pictures && i < picture_count; i++)
        if (&pictures[i].fb == fb) pictures[i].taken = false;
}

void __wrap_cam_give_all(void)
{
    for (size_t i = 0; pictures && i < picture_count; i++) pictures[i].taken = false;
}
