// Bit-bang read with the same timing as the Adafruit DHT library.
#define P 2
unsigned long lvl(bool l){ unsigned long c=0; while(digitalRead(P)==l){ if(c++>=20000) return 0; } return c; }
void setup(){ Serial.begin(115200); pinMode(P,INPUT_PULLUP); delay(300);} 
void loop(){ byte d[5]={0}; pinMode(P,INPUT_PULLUP); delay(1); pinMode(P,OUTPUT); digitalWrite(P,LOW); delayMicroseconds(1100); unsigned long c[80]; pinMode(P,INPUT_PULLUP); delayMicroseconds(55); noInterrupts(); bool ok=lvl(LOW)&&lvl(HIGH); for(int i=0;i<80&&ok;i+=2){ c[i]=lvl(LOW); c[i+1]=lvl(HIGH);} interrupts();
 if(!ok){ Serial.println("timeout"); delay(500); return; } for(int i=0;i<40;i++){ d[i/8]<<=1; if(c[2*i+1]>c[2*i]) d[i/8]|=1; }
 if(((d[0]+d[1]+d[2]+d[3])&255)!=d[4]) Serial.println("checksum"); else { Serial.print((d[0]*256+d[1])*0.1); Serial.print(' '); int t=((d[2]&127)<<8)|d[3]; Serial.println((d[2]&128?-1:1)*t*0.1);} delay(500); }
