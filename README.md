# ESP32 Coder

A local firmware workbench for Arduino-compatible Espressif boards. Describe the job, attach one or more modules, and review feasibility and three approaches. Choose an approach or enter your own to generate an editable sketch.

## Run

Python 3.10 or later. From this folder in PowerShell:

```powershell
python app.py
```

Open [the local workbench](http://127.0.0.1:8765). Choose **Use example** and **Starter templates · offline** to try the workflow without a model. Starter mode offers three fixed bring-up templates. It does not interpret arbitrary prompts or provide AI revisions.

## AI providers

- **Ollama** runs locally. [Install Ollama](https://docs.ollama.com/windows), start it, and pull a coding model such as `ollama pull qwen2.5-coder:3b`. Use the model name displayed by `ollama list`. The workbench uses the local Ollama API on port 11434.
- **OpenAI** uses the Responses API. The server reads `OPENAI_API_KEY` from its environment or the ignored `.env.local` file when it starts. Set the model in the UI or with `OPENAI_MODEL`. Selecting this provider sends your hardware brief and, for revisions, your sketch and explicitly included compiler output to OpenAI. Keep Wi-Fi credentials and other secrets out of prompts and generated sketches.

Local-only Windows setup can run the standalone Ollama CLI in a separate PowerShell window. If you installed it from the standalone ZIP under Programs/Ollama, use its full path:

```powershell
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_HOST = '127.0.0.1:11434'
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" serve
```

When Ollama is running, reload the workbench and choose **Ollama · local AI**. The workbench needs no API key for this provider. Models are downloaded once and generate locally. Start the workbench with `python app.py` in a separate terminal.

## Arduino toolchain

[Install Arduino CLI](https://docs.arduino.cc/arduino-cli/installation) and put it on PATH, or set `ARDUINO_CLI` to the executable path before starting the server. The app also looks for the Windows Arduino IDE's bundled CLI. An isolated Windows CLI, ESP8266 core 3.1.2, and ESP32 core 2.0.17 were prepared in the user's `.esp32coder` directory. The app can detect this installation. The older ESP32 core was chosen to fit the available disk space. C5, C6, H2, and P4 require a newer compatible core. To add cores to your usual Arduino toolchain, use Boards Manager in Arduino IDE or these CLI commands:

```powershell
$indexes = 'https://espressif.github.io/arduino-esp32/package_esp32_index.json,https://arduino.esp8266.com/stable/package_esp8266com_index.json'
arduino-cli core update-index --additional-urls $indexes
arduino-cli core install esp32:esp32 --additional-urls $indexes
arduino-cli core install esp8266:esp8266 --additional-urls $indexes
```

Use **Load installed boards** for exact installed profiles, or enter a custom FQBN such as `esp32:esp32:esp32s3:FlashSize=16M` after confirming the option in `arduino-cli board details`. Generic choices cover ESP32, S2, S3, C3, C5, C6, H2, P4, and ESP8266. Additional modules depend on the installed board core. Record markings such as N16R8 in the hardware details and confirm flash and PSRAM settings against the exact module documentation. Install any required libraries before compiling.

## Module memory

Add a module record for each component in the job. Record known wiring, voltages, and programming values with units. Saved profiles are available under **Reuse saved module settings**. Reusing a profile copies it into the new job so it can be edited independently. Only modules attached to the current job are sent to its selected provider. Keep credentials out of module fields.

Every compile attempt records an immutable sketch, module configuration, toolchain, result, and diagnostics in the local SQLite database. Open **Recorded builds** under **Logic audit** to export an earlier build. Successful builds also retain their exported binaries.

## Build and flash

1. Provide the exact board, module part number, supply and signal levels, pin map, and bus settings where known. Review the generated wiring and dependency checks. For unresolved wiring, the prompt asks for a serial bring-up sketch with the affected hardware inactive. Pass compiler output to a revision when you need a targeted fix.
2. Use **Compile sketch** to run Arduino CLI on the current sketch. Diagnostics are recorded, and changing the source invalidates the previous build for export. A passed compile confirms toolchain compatibility for that build. Verify electrical behavior on the board separately.
3. **Export Arduino project** downloads an Arduino IDE-ready folder with the sketch, metadata and audit. A successful compile can also produce a **firmware binaries** export.
4. Upload from Arduino IDE or use the binaries in Espressif Flash Download Tool. For standalone esptool v5, the workbench can prepare a command using your verified serial port and image offsets. Confirm the binary and all required image/offset pairs for your board using the [Espressif flashing guide](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/flashing-firmware.html). The workbench does not execute the flash command.

Project state and decision notes live in a local SQLite database under `.data/`. The firmware workflow uses a single editable Arduino sketch. The service binds to loopback and is intended for one user's local machine. Compiling invokes local build tools, so review the sketch and installed libraries first.

## KiCad and PCBWay

Use **PCB fabrication** to create an editable two-layer ESP32 carrier with matched 2.54 mm header positions and user-supplied net labels. Verify the label order against the exact board. Open the downloaded board in KiCad to make electrical or mechanical changes. The starter board is a routed header carrier. It does not include a voltage regulator, module footprint, antenna keepout, or a verified schematic.

Install [KiCad](https://www.kicad.org/download/) with its CLI, or set `KICAD_CLI` to the executable path. Import the exact saved `.kicad_pcb`, run DRC, and assess the reported warnings. The Gerber and Excellon exporter runs DRC again and blocks error and unconnected-item violations. The workbench uses KiCad default design rules on stand-alone board uploads. Run DRC in the original KiCad project as well when it has custom rules. Review the Gerbers and drill files, then upload the archive to the [PCBWay quote page](https://www.pcbway.com/orderonline.aspx) to choose fabrication options and review pricing. Checkout and payment take place on PCBWay. The local order record tracks the reference and stage you enter.

## Local model governance

The **CHAiMERA3sp** workbench mode uses the original planner plus separate read-only hardware and verification reviewers. Choose installed Ollama models for both review roles and start the review of a saved sketch explicitly. Hardware-review mode runs one reviewer. The app stores each role's result against the sketch fingerprint. Model findings are advisory. Compile and bench checks provide separate evidence. This is a native workbench mode with Ollama as its inference service.

## Servo bench

Open a job for the classic ESP32 Dev Module and configure one to four reviewed servo GPIOs and pulse ranges. Download the Arduino sketch and test instructions. The template has per-axis arming, bounded commands and a two-second watchdog that releases PWM. Use a physically secured, unloaded bench setup with an independent hardware cutoff. Paste the firmware's JSON serial status to record it or use labeled sample telemetry. Controller commands are available through the exported sketch's serial interface after installation on a board. Verify GPIO selection and safe mechanical behavior on the actual board and load.

## Windows key vault

The **Key vault** encrypts entries with Windows DPAPI for the current user. The default path is `%LOCALAPPDATA%/ESP32Coder/vault.sqlite3`, outside the project folder. The UI shows names and supports replacing or deleting entries. For OpenAI, an existing `OPENAI_API_KEY` environment setting takes precedence over the vault entry named `openai`. The Ollama mode requires no API key. Keys are excluded from job history and exports.
