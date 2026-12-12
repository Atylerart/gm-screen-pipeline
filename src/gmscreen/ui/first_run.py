"""First start of a new version on macOS / Linux: offer to install the Blender add-ons, the Painter plugin and the
Unreal bridge that ship with this copy of GM's Screen. On Windows the Setup program does this instead.
Asked once per version (settings key integrations_offered); Settings > Integrations does the same at any time."""
import sys

from PySide6.QtWidgets import QMessageBox

from ..core import integrations
from ..core.constants import APP_VERSION
from .widgets import JobDialog


def install_all(settings, parent):
    blender = settings["blender_exe"]

    def run(log, cancelled):
        ok = integrations.install_blender(log, settings_exe=blender)
        ok = integrations.install_painter(log) and ok
        ok = integrations.install_unreal(log) and ok
        return {"ok": ok}

    JobDialog("Install Blender add-ons, Painter plugin and Unreal bridge", run, parent).exec()


def maybe_offer(settings, parent):
    if sys.platform.startswith("win") or not integrations.bundled_addons():
        return
    if settings["integrations_offered"] == APP_VERSION:
        return
    installed = any(have for _what, have, _bundled in integrations.status())
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle("GM's Screen")
    box.setText(("Update" if installed else "Install") + " the GM's Screen tools in your other apps?")
    box.setInformativeText(
        "• Blender: Game Art Setup and Shot Setup add-ons (every Blender 5.3 or newer)\n"
        "• Substance 3D Painter: pipeline plugin\n"
        "• Unreal Editor: the Edit in Blender / Edit in Substance menus\n\n"
        "Close Blender first so the add-ons can be switched on for you. You can do this later in "
        "Settings > Integrations.")
    go = box.addButton("Install" if not installed else "Update", QMessageBox.AcceptRole)
    box.addButton("Not now", QMessageBox.RejectRole)
    box.setDefaultButton(go)
    box.exec()
    settings["integrations_offered"] = APP_VERSION
    if box.clickedButton() is go:
        install_all(settings, parent)
