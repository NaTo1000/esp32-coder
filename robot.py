import io
import json
import zipfile

BENCH_PINS = {13, 14, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33}
TIMEOUT_MS = 2000
CLASSIC_ESP32 = "esp32:esp32:esp32"


def configure(data, board):
    if board.split(":", 3)[:3] != CLASSIC_ESP32.split(":"):
        raise ValueError("The bench template requires the classic ESP32 Dev Module board profile.")
    if data.get("reviewed") is not True:
        raise ValueError("Confirm that the exact GPIO routes, servo supply, and travel limits were reviewed.")
    axes = data.get("axes")
    if not isinstance(axes, list) or not 1 <= len(axes) <= 4:
        raise ValueError("Configure one to four servo axes.")
    checked = []
    used = set()
    for axis in axes:
        keys = ("pin", "min_us", "max_us", "neutral_us")
        if not isinstance(axis, dict) or any(type(axis.get(key)) is not int for key in keys):
            raise ValueError("Servo settings require whole-number GPIO and pulse widths.")
        pin, low, high, neutral = (axis[key] for key in keys)
        if pin not in BENCH_PINS or pin in used:
            raise ValueError("Each servo needs a distinct, supported GPIO. Confirm that it is free on your exact board.")
        if not 1000 <= low < neutral < high <= 2000:
            raise ValueError("Use increasing minimum, neutral and maximum pulses within 1000–2000 µs.")
        used.add(pin)
        checked.append(dict(zip(keys, (pin, low, high, neutral))))
    return {"axes": checked, "telemetry": [], "timeout_ms": TIMEOUT_MS}


def telemetry(profile, data):
    lines = data.get("lines")
    source = data.get("source", "serial_paste")
    if not isinstance(lines, str) or not 0 < len(lines) <= 24000:
        raise ValueError("Paste up to 24,000 characters of newline-delimited bench telemetry.")
    if source not in ("serial_paste", "simulation"):
        raise ValueError("Choose a valid telemetry source.")
    records = []
    for line in lines.splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(line)
        except ValueError as exc:
            raise ValueError("A telemetry JSON line could not be parsed.") from exc
        numeric = ("axis", "pin", "pulse_us", "millis")
        flags = ("armed", "timeout")
        if any(type(record.get(key)) is not int for key in numeric) or any(
                type(record.get(key)) is not bool for key in flags):
            raise ValueError("Telemetry does not match the bench firmware format.")
        index = record["axis"] - 1
        if not 0 <= index < len(profile["axes"]):
            raise ValueError("A telemetry axis is absent from this servo profile.")
        axis = profile["axes"][index]
        if (record["pin"] != axis["pin"] or not axis["min_us"] <= record["pulse_us"] <= axis["max_us"]
                or not 0 <= record["millis"] <= 0xFFFFFFFF or (record["armed"] and record["timeout"])):
            raise ValueError("Telemetry conflicts with the saved axis profile.")
        records.append({**{key: record[key] for key in (*numeric, *flags)}, "source": source})
    if not records:
        raise ValueError("No bench firmware telemetry records were found.")
    return records[-100:]


def firmware_bundle(profile, board):
    axes = ",\n".join(
        '  {%d, %d, %d, %d, 0, 0, false, false}' % (axis["pin"], axis["min_us"], axis["max_us"], axis["neutral_us"])
        for axis in profile["axes"]
    )
    source = FIRMWARE.replace("AXIS_INITIALIZERS", axes)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("ServoBench/ServoBench.ino", source)
        archive.writestr("servo-profile.json", json.dumps({
            "board": board, "axes": profile["axes"], "serial_baud": 115200, "timeout_ms": TIMEOUT_MS,
        }, indent=2))
        archive.writestr("BENCH-TEST.txt", BENCH_GUIDE)
    return stream.getvalue()


BENCH_GUIDE = """ESP32 Servo Bench

Use a physically secured, unloaded low-voltage hobby servo on a test stand.
Verify the exact board GPIOs, logic levels, rated external servo supply, common
ground, pulse range, load and mechanical stops. Keep people clear of moving parts.
Use a separate hardware cutoff. PWM release does not guarantee that a load holds
position or stops moving. This is a bench template, not a safety controller.

Open ServoBench/ServoBench.ino in Arduino IDE. Verify the chosen board settings
and compile before flashing. Open a serial monitor at 115200 baud and select
newline endings. JSON status appears every 500 ms. Commands use one-based axes:

ARM 1       Start axis 1 at its configured neutral pulse. This can move the servo.
SET 1 1500  Request 1500 µs only when axis 1 is armed and the pulse is within limits.
STOP        Release PWM for all axes. Re-arm is required before subsequent commands.

Every axis releases PWM at boot until armed and after two seconds without a valid
SET. ARM is ignored for an axis already armed. Send SET at a suitable interval
during a supervised test. Test timeout and hardware cutoff with an unloaded servo.
"""


FIRMWARE = r"""#include <Arduino.h>
#include <esp_arduino_version.h>
#include <stdio.h>
#include <string.h>

struct Axis {
  uint8_t pin;
  uint16_t minimum;
  uint16_t maximum;
  uint16_t neutral;
  uint16_t pulse;
  uint32_t lastCommand;
  bool armed;
  bool timedOut;
};

Axis axes[] = {
AXIS_INITIALIZERS
};

constexpr size_t axisCount = sizeof(axes) / sizeof(axes[0]);
constexpr uint32_t timeoutMs = 2000;
constexpr uint32_t telemetryMs = 500;
uint32_t lastReport = 0;
size_t reportIndex = 0;
char line[32] = {};
size_t lineLength = 0;
bool discardLine = false;

bool attachAxis(size_t index) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  return ledcAttach(axes[index].pin, 50, 16);
#else
  if (ledcSetup(index, 50, 16) == 0) return false;
  ledcAttachPin(axes[index].pin, index);
  return true;
#endif
}

void writeAxis(size_t index, uint16_t pulse) {
  Axis& axis = axes[index];
  axis.pulse = pulse;
  const uint32_t duty = (static_cast<uint32_t>(pulse) * 65535UL + 10000UL) / 20000UL;
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(axis.pin, duty);
#else
  ledcWrite(index, duty);
#endif
}

void releaseAxis(size_t index, bool watchdog) {
  Axis& axis = axes[index];
  if (!axis.armed) return;
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcDetach(axis.pin);
#else
  ledcDetachPin(axis.pin);
#endif
  digitalWrite(axis.pin, LOW);
  pinMode(axis.pin, OUTPUT);
  axis.armed = false;
  axis.timedOut = watchdog;
}

void command(const char* input, uint32_t now) {
  unsigned axisNumber = 0;
  unsigned pulse = 0;
  char tail = '\0';
  if (strcmp(input, "STOP") == 0) {
    for (size_t index = 0; index < axisCount; ++index) releaseAxis(index, false);
  } else if (sscanf(input, "ARM %2u %c", &axisNumber, &tail) == 1) {
    if (axisNumber == 0 || axisNumber > axisCount) return;
    const size_t index = axisNumber - 1;
    Axis& axis = axes[index];
    if (axis.armed || !attachAxis(index)) return;
    writeAxis(index, axis.neutral);
    axis.lastCommand = now;
    axis.armed = true;
    axis.timedOut = false;
  } else if (sscanf(input, "SET %2u %4u %c", &axisNumber, &pulse, &tail) == 2) {
    if (axisNumber == 0 || axisNumber > axisCount) return;
    const size_t index = axisNumber - 1;
    Axis& axis = axes[index];
    if (!axis.armed || pulse < axis.minimum || pulse > axis.maximum) return;
    writeAxis(index, pulse);
    axis.lastCommand = now;
  }
}

void setup() {
  Serial.begin(115200);
  for (Axis& axis : axes) axis.pulse = axis.neutral;
}

void loop() {
  const uint32_t now = millis();
  for (size_t index = 0; index < axisCount; ++index) {
    if (axes[index].armed && now - axes[index].lastCommand >= timeoutMs) releaseAxis(index, true);
  }
  for (unsigned budget = 0; budget < 32 && Serial.available() > 0; ++budget) {
    const char value = static_cast<char>(Serial.read());
    if (value == '\n') {
      if (!discardLine) {
        line[lineLength] = '\0';
        command(line, now);
      }
      discardLine = false;
      lineLength = 0;
    } else if (value != '\r' && !discardLine) {
      if (value < 32 || value > 126 || lineLength == sizeof(line) - 1) discardLine = true;
      else line[lineLength++] = value;
    }
  }
  if (now - lastReport >= telemetryMs / axisCount && Serial.availableForWrite() >= 100) {
    lastReport = now;
    const size_t index = reportIndex;
    reportIndex = (reportIndex + 1) % axisCount;
    const Axis& axis = axes[index];
    Serial.printf("{\"axis\":%u,\"pin\":%u,\"armed\":%s,\"pulse_us\":%u,\"timeout\":%s,\"millis\":%lu}\n",
                  static_cast<unsigned>(index + 1), static_cast<unsigned>(axis.pin), axis.armed ? "true" : "false",
                  static_cast<unsigned>(axis.pulse), axis.timedOut ? "true" : "false",
                  static_cast<unsigned long>(now));
  }
}
"""
