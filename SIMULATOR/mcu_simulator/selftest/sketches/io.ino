// button on 2, pot on A0, LDR on A1, RGB on 9/10/11, passive buzzer on 6 while the button is held
void setup(){ Serial.begin(115200); pinMode(2,INPUT_PULLUP); pinMode(6,OUTPUT); analogWrite(9,255); analogWrite(10,128); analogWrite(11,0);} 
void loop(){ bool dn=!digitalRead(2); static bool was=false; if(dn!=was){ if(dn) tone(6,1000); else noTone(6); was=dn;} Serial.print(dn); Serial.print(' '); Serial.print(analogRead(A0)); Serial.print(' '); Serial.println(analogRead(A1)); delay(50);} 
