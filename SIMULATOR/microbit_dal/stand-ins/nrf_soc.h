// Stands in for the header of Nordic's Bluetooth stack, which the simulated micro:bit does not have. The runtime asks
// whether that stack runs, hears no, and then uses the chip's registers itself.
#pragma once
#include <stdint.h>
#define NRF_SUCCESS 0
enum { NRF_EVT_FLASH_OPERATION_SUCCESS = 2, NRF_EVT_FLASH_OPERATION_ERROR };
static inline uint32_t sd_softdevice_is_enabled(uint8_t *on) { *on = 0; return NRF_SUCCESS; }
static inline uint32_t sd_temp_get(int32_t *unused) { return 1; }
static inline uint32_t sd_flash_page_erase(uint32_t unused) { return 1; }
static inline uint32_t sd_flash_write(uint32_t *unused, const uint32_t *also, uint32_t too) { return 1; }
static inline uint32_t sd_rand_application_vector_get(uint8_t *unused, uint8_t also) { return 1; }
