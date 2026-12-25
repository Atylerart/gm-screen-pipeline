"""2D / UI assets: finished images (a card painting's layers, an icon set, widget art) in the asset's Images folder, and
Publish, which copies them into Export/ and imports each one into Unreal as a texture. No Blender or Painter involved.

    <Asset>/Images/<image>.png  ->  Export/T_<Asset>_<image>.png  ->  Unreal T_<Asset>_<image>

A name that already starts with the asset's name, or with T_, is not prefixed twice. The texture's name comes only from
the image's file name, so publishing a changed image again updates the same Unreal texture and everything that uses it
keeps working. Renaming an image makes a new texture; the old one stays in Unreal."""
import os
import re
import shutil

from . import model, publish
from .util import make_writable, rel

EXTS = (".png", ".tga", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")       # what Publish sends to Unreal
TEXTURE_PREFIX = "T_"


def is_image(name):
    return os.path.splitext(name)[1].lower() in EXTS and not name.startswith(".")


def _names(asset_dir):
    try:
        return sorted(os.listdir(model.images_dir(asset_dir)), key=str.lower)
    except OSError:
        return []


def images(asset_dir):
    """The asset's images (full paths), in name order."""
    d = model.images_dir(asset_dir)
    return [os.path.join(d, n) for n in _names(asset_dir) if is_image(n) and os.path.isfile(os.path.join(d, n))]


def not_sent(asset_dir):
    """What is in the Images folder but can't be published as it is: subfolders, and images Unreal doesn't take."""
    d = model.images_dir(asset_dir)
    return [n + "/" if os.path.isdir(os.path.join(d, n)) else n for n in _names(asset_dir)
            if not n.startswith(".") and (os.path.isdir(os.path.join(d, n))
                                          or n.lower().endswith(model.IMAGE_EXT) and not is_image(n))]


def texture_name(asset_name, image):
    """The Unreal texture an image becomes."""
    stem = re.sub(r"[^A-Za-z0-9_]+", "_", os.path.splitext(os.path.basename(image))[0]).strip("_")
    if stem.upper().startswith(TEXTURE_PREFIX):
        return TEXTURE_PREFIX + stem[len(TEXTURE_PREFIX):]
    if stem.lower() == asset_name.lower() or stem.lower().startswith(asset_name.lower() + "_"):
        return TEXTURE_PREFIX + stem
    return f"{TEXTURE_PREFIX}{asset_name}_{stem}"


def state(asset_dir, data=None):
    """none (never published) | current | changed (an image was added, saved or taken out since the last publish)."""
    rec = publish.record(asset_dir, "images", data)
    if not rec:
        return "none"
    have = {rel(p, asset_dir): p for p in images(asset_dir)}
    if not have:                    # moved away or not synced: nothing newer to publish
        return "current"
    sent = rec.get("inputs") or {}
    if set(have) != set(sent) or not all(publish.unchanged(p, sent[r]) for r, p in have.items()):
        return "changed"
    return "current"


def export(asset_dir):
    """Copy the images into Export/ under their Unreal names. Returns the exporter result (see publish.publish)."""
    files = images(asset_dir)
    folder = os.path.basename(model.images_dir(asset_dir))
    name = model.entity_name(asset_dir)
    errors, by_texture = [], {}
    if not files:
        errors.append(f"There are no images in the {folder} folder yet ({', '.join(e[1:] for e in EXTS)}).")
    for p in files:
        by_texture.setdefault(texture_name(name, p).lower(), []).append(os.path.basename(p))
        if p.lower().endswith((".png", ".jpg", ".jpeg", ".tga")) and not publish.image_size(p):
            errors.append(f"{os.path.basename(p)} can't be read as an image: save it again.")
    for same in by_texture.values():
        if len(same) > 1:
            errors.append(f"{' and '.join(same)} would become the same Unreal texture: rename one.")
    warnings = []
    skipped = not_sent(asset_dir)
    if skipped:
        warnings.append(f"Not published from {folder}: {', '.join(skipped)} (images go directly in {folder}, as "
                        f"{', '.join(e[1:] for e in EXTS)})")
    before = {os.path.splitext(os.path.basename(f))[0] for f in publish.record(asset_dir, "images").get("files", [])}
    gone = sorted(t for t in before if t.lower() not in by_texture)
    if files and gone:
        warnings.append(f"No longer in {folder}, but still in Unreal: {', '.join(gone)} (delete them there if nothing "
                        "uses them)")
    out = []
    if not errors:
        d = model.export_dir(asset_dir)
        os.makedirs(d, exist_ok=True)
        for p in files:
            dst = os.path.join(d, texture_name(name, p) + os.path.splitext(p)[1].lower())
            make_writable(dst)
            shutil.copy2(p, dst)
            out.append(dst)
    return {"files": out, "validation": {"errors": errors, "warnings": warnings}, "inputs": files}
