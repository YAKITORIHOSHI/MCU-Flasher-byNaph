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
#define FLASH_BYTES (4 * 1024 * 1024)

typedef struct {
    esp_loader_port_t base;
    JNIEnv *jni;
    jobject transport;
    jbyteArray transfer;
    jmethodID read;
    jmethodID write;
    jmethodID set_baud;
    uint64_t deadline;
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

// The user sets BOOT/EN. Keep USB-UART modem lines inactive during the session.
static void manual_bootloader(esp_loader_port_t *base) {
    (void)base;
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
    .enter_bootloader = manual_bootloader,
    .start_timer = start_timer,
    .remaining_time = remaining_time,
    .delay_ms = delay_ms,
    .write = serial_write,
    .read = serial_read,
    .change_transmission_rate = set_baud,
};

static const esp_stub_t *esp32_stub(esp_loader_t *loader, target_chip_t chip, void *context) {
    (void)loader;
    android_port_t *port = context;
    port->wrong_chip = chip != ESP32_CHIP;
    return port->wrong_chip ? NULL : &esp_stub_esp32;
}

static const char *reason(esp_loader_error_t error) {
    switch (error) {
        case ESP_LOADER_ERROR_TIMEOUT: return "the ESP32 did not respond before the deadline";
        case ESP_LOADER_ERROR_INVALID_MD5: return "the device MD5 does not match";
        case ESP_LOADER_ERROR_UNSUPPORTED_CHIP: return "the chip or flash ID is unsupported";
        case ESP_LOADER_ERROR_INVALID_TARGET: return "the loader could not identify the chip";
        default: return "the ESP32 rejected the operation";
    }
}

JNIEXPORT jstring JNICALL
Java_com_platformio_mcuflasher_EspSerialTransport_runNative(
    JNIEnv *jni, jobject transport, jobjectArray images, jintArray offsets, jint upload_baud) {
    if ((*jni)->ExceptionCheck(jni)) return NULL;
    jclass type = (*jni)->GetObjectClass(jni, transport);
    if (type == NULL) return NULL;
    jmethodID read = (*jni)->GetMethodID(jni, type, "readBytes", "([BII)Z");
    if (read == NULL) return NULL;
    jmethodID write = (*jni)->GetMethodID(jni, type, "writeBytes", "([BII)V");
    if (write == NULL) return NULL;
    jmethodID change_baud = (*jni)->GetMethodID(jni, type, "setBaudRate", "(I)V");
    if (change_baud == NULL) return NULL;
    jmethodID before_write = (*jni)->GetMethodID(jni, type, "beforeWrite", "()V");
    if (before_write == NULL) return NULL;
    jmethodID progress = (*jni)->GetMethodID(jni, type, "imageProgress", "(IIZ)V");
    if (progress == NULL) return NULL;
    jbyteArray transfer = (*jni)->NewByteArray(jni, TRANSFER_SIZE);
    if (transfer == NULL) return NULL;

    jsize count = (*jni)->GetArrayLength(jni, images);
    jint addresses[IMAGE_COUNT] = {0};
    jint lengths[IMAGE_COUNT] = {0};
    static const jint expected[] = {0x1000, 0x8000, 0xe000, 0x10000};
    static const jint limits[] = {0x7000, 0x1000, 0x2000, 0x140000};
    if (count != IMAGE_COUNT || (*jni)->GetArrayLength(jni, offsets) != count || upload_baud < 460800) {
        return (*jni)->NewStringUTF(jni, "The native loader received an invalid image plan.");
    }
    (*jni)->GetIntArrayRegion(jni, offsets, 0, count, addresses);
    if ((*jni)->ExceptionCheck(jni)) return NULL;
    for (int index = 0; index < count; ++index) {
        jbyteArray image = (*jni)->GetObjectArrayElement(jni, images, index);
        if ((*jni)->ExceptionCheck(jni)) return NULL;
        if (image == NULL) return (*jni)->NewStringUTF(jni, "A firmware image is missing.");
        lengths[index] = (*jni)->GetArrayLength(jni, image);
        (*jni)->DeleteLocalRef(jni, image);
        if (addresses[index] != expected[index] || lengths[index] <= 0 ||
            lengths[index] > limits[index] || lengths[index] % 4 != 0) {
            return (*jni)->NewStringUTF(jni, "The native loader refused the image ranges.");
        }
    }

    android_port_t port = {.base = {.ops = &ops}, .jni = jni, .transport = transport,
        .transfer = transfer, .read = read, .write = write, .set_baud = change_baud};
    esp_loader_t loader = {0};
    esp_loader_connect_args_t args = {.sync_timeout = 250, .trials = 6};
    const char *phase = "Enter download mode and retry";
    char image_phase[64];
    const char *failure = NULL;
    esp_loader_error_t result = esp_loader_init_serial(&loader, &port.base);
    if (result == ESP_LOADER_SUCCESS) result = esp_loader_connect_with_stub_provider(&loader, &args, esp32_stub, &port);
    if (port.wrong_chip) {
        failure = "The detected chip is outside the ESP32 Dev Module profile.";
        goto done;
    }
    if (result != ESP_LOADER_SUCCESS) goto done;

    phase = "Flash-size detection failed";
    uint32_t flash_size = 0;
    result = esp_loader_flash_detect_size(&loader, &flash_size);
    if (result != ESP_LOADER_SUCCESS) goto done;
    if (flash_size != FLASH_BYTES) {
        failure = "The device flash capacity differs from the required 4 MiB.";
        goto done;
    }
    phase = "Could not switch to the upload baud rate";
    result = esp_loader_change_transmission_rate(&loader, (uint32_t)upload_baud);
    if (result != ESP_LOADER_SUCCESS) goto done;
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
