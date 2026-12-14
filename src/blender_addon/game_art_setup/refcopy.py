"""Copying reference images into an asset's Ref folder in the background (Esc cancels)."""
import os
import shutil
import threading

import bpy

from .gms_core import model

CHUNK = 4 * 1024 * 1024
REF_EXT = model.IMAGE_EXT + (".pur",)


# ---------------------------------------------------------------------------
# Copying reference images in the background (Esc cancels)
# ---------------------------------------------------------------------------
class CopyCancelled(Exception):
    pass


class CopyJob:
    """Copies (src, dst) file pairs in a thread."""

    def __init__(self, pairs, on_done):
        self.pairs = pairs
        self.on_done = on_done
        self.failed = []
        self.total_bytes = sum(os.path.getsize(s) for s, _ in pairs)
        self.done_bytes = 0
        self.done_files = 0
        self.cancel = False
        self.finished = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _copy_file(self, src, dst):
        part = dst + ".partial"
        try:
            with open(src, "rb") as fi, open(part, "wb") as fo:
                while True:
                    if self.cancel:
                        raise CopyCancelled()
                    buf = fi.read(CHUNK)
                    if not buf:
                        break
                    fo.write(buf)
                    self.done_bytes += len(buf)
            shutil.copystat(src, part)
            os.replace(part, dst)
        finally:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass

    def _run(self):
        try:
            for src, dst in self.pairs:
                try:
                    self._copy_file(src, dst)
                except CopyCancelled:
                    raise
                except OSError as e:
                    self.failed.append(f"{os.path.basename(src)} ({e})")
                self.done_files += 1
        except CopyCancelled:
            self.cancel = True
        finally:
            self.finished = True

    def status(self):
        mb = 1024 ** 2
        return (f"Game Art Setup: copying refs {self.done_files}/{len(self.pairs)} "
                f"({self.done_bytes / mb:.0f}/{self.total_bytes / mb:.0f} MB)  (Esc to cancel)")


_copy_job = None


class GAS_OT_copy_progress(bpy.types.Operator):
    """Shows the reference copy in the status bar. Esc cancels it"""
    bl_idname = "gameart.copy_progress"
    bl_label = "Copying References"

    _timer = None

    def invoke(self, context, event):
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        job = _copy_job
        if event.type == "ESC" and event.value == "PRESS" and not job.finished:
            job.cancel = True
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if not job.finished:
            if context.workspace:
                context.workspace.status_text_set(job.status())
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        if context.workspace:
            context.workspace.status_text_set(None)
        if job.failed:
            self.report({"WARNING"}, "Some references failed to copy: " + "; ".join(job.failed[:5]))
        job.on_done(context, job)
        return {"FINISHED"}


def ref_files(folder):
    if not folder or not os.path.isdir(folder):
        return []
    return sorted(f for f in os.listdir(folder)
                  if os.path.isfile(os.path.join(folder, f)) and f.lower().endswith(REF_EXT))


classes = (GAS_OT_copy_progress,)
