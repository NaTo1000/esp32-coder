import base64
import binascii
import hashlib
import io
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import orchestration
import pcb
import robot
from vault import Vault
from engine import BOARDS, FQBN, ai, install_settings, module_limitations, sketch, string

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("ESP32_CODER_DATA", ROOT / ".data"))
PORT = int(os.environ.get("ESP32_CODER_PORT", "8765"))
TOKEN = secrets.token_urlsafe(32)
BUILD_LOCK = threading.Lock()
MAX_BOARD_BYTES = pcb.MAX_BOARD_BYTES
VAULT_PATH = Path(os.environ.get("ESP32_CODER_VAULT",
    Path(os.environ.get("LOCALAPPDATA", DATA)) / "ESP32Coder" / "vault.sqlite3"))
vault = Vault(VAULT_PATH)
install_settings(ROOT)

@contextmanager
def db():
    connection = sqlite3.connect(DATA / "workbench.db")
    try:
        with connection:
            yield connection
    finally:
        connection.close()

def run_ai(kind, provider, model, context):
    if provider != "openai" or os.environ.get("OPENAI_API_KEY"):
        return ai(kind, provider, model, context)
    return ai(kind, provider, model, context, credential=vault.get("openai"))


def board_payload(data):
    encoded = data.get("board")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BOARD_BYTES + 2) // 3):
        raise ValueError("Choose a KiCad board file of at most 5 MiB.")
    try:
        board = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("The board upload is invalid.") from exc
    if not 0 < len(board) <= MAX_BOARD_BYTES:
        raise ValueError("Choose a KiCad board file of at most 5 MiB.")
    return board


def setup():
    (DATA / "builds").mkdir(parents=True, exist_ok=True)
    with db() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, state TEXT NOT NULL)")
        connection.execute("""CREATE TABLE IF NOT EXISTS project_modules (
            project_id TEXT NOT NULL REFERENCES projects(id), position INTEGER NOT NULL,
            profile TEXT NOT NULL, PRIMARY KEY (project_id, position))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS build_history (
            project_id TEXT NOT NULL REFERENCES projects(id), revision INTEGER NOT NULL,
            created_at TEXT NOT NULL, snapshot TEXT NOT NULL, PRIMARY KEY (project_id, revision))""")
        rows = connection.execute("""SELECT id, state FROM projects WHERE json_extract(state, '$.build.status')
            IS NOT NULL AND NOT EXISTS (SELECT 1 FROM build_history WHERE project_id = projects.id)""")
        for project_id, raw in rows:
            state = json.loads(raw)
            if state["build"].get("fingerprint") == fingerprint(state):
                recorded = next((entry["time"] for entry in reversed(state["audit"])
                                 if entry["event"] == "Compile"), datetime.now(timezone.utc).isoformat())
                record_build(connection, state, recorded)


def load(project_id):
    if not isinstance(project_id, str) or not project_id:
        raise ValueError("Choose or create a project first.")
    with db() as connection:
        row = connection.execute("SELECT state FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise ValueError("Project was not found.")
    return json.loads(row[0])

def save(state, event, detail, new=False):
    old_version = state["version"]
    state["version"] += 1
    timestamp = datetime.now(timezone.utc).isoformat()
    state["audit"].append({"time": timestamp, "event": event, "detail": detail})
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if new:
            connection.execute("INSERT INTO projects VALUES (?, ?)", (state["id"], json.dumps(state)))
            connection.executemany("INSERT INTO project_modules VALUES (?, ?, ?)", [
                (state["id"], index, json.dumps(module, sort_keys=True))
                for index, module in enumerate(state["context"].get("modules", []))
            ])
        else:
            count = connection.execute(
                "UPDATE projects SET state = ? WHERE id = ? AND json_extract(state, '$.version') = ?",
                (json.dumps(state), state["id"], old_version)).rowcount
            if not count:
                raise ValueError("This project changed in another tab. Reopen it and retry.")
        if event == "Compile":
            record_build(connection, state, timestamp)
        result = public(state, connection)
    return result

def record_build(connection, state, timestamp):
    connection.execute("INSERT INTO build_history VALUES (?, ?, ?, ?)",
                       (state["id"], state["version"], timestamp, json.dumps(state)))


def module_profiles(connection):
    rows = connection.execute("""SELECT profile FROM project_modules GROUP BY profile
                              ORDER BY max(rowid) DESC LIMIT 100""")
    return [json.loads(row[0]) for row in rows]


def parse_modules(value):
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError("A job can include up to 12 modules.")
    fields = {"part": 150, "interface": 60, "wiring": 500, "values": 700}
    modules = []
    for entry in value:
        if not isinstance(entry, dict):
            raise ValueError("Each module needs a name and its own settings.")
        module = {"name": string(entry.get("name"), 90)}
        module.update({field: string(entry[field], limit) if entry.get(field) else ""
                       for field, limit in fields.items()})
        modules.append(module)
    return modules


def public(state, connection):
    rows = connection.execute("""SELECT revision, created_at,
        json_extract(snapshot, '$.build.status'), json_extract(snapshot, '$.board'),
        json_extract(snapshot, '$.build.fingerprint'), json_extract(snapshot, '$.build.toolchain.version')
        FROM build_history WHERE project_id = ? ORDER BY revision DESC""", (state["id"],))
    history = [{"revision": revision, "time": time, "status": status, "board": board,
                "source": source, "core": core} for revision, time, status, board, source, core in rows]
    return {**{key: value for key, value in state.items() if key != "build_id"},
            "source_fingerprint": fingerprint(state), "build_history": history}


def ollama_models():
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open("http://127.0.0.1:11434/api/tags", timeout=1) as response:
            return [model["name"] for model in json.load(response)["models"]
                    if not model.get("remote_model") and not model.get("remote_host")
                    and not model["name"].lower().endswith(("-cloud", ":cloud"))]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cli_path():
    override = os.environ.get("ARDUINO_CLI")
    if override:
        return override if Path(override).is_file() else shutil.which(override)
    found = shutil.which("arduino-cli")
    if found:
        return found
    for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", "")):
        if base:
            for folder in (Path(base) / "Arduino IDE", Path(base) / "Programs" / "Arduino IDE"):
                candidate = folder / "resources/app/lib/backend/resources/arduino-cli.exe"
                if candidate.is_file():
                    return str(candidate)
    local = Path.home() / ".esp32coder"
    candidate = local / "arduino" / "arduino-cli.exe"
    if candidate.is_file():
        for variable, folder in (("DATA", "arduino-data"), ("DOWNLOADS", "arduino-downloads"),
                                 ("USER", "arduino-user")):
            os.environ.setdefault(f"ARDUINO_DIRECTORIES_{variable}", str(local / folder))
        return str(candidate)
    return None

def cli(*args, timeout=30):
    executable = cli_path()
    if not executable:
        raise ValueError("Arduino CLI is missing. Install it or set ARDUINO_CLI to its executable path.")
    return subprocess.run([executable, *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, check=False)

def checked_json(*args):
    output = cli(*args, "--json")
    if output.returncode:
        raise ValueError((output.stderr or output.stdout or "Arduino CLI command failed.")[-3000:])
    return json.loads(output.stdout)

def board_toolchain(board):
    try:
        detail = checked_json("board", "details", "--fqbn", board)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {}
    return {key: detail[key] for key in ("name", "version") if detail.get(key)}


def fingerprint(state):
    return hashlib.sha256((state["board"] + "\n" + state["code"]).encode()).hexdigest()

def archive(state, artifacts=None):
    stream = io.BytesIO()
    info = {"board": state["board"], "brief": state["context"], "plan": state["plan"],
            "selected_approach": state["approach"], "provider": state["provider"], "model": state["model"],
            "source_sha256": fingerprint(state), "build": state["build"], "checks": state["checks"],
            "orchestration": state.get("orchestration"), "reviews": state.get("reviews"),
            "robot": state.get("robot"), "pcb_order": state.get("pcb_order")}
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("Firmware/Firmware.ino", state["code"])
        bundle.writestr("project.json", json.dumps(info, indent=2))
        bundle.writestr("audit.json", json.dumps(state["audit"], indent=2))
        if artifacts:
            with zipfile.ZipFile(artifacts) as compiled:
                for name in compiled.namelist():
                    bundle.writestr(name, compiled.read(name))
    return stream.getvalue()

def compile_project(state):
    code = sketch(state["code"])
    if not BUILD_LOCK.acquire(blocking=False):
        raise ValueError("Another compile is running. Wait for it to finish.")
    try:
        with tempfile.TemporaryDirectory(prefix="esp32-coder-") as temp:
            folder = Path(temp) / "Firmware"
            folder.mkdir()
            (folder / "Firmware.ino").write_text(code, encoding="utf-8")
            output_dir = Path(temp) / "output"
            output_dir.mkdir()
            try:
                result = cli("compile", "--fqbn", state["board"], "--output-dir", str(output_dir),
                             str(folder), timeout=240)
                artifacts = sorted(item for item in output_dir.iterdir() if item.is_file()
                                   and item.suffix.lower() in {".bin", ".uf2", ".hex"})
                state["build"] = {"status": "failed" if result.returncode else "passed",
                                  "fingerprint": fingerprint(state),
                                  "log": (result.stdout + "\n" + result.stderr).strip()[-15000:],
                                  "files": [item.name for item in artifacts] if not result.returncode else []}
            except subprocess.TimeoutExpired:
                artifacts = []
                state["build"] = {"status": "failed", "fingerprint": fingerprint(state),
                                  "log": "Compilation exceeded four minutes.", "files": []}
            state["build"]["toolchain"] = board_toolchain(state["board"])
            blob = None
            if state["build"]["status"] == "passed" and artifacts:
                build_id = uuid.uuid4().hex
                state["build_id"] = build_id
                blob = DATA / "builds" / f"{build_id}.zip"
                with zipfile.ZipFile(blob, "w", compression=zipfile.ZIP_DEFLATED) as compiled:
                    for item in artifacts:
                        compiled.write(item, f"binaries/{item.name}")
            try:
                return save(state, "Compile", f"{state['build']['status'].capitalize()} · {state['board']}")
            except Exception:
                if blob:
                    blob.unlink(missing_ok=True)
                raise
    finally:
        BUILD_LOCK.release()

def dispatch(action, data):
    if action == "vault-status":
        return vault.status()
    if action == "vault-set":
        return vault.set(data.get("name"), data.get("value"))
    if action == "vault-remove":
        return vault.remove(data.get("name"))
    if action == "pcb-inspect":
        return pcb.inspect(board_payload(data))
    if action == "boards":
        result = checked_json("board", "listall")
        return {"boards": [board for board in result.get("boards", []) if FQBN.fullmatch(board.get("fqbn", ""))]}
    if action == "ports":
        result = checked_json("board", "list")
        return {"ports": result.get("detected_ports", [])}
    if action == "plan":
        board = string(data.get("board"), 220)
        if not FQBN.fullmatch(board):
            raise ValueError("Enter a valid ESP32 or ESP8266 Arduino FQBN.")
        prompt = string(data.get("prompt"), 6500)
        board_details = string(data["hardware"], 1500) if data.get("hardware") else ""
        provider = data.get("provider")
        if not isinstance(provider, str):
            raise ValueError("Choose a supported provider.")
        model = data.get("model") or ""
        profile = BOARDS.get(":".join(board.split(":")[:3]), {})
        modules = parse_modules(data.get("modules", []))
        limitations = module_limitations(modules)
        context = {"request": prompt, "board": board, "board_details": board_details,
                   "reference": profile, "modules": modules, "known_limitations": limitations}
        if provider in {"ollama", "openai"}:
            context["detected_arduino_board"] = board_toolchain(board)
        plan = run_ai("plan", provider, model, context)
        if plan["status"] == "ok":
            plan["limitations"] = list(dict.fromkeys([*limitations, *plan.get("limitations", [])]))
        state = {"id": uuid.uuid4().hex, "version": 0, "context": context, "board": board,
                 "provider": provider, "model": model, "plan": plan, "choice": "", "approach": {},
                 "code": "", "checks": [], "summary": "", "build": {}, "audit": []}
        return save(state, "Plan", f"{provider} · {board} · {plan['status']}", new=True)
    state = load(data.get("id"))
    if action == "project":
        with db() as connection:
            return public(state, connection)
    if data.get("version") != state["version"]:
        raise ValueError("This project changed. Reopen it and retry.")
    if action == "pcb-order":
        status = data.get("status")
        if status not in ("quote_prepared", "quote_requested", "ordered", "received"):
            raise ValueError("Choose a recognized PCBWay order stage.")
        reference = string(data["reference"], 80) if data.get("reference") else ""
        if any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_. " for character in reference):
            raise ValueError("Use only a PCBWay quote or order reference, without links or account details.")
        state["pcb_order"] = {"status": status, "reference": reference}
        return save(state, "PCBWay order record", status.replace("_", " ").capitalize())
    if action == "orchestration-config":
        settings = orchestration.configure(data, ollama_models() or [])
        if state.get("orchestration") != settings:
            state.pop("reviews", None)
        state["orchestration"] = settings
        return save(state, "Review configuration", settings["mode"])
    if action == "orchestration-review":
        roles = orchestration.run_reviews(state, ollama_models() or [], fingerprint(state))
        state["reviews"] = {"fingerprint": fingerprint(state), "roles": roles}
        details = " · ".join(f"{role['role']}: {role['status']} ({role['model']})" for role in roles)
        return save(state, "Local model reviews", details)
    if action == "robot-config":
        profile = robot.configure(data, state["board"])
        if profile["axes"] == state.get("robot", {}).get("axes"):
            profile["telemetry"] = state["robot"]["telemetry"]
        state["robot"] = profile
        return save(state, "Servo bench configuration", f"{len(profile['axes'])} supervised axes")
    if action == "robot-telemetry":
        if not state.get("robot"):
            raise ValueError("Save the servo bench configuration first.")
        records = robot.telemetry(state["robot"], data)
        state["robot"]["telemetry"] = (state["robot"]["telemetry"] + records)[-100:]
        return save(state, "Servo bench telemetry", f"{len(records)} readings · {records[0]['source']}")
    if action in {"draft", "revise"}:
        if state["plan"]["status"] != "ok":
            raise ValueError("Start a new plan before drafting.")
        if action == "draft":
            choice = data.get("choice")
            if choice == "Other":
                approach = {"title": "Custom approach", "instruction": string(data.get("custom"), 2200)}
            elif choice in ("A", "B", "C"):
                approach = state["plan"]["options"][ord(choice) - ord("A")]
            else:
                raise ValueError("Choose an approach.")
        else:
            choice, approach = state["choice"], state["approach"]
            if not choice:
                raise ValueError("Generate a draft before revising.")
        context = {**state["context"], "choice": choice, "approach": approach}
        if state["provider"] in {"ollama", "openai"}:
            context["detected_arduino_board"] = board_toolchain(state["board"])
        if action == "revise":
            context.update({"revision": string(data.get("revision"), 4200), "current_code": state["code"]})
            if data.get("diagnostics") and state["build"].get("fingerprint") == fingerprint(state):
                context["compiler_output"] = state["build"].get("log", "")
        draft = run_ai("draft", state["provider"], state["model"], context)
        if draft["status"] == "declined":
            return {**save(state, "Request declined", draft["summary"]), "notice": draft["summary"]}
        if action == "revise" and draft["code"] == state["code"]:
            raise ValueError("The model returned the same sketch. Rephrase the change or try a different model.")
        state.update({"choice": choice, "approach": approach, "code": draft["code"], "checks": draft["checks"],
                      "summary": draft["summary"], "build": {}})
        detail = f"{choice} · {draft['summary']}"
        if action == "revise":
            detail += f" · Requested: {context['revision']}"
        return save(state, "Revision" if action == "revise" else "Draft", detail)
    if action == "save":
        state["code"] = sketch(data.get("code"))
        return save(state, "Edit", "Saved sketch changes.")
    if action == "compile":
        return compile_project(state)
    raise ValueError("Unknown action.")

class Handler(BaseHTTPRequestHandler):
    def respond(self, data, kind="application/json; charset=utf-8", status=200, filename=None):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return self.headers.get("Host") in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def do_GET(self):
        if not self.allowed():
            return self.respond({"error": "Loopback only."}, status=403)
        web = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
               "/app.js": ("app.js", "text/javascript"), "/hardware.js": ("hardware.js", "text/javascript")}
        if self.path in web:
            name, content = web[self.path]
            return self.respond((ROOT / "web" / name).read_bytes(), content + "; charset=utf-8")
        if self.path == "/api/config":
            with db() as connection:
                states = [json.loads(row[0]) for row in connection.execute("SELECT state FROM projects ORDER BY rowid DESC")]
                profiles = module_profiles(connection)
            models = ollama_models()
            recommended = "qwen2.5-coder:3b"
            installed = models or []
            local_default = recommended if recommended in installed else next(iter(installed), recommended)
            vault_status = vault.status()
            return self.respond({"kicad": bool(pcb.discover()), "vault": vault_status, "token": TOKEN, "boards": BOARDS, "module_profiles": profiles, "arduino": bool(cli_path()),
                                 "openai": bool(os.environ.get("OPENAI_API_KEY")) or "openai" in vault_status["names"],
                                 "openai_env": bool(os.environ.get("OPENAI_API_KEY")), "ollama": models is not None,
                                 "ollama_models": installed,
                                 "models": {"ollama": os.environ.get("OLLAMA_MODEL", local_default),
                                            "openai": os.environ.get("OPENAI_MODEL", "gpt-5-mini")},
                                 "projects": [{"id": s["id"], "title": s["context"]["request"][:78]} for s in states]})
        self.respond({"error": "Unknown route."}, status=404)

    def do_POST(self):
        if not self.allowed() or self.headers.get("X-Workbench-Token") != TOKEN:
            return self.respond({"error": "Reload this local page and retry."}, status=403)
        try:
            action = self.path.removeprefix("/api/")
            limit = 7 * 1024 * 1024 if action in {"pcb-inspect", "pcb-gerbers"} else 524288
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= limit:
                raise ValueError("Request is empty or too large.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Request must be an object.")
            if action == "pcb-design":
                return self.respond(pcb.design(data), "application/octet-stream", filename="ESP32-carrier.kicad_pcb")
            if action == "pcb-gerbers":
                if data.get("reviewed") is not True:
                    raise ValueError("Review the board, its signal mapping, and vendor rules before Gerber export.")
                return self.respond(pcb.manufacture(board_payload(data)), "application/zip",
                                    filename="ESP32-Gerbers.zip")
            if action == "robot-firmware":
                state = load(data.get("id"))
                if not state.get("robot"):
                    raise ValueError("Save the servo bench configuration first.")
                if data.get("version") != state["version"]:
                    raise ValueError("The bench configuration changed. Reopen the project before exporting.")
                return self.respond(robot.firmware_bundle(state["robot"], state["board"]), "application/zip",
                                    filename="ESP32-servo-bench.zip")
            if action == "build-export":
                with db() as connection:
                    row = connection.execute("SELECT snapshot FROM build_history WHERE project_id = ? AND revision = ?",
                                             (data.get("id"), data.get("revision"))).fetchone()
                if row is None:
                    raise ValueError("Recorded build was not found.")
                snapshot = json.loads(row[0])
                compiled = (DATA / "builds" / (snapshot["build_id"] + ".zip")
                            if snapshot["build"].get("files") else None)
                if compiled and not compiled.is_file():
                    compiled = None
                return self.respond(archive(snapshot, compiled), "application/zip",
                                    filename=f"Firmware-build-{snapshot['version']}.zip")
            if action in {"export", "binaries"}:
                state = load(data.get("id"))
                sketch(state["code"])
                if action == "binaries":
                    if not state["build"].get("files") or state["build"].get("fingerprint") != fingerprint(state):
                        raise ValueError("Compile this sketch before exporting firmware.")
                    blob = archive(state, DATA / "builds" / (state["build_id"] + ".zip"))
                else:
                    blob = archive(state)
                return self.respond(blob, "application/zip", filename=f"Firmware-{action}.zip")
            self.respond(dispatch(action, data))
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "Local tool or file operation failed. Check installation and permissions."
            self.respond({"error": message}, status=400)
        except Exception:
            self.respond({"error": "Unexpected workbench error. Check the local terminal."}, status=500)
            raise

if __name__ == "__main__":
    setup()
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        print(f"ESP32 Coder running at http://127.0.0.1:{PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
