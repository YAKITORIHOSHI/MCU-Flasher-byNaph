#include "MicroBitBLEManager.h"
extern const int8_t MICROBIT_BLE_POWER_LEVEL[] = {-30, -20, -16, -12, -8, -4, 0, 4};
extern "C" void btle_set_user_evt_handler(void (*unused)(uint32_t)) {}
