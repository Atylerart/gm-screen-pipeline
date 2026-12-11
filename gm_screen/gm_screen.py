"""GM's Screen - entry point.

Run with Python 3.13 + PySide6 (run_gm_screen.bat), or installed: GMScreen.exe runs this file with the bundled
Python. Without a console (GMScreen.exe / pythonw), output and errors go to the log file
(%LOCALAPPDATA%\\GMScreen\\logs\\gmscreen.log on Windows).

--publish-trigger      called by Plastic's after-clientcheckin trigger: queue the check-in for publishing, start the
                       worker, return at once (no window)
--publish-worker       publish everything queued, then exit (no window)

GMS_SETTINGS=<path>    use another settings.json (tests)
GMS_SELFTEST=<png>     save a screenshot of the main window a moment after start, then quit (install test)
"""
import os
import sys
import threading
import time
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Set by the macOS app's launcher (GMScreen.app/Contents/MacOS/GMScreen). Removed at once so Blender, Painter and
# Unreal started from GM's Screen do not inherit it.
MAC_APP = os.environ.pop("GMS_LAUNCHER", "") == "mac"
EXIT_REPORTED = 3   # error already shown to the user; GMScreen.exe shows its own box for other non-zero codes
FREEZE_S = 10       # the window not answering this long writes every thread's stack to the log
_log_path = ""


def _fix_std_handles():
    """Windows GUI process (GMScreen.exe, pythonw, a Plastic trigger): the standard handles are missing or invalid.
    Python's subprocess then fails with "[WinError 6] The handle is invalid" whenever it redirects only some of a
    child's streams (e.g. capture_output without stdin), and console tools like cm can fail the same way. Point
    every missing standard handle at NUL once, for this process and everything it starts."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.GetStdHandle.argtypes = [wintypes.DWORD]
        k32.GetFileType.argtypes = [wintypes.HANDLE]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
        invalid = wintypes.HANDLE(-1).value
        for std, access in ((-10, 0x80000000), (-11, 0x40000000), (-12, 0x40000000)):   # in, out, err
            h = k32.GetStdHandle(std & 0xFFFFFFFF)
            if h and h != invalid and k32.GetFileType(h) != 0:
                continue                                   # a real handle: leave it alone
            nul = k32.CreateFileW("NUL", access, 3, None, 3, 0, None)   # share read|write, OPEN_EXISTING
            if nul and nul != invalid:
                k32.SetStdHandle(std & 0xFFFFFFFF, nul)
    except Exception:  # noqa: BLE001 - never stop the app from starting over this
        pass


def _setup_logging():
    """No console (GMScreen.exe, pythonw): send print output, tracebacks and Qt warnings to the log file."""
    global _log_path
    from gmscreen.core.util import log_dir
    _log_path = os.path.join(log_dir(), "gmscreen.log")
    # Windows GUI (GMScreen.exe, pythonw): no stdout/stderr at all. macOS app opened from the Finder or Dock:
    # stdout/stderr are /dev/null. Started from a terminal: keep printing there.
    no_console = sys.stdout is None or sys.stderr is None
    if MAC_APP and not getattr(sys.stderr, "isatty", lambda: False)():
        no_console = True
        sys.stdout = sys.stderr = None
    if not no_console:
        return
    try:
        if os.path.isfile(_log_path):
            os.replace(_log_path, _log_path[:-4] + ".prev.log")   # keep the previous session
    except OSError:
        pass   # another GM's Screen has it open: append to it
    try:
        f = open(_log_path, "a", encoding="utf-8", errors="backslashreplace", buffering=1)
    except OSError:
        return
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f


def _write_log(text):
    try:
        if sys.stderr is not None:
            sys.stderr.write(text if text.endswith("\n") else text + "\n")
            sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def _error_box(title, text, details=""):
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        if QApplication.instance() is not None:
            box = QMessageBox(QMessageBox.Critical, title, text)
            if details:
                box.setDetailedText(details)
            box.exec()
            return
    except Exception:  # noqa: BLE001
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
        except Exception:  # noqa: BLE001
            pass
    elif sys.platform == "darwin":
        try:
            import subprocess
            msg = text.replace("\\", "/").replace('"', "'")
            subprocess.run(["/usr/bin/osascript", "-e", f'display alert "{title}" message "{msg}" as critical'],
                           timeout=600)
        except Exception:  # noqa: BLE001
            pass


def _install_excepthooks():
    showing = []

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        _write_log(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Unhandled error\n{text}")
        if issubclass(etype, KeyboardInterrupt) or showing or threading.current_thread() is not threading.main_thread():
            return
        showing.append(1)
        try:
            _error_box("GM's Screen", f"Something went wrong:\n{etype.__name__}: {value}\n\n"
                                      f"GM's Screen keeps running. Details are in:\n{_log_path}", text)
        finally:
            showing.clear()

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def _qt_message_handler(mode, context, message):
    _write_log(f"[qt] {message}")


def _install_fault_logging():
    """A hard crash (in Qt, FFmpeg or a driver) writes the Python stack of every thread to the log. Returns the
    file faulthandler writes to, or None."""
    import faulthandler
    f = sys.stderr
    try:
        f.flush()
        f.fileno()
        faulthandler.enable(file=f, all_threads=True)
    except Exception:  # noqa: BLE001  (no real file behind stderr)
        return None
    return f


class _FreezeWatch:
    """Each second the UI thread re-arms a native timer (faulthandler). If the window stops answering for FREEZE_S
    seconds, the stacks of all threads go to the log, showing what it is waiting on. When it answers again, the
    log says for how long it was blocked."""

    def __init__(self, f):
        import faulthandler
        from PySide6.QtCore import QTimer
        self.fh, self.f = faulthandler, f
        self.last = time.monotonic()
        self.timer = QTimer()
        self.timer.timeout.connect(self.beat)
        self.timer.start(1000)
        self.beat()

    def beat(self):
        now = time.monotonic()
        gap, self.last = now - self.last, now
        if gap > 5:
            _write_log(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] The window did not respond for {gap:.0f} s"
                       + (" (stacks above)" if gap > FREEZE_S else ""))
        try:
            self.fh.dump_traceback_later(FREEZE_S, repeat=False, file=self.f, exit=False)
        except Exception:  # noqa: BLE001
            pass


def _publish_cli(arg):
    """No Qt, no window: the Plastic trigger and the background publish worker."""
    from gmscreen.core import publisher
    if arg == "--publish-trigger":
        text = ""
        try:
            if sys.stdin is not None and not sys.stdin.isatty():
                text = sys.stdin.read()
        except Exception:  # noqa: BLE001
            text = ""
        return publisher.trigger_main(text)
    try:
        publisher.worker_main()
    except Exception:  # noqa: BLE001
        publisher.log("Publish worker crashed:\n" + traceback.format_exc())
        return 1
    return 0


def main():
    _fix_std_handles()
    for arg in sys.argv[1:]:
        if arg in ("--publish-trigger", "--publish-worker"):
            return _publish_cli(arg)
    _setup_logging()
    _install_excepthooks()
    fault_file = _install_fault_logging()
    from gmscreen.core.constants import APP_NAME, APP_VERSION
    _write_log(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {APP_NAME} {APP_VERSION} starting "
               f"(Python {sys.version.split()[0]}, {sys.executable})")
    try:
        from PySide6.QtCore import QTimer, qInstallMessageHandler
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication
    except Exception as e:  # noqa: BLE001  (broken install: missing Qt files)
        details = traceback.format_exc()
        _write_log(details)
        _error_box(APP_NAME, f"Qt could not be loaded ({e}).\n\nReinstall GM's Screen.\nDetails: {_log_path}", details)
        return EXIT_REPORTED

    if sys.platform.startswith("win") and os.path.basename(sys.executable).lower().startswith("python"):
        try:   # running from source: own taskbar group instead of python.exe (GMScreen.exe has its own)
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GMScreen.App")
        except Exception:  # noqa: BLE001
            pass
    if sys.stderr is not None and not getattr(sys.stderr, "isatty", lambda: False)():
        qInstallMessageHandler(_qt_message_handler)   # Qt warnings into the log file too

    app = QApplication(sys.argv)
    app._gms_freeze_watch = _FreezeWatch(fault_file) if fault_file is not None else None   # kept alive with app
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("GMScreen")
    icon = os.path.join(APP_DIR, "gmscreen", "resources", "gmscreen.png")
    if os.path.isfile(icon):
        app.setWindowIcon(QIcon(icon))
    try:
        from gmscreen.core.settings import Settings
        from gmscreen.ui import theme
        from gmscreen.ui.main_window import MainWindow
        theme.apply(app)
        win = MainWindow(Settings(os.environ.get("GMS_SETTINGS") or None))
        win.show()
    except Exception as e:  # noqa: BLE001
        details = traceback.format_exc()
        _write_log(details)
        _error_box(APP_NAME, f"GM's Screen could not start:\n{type(e).__name__}: {e}\n\nDetails: {_log_path}", details)
        return EXIT_REPORTED

    shot = os.environ.get("GMS_SELFTEST")
    if not shot:   # macOS: offer the Blender / Painter / Unreal tools once per version (Windows Setup does it)
        def offer():
            try:
                from gmscreen.ui.first_run import maybe_offer
                maybe_offer(win.settings, win)
            except Exception:  # noqa: BLE001
                _write_log(traceback.format_exc())
        QTimer.singleShot(800, offer)
    if shot:
        def grab():
            ok = win.grab().save(shot)
            if sys.platform.startswith("win"):      # background commands work without a console (WinError 6)
                import subprocess
                try:
                    subprocess.run(["cmd", "/c", "ver"], capture_output=True, timeout=30,
                                   creationflags=0x08000000)
                    _write_log("GMS_SELFTEST subprocess ok")
                except OSError as e:
                    _write_log(f"GMS_SELFTEST subprocess FAILED: {e}")
                    ok = False
            _write_log(f"GMS_SELFTEST {'saved' if ok else 'FAILED'} {shot}")
            app.exit(0 if ok else 1)
        QTimer.singleShot(int(os.environ.get("GMS_SELFTEST_DELAY_MS", "2500")), grab)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
