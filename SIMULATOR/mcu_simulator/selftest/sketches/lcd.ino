// HD44780 on RS=12 E=11 D4..D7=5,4,3,2, with the same steps as the Arduino LiquidCrystal library.
const byte RS=12,E=11,D[4]={5,4,3,2};
void nib(byte v){ for(byte i=0;i<4;i++) digitalWrite(D[i],(v>>i)&1); digitalWrite(E,LOW); delayMicroseconds(1); digitalWrite(E,HIGH); delayMicroseconds(1); digitalWrite(E,LOW); delayMicroseconds(100); }
void snd(byte v,byte rs){ digitalWrite(RS,rs); nib(v>>4); nib(v); }
void cmd(byte v){ snd(v,0);} void wr(byte v){ snd(v,1);} void str(const char*s){ while(*s) wr(*s++);} 
void at(byte c,byte r){ static const byte o[]={0,0x40,20,0x40+20}; cmd(0x80|(c+o[r])); }
void setup(){ pinMode(RS,OUTPUT); pinMode(E,OUTPUT); for(byte i=0;i<4;i++) pinMode(D[i],OUTPUT); delay(50); digitalWrite(RS,LOW); digitalWrite(E,LOW);
 nib(3); delayMicroseconds(4500); nib(3); delayMicroseconds(4500); nib(3); delayMicroseconds(150); nib(2);
 cmd(0x28); cmd(0x0C); cmd(0x01); delay(2); cmd(0x06);
 cmd(0x40|(1<<3)); static const byte g[]={0,10,31,31,14,4,0,0}; for(byte i=0;i<8;i++) wr(g[i]);
 at(0,0); str("Hello, World!"); at(0,1); str("Row two 1234567"); wr(1); if(4>2){ at(0,2); str("Third row"); at(20-3,3); str("end"); } }
void loop(){}
