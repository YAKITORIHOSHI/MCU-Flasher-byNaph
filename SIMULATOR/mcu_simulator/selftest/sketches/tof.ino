#include <Wire.h>
#include <VL53L1X.h>
VL53L1X sensor;
void setup(){ Serial.begin(115200); Wire.begin(); sensor.setTimeout(500); if(!sensor.init()){Serial.println("FAIL");while(1);} sensor.setDistanceMode(VL53L1X::Long); sensor.setMeasurementTimingBudget(50000); sensor.startContinuous(50);}
void loop(){ int d=sensor.read(); Serial.print(d); Serial.print(' '); Serial.println(VL53L1X::rangeStatusToString(sensor.ranging_data.range_status)); }
