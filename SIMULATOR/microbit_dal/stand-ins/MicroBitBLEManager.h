// Stands in for the runtime's Bluetooth. MicroBit.h needs its two names; there is no radio for Bluetooth in the Simulator.
#pragma once
#include "MicroBitStorage.h"
#define MICROBIT_BLE_POWER_LEVELS 8
extern const int8_t MICROBIT_BLE_POWER_LEVEL[];  // dBm, which the runtime's own radio uses as well
class Gap {
public:
    enum DisconnectionReason_t { REMOTE_USER_TERMINATED_CONNECTION };
    void disconnect(DisconnectionReason_t) {}
};
class BLEDevice {
public:
    struct State { bool connected; };
    State getGapState() { return State(); }
    Gap &gap() { static Gap none; return none; }
};
class MicroBitBLEManager {
public:
    MicroBitBLEManager(MicroBitStorage &unused) {}
    MicroBitBLEManager() {}
};
