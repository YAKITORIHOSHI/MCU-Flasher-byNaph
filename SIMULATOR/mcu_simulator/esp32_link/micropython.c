/* The same for the firmware of MicroPython, which build-micropython.sh compiles once for all its sketches. Its machine
 * module talks to the I2C and SPI drivers of ESP-IDF, so those calls come here. Its SoftI2C and SoftSPI would drive the
 * pins themselves, bit by bit, and nothing in the simulator reads those: they take the same way as the other two. */
#include "link.c"
#include "driver/i2c_master.h"
#include "driver/spi_master.h"
#include "py/mperrno.h"
#include "extmod/modmachine.h"
#include "drivers/bus/spi.h"

/* ---- I2C ---- */

static struct { i2c_master_bus_handle_t handle; int8_t sda, scl; } i2c_buses[SOC_I2C_NUM];
static struct { i2c_master_dev_handle_t handle; int8_t sda, scl; uint16_t address; } i2c_devices[8];

esp_err_t __real_i2c_new_master_bus(const i2c_master_bus_config_t *wanted, i2c_master_bus_handle_t *bus);
esp_err_t __wrap_i2c_new_master_bus(const i2c_master_bus_config_t *wanted, i2c_master_bus_handle_t *bus)
{
    esp_err_t error = link_start();
    if (error == ESP_OK) error = __real_i2c_new_master_bus(wanted, bus);
    for (int i = 0; error == ESP_OK && i < SOC_I2C_NUM; i++)
        if (!i2c_buses[i].handle) {
            i2c_buses[i].handle = *bus;
            i2c_buses[i].sda = wanted->sda_io_num;
            i2c_buses[i].scl = wanted->scl_io_num;
            break;
        }
    return error;
}

esp_err_t __real_i2c_del_master_bus(i2c_master_bus_handle_t bus);
esp_err_t __wrap_i2c_del_master_bus(i2c_master_bus_handle_t bus)
{
    for (int i = 0; i < SOC_I2C_NUM; i++)
        if (i2c_buses[i].handle == bus) i2c_buses[i].handle = NULL;
    return __real_i2c_del_master_bus(bus);
}

esp_err_t __real_i2c_master_bus_add_device(i2c_master_bus_handle_t bus, const i2c_device_config_t *wanted,
                                           i2c_master_dev_handle_t *device);
esp_err_t __wrap_i2c_master_bus_add_device(i2c_master_bus_handle_t bus, const i2c_device_config_t *wanted,
                                           i2c_master_dev_handle_t *device)
{
    int at = 0, from = 0;
    while (at < 8 && i2c_devices[at].handle) at++;
    while (from < SOC_I2C_NUM && i2c_buses[from].handle != bus) from++;
    NEED(at < 8 && from < SOC_I2C_NUM, ESP_ERR_NO_MEM);
    esp_err_t error = __real_i2c_master_bus_add_device(bus, wanted, device);
    if (error == ESP_OK) {
        i2c_devices[at].handle = *device;
        i2c_devices[at].sda = i2c_buses[from].sda;
        i2c_devices[at].scl = i2c_buses[from].scl;
        i2c_devices[at].address = wanted->device_address;
    }
    return error;
}

static int i2c_device(i2c_master_dev_handle_t device)
{
    int at = 0;
    while (at < 8 && i2c_devices[at].handle != device) at++;
    return at;
}

esp_err_t __real_i2c_master_bus_rm_device(i2c_master_dev_handle_t device);
esp_err_t __wrap_i2c_master_bus_rm_device(i2c_master_dev_handle_t device)
{
    int at = i2c_device(device);
    if (at < 8) i2c_devices[at].handle = NULL;
    return __real_i2c_master_bus_rm_device(device);
}

esp_err_t __wrap_i2c_master_device_change_address(i2c_master_dev_handle_t device, uint16_t address, int timeout)
{
    int at = i2c_device(device);
    NEED(at < 8, ESP_ERR_INVALID_ARG);
    i2c_devices[at].address = address;
    return ESP_OK;
}

esp_err_t __wrap_i2c_master_transmit_receive(i2c_master_dev_handle_t device, const uint8_t *data, size_t size,
                                             uint8_t *into, size_t wanted, int timeout)
{
    int at = i2c_device(device);
    NEED(at < 8, ESP_ERR_INVALID_ARG);
    return i2c_talk(i2c_devices[at].sda, i2c_devices[at].scl, i2c_devices[at].address, data, size, into, wanted, NULL);
}

esp_err_t __wrap_i2c_master_transmit(i2c_master_dev_handle_t device, const uint8_t *data, size_t size, int timeout)
{
    return __wrap_i2c_master_transmit_receive(device, data, size, NULL, 0, timeout);
}

esp_err_t __wrap_i2c_master_receive(i2c_master_dev_handle_t device, uint8_t *into, size_t wanted, int timeout)
{
    return __wrap_i2c_master_transmit_receive(device, NULL, 0, into, wanted, timeout);
}

/* MicroPython only sends an address this way, to see who is there. */
esp_err_t __wrap_i2c_master_execute_defined_operations(i2c_master_dev_handle_t device, i2c_operation_job_t *unused,
                                                       size_t number, int timeout)
{
    return __wrap_i2c_master_transmit_receive(device, NULL, 0, NULL, 0, timeout);
}

/* micropython.patch puts this one in the place of SoftI2C's own transfer. */
int simulator_soft_i2c_transfer(mp_obj_base_t *self_in, uint16_t address, size_t number, mp_machine_i2c_buf_t *parts,
                                unsigned int flags)
{
    mp_machine_soft_i2c_obj_t *self = (mp_machine_soft_i2c_obj_t *)self_in;
    size_t first = !(flags & MP_MACHINE_I2C_FLAG_READ) ? number : flags & MP_MACHINE_I2C_FLAG_WRITE1 ? 1 : 0;
    size_t size = 0, wanted = 0;
    for (size_t i = 0; i < number; i++) *(i < first ? &size : &wanted) += parts[i].len;
    if (link_start() != ESP_OK) return -MP_ENOMEM;
    uint8_t *data = malloc(size + wanted + 1);
    if (!data) return -MP_ENOMEM;
    uint8_t *at = data;
    for (size_t i = 0; i < first; at += parts[i++].len) memcpy(at, parts[i].buf, parts[i].len);
    esp_err_t error = i2c_talk(self->sda, self->scl, address, data, size, at, wanted, NULL);
    for (size_t i = first; error == ESP_OK && i < number; at += parts[i++].len) memcpy(parts[i].buf, at, parts[i].len);
    free(data);
    return error == ESP_OK ? (int)size : error == ESP_ERR_TIMEOUT ? -MP_ETIMEDOUT : error == ESP_FAIL ? -MP_ENODEV : -MP_EINVAL;
}

/* ---- SPI ---- */

static struct { spi_device_handle_t handle; uint8_t host, mode; bool backwards; transaction_cb_t before, after; } spi_devices[8];
static struct { spi_device_handle_t device; spi_transaction_t *what; } spi_done[8]; /* not asked for yet */

static void spi_pins(const void *spi, int8_t sck, int8_t mosi, int8_t miso, uint8_t mode_wanted)
{
    spi_pin(spi, sck, mosi, miso);
    int bus = spi_bus(spi);
    if (bus == 4) return;
    spi_buses[bus].sck = sck;
    spi_buses[bus].mosi = mosi;
    spi_buses[bus].miso = miso;
    spi_buses[bus].mode = mode_wanted;
}

static void turn_bits(uint8_t *data, size_t length)
{
    for (size_t i = 0; i < length; i++) data[i] = (data[i] * 0x0202020202ULL & 0x010884422010ULL) % 1023;
}

/* A transfer, also with the lowest bit first, which the messages do not know. */
static void spi_move(const void *spi, const uint8_t *data, uint8_t *into, size_t length, bool backwards)
{
    uint8_t *turned = backwards && data ? malloc(length) : NULL;
    if (turned) {
        memcpy(turned, data, length);
        turn_bits(turned, length);
        data = turned;
    }
    spi_both(spi, data, into, length);
    if (backwards && into) turn_bits(into, length);
    free(turned);
}

#define HOST(number) ((const void *)(uintptr_t)((number) + 1))
#define SOFT ((const void *)16)

esp_err_t __real_spi_bus_initialize(spi_host_device_t host_id, const spi_bus_config_t *wanted, spi_dma_chan_t dma);
esp_err_t __wrap_spi_bus_initialize(spi_host_device_t host_id, const spi_bus_config_t *wanted, spi_dma_chan_t dma)
{
    esp_err_t error = __real_spi_bus_initialize(host_id, wanted, dma);
    if (error == ESP_OK) error = spi_starts();
    if (error == ESP_OK) spi_pins(HOST(host_id), wanted->sclk_io_num, wanted->mosi_io_num, wanted->miso_io_num, 0);
    return error;
}

esp_err_t __real_spi_bus_add_device(spi_host_device_t host_id, const spi_device_interface_config_t *wanted,
                                    spi_device_handle_t *device);
esp_err_t __wrap_spi_bus_add_device(spi_host_device_t host_id, const spi_device_interface_config_t *wanted,
                                    spi_device_handle_t *device)
{
    int at = 0;
    while (at < 8 && spi_devices[at].handle) at++;
    NEED(at < 8, ESP_ERR_NOT_FOUND);
    esp_err_t error = __real_spi_bus_add_device(host_id, wanted, device);
    if (error == ESP_OK) {
        spi_devices[at].handle = *device;
        spi_devices[at].host = host_id;
        spi_devices[at].mode = wanted->mode;
        spi_devices[at].backwards = wanted->flags & SPI_DEVICE_TXBIT_LSBFIRST;
        spi_devices[at].before = wanted->pre_cb;
        spi_devices[at].after = wanted->post_cb;
    }
    return error;
}

static int spi_device(spi_device_handle_t device)
{
    int at = 0;
    while (at < 8 && spi_devices[at].handle != device) at++;
    return at;
}

esp_err_t __real_spi_bus_remove_device(spi_device_handle_t device);
esp_err_t __wrap_spi_bus_remove_device(spi_device_handle_t device)
{
    int at = spi_device(device);
    if (at < 8) spi_devices[at].handle = NULL;
    return __real_spi_bus_remove_device(device);
}

esp_err_t __wrap_spi_device_transmit(spi_device_handle_t device, spi_transaction_t *what)
{
    int at = spi_device(device);
    NEED(at < 8, ESP_ERR_INVALID_ARG);
    int bus = spi_bus(HOST(spi_devices[at].host));
    NEED(bus < 4, ESP_ERR_INVALID_STATE);
    spi_buses[bus].mode = spi_devices[at].mode;
    if (spi_devices[at].before) spi_devices[at].before(what);
    size_t length = what->length ? what->length : what->rxlength;
    spi_move(HOST(spi_devices[at].host), what->flags & SPI_TRANS_USE_TXDATA ? what->tx_data : what->tx_buffer,
             what->flags & SPI_TRANS_USE_RXDATA ? what->rx_data : what->rx_buffer, (length + 7) / 8, spi_devices[at].backwards);
    if (spi_devices[at].after) spi_devices[at].after(what);
    return ESP_OK;
}

esp_err_t __wrap_spi_device_polling_transmit(spi_device_handle_t device, spi_transaction_t *what)
{
    return __wrap_spi_device_transmit(device, what);
}

esp_err_t __wrap_spi_device_queue_trans(spi_device_handle_t device, spi_transaction_t *what, TickType_t wait)
{
    int at = 0;
    while (at < 8 && spi_done[at].what) at++;
    NEED(at < 8, ESP_ERR_TIMEOUT);
    esp_err_t error = __wrap_spi_device_transmit(device, what);
    if (error == ESP_OK) {
        spi_done[at].device = device;
        spi_done[at].what = what;
    }
    return error;
}

esp_err_t __wrap_spi_device_get_trans_result(spi_device_handle_t device, spi_transaction_t **what, TickType_t wait)
{
    for (int at = 0; at < 8; at++)
        if (spi_done[at].what && spi_done[at].device == device) {
            *what = spi_done[at].what;
            for (; at < 7; at++) spi_done[at] = spi_done[at + 1];
            spi_done[7].what = NULL;
            return ESP_OK;
        }
    return ESP_ERR_TIMEOUT;
}

esp_err_t __wrap_spi_device_polling_start(spi_device_handle_t device, spi_transaction_t *what, TickType_t wait)
{
    return __wrap_spi_device_transmit(device, what);
}

esp_err_t __wrap_spi_device_polling_end(spi_device_handle_t device, TickType_t wait) { return ESP_OK; }

void __wrap_mp_soft_spi_transfer(void *self_in, size_t length, const uint8_t *data, uint8_t *into)
{
    mp_soft_spi_obj_t *self = self_in;
    if (!spi_told && spi_starts() != ESP_OK) return;
    spi_pins(SOFT, self->sck, self->mosi, self->miso, self->polarity << 1 | self->phase);
    spi_move(SOFT, data, into, length, self->firstbit == MICROPY_PY_MACHINE_SPI_LSB);
}

/* ---- The analog pins. An emulated chip has no calibration burnt in, so it gets one that fits the emulator. ---- */
#include "esp_adc/adc_cali_scheme.h"

#if CONFIG_IDF_TARGET_ESP32
esp_err_t __real_adc_cali_create_scheme_line_fitting(const adc_cali_line_fitting_config_t *wanted, adc_cali_handle_t *made);
esp_err_t __wrap_adc_cali_create_scheme_line_fitting(const adc_cali_line_fitting_config_t *wanted, adc_cali_handle_t *made)
{
    adc_cali_line_fitting_config_t with_reference = *wanted;
    if (!with_reference.default_vref) with_reference.default_vref = 1100;
    return __real_adc_cali_create_scheme_line_fitting(&with_reference, made);
}
#else
#include "adc_cali_interface.h"

/* What fills the range, in mV, for each attenuation: the same numbers as in esp32-gpio.patch. */
#if CONFIG_IDF_TARGET_ESP32S3
static const int adc_full_scale[4] = {950, 1250, 1750, 3100};
#else
static const int adc_full_scale[4] = {750, 1050, 1300, 2500};
#endif

static esp_err_t adc_millivolts(void *context, int raw, int *voltage)
{
    *voltage = (raw * *(const int *)context + 2047) / 4095;
    return ESP_OK;
}

esp_err_t __wrap_adc_cali_create_scheme_curve_fitting(const adc_cali_curve_fitting_config_t *wanted, adc_cali_handle_t *made)
{
    static adc_cali_scheme_t schemes[4];
    adc_cali_scheme_t *scheme = &schemes[wanted->atten & 3];
    scheme->raw_to_voltage = adc_millivolts;
    scheme->ctx = (void *)&adc_full_scale[wanted->atten & 3];
    *made = scheme;
    return ESP_OK;
}
#endif
