#include <jni.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
#include <errno.h>

#include "esp_loader.h"
#include "esp_loader_stubs.h"

#define IMAGE_COUNT 4
#define BLOCK_SIZE 1024
#define TRANSFER_SIZE 2048
#define MIB (1024 * 1024)
#define CONNECT_BAUD 115200
#define CONNECT_ATTEMPTS 3

typedef struct {
    esp_loader_port_t base;
    JNIEnv *jni;
    jobject transport;
    jbyteArray transfer;
    jmethodID read;
    jmethodID write;
    jmethodID set_baud;
    jmethodID reset;
    jint attempt;
    uint64_t deadline;
    target_chip_t expected_chip;
    uint16_t min_revision;
    uint16_t max_revision;
    uint16_t revision;
    bool wrong_chip;
} android_port_t;

static uint64_t monotonic_ms(void) {
    struct timespec now = {0};
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
}

static void start_timer(esp_loader_port_t *base, uint32_t ms) {
    ((android_port_t *)base)->deadline = monotonic_ms() + ms;
}

static uint32_t remaining_time(esp_loader_port_t *base) {
    uint64_t deadline = ((android_port_t *)base)->deadline;
    uint64_t now = monotonic_ms();
    return now < deadline ? (uint32_t)(deadline - now) : 0;
}

static void delay_ms(esp_loader_port_t *base, uint32_t ms) {
    android_port_t *port = (android_port_t *)base;
    if ((*port->jni)->ExceptionCheck(port->jni)) return;
    struct timespec delay = {.tv_sec = ms / 1000, .tv_nsec = (long)(ms % 1000) * 1000000};
    while (nanosleep(&delay, &delay) < 0 && errno == EINTR) {}
}

// The transport pulses DTR/RTS into the ROM bootloader, as esptool does; boards without that
// wiring need BOOT held while EN is pressed.
static void enter_bootloader(esp_loader_port_t *base) {
    android_port_t *port = (android_port_t *)base;
    JNIEnv *jni = port->jni;
    if ((*jni)->ExceptionCheck(jni)) return;
    (*jni)->CallVoidMethod(jni, port->transport, port->reset, port->attempt);
}

static esp_loader_error_t serial_read(esp_loader_port_t *base, uint8_t *data, uint16_t size, uint32_t timeout) {
    android_port_t *port = (android_port_t *)base;
    JNIEnv *jni = port->jni;
    if ((*jni)->ExceptionCheck(jni) || size > TRANSFER_SIZE) return ESP_LOADER_ERROR_FAIL;
    if (timeout == 0) return ESP_LOADER_ERROR_TIMEOUT;
    jboolean received = (*jni)->CallBooleanMethod(jni, port->transport, port->read, port->transfer,
        (jint)size, (jint)timeout);
    if ((*jni)->ExceptionCheck(jni)) return ESP_LOADER_ERROR_FAIL;
    if (!received) return ESP_LOADER_ERROR_TIMEOUT;
    (*jni)->GetByteArrayRegion(jni, port->transfer, 0, size, (jbyte *)data);
    return (*jni)->ExceptionCheck(jni) ? ESP_LOADER_ERROR_FAIL : ESP_LOADER_SUCCESS;
}

static esp_loader_error_t serial_write(esp_loader_port_t *base, const uint8_t *data, uint16_t size, uint32_t timeout) {
    android_port_t *port = (android_port_t *)base;
    JNIEnv *jni = port->jni;
    if ((*jni)->ExceptionCheck(jni) || size > TRANSFER_SIZE) return ESP_LOADER_ERROR_FAIL;
    if (timeout == 0) return ESP_LOADER_ERROR_TIMEOUT;
    (*jni)->SetByteArrayRegion(jni, port->transfer, 0, size, (const jbyte *)data);
    if ((*jni)->ExceptionCheck(jni)) return ESP_LOADER_ERROR_FAIL;
    (*jni)->CallVoidMethod(jni, port->transport, port->write, port->transfer, (jint)size, (jint)timeout);
    return (*jni)->ExceptionCheck(jni) ? ESP_LOADER_ERROR_FAIL : ESP_LOADER_SUCCESS;
}

static esp_loader_error_t set_baud(esp_loader_port_t *base, uint32_t rate) {
    android_port_t *port = (android_port_t *)base;
    JNIEnv *jni = port->jni;
    if ((*jni)->ExceptionCheck(jni)) return ESP_LOADER_ERROR_FAIL;
    (*jni)->CallVoidMethod(jni, port->transport, port->set_baud, (jint)rate);
    return (*jni)->ExceptionCheck(jni) ? ESP_LOADER_ERROR_FAIL : ESP_LOADER_SUCCESS;
}

static const esp_loader_port_ops_t ops = {
    .enter_bootloader = enter_bootloader,
    .start_timer = start_timer,
    .remaining_time = remaining_time,
    .delay_ms = delay_ms,
    .write = serial_write,
    .read = serial_read,
    .change_transmission_rate = set_baud,
};

static const esp_stub_t *board_stub(esp_loader_t *loader, target_chip_t chip, void *context) {
    android_port_t *port = context;
    port->wrong_chip = chip != port->expected_chip;
    if (port->wrong_chip) return NULL;
    switch (chip) {
        case ESP8266_CHIP: return &esp_stub_esp8266;
        case ESP32_CHIP: return &esp_stub_esp32;
        case ESP32S2_CHIP: return &esp_stub_esp32s2;
        case ESP32S3_CHIP: return &esp_stub_esp32s3;
        case ESP32C2_CHIP: return &esp_stub_esp32c2;
        case ESP32C3_CHIP: return &esp_stub_esp32c3;
        case ESP32C5_CHIP: return &esp_stub_esp32c5;
        case ESP32C6_CHIP: return &esp_stub_esp32c6;
        case ESP32H2_CHIP: return &esp_stub_esp32h2;
        case ESP32P4_CHIP:
            // Silicon before v3.00 needs its own stub and firmware.
            if (esp_loader_get_chip_revision(loader, &port->revision) != ESP_LOADER_SUCCESS ||
                port->revision < port->min_revision || port->revision > port->max_revision) return NULL;
            return port->revision < 300 ? &esp_stub_esp32p4rev1 : &esp_stub_esp32p4;
        default: return NULL;
    }
}

static unsigned boot_address(target_chip_t chip) {
    switch (chip) {
        case ESP32_CHIP:
        case ESP32S2_CHIP: return 0x1000;
        case ESP32C5_CHIP:
        case ESP32P4_CHIP: return 0x2000;
        default: return 0;
    }
}

static int image_chip_id(target_chip_t chip) {
    switch (chip) {
        case ESP32_CHIP: return 0;
        case ESP32S2_CHIP: return 2;
        case ESP32S3_CHIP: return 9;
        case ESP32C2_CHIP: return 12;
        case ESP32C3_CHIP: return 5;
        case ESP32C5_CHIP: return 23;
        case ESP32C6_CHIP: return 13;
        case ESP32H2_CHIP: return 16;
        case ESP32P4_CHIP: return 18;
        default: return -1;
    }
}

static const char *reason(esp_loader_error_t error) {
    switch (error) {
        case ESP_LOADER_ERROR_TIMEOUT: return "the bootloader did not respond before the deadline";
        case ESP_LOADER_ERROR_INVALID_MD5: return "the device MD5 does not match";
        case ESP_LOADER_ERROR_UNSUPPORTED_CHIP: return "the chip or flash ID is unsupported";
        case ESP_LOADER_ERROR_INVALID_TARGET: return "the loader could not identify the chip";
        default: return "the bootloader rejected the operation";
    }
}

JNIEXPORT jstring JNICALL
Java_com_platformio_mcuflasher_EspSerialTransport_runNative(
    JNIEnv *jni, jobject transport, jobjectArray images, jintArray offsets, jint upload_baud,
    jint expected_chip, jint image_flash_bytes) {
    if ((*jni)->ExceptionCheck(jni)) return NULL;
    jclass type = (*jni)->GetObjectClass(jni, transport);
    if (type == NULL) return NULL;
    jmethodID read = (*jni)->GetMethodID(jni, type, "readBytes", "([BII)Z");
    if (read == NULL) return NULL;
    jmethodID write = (*jni)->GetMethodID(jni, type, "writeBytes", "([BII)V");
    if (write == NULL) return NULL;
    jmethodID change_baud = (*jni)->GetMethodID(jni, type, "setBaudRate", "(I)V");
    if (change_baud == NULL) return NULL;
    jmethodID reset = (*jni)->GetMethodID(jni, type, "enterBootloader", "(I)V");
    if (reset == NULL) return NULL;
    jmethodID before_write = (*jni)->GetMethodID(jni, type, "beforeWrite", "()V");
    if (before_write == NULL) return NULL;
    jmethodID progress = (*jni)->GetMethodID(jni, type, "imageProgress", "(IIZ)V");
    if (progress == NULL) return NULL;
    jbyteArray transfer = (*jni)->NewByteArray(jni, TRANSFER_SIZE);
    if (transfer == NULL) return NULL;

    jsize count = (*jni)->GetArrayLength(jni, images);
    target_chip_t chip = (target_chip_t)expected_chip;
    bool legacy = chip == ESP8266_CHIP;
    int expected_id = image_chip_id(chip);
    jint addresses[IMAGE_COUNT] = {0};
    jint lengths[IMAGE_COUNT] = {0};
    const jint boot = (jint)boot_address(chip);
    // Arduino writes a bootloader, partition table, OTA selector and application; MicroPython has no OTA selector.
    const bool selector = count == IMAGE_COUNT;
    const jint application = image_flash_bytes - 0x10000;
    const jint expected[] = {boot, 0x8000, selector ? 0xe000 : 0x10000, 0x10000};
    const jint limits[] = {legacy ? MIB : 0x8000 - boot, 0x1000, selector ? 0x2000 : application, application};
    if ((!legacy && expected_id < 0) || (legacy ? count != 1 : count != IMAGE_COUNT && count != IMAGE_COUNT - 1) ||
        (*jni)->GetArrayLength(jni, offsets) != count ||
        image_flash_bytes < 2 * MIB || (image_flash_bytes & (image_flash_bytes - 1)) != 0 ||
        // The loader library can't change an ESP8266's speed.
        (legacy ? upload_baud != CONNECT_BAUD : upload_baud < CONNECT_BAUD)) {
        return (*jni)->NewStringUTF(jni, "The native loader received an invalid image plan.");
    }
    uint16_t min_revision = 0;
    uint16_t max_revision = UINT16_MAX;
    (*jni)->GetIntArrayRegion(jni, offsets, 0, count, addresses);
    if ((*jni)->ExceptionCheck(jni)) return NULL;
    for (int index = 0; index < count; ++index) {
        jbyteArray image = (*jni)->GetObjectArrayElement(jni, images, index);
        if ((*jni)->ExceptionCheck(jni)) return NULL;
        if (image == NULL) return (*jni)->NewStringUTF(jni, "A firmware image is missing.");
        lengths[index] = (*jni)->GetArrayLength(jni, image);
        if (addresses[index] != expected[index] || lengths[index] <= 0 ||
            lengths[index] > limits[index] || lengths[index] % 4 != 0) {
            return (*jni)->NewStringUTF(jni, "The native loader refused the image ranges.");
        }
        if (index == 0 || index == count - 1) {
            jbyte header[19];
            if (lengths[index] < (jint)sizeof(header)) {
                return (*jni)->NewStringUTF(jni, "The firmware image header is incomplete.");
            }
            (*jni)->GetByteArrayRegion(jni, image, 0, sizeof(header), header);
            if ((*jni)->ExceptionCheck(jni)) return NULL;
            int header_chip = (uint8_t)header[12] | (uint8_t)header[13] << 8;
            if ((uint8_t)header[0] != 0xe9 || (!legacy && header_chip != expected_id)) {
                return (*jni)->NewStringUTF(jni, "The firmware image is for a different chip.");
            }
            min_revision = (uint16_t)((uint8_t)header[15] | (uint8_t)header[16] << 8);
            max_revision = (uint16_t)((uint8_t)header[17] | (uint8_t)header[18] << 8);
            // Arduino-ESP32's generic P4 SDK is built for v3.00+ silicon; the app's images for it name no range.
            if (chip == ESP32P4_CHIP && max_revision == UINT16_MAX) min_revision = 300;
        }
        (*jni)->DeleteLocalRef(jni, image);
    }

    android_port_t port = {.base = {.ops = &ops}, .jni = jni, .transport = transport,
        .transfer = transfer, .read = read, .write = write, .set_baud = change_baud, .reset = reset,
        .expected_chip = chip, .min_revision = min_revision, .max_revision = max_revision};
    esp_loader_t loader = {0};
    esp_loader_connect_args_t args = {.sync_timeout = 250, .trials = 6};
    const char *phase = "Connecting to the bootloader failed";
    char image_phase[96];
    const char *failure = NULL;
    esp_loader_error_t result = esp_loader_init_serial(&loader, &port.base);
    if (result == ESP_LOADER_SUCCESS) {
        // Each attempt resets the board again; odd attempts hold IO0 longer for slow EN circuits.
        for (port.attempt = 0; port.attempt < CONNECT_ATTEMPTS; ++port.attempt) {
            result = esp_loader_connect_with_stub_provider(&loader, &args, board_stub, &port);
            if (result != ESP_LOADER_ERROR_TIMEOUT || (*jni)->ExceptionCheck(jni)) break;
        }
    }
    if ((*jni)->ExceptionCheck(jni)) goto done;
    if (result == ESP_LOADER_ERROR_TIMEOUT) {
        failure = "The board did not answer. Hold BOOT (FLASH), press and release EN (RST), release BOOT, "
            "then upload again.";
        goto done;
    }
    if (port.wrong_chip) {
        failure = "The detected chip differs from the selected board.";
        goto done;
    }
    if (chip == ESP32P4_CHIP && result == ESP_LOADER_ERROR_UNSUPPORTED_CHIP) {
        const bool old = port.revision < min_revision;
        const unsigned limit = old ? min_revision : max_revision;
        snprintf(image_phase, sizeof(image_phase), "This firmware needs ESP32-P4 silicon v%u.%02u or %s; the board has v%u.%02u.",
            limit / 100, limit % 100, old ? "newer" : "older", port.revision / 100u, port.revision % 100u);
        failure = image_phase;
        goto done;
    }
    if (result != ESP_LOADER_SUCCESS) goto done;

    phase = "Flash-size detection failed";
    uint32_t flash_size = 0;
    result = esp_loader_flash_detect_size(&loader, &flash_size);
    if (result != ESP_LOADER_SUCCESS) goto done;
    if (flash_size < (uint32_t)image_flash_bytes) {
        failure = "The board's flash is smaller than this firmware's flash layout.";
        goto done;
    }
    if (upload_baud != CONNECT_BAUD) {
        phase = "Could not switch to the upload baud rate";
        result = esp_loader_change_transmission_rate(&loader, (uint32_t)upload_baud);
        if (result != ESP_LOADER_SUCCESS) goto done;
    }
    (*jni)->CallVoidMethod(jni, transport, before_write);
    if ((*jni)->ExceptionCheck(jni)) goto done;

    for (int index = 0; index < count; ++index) {
        jbyteArray image = (*jni)->GetObjectArrayElement(jni, images, index);
        if ((*jni)->ExceptionCheck(jni)) goto done;
        esp_loader_flash_cfg_t config = {.offset = (uint32_t)addresses[index],
            .image_size = (uint32_t)lengths[index], .block_size = BLOCK_SIZE, .skip_verify = false};
        snprintf(image_phase, sizeof(image_phase), "Write at 0x%05x failed", (unsigned)addresses[index]);
        phase = image_phase;
        result = esp_loader_flash_start(&loader, &config);
        for (jint written = 0; result == ESP_LOADER_SUCCESS && written < lengths[index];) {
            uint8_t block[BLOCK_SIZE];
            jint size = lengths[index] - written;
            if (size > BLOCK_SIZE) size = BLOCK_SIZE;
            (*jni)->GetByteArrayRegion(jni, image, written, size, (jbyte *)block);
            if ((*jni)->ExceptionCheck(jni)) goto done;
            result = esp_loader_flash_write(&loader, &config, block, (uint32_t)size);
            written += size;
            if (result == ESP_LOADER_SUCCESS && (written % (16 * BLOCK_SIZE) == 0 || written == lengths[index])) {
                (*jni)->CallVoidMethod(jni, transport, progress, (jint)index, written, JNI_FALSE);
                if ((*jni)->ExceptionCheck(jni)) goto done;
            }
        }
        (*jni)->DeleteLocalRef(jni, image);
        if (result != ESP_LOADER_SUCCESS) goto done;
        snprintf(image_phase, sizeof(image_phase), "Verification at 0x%05x failed", (unsigned)addresses[index]);
        result = esp_loader_flash_finish(&loader, &config);
        if (result != ESP_LOADER_SUCCESS) goto done;
        (*jni)->CallVoidMethod(jni, transport, progress, (jint)index, lengths[index], JNI_TRUE);
        if ((*jni)->ExceptionCheck(jni)) goto done;
    }

done:
    esp_loader_deinit(&loader);
    if ((*jni)->ExceptionCheck(jni)) return NULL;
    if (failure != NULL) return (*jni)->NewStringUTF(jni, failure);
    if (result == ESP_LOADER_SUCCESS) return NULL;
    char message[160];
    snprintf(message, sizeof(message), "%s (%s).", phase, reason(result));
    return (*jni)->NewStringUTF(jni, message);
}
