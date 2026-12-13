"""Editable ESP32 header carriers and local KiCad fabrication checks."""

import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile


MAX_BOARD_BYTES = 5 * 1024 * 1024
HEADER_SPACING = 2.54
PLOT_LAYERS = ("F.Mask", "B.Mask", "F.Silkscreen", "B.Silkscreen", "Edge.Cuts")
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^\s()"]+')
NET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+./-]{0,17}\Z")


def discover():
    """Return the local KiCad CLI path, if installed."""
    override = os.environ.get("KICAD_CLI")
    if override:
        return shutil.which(override)
    binary = shutil.which("kicad-cli")
    if binary:
        return binary
    if os.name == "nt":
        roots = [
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "KiCad",
            Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "KiCad",
        ]
        candidates = [
            candidate
            for root in roots
            for candidate in (root / "bin" / "kicad-cli.exe", *root.glob("*/bin/kicad-cli.exe"))
            if candidate.is_file()
        ]
        if candidates:
            def version(candidate):
                return tuple(int(part) for part in re.findall(r"\d+", candidate.parent.parent.name))

            return str(max(candidates, key=version))
    return None


def _quote(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _identifier():
    return f"(tstamp {uuid.uuid4()})"


def _header(reference, x, y, pins):
    count = len(pins)
    base = f"ESP32Coder_Header_1x{count:02d}_P2.54mm"
    last = (count - 1) * HEADER_SPACING
    rows = [
        f'(footprint "{base}" (layer "F.Cu")'
        f' (at {x} {y}) {_identifier()}',
        '  (attr through_hole)',
        f'  (fp_text reference "{reference}" (at 0 -2.3) (layer "F.SilkS")'
        f' (effects (font (size 0.9 0.9) (thickness 0.15))) {_identifier()})',
        f'  (fp_text value "{base}" (at 0 {last + 2.3:.2f}) (layer "F.Fab")'
        f' (effects (font (size 0.9 0.9) (thickness 0.15))) {_identifier()})',
    ]
    for layer, margin, width in (("F.CrtYd", 1.8, 0.05), ("F.Fab", 1.25, 0.1)):
        rows.append(
            f'  (fp_rect (start {-margin} {-margin}) (end {margin} {last + margin:.2f})'
            f' (stroke (width {width}) (type solid)) (fill none) (layer "{layer}") {_identifier()})'
        )
    for index, pin in enumerate(pins, 1):
        shape = "rect" if index == 1 else "oval"
        local_y = HEADER_SPACING * (index - 1)
        rows.append(
            f'  (pad "{index}" thru_hole {shape} (at 0 {local_y:.2f}) (size 1.7 1.7)'
            f' (drill 1) (layers "*.Cu" "*.Mask") (net {index} {_quote(pin)}) {_identifier()})'
        )
    rows.append(")")
    return rows


def _pcb_text(label, x, y, size):
    return (
        f'  (gr_text {_quote(label)} (at {x:.2f} {y:.2f}) (layer "F.SilkS")'
        f' (effects (font (size {size} {size}) (thickness 0.14))) {_identifier()})'
    )


def design(data):
    """Create a two-layer board with one-to-one routed, labeled 2.54 mm headers."""
    if not isinstance(data, dict):
        raise ValueError("Enter a carrier title and pin labels.")
    title = data.get("title") or "ESP32 carrier"
    if not isinstance(title, str) or len(title) > 48 or not title.isprintable() or not title.strip():
        raise ValueError("Enter a printable carrier title of at most 48 characters.")
    pins = data.get("pins")
    if not isinstance(pins, list) or not 2 <= len(pins) <= 16:
        raise ValueError("Enter 2 to 16 ordered pin or net labels.")
    if any(not isinstance(pin, str) or not NET_NAME.fullmatch(pin) for pin in pins):
        raise ValueError("Pin labels must be 1–18 characters and use letters, digits, _, +, ., / or -.")
    if len({pin.casefold() for pin in pins}) != len(pins):
        raise ValueError("Use distinct pin labels. This carrier connects each header pin one-to-one.")

    left_x, right_x, first_y = 95, 117, 50
    bottom = first_y + (len(pins) - 1) * HEADER_SPACING + 4
    rows = [
        '(kicad_pcb (version 20221018) (generator "esp32-coder")',
        '  (general (thickness 1.6))',
        '  (paper "A4")',
        f'  (title_block (title {_quote(title.strip())}))',
        '  (layers',
        '    (0 "F.Cu" signal) (31 "B.Cu" signal)',
        '    (36 "B.SilkS" user "B.Silkscreen") (37 "F.SilkS" user "F.Silkscreen")',
        '    (38 "B.Mask" user) (39 "F.Mask" user) (44 "Edge.Cuts" user)',
        '    (46 "B.CrtYd" user "B.Courtyard") (47 "F.CrtYd" user "F.Courtyard")',
        '    (48 "B.Fab" user) (49 "F.Fab" user)',
        '  )',
        '  (setup (pad_to_mask_clearance 0))',
        '  (net 0 "")',
    ]
    rows.extend(f"  (net {index} {_quote(pin)})" for index, pin in enumerate(pins, 1))
    rows.extend("  " + item for item in _header("J1", left_x, first_y, pins))
    rows.extend("  " + item for item in _header("J2", right_x, first_y, pins))
    rows += [
        f'  (gr_rect (start 90 44) (end 122 {bottom:.2f})'
        f' (stroke (width 0.05) (type solid)) (fill none) (layer "Edge.Cuts") {_identifier()})',
        _pcb_text("ESP32 CARRIER", 106, 46.5, 1.0),
    ]
    for index, pin in enumerate(pins, 1):
        y = first_y + (index - 1) * HEADER_SPACING
        rows.append(
            f'  (segment (start {left_x} {y:.2f}) (end {right_x} {y:.2f})'
            f' (width 0.4) (layer "F.Cu") (net {index}) {_identifier()})'
        )
        rows.append(_pcb_text(pin, 106, y, 0.8))
    rows.append(")")
    return ("\n".join(rows) + "\n").encode("utf-8")


def _board_text(board):
    if not isinstance(board, bytes) or not 0 < len(board) <= MAX_BOARD_BYTES:
        raise ValueError("Choose a KiCad .kicad_pcb file of up to 5 MiB.")
    try:
        text = board.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Choose a UTF-8 KiCad .kicad_pcb file.") from exc
    if not re.match(r"\s*\(kicad_pcb(?:\s|\()", text):
        raise ValueError("Choose an editable KiCad .kicad_pcb board file.")
    return text


def _copper_layers(text):
    depth = 0
    section = False
    layer_name = False
    copper = []
    tokens = iter(token[0] for token in TOKEN.finditer(text))
    for token in tokens:
        if token == "(":
            depth += 1
            if depth == 2:
                section = next(tokens, None) == "layers"
            elif depth == 3 and section:
                layer_name = True
        elif token == ")":
            if section and depth == 2:
                break
            depth -= 1
        elif section and depth == 3 and layer_name and token.startswith('"'):
            name = token[1:-1]
            if name in ("F.Cu", "B.Cu") or re.fullmatch(r"In(?:[1-9]|[12]\d|30)\.Cu", name):
                copper.append(name)
            layer_name = False
    if not {"F.Cu", "B.Cu"}.issubset(copper) or len(set(copper)) != len(copper):
        raise ValueError("The board must declare valid, distinct KiCad copper layers.")
    return copper


def _cli(executable, directory, *args, allowed=(0,)):
    try:
        result = subprocess.run(
            [executable, *args], cwd=directory, capture_output=True, encoding="utf-8",
            errors="replace", timeout=120, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("KiCad did not finish in two minutes.") from exc
    except OSError as exc:
        raise ValueError("Could not run KiCad. Check the local KiCad CLI installation.") from exc
    if result.returncode not in allowed:
        detail = (result.stderr.strip() or result.stdout.strip())[:500]
        raise ValueError(f"KiCad could not process the board. {detail}".strip())
    return result


def _drc(executable, folder, board_path):
    report_path = folder / "drc.json"
    result = _cli(
        executable, folder, "pcb", "drc", "--format", "json", "--severity-all",
        "--exit-code-violations", "--output", str(report_path), str(board_path),
        allowed=(0, 5),
    )
    try:
        raw = json.loads(report_path.read_text(encoding="utf-8-sig"))
        sections = ("violations", "unconnected_items", "schematic_parity")
        if not all(isinstance(raw[key], list) for key in sections):
            raise TypeError("Invalid report section")
        findings = [(key, item) for key in sections for item in raw[key]]
        errors = sum(key == "unconnected_items" or item["severity"] != "warning"
                     for key, item in findings)
        warnings = len(findings) - errors
        messages = [f'{item["severity"].capitalize()}: {item["description"]}' for _, item in findings[:25]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("KiCad did not provide a readable design-rule report.") from exc
    if result.returncode == 5 and not findings:
        raise ValueError("KiCad reported violations without a readable design-rule result.")
    summary = f"KiCad {raw.get('kicad_version', '')}: {errors} error(s), {warnings} warning(s)."
    if len(findings) > len(messages):
        messages.append(f"{len(findings) - len(messages)} more finding(s). Run DRC in KiCad for the full report.")
    return {"passed": errors == 0, "errors": errors, "warnings": warnings,
            "report": "\n".join([summary, *messages])}


def _find_cli():
    executable = discover()
    if not executable:
        raise ValueError("Install KiCad 8 or later, or set KICAD_CLI to the local kicad-cli executable.")
    return executable


def inspect(board_bytes):
    """Run KiCad DRC, retaining warnings and blocking unconnected items or errors."""
    _board_text(board_bytes)
    executable = _find_cli()
    with tempfile.TemporaryDirectory(prefix="esp32-pcb-") as directory:
        folder = Path(directory)
        board = folder / "esp32-carrier.kicad_pcb"
        board.write_bytes(board_bytes)
        return _drc(executable, folder, board)


def manufacture(board_bytes):
    """Create a Gerber/Excellon ZIP, only once the exact board passes blocking DRC."""
    text = _board_text(board_bytes)
    layers = (*_copper_layers(text), *PLOT_LAYERS)
    executable = _find_cli()
    with tempfile.TemporaryDirectory(prefix="esp32-pcb-") as directory:
        folder = Path(directory)
        board = folder / "esp32-carrier.kicad_pcb"
        board.write_bytes(board_bytes)
        drc = _drc(executable, folder, board)
        if not drc["passed"]:
            raise ValueError(f"Gerber export blocked by design-rule errors.\n{drc['report']}")
        plot = folder / "fab"
        plot.mkdir()
        output = str(plot) + os.sep
        _cli(executable, folder, "pcb", "export", "gerbers", "--no-protel-ext",
             "--layers", ",".join(layers), "--output", output, str(board))
        _cli(executable, folder, "pcb", "export", "drill", "--format", "excellon",
             "--excellon-units", "mm", "--excellon-separate-th", "--output", output, str(board))
        gerbers = sorted(plot.glob("*.gbr"))
        for layer in layers:
            aliases = {layer.replace(".", "_")}
            if layer.endswith(".Silkscreen"):
                aliases.add(layer.replace(".Silkscreen", "_SilkS"))
            if not any(path.stem.rsplit("-", 1)[-1] in aliases and path.stat().st_size
                       for path in gerbers):
                raise ValueError(f"KiCad did not create the required {layer} Gerber.")
        drills = sorted(plot.glob("*.drl"))
        if not drills and re.search(r'\((?:via|pad\s+"[^"]*"\s+(?:thru_hole|np_thru_hole))\b', text):
            raise ValueError("KiCad did not create the required Excellon drill output.")
        result = io.BytesIO()
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for file in (*gerbers, *drills, *sorted(plot.glob("*.gbrjob"))):
                bundle.write(file, file.name)
        return result.getvalue()
