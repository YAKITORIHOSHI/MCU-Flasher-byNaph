// 74HC595: data 4, latch 3, clock 5.  74HC165: load 6, clock 7, data 8.
void setup(){ Serial.begin(115200); pinMode(4,OUTPUT); pinMode(3,OUTPUT); pinMode(5,OUTPUT); pinMode(6,OUTPUT); pinMode(7,OUTPUT); pinMode(8,INPUT); digitalWrite(6,HIGH); digitalWrite(7,LOW);} 
void loop(){ digitalWrite(3,LOW); shiftOut(4,5,MSBFIRST,0xA5); digitalWrite(3,HIGH); digitalWrite(6,LOW); delayMicroseconds(5); digitalWrite(6,HIGH); byte v=0; for(int i=0;i<8;i++){ v=(v<<1)|digitalRead(8); digitalWrite(7,HIGH); digitalWrite(7,LOW);} Serial.println(v,HEX); delay(50);} 
