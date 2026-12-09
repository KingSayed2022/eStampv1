"""
e-Stamp engine  -  PDF stamping, sequence numbering and security.
No GUI code in here, so it can be tested on its own (see selftest.py).

Works with Python 3.8+ (3.8 is the last Python that runs on Windows 7).
Libraries: pypdf (stamp/merge/encrypt), reportlab (draw stamps), Pillow (images).
"""
import io
import os
import re
import sys
import json
import math
import shutil
import secrets
import getpass
import datetime

from PIL import Image, ImageChops, ImageFilter, ImageOps
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from pypdf import PdfReader, PdfWriter, Transformation

MM = 72.0 / 25.4  # points per millimetre

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
STAMP_DIR = os.path.join(APP_DIR, "stamps")
IMAGE_DIR = os.path.join(STAMP_DIR, "images")

SHAPES = [
    "circle", "double_circle", "ellipse", "double_ellipse",
    "rectangle", "double_rectangle", "rounded_rectangle",
    "double_rounded_rectangle", "text_only",
]
SHAPE_LABELS = {
    "circle": "Circle", "double_circle": "Double circle",
    "ellipse": "Ellipse", "double_ellipse": "Double ellipse",
    "rectangle": "Rectangle", "double_rectangle": "Double rectangle",
    "rounded_rectangle": "Rounded rectangle",
    "double_rounded_rectangle": "Double rounded rectangle",
    "text_only": "Text only (no border)",
}
FONTS = ["Helvetica", "Helvetica-Bold", "Times-Roman", "Times-Bold",
         "Courier", "Courier-Bold"]
FIXED_POSITIONS = ["top-left", "top-center", "top-right", "middle-center",
                   "bottom-left", "bottom-center", "bottom-right"]
SEQ_POSITIONS = ["top-left", "top-center", "top-right",
                 "bottom-left", "bottom-center", "bottom-right"]


# --------------------------------------------------------------------------
# Stamp definitions (saved as JSON files in the "stamps" folder)
# --------------------------------------------------------------------------
def new_stamp(name="New stamp"):
    return {
        "name": name, "kind": "shape", "shape": "double_circle",
        "lines": ["CONTROLLED", "COPY"], "font": "Helvetica-Bold",
        "font_size": 16, "color": "#CC0000", "line_width": 2.0,
        "width_mm": 40, "height_mm": 40, "angle": 0, "image": "",
    }


def _safe_name(name):
    s = re.sub(r"[^\w\- ]", "_", name.strip())
    return s or "stamp"


def ensure_default_stamps():
    os.makedirs(IMAGE_DIR, exist_ok=True)
    if any(f.lower().endswith(".json") for f in os.listdir(STAMP_DIR)):
        return
    defaults = [
        ("Controlled Copy", "double_circle", ["CONTROLLED", "COPY"], "#CC0000", 40, 40),
        ("Uncontrolled Copy", "rectangle", ["UNCONTROLLED", "COPY"], "#0033AA", 52, 20),
        ("Master Copy", "double_rectangle", ["MASTER", "COPY"], "#006600", 46, 22),
        ("Authorized Copy", "rounded_rectangle", ["AUTHORIZED", "COPY"], "#7A0099", 50, 22),
    ]
    for name, shape, lines, color, w, h in defaults:
        s = new_stamp(name)
        s.update(shape=shape, lines=lines, color=color, width_mm=w, height_mm=h,
                 font_size=14 if "circle" not in shape else 15)
        save_stamp(s)


def list_stamps():
    os.makedirs(STAMP_DIR, exist_ok=True)
    names = []
    for f in sorted(os.listdir(STAMP_DIR)):
        if f.lower().endswith(".json"):
            try:
                with open(os.path.join(STAMP_DIR, f), "r", encoding="utf-8") as fh:
                    names.append(json.load(fh)["name"])
            except Exception:
                pass
    return names


def _stamp_file(name):
    return os.path.join(STAMP_DIR, _safe_name(name) + ".json")


def load_stamp(name):
    with open(_stamp_file(name), "r", encoding="utf-8") as fh:
        s = new_stamp(name)
        s.update(json.load(fh))
        return s


def save_stamp(stamp):
    os.makedirs(STAMP_DIR, exist_ok=True)
    with open(_stamp_file(stamp["name"]), "w", encoding="utf-8") as fh:
        json.dump(stamp, fh, indent=2)


def delete_stamp(name):
    p = _stamp_file(name)
    if os.path.exists(p):
        os.remove(p)


def import_image_stamp(name, src_path, width_mm=40):
    """Copy a company image (logo/seal) into the stamps folder and save it as a stamp."""
    os.makedirs(IMAGE_DIR, exist_ok=True)
    ext = os.path.splitext(src_path)[1].lower() or ".png"
    rel = "images/" + _safe_name(name) + ext
    shutil.copyfile(src_path, os.path.join(STAMP_DIR, rel))
    s = new_stamp(name)
    s.update(kind="image", image=rel, lines=[], width_mm=width_mm, height_mm=width_mm)
    save_stamp(s)
    return s


def image_abs_path(stamp):
    p = stamp.get("image", "")
    return p if os.path.isabs(p) else os.path.join(STAMP_DIR, p)


# --------------------------------------------------------------------------
# Geometry shared by the PDF renderer and the on-screen preview
# --------------------------------------------------------------------------
def _shape_info(shape):
    double = shape.startswith("double_")
    return shape.replace("double_", ""), double


def stamp_size(stamp):
    """(width, height) in points."""
    w = float(stamp.get("width_mm", 40)) * MM
    h = float(stamp.get("height_mm", 40)) * MM
    if stamp.get("kind") == "image":
        try:
            iw, ih = ImageReader(image_abs_path(stamp)).getSize()
            h = w * ih / float(iw)
        except Exception:
            pass
        return w, h
    base, _ = _shape_info(stamp.get("shape", "rectangle"))
    if base == "circle":
        w = h = min(w, h)
    return w, h


def shape_primitives(stamp):
    """Outline shapes centred on (0,0), y up. ('oval'|'rect'|'rrect', x0, y0, x1, y1[, r])"""
    if stamp.get("kind") == "image":
        return []
    base, double = _shape_info(stamp.get("shape", "rectangle"))
    if base == "text_only":
        return []
    w, h = stamp_size(stamp)
    lw = float(stamp.get("line_width", 2))
    gap = 2.0 * lw + 1.5
    prims = []

    def add(inset):
        x0, y0, x1, y1 = -w / 2 + inset, -h / 2 + inset, w / 2 - inset, h / 2 - inset
        if min(x1 - x0, y1 - y0) <= 4:
            return
        if base in ("circle", "ellipse"):
            prims.append(("oval", x0, y0, x1, y1))
        elif base == "rectangle":
            prims.append(("rect", x0, y0, x1, y1))
        else:
            prims.append(("rrect", x0, y0, x1, y1, min(x1 - x0, y1 - y0) * 0.2))

    add(lw / 2.0)
    if double:
        add(lw / 2.0 + gap)
    return prims


_FACTOR = {"circle": 0.66, "ellipse": 0.76, "rectangle": 0.88,
           "rounded_rectangle": 0.84, "text_only": 1.0}


def layout(stamp, extra_lines=()):
    """[(text, font, size, baseline_dy)] relative to stamp centre; text auto-shrinks to fit."""
    if stamp.get("kind") == "image":
        return []
    w, h = stamp_size(stamp)
    base, double = _shape_info(stamp.get("shape", "rectangle"))
    f = _FACTOR.get(base, 0.85) * (0.93 if double else 1.0)
    font = stamp.get("font", "Helvetica-Bold")
    fs = float(stamp.get("font_size", 14))
    items = []
    for t in stamp.get("lines", []):
        if str(t).strip():
            items.append([str(t), font, fs])
    for t in extra_lines:
        if str(t).strip():
            items.append([str(t), font, max(5.0, fs * 0.55)])
    if not items:
        return []
    for it in items:
        sw = stringWidth(it[0], it[1], it[2])
        if sw > w * f:
            it[2] *= (w * f) / sw
    total = sum(it[2] * 1.2 for it in items)
    if total > h * f:
        k = h * f / total
        for it in items:
            it[2] *= k
        total *= k
    out, y = [], total / 2.0
    for t, fn, sz in items:
        out.append((t, fn, sz, y - 0.96 * sz))
        y -= sz * 1.2
    return out


def build_extra_lines(add_date=False, date_fmt="%d-%m-%Y", add_user=False,
                      user="", add_copy=False, copy_no=""):
    lines = []
    if add_date:
        lines.append(datetime.date.today().strftime(date_fmt or "%d-%m-%Y"))
    if add_user:
        lines.append((user or getpass.getuser()).strip())
    if add_copy and str(copy_no).strip():
        lines.append("Copy No. " + str(copy_no).strip())
    return lines


def draw_stamp(c, stamp, cx, cy, extra_lines=()):
    c.saveState()
    c.translate(cx, cy)
    c.rotate(float(stamp.get("angle", 0)))
    w, h = stamp_size(stamp)
    if stamp.get("kind") == "image":
        c.drawImage(ImageReader(image_abs_path(stamp)), -w / 2, -h / 2, w, h,
                    mask="auto", preserveAspectRatio=True)
    else:
        col = HexColor(stamp.get("color", "#CC0000"))
        c.setStrokeColor(col)
        c.setFillColor(col)
        c.setLineWidth(float(stamp.get("line_width", 2)))
        for p in shape_primitives(stamp):
            if p[0] == "oval":
                c.ellipse(p[1], p[2], p[3], p[4], stroke=1, fill=0)
            elif p[0] == "rect":
                c.rect(p[1], p[2], p[3] - p[1], p[4] - p[2], stroke=1, fill=0)
            else:
                c.roundRect(p[1], p[2], p[3] - p[1], p[4] - p[2], p[5], stroke=1, fill=0)
        for text, fn, sz, dy in layout(stamp, extra_lines):
            c.setFont(fn, sz)
            c.drawCentredString(0, dy, text)
    c.restoreState()


def scale_stamp(stamp, factor):
    """Copy of a stamp resized by `factor` (1.0 = designed size): box, text and lines scale together."""
    s = dict(stamp)
    f = max(0.1, float(factor))
    for k in ("width_mm", "height_mm", "font_size"):
        s[k] = float(s.get(k, 0)) * f
    s["line_width"] = max(0.5, float(s.get("line_width", 2)) * f)
    return s


def _rot_bbox(w, h, angle):
    a = math.radians(angle)
    return (abs(w * math.cos(a)) + abs(h * math.sin(a)),
            abs(w * math.sin(a)) + abs(h * math.cos(a)))


def anchor_center(anchor, pw, ph, w, h, margin_mm):
    """Centre point for an item of size w x h placed at a named page position."""
    m = margin_mm * MM
    row, col = anchor.split("-")
    x = m + w / 2 if col == "left" else (pw - m - w / 2 if col == "right" else pw / 2)
    y = ph - m - h / 2 if row == "top" else (m + h / 2 if row == "bottom" else ph / 2)
    return x, y


# --------------------------------------------------------------------------
# Scanned physical stamps (stamped on white paper, then scanned)
# --------------------------------------------------------------------------
def _strength(im):
    """Darkest colour channel per pixel: 255 = white paper, low = ink of any colour."""
    r, g, b = im.convert("RGB").split()
    return ImageChops.darker(ImageChops.darker(r, g), b)


def suggest_threshold(img):
    """Guess the paper brightness of a scan and return a good cut-off just below it."""
    hist = _strength(ImageOps.exif_transpose(img)).histogram()
    total, run, paper = float(sum(hist)), 0, 255
    for v in range(256):
        run += hist[v]
        if run / total >= 0.80:
            paper = v
            break
    return int(max(60, min(235, paper - 30)))


def clean_scanned_stamp(img, threshold=200, softness=40, mode="original",
                        color="#0033AA", despeckle=False, trim_pct=2.0,
                        rotate=0, max_side=None):
    """Scan of a stamp on white paper -> RGBA image with a transparent background.
    threshold: paper lighter than this becomes transparent
    softness : width of the soft edge (bigger = smoother, fainter edges)
    mode     : 'original' keeps the scanned ink colour, 'single' paints it in `color`
    trim_pct : % cut off every edge first (scanner shadows / black borders)"""
    im = ImageOps.exif_transpose(img).convert("RGB")
    if rotate:
        im = im.rotate(-int(rotate), expand=True)  # clockwise degrees
    if max_side and max(im.size) > max_side:
        im = im.copy()
        im.thumbnail((max_side, max_side))
    if trim_pct and trim_pct > 0:
        dx, dy = int(im.width * trim_pct / 100.0), int(im.height * trim_pct / 100.0)
        if im.width - 2 * dx > 10 and im.height - 2 * dy > 10:
            im = im.crop((dx, dy, im.width - dx, im.height - dy))
    thr, soft = int(threshold), max(1, int(softness))
    lut = []
    for v in range(256):
        if v >= thr:
            lut.append(0)
        elif v <= thr - soft:
            lut.append(255)
        else:
            lut.append(int(255 * (thr - v) / float(soft)))
    alpha = _strength(im).point(lut)
    if despeckle:
        alpha = alpha.filter(ImageFilter.MedianFilter(3))
    rgb = Image.new("RGB", im.size, color) if mode == "single" else im
    out = rgb.convert("RGBA")
    out.putalpha(alpha)
    box = alpha.point(lambda a: 255 if a > 40 else 0).getbbox()
    if box:
        pad = max(2, int(max(im.size) * 0.005))
        out = out.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                        min(im.width, box[2] + pad), min(im.height, box[3] + pad)))
    return out


def save_image_stamp(name, pil_img, width_mm=40):
    """Save a (transparent PNG) image as a named stamp."""
    os.makedirs(IMAGE_DIR, exist_ok=True)
    rel = "images/" + _safe_name(name) + ".png"
    pil_img.save(os.path.join(STAMP_DIR, rel), optimize=True)
    s = new_stamp(name)
    s.update(kind="image", image=rel, lines=[], width_mm=width_mm, height_mm=width_mm)
    save_stamp(s)
    return s


def import_scanned_stamp(name, src_path, width_mm=40, **opts):
    """One-call version (no GUI): clean a scan and save it as a stamp."""
    opts.setdefault("max_side", 2400)
    if "threshold" not in opts:
        opts["threshold"] = suggest_threshold(Image.open(src_path))
    return save_image_stamp(name, clean_scanned_stamp(Image.open(src_path), **opts), width_mm)


# --------------------------------------------------------------------------
# PDF helpers
# --------------------------------------------------------------------------
def _open_reader(src):
    r = PdfReader(src)
    if r.is_encrypted:
        try:
            ok = r.decrypt("")
        except Exception:
            ok = 0
        if not ok:
            raise ValueError("This PDF is password protected and cannot be opened.")
    return r


def _displayed_size(page):
    mb = page.mediabox
    w, h = float(mb.width), float(mb.height)
    return (h, w) if page.rotation % 360 in (90, 270) else (w, h)


def first_page_size(path):
    return _displayed_size(_open_reader(path).pages[0])


def page_count(path):
    return len(_open_reader(path).pages)


def _overlay_page(dw, dh, draw):
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(dw, dh))
    draw(c)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf).pages[0]


def _merge_overlay(page, overlay):
    """Merge an overlay drawn in 'as displayed' coordinates; handles /Rotate pages."""
    rot = page.rotation % 360
    mb = page.mediabox
    x0, y0, W, H = float(mb.left), float(mb.bottom), float(mb.width), float(mb.height)
    if rot == 90:
        t = Transformation().rotate(90).translate(W + x0, y0)
    elif rot == 180:
        t = Transformation().rotate(180).translate(W + x0, H + y0)
    elif rot == 270:
        t = Transformation().rotate(270).translate(x0, H + y0)
    else:
        t = Transformation().translate(x0, y0)
    page.merge_transformed_page(overlay, t)


def parse_pages(spec, n):
    spec = (spec or "all").strip().lower()
    if spec in ("", "all"):
        return set(range(n))
    idx = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, b = (part.split("-", 1) + [None])[:2] if "-" in part else (part, None)
        a = int(a)
        b = int(b) if b is not None else a
        if a < 1 or b > n or a > b:
            raise ValueError("Page range '%s' is outside 1-%d." % (part, n))
        idx.update(range(a - 1, b))
    return idx


def _check_paths(src, dst, overwrite):
    if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
        raise ValueError("Output file must be different from the original file.")
    if os.path.exists(dst) and not overwrite:
        raise FileExistsError(dst)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)


def apply_security(writer, security):
    """'non_printable' -> PDF permissions that forbid printing (viewer-enforced).
    Returns the owner password used (or None)."""
    if not security or security.get("mode") != "non_printable":
        return None
    from pypdf.constants import UserAccessPermissions as U
    owner = security.get("owner_password") or secrets.token_hex(8)
    perms = U.EXTRACT_TEXT_AND_GRAPHICS  # everything else (print, edit, copy) denied
    try:
        writer.encrypt(user_password="", owner_password=owner,
                       permissions_flag=perms, algorithm="AES-256")
    except Exception:  # AES needs an extra library; fall back to built-in RC4
        writer.encrypt(user_password="", owner_password=owner,
                       permissions_flag=perms, algorithm="RC4-128")
    return owner


def _write(writer, dst, security):
    owner = apply_security(writer, security)
    with open(dst, "wb") as fh:
        writer.write(fh)
    return owner


# --------------------------------------------------------------------------
# Public operations
# --------------------------------------------------------------------------
def stamp_pdf(src, dst, stamp, position, pages="all", extra_lines=(),
              security=None, overwrite=False):
    """Stamp pages of src and save to dst. The original is only ever read.
    position = {'mode':'fixed','anchor':'top-right','margin_mm':10}
            or {'mode':'free','fx':0.5,'fy':0.5}   (fractions of page, y from bottom)"""
    _check_paths(src, dst, overwrite)
    reader = _open_reader(src)
    writer = PdfWriter()
    idx = parse_pages(pages, len(reader.pages))
    sw, sh = stamp_size(stamp)
    bw, bh = _rot_bbox(sw, sh, float(stamp.get("angle", 0)))
    stamped = 0
    for i, page in enumerate(reader.pages):
        if i in idx:
            dw, dh = _displayed_size(page)
            if position.get("mode") == "free":
                cx, cy = position["fx"] * dw, position["fy"] * dh
            else:
                cx, cy = anchor_center(position.get("anchor", "top-right"), dw, dh,
                                       bw, bh, position.get("margin_mm", 10))
            ov = _overlay_page(dw, dh, lambda c: draw_stamp(c, stamp, cx, cy, extra_lines))
            _merge_overlay(page, ov)
            stamped += 1
        writer.add_page(page)
    owner = _write(writer, dst, security)
    return {"pages": len(reader.pages), "stamped": stamped, "owner_password": owner}


def format_number(cfg, n):
    return "%s%0*d%s" % (cfg.get("prefix", ""), max(1, int(cfg.get("digits", 4))), n,
                         cfg.get("suffix", ""))


def sequence_pdf(src, dst, cfg, security=None, overwrite=False):
    """Make cfg['sets'] numbered copies of src (numbers cfg['start'] ...) in one PDF.
    cfg also holds: prefix, digits, suffix, anchor, margin_mm, font, size, color."""
    _check_paths(src, dst, overwrite)
    start, sets = int(cfg["start"]), int(cfg["sets"])
    if sets < 1:
        raise ValueError("Number of sets must be at least 1.")
    with open(src, "rb") as fh:
        data = fh.read()
    writer = PdfWriter()
    font, size = cfg.get("font", "Helvetica-Bold"), float(cfg.get("size", 12))
    npages = 0
    for k in range(sets):
        label = format_number(cfg, start + k)
        reader = _open_reader(io.BytesIO(data))
        npages = len(reader.pages)
        for page in reader.pages:
            dw, dh = _displayed_size(page)
            tw = stringWidth(label, font, size)
            cx, cy = anchor_center(cfg.get("anchor", "top-right"), dw, dh, tw, size,
                                   cfg.get("margin_mm", 10))

            def draw(c, label=label, cx=cx, cy=cy):
                c.setFillColor(HexColor(cfg.get("color", "#000000")))
                c.setFont(font, size)
                c.drawCentredString(cx, cy - size * 0.35, label)

            _merge_overlay(page, _overlay_page(dw, dh, draw))
            writer.add_page(page)
    owner = _write(writer, dst, security)
    return {"pages_per_set": npages, "sets": sets, "total_pages": npages * sets,
            "first": format_number(cfg, start), "last": format_number(cfg, start + sets - 1),
            "owner_password": owner}


def merge_pdfs(paths, dst, security=None, overwrite=False):
    if os.path.exists(dst) and not overwrite:
        raise FileExistsError(dst)
    writer = PdfWriter()
    for p in paths:
        for page in _open_reader(p).pages:
            writer.add_page(page)
    return _write(writer, dst, security)


# --------------------------------------------------------------------------
# Merge and page removal
# --------------------------------------------------------------------------
def parse_removal(spec, n):
    """'2,5-7' | 'odd' | 'even' | '3-end' | 'odd,10'  ->  set of 0-based page indexes to remove.
    Page numbers count from 1; 'end' (or 'last') means the last page."""
    idx = set()
    for part in str(spec or "").lower().replace(" ", "").split(","):
        if not part or part in ("none", "-"):
            continue
        if part == "odd":
            idx.update(range(0, n, 2))
            continue
        if part == "even":
            idx.update(range(1, n, 2))
            continue
        a, sep, b = part.partition("-")

        def num(t):
            return n if t in ("end", "last") else int(t)

        try:
            lo = num(a)
            hi = num(b) if sep else lo
        except ValueError:
            raise ValueError("Cannot read '%s'. Use numbers, ranges (2-5), odd, even or end." % part)
        if lo < 1 or hi > n or lo > hi:
            raise ValueError("Page '%s' is outside 1-%d." % (part, n))
        idx.update(range(lo - 1, hi))
    return idx


def pages_to_drop(spec, mode, n):
    """Indexes to drop. mode 'remove' = drop the listed pages; 'keep' = keep only the listed pages.
    A blank rule changes nothing."""
    if str(spec or "").strip() in ("", "-"):
        return set()
    listed = parse_removal(spec, n)
    return set(range(n)) - listed if mode == "keep" else listed


def merge_edit(items, dst, final_remove="", security=None, overwrite=False, final_mode="remove"):
    """Merge PDFs in the given order, removing pages first from each file (spec per file) and
    then from the merged result (final_remove, numbered after merging).
    items = [(path, spec) or (path, spec, mode), ...] with mode 'remove' (default) or 'keep'.
    final_mode works the same for the merged result. A single file just removes/keeps pages."""
    if not items:
        raise ValueError("Add at least one PDF.")
    for item in items:
        src = item[0]
        if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
            raise ValueError("Output file must be different from the original files.")
    if os.path.exists(dst) and not overwrite:
        raise FileExistsError(dst)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    pages, total = [], 0
    for item in items:
        src, spec = item[0], item[1]
        mode = item[2] if len(item) > 2 else "remove"
        reader = _open_reader(src)
        n = len(reader.pages)
        total += n
        try:
            rem = pages_to_drop(spec, mode, n)
        except ValueError as e:
            raise ValueError("%s: %s" % (os.path.basename(src), e))
        pages.extend(p for i, p in enumerate(reader.pages) if i not in rem)
    final = pages_to_drop(final_remove, final_mode, len(pages))
    keep = [p for i, p in enumerate(pages) if i not in final]
    if not keep:
        raise ValueError("All pages would be removed - nothing to save.")
    writer = PdfWriter()
    for p in keep:
        writer.add_page(p)
    owner = _write(writer, dst, security)
    return {"files": len(items), "input_pages": total, "output_pages": len(keep), "owner_password": owner}
