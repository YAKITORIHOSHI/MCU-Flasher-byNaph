/* MCU Simulator's radio, I2C, SPI and keypads for an emulated ESP32, ESP32-S3 or ESP32-C3.
 *
 * The emulator has the processor, but no radio and nothing on its buses. This file goes into each sketch that MCU
 * Simulator compiles for one, and the linker (--wrap, see sim/esp_link.py) sends the calls to those drivers here.
 * Everything above them is the real thing: the sketch, the Arduino libraries, lwIP, TLS and the Bluetooth host.
 * The firmware of MicroPython has it too, through micropython.c beside it.
 *
 * Messages travel as frames of the emulator's network device to sim/esp_link.py, which must agree on every number
 * here. Its registers are those of Espressif's esp_eth driver for the same device (openeth). It never runs on a real chip.
 */
#include <stdlib.h>
#include <string.h>
#include "sdkconfig.h"
#include "esp_attr.h"
#include "esp_err.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_mac.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "esp_private/wifi.h"
#include "esp_bt.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "adc_cali_interface.h"
#include "driver/gpio.h"
#include "esp_adc/adc_cali_scheme.h"
#include "soc/gpio_reg.h"
#include "soc/soc_caps.h"
#ifdef ARDUINO
#include "esp32-hal-i2c.h"
#include "esp32-hal-spi.h"
#endif

#if CONFIG_IDF_TARGET_ESP32
#define BASE 0x3ff69000
#else
#define BASE 0x600cd000
#endif
#define REG(offset) (*(volatile uint32_t *)(BASE + (offset)))
#define MODER REG(0x00)
#define PACKETLEN REG(0x18)
#define TX_BD_NUM REG(0x20)
#define MAC_ADDR0 REG(0x40)
#define MAC_ADDR1 REG(0x44)
#define DESC(number, word) REG(0x400 + 8 * (number) + 4 * (word)) /* one to send, then those to receive */
#define READY 0x8000u
#define WRAP 0x2000u

#define BUFFERS 10
#define BUFFER_SIZE 1600
#define HEADER 22 /* Ethernet's 14 bytes, then type, argument, length (2), frames taken, start (2), number */

enum { ACK, HELLO, FRAME, SCAN, JOIN, LEAVE, AP, STATION, SIGNAL, HCI, BLUETOOTH, I2C, SPI, CONTACTS };

static SemaphoreHandle_t sending, receiving, i2c_turn;
static uint8_t *out, *in[BUFFERS];
static int next_in;
static uint8_t taken, told; /* frames received, and how many of them the simulator knows about */
static uint16_t start; /* a number for this start of the sketch, so that older frames are recognized */

/* A restarted sketch must not receive into the memory of the one before it. */
static void __attribute__((constructor)) link_off(void) { MODER = 0; }

static void send_frame(uint8_t type, uint8_t argument, const void *data, size_t length)
{
    if (!out || length > BUFFER_SIZE - HEADER) return;
    xSemaphoreTakeRecursive(sending, portMAX_DELAY);
    out[14] = type;
    out[15] = argument;
    out[16] = length;
    out[17] = length >> 8;
    out[18] = told = taken;
    memcpy(out + 19, &start, 2);
    if (length) memcpy(out + HEADER, data, length);
    DESC(0, 1) = (uint32_t)out;
    DESC(0, 0) = (uint32_t)(HEADER + length) << 16 | READY | WRAP;
    while (DESC(0, 0) & READY) { }
    xSemaphoreGiveRecursive(sending);
}

static bool received(uint8_t type, uint8_t argument, uint8_t *data, size_t length);
static void send_spi(void);

/* Take what arrived. A message that finds no memory stays where it is, and the simulator waits with the next ones. */
static void receive(void)
{
    xSemaphoreTakeRecursive(receiving, portMAX_DELAY);
    while (!(DESC(1 + next_in, 0) & READY)) {
        uint8_t *frame = in[next_in];
        size_t length = frame[16] | frame[17] << 8;
        bool ours = !memcmp(frame + 19, &start, 2) && length <= BUFFER_SIZE - HEADER;
        if (ours && !received(frame[14], frame[15], frame + HEADER, length)) break;
        if (ours) taken = frame[21];
        DESC(1 + next_in, 0) = READY | (next_in == BUFFERS - 1 ? WRAP : 0);
        next_in = (next_in + 1) % BUFFERS;
    }
    xSemaphoreGiveRecursive(receiving);
    if (taken != told) send_frame(ACK, 0, NULL, 0);
}

static void link_task(void *unused)
{
    for (;;) {
        send_spi();
        receive();
        vTaskDelay(1);
    }
}

static esp_err_t link_start(void)
{
    if (out) return ESP_OK;
    uint8_t *memory = heap_caps_calloc(BUFFERS + 1, BUFFER_SIZE, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    sending = xSemaphoreCreateRecursiveMutex();
    receiving = xSemaphoreCreateRecursiveMutex();
    i2c_turn = xSemaphoreCreateMutex();
    if (!memory || !sending || !receiving || !i2c_turn) return ESP_ERR_NO_MEM;
    MODER = 0;
    PACKETLEN = BUFFER_SIZE;
    TX_BD_NUM = 1;
    for (int i = 0; i < BUFFERS; i++) {
        in[i] = memory + (i + 1) * BUFFER_SIZE;
        DESC(1 + i, 1) = (uint32_t)in[i];
        DESC(1 + i, 0) = READY | (i == BUFFERS - 1 ? WRAP : 0);
    }
    memcpy(memory, "\2SIM\0\1\2SIM\0\2\x88\xb5", 14);
    start = esp_random();
    out = memory;
    MODER = 0x23; /* receive, send, every address */
    esp_register_shutdown_handler(link_off);
    uint8_t buffers = BUFFERS;
    send_frame(HELLO, 0, &buffers, 1);
    return xTaskCreatePinnedToCore(link_task, "sim_link", 4096, NULL, configMAX_PRIORITIES - 4, NULL, 0) == pdPASS
        ? ESP_OK : ESP_ERR_NO_MEM;
}

/* ---- Pins that a key joins ----
 * The simulator hears of a pin some milliseconds after the sketch has set it. That is too late for a keypad, whose rows a
 * sketch reads a microsecond after it has set a column. So it tells which pins of this board a key or a switch joins
 * now, and a read of one that another one drives is answered here. */

/* No board has this pin. It reads HIGH where pins can meet, so that no other sketch pays for the link. */
#if CONFIG_IDF_TARGET_ESP32C3
#define CONTACTS_PIN 16
#else
#define CONTACTS_PIN 24
#endif
#define GROUP 9 /* the pins as bits, and the level that they rest at while none of them drives: 0, 1, or 2 for neither */

static uint8_t groups[2][24 * GROUP]; /* the ones to use, and room for the next message */
static volatile uint8_t group_count[2], group_set;
static volatile bool contacts_told;

static void contacts_received(const uint8_t *data, size_t length)
{
    int next = !group_set;
    if (length > sizeof groups[0]) length = sizeof groups[0];
    memcpy(groups[next], data, length);
    group_count[next] = length / GROUP;
    group_set = next;
    contacts_told = true;
}

static uint64_t IRAM_ATTR pin_bits(uint32_t low, uint32_t high) { return (uint64_t)high << 32 | low; }

/* What the pins of a group make of each other: 0 or 1, or -1 when none of them drives the others. */
static int IRAM_ATTR group_level(uint64_t pins)
{
#ifdef GPIO_ENABLE1_REG
    uint64_t driving = pins & pin_bits(REG_READ(GPIO_ENABLE_REG), REG_READ(GPIO_ENABLE1_REG));
    uint64_t high = driving ? driving & pin_bits(REG_READ(GPIO_OUT_REG), REG_READ(GPIO_OUT1_REG)) : 0;
#else
    uint64_t driving = pins & REG_READ(GPIO_ENABLE_REG);
    uint64_t high = driving ? driving & REG_READ(GPIO_OUT_REG) : 0;
#endif
    if (driving & ~high) return 0;
    for (int pin = 0; high; pin++, high >>= 1) /* an open drain lets go when it is HIGH */
        if ((high & 1) && !(REG_READ(GPIO_PIN0_REG + 4 * pin) & GPIO_PIN0_PAD_DRIVER)) return 1;
    return -1;
}

int __real_gpio_get_level(gpio_num_t pin);
int IRAM_ATTR __wrap_gpio_get_level(gpio_num_t pin)
{
    if (!out && (REG_READ(GPIO_IN_REG) >> CONTACTS_PIN & 1) && xPortCanYield() && link_start() == ESP_OK)
        for (TickType_t start_tick = xTaskGetTickCount(); !contacts_told && xTaskGetTickCount() - start_tick < pdMS_TO_TICKS(1000);) {
            receive();
            taskYIELD();
        }
    int set = group_set;
    for (int i = 0; i < group_count[set]; i++) {
        uint64_t pins;
        for (int byte = 0; byte < 8; byte++) ((uint8_t *)&pins)[byte] = groups[set][i * GROUP + byte];
        if (!(pins >> pin & 1)) continue;
        int level = group_level(pins), rest = groups[set][i * GROUP + 8];
        if (level < 0 && rest < 2) level = rest;
        if (level >= 0) return level;
        break;
    }
    return __real_gpio_get_level(pin);
}

/* ---- The analog pins ----
 * An emulated chip has no calibration burnt in, so it gets the one that the emulator measures by. */

/* What fills the range, in mV, for each attenuation: the same numbers as in esp32-gpio.patch. */
#if CONFIG_IDF_TARGET_ESP32
static const int adc_full_scale[4] = {950, 1250, 1750, 2450};
#elif CONFIG_IDF_TARGET_ESP32S3
static const int adc_full_scale[4] = {950, 1250, 1750, 3100};
#else
static const int adc_full_scale[4] = {750, 1050, 1300, 2500};
#endif

static esp_err_t adc_millivolts(void *context, int raw, int *voltage)
{
    *voltage = (raw * *(const int *)context + 2047) / 4095;
    return ESP_OK;
}

static esp_err_t adc_calibration(int attenuation, adc_cali_handle_t *made)
{
    adc_cali_scheme_t *scheme = calloc(1, sizeof *scheme);
    int *full = malloc(sizeof *full); /* two pieces, because the driver frees both */
    if (!scheme || !full) return ESP_ERR_NO_MEM;
    *full = adc_full_scale[attenuation & 3];
    scheme->raw_to_voltage = adc_millivolts;
    scheme->ctx = full;
    *made = scheme;
    return ESP_OK;
}

#if ADC_CALI_SCHEME_LINE_FITTING_SUPPORTED
esp_err_t __wrap_adc_cali_create_scheme_line_fitting(const adc_cali_line_fitting_config_t *wanted, adc_cali_handle_t *made)
{
    return adc_calibration(wanted->atten, made);
}
#else
esp_err_t __wrap_adc_cali_create_scheme_curve_fitting(const adc_cali_curve_fitting_config_t *wanted, adc_cali_handle_t *made)
{
    return adc_calibration(wanted->atten, made);
}
#endif

/* ---- Addresses. The simulator gives each board its own, in the network device. ---- */

esp_err_t __wrap_esp_efuse_mac_get_default(uint8_t *mac)
{
    uint32_t high = MAC_ADDR1, low = MAC_ADDR0;
    uint8_t address[6] = {high >> 8, high, low >> 24, low >> 16, low >> 8, low};
    memcpy(mac, address, 6);
    return ESP_OK;
}

esp_err_t __real_esp_read_mac(uint8_t *mac, esp_mac_type_t type);
esp_err_t __wrap_esp_read_mac(uint8_t *mac, esp_mac_type_t type)
{
    if (!mac || type > ESP_MAC_ETH) return __real_esp_read_mac(mac, type);
    __wrap_esp_efuse_mac_get_default(mac);
    mac[5] += type; /* station, access point, Bluetooth, Ethernet: a chip's own order */
    return ESP_OK;
}

/* ---- WiFi ---- */

static bool ready, started, joined;
static wifi_mode_t mode, running; /* what the sketch asked for, and which interfaces are up */
static wifi_config_t config[2];
static uint8_t macs[2][6];
static wifi_rxcb_t on_frame[2];
static wifi_ap_record_t access_point; /* the one this board joined */
static uint16_t association;
static wifi_ap_record_t *found;
static uint16_t found_count, found_next;
static uint8_t scan_id;
static bool scanning;
static SemaphoreHandle_t scan_done;
static wifi_sta_list_t stations;
static wifi_ps_type_t power_save = WIFI_PS_MIN_MODEM;
static int8_t power = 78;
static uint8_t protocols[2] = {7, 7}, own_channel = 1;
static wifi_bandwidth_t bandwidths[2] = {WIFI_BW_HT40, WIFI_BW_HT40};
static wifi_country_t country = {.cc = "01", .schan = 1, .nchan = 11, .policy = WIFI_COUNTRY_POLICY_AUTO};

static void post(int32_t event, const void *data, size_t size)
{
    esp_event_post(WIFI_EVENT, event, data, size, pdMS_TO_TICKS(1000));
}

static void left(uint8_t reason)
{
    wifi_event_sta_disconnected_t event = {.reason = reason, .rssi = access_point.rssi};
    event.ssid_len = strnlen((char *)config[WIFI_IF_STA].sta.ssid, 32);
    memcpy(event.ssid, config[WIFI_IF_STA].sta.ssid, event.ssid_len);
    memcpy(event.bssid, access_point.bssid, 6);
    joined = false;
    post(WIFI_EVENT_STA_DISCONNECTED, &event, sizeof event);
}

/* A network name and a password as they are sent: their lengths, then their bytes. */
static uint8_t *pack(uint8_t *to, const uint8_t *text, size_t length)
{
    *to++ = length;
    memcpy(to, text, length);
    return to + length;
}

static void announce_ap(bool on)
{
    uint8_t message[128], *end = message;
    wifi_ap_config_t *ap = &config[WIFI_IF_AP].ap;
    size_t name = ap->ssid_len ? ap->ssid_len : strnlen((char *)ap->ssid, 32);
    if (ap->channel) own_channel = ap->channel;
    memcpy(end, macs[WIFI_IF_AP], 6);
    end += 6;
    *end++ = own_channel;
    *end++ = ap->ssid_hidden;
    *end++ = ap->max_connection;
    end = pack(end, ap->ssid, name > 32 ? 32 : name);
    end = pack(end, ap->password, ap->authmode == WIFI_AUTH_OPEN ? 0 : strnlen((char *)ap->password, 64));
    send_frame(AP, on, message, end - message);
}

/* Bring the interfaces of the wanted mode up and the others down. */
static void change_interfaces(wifi_mode_t wanted)
{
    wifi_mode_t before = running;
    running = wanted;
    if ((before & WIFI_MODE_STA) && !(wanted & WIFI_MODE_STA)) {
        send_frame(LEAVE, 0, NULL, 0);
        if (joined) left(WIFI_REASON_ASSOC_LEAVE);
        post(WIFI_EVENT_STA_STOP, NULL, 0);
    }
    if ((before & WIFI_MODE_AP) && !(wanted & WIFI_MODE_AP)) {
        announce_ap(false);
        stations.num = 0;
        post(WIFI_EVENT_AP_STOP, NULL, 0);
    }
    if (!(before & WIFI_MODE_STA) && (wanted & WIFI_MODE_STA)) post(WIFI_EVENT_STA_START, NULL, 0);
    if (!(before & WIFI_MODE_AP) && (wanted & WIFI_MODE_AP)) {
        announce_ap(true);
        post(WIFI_EVENT_AP_START, NULL, 0);
    }
}

esp_err_t __wrap_esp_wifi_init(const wifi_init_config_t *unused)
{
    esp_err_t error = link_start();
    if (error == ESP_OK && !ready) {
        ready = true;
        mode = WIFI_MODE_STA;
        if (!scan_done) scan_done = xSemaphoreCreateBinary();
        __wrap_esp_read_mac(macs[WIFI_IF_STA], ESP_MAC_WIFI_STA);
        __wrap_esp_read_mac(macs[WIFI_IF_AP], ESP_MAC_WIFI_SOFTAP);
    }
    return error;
}

#define NEED(condition, error) if (!(condition)) return error
#define NEED_READY NEED(ready, ESP_ERR_WIFI_NOT_INIT)
#define NEED_INTERFACE NEED_READY; NEED((unsigned)ifx < 2, ESP_ERR_WIFI_IF)

esp_err_t __wrap_esp_wifi_stop(void)
{
    NEED_READY;
    if (started) change_interfaces(WIFI_MODE_NULL);
    started = false;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_deinit(void)
{
    __wrap_esp_wifi_stop();
    ready = false;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_start(void)
{
    NEED_READY;
    if (!started) change_interfaces(mode);
    started = true;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_set_mode(wifi_mode_t wanted)
{
    NEED_READY;
    NEED(wanted <= WIFI_MODE_APSTA, ESP_ERR_INVALID_ARG);
    mode = wanted;
    if (started) change_interfaces(mode);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_get_mode(wifi_mode_t *now)
{
    NEED_READY;
    *now = mode;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_restore(void)
{
    NEED_READY;
    memset(config, 0, sizeof config);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_set_config(wifi_interface_t ifx, wifi_config_t *wanted)
{
    NEED_INTERFACE;
    NEED(mode & (1 << ifx), ESP_ERR_WIFI_MODE);
    config[ifx] = *wanted;
    if (ifx == WIFI_IF_AP && (running & WIFI_MODE_AP)) announce_ap(true);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_get_config(wifi_interface_t ifx, wifi_config_t *now)
{
    NEED_INTERFACE;
    *now = config[ifx];
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_connect(void)
{
    NEED_READY;
    NEED(started, ESP_ERR_WIFI_NOT_STARTED);
    NEED(running & WIFI_MODE_STA, ESP_ERR_WIFI_MODE);
    wifi_sta_config_t *sta = &config[WIFI_IF_STA].sta;
    size_t name = strnlen((char *)sta->ssid, 32);
    NEED(name, ESP_ERR_WIFI_SSID);
    uint8_t message[128], *end = message;
    memcpy(end, macs[WIFI_IF_STA], 6);
    end += 6;
    *end++ = sta->bssid_set;
    memcpy(end, sta->bssid, 6);
    end = pack(end + 6, sta->ssid, name);
    end = pack(end, sta->password, strnlen((char *)sta->password, 64));
    send_frame(JOIN, 0, message, end - message);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_disconnect(void)
{
    NEED_READY;
    NEED(started, ESP_ERR_WIFI_NOT_STARTED);
    send_frame(LEAVE, 0, NULL, 0);
    if (joined) left(WIFI_REASON_ASSOC_LEAVE);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_scan_start(const wifi_scan_config_t *wanted, bool block)
{
    NEED_READY;
    NEED(started, ESP_ERR_WIFI_NOT_STARTED);
    NEED(running & WIFI_MODE_STA, ESP_ERR_WIFI_MODE);
    uint8_t message[40] = {wanted ? wanted->channel : 0, wanted ? wanted->show_hidden : 0}, *end = message + 2;
    const uint8_t *name = wanted ? wanted->ssid : NULL;
    end = pack(end, name, name ? strnlen((char *)name, 32) : 0);
    scanning = true;
    xSemaphoreTake(scan_done, 0);
    send_frame(SCAN, 0, message, end - message);
    if (block) xSemaphoreTake(scan_done, pdMS_TO_TICKS(15000));
    return ESP_OK;
}

static void forget_scan(void)
{
    free(found);
    found = NULL;
    found_count = found_next = 0;
}

esp_err_t __wrap_esp_wifi_scan_stop(void)
{
    scanning = false;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_scan_get_ap_num(uint16_t *number)
{
    NEED_READY;
    *number = found_count;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_scan_get_ap_records(uint16_t *number, wifi_ap_record_t *records)
{
    NEED_READY;
    if (*number > found_count) *number = found_count;
    if (*number) memcpy(records, found, *number * sizeof *records);
    forget_scan();
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_scan_get_ap_record(wifi_ap_record_t *record)
{
    NEED_READY;
    NEED(found_next < found_count, ESP_FAIL);
    *record = found[found_next++];
    if (found_next == found_count) forget_scan();
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_clear_ap_list(void)
{
    forget_scan();
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_sta_get_ap_info(wifi_ap_record_t *info)
{
    NEED_READY;
    NEED(joined, ESP_ERR_WIFI_NOT_CONNECT);
    *info = access_point;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_sta_get_rssi(int *rssi)
{
    NEED(joined, ESP_FAIL);
    *rssi = access_point.rssi;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_sta_get_aid(uint16_t *aid)
{
    *aid = joined ? association : 0;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_ap_get_sta_list(wifi_sta_list_t *list)
{
    NEED_READY;
    *list = stations;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_ap_get_sta_aid(const uint8_t mac[6], uint16_t *aid)
{
    for (int i = 0; i < stations.num; i++)
        if (!memcmp(stations.sta[i].mac, mac, 6)) {
            *aid = i + 1;
            return ESP_OK;
        }
    return ESP_ERR_NOT_FOUND;
}

esp_err_t __wrap_esp_wifi_deauth_sta(uint16_t aid)
{
    if (aid == 0) send_frame(STATION, 0, NULL, 0);
    else if (aid <= stations.num) send_frame(STATION, 0, stations.sta[aid - 1].mac, 6);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_get_mac(wifi_interface_t ifx, uint8_t mac[6])
{
    NEED_INTERFACE;
    memcpy(mac, macs[ifx], 6);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_set_mac(wifi_interface_t ifx, const uint8_t mac[6])
{
    NEED_INTERFACE;
    memcpy(macs[ifx], mac, 6);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_get_channel(uint8_t *primary, wifi_second_chan_t *second)
{
    NEED_READY;
    if (primary) *primary = joined ? access_point.primary : own_channel;
    if (second) *second = WIFI_SECOND_CHAN_NONE;
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_set_channel(uint8_t primary, wifi_second_chan_t second)
{
    NEED_READY;
    NEED(primary >= 1 && primary <= 14, ESP_ERR_INVALID_ARG);
    own_channel = primary;
    return ESP_OK;
}

/* A setting that only a real radio acts on: it is kept, and read back as it was set. */
#define KEEP(name, parameters, set, get_parameters, get) \
    esp_err_t __wrap_esp_wifi_set_##name parameters { NEED_READY; set; return ESP_OK; } \
    esp_err_t __wrap_esp_wifi_get_##name get_parameters { NEED_READY; get; return ESP_OK; }

KEEP(ps, (wifi_ps_type_t type), power_save = type, (wifi_ps_type_t *type), *type = power_save)
KEEP(max_tx_power, (int8_t value), power = value, (int8_t *value), *value = power)
KEEP(country, (const wifi_country_t *value), country = *value, (wifi_country_t *value), *value = country)
KEEP(protocol, (wifi_interface_t ifx, uint8_t value), NEED_INTERFACE; protocols[ifx] = value,
     (wifi_interface_t ifx, uint8_t *value), NEED_INTERFACE; *value = protocols[ifx])
KEEP(bandwidth, (wifi_interface_t ifx, wifi_bandwidth_t value), NEED_INTERFACE; bandwidths[ifx] = value,
     (wifi_interface_t ifx, wifi_bandwidth_t *value), NEED_INTERFACE; *value = bandwidths[ifx])

esp_err_t __wrap_esp_wifi_set_country_code(const char *code, bool unused)
{
    memcpy(country.cc, code, 2);
    return ESP_OK;
}

#define ACCEPT(name, parameters) esp_err_t __wrap_esp_wifi_##name parameters { return ESP_OK; }
ACCEPT(set_storage, (wifi_storage_t unused))
ACCEPT(set_ant_gpio, (const wifi_ant_gpio_config_t *unused))
ACCEPT(set_ant, (const wifi_ant_config_t *unused))
ACCEPT(set_inactive_time, (wifi_interface_t ifx, uint16_t seconds))
ACCEPT(internal_reg_netstack_buf_cb, (wifi_netstack_buf_ref_cb_t ref, wifi_netstack_buf_free_cb_t release))
ACCEPT(internal_set_sta_ip, (void))

esp_err_t __wrap_esp_wifi_internal_reg_rxcb(wifi_interface_t ifx, wifi_rxcb_t callback)
{
    NEED((unsigned)ifx < 2, ESP_ERR_WIFI_IF);
    on_frame[ifx] = callback;
    return ESP_OK;
}

void __wrap_esp_wifi_internal_free_rx_buffer(void *buffer) { free(buffer); }

int __wrap_esp_wifi_internal_tx(wifi_interface_t ifx, void *buffer, uint16_t length)
{
    NEED(ifx == WIFI_IF_AP ? running & WIFI_MODE_AP : joined, ESP_ERR_WIFI_NOT_CONNECT);
    send_frame(FRAME, ifx, buffer, length);
    return ESP_OK;
}

esp_err_t __wrap_esp_wifi_internal_tx_by_ref(wifi_interface_t ifx, void *buffer, size_t length, void *unused)
{
    return __wrap_esp_wifi_internal_tx(ifx, buffer, length);
}

/* A network as the simulator describes it: address (6), signal, channel, security, name length, name (32). */
static void read_network(wifi_ap_record_t *to, const uint8_t *data)
{
    memset(to, 0, sizeof *to);
    memcpy(to->bssid, data, 6);
    to->rssi = (int8_t)data[6];
    to->primary = data[7];
    to->authmode = data[8];
    to->pairwise_cipher = to->group_cipher = data[8] ? WIFI_CIPHER_TYPE_CCMP : WIFI_CIPHER_TYPE_NONE;
    to->phy_11b = to->phy_11g = to->phy_11n = 1;
    memcpy(to->ssid, data + 10, data[9] > 32 ? 32 : data[9]);
}
#define NETWORK 42

static bool wifi_received(uint8_t type, uint8_t argument, uint8_t *data, size_t length)
{
    if (type == FRAME && argument < 2 && on_frame[argument]) {
        void *copy = malloc(length);
        if (!copy) return false;
        memcpy(copy, data, length);
        on_frame[argument](copy, length, copy);
    } else if (type == SCAN && scanning) {
        forget_scan();
        found = calloc(argument ? argument : 1, sizeof *found);
        for (int i = 0; found && i < argument && (i + 1) * NETWORK <= length; i++, found_count++)
            read_network(&found[i], data + i * NETWORK);
        scanning = false;
        wifi_event_sta_scan_done_t event = {.number = found_count, .scan_id = scan_id++};
        xSemaphoreGive(scan_done);
        post(WIFI_EVENT_SCAN_DONE, &event, sizeof event);
    } else if (type == JOIN && (running & WIFI_MODE_STA)) {
        read_network(&access_point, data);
        association = argument;
        joined = true;
        wifi_event_sta_connected_t event = {.channel = access_point.primary, .authmode = access_point.authmode,
                                            .aid = argument, .ssid_len = data[9]};
        memcpy(event.ssid, access_point.ssid, 32);
        memcpy(event.bssid, access_point.bssid, 6);
        post(WIFI_EVENT_STA_CONNECTED, &event, sizeof event);
    } else if (type == LEAVE) {
        left(argument);
    } else if (type == SIGNAL) {
        access_point.rssi = (int8_t)argument;
    } else if (type == STATION && argument) {
        wifi_event_ap_staconnected_t event = {.aid = argument};
        memcpy(event.mac, data, 6);
        if (stations.num < ESP_WIFI_MAX_CONN_NUM) {
            wifi_sta_info_t *station = &stations.sta[stations.num++];
            memset(station, 0, sizeof *station);
            memcpy(station->mac, data, 6);
            station->rssi = (int8_t)data[6];
            station->phy_11n = 1;
        }
        post(WIFI_EVENT_AP_STACONNECTED, &event, sizeof event);
    } else if (type == STATION) {
        wifi_event_ap_stadisconnected_t event = {.reason = WIFI_REASON_ASSOC_LEAVE};
        memcpy(event.mac, data, 6);
        for (int i = 0; i < stations.num; i++)
            if (!memcmp(stations.sta[i].mac, data, 6)) {
                event.aid = i + 1;
                memmove(&stations.sta[i], &stations.sta[i + 1], (--stations.num - i) * sizeof stations.sta[0]);
                break;
            }
        post(WIFI_EVENT_AP_STADISCONNECTED, &event, sizeof event);
    }
    return true;
}

/* ---- Bluetooth. The host stack in the chip is real. Its commands go to the simulator's controller. ---- */

static esp_bt_controller_status_t bluetooth = ESP_BT_CONTROLLER_STATUS_IDLE;
static const esp_vhci_host_callback_t *host;

esp_err_t __wrap_esp_bt_controller_init(esp_bt_controller_config_t *unused)
{
    NEED(bluetooth == ESP_BT_CONTROLLER_STATUS_IDLE, ESP_ERR_INVALID_STATE);
    esp_err_t error = link_start();
    if (error == ESP_OK) bluetooth = ESP_BT_CONTROLLER_STATUS_INITED;
    return error;
}

esp_err_t __wrap_esp_bt_controller_enable(esp_bt_mode_t unused)
{
    NEED(bluetooth == ESP_BT_CONTROLLER_STATUS_INITED, ESP_ERR_INVALID_STATE);
    uint8_t mac[6];
    __wrap_esp_read_mac(mac, ESP_MAC_BT);
    bluetooth = ESP_BT_CONTROLLER_STATUS_ENABLED;
    send_frame(BLUETOOTH, 1, mac, 6);
    return ESP_OK;
}

esp_err_t __wrap_esp_bt_controller_disable(void)
{
    NEED(bluetooth == ESP_BT_CONTROLLER_STATUS_ENABLED, ESP_ERR_INVALID_STATE);
    bluetooth = ESP_BT_CONTROLLER_STATUS_INITED;
    send_frame(BLUETOOTH, 0, NULL, 0);
    return ESP_OK;
}

esp_err_t __wrap_esp_bt_controller_deinit(void)
{
    NEED(bluetooth == ESP_BT_CONTROLLER_STATUS_INITED, ESP_ERR_INVALID_STATE);
    bluetooth = ESP_BT_CONTROLLER_STATUS_IDLE;
    return ESP_OK;
}

esp_bt_controller_status_t __wrap_esp_bt_controller_get_status(void) { return bluetooth; }

esp_err_t __wrap_esp_vhci_host_register_callback(const esp_vhci_host_callback_t *callback)
{
    host = callback;
    return ESP_OK;
}

bool __wrap_esp_vhci_host_check_send_available(void) { return bluetooth == ESP_BT_CONTROLLER_STATUS_ENABLED; }

void __wrap_esp_vhci_host_send_packet(uint8_t *data, uint16_t length)
{
    send_frame(HCI, 0, data, length);
    if (host && host->notify_host_send_available) host->notify_host_send_available(); /* it can take the next one */
}

esp_err_t __wrap_esp_ble_tx_power_set(esp_ble_power_type_t type, esp_power_level_t level) { return ESP_OK; }

esp_power_level_t __wrap_esp_ble_tx_power_get(esp_ble_power_type_t type) { return ESP_PWR_LVL_P3; }

/* ---- I2C. A transfer waits for the answer of the part. ---- */

#define I2C_ROOM 1400 /* what one message carries */
static volatile bool i2c_waits;
static uint8_t i2c_status, *i2c_into;
static size_t i2c_count;

/* Send bytes to an address and then read some. ``count`` tells how many came. A long text goes in several messages. */
static esp_err_t i2c_talk(int8_t sda, int8_t scl, uint16_t address, const uint8_t *data, size_t size, uint8_t *into,
                          size_t wanted, size_t *count)
{
    if (count) *count = 0;
    if (!out) return ESP_ERR_INVALID_STATE;
    if (wanted > I2C_ROOM) return ESP_ERR_INVALID_SIZE;
    uint8_t *message = malloc(6 + (size < I2C_ROOM ? size : I2C_ROOM));
    if (!message) return ESP_ERR_NO_MEM;
    message[0] = sda;
    message[1] = scl;
    message[2] = address;
    message[3] = address >> 8;
    message[4] = wanted;
    message[5] = wanted >> 8;
    xSemaphoreTake(i2c_turn, portMAX_DELAY);
    for (; size > I2C_ROOM; data += I2C_ROOM, size -= I2C_ROOM) {
        memcpy(message + 6, data, I2C_ROOM);
        send_frame(I2C, 1, message, 6 + I2C_ROOM); /* 1: more of it follows */
    }
    if (size) memcpy(message + 6, data, size);
    i2c_status = 1;
    i2c_into = into;
    i2c_count = wanted;
    i2c_waits = true;
    send_frame(I2C, 0, message, 6 + size);
    /* The computer can be busy for longer than the timeout of a real bus. */
    for (TickType_t start_tick = xTaskGetTickCount(); i2c_waits && xTaskGetTickCount() - start_tick < pdMS_TO_TICKS(1000);) {
        receive();
        taskYIELD();
    }
    bool lost = i2c_waits;
    i2c_waits = false;
    esp_err_t error = lost ? ESP_ERR_TIMEOUT : i2c_status ? ESP_FAIL : ESP_OK;
    if (count && error == ESP_OK) *count = i2c_count;
    xSemaphoreGive(i2c_turn);
    free(message);
    return error;
}

#ifdef ARDUINO
static int8_t i2c_pins[SOC_I2C_NUM][2];

esp_err_t __real_i2cInit(uint8_t bus, int8_t sda, int8_t scl, uint32_t frequency);
esp_err_t __wrap_i2cInit(uint8_t bus, int8_t sda, int8_t scl, uint32_t frequency)
{
    esp_err_t error = link_start();
    if (error == ESP_OK) error = __real_i2cInit(bus, sda, scl, frequency);
    if (error == ESP_OK) {
        i2c_pins[bus][0] = sda;
        i2c_pins[bus][1] = scl;
    }
    return error;
}

esp_err_t __wrap_i2cWriteReadNonStop(uint8_t bus, uint16_t address, const uint8_t *data, size_t size, uint8_t *into,
                                     size_t wanted, uint32_t unused, size_t *count)
{
    if (count) *count = 0;
    if (!i2cIsInit(bus)) return ESP_ERR_INVALID_STATE;
    return i2c_talk(i2c_pins[bus][0], i2c_pins[bus][1], address, data, size, into, wanted, count);
}

esp_err_t __wrap_i2cWrite(uint8_t bus, uint16_t address, const uint8_t *data, size_t size, uint32_t timeout)
{
    return __wrap_i2cWriteReadNonStop(bus, address, data, size, NULL, 0, timeout, NULL);
}

esp_err_t __wrap_i2cRead(uint8_t bus, uint16_t address, uint8_t *into, size_t size, uint32_t timeout, size_t *count)
{
    return __wrap_i2cWriteReadNonStop(bus, address, NULL, 0, into, size, timeout, count);
}
#endif

/* ---- SPI. The bytes collect here in runs, each with the levels that the output pins had meanwhile. A display gets
   tens of thousands of them for one picture, often one by one, so nothing here may cost much for each.

   A chip that answers, such as an SD card, is worth waiting for. The simulator tells at the start which pins select one.
   While such a pin is LOW, a sketch that reads gets the real answer, and with it what follows as long as it only sends
   ones. So a whole block of a card costs one question. ---- */

static struct { const void *spi; int8_t sck, mosi, miso, mode; } spi_buses[4]; /* the mode is -1 until it is read again */
static struct { int8_t sck, mosi; uint16_t length; uint32_t levels[2]; } spi_run; /* the head of the last run */
static uint8_t spi_frame[BUFFER_SIZE - 200]; /* a head and its bytes, for each run */
static size_t spi_used; /* what the runs before the last one take */
static uint8_t spi_mode;
static uint32_t spi_busy;
static uint32_t spi_readers[2]; /* the pins that select a chip with an answer */
static volatile bool spi_told, spi_waits; /* whether they are known, and whether an answer is still to come */
static bool spi_always; /* a chip with an answer has no such pin here */
static uint8_t *spi_into, spi_ahead[BUFFER_SIZE - 200];
static volatile size_t spi_count, spi_ahead_at, spi_ahead_end; /* the answers that are here already */

/* Taking a mutex costs the emulator more than sending a byte does. */
static bool spi_take(bool wait)
{
    for (int tries = 1; __atomic_exchange_n(&spi_busy, 1, __ATOMIC_ACQUIRE); tries++) {
        if (!wait) return false;
        if (!(tries % 2000)) vTaskDelay(1); /* its holder may need this core */
    }
    return true;
}

static void spi_give(void) { __atomic_store_n(&spi_busy, 0, __ATOMIC_RELEASE); }

static void end_run(void)
{
    if (!spi_run.length) return;
    memcpy(spi_frame + spi_used, &spi_run, sizeof spi_run);
    spi_used += sizeof spi_run + spi_run.length;
    spi_run.length = 0;
}

static void flush_spi(void)
{
    end_run();
    if (spi_used) send_frame(SPI, spi_mode, spi_frame, spi_used);
    spi_used = 0;
}

static void send_spi(void)
{
    if (!(spi_used || spi_run.length) || !spi_take(false)) return;
    flush_spi();
    spi_give();
}

static void spi_pin(const void *spi, int8_t sck, int8_t mosi, int8_t miso)
{
    for (int i = 0; i < 4; i++)
        if (spi_buses[i].spi == spi || !spi_buses[i].spi) {
            if (!spi_buses[i].spi) spi_buses[i].sck = spi_buses[i].mosi = spi_buses[i].miso = spi_buses[i].mode = -1;
            spi_buses[i].spi = spi;
            if (sck >= 0) spi_buses[i].sck = sck;
            if (mosi >= 0) spi_buses[i].mosi = mosi;
            if (miso >= 0) spi_buses[i].miso = miso;
            return;
        }
}

/* The link has to be there before the first byte, with the pins that select a chip with an answer. */
static esp_err_t spi_starts(void)
{
    esp_err_t error = link_start();
    if (error != ESP_OK) return error;
    for (TickType_t start_tick = xTaskGetTickCount(); !spi_told && xTaskGetTickCount() - start_tick < pdMS_TO_TICKS(1000);) {
        receive();
        taskYIELD();
    }
    return ESP_OK;
}

#ifdef ARDUINO
#define SPI_MODE_OF(spi) spiGetDataMode((spi_t *)(spi))

bool __real_spiAttachSCK(spi_t *spi, int8_t pin);
bool __wrap_spiAttachSCK(spi_t *spi, int8_t pin)
{
    if (!spi || !__real_spiAttachSCK(spi, pin)) return false;
    spi_pin(spi, pin, -1, -1);
    return spi_starts() == ESP_OK;
}

bool __real_spiAttachMISO(spi_t *spi, int8_t pin);
bool __wrap_spiAttachMISO(spi_t *spi, int8_t pin)
{
    if (!spi || !__real_spiAttachMISO(spi, pin)) return false;
    spi_pin(spi, -1, -1, pin);
    return true;
}

bool __real_spiAttachMOSI(spi_t *spi, int8_t pin);
bool __wrap_spiAttachMOSI(spi_t *spi, int8_t pin)
{
    if (!spi || !__real_spiAttachMOSI(spi, pin)) return false;
    spi_pin(spi, -1, pin, -1);
    return true;
}

static void spi_mode_changes(spi_t *spi)
{
    for (int i = 0; i < 4; i++)
        if (spi_buses[i].spi == spi) spi_buses[i].mode = -1;
}

void __real_spiSetDataMode(spi_t *spi, uint8_t mode);
void __wrap_spiSetDataMode(spi_t *spi, uint8_t mode)
{
    __real_spiSetDataMode(spi, mode);
    spi_mode_changes(spi);
}

void __real_spiTransaction(spi_t *spi, uint32_t divider, uint8_t mode, uint8_t order);
void __wrap_spiTransaction(spi_t *spi, uint32_t divider, uint8_t mode, uint8_t order)
{
    __real_spiTransaction(spi, divider, mode, order);
    spi_mode_changes(spi);
}

#else
#define SPI_MODE_OF(spi) 0 /* the drivers of ESP-IDF tell it with each transfer */
#endif

static int spi_bus(const void *spi)
{
    int bus = 0;
    while (bus < 4 && spi_buses[bus].spi != spi) bus++;
    return spi && out ? bus : 4;
}

/* The levels of the output pins. A pin that is no output has a pull-up at whatever it leads to. That matters for the
   chips that answer, and is only looked at for them, because each look costs the emulator time. */
static void spi_levels(uint32_t *levels)
{
    levels[0] = REG_READ(GPIO_OUT_REG);
    levels[1] = 0;
    if (spi_readers[0]) levels[0] |= spi_readers[0] & ~REG_READ(GPIO_ENABLE_REG);
#ifdef GPIO_OUT1_REG
    levels[1] = REG_READ(GPIO_OUT1_REG);
    if (spi_readers[1]) levels[1] |= spi_readers[1] & ~REG_READ(GPIO_ENABLE1_REG);
#endif
}

/* Send bytes, or 0xff for each when there are none. ``swap`` turns the bytes of each pixel, high byte first. */
static void spi_out(const void *spi, const void *from, size_t length, bool swap)
{
    const uint8_t *data = from;
    int bus = spi_bus(spi);
    if (bus == 4) return;
    uint32_t levels[2];
    spi_levels(levels);
    spi_take(true);
    if (spi_buses[bus].mode < 0) spi_buses[bus].mode = SPI_MODE_OF(spi);
    if (spi_buses[bus].mode != spi_mode) flush_spi();
    spi_mode = spi_buses[bus].mode;
    if (spi_run.levels[0] != levels[0] || spi_run.levels[1] != levels[1] || spi_run.sck != spi_buses[bus].sck ||
        spi_run.mosi != spi_buses[bus].mosi) {
        end_run();
        spi_ahead_at = spi_ahead_end = 0;
        spi_run.sck = spi_buses[bus].sck;
        spi_run.mosi = spi_buses[bus].mosi;
        spi_run.levels[0] = levels[0];
        spi_run.levels[1] = levels[1];
    }
    if (spi_ahead_end) { /* these answers only hold for ones */
        for (size_t i = 0; data && i < length; i++)
            if (data[i] != 0xff) spi_ahead_end = 0;
        spi_ahead_at += length;
        if (spi_ahead_at >= spi_ahead_end) spi_ahead_at = spi_ahead_end = 0;
    }
    for (size_t done = 0; done < length;) {
        if (spi_used + sizeof spi_run + spi_run.length >= sizeof spi_frame) flush_spi();
        uint8_t *into = spi_frame + spi_used + sizeof spi_run + spi_run.length;
        size_t count = spi_frame + sizeof spi_frame - into;
        if (count > length - done) count = length - done;
        for (size_t i = 0; i < count; i++) into[i] = data ? data[swap ? (done + i) ^ 1 : done + i] : 0xff;
        spi_run.length += count;
        done += count;
    }
    spi_give();
}

/* Send up to 1024 bytes and wait for the answers to them. */
static void spi_ask(int bus, const uint8_t *data, uint8_t *into, size_t length, const uint32_t *levels)
{
    spi_take(true);
    if (spi_buses[bus].mode < 0) spi_buses[bus].mode = SPI_MODE_OF(spi_buses[bus].spi);
    end_run();
    if (spi_buses[bus].mode != spi_mode || spi_used + sizeof spi_run + length + 1 > sizeof spi_frame) flush_spi();
    spi_mode = spi_buses[bus].mode;
    spi_run.sck = spi_buses[bus].sck;
    spi_run.mosi = spi_buses[bus].mosi;
    spi_run.levels[0] = levels[0];
    spi_run.levels[1] = levels[1];
    spi_run.length = length;
    uint8_t *place = spi_frame + spi_used + sizeof spi_run;
    if (data) memcpy(place, data, length);
    else memset(place, 0xff, length);
    end_run();
    spi_frame[spi_used++] = spi_buses[bus].miso;
    spi_ahead_at = spi_ahead_end = 0;
    spi_into = into;
    spi_count = length;
    memset(into, 0xff, length); /* what a bus without an answer gives */
    spi_waits = true;
    send_frame(SPI, 0x80 | spi_mode, spi_frame, spi_used);
    spi_used = 0;
    /* The computer can be busy for longer than a real card. */
    for (TickType_t start_tick = xTaskGetTickCount(); spi_waits && xTaskGetTickCount() - start_tick < pdMS_TO_TICKS(1000);) {
        receive();
        taskYIELD();
    }
    spi_waits = false;
    spi_give();
}

/* Send bytes, or ones when there are none, and read as many. */
static void spi_both(const void *spi, const uint8_t *data, uint8_t *into, size_t length)
{
    int bus = spi_bus(spi);
    if (!into || bus == 4 || spi_buses[bus].miso < 0) {
        spi_out(spi, data, length, false);
        if (into) memset(into, 0xff, length);
        return;
    }
    while (length) {
        uint32_t levels[2];
        spi_levels(levels);
        size_t count = length < 1024 ? length : 1024;
        if (!spi_always && !(spi_readers[0] & ~levels[0]) && !(spi_readers[1] & ~levels[1])) {
            spi_out(spi, data, count, false);
            memset(into, 0xff, count);
        } else {
            size_t ready = levels[0] == spi_run.levels[0] && levels[1] == spi_run.levels[1] && spi_buses[bus].sck == spi_run.sck
                ? spi_ahead_end - spi_ahead_at : 0;
            for (size_t i = 0; data && ready && i < count; i++)
                if (data[i] != 0xff) ready = 0;
            if (ready) {
                if (count > ready) count = ready;
                uint8_t *from = spi_ahead + spi_ahead_at;
                for (size_t i = 0; i < count; i++) into[i] = from[i];
                spi_out(spi, NULL, count, false); /* the chip gets these ones a little later */
            } else {
                spi_ask(bus, data, into, count, levels);
            }
        }
        if (data) data += count;
        into += count;
        length -= count;
    }
}

#ifdef ARDUINO
static void spi_number(spi_t *spi, uint32_t value, int bytes)
{
    uint8_t data[4];
    for (int i = 0; i < bytes; i++) data[i] = value >> 8 * (bytes - 1 - i);
    spi_out(spi, data, bytes, false);
}

static uint32_t spi_swap(spi_t *spi, uint32_t value, int bytes)
{
    uint8_t data[4], into[4];
    for (int i = 0; i < bytes; i++) data[i] = value >> 8 * (bytes - 1 - i);
    spi_both(spi, data, into, bytes);
    value = 0;
    for (int i = 0; i < bytes; i++) value = value << 8 | into[i];
    return value;
}

void __wrap_spiWriteNL(spi_t *spi, const void *data, uint32_t length) { spi_out(spi, data, length, false); }
void __wrap_spiWritePixelsNL(spi_t *spi, const void *data, uint32_t length) { spi_out(spi, data, length & ~1u, true); }
void __wrap_spiTransferBytesNL(spi_t *spi, const void *data, uint8_t *into, uint32_t length)
{
    spi_both(spi, data, into, length);
}
void __wrap_spiTransferBytes(spi_t *spi, const uint8_t *data, uint8_t *into, uint32_t length)
{
    __wrap_spiTransferBytesNL(spi, data, into, length);
}
void __wrap_spiTransferBitsNL(spi_t *spi, uint32_t data, uint32_t *into, uint8_t bits)
{
    if (into) *into = spi_swap(spi, data, (bits + 7) / 8);
    else spi_number(spi, data, (bits + 7) / 8);
}
void __wrap_spiTransferBits(spi_t *spi, uint32_t data, uint32_t *into, uint8_t bits)
{
    __wrap_spiTransferBitsNL(spi, data, into, bits);
}
#define SPI_NUMBER(send, take, type) \
    void __wrap_##send(spi_t *spi, type data) { spi_number(spi, data, sizeof data); } \
    type __wrap_##take(spi_t *spi, type data) { return spi_swap(spi, data, sizeof data); }
SPI_NUMBER(spiWriteByteNL, spiTransferByteNL, uint8_t)
SPI_NUMBER(spiWriteByte, spiTransferByte, uint8_t)
SPI_NUMBER(spiWriteShortNL, spiTransferShortNL, uint16_t)
SPI_NUMBER(spiWriteWord, spiTransferWord, uint16_t)
SPI_NUMBER(spiWriteLongNL, spiTransferLongNL, uint32_t)
SPI_NUMBER(spiWriteLong, spiTransferLong, uint32_t)
#endif

static bool received(uint8_t type, uint8_t argument, uint8_t *data, size_t length)
{
    if (type == I2C) {
        if (i2c_waits) {
            i2c_status = argument;
            if (length < i2c_count) i2c_count = length;
            if (i2c_count) memcpy(i2c_into, data, i2c_count);
            i2c_waits = false;
        }
        return true;
    }
    if (type == SPI) {
        if (argument == 1 && length >= 9) {
            memcpy(spi_readers, data, 8);
            spi_always = data[8];
            spi_told = true;
        } else if (spi_waits) {
            size_t count = length < spi_count ? length : spi_count;
            memcpy(spi_into, data, count);
            size_t more = length - count < sizeof spi_ahead ? length - count : sizeof spi_ahead;
            memcpy(spi_ahead, data + count, more);
            spi_ahead_end = more;
            spi_waits = false;
        }
        return true;
    }
    if (type == CONTACTS) {
        contacts_received(data, length);
        return true;
    }
    if (type != HCI) return wifi_received(type, argument, data, length);
    if (bluetooth == ESP_BT_CONTROLLER_STATUS_ENABLED && host && host->notify_host_recv)
        host->notify_host_recv(data, length);
    return true;
}
