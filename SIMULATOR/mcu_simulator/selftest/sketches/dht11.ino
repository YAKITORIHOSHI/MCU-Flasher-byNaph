// Reads a DHT11 as its libraries do, once a second: humidity, temperature, and nothing after a DHT22's short start pulse
const byte PIN = 2;
byte data[5];

bool read(unsigned int startMs) {
  pinMode(PIN, OUTPUT);
  digitalWrite(PIN, LOW);
  delay(startMs);
  pinMode(PIN, INPUT_PULLUP);
  if (!pulseIn(PIN, HIGH, 1000)) return false;  // the sensor's own start
  for (byte i = 0; i < 40; i++) data[i / 8] = data[i / 8] << 1 | (pulseIn(PIN, HIGH, 1000) > 45);
  return byte(data[0] + data[1] + data[2] + data[3]) == data[4];
}

void setup() {
  Serial.begin(115200);
}

void loop() {
  delay(1000);
  Serial.print(read(2) ? "answers " : "silent ");
  delay(50);
  if (!read(18)) Serial.println("failed");
  else {
    Serial.print(data[0]);
    Serial.print('.');
    Serial.print(data[1]);
    Serial.print(' ');
    Serial.print(data[2]);
    Serial.print('.');
    Serial.println(data[3]);
  }
}
