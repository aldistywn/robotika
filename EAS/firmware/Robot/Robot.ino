//**************************************
// ROBOT BELA NEGARA BNU GEN 2
//**************************************

char myData = 0;

// Motor Kiri
int motor1Pin1 = 22; 
int motor1Pin2 = 23; 
int enable1Pin = 21; 

// Motor Kanan
int motor2Pin1 = 17; 
int motor2Pin2 = 18; 
int enable2Pin = 16; 

// Setting PWM properties
const int freq = 30000;
const int pwmChannel = 0;
const int pwmChanne2 = 0;
const int resolution = 8;
const int dutyCycle = 215;
const unsigned long commandTimeout = 700;

unsigned long lastCommandAt = 0;
bool timeoutStopped = false;

void stopMotors() {
  digitalWrite(motor1Pin1, LOW);
  digitalWrite(motor1Pin2, LOW);
  digitalWrite(motor2Pin1, LOW);
  digitalWrite(motor2Pin2, LOW);
  ledcWrite(pwmChannel, dutyCycle);
}

void setup() {
  Serial.begin(115200);
  // sets the pins as outputs:
  pinMode(motor1Pin1, OUTPUT);
  pinMode(motor1Pin2, OUTPUT);
  pinMode(enable1Pin, OUTPUT);
  pinMode(motor2Pin1, OUTPUT);
  pinMode(motor2Pin2, OUTPUT);
  pinMode(enable2Pin, OUTPUT);
  
  // Konfigurasikan fungsi PWM
  ledcSetup(pwmChannel, freq, resolution);
  ledcSetup(pwmChanne2, freq, resolution);

  // menentukan saluran ke GPIO untuk dikontrol
  ledcAttachPin(enable1Pin, pwmChannel);
  ledcAttachPin(enable2Pin, pwmChannel);

  lastCommandAt = millis();
  timeoutStopped = true;
  stopMotors();
}

void loop()
{
  if (Serial.available() > 0) {
    myData = Serial.read();
    lastCommandAt = millis();
    timeoutStopped = false;

    if (myData == '1'){  
      Serial.println("Robot Maju !!!");  
      // Maju
      digitalWrite(motor1Pin1, HIGH);
      digitalWrite(motor1Pin2, LOW);
      digitalWrite(motor2Pin1, HIGH);
      digitalWrite(motor2Pin2, LOW);
      ledcWrite(pwmChannel, dutyCycle); 
    }

    else if (myData == '2'){  
      Serial.println("Robot belok Kiri !!!");  
      digitalWrite(motor1Pin1, LOW);
      digitalWrite(motor1Pin2, HIGH);
      digitalWrite(motor2Pin1, HIGH);
      digitalWrite(motor2Pin2, LOW);
      ledcWrite(pwmChannel, dutyCycle);
    }

    else if (myData == '3'){  
      Serial.println("Robot Belok Kanan !!!");  
      digitalWrite(motor1Pin1, HIGH);
      digitalWrite(motor1Pin2, LOW);
      digitalWrite(motor2Pin1, LOW);
      digitalWrite(motor2Pin2, HIGH);
      ledcWrite(pwmChannel, dutyCycle);
    }

    else if (myData == '4'){  
      Serial.println("Robot Mundur !!!");  
      digitalWrite(motor1Pin1, LOW);
      digitalWrite(motor1Pin2, HIGH);
      digitalWrite(motor2Pin1, LOW);
      digitalWrite(motor2Pin2, HIGH);
      ledcWrite(pwmChannel, dutyCycle);
    }

    else if (myData == '5'){  
      Serial.println("Robot Berhenti lalu belok kiri !!!");  
      stopMotors();
      delay(200);

      // Belok kiri
      digitalWrite(motor1Pin1, LOW);
      digitalWrite(motor1Pin2, HIGH);
      digitalWrite(motor2Pin1, HIGH);
      digitalWrite(motor2Pin2, LOW);
      ledcWrite(pwmChannel, dutyCycle);
      delay(200);
    }

    else if (myData == '0'){  
      Serial.println("Robot Berhenti !!!");  
      stopMotors();
      timeoutStopped = true;
    }
  }

  if (!timeoutStopped && millis() - lastCommandAt > commandTimeout) {
    stopMotors();
    myData = 0;
    timeoutStopped = true;
    Serial.println("Robot Berhenti (timeout)");
  }
}
