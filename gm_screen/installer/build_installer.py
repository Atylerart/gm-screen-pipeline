#!/usr/bin/env python3
"""Build the GM's Screen Windows installer: dist/GMScreen-Setup-<version>.exe

The installer carries its own Python 3.13 + PySide6 runtime, so the target PC needs nothing installed.
It installs per user (no admin) to %LOCALAPPDATA%\\Programs\\GMScreen, and optionally the Blender add-ons
(Game Art Setup, Shot Setup) and the Substance 3D Painter plugin.

Runs on Windows or Linux:
    python installer/build_installer.py --addon <game_art_setup folder> --shot-addon <shot_setup folder>

Needs:
  * Python 3.13 to run this (it also precompiles the .py files; another version skips that step)
  * NSIS 3.08+ (makensis on PATH, or the default Windows install folder)
  * Internet the first time: api.nuget.org (Python) and pypi.org (PySide6, shiboken6, zstandard, av).
    Downloads are cached in installer/build/cache and checked against the SHA-256 pins below.
  * Optional: MinGW-w64 (x86_64-w64-mingw32-gcc) to rebuild launcher/GMScreen.exe; otherwise the
    prebuilt one in installer/launcher is used.

To update the runtime: change the pins below (version, file name, SHA-256 from pypi.org / nuget.org).
"""
import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)
BUILD = os.path.join(HERE, "build")
CACHE = os.path.join(BUILD, "cache")
STAGE = os.path.join(BUILD, "stage")
DIST = os.path.join(HERE, "dist")

PY_TAG = "313"
PYTHON = ("python.3.13.17.nupkg", "https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg",
          "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5")
WHEELS = [  # (project, version, file, sha256)
    ("pyside6-essentials", "6.12.1", "pyside6_essentials-6.12.1-cp310-abi3-win_amd64.whl",
     "b5b31abbf2d5c64e8b756d81b198744ef62b0a3c47f0e33ca87523fdd369a9ea"),
    ("shiboken6", "6.12.1", "shiboken6-6.12.1-cp310-abi3-win_amd64.whl",
     "2f1946526681a6b18c5cb9bc3dd40c30d1eb1e074d5ae092ab05ecdd9b50b8ff"),
    ("zstandard", "0.26.0", "zstandard-0.26.0-cp313-cp313-win_amd64.whl",
     "48e60b83d172f2f47223d906937d8a82e59c03cee79edea749e2cd90cb679f9d"),
    # PyAV + its FFmpeg build (av.libs): reads ref movies for shot thumbnails, frame rate and length (VFX)
    ("av", "19.0.2", "av-19.0.2-cp312-abi3-win_amd64.whl",
     "3ce5a1d7b916d13c16ac58f1756f0fee4af2d53f02bc1403e18550b50d375a22"),
]

# --- what the app needs from Qt: QtCore, QtGui, QtWidgets (+ image format / platform plugins) ---------
QT_KEEP_MODULES = {"QtCore", "QtGui", "QtWidgets"}
QT_KEEP_DLLS = {"Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Svg.dll"}   # Svg: svg icon/image plugins
QT_KEEP_PLUGINS = {
    "platforms": {"qwindows.dll", "qoffscreen.dll", "qminimal.dll"},
    "styles": {"qmodernwindowsstyle.dll"},
    "imageformats": {"qgif.dll", "qicns.dll", "qico.dll", "qjpeg.dll", "qsvg.dll", "qtga.dll", "qtiff.dll",
                     "qwbmp.dll", "qwebp.dll"},
    "iconengines": {"qsvgicon.dll"},
}
PYSIDE_DROP_DIRS = {"qml", "translations", "metatypes", "include", "typesystems", "glue", "scripts", "doc", "lib",
                    "resources"}
MSVC_EXTRAS = {"vcamp140.dll", "vccorlib140.dll", "vcomp140.dll"}        # not imported by anything we keep
DROP_EXT = {".pyi", ".lib", ".exe"}
LIB_DROP = ["ensurepip", "venv", "idlelib", "tkinter", "turtledemo", "test", "pydoc_data", "lib2to3"]
SITE_DROP = re.compile(r"^(pip|setuptools|wheel)([-_.].*)?$", re.I)

# DLL names that must come from the bundle (anything else is expected to be part of Windows)
BUNDLED_FAMILY = re.compile(r"^(python\d*|qt6\w*|pyside6\w*|shiboken6\w*|msvcp140\w*|vcruntime140\w*|concrt140|"
                            r"libssl\S*|libcrypto\S*|libffi\S*|sqlite3|"
                            r"(avcodec|avformat|avutil|avdevice|avfilter|swscale|swresample)-\S+|"
                            r"lib(x264|x265|dav1d|opus|vpx|webp|sharpyuv|svtav1enc|vmaf|vpl|iconv|gcc_s_seh|stdc\+\+|"
                            r"winpthread)\S*|zlib1\S*)\.dll$", re.I)
AV_DROP_EXT = {".pyi", ".pxd", ".c", ".h"}


def log(msg):
    print(msg, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name, url, digest):
    """Cached download checked against the pinned SHA-256. url may be a function that returns it."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name)
    if not (os.path.isfile(path) and sha256(path) == digest):
        if callable(url):
            url = url()
        log(f"download {url}")
        tmp = path + ".part"
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        got = sha256(tmp)
        if got != digest:
            os.remove(tmp)
            sys.exit(f"SHA-256 mismatch for {name}: got {got}, pinned {digest}")
        os.replace(tmp, path)
    return path


def wheel_url(project, version, filename):
    import json
    with urllib.request.urlopen(f"https://pypi.org/pypi/{project}/{version}/json", timeout=60) as r:
        data = json.load(r)
    for u in data["urls"]:
        if u["filename"] == filename:
            return u["url"]
    sys.exit(f"{filename} not found on PyPI")


def extract(zip_path, dest, prefix=""):
    """Extract members under `prefix` (stripped) into dest, refusing paths that escape dest."""
    root = os.path.realpath(dest)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename
            if not name.startswith(prefix) or name.endswith("/"):
                continue
            rel_name = name[len(prefix):]
            out = os.path.realpath(os.path.join(dest, *rel_name.split("/")))
            if not out.startswith(root + os.sep):
                sys.exit(f"unsafe path in {zip_path}: {name}")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)


def rm(path):
    if os.path.isdir(path):
        shutil.rmtree(path)
    elif os.path.exists(path):
        os.remove(path)


# ---------------------------------------------------------------------------
# PE import check: every DLL our binaries import must be in the bundle or be a Windows DLL
# ---------------------------------------------------------------------------
def pe_imports(path):
    with open(path, "rb") as f:
        data = f.read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return [], []
    nsec, = struct.unpack_from("<H", data, pe + 6)
    optsize, = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    magic, = struct.unpack_from("<H", data, opt)
    ddir = opt + (112 if magic == 0x20B else 96)
    secs = []
    for i in range(nsec):
        vsize, va, rawsize, rawptr = struct.unpack_from("<IIII", data, opt + optsize + 40 * i + 8)
        secs.append((va, max(vsize, rawsize), rawptr))

    def off(rva):
        for va, size, raw in secs:
            if va <= rva < va + size:
                return rva - va + raw
        return None

    def cstr(o):
        return data[o:data.index(b"\0", o)].decode("ascii", "replace")

    def table(index, entry_size, name_field):
        rva, _ = struct.unpack_from("<II", data, ddir + 8 * index)
        names, o = [], off(rva) if rva else None
        while o is not None:
            name_rva = struct.unpack_from("<I", data, o + name_field)[0]
            if not name_rva:
                break
            no = off(name_rva)
            if no is not None:
                names.append(cstr(no))
            o += entry_size
        return names

    return table(1, 20, 12), table(13, 32, 4)


def check_imports(stage):
    have, binaries = set(), []
    for d, _, files in os.walk(stage):
        for f in files:
            low = f.lower()
            if low.endswith((".dll", ".pyd", ".exe")):
                binaries.append(os.path.join(d, f))
                if low.endswith(".dll"):
                    have.add(low)
    missing, system = {}, set()
    for b in binaries:
        if os.sep + "integrations" + os.sep in b:
            continue
        imports, delayed = pe_imports(b)
        for dll in imports + delayed:
            low = dll.lower()
            if low in have:
                continue
            if BUNDLED_FAMILY.match(low):
                missing.setdefault(low, []).append(os.path.relpath(b, stage))
            else:
                system.add(low)
    if missing:
        for dll, users in sorted(missing.items()):
            log(f"MISSING {dll} (needed by {', '.join(users[:4])})")
        sys.exit("Pruned too much: the files above are needed.")
    log(f"import check ok: {len(binaries)} binaries; Windows DLLs used: "
        f"{', '.join(sorted(s for s in system if not s.startswith(('api-ms-', 'ext-ms-'))))}")


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------
def app_version():
    text = open(os.path.join(SRC, "gmscreen", "core", "constants.py"), encoding="utf-8").read()
    return re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M).group(1)


def stage_python(nupkg):
    extract(nupkg, STAGE, "tools/")
    for name in ("include", "libs", "pythonw.exe"):
        rm(os.path.join(STAGE, name))
    lib = os.path.join(STAGE, "Lib")
    for name in LIB_DROP:
        rm(os.path.join(lib, name))
    site = os.path.join(lib, "site-packages")
    for name in os.listdir(site):
        if SITE_DROP.match(name):
            rm(os.path.join(site, name))
    os.makedirs(os.path.join(STAGE, "licenses"), exist_ok=True)
    os.replace(os.path.join(STAGE, "LICENSE.txt"), os.path.join(STAGE, "licenses", "Python-LICENSE.txt"))
    with open(os.path.join(STAGE, f"python{PY_TAG}._pth"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write("Lib\nDLLs\nLib\\site-packages\napp\nimport site\n")


def prune_pyside(site):
    pyside = os.path.join(site, "PySide6")
    for name in os.listdir(pyside):
        path = os.path.join(pyside, name)
        stem, ext = os.path.splitext(name)
        if os.path.isdir(path):
            if name in PYSIDE_DROP_DIRS:
                rm(path)
            elif name == "plugins":
                for sub in os.listdir(path):
                    keep = QT_KEEP_PLUGINS.get(sub)
                    if keep is None:
                        rm(os.path.join(path, sub))
                        continue
                    for f in os.listdir(os.path.join(path, sub)):
                        if f not in keep:
                            rm(os.path.join(path, sub, f))
            continue
        drop = (ext.lower() in DROP_EXT or name in MSVC_EXTRAS or name == "opengl32sw.dll"
                or (ext == ".pyd" and stem.startswith("Qt") and stem not in QT_KEEP_MODULES)
                or (ext == ".dll" and stem.startswith("Qt6") and name not in QT_KEEP_DLLS)
                or stem.startswith("pyside6qml") or name == "py.typed")
        if drop:
            rm(path)
    shiboken = os.path.join(site, "shiboken6")
    for name in os.listdir(shiboken):
        if name == "include" or os.path.splitext(name)[1] in DROP_EXT or name in MSVC_EXTRAS or name == "py.typed":
            rm(os.path.join(shiboken, name))
    for name in os.listdir(site):
        if name.endswith(".dist-info"):
            rm(os.path.join(site, name, "sboms"))
            rm(os.path.join(site, name, "RECORD"))   # files were removed; RECORD would be wrong
    zstd = os.path.join(site, "zstandard")
    for name in os.listdir(zstd):
        if name.endswith(".pyi") or name == "py.typed":
            rm(os.path.join(zstd, name))
    for d, _, files in os.walk(os.path.join(site, "av")):     # build / typing files, not used at run time
        for name in files:
            if os.path.splitext(name)[1].lower() in AV_DROP_EXT or name == "py.typed":
                rm(os.path.join(d, name))


def stage_app(addons):
    """addons: {module folder name: source folder} of the Blender add-ons to bundle."""
    app = os.path.join(STAGE, "app")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    os.makedirs(app)
    for name in ("gm_screen.py", "README.md"):
        shutil.copy2(os.path.join(SRC, name), app)
    shutil.copytree(os.path.join(SRC, "gmscreen"), os.path.join(app, "gmscreen"), ignore=ignore)
    core = open(os.path.join(SRC, "gmscreen", "core", "pipeline_core.py"), "rb").read()
    for module, src in addons.items():
        dst = os.path.join(app, "integrations", "blender", module)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.zip"))
        if open(os.path.join(dst, "pipeline_core.py"), "rb").read() != core:
            sys.exit(f"{module}/pipeline_core.py differs from GM's Screen's (gmscreen/core/pipeline_core.py). "
                     "Run tools/sync_shared.py first.")
    # Shared round-trip modules must match too (tools/sync_shared.py copies them).
    if subprocess.run([sys.executable, os.path.join(SRC, "tools", "sync_shared.py"), "--check"]).returncode:
        sys.exit("Shared modules differ from GM's Screen's: run tools/sync_shared.py first.")
    # Unreal bridge (installed per user into Documents/UnrealEngine/Python)
    shutil.copytree(os.path.join(SRC, "gmscreen", "ue_bridge"), os.path.join(app, "integrations", "unreal"),
                    ignore=ignore)
    shutil.rmtree(os.path.join(app, "gmscreen", "ue_bridge"), ignore_errors=True)
    for name in os.listdir(os.path.join(HERE, "licenses")):
        shutil.copy2(os.path.join(HERE, "licenses", name), os.path.join(STAGE, "licenses", name))


def launcher():
    ldir = os.path.join(HERE, "launcher")
    exe = os.path.join(ldir, "GMScreen.exe")
    gcc, windres = shutil.which("x86_64-w64-mingw32-gcc"), shutil.which("x86_64-w64-mingw32-windres")
    if gcc and windres:
        res = os.path.join(BUILD, "launcher.res")
        subprocess.run([windres, "launcher.rc", "-O", "coff", "-o", res], cwd=ldir, check=True)
        subprocess.run([gcc, "-O2", "-s", "-Wall", "-municode", "-mwindows", "launcher.c", res, "-o", exe],
                       cwd=ldir, check=True)
        log("launcher rebuilt")
    elif not os.path.isfile(exe):
        sys.exit("No MinGW-w64 and no prebuilt launcher/GMScreen.exe")
    shutil.copy2(exe, os.path.join(STAGE, "GMScreen.exe"))


def precompile():
    if sys.version_info[:2] != (3, int(PY_TAG[1:])):
        log(f"skip precompile: this is Python {sys.version_info[0]}.{sys.version_info[1]}, the bundle is 3.{PY_TAG[1:]} "
            "(the app compiles on first start instead)")
        return
    import compileall
    import py_compile
    skip = re.compile(r"[/\\]integrations[/\\]")
    for d in ("Lib", "app"):
        ok = compileall.compile_dir(os.path.join(STAGE, d), quiet=1, workers=0, rx=skip,
                                    invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
        if not ok:
            log(f"note: some files in {d} did not compile (Python 2 / test-only files); they are not used")


def nsis_lists():
    """Top-level install content -> uninstall commands (the uninstaller removes exactly what we install)."""
    lines = []
    for name in sorted(os.listdir(STAGE)):
        if os.path.isdir(os.path.join(STAGE, name)):
            lines.append(f'  RMDir /r "$INSTDIR\\{name}"')
        else:
            lines.append(f'  Delete "$INSTDIR\\{name}"')
    path = os.path.join(BUILD, "remove_files.nsh")
    with open(path, "w", encoding="utf-8") as f:
        f.write("; generated by build_installer.py\n!macro REMOVE_INSTALLED_FILES\n" + "\n".join(lines) +
                "\n!macroend\n")
    return path


def find_makensis():
    found = shutil.which("makensis")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base and os.path.isfile(os.path.join(base, "NSIS", "makensis.exe")):
            return os.path.join(base, "NSIS", "makensis.exe")
    sys.exit("makensis not found: install NSIS 3 (https://nsis.sourceforge.io) or add it to PATH")


def has_amd64_stubs(makensis):
    base = os.path.dirname(os.path.realpath(makensis))
    for stubs in (os.path.join(base, "Stubs"), os.path.join(base, "..", "share", "nsis", "Stubs"),
                  "/usr/share/nsis/Stubs", "/usr/local/share/nsis/Stubs"):
        if os.path.isfile(os.path.join(stubs, "lzma_solid-amd64-unicode")):
            return True
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--addon", required=True, help="the game_art_setup add-on folder")
    ap.add_argument("--shot-addon", required=True, help="the shot_setup add-on folder")
    ap.add_argument("--keep-stage", action="store_true", help="leave build/stage for inspection")
    args = ap.parse_args()
    addons = {}
    for module, path in (("game_art_setup", args.addon), ("shot_setup", args.shot_addon)):
        path = os.path.abspath(path)
        if not os.path.isfile(os.path.join(path, "__init__.py")) or os.path.basename(path) != module:
            sys.exit(f"--{'addon' if module == 'game_art_setup' else 'shot-addon'} must be the {module} folder")
        addons[module] = path
    version = app_version()
    log(f"GM's Screen {version}")

    nupkg = fetch(PYTHON[0], PYTHON[1], PYTHON[2])
    wheels = [fetch(f, lambda p=p, v=v, f=f: wheel_url(p, v, f), d) for p, v, f, d in WHEELS]

    rm(STAGE)
    os.makedirs(STAGE)
    stage_python(nupkg)
    site = os.path.join(STAGE, "Lib", "site-packages")
    for w in wheels:
        extract(w, site)
    prune_pyside(site)
    stage_app(addons)
    launcher()
    check_imports(STAGE)
    precompile()

    makensis = find_makensis()
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, f"GMScreen-Setup-{version}.exe")
    numeric = ".".join((re.findall(r"\d+", version) + ["0", "0", "0", "0"])[:4])
    defines = {"VERSION": version, "VERSION4": numeric, "STAGE": STAGE, "OUTFILE": out,
               "ICON": os.path.join(SRC, "gmscreen", "resources", "gmscreen.ico"), "REMOVE_LIST": nsis_lists()}
    if has_amd64_stubs(makensis):
        defines["AMD64"] = "1"
    cmd = [makensis, "-V3", "-NOCD"] + [f"-D{k}={v}" for k, v in defines.items()] + [
        os.path.join(HERE, "gmscreen.nsi")]
    subprocess.run(cmd, check=True, cwd=HERE)
    if not args.keep_stage:
        rm(STAGE)
    log(f"\n{out}\n{os.path.getsize(out) / 1e6:.1f} MB  sha256 {sha256(out)}")


if __name__ == "__main__":
    main()
