const el = (name) => document.getElementById(name);
let config;
let state;
let busy = false;
const letters = ["A", "B", "C"];
const moduleFields = [
  ["name", "Module name", 90, "Front temperature sensor"],
  ["part", "Part number", 150, "BME280 breakout"],
  ["interface", "Interface", 60, "I2C, SPI, UART, ADC, GPIO…"],
  ["wiring", "Pins, supply and signal levels", 500, "SDA GPIO21, SCL GPIO22, 3.3 V, common ground"],
  ["values", "Programming values and units", 700, "Address 0x76, sample every 2 s, alarm at 35 °C"]
];
let moduleRowId = 0;
const modelPreferences = {};
const example = "Make my board print a heartbeat over USB serial every second. Use non-blocking timing so I can add a sensor later. Keep all external outputs inactive.";

function element(tag, value, className) {
  const item = document.createElement(tag);
  if (value) item.textContent = value;
  if (className) item.className = className;
  return item;
}

function option(value, label) {
  const item = element("option", label);
  item.value = value;
  return item;
}

function message(value, error = false) {
  el("status").textContent = value;
  el("status").hidden = !value;
  el("status").classList.toggle("error", error);
}

async function run(label, task) {
  if (busy) return;
  busy = true;
  document.documentElement.setAttribute("aria-busy", "true");
  const controls = [...document.querySelectorAll("button, select, input, textarea")].filter((item) => !item.disabled);
  controls.forEach((item) => { item.disabled = true; });
  message(label);
  try {
    message(await task() || "");
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    controls.forEach((item) => { item.disabled = false; });
    updateControls();
    document.documentElement.removeAttribute("aria-busy");
  }
}

async function call(action, data = {}, binary = false) {
  const response = await fetch("/api/" + action, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Workbench-Token": config.token},
    body: JSON.stringify(data)
  });
  if (!response.ok) throw new Error((await response.json()).error);
  return binary ? response.blob() : response.json();
}

function updateControls() {
  const moduleLimit = el("module-rows").children.length >= 12;
  el("add-module").disabled = moduleLimit;
  el("reuse-module").disabled = moduleLimit || !el("module-memory").value;
  const images = flashFiles();
  const rows = el("flash-pairs").children.length;
  el("prepare").disabled = !images.length || !rows;
  el("add-image").disabled = rows >= images.length;
  el("installed").disabled = !config?.arduino;
  el("ports").disabled = !config?.arduino;
  el("compile").disabled = !config?.arduino;
  el("revision-form").hidden = state?.provider === "starter";
  updateHardwareControls();
}

function refreshBoard() {
  const value = el("board").value;
  el("custom-wrap").hidden = value !== "custom";
  el("custom-board").required = value === "custom";
  el("board-note").textContent = config.boards[value]?.note ||
    "Confirm flash, PSRAM, clock and USB settings in your installed Arduino core.";
}

function refreshProvider() {
  const value = el("provider").value;
  el("model-wrap").hidden = value === "starter";
  el("model").required = value !== "starter";
  el("model").value = modelPreferences[value] ?? config.models[value] ?? "";
  el("ollama-models").replaceChildren(...(value === "ollama" ? config.ollama_models || [] : [])
    .map((name) => option(name, name)));
  el("provider-note").textContent = value === "openai"
    ? (config.openai ? "Cloud provider configured. Project details are sent to OpenAI for generation."
      : "OpenAI needs a server-side API key.")
    : config.ollama ? "Runs on this computer. Enter an installed Ollama model."
      : "Ollama was unavailable when this page loaded. Start Ollama and install the selected model.";
}

function populateBoards(boards = []) {
  const current = el("board").value;
  const available = new Map(Object.entries(config.boards).map(([key, profile]) => [key, profile.name + " · generic"]));
  for (const board of boards) available.set(board.fqbn, board.name);
  el("board").replaceChildren(...[...available].map(([key, name]) => option(key, name)), option("custom", "Custom board ID…"));
  if ([...el("board").options].some((item) => item.value === current)) el("board").value = current;
  refreshBoard();
}

function addModule(module = {}) {
  if (el("module-rows").children.length >= 12) return;
  moduleRowId += 1;
  const card = element("fieldset", "", "module-row");
  const heading = element("legend", "Module " + moduleRowId);
  const fields = element("div", "", "module-fields");
  for (const [key, title, limit, placeholder] of moduleFields) {
    const input = element("input");
    const label = element("label", title);
    input.id = label.htmlFor = "module-" + moduleRowId + "-" + key;
    input.dataset.field = key;
    input.value = module[key] || "";
    input.maxLength = limit;
    input.placeholder = placeholder;
    input.required = key === "name";
    const field = element("div");
    field.append(label, input);
    fields.append(field);
  }
  const remove = element("button", "Remove module", "quiet");
  remove.type = "button";
  remove.addEventListener("click", () => { card.remove(); updateControls(); });
  card.append(heading, fields, remove);
  el("module-rows").append(card);
  updateControls();
}

function setModules(modules) {
  el("module-rows").replaceChildren();
  moduleRowId = 0;
  modules.forEach(addModule);
  updateControls();
}

function readModules() {
  return [...el("module-rows").children].map((row) => Object.fromEntries(
    [...row.querySelectorAll("[data-field]")].map((input) => [input.dataset.field, input.value.trim()])
  ));
}

function showModuleMemory() {
  el("module-memory").replaceChildren(option("", config.module_profiles.length ? "Choose saved settings" : "No saved modules yet"),
    ...config.module_profiles.map((profile, index) => option(String(index),
      [profile.name, profile.part, profile.values || profile.wiring].filter(Boolean).join(" · ").slice(0, 150))));
  updateControls();
}

function rememberModules(modules) {
  const signature = (module) => JSON.stringify(moduleFields.map(([field]) => module[field] || ""));
  const unique = new Map([...modules, ...config.module_profiles].map((module) => [signature(module), module]));
  config.module_profiles = [...unique.values()].slice(0, 100);
  showModuleMemory();
}

function fromProject(project) {
  el("prompt").value = project.context.request;
  el("hardware").value = project.context.board_details;
  setModules(project.context.modules || []);
  el("provider").value = project.provider;
  modelPreferences[project.provider] = project.model;
  refreshProvider();
  const known = [...el("board").options].some((item) => item.value === project.board);
  el("board").value = known ? project.board : "custom";
  el("custom-board").value = known ? "" : project.board;
  refreshBoard();
}

function list(target, values) {
  el(target).replaceChildren(...values.map((value) => element("li", value)));
}

function history() {
  el("history").replaceChildren(option("", "Open a project"), ...config.projects.map((item) => option(item.id, item.title)));
  el("history").value = state?.id || "";
}

function paint(project = null) {
  state = project;
  el("approaches").hidden = !state;
  el("firmware").hidden = !state?.code;
  el("deploy").hidden = !state?.code;
  el("audit").hidden = !state;
  history();
  if (!state) { renderHardware(null); return; }
  const plan = state.plan;
  el("plan-summary").textContent = plan.summary;
  el("other").hidden = plan.status !== "ok" || state.provider === "starter";
  list("plan-checks", plan.checks);
  el("limitations").hidden = !plan.limitations?.length;
  list("plan-limitations", plan.limitations || []);
  el("cards").replaceChildren(...(plan.options || []).map((item, index) => {
    const card = element("article", "", "card");
    const steps = element("ol");
    steps.append(...item.steps.map((step) => element("li", step)));
    const button = element("button", state.choice === letters[index] ? "Regenerate " + letters[index] : "Use " + letters[index], "secondary");
    button.addEventListener("click", () => draft(letters[index]));
    card.append(element("span", letters[index], "tag"), element("h3", item.title), element("p", item.tradeoff), steps, button);
    return card;
  }));
  el("draft-summary").textContent = state.code ? state.choice + " · " + state.summary : "";
  el("code").value = state.code;
  el("draft-checks").hidden = !state.checks.length;
  list("draft-checks", state.checks);
  displayBuild();
  renderHardware(state);
  const builds = state.build_history || [];
  el("build-history").hidden = !builds.length;
  el("recorded-builds").replaceChildren(...builds.map((build) => {
    const row = element("div", "", "recorded-build");
    const info = [new Date(build.time).toLocaleString(), build.status, build.board,
      build.core && "Core " + build.core, build.source?.slice(0, 8)].filter(Boolean).join(" · ");
    const button = element("button", "Export build", "secondary");
    button.addEventListener("click", () => run("Preparing recorded build…", async () => {
      const payload = await call("build-export", fields({revision: build.revision}), true);
      downloadBlob(payload, "Firmware-build-" + build.revision + ".zip");
      return "Recorded build downloaded.";
    }));
    row.append(element("p", info), button);
    return row;
  }));
  el("audit-list").replaceChildren(...state.audit.slice().reverse().map((entry) => {
    const row = element("li");
    row.append(element("strong", entry.event), document.createTextNode(" · " + entry.detail + " · " + new Date(entry.time).toLocaleString()));
    return row;
  }));
}

function displayBuild() {
  if (!state) return;
  const build = state.build;
  const dirty = el("code").value.trim() !== state.code.trim();
  const changed = dirty || (build.fingerprint && build.fingerprint !== state.source_fingerprint);
  el("build-status").textContent = changed ? "Sketch changed"
    : ({passed: "Compile passed", failed: "Compile failed"}[build.status] || "Unverified");
  el("build-log").textContent = build.log || "";
  el("build-log").hidden = !build.log || changed;
  el("diagnostics-wrap").hidden = !build.log || changed;
  if (el("diagnostics-wrap").hidden) el("diagnostics").checked = false;
  el("binaries").hidden = changed || !build.files?.length;
  el("flash-pairs").replaceChildren();
  if (flashFiles().length) addFlashRow();
  el("flash-command").hidden = true;
  updateControls();
}

function flashFiles() {
  const build = state?.build;
  if (!build?.fingerprint || build.fingerprint !== state.source_fingerprint || el("code").value.trim() !== state.code.trim()) return [];
  return (build.files || []).filter((file) => file.endsWith(".bin"));
}

let flashRow = 0;
function addFlashRow() {
  const row = element("div", "", "flash-row");
  const offset = element("input");
  const image = element("select");
  const remove = element("button", "Remove", "secondary");
  const offsetLabel = element("label", "Confirmed image offset");
  const imageLabel = element("label", "Compiled image");
  flashRow += 1;
  offset.id = offsetLabel.htmlFor = "flash-offset-" + flashRow;
  image.id = imageLabel.htmlFor = "flash-image-" + flashRow;
  offset.placeholder = "Hexadecimal offset";
  offset.maxLength = 10;
  image.append(option("", "Choose a binary"), ...flashFiles().map((file) => option(file, file)));
  offsetLabel.append(offset);
  imageLabel.append(image);
  row.append(offsetLabel, imageLabel, remove);
  el("flash-pairs").append(row);
  row.addEventListener("input", () => { el("flash-command").hidden = true; });
  remove.addEventListener("click", () => {
    row.remove();
    el("flash-command").hidden = true;
    updateControls();
  });
  updateControls();
}

function fields(data = {}) {
  return {id: state.id, version: state.version, ...data};
}

async function saveEdit() {
  if (el("code").value.trim() !== state.code.trim()) {
    paint(await call("save", fields({code: el("code").value})));
  }
}

function discardAllowed() {
  return !state?.code || el("code").value.trim() === state.code.trim() || window.confirm("Discard unsaved sketch edits?");
}

function draft(choice, custom = "") {
  if (!discardAllowed()) return;
  run("Generating Arduino sketch…", async () => {
    const result = await call("draft", fields({choice, custom}));
    paint(result);
    if (result.code && !result.notice) el("firmware").scrollIntoView();
    return result.notice || "Arduino sketch ready for review.";
  });
}

async function download(kind) {
  await saveEdit();
  const blob = await call(kind, fields(), true);
  downloadBlob(blob, kind === "export" ? "Arduino-project.zip" : "Firmware-binaries.zip");
  return "Download ready.";
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = element("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function start() {
  const response = await fetch("/api/config");
  if (!response.ok) throw new Error("Could not connect to the local workbench.");
  config = await response.json();
  config.module_profiles ||= [];
  initializeHardware();
  showModuleMemory();
  el("tool-state").textContent = config.arduino ? "Arduino CLI detected" : "Arduino CLI unavailable";
  populateBoards();
  el("provider").value = config.ollama ? "ollama" : config.openai ? "openai" : "starter";
  refreshProvider();
  history();
  updateControls();
  el("generate").disabled = false;
  el("provider").disabled = false;

  el("board").addEventListener("change", refreshBoard);
  el("add-module").addEventListener("click", () => addModule());
  el("module-memory").addEventListener("change", updateControls);
  el("reuse-module").addEventListener("click", () => addModule(config.module_profiles[el("module-memory").value]));
  el("provider").addEventListener("change", refreshProvider);
  el("model").addEventListener("input", () => { modelPreferences[el("provider").value] = el("model").value; });
  el("example").addEventListener("click", () => { el("prompt").value = example; el("prompt").focus(); });
  el("new").addEventListener("click", () => {
    if (!discardAllowed()) return;
    el("planner").reset();
    setModules([]);
    el("provider").value = config.ollama ? "ollama" : config.openai ? "openai" : "starter";
    refreshBoard(); refreshProvider(); paint(); message("");
    el("prompt").focus();
  });
  el("history").addEventListener("change", () => {
    const id = el("history").value;
    if (!id || !discardAllowed()) return history();
    run("Opening project…", async () => {
      const project = await call("project", {id});
      fromProject(project);
      paint(project);
    });
  });
  el("installed").addEventListener("click", () => run("Reading installed boards…", async () => {
    const {boards} = await call("boards");
    populateBoards(boards);
    return boards.length ? "Installed board profiles loaded." : "No ESP32 or ESP8266 profiles found in Arduino CLI.";
  }));
  el("planner").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!discardAllowed()) return;
    run("Generating approaches…", async () => {
      const choice = el("board").value;
      const project = await call("plan", {
        board: choice === "custom" ? el("custom-board").value : choice,
        hardware: el("hardware").value.trim(), prompt: el("prompt").value, modules: readModules(),
        provider: el("provider").value, model: el("model").value
      });
      config.projects.unshift({id: project.id, title: project.context.request.slice(0, 78)});
      rememberModules(project.context.modules || []);
      paint(project);
      el("approaches").scrollIntoView();
      return project.plan.status === "ok" ? "Plan ready." : project.plan.summary;
    });
  });
  el("other").addEventListener("submit", (event) => { event.preventDefault(); draft("Other", el("custom").value); });
  el("code").addEventListener("input", displayBuild);
  el("save").addEventListener("click", () => run("Saving…", async () => { await saveEdit(); return "Sketch saved."; }));
  el("revision-form").addEventListener("submit", (event) => {
    event.preventDefault();
    run("Revising firmware…", async () => {
      await saveEdit();
      const result = await call("revise", fields({revision: el("revision").value, diagnostics: el("diagnostics").checked}));
      paint(result);
      if (!result.notice) el("revision").value = "";
      return result.notice || "Revision saved for review.";
    });
  });
  el("compile").addEventListener("click", () => run("Compiling with Arduino CLI…", async () => {
    if (!window.confirm("Compile this sketch on your computer? Continue after reviewing the code and its library references.")) return "";
    await saveEdit();
    paint(await call("compile", fields()));
    return state.build.status === "passed" ? "Compilation passed." : "Compilation failed. Review the compiler output.";
  }));
  el("export").addEventListener("click", () => run("Preparing project…", () => download("export")));
  el("binaries").addEventListener("click", () => run("Preparing binaries…", () => download("binaries")));
  el("ports").addEventListener("click", () => run("Detecting ports…", async () => {
    const {ports} = await call("ports");
    el("port-list").textContent = ports.map((item) => item.port.address + " · " + (item.port.label || item.port.protocol_label || "Serial")).join("\n");
    el("port-list").hidden = !ports.length;
    if (ports.length === 1) el("port").value = ports[0].port.address;
    return ports.length ? "Port scan complete." : "No ports detected. Check the USB cable and board.";
  }));
  el("port").addEventListener("input", () => { el("flash-command").hidden = true; });
  el("add-image").addEventListener("click", addFlashRow);
  el("prepare").addEventListener("click", () => {
    const port = el("port").value.trim();
    const pairs = [...el("flash-pairs").children].map((row) => [
      row.querySelector("input").value.trim(), row.querySelector("select").value
    ]);
    const valid = pairs.every(([offset, image]) => /^0x[\da-f]{1,8}$/i.test(offset) &&
      /^[\w.-]+\.bin$/i.test(image) && flashFiles().includes(image));
    if (!/^(?:COM[1-9]\d*|\/dev\/[\w./-]+)$/i.test(port) || !pairs.length || !valid) {
      message("Enter a valid serial port and the documented hexadecimal offset for each image.", true);
      return;
    }
    if (new Set(pairs.map(([offset]) => parseInt(offset, 16))).size !== pairs.length) {
      message("Each image needs a different documented offset.", true);
      return;
    }
    const args = pairs.map(([offset, image]) => offset + ' "binaries/' + image + '"').join(" ");
    el("flash-command").textContent = "python -m esptool --port " + port + " write-flash " + args;
    el("flash-command").hidden = false;
    message("Command prepared. Verify all images and offsets before running it in the extracted archive.");
  });
}
document.addEventListener("DOMContentLoaded", () => start().catch((error) => message(error.message, true)));
