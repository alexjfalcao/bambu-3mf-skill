#!/usr/bin/env python3
"""Printer profile, read from the Bambu Studio installed on this machine.

    python3 installed_profile.py h2c            export (or reuse) one profile
    python3 installed_profile.py h2c --refresh  export it again

The skill ships no profile: they belong to Bambu Studio. The first use of each
printer asks the installed program to export its own (a few seconds) and keeps
the result in a local cache, keyed by program and preset version.

Paths, when the program is somewhere unusual:
    BAMBU_STUDIO   the executable
    BBL_DATADIR    its data folder (the one that holds system/BBL)
    BAMBU_3MF_CACHE  where to keep the exported profiles
"""

import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

import resolve_preset

# machine, process and filament presets: 0.4 nozzle, 0.20mm Standard, PLA Basic
PRESETS = {
    "h2c": ("Bambu Lab H2C 0.4 nozzle", "0.20mm Standard @BBL H2C", "Bambu PLA Basic @BBL H2C"),
    "a1": ("Bambu Lab A1 0.4 nozzle", "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1"),
    "p1s": ("Bambu Lab P1S 0.4 nozzle", "0.20mm Standard @BBL X1C",
            "Bambu PLA Basic @BBL P1S 0.4 nozzle"),
    "x1c": ("Bambu Lab X1 Carbon 0.4 nozzle", "0.20mm Standard @BBL X1C",
            "Bambu PLA Basic @BBL X1C"),
}
KINDS = ("machine", "process", "filament")
INSTALL = "Install Bambu Studio (https://bambulab.com/download/studio) and open it once"
CUBE = """solid c
%s
endsolid c
"""


class ProfileError(RuntimeError):
    pass


def find_program():
    given = os.environ.get("BAMBU_STUDIO")
    if given:
        if os.path.isfile(given):
            return given
        raise ProfileError("BAMBU_STUDIO does not point to a file: %s" % given)
    home = os.path.expanduser("~")
    for pattern in (
            "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
            "/Applications/*/BambuStudio.app/Contents/MacOS/BambuStudio",
            home + "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                         "Bambu Studio", "bambu-studio.exe")):
        found = sorted(glob.glob(pattern))
        if found:
            return found[0]
    for name in ("bambu-studio", "BambuStudio"):
        if shutil.which(name):
            return shutil.which(name)
    raise ProfileError("Bambu Studio not found. %s, or set BAMBU_STUDIO to the executable." % INSTALL)


def find_datadir():
    home = os.path.expanduser("~")
    options = [os.environ["BBL_DATADIR"]] if os.environ.get("BBL_DATADIR") else [
        home + "/Library/Application Support/BambuStudio",
        os.path.join(os.environ.get("APPDATA", home), "BambuStudio"),
        home + "/.config/BambuStudio"]
    for d in options:
        if os.path.isdir(os.path.join(d, "system", "BBL", "machine")):
            return d
    raise ProfileError("Bambu Studio presets not found in: %s. %s, or set BBL_DATADIR."
                       % (", ".join(options), INSTALL))


def cache_file(printer, program, datadir):
    root = os.environ.get("BAMBU_3MF_CACHE") or os.path.join(
        os.path.expanduser("~"), ".cache", "bambu-3mf")
    # a new program or a new preset bundle is a new profile
    mark = [program, str(os.path.getmtime(program)), str(PRESETS[printer])]
    index = os.path.join(datadir, "system", "BBL.json")
    if os.path.exists(index):
        with open(index, "rb") as f:
            mark.append(hashlib.sha256(f.read()).hexdigest())
    key = hashlib.sha256("\n".join(mark).encode("utf8")).hexdigest()[:16]
    return os.path.join(root, "%s-%s.json" % (printer, key))


def cube():
    v = [(x, y, z) for z in (0, 10) for y in (0, 10) for x in (0, 10)]
    faces = ((0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
             (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5))
    return CUBE % "\n".join(
        "facet normal 0 0 0\nouter loop\n%s\nendloop\nendfacet"
        % "\n".join("vertex %d %d %d" % v[i] for i in f) for f in faces)


def check(cfg, machine):
    """The tells of a profile that opens and then cannot be sliced."""
    bad = []
    if cfg.get("printer_settings_id") != machine["name"]:
        bad.append("printer_settings_id")
    for k in ("printable_height", "extruder_type", "nozzle_diameter", "machine_start_gcode"):
        if k in machine and cfg.get(k) != machine[k]:
            bad.append(k)
    for k in ("filament_settings_id", "filament_type", "filament_extruder_variant", "printable_area"):
        if not cfg.get(k):
            bad.append(k)
    if bad:
        raise ProfileError("Bambu Studio exported an incomplete profile (%s)" % ", ".join(bad))


def export(printer, program, datadir):
    root = os.path.join(datadir, "system", "BBL")
    with tempfile.TemporaryDirectory() as tmp:
        files, machine = [], None
        for kind, name in zip(KINDS, PRESETS[printer]):
            try:
                cfg = resolve_preset.resolve(kind, name, root)
            except SystemExit as e:
                raise ProfileError("%s. Open Bambu Studio and add this printer (%s)."
                                   % (e, PRESETS[printer][0]))
            machine = machine or cfg
            files.append(os.path.join(tmp, kind + ".json"))
            with open(files[-1], "w", encoding="utf8") as f:
                json.dump(dict(cfg, **{"from": "system"}), f)
        with open(os.path.join(tmp, "cube.stl"), "w") as f:
            f.write(cube())
        out = os.path.join(tmp, "out")
        os.mkdir(out)
        try:
            r = subprocess.run(
                [program, "--datadir", datadir, "--load-settings", ";".join(files[:2]),
                 "--load-filaments", files[2], "--export-3mf", "mold.3mf",
                 "--outputdir", out, os.path.join(tmp, "cube.stl")],
                cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        except subprocess.TimeoutExpired:
            raise ProfileError("Bambu Studio did not answer in 120 s")
        # the exit code lies: only the output file tells
        mold = os.path.join(out, "mold.3mf")
        if not os.path.exists(mold):
            raise ProfileError("Bambu Studio did not export the profile:\n%s"
                               % r.stdout.decode("utf8", "replace")[-800:])
        with zipfile.ZipFile(mold) as z:
            cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf8"))
    check(cfg, machine)
    cfg["filament_ids"] = ["GFA00"]
    return cfg


def installed_profile(printer="h2c", refresh=False):
    """Complete project profile for one filament; ProfileError says what to do."""
    if printer not in PRESETS:
        raise ValueError("printer must be one of %s" % ", ".join(PRESETS))
    program, datadir = find_program(), find_datadir()
    path = cache_file(printer, program, datadir)
    if not refresh and os.path.exists(path):
        with open(path, encoding="utf8") as f:
            return json.load(f)
    cfg = export(printer, program, datadir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = "%s.%d" % (path, os.getpid())
    with open(part, "w", encoding="utf8") as f:
        json.dump(cfg, f)
    os.replace(part, path)          # never leaves half a file behind
    return cfg


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--refresh"]
    if len(args) != 1 or args[0] not in PRESETS:
        raise SystemExit(__doc__)
    try:
        c = installed_profile(args[0], "--refresh" in sys.argv)
    except ProfileError as e:
        raise SystemExit("ERROR: %s" % e)
    print("%s  %d keys, Bambu Studio %s" % (args[0], len(c), c.get("version")))
