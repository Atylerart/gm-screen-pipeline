#!/usr/bin/env python3
"""Build GM's Screen for macOS (Apple Silicon): dist/GMScreen-<version>-mac-arm64.zip

The zip holds GMScreen.app (drag it to Applications) and "Read Me First.txt". The app carries its own
Python 3.13 + PySide6 runtime, so the Mac needs nothing installed. On first start (and after every update)
GM's Screen offers to install the Blender add-ons, the Painter plugin and the Unreal bridge, like the
Windows Setup does.

Runs on Linux or macOS:
    python installer/mac/build_mac.py --addon <game_art_setup folder> --shot-addon <shot_setup folder>

Needs:
  * Python 3.13 to run this (it also precompiles the .py files; another version skips that step)
  * zig as a C compiler for the launcher: `pip install ziglang` (or zig on PATH). Without it the prebuilt
    installer/mac/GMScreen launcher is used.
  * Internet the first time: conda.anaconda.org (Python runtime from conda-forge, osx-arm64) and pypi.org
    (PySide6, shiboken6, zstandard, av). Downloads are cached in installer/mac/build/cache and checked against
    the SHA-256 pins below.
  * Build on a local disk (not a network or cloud drive).

Not done here (needs a Mac and an Apple Developer ID): code signing and notarization. The app is
unsigned except for the linker's ad-hoc signatures, so macOS asks once before it opens it (see the read-me).

PySide6 6.12 needs macOS 14 (Sonoma) or newer.
"""
import argparse
import compileall
import hashlib
import os
import plistlib
import py_compile
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(os.path.dirname(HERE))           # gm_screen/
WIN_INSTALLER = os.path.dirname(HERE)                  # gm_screen/installer (licenses)
BUILD = os.path.join(HERE, "build")
CACHE = os.path.join(BUILD, "cache")
STAGE = os.path.join(BUILD, "stage")
DIST = os.path.join(HERE, "dist")
sys.path.insert(0, HERE)
import macho  # noqa: E402

ARCH = "arm64"
CPU = macho.CPU_ARM64
ZIG_TARGET = "aarch64-macos.14.0"
MIN_MACOS = "14.0"
PY_VER = "3.13"
BUNDLE_ID = "com.team6.gmscreen"
CONDA = "https://conda.anaconda.org/conda-forge/osx-arm64/"
CONDA_PKGS = [  # (file, sha256) - python + the libraries its modules link to (no tk, no icu)
    ("python-3.13.18-h7ab1b9b_101_cp313.conda", "132c882d488b6db48d3e4221b82561c562e11be355bba4225000df6e2d0585ec"),
    ("libpython-3.13.18-h356d4a8_101_cp313.conda", "7b93f71d205f97a2fc9e701b9a35a12791cd69060d650f92171ddcc6cba271ea"),
    ("bzip2-1.0.8-h4e30115_10.conda", "8ec22f0ba25cbfc2e64d70cf29459eccd7ffdf6436f6a6ff15bbfef799f7d4f6"),
    ("libexpat-2.11.0-h367fcd6_0.conda", "d65a925b2a1c9356d37ee9417ff6e03bf31b91dfb0c3dc519ca5948488b17305"),
    ("libffi-3.7.0-h47dc5ef_1.conda", "2783389a7b9dda04c62cc54c6bbeb03dd3cef24b3fc642715d02a3fa19464a9a"),
    ("liblzma-5.8.5-hd9a3630_0.conda", "f56c8d1f6e7ec1bc37642a5c9d00f161320130f0f496d9a552d8b4d3a548d601"),
    ("libmpdec-4.0.0-h84a0fba_2.conda", "04cc136c5a956a73aa14e0a160b5822b0b29714e67b299fa1b1fd16dbcba5366"),
    ("libsqlite-3.55.0-hcf5279c_100.conda", "271255af7c1a7d5fb9dcc5d626124249a1fab51d3b8241fcaf2e2aa0ae4745cc"),
    ("libzlib-1.3.2-hd9a3630_4.conda", "0e4f1c06ab6a229b88e87ae0bb0359303cd6ee0d61e26bdeb93fd63e4c321d6e"),
    ("openssl-3.5.10-hbc83236_0.conda", "f0505bc05209132b50f7256f3c8a379748fcbe5b0d22bf5c7b08825adca28322"),
]
WHEELS = [  # (project, version, file, sha256)
    ("pyside6-essentials", "6.12.1", "pyside6_essentials-6.12.1-cp310-abi3-macosx_14_0_universal2.whl",
     "57145211a3d42fef0e03053e2e95558e9f46e719a7144533b04d50820666c66c"),
    ("shiboken6", "6.12.1", "shiboken6-6.12.1-cp310-abi3-macosx_14_0_universal2.whl",
     "65674daaf4722d392c7d01859bf26a38e878a7a7d9d49ae2a8eba49ff70df084"),
    ("zstandard", "0.26.0", "zstandard-0.26.0-cp313-cp313-macosx_11_0_arm64.whl",
     "884483bc654d345b70a8e219a5711967366d5ee9f5eb4e3e73702f66a0c6ed6d"),
    ("av", "19.0.2", "av-19.0.2-cp312-abi3-macosx_14_0_arm64.whl",
     "b0dff6dfcc6ff9944fbbff15bc4ee2d90a2c1695d493bdea96e86f48823e9feb"),
]

# --- Python runtime: what to leave out -------------------------------------------------------------------
LIB_DROP = ["ensurepip", "venv", "idlelib", "tkinter", "turtledemo", "test", "pydoc_data", "lib2to3",
            f"config-{PY_VER}-darwin", "turtle.py"]
DYNLOAD_DROP = re.compile(r"^(_test\w*|_tkinter|xx\w*|_ctypes_test|_xxtestfuzz|_curses\w*|readline)\.cpython")
SITE_DROP = re.compile(r"^(pip|setuptools|wheel)([-_.].*)?$", re.I)
PY_LIB_KEEP = re.compile(r"^lib(python3\.13|ssl\.3|crypto\.3|ffi\.8|expat\.1|lzma\.5|bz2\.1\.0\.8|bz2|mpdec\.4|"
                         r"sqlite3|sqlite3\.\d+|z\.1|z\.1\.\d+\.\d+)\.dylib$")

# --- what the app needs from Qt: QtCore, QtGui, QtWidgets (+ platform / style / image format plugins) ----
QT_KEEP_MODULES = {"QtCore", "QtGui", "QtWidgets"}
QT_KEEP_FRAMEWORKS = {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtDBus"}   # Svg: svg icons; DBus: QtGui needs it
QT_KEEP_PLUGINS = {
    "platforms": {"libqcocoa.dylib", "libqoffscreen.dylib", "libqminimal.dylib"},
    "styles": {"libqmacstyle.dylib"},
    "imageformats": {"libqgif.dylib", "libqicns.dylib", "libqico.dylib", "libqjpeg.dylib", "libqsvg.dylib",
                     "libqtga.dylib", "libqtiff.dylib", "libqwbmp.dylib", "libqwebp.dylib", "libqmacheif.dylib",
                     "libqmacjp2.dylib"},
    "iconengines": {"libqsvgicon.dylib"},
}
PYSIDE_DROP_DIRS = {"qml", "translations", "metatypes", "include", "typesystems", "glue", "scripts", "doc",
                    "resources", "libexec", "Assistant.app", "Designer.app", "Linguist.app"}
DROP_EXT = {".pyi", ".a", ".h", ".pxd", ".c", ".prl", ".cmake", ".pc"}


def log(msg):
    print(msg, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name, url, digest):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name)
    if os.path.isfile(path) and sha256(path) == digest:
        return path
    url = url() if callable(url) else url
    log(f"download {name}")
    tmp = path + ".part"
    with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    got = sha256(tmp)
    if got != digest:
        os.remove(tmp)
        sys.exit(f"SHA-256 mismatch for {name}: got {got}, expected {digest}")
    os.replace(tmp, path)
    return path


def wheel_url(project, version, filename):
    import json
    with urllib.request.urlopen(f"https://pypi.org/pypi/{project}/{version}/json", timeout=60) as r:
        data = json.load(r)
    for u in data["urls"]:
        if u["filename"] == filename:
            return u["url"]
    sys.exit(f"{filename} not found on pypi.org")


def rm(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.remove(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def extract_conda(pkg, dest):
    """A .conda file is a zip holding pkg-*.tar.zst (the files) and info-*.tar.zst (metadata)."""
    import zstandard
    with zipfile.ZipFile(pkg) as z:
        for n in z.namelist():
            if n.startswith("pkg-") and n.endswith(".tar.zst"):
                with z.open(n) as fh:
                    reader = zstandard.ZstdDecompressor().stream_reader(fh)
                    with tarfile.open(fileobj=reader, mode="r|") as t:
                        t.extractall(dest, filter="tar")


def extract_wheel(whl, dest):
    with zipfile.ZipFile(whl) as z:
        for info in z.infolist():
            out = os.path.join(dest, info.filename)
            if info.is_dir():
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                os.chmod(out, mode | 0o644)


def app_version():
    text = open(os.path.join(SRC, "gmscreen", "core", "constants.py"), encoding="utf-8").read()
    return re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M).group(1)


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------
def stage_python(contents):
    tmp = os.path.join(BUILD, "conda")
    rm(tmp)
    for name, digest in CONDA_PKGS:
        extract_conda(fetch(name, CONDA + name, digest), tmp)
    home = os.path.join(contents, "Resources", "python")
    os.makedirs(os.path.join(home, "lib"))
    lib = os.path.join(tmp, "lib")
    for name in os.listdir(lib):            # the dylibs (real files; conda's version symlinks are dropped)
        p = os.path.join(lib, name)
        if PY_LIB_KEEP.match(name) and not os.path.islink(p):
            shutil.copy2(p, os.path.join(home, "lib", name))
    for name in os.listdir(lib):            # a symlinked name some module needs: copy the target under it
        p = os.path.join(lib, name)
        if PY_LIB_KEEP.match(name) and os.path.islink(p) and not os.path.exists(os.path.join(home, "lib", name)):
            shutil.copy2(os.path.realpath(p), os.path.join(home, "lib", name))
    shutil.copytree(os.path.join(lib, f"python{PY_VER}"), os.path.join(home, "lib", f"python{PY_VER}"),
                    symlinks=False, ignore=shutil.ignore_patterns("__pycache__"))
    pylib = os.path.join(home, "lib", f"python{PY_VER}")
    for name in LIB_DROP:
        rm(os.path.join(pylib, name))
    dyn = os.path.join(pylib, "lib-dynload")
    for name in os.listdir(dyn):
        if DYNLOAD_DROP.match(name):
            rm(os.path.join(dyn, name))
    site = os.path.join(pylib, "site-packages")
    for name in os.listdir(site):
        if SITE_DROP.match(name) or name == "conda-site.pth":   # .pth: conda build-machine paths
            rm(os.path.join(site, name))
    os.makedirs(os.path.join(contents, "Resources", "licenses"), exist_ok=True)
    shutil.copy2(os.path.join(pylib, "LICENSE.txt"), os.path.join(contents, "Resources", "licenses",
                                                                   "Python-LICENSE.txt"))
    rm(tmp)
    return site


def prune_pyside(site):
    pyside = os.path.join(site, "PySide6")
    for name in os.listdir(pyside):
        path = os.path.join(pyside, name)
        stem = name.split(".")[0]
        if os.path.isdir(path):
            if name in PYSIDE_DROP_DIRS:
                rm(path)
            continue
        if (os.path.splitext(name)[1] in DROP_EXT or name == "py.typed" or name.endswith(".json")
                or "." not in name   # tools: uic, rcc, lupdate, qmllint... (executables)
                or (name.endswith(".abi3.so") and stem.startswith("Qt") and stem not in QT_KEEP_MODULES)
                or name.startswith("libpyside6qml")):
            rm(path)
    qt = os.path.join(pyside, "Qt")
    for name in os.listdir(qt):
        if name not in ("lib", "plugins"):
            rm(os.path.join(qt, name))
    qlib = os.path.join(qt, "lib")
    for name in os.listdir(qlib):
        if not (name.endswith(".framework") and name[:-10] in QT_KEEP_FRAMEWORKS):
            rm(os.path.join(qlib, name))
    plugins = os.path.join(qt, "plugins")
    for sub in os.listdir(plugins):
        keep = QT_KEEP_PLUGINS.get(sub)
        if keep is None:
            rm(os.path.join(plugins, sub))
            continue
        for f in os.listdir(os.path.join(plugins, sub)):
            if f not in keep:
                rm(os.path.join(plugins, sub, f))
    for d, dirs, files in os.walk(qlib):    # framework headers, cmake and module files are build-time only
        for name in list(dirs):
            if name in ("Headers", "cmake"):
                rm(os.path.join(d, name))
                dirs.remove(name)
    for pkg in ("shiboken6", "zstandard", "av"):
        for d, _, files in os.walk(os.path.join(site, pkg)):
            for name in files:
                if os.path.splitext(name)[1] in DROP_EXT or name == "py.typed":
                    rm(os.path.join(d, name))
    rm(os.path.join(site, "shiboken6", "include"))
    for name in os.listdir(site):
        if name.endswith(".dist-info"):
            rm(os.path.join(site, name, "sboms"))
            rm(os.path.join(site, name, "RECORD"))


def stage_app(resources, addons):
    """Same layout as the Windows install's app folder: app/gm_screen.py, app/gmscreen, app/integrations."""
    app = os.path.join(resources, "app")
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
    if subprocess.run([sys.executable, os.path.join(SRC, "tools", "sync_shared.py"), "--check"]).returncode:
        sys.exit("Shared modules differ from GM's Screen's: run tools/sync_shared.py first.")
    shutil.copytree(os.path.join(SRC, "gmscreen", "ue_bridge"), os.path.join(app, "integrations", "unreal"),
                    ignore=ignore)
    shutil.rmtree(os.path.join(app, "gmscreen", "ue_bridge"), ignore_errors=True)
    lic = os.path.join(WIN_INSTALLER, "licenses")
    for name in os.listdir(lic):
        shutil.copy2(os.path.join(lic, name), os.path.join(resources, "licenses", name))


def find_zig():
    z = shutil.which("zig")
    if z:
        return [z]
    try:
        import ziglang  # noqa: F401
        return [sys.executable, "-m", "ziglang"]
    except ImportError:
        return None


def launcher(contents, include_dir):
    prebuilt = os.path.join(HERE, "GMScreen")
    zig = find_zig()
    if zig:
        out = os.path.join(BUILD, "GMScreen")
        subprocess.run(zig + ["cc", "-target", ZIG_TARGET, "-O2", "-Wall", "-I", include_dir,
                              os.path.join(HERE, "launcher.c"), "-o", out], check=True)
        shutil.copy2(out, prebuilt)
        log("launcher built with zig")
    elif not os.path.isfile(prebuilt):
        sys.exit("No zig (pip install ziglang) and no prebuilt installer/mac/GMScreen")
    dst = os.path.join(contents, "MacOS", "GMScreen")
    os.makedirs(os.path.dirname(dst))
    shutil.copy2(prebuilt, dst)
    os.chmod(dst, 0o755)


def python_include(contents):
    """Headers for the launcher build, from the conda package (not shipped in the app)."""
    tmp = os.path.join(BUILD, "include")
    if not os.path.isfile(os.path.join(tmp, f"python{PY_VER}", "Python.h")):
        rm(tmp)
        x = os.path.join(BUILD, "conda_inc")
        rm(x)
        extract_conda(fetch(CONDA_PKGS[0][0], CONDA + CONDA_PKGS[0][0], CONDA_PKGS[0][1]), x)
        shutil.copytree(os.path.join(x, "include"), tmp)
        rm(x)
    return os.path.join(tmp, f"python{PY_VER}")


# ---------------------------------------------------------------------------
# Mach-O: thin to arm64, check every link resolves inside the bundle or to macOS
# ---------------------------------------------------------------------------
def walk_files(root):
    for d, _, files in os.walk(root):
        for name in files:
            yield os.path.join(d, name)


def thin_and_check(contents):
    images = {}
    saved = 0
    for path in walk_files(contents):
        if os.path.islink(path):
            continue
        with open(path, "rb") as f:
            head = f.read(8)
        if macho.kind(head + b"\0" * 8) is None:
            continue
        data = open(path, "rb").read()
        k = macho.kind(data)
        if k == "fat":
            t = macho.thin(data, CPU)
            if t is None:
                sys.exit(f"no {ARCH} code in {path}")
            with open(path, "wb") as f:
                f.write(t)
            saved += len(data) - len(t)
            data = t
        elif k == "thin" and struct.unpack("<i", data[4:8])[0] & 0xFFFFFFFF != CPU:
            sys.exit(f"wrong architecture: {path}")
        images[path] = macho.info(data)
    log(f"thinned to {ARCH}: {saved / 1e6:.0f} MB saved, {len(images)} Mach-O files")
    problems = []
    for path, inf in images.items():
        if not inf["signed"]:
            problems.append(f"unsigned (arm64 code must be at least ad-hoc signed): {rel(path, contents)}")
        loader = os.path.dirname(path)
        rpaths = [r.replace("@loader_path", loader).replace("@executable_path", os.path.join(contents, "MacOS"))
                  for r in inf["rpaths"]]
        for dep, weak in inf["deps"]:
            if dep.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if dep.startswith("@rpath/"):
                cands = [os.path.join(r, dep[7:]) for r in rpaths]
            elif dep.startswith("@loader_path/"):
                cands = [os.path.join(loader, dep[13:])]
            elif dep.startswith("@executable_path/"):
                cands = [os.path.join(contents, "MacOS", dep[17:])]
            else:
                cands = []
            if not any(os.path.isfile(os.path.normpath(c)) for c in cands) and not weak:
                problems.append(f"{rel(path, contents)} -> {dep} not found")
    # Python extension modules do not link libpython: they need its symbols from the process (the launcher
    # loads it with RTLD_GLOBAL), which is how conda-forge and python.org builds work.
    if problems:
        sys.exit("Mach-O check failed:\n  " + "\n  ".join(problems[:40]))
    log("Mach-O check: every library link resolves inside the app or to macOS")


def rel(p, start):
    return os.path.relpath(p, start)


# ---------------------------------------------------------------------------
# Bundle metadata
# ---------------------------------------------------------------------------
def make_icns(src_png, out):
    """.icns with PNG entries 128-1024 px, drawn by installer/tools/make_icon.py when PySide6 is available here,
    else the app's 256 px PNG alone."""
    tags = {128: "ic07", 256: "ic08", 512: "ic09", 1024: "ic10"}
    pngs = {}
    try:
        sys.path.insert(0, os.path.join(WIN_INSTALLER, "tools"))
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QGuiApplication
        _app = QGuiApplication.instance() or QGuiApplication(["x", "-platform", "offscreen"])  # noqa: F841
        import make_icon
        for px, tag in tags.items():
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            make_icon.draw(px).save(buf, "PNG")
            pngs[tag] = bytes(buf.data())
        log("icon drawn at 128-1024 px")
    except Exception as e:  # noqa: BLE001
        log(f"icon: using the 256 px PNG ({e})")
        pngs["ic08"] = open(src_png, "rb").read()
    body = b"".join(t.encode() + struct.pack(">I", len(d) + 8) + d for t, d in pngs.items())
    with open(out, "wb") as f:
        f.write(b"icns" + struct.pack(">I", len(body) + 8) + body)


def write_plist(contents, version):
    numeric = ".".join((re.findall(r"\d+", version) + ["0", "0", "0"])[:3])
    info = {
        "CFBundleName": "GM's Screen",
        "CFBundleDisplayName": "GM's Screen",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": "GMScreen",
        "CFBundleIconFile": "gmscreen.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": numeric,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleDevelopmentRegion": "en",
        "LSMinimumSystemVersion": MIN_MACOS,
        "LSArchitecturePriority": [ARCH],
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSHumanReadableCopyright": "Team6",
        # Shown by macOS when GM's Screen controls other apps (opening files in Blender, Unreal, Painter).
        "NSAppleEventsUsageDescription": "GM's Screen opens your project files in Blender, Painter and Unreal.",
        "NSDocumentsFolderUsageDescription": "GM's Screen installs the Painter plugin and Unreal bridge in "
                                             "Documents, and reads projects stored there.",
        "NSDesktopFolderUsageDescription": "GM's Screen reads projects stored on the Desktop.",
        "NSDownloadsFolderUsageDescription": "GM's Screen reads projects stored in Downloads.",
        "NSNetworkVolumesUsageDescription": "GM's Screen reads projects stored on network drives.",
        "NSRemovableVolumesUsageDescription": "GM's Screen reads projects stored on external drives.",
        "NSLocalNetworkUsageDescription": "GM's Screen talks to Unreal Editor, Blender and Painter on this Mac "
                                          "(Unreal remote execution uses a local multicast).",
    }
    with open(os.path.join(contents, "Info.plist"), "wb") as f:
        plistlib.dump(info, f)
    with open(os.path.join(contents, "PkgInfo"), "w") as f:
        f.write("APPL????")


def precompile(contents):
    if sys.version_info[:2] != tuple(int(x) for x in PY_VER.split(".")):
        log(f"skip precompile: this is Python {sys.version_info[0]}.{sys.version_info[1]}, the bundle is {PY_VER}")
        return
    skip = re.compile(r"[/\\]integrations[/\\]")
    for d in (os.path.join(contents, "Resources", "python", "lib", f"python{PY_VER}"),
              os.path.join(contents, "Resources", "app")):
        ok = compileall.compile_dir(d, quiet=1, workers=0, rx=skip,
                                    invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        if not ok:
            log(f"note: some files in {d} did not compile (test-only files); they are not used")


READ_ME = """GM's Screen {version} for Mac (Apple Silicon, macOS 14 Sonoma or newer)

INSTALL
1. Drag GMScreen.app into your Applications folder (replace the old one when you update).
2. The app is not signed by Apple, so macOS blocks it the first time. Pick ONE of these:

   a) Terminal (always works). Paste this line and press Return:
        xattr -dr com.apple.quarantine /Applications/GMScreen.app
      Then open GM's Screen normally.

   b) System Settings. Double-click GMScreen.app, click Done on the warning, then open
      System Settings > Privacy & Security, scroll down to "GMScreen was blocked..." and click
      Open Anyway, then Open. If macOS instead says the app "is damaged", use a) - it is not damaged,
      that is how macOS words it for apps that are not signed.

3. On first start (and after each update) GM's Screen offers to install the Blender add-ons
   (Game Art Setup, Shot Setup), the Substance 3D Painter plugin and the Unreal Editor bridge.
   Close Blender first so the add-ons can be switched on for you. You can run it again any time:
   Settings > Integrations > Install / update.

Where things go
  App settings      ~/Library/Application Support/GMScreen
  Logs              ~/Library/Logs/GMScreen/gmscreen.log
  Blender add-ons   ~/Library/Application Support/Blender/<version>/scripts/addons
  Painter plugin    ~/Documents/Adobe/Adobe Substance 3D Painter/python/startup
  Unreal bridge     ~/Documents/UnrealEngine/Python

UNINSTALL
  Settings > Integrations > Remove (removes the add-ons, plugin and bridge), then move
  GMScreen.app to the Trash. Delete ~/Library/Application Support/GMScreen to remove settings too.

Licenses: GMScreen.app/Contents/Resources/licenses
"""


def zip_app(app_dir, version, out):
    """Zip with Unix permissions so the launcher stays executable after Finder unzips it."""
    rm(out)
    base = os.path.dirname(app_dir)
    t = time.localtime()[:6]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        info = zipfile.ZipInfo("Read Me First.txt", t)
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, READ_ME.format(version=version).replace("\n", "\n"))
        for d, dirs, files in os.walk(app_dir):
            dirs.sort()
            r = os.path.relpath(d, base)
            info = zipfile.ZipInfo(r + "/", t)
            info.external_attr = (stat.S_IFDIR | 0o755) << 16 | 0x10
            z.writestr(info, b"")
            for name in sorted(files):
                p = os.path.join(d, name)
                info = zipfile.ZipInfo(os.path.join(r, name), t)
                info.create_system = 3   # Unix: macOS Archive Utility then honours the permissions
                mode = 0o755 if os.access(p, os.X_OK) else 0o644
                info.external_attr = (stat.S_IFREG | mode) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(p, "rb") as f:
                    z.writestr(info, f.read())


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
    log(f"GM's Screen {version} for macOS {ARCH}")

    rm(STAGE)
    app_dir = os.path.join(STAGE, "GMScreen.app")
    contents = os.path.join(app_dir, "Contents")
    os.makedirs(os.path.join(contents, "Resources"))
    site = stage_python(contents)
    for p, v, f, d in WHEELS:
        extract_wheel(fetch(f, lambda p=p, v=v, f=f: wheel_url(p, v, f), d), site)
    prune_pyside(site)
    stage_app(os.path.join(contents, "Resources"), addons)
    launcher(contents, python_include(contents))
    thin_and_check(contents)
    make_icns(os.path.join(SRC, "gmscreen", "resources", "gmscreen.png"),
              os.path.join(contents, "Resources", "gmscreen.icns"))
    write_plist(contents, version)
    precompile(contents)

    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, f"GMScreen-{version}-mac-{ARCH}.zip")
    zip_app(app_dir, version, out)
    if not args.keep_stage:
        rm(STAGE)
    log(f"\n{out}\n{os.path.getsize(out) / 1e6:.1f} MB  sha256 {sha256(out)}")


if __name__ == "__main__":
    main()
