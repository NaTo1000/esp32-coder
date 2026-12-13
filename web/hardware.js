const hardwareSession = {
  ready: false,
  pcb: null,
  pcbExported: false,
  pcbOrderKey: "",
  orchestrationKey: "",
  robotKey: "",
  nextAxisId: 0
};
const servoPins = [13, 14, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33];
const roles = {hardware: "Hardware reviewer", verification: "Verification reviewer"};
const reviewLabels = {ready_for_compile: "Ready to compile", needs_review: "Review needed", blocked: "Blocking finding"};
const classicESP32 = "esp32:esp32:esp32";

function clearPCBReview() {
  if (hardwareSession.pcb) hardwareSession.pcb.inspected = false;
  hardwareSession.pcbExported = false;
  el("pcb-report").hidden = true;
  el("pcb-reviewed").checked = false;
  renderPcbOrder();
  updateHardwareControls();
}

function setPCB(blob, filename) {
  hardwareSession.pcb = blob ? {blob, filename, inspected: false} : null;
  el("pcb-source").textContent = blob ? "Selected: " + filename : "Create or select a board to inspect.";
  clearPCBReview();
}

function readPCB() {
  const selected = hardwareSession.pcb;
  if (!selected) throw new Error("Select a KiCad board.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("error", () => reject(new Error("Could not read the selected board.")));
    reader.addEventListener("load", () => resolve(reader.result.split(",", 2)[1]));
    reader.readAsDataURL(selected.blob);
  });
}

function currentReviewSettings() {
  return {
    mode: el("orchestration-mode").value,
    hardware: el("hardware-model").value,
    verification: el("verification-model").value
  };
}

function savedReviewSettings() {
  const settings = state?.orchestration || {};
  return {
    mode: settings.mode || "single",
    hardware: settings.reviewers?.hardware || "",
    verification: settings.reviewers?.verification || ""
  };
}

function validReviewSelection(settings) {
  const models = config.ollama_models || [];
  return settings.mode === "single" || (
    models.includes(settings.hardware) &&
    (settings.mode !== "3sp" || models.includes(settings.verification))
  );
}

function matchingReviewSettings() {
  const current = currentReviewSettings();
  const saved = savedReviewSettings();
  return current.mode === saved.mode &&
    (current.mode === "single" || current.hardware === saved.hardware) &&
    (current.mode !== "3sp" || current.verification === saved.verification);
}

function renderReviews(reviews) {
  const outputs = reviews?.roles || [];
  el("review-results").hidden = outputs.length === 0;
  el("review-cards").replaceChildren(...outputs.map((output) => {
    const card = element("article", "", "card");
    const findings = element("ul");
    findings.append(...(output.findings || []).map((finding) => element("li", finding)));
    card.append(element("span", reviewLabels[output.status] || output.status, "tag"),
      element("h3", roles[output.role] || output.role),
      element("p", output.model, "hint"), element("p", output.summary), findings);
    return card;
  }));
}

function axisField(field, label, input) {
  const wrapper = element("div");
  const title = element("label", label);
  input.id = title.htmlFor = "servo-" + hardwareSession.nextAxisId + "-" + field;
  input.dataset.axisField = field;
  input.required = true;
  wrapper.append(title, input);
  return wrapper;
}

function pulseInput(value) {
  const input = element("input");
  input.type = "number";
  input.min = "1000";
  input.max = "2000";
  input.step = "1";
  input.inputMode = "numeric";
  input.value = value ?? "";
  return input;
}

function renumberAxes() {
  [...el("servo-axes").children].forEach((axis, index) => {
    axis.querySelector("legend").textContent = "Axis " + (index + 1);
  });
}

function addServoAxis(axis = {}) {
  if (el("servo-axes").children.length >= 4) return;
  hardwareSession.nextAxisId += 1;
  const row = element("fieldset", "", "module-row");
  const heading = element("legend");
  const inputs = element("div", "", "servo-fields");
  const pin = element("select");
  pin.append(option("", "Select a GPIO"), ...servoPins.map((number) => option(String(number), "GPIO" + number)));
  pin.value = axis.pin === undefined ? "" : String(axis.pin);
  inputs.append(axisField("pin", "Signal pin", pin),
    axisField("min_us", "Minimum (µs)", pulseInput(axis.min_us)),
    axisField("neutral_us", "Neutral (µs)", pulseInput(axis.neutral_us)),
    axisField("max_us", "Maximum (µs)", pulseInput(axis.max_us)));
  const remove = element("button", "Remove axis", "quiet");
  remove.type = "button";
  remove.addEventListener("click", () => {
    row.remove();
    renumberAxes();
    el("servo-confirm").checked = false;
    updateHardwareControls();
  });
  row.addEventListener("input", () => {
    el("servo-confirm").checked = false;
    updateHardwareControls();
  });
  row.append(heading, inputs, remove);
  el("servo-axes").append(row);
  renumberAxes();
  updateHardwareControls();
}

function readAxes() {
  return [...el("servo-axes").children].map((row) => {
    const fields = row.querySelectorAll("[data-axis-field]");
    return Object.fromEntries([...fields].map((field) => [
      field.dataset.axisField, field.value === "" ? null : Number(field.value)
    ]));
  });
}

function sameAxes() {
  const saved = state?.robot?.axes || [];
  const current = readAxes();
  return saved.length === current.length && current.every((axis, index) => {
    return Object.keys(axis).every((key) => axis[key] === saved[index][key]);
  });
}

function renderTelemetry(records, preview = false) {
  const latest = (records || []).slice(-25).reverse();
  el("telemetry-results").hidden = latest.length === 0;
  el("telemetry-source").textContent = preview ? "Simulated records · preview only" : "Most recent 25 recorded samples";
  el("telemetry-rows").replaceChildren(...latest.map((record) => {
    const tr = element("tr");
    const status = record.timeout ? "Timed out" : record.armed ? "Armed" : "Disarmed";
    const values = [
      String(record.millis) + " ms", String(record.axis), "GPIO" + record.pin,
      record.pulse_us == null ? "—" : String(record.pulse_us) + " µs",
      status + (record.source === "simulation" ? " · simulated" : "")
    ];
    tr.append(...values.map((value) => element("td", value)));
    return tr;
  }));
}

function renderVault(vault) {
  const available = vault?.available === true;
  el("vault-state").textContent = available ? "Windows protected" : "Unavailable";
  el("vault-note").textContent = available
    ? "Use the name openai for the OpenAI provider. Stored values stay on this computer and cannot be read back here."
    : "This vault requires Windows user-account protection.";
  el("vault-form").hidden = !available;
  el("vault-entries").replaceChildren(...(vault?.names || []).map((name) => {
    const line = element("div", "", "recorded-build");
    const remove = element("button", "Remove", "secondary");
    remove.type = "button";
    remove.disabled = busy;
    remove.setAttribute("aria-label", "Remove " + name);
    remove.addEventListener("click", () => {
      if (!window.confirm("Remove the stored credential named " + name + "?")) return;
      run("Removing credential…", async () => {
        renderVault(await call("vault-remove", {name}));
        await refreshCloudAvailability();
        return "Credential removed.";
      });
    });
    line.append(element("p", name), remove);
    return line;
  }));
}

async function refreshCloudAvailability() {
  const response = await fetch("/api/config");
  if (!response.ok) return;
  config.openai = (await response.json()).openai;
  if (el("provider").value === "openai") refreshProvider();
}

function updateHardwareControls() {
  if (!hardwareSession.ready) return;
  el("vault-entries").querySelectorAll("button").forEach((button) => { button.disabled = busy; });
  const pcbPass = hardwareSession.pcb?.inspected === true;
  el("pcb-inspect").disabled = !config.kicad || !hardwareSession.pcb;
  el("pcb-approved").hidden = !pcbPass;
  el("pcb-package").disabled = !config.kicad || !pcbPass || !el("pcb-reviewed").checked;
  const settings = currentReviewSettings();
  el("review-models").hidden = settings.mode === "single";
  el("verification-model-field").hidden = settings.mode !== "3sp";
  el("orchestration-mode").disabled = !state;
  el("orchestration-save").disabled = !state || !validReviewSelection(settings) || matchingReviewSettings();
  el("orchestration-run").disabled = !state?.code || settings.mode === "single" ||
    !validReviewSelection(settings) || !matchingReviewSettings();
  const unchanged = state?.reviews?.fingerprint === state?.source_fingerprint &&
    el("code").value.trim() === state?.code?.trim();
  el("review-current").textContent = unchanged
    ? "Advisory findings for the current sketch. Compile and verify hardware separately."
    : "Findings from an earlier sketch or mode. Run a review for the current version.";
  const axisCount = el("servo-axes").children.length;
  el("add-axis").disabled = axisCount >= 4;
  el("robot-save").disabled = axisCount === 0 || !el("servo-confirm").checked;
  el("robot-export").disabled = !(state?.robot?.axes?.length && sameAxes());
}

function renderPcbOrder() {
  const order = state?.pcb_order;
  el("pcb-order").hidden = !hardwareSession.pcbExported && !order;
  el("pcb-order-form").hidden = !state;
  const orderKey = JSON.stringify([state?.id, order]);
  if (orderKey !== hardwareSession.pcbOrderKey) {
    hardwareSession.pcbOrderKey = orderKey;
    el("pcb-order-status").value = order?.status || "quote_prepared";
    el("pcb-order-reference").value = order?.reference || "";
  }
}
function renderHardware(project) {
  if (!hardwareSession.ready) return;
  const settings = savedReviewSettings();
  const status = settings.mode === "3sp" ? "CHAiMERA3sp" : settings.mode === "review" ? "Hardware review" : "Planner only";
  el("governance-state").textContent = project ? status : "Open a project";
  el("orchestration-note").textContent = !project ? "Create or open a project to choose a review mode."
    : "Save the mode, then run the selected reviewers. Their findings are advisory and recorded with the sketch.";
  const reviewKey = JSON.stringify([project?.id, settings]);
  if (reviewKey !== hardwareSession.orchestrationKey) {
    hardwareSession.orchestrationKey = reviewKey;
    el("orchestration-mode").value = settings.mode;
    const models = (config.ollama_models || []).filter((model) => !model.toLowerCase().endsWith("-cloud"));
    for (const [field, selected] of [["hardware-model", settings.hardware], ["verification-model", settings.verification]]) {
      const list = el(field);
      list.replaceChildren(option("", "Select installed model"), ...models.map((model) => option(model, model)));
      if (selected && !models.includes(selected)) list.append(option(selected, selected + " · unavailable"));
      list.value = selected || models[0] || "";
    }
  }
  renderReviews(project?.reviews);
  renderPcbOrder();

  const supported = project?.board?.split(":").slice(0, 3).join(":") === classicESP32;
  el("robot-controls").hidden = !supported;
  el("robot-state").textContent = supported ? "Classic ESP32" : project ? "Board unsupported" : "Open a project";
  el("robot-note").textContent = supported
    ? "Configure up to four servo axes. Use a suitable external servo supply and a shared ground."
    : "Open a project using the generic classic ESP32 target to configure this bench sketch.";
  const axes = project?.robot?.axes || [];
  const robotKey = JSON.stringify([project?.id, axes]);
  if (robotKey !== hardwareSession.robotKey) {
    hardwareSession.robotKey = robotKey;
    el("servo-axes").replaceChildren();
    el("servo-confirm").checked = false;
    el("telemetry-lines").value = "";
    if (supported) (axes.length ? axes : [{}]).forEach(addServoAxis);
  }
  el("robot-monitor").hidden = axes.length === 0;
  renderTelemetry(project?.robot?.telemetry);
  updateHardwareControls();
}

function initializeHardware() {
  hardwareSession.ready = true;
  el("pcb-tool").textContent = config.kicad ? "KiCad CLI detected" : "KiCad CLI unavailable";
  el("pcb-create").disabled = false;
  el("pcb-file").disabled = false;
  el("pcb-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Creating KiCad carrier…", async () => {
      const title = el("pcb-title").value;
      const pins = el("pcb-pins").value.split(",").map((pin) => pin.trim()).filter(Boolean);
      const board = await call("pcb-design", {title, pins}, true);
      const filename = (title.trim().replace(/[^A-Za-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || "carrier") + ".kicad_pcb";
      el("pcb-file").value = "";
      setPCB(board, filename);
      downloadBlob(board, filename);
      return "Board created. Open it in KiCad to review the layout.";
    });
  });
  el("pcb-file").addEventListener("change", () => {
    const file = el("pcb-file").files[0];
    if (file && (!file.name.toLowerCase().endsWith(".kicad_pcb") || file.size > 5 * 1024 * 1024)) {
      el("pcb-file").value = "";
      setPCB(null);
      message("Choose a .kicad_pcb file no larger than 5 MiB.", true);
      return;
    }
    setPCB(file, file?.name);
  });
  el("pcb-inspect").addEventListener("click", () => run("Checking KiCad design rules…", async () => {
    clearPCBReview();
    const result = await call("pcb-inspect", {board: await readPCB()});
    hardwareSession.pcb.inspected = result.passed === true;
    el("pcb-report").textContent = "Errors: " + result.errors + " · Warnings: " + result.warnings + "\n\n" + result.report;
    el("pcb-report").hidden = false;
    updateHardwareControls();
    if (!result.passed) throw new Error("Design-rule check found issues. Review the report and load the corrected board.");
    return "Design-rule check passed. Review the physical layout before export.";
  }));
  el("pcb-reviewed").addEventListener("change", updateHardwareControls);
  el("pcb-package").addEventListener("click", () => run("Exporting Gerber and drill files…", async () => {
    const blob = await call("pcb-gerbers", {board: await readPCB(), reviewed: el("pcb-reviewed").checked}, true);
    downloadBlob(blob, hardwareSession.pcb.filename.replace(/\.kicad_pcb$/i, "") + "-gerbers.zip");
    hardwareSession.pcbExported = true;
    renderPcbOrder();
    return "Fabrication ZIP downloaded. Open PCBWay to request a quote.";
  }));

  el("pcb-order-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Recording PCBWay status…", async () => {
      await saveEdit();
      paint(await call("pcb-order", fields({
        status: el("pcb-order-status").value,
        reference: el("pcb-order-reference").value.trim()
      })));
      return "PCBWay status recorded in this project.";
    });
  });
  for (const id of ["orchestration-mode", "hardware-model", "verification-model"]) {
    el(id).addEventListener("change", updateHardwareControls);
  }
  el("orchestration-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Saving review mode…", async () => {
      await saveEdit();
      paint(await call("orchestration-config", fields(currentReviewSettings())));
      return "Review mode saved.";
    });
  });
  el("orchestration-run").addEventListener("click", () => run("Reviewing sketch with local models…", async () => {
    await saveEdit();
    paint(await call("orchestration-review", fields()));
    return "Local review findings recorded.";
  }));

  el("add-axis").addEventListener("click", () => addServoAxis());
  el("servo-confirm").addEventListener("change", updateHardwareControls);
  el("robot-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Saving servo configuration…", async () => {
      paint(await call("robot-config", fields({axes: readAxes(), reviewed: el("servo-confirm").checked})));
      el("servo-confirm").checked = false;
      return "Servo configuration saved.";
    });
  });
  el("robot-export").addEventListener("click", () => run("Preparing bench sketch…", async () => {
    downloadBlob(await call("robot-firmware", fields(), true), "ESP32-Servo-Bench.zip");
    return "Bench sketch downloaded.";
  }));
  el("telemetry-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Importing serial telemetry…", async () => {
      paint(await call("robot-telemetry", fields({lines: el("telemetry-lines").value, source: "serial_paste"})));
      el("telemetry-lines").value = "";
      return "Servo telemetry recorded.";
    });
  });
  el("telemetry-sample").addEventListener("click", () => {
    renderTelemetry(state.robot.axes.map((axis, index) => ({
      axis: index + 1, pin: axis.pin, armed: false, pulse_us: axis.neutral_us,
      timeout: false, millis: 0, source: "simulation"
    })), true);
  });

  renderVault(config.vault);
  el("vault-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Saving credential…", async () => {
      const name = el("vault-name").value.trim();
      const value = el("vault-value").value;
      el("vault-value").value = "";
      renderVault(await call("vault-set", {name, value}));
      el("vault-name").value = "";
      await refreshCloudAvailability();
      return "Credential saved.";
    });
  });
  renderHardware(state);
}
