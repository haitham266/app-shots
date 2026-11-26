# -*- coding: utf-8 -*-
"""AppShots: take screenshots + a feature list of an Android app over USB (adb).

Run with no arguments for the window, or from a terminal:
  shot_tool.exe --apk app.apk --out result_folder --no-review
  shot_tool.exe --package com.example.app
"""
import argparse, hashlib, io, json, os, re, struct, subprocess, sys, tempfile, time, zipfile
import xml.etree.ElementTree as ET

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)

BARRIER = ("رفض", "تمويه", "dismiss", "scrim")
TAB_RE = re.compile(r"^(.*?)\s*\n\s*(علامة التبويب|Tab)\s*\d+\s*(من|of)\s*\d+", re.S)

# Never press controls whose label matches this (Arabic + English).
EXCLUDE = re.compile(
    r"(\bok\b|\bsave\b|\byes\b|\bpay|delete|remove|send|logout|log out|sign out|signout|purchase|buy|confirm|submit|reset|clear|erase|"
    r"uninstall|wipe|transfer|withdraw|subscribe|\bcall|"
    r"حذف|مسح|ازالة|إزالة|ارسال|إرسال|خروج|تسجيل الخروج|دفع|شراء|تأكيد|تاكيد|اعتماد|تصفير|اتصال|"
    r"سحب|تحويل|اشتراك|حفظ|موافق|نعم|تفعيل|واتساب|رسالة|مشاركة|طباعة|تصدير|بريد|whatsapp|\\bsms\\b|share|print|export|e-?mail)", re.I)

# ---------------------------------------------------------------- APK manifest (binary XML)

def _u16(b, o): return struct.unpack_from("<H", b, o)[0]
def _u32(b, o): return struct.unpack_from("<I", b, o)[0]


def _string_pool(b, off):
    _t, hsize, size, count, _sc, flags, sstart, _st = struct.unpack_from("<HHIIIIII", b, off)
    utf8 = bool(flags & 0x100)
    offs = [_u32(b, off + hsize + 4 * i) for i in range(count)]
    out = []
    for so in offs:
        p = off + sstart + so
        try:
            if utf8:
                l = b[p]; p += 1
                if l & 0x80: p += 1
                bl = b[p]; p += 1
                if bl & 0x80:
                    bl = ((bl & 0x7F) << 8) | b[p + 1]; p += 1
                out.append(b[p:p + bl].decode("utf-8", "replace"))
            else:
                l = _u16(b, p); p += 2
                if l & 0x8000:
                    l = ((l & 0x7FFF) << 16) | _u16(b, p); p += 2
                out.append(b[p:p + 2 * l].decode("utf-16-le", "replace"))
        except Exception:
            out.append("")
    return out, off + size


def parse_axml(b):
    """Return list of (tag, {attr: value}) from a compiled AndroidManifest.xml."""
    pos = _u16(b, 2)  # file header size
    strings = []
    elems = []
    while pos + 8 <= len(b):
        t, hs, size = struct.unpack_from("<HHI", b, pos)
        if size == 0: break
        if t == 0x0001:
            strings, _ = _string_pool(b, pos)
        elif t == 0x0102:
            name = _u32(b, pos + 20)
            acount = _u16(b, pos + 28)
            astart = pos + 16 + _u16(b, pos + 24)
            attrs = {}
            for i in range(acount):
                a = astart + 20 * i
                an, raw, dt, data = _u32(b, a + 4), _u32(b, a + 8), b[a + 15], _u32(b, a + 16)
                key = strings[an] if an < len(strings) else str(an)
                if raw != 0xFFFFFFFF and raw < len(strings): val = strings[raw]
                elif dt == 0x03 and data < len(strings): val = strings[data]
                elif dt == 0x12: val = bool(data)
                elif dt == 0x01: val = "@0x%x" % data
                else: val = data
                attrs[key] = val
            elems.append((strings[name] if name < len(strings) else "?", attrs))
        pos += size
    return elems


def apk_info(path):
    info = {"file": os.path.basename(path), "package": "", "version": "", "label": "", "permissions": [], "activities": [], "min_sdk": ""}
    try:
        with zipfile.ZipFile(path) as z:
            elems = parse_axml(z.read("AndroidManifest.xml"))
    except Exception as e:
        info["error"] = str(e)
        return info
    for tag, a in elems:
        if tag == "manifest":
            info["package"] = str(a.get("package", ""))
            info["version"] = str(a.get("versionName", ""))
        elif tag == "uses-sdk": info["min_sdk"] = str(a.get("minSdkVersion", ""))
        elif tag == "uses-permission": info["permissions"].append(str(a.get("name", "")).replace("android.permission.", ""))
        elif tag == "application":
            lab = a.get("label")
            if isinstance(lab, str) and not lab.startswith("@"): info["label"] = lab
            else: info["label"] = apk_visual(path)[0]
        elif tag in ("activity", "activity-alias"):
            info["activities"].append(str(a.get("name", "")).split(".")[-1])
    return info


# ---------------------------------------------------------------- resources.arsc (label + icon)

class Arsc:
    def __init__(self, b):
        self.b = b
        self.types = {}   # typeId -> list of (chunk_pos, config_off)
        pos = _u16(b, 2)
        self.strings, _ = _string_pool(b, pos) if _u16(b, pos) == 1 else ([], 0)
        pos += _u32(b, pos + 4)
        while pos + 8 <= len(b):
            t, hs, size = struct.unpack_from("<HHI", b, pos)
            if size == 0: break
            if t == 0x0200 and _u32(b, pos + 8) == 0x7F:
                p = pos + hs
                end = pos + size
                while p + 8 <= end:
                    t2, hs2, sz2 = struct.unpack_from("<HHI", b, p)
                    if sz2 == 0: break
                    if t2 == 0x0201:
                        self.types.setdefault(b[p + 8], []).append(p)
                    p += sz2
            pos += size

    def _entry(self, p, idx):
        b = self.b
        cnt = _u32(b, p + 12)
        if idx >= cnt or b[p + 9] & 3: return None   # sparse/offset16 not supported
        off = _u32(b, p + _u16(b, p + 2) + 4 * idx)
        if off == 0xFFFFFFFF: return None
        e = p + _u32(b, p + 16) + off
        if _u16(b, e + 2) & 1: return None            # complex
        return b[e + 11], _u32(b, e + 12)

    def resolve(self, rid, prefer="default", depth=0):
        if depth > 6 or (rid >> 24) != 0x7F: return None
        tid, idx = (rid >> 16) & 0xFF, rid & 0xFFFF
        cands = []
        for p in self.types.get(tid, []):
            v = self._entry(p, idx)
            if v is None: continue
            cfg = p + 20
            lang, dens = _u16(self.b, cfg + 8), _u16(self.b, cfg + 14)
            cands.append((lang, dens, v))
        if not cands: return None
        if prefer == "density":
            real = [c for c in cands if c[1] not in (0, 0xFFFE, 0xFFFF)]
            c = max(real, key=lambda c: c[1]) if real else cands[0]
        else:
            c = next((c for c in cands if c[0] == 0), cands[0])
        dt, data = c[2]
        if dt == 0x01: return self.resolve(data, prefer, depth + 1)
        return dt, data

    def string(self, rid):
        v = self.resolve(rid)
        if v and v[0] == 3 and v[1] < len(self.strings): return self.strings[v[1]]
        return ""

    def path(self, rid):
        v = self.resolve(rid, "density")
        if v and v[0] == 3 and v[1] < len(self.strings): return self.strings[v[1]]
        return ""


def _rid(v):
    try: return int(v[3:], 16) if isinstance(v, str) and v.startswith("@0x") else None
    except Exception: return None


def apk_visual(path):
    """(label, PIL image or None) read from an APK file. Best effort."""
    label, icon = "", None
    try:
        z = zipfile.ZipFile(path)
        elems = parse_axml(z.read("AndroidManifest.xml"))
        app = next((a for t, a in elems if t == "application"), {})
        arsc = Arsc(z.read("resources.arsc")) if "resources.arsc" in z.namelist() else None
        lab = app.get("label")
        if isinstance(lab, str) and not lab.startswith("@"): label = lab
        elif arsc and _rid(lab): label = arsc.string(_rid(lab))
        if Image is None: return label, None

        def load_png(p):
            return Image.open(io.BytesIO(z.read(p))).convert("RGBA")

        def drawable(ref):
            """image for a drawable resource ref, or ('color', rgba), or None"""
            rid = _rid(ref)
            if rid is None or arsc is None: return None
            v = arsc.resolve(rid, "density")
            if not v: return None
            if 0x1C <= v[0] <= 0x1F:
                c = v[1]; return ("color", ((c >> 16) & 255, (c >> 8) & 255, c & 255, 255))
            p = arsc.strings[v[1]] if v[0] == 3 and v[1] < len(arsc.strings) else ""
            if p.endswith((".png", ".webp")):
                try: return load_png(p)
                except Exception: return None
            return None

        ic = app.get("icon")
        p = arsc.path(_rid(ic)) if (arsc and _rid(ic)) else (ic if isinstance(ic, str) else "")
        if p.endswith((".png", ".webp")):
            icon = load_png(p)
        elif p.endswith(".xml"):
            ad = parse_axml(z.read(p))
            parts = {t: a.get("drawable") for t, a in ad if t in ("background", "foreground")}
            bg, fg = drawable(parts.get("background")), drawable(parts.get("foreground"))
            if isinstance(fg, Image.Image):
                S = 432
                canvas = Image.new("RGBA", (S, S), (255, 255, 255, 255))
                if isinstance(bg, tuple): canvas = Image.new("RGBA", (S, S), bg[1])
                elif isinstance(bg, Image.Image): canvas = bg.resize((S, S))
                canvas.alpha_composite(fg.resize((S, S)))
                m = S // 6
                icon = canvas.crop((m, m, S - m, S - m))
        if icon is None:   # fallback: biggest launcher-looking png
            best = None
            for n in z.namelist():
                if n.startswith("res/") and n.endswith((".png", ".webp")) and re.search(r"(launcher|icon|logo)", n, re.I) and not re.search(r"foreground|background|notif|small|round", n, re.I):
                    if best is None or z.getinfo(n).file_size > z.getinfo(best).file_size: best = n
            if best: icon = load_png(best)
    except Exception:
        pass
    if icon is not None:
        icon = icon.copy(); icon.thumbnail((48, 48))
    return label, icon

# ---------------------------------------------------------------- adb

class Adb:
    def __init__(self, serial=None, exe=None, log=print):
        self.serial, self.log = serial, log
        self.exe = exe or self.find()

    @staticmethod
    def find():
        for d in (RES_DIR, os.path.join(RES_DIR, "platform-tools"), APP_DIR, os.path.join(APP_DIR, "platform-tools")):
            for n in ("adb.exe", "adb"):
                p = os.path.join(d, n)
                if os.path.isfile(p): return p
        return "adb"

    def run(self, *args, timeout=60, binary=False):
        cmd = [self.exe] + (["-s", self.serial] if self.serial else []) + list(args)
        flags = 0x08000000 if os.name == "nt" else 0  # no console window
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=flags)
        return r.stdout if binary else r.stdout.decode("utf-8", "replace")

    def devices(self):
        out = self.run("devices")
        res = []
        for ln in out.splitlines()[1:]:
            p = ln.split()
            if len(p) >= 2: res.append((p[0], p[1]))
        return res

# ---------------------------------------------------------------- screen model

def parse_dump(xml_bytes):
    txt = xml_bytes.decode("utf-8", "replace")
    i, j = txt.find("<?xml"), txt.rfind("</hierarchy>")
    if i < 0 or j < 0: return None
    try:
        root = ET.fromstring(txt[i:j + len("</hierarchy>")])
    except ET.ParseError:
        return None
    nodes = []
    for n in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
        if not m: continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({"cls": n.get("class", ""), "pkg": n.get("package", ""), "text": (n.get("text") or "").strip(),
                      "desc": (n.get("content-desc") or "").strip(), "rid": n.get("resource-id", ""),
                      "scroll": n.get("scrollable") == "true", "click": n.get("clickable") == "true", "focus": n.get("focusable") == "true",
                      "enabled": n.get("enabled") != "false", "sel": n.get("selected") == "true",
                      "b": (x1, y1, x2, y2)})
    return nodes


def label(n): return n["text"] or n["desc"]


class Screen:
    def __init__(self, nodes, pkg):
        self.pkg = pkg
        self.raw = ""
        self.pkgs = sorted(set(n["pkg"] for n in nodes if n["pkg"]))
        self.nodes = [n for n in nodes if n["pkg"] == pkg]
        self.foreign = bool(nodes) and not self.nodes
        self.sig = set((n["cls"].split(".")[-1], label(n)) for n in self.nodes if label(n))
        W = max([n["b"][2] for n in nodes] + [1]); H = max([n["b"][3] for n in nodes] + [1])
        self.W, self.H = W, H

    def sel_tabs(self):
        return sorted(self.tab_name(n) for n in self.nodes if n["sel"] and self.tab_name(n))

    def similar(self, other):
        if self.sel_tabs() != other.sel_tabs(): return False
        a, b = self.sig, other.sig
        if not a and not b: return True
        return len(a & b) / max(1, len(a | b)) > 0.85

    def is_modal(self):
        return any(label(n).strip().lower() in BARRIER for n in self.nodes)

    def tab_name(self, n):
        m = TAB_RE.match(label(n))
        return m.group(1).strip() if m else ""

    def targets(self, limit=400, tabs=True, top=True):
        if self.is_modal(): return []           # dialogs / sheets: photograph only, never press inside
        cats = {0: [], 1: [], 2: [], 3: []}
        seen = set()
        for n in self.nodes:
            x1, y1, x2, y2 = n["b"]
            if not n["enabled"] or x2 - x1 < 20 or y2 - y1 < 20: continue
            if (x2 - x1) * (y2 - y1) > 0.8 * self.W * self.H: continue
            if "EditText" in n["cls"]: continue
            if not (n["click"] or (n["focus"] and label(n) and "Edit" not in n["cls"])): continue
            lab = label(n)
            is_row = "\n" in lab or len(lab) > 40
            if lab and not is_row and EXCLUDE.search(lab): continue
            if n["rid"] and EXCLUDE.search(n["rid"].split("/")[-1]): continue
            c = ((x1 + x2) // 2, (y1 + y2) // 2)
            if c in seen: continue
            seen.add(c)
            short = self.tab_name(n) or lab.replace("\n", " ")
            if self.tab_name(n):
                if not tabs: continue
                cat = 0
            elif "\n" in lab or len(lab) > 40: cat = 3
            elif y1 < 0.16 * self.H: cat = 1
            else: cat = 2
            if cat == 1 and not top: continue
            tm = re.search(r"(\d+)\s*(?:من|of)\s*\d+", lab) if cat == 0 else None
            key = (int(tm.group(1)), 0) if tm else (y1 // 40, x1)
            cats[cat].append((key[0], key[1], c, short, cat == 0, is_row))
        out = []
        for k in (0, 1, 3, 2):
            cats[k].sort()
            out += cats[k]
        return [(c, lab, tab, row) for _, _, c, lab, tab, row in out][:limit]

    def selected_tab(self):
        for n in self.nodes:
            if n["sel"] and self.tab_name(n):
                x1, y1, x2, y2 = n["b"]; return ((x1 + x2) // 2, (y1 + y2) // 2)
        return None

    def title(self):
        if self.is_modal():
            cand = sorted([n for n in self.nodes if label(n) and label(n).strip().lower() not in BARRIER and "EditText" not in n["cls"]], key=lambda n: (n["b"][1], n["b"][0]))
            if cand: return label(cand[0]).split("\n")[0][:40]
        for n in self.nodes:                       # selected tab names the screen
            if n["sel"] and self.tab_name(n): return self.tab_name(n)[:40]
        def ok(n): return label(n) and "EditText" not in n["cls"] and "\n" not in label(n) and label(n).strip().lower() not in BARRIER
        tops = [n for n in self.nodes if ok(n) and not n["click"] and n["b"][1] < 0.16 * self.H]
        tops.sort(key=lambda n: (n["b"][1], n["b"][0]))
        if tops: return label(tops[0])[:40]
        mids = sorted([n for n in self.nodes if ok(n) and not n["click"]], key=lambda n: (n["b"][1], n["b"][0]))
        if mids: return label(mids[0])[:40]
        anyl = [label(n).split("\n")[0] for n in self.nodes if ok(n)]
        return anyl[0][:40] if anyl else "screen"

    def scroll_region(self):
        """(x_center, top, bottom) of the area that scrolls; guessed if the app does not mark it."""
        best = None
        for n in self.nodes:
            if n["scroll"]:
                x1, y1, x2, y2 = n["b"]
                if best is None or (x2 - x1) * (y2 - y1) > (best[2] - best[0]) * (best[3] - best[1]): best = n["b"]
        if best and (best[3] - best[1]) > 0.25 * self.H:
            return (best[0] + best[2]) // 2, best[1], best[3]
        tabs = [n["b"][1] for n in self.nodes if self.tab_name(n)]
        bottom = min(tabs) if tabs else int(self.H * 0.93)
        return self.W // 2, int(self.H * 0.13), bottom

    def private_rects(self):
        out = []
        for n in self.nodes:
            l = label(n)
            if n["b"][2] - n["b"][0] < 20: continue
            if "EditText" in n["cls"] and n["text"]: out.append(n["b"])
            elif "\n" in l and not self.tab_name(n) and (n["b"][3] - n["b"][1]) < 0.3 * self.H: out.append(n["b"])
        return out

    def features(self):
        def clean(n):
            t = self.tab_name(n)
            if t: return "تبويب: " + t
            return label(n).replace("\n", " | ")
        buttons = [clean(n) for n in self.nodes if n["click"] and label(n) and "EditText" not in n["cls"] and label(n).strip().lower() not in BARRIER]
        buttons = [b for b in buttons if b]
        fields = [(n["desc"] or n["rid"].split("/")[-1] or "حقل") + ((": " + n["text"]) if n["text"] else "") for n in self.nodes if "EditText" in n["cls"]]
        texts = [clean(n) for n in self.nodes if label(n) and not n["click"] and "EditText" not in n["cls"] and label(n).strip().lower() not in BARRIER]
        texts = [t for t in texts if t]
        uniq = lambda l: list(dict.fromkeys(l))
        return {"buttons": uniq(buttons)[:60], "fields": uniq(fields)[:20], "texts": uniq(texts)[:60]}

# ---------------------------------------------------------------- explorer


def _rowsig(png, W=216):
    im = Image.open(io.BytesIO(png)).convert("L")
    H = im.height
    im = im.resize((W, H))
    raw = im.tobytes()
    return [raw[y * W:(y + 1) * W] for y in range(H)]


def _plain(row): return len(set(row)) <= 3


def find_shift(a, b, top, bottom):
    """How many pixels the content moved up between screenshots a and b (row signatures), or None."""
    idx = {}
    for y in range(top, bottom):
        if not _plain(a[y]): idx.setdefault(a[y], []).append(y)
    votes = {}
    for y in range(top, bottom, 2):
        if _plain(b[y]): continue
        for ya in idx.get(b[y], [])[:6]:
            sh = ya - y
            if sh >= 8: votes[sh] = votes.get(sh, 0) + 1
    for sh, _ in sorted(votes.items(), key=lambda kv: -kv[1])[:3]:
        n = ok = 0
        for y in range(top, bottom - sh):
            if _plain(b[y]): continue
            n += 1; ok += (a[y + sh] == b[y])
        if n >= 20 and ok >= 0.5 * n: return sh
    return None


def same_fraction(a, b, top, bottom):
    n = ok = 0
    for y in range(top, bottom):
        if _plain(a[y]) and _plain(b[y]): continue
        n += 1; ok += (a[y] == b[y])
    return ok / n if n else 1.0


def stitch(images, shifts, top, bottom):
    """images: PIL RGB list (already blurred); shifts[i] = content shift between images[i] and images[i+1]."""
    parts = [images[0].crop((0, 0, images[0].width, bottom))]
    for im, sh in zip(images[1:], shifts):
        parts.append(im.crop((0, bottom - sh, im.width, bottom)))
    parts.append(images[-1].crop((0, bottom, images[-1].width, images[-1].height)))
    H = sum(p.height for p in parts)
    out = Image.new("RGB", (images[0].width, H)); y = 0
    for p in parts: out.paste(p, (0, y)); y += p.height
    return out


class Explorer:
    def __init__(self, adb, pkg, log=print, max_shots=150, max_seconds=5400, max_depth=4, stop=lambda: False, blur=True, scroll=True, max_swipes=8):
        self.blur = blur; self.scroll = scroll; self.max_swipes = max_swipes
        self.adb, self.pkg, self.log = adb, pkg, log
        self.max_shots, self.max_seconds, self.max_depth, self.stop = max_shots, max_seconds, max_depth, stop
        self.shots = []      # dicts: png(bytes), title, path, features
        self.seen = []       # Screen objects
        self.t0 = time.time()
        self.taps = 0
        self.last_err = ""
        self.shot_of = {}
        self.foreign_streak = 0
        self.abort = ""
        self.debug = None

    # low level
    def launch(self):
        self.adb.run("shell", "monkey", "-p", self.pkg, "-c", "android.intent.category.LAUNCHER", "1")
        time.sleep(2.5)

    def restart(self):
        self.adb.run("shell", "am", "force-stop", self.pkg)
        time.sleep(0.5)
        self.launch()

    def dump(self):
        for _ in range(3):
            out = self.adb.run("shell", "uiautomator", "dump", "/sdcard/hm_ui.xml")
            raw = self.adb.run("exec-out", "cat", "/sdcard/hm_ui.xml", binary=True)
            nodes = parse_dump(raw)
            if nodes is not None: return Screen(nodes, self.pkg)
            self.last_err = (out or "")[:200].strip() or raw[:200].decode("utf-8", "replace").strip()
            time.sleep(0.7)
        s = Screen([], self.pkg); s.raw = self.last_err
        return s

    def tap(self, c):
        self.taps += 1
        self.adb.run("shell", "input", "tap", str(c[0]), str(c[1]))
        time.sleep(1.0)

    def back(self):
        self.adb.run("shell", "input", "keyevent", "4")
        time.sleep(0.8)

    def png(self):
        return self.adb.run("exec-out", "screencap", "-p", binary=True, timeout=30)

    def out_of_budget(self):
        return (self.stop() or self.abort or len(self.shots) >= self.max_shots or
                time.time() - self.t0 > self.max_seconds or self.taps > 2500)

    def known(self, s):
        return any(s.similar(o) for o in self.seen)

    def record(self, s, path, taps=()):
        data = raw = self.png()
        if self.blur and Image is not None:
            try: data = blur_regions(data, s.private_rects())
            except Exception as e: self.log("blur failed: %s" % e)
        self.seen.append(s)
        shot = {"png": data, "title": s.title(), "path": list(path), "features": s.features(), "pages": 1}
        self.shots.append(shot)
        self.shot_of[id(s)] = shot
        self.log("%d) %s" % (len(self.shots), s.title()))
        if self.scroll and Image is not None and not s.is_modal():
            try: self.scroll_capture(s, raw, shot, list(taps))
            except Exception as e: self.log("   scroll failed: %s" % e)

    def swipe(self, x, y1, y2, ms=700):
        self.adb.run("shell", "input", "swipe", str(x), str(y1), str(x), str(y2), str(ms))
        time.sleep(0.8)

    def scroll_capture(self, s, raw0, shot, taps):
        x, top, bottom = s.scroll_region()
        h = bottom - top
        if h < 300: return
        rows = [_rowsig(raw0)]
        imgs = [Image.open(io.BytesIO(shot["png"])).convert("RGB")]
        shifts, extra, moved = [], {"buttons": [], "texts": []}, 0
        fail = False; failraw = None
        for i in range(self.max_swipes):
            if self.stop(): break
            self.swipe(x, top + int(h * 0.80), top + int(h * 0.25))
            moved += 1
            raw = self.png()
            r = _rowsig(raw)
            sh = find_shift(rows[-1], r, top, bottom)
            if sh is None:
                if same_fraction(rows[-1], r, top, bottom) >= 0.4:
                    moved -= 1; break            # nothing moved: end of the list (or not scrollable)
                fail = True; failraw = raw; break  # moved but could not align
            blurred = raw
            if self.blur:
                try: blurred = blur_regions(raw, self.dump().private_rects())
                except Exception: pass
            else:
                pass
            rows.append(r); shifts.append(sh)
            imgs.append(Image.open(io.BytesIO(blurred)).convert("RGB"))
            if sh < 0.15 * h: break
        if len(imgs) > 1:
            long = stitch(imgs, shifts, top, bottom)
            b = io.BytesIO(); long.save(b, "PNG")
            shot["png"] = b.getvalue(); shot["pages"] = len(imgs)
            self.log("   scrolled: %d screens stitched into one tall image%s" % (len(imgs), " (the rest could not be aligned)" if fail else ""))
        elif fail and failraw is not None:
            try:
                if self.blur: failraw = blur_regions(failraw, self.dump().private_rects())
            except Exception: pass
            self.shots.append({"png": failraw, "title": shot["title"] + " (2)", "path": shot["path"] + ["scroll"],
                               "features": {"buttons": [], "fields": [], "texts": []}, "pages": 1})
            self.log("   scrolled but could not stitch, kept as a separate shot")
        # go back to the top so later taps hit the right places
        for _ in range(moved + 1):
            self.swipe(x, top + int(h * 0.25), top + int(h * 0.80), 350)
            r = _rowsig(self.png())
            if same_fraction(rows[0], r, top, bottom) >= 0.9: break
        cur = self.dump()
        if not cur.similar(s):
            self.replay(taps)

    def replay(self, taps):
        self.restart()
        for c in taps:
            if c and c[0] == "scroll":
                x, top, bottom = c[2]
                for _ in range(c[1]): self.swipe(x, top + int((bottom - top) * 0.80), top + int((bottom - top) * 0.25))
            else:
                self.tap(c)

    def return_to(self, parent, taps):
        for _ in range(3):                      # first Back may only hide the keyboard
            self.back()
            s = self.dump()
            if s.similar(parent): return s
            if s.foreign or not s.nodes: break
        if s.foreign or not s.nodes: self.launch(); s = self.dump()
        if s.similar(parent): return s
        self.replay(taps)
        return self.dump()

    def explore(self, screen, path, taps, depth, tabs=True, top=True):
        home_tab = screen.selected_tab()
        done, cur, page, scrolls = set(), screen, 0, []
        while True:
            for c, lab, is_tab, is_row in cur.targets(tabs=tabs, top=top and page == 0):
                key = (lab, is_tab)
                if key in done: continue
                done.add(key)
                if self.out_of_budget(): return
                my_taps = taps + list(scrolls)      # how to get back to this scrolled state from the parent
                if not self.visit(cur, c, lab, is_tab, is_row, home_tab, path, my_taps, depth): return
            if self.out_of_budget(): return
            # more entries below? scroll the list and look again
            if page >= 12: break
            if not any(n["scroll"] for n in cur.nodes) and not cur.targets(tabs=tabs, top=top): break   # nothing to open, nothing marked scrollable
            x, t0, b0 = cur.scroll_region()
            self.swipe(x, t0 + int((b0 - t0) * 0.80), t0 + int((b0 - t0) * 0.25))
            nxt = self.dump()
            if nxt.foreign or not nxt.nodes or nxt.sig == cur.sig: break
            page += 1
            scrolls.append(("scroll", 1, (x, t0, b0)))
            cur = nxt
            sh = self.shot_of.get(id(screen))
            if sh:                                   # entries found further down belong to this screen's feature list
                f2 = nxt.features()
                for k in ("buttons", "fields", "texts"):
                    sh["features"][k] = list(dict.fromkeys(sh["features"][k] + f2[k]))[:300]
        if page:                                # back to the top of the list
            for _ in range(page + 1):
                x, t0, b0 = screen.scroll_region()
                self.swipe(x, t0 + int((b0 - t0) * 0.25), t0 + int((b0 - t0) * 0.80), 350)
                if self.dump().similar(screen): break

    def visit(self, screen, c, lab, is_tab, is_row, home_tab, path, taps, depth):
        """Tap one entry, record the screen it opens, explore inside it, come back. False = stop everything."""
        self.tap(c)
        s = self.dump()
        if s.foreign or not s.nodes:       # left the app (chooser, permission dialog, lock screen...)
            why = ("نوافذ أخرى: " + ", ".join(s.pkgs[:3])) if s.pkgs else ("تعذر قراءة الشاشة: " + (s.raw or "؟"))
            self.log("   left the app (%s), coming back" % why)
            if self.debug is None:
                try: self.debug = self.png()
                except Exception: pass
            recovered = False
            for _ in range(3):
                self.back()
                s2 = self.dump()
                if not (s2.foreign or not s2.nodes): recovered = True; break
            if recovered: self.foreign_streak = 0
            else:
                self.foreign_streak += 1
                self.launch()
                if self.foreign_streak >= 3:
                    self.abort = ("توقفت: الشاشة بقيت خارج التطبيق (%s). تأكد أن الجوال مفتوح وما فيه نافذة صلاحيات أو إشعار فوق التطبيق." % why)
                    self.log(self.abort); return False
            cur = self.dump()
            if not cur.similar(screen): self.replay(taps)
            return True
        self.foreign_streak = 0
        if s.similar(screen):
            return True                         # nothing changed
        if not is_row:
            if self.known(s):
                self.return_to(screen, taps); return True
            if not s.is_modal() and s.title() == screen.title() and not is_tab:
                self.log("   (same screen, other filter: %s) skipped" % (lab or "?"))
                self.seen.append(s)
                return True
        elif self.known(s) and any(s.sig == o.sig for o in self.seen):
            self.return_to(screen, taps); return True
        child_taps = taps + [c]
        self.record(s, path + [lab or "؟"], child_taps)
        if depth + 1 < self.max_depth:
            self.explore(s, path + [lab or "؟"], child_taps, depth + 1, tabs=False, top=False)
        if self.out_of_budget(): return True
        if is_tab and home_tab:             # tabs are siblings: switch back, never press Back (it would leave the app)
            self.tap(home_tab)
            cur = self.dump()
            if not cur.similar(screen): self.return_to(screen, taps)
        else:
            self.return_to(screen, taps)
        return True

    def run(self):
        self.restart()
        first = self.dump()
        if first.foreign or not first.nodes:
            self.launch(); first = self.dump()
        if first.foreign or not first.nodes:
            try: self.debug = self.png()
            except Exception: pass
            self.abort = ("ما قدرت أقرأ شاشة التطبيق بعد تشغيله (%s). افتح الجوال وتأكد أن التطبيق يفتح، وجرب مرة ثانية." %
                          (", ".join(first.pkgs[:3]) or first.raw or "؟"))
            self.log(self.abort)
            return []
        self.record(first, ["main"], [])
        self.explore(first, ["main"], [], 0)
        return self.shots

# ---------------------------------------------------------------- output

def blur_regions(png, rects):
    if not rects: return png
    from PIL import ImageFilter
    im = Image.open(io.BytesIO(png)).convert("RGB")
    for x1, y1, x2, y2 in rects:
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(im.width, x2), min(im.height, y2)
        if x2 > x1 and y2 > y1:
            im.paste(im.crop((x1, y1, x2, y2)).filter(ImageFilter.GaussianBlur(18)), (x1, y1))
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


def shrink(png, width=720, q=72):
    if Image is None: return png, "png"
    im = Image.open(io.BytesIO(png)).convert("RGB")
    if im.width > width:
        im = im.resize((width, int(im.height * width / im.width)), Image.LANCZOS)
    if im.height > 16000:                      # WebP size limit
        im = im.resize((int(im.width * 16000 / im.height), 16000), Image.LANCZOS)
    b = io.BytesIO(); im.save(b, "WEBP", quality=q, method=6)
    return b.getvalue(), "webp"


def is_black(png):
    if Image is None: return False
    im = Image.open(io.BytesIO(png)).convert("L").resize((16, 16))
    return im.getextrema()[1] < 12


def build_features(info, pkg, shots):
    L = ["# قائمة ميزات التطبيق (مستخرجة تلقائياً)", "",
         "> مستخرجة آلياً من الشاشات المرئية فقط. ما تعمله كل وظيفة فعلياً لازم يُراجع قبل النشر.", "",
         "## معلومات التطبيق", "- الاسم: %s" % (info.get("label") or pkg), "- الحزمة: %s" % pkg,
         "- الإصدار: %s" % (info.get("version") or "؟")]
    if info.get("permissions"): L.append("- الصلاحيات: " + "، ".join(info["permissions"]))
    if info.get("activities"): L.append("- الشاشات المعرّفة في التطبيق: " + "، ".join(dict.fromkeys(info["activities"])))
    L += ["", "## الشاشات"]
    data = []
    for i, s in enumerate(shots, 1):
        f = s["features"]
        L += ["", "### %d. %s" % (i, s["title"]), "- الملف: screenshots/%s" % s["file"],
              "- الوصول إليها: " + " ← ".join(s["path"])]
        if s.get("pages", 1) > 1: L.append("- صورة طويلة: %d شاشات متتالية بالتمرير" % s["pages"])
        if f["buttons"]: L.append("- الأزرار والقوائم: " + "، ".join(f["buttons"]))
        if f["fields"]: L.append("- الحقول: " + "، ".join(f["fields"]))
        if f["texts"]: L.append("- نصوص ظاهرة: " + "، ".join(f["texts"][:40]))
        data.append({"index": i, "file": s["file"], "title": s["title"], "path": s["path"], **f})
    L += ["", "## مسودة وصف (للمراجعة)", ""]
    for i, s in enumerate(shots, 1):
        b = s["features"]["buttons"][:6]
        L.append("- شاشة «%s»%s" % (s["title"], (": فيها " + "، ".join(b)) if b else ""))
    return "\n".join(L) + "\n", {"app": info, "package": pkg, "screens": data}


def write_zip(out_zip, info, pkg, shots, debug=None, note=""):
    for i, s in enumerate(shots, 1):
        s["file"] = "%02d-%s.%s" % (i, re.sub(r"[\\/:*?\"<>|\s]+", "_", s["title"]).strip("_")[:30] or "screen", s["ext"])
    md, js = build_features(info, pkg, shots)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for s in shots: z.writestr("screenshots/" + s["file"], s["data"])
        if note: md = "> تنبيه: " + note + "\n\n" + md
        if debug:
            d, ext = shrink(debug)
            z.writestr("debug/outside-app.%s" % ext, d)
        z.writestr("features.md", md.encode("utf-8"))
        z.writestr("features.json", json.dumps(js, ensure_ascii=False, indent=1).encode("utf-8"))
    return os.path.getsize(out_zip)


def process(adb, apk, pkg, install, log, stop=lambda: False, label=None, **kw):
    info = {}
    if apk:
        info = apk_info(apk)
        pkg = pkg or info.get("package")
        log("APK: %s %s" % (pkg, info.get("version", "")))
        if install:
            out = adb.run("install", "-r", apk, timeout=180)
            log("install: " + out.strip().splitlines()[-1] if out.strip() else "install: no output")
            if "Success" not in out:
                log("لم يتم التثبيت (قد يكون موقّعاً بمفتاح مختلف). سأستخدم النسخة المثبتة إن وجدت.")
    if not pkg: raise RuntimeError("no package")
    if pkg not in adb.run("shell", "pm", "list", "packages", pkg):
        raise RuntimeError("التطبيق غير مثبت على الجوال: " + pkg)
    if not apk:
        v = re.search(r"versionName=(\S+)", adb.run("shell", "dumpsys", "package", pkg))
        info = {"package": pkg, "version": v.group(1) if v else "", "label": label or "", "permissions": [], "activities": []}
    ex = Explorer(adb, pkg, log=log, stop=stop, **kw)
    shots = ex.run()
    process.extra = {"debug": ex.debug, "note": ex.abort}
    for s in shots:
        if is_black(s["png"]): log("تنبيه: شاشة «%s» سوداء (التطبيق يمنع لقطات الشاشة)" % s["title"])
        s["data"], s["ext"] = shrink(s["png"])
    return info, pkg, shots


def list_apps(adb, log=print, cb=lambda pkg, label, icon: None, stop=lambda: False):
    """Installed third-party apps with real name + icon (read from each app's APK, cached)."""
    cache = os.path.join(tempfile.gettempdir(), "AppShots_cache"); os.makedirs(cache, exist_ok=True)
    pkgs = sorted(l.split(":", 1)[1].strip() for l in adb.run("shell", "pm", "list", "packages", "-3").splitlines() if ":" in l)
    for pkg in pkgs:
        if stop(): return
        label, icon = "", None
        try:
            path = next((l.split(":", 1)[1].strip() for l in adb.run("shell", "pm", "path", pkg).splitlines() if l.strip().startswith("package:") and l.strip().endswith("base.apk")), "")
            if not path:
                path = next((l.split(":", 1)[1].strip() for l in adb.run("shell", "pm", "path", pkg).splitlines() if ":" in l), "")
            size = adb.run("shell", "stat", "-c", "%s", path).strip() if path else ""
            key = os.path.join(cache, re.sub(r"[^\w.]", "_", pkg) + "_" + re.sub(r"\D", "", size))
            if os.path.exists(key + ".json"):
                label = json.load(open(key + ".json", encoding="utf-8")).get("label", "")
                if os.path.exists(key + ".png") and Image: icon = Image.open(key + ".png").convert("RGBA")
            elif path and size.isdigit() and int(size) < 250 * 1048576:
                tmp = key + ".apk"
                adb.run("pull", path, tmp, timeout=300)
                if os.path.exists(tmp):
                    label, icon = apk_visual(tmp)
                    os.remove(tmp)
                    json.dump({"label": label}, open(key + ".json", "w", encoding="utf-8"), ensure_ascii=False)
                    if icon is not None: icon.save(key + ".png")
        except Exception as e:
            log("app list: %s: %s" % (pkg, e))
        cb(pkg, label, icon)

# ---------------------------------------------------------------- GUI

def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    import threading, queue
    root = tk.Tk(); root.title("AppShots - لقطات التطبيقات")
    root.geometry("780x700")
    q = queue.Queue(); state = {"stop": False, "adb": None}
    apk_var, inst_var = tk.StringVar(), tk.BooleanVar(value=True)
    pkg_var = tk.StringVar()
    font = ("Segoe UI", 11)
    tk.Label(root, text="1) وصّل الجوال بالكيبل وفعّل خيار تصحيح USB ثم اقبل رسالة السماح", font=font, anchor="e").pack(fill="x", padx=10, pady=(10, 2))
    row = tk.Frame(root); row.pack(fill="x", padx=10, pady=4)
    tk.Entry(row, textvariable=apk_var, font=font).pack(side="left", fill="x", expand=True)
    tk.Button(row, text="اختر ملف APK", font=font, command=lambda: apk_var.set(filedialog.askopenfilename(filetypes=[("APK", "*.apk")]))).pack(side="left", padx=4)
    tk.Checkbutton(root, text="ثبّت الـAPK على الجوال أولاً (إذا ما تبي، علّم الخيار وخلّه فاضي وحدد التطبيق المثبت)", variable=inst_var, font=font).pack(anchor="e", padx=10)
    blur_var = tk.BooleanVar(value=False); scroll_var = tk.BooleanVar(value=True)
    tk.Checkbutton(root, text="التمرير لتصوير المحتوى اللي تحت الشاشة (صورة طويلة)", variable=scroll_var, font=font).pack(anchor="e", padx=10)
    tk.Checkbutton(root, text="تمويه الأسماء والأرقام (اختياري، افتراضياً بدون تمويه)", variable=blur_var, font=font).pack(anchor="e", padx=10)
    row2 = tk.Frame(root); row2.pack(fill="x", padx=10, pady=4)
    tk.Label(row2, text="أو اختر تطبيقاً مثبتاً على الجوال:", font=font).pack(side="right")
    tk.Button(row2, text="حمّل قائمة التطبيقات", font=font, command=lambda: load_pk()).pack(side="right", padx=6)
    flt = tk.StringVar(); tk.Entry(row2, textvariable=flt, font=font, width=18).pack(side="left")
    tk.Label(row2, text="بحث:", font=font).pack(side="left", padx=4)
    ttk.Style().configure("Apps.Treeview", rowheight=44, font=font)
    tree = ttk.Treeview(root, style="Apps.Treeview", show="tree", height=6, selectmode="browse")
    tree.pack(fill="x", padx=10)
    apps = {}; icons = {}
    def refresh(*_):
        f = flt.get().strip().lower()
        for p, (lab, ic) in apps.items():
            vis = (not f) or f in lab.lower() or f in p.lower()
            if vis and not tree.exists(p):
                tree.insert("", "end", iid=p, text="  %s   (%s)" % (lab or p, p), image=ic)
            elif not vis and tree.exists(p): tree.delete(p)
    flt.trace_add("write", refresh)
    tree.bind("<<TreeviewSelect>>", lambda e: pkg_var.set(tree.selection()[0]) if tree.selection() else None)
    def add_app(pkg, lab, im):
        from PIL import ImageTk, Image as PI
        if im is None:
            im = PI.new("RGBA", (40, 40), (90, 110, 160, 255))
        ph = ImageTk.PhotoImage(im.resize((40, 40))); icons[pkg] = ph
        apps[pkg] = (lab, ph); refresh()
    def load_pk():
        try:
            a = Adb(); d = [x for x in a.devices() if x[1] == "device"]
            if not d: messagebox.showwarning("AppShots", "ما وجدت جوال. تأكد من الكيبل وتصحيح USB."); return
            a.serial = d[0][0]
        except Exception as e: messagebox.showerror("AppShots", str(e)); return
        for i in tree.get_children(): tree.delete(i)
        apps.clear()
        log("جاري تحميل أسماء وأيقونات التطبيقات (أول مرة تاخذ دقيقة أو أكثر، بعدها سريع)...")
        threading.Thread(target=lambda: list_apps(a, log, lambda p, l, i: q.put(("app", (p, l, i)))), daemon=True).start()
    logbox = tk.Text(root, height=10, font=("Consolas", 10)); logbox.pack(fill="both", expand=True, padx=10, pady=6)
    btns = tk.Frame(root); btns.pack(pady=6)
    start = tk.Button(btns, text="ابدأ", font=("Segoe UI", 12, "bold"), width=14)
    start.pack(side="left", padx=6)
    tk.Button(btns, text="إيقاف", font=font, command=lambda: state.update(stop=True)).pack(side="left", padx=6)

    def log(m): q.put(("log", str(m)))

    def work():
        try:
            a = Adb(log=log); ds = [d for d in a.devices() if d[1] == "device"]
            if not ds:
                log("ما وجدت جوال جاهز. افتح الجوال، اقبل رسالة 'السماح بتصحيح USB'، وجرب مرة ثانية."); q.put(("done", None)); return
            a.serial = ds[0][0]; log("الجوال: " + a.serial)
            apk = apk_var.get().strip() or None
            pkg = pkg_var.get().strip() or None
            info, pkg, shots = process(a, apk, pkg, inst_var.get(), log, stop=lambda: state["stop"], label=(apps.get(pkg) or ("",))[0], blur=blur_var.get(), scroll=scroll_var.get())
            if not shots: log("لا توجد لقطات."); q.put(("done", None)); return
            q.put(("review", (info, pkg, shots)))
        except Exception as e:
            log("خطأ: %s" % e); q.put(("done", None))

    def review(info, pkg, shots):
        w = tk.Toplevel(root); w.title("راجع اللقطات: ألغِ التحديد عن أي لقطة فيها بيانات حساسة"); w.geometry("900x640")
        canvas = tk.Canvas(w); sb = tk.Scrollbar(w, command=canvas.yview); canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); canvas.pack(fill="both", expand=True)
        inner = tk.Frame(canvas); canvas.create_window((0, 0), window=inner, anchor="nw")
        vars_, imgs = [], []
        from PIL import ImageTk
        for i, s in enumerate(shots):
            im = Image.open(io.BytesIO(s["png"])).convert("RGB"); im.thumbnail((160, 280))
            ph = ImageTk.PhotoImage(im); imgs.append(ph)
            f = tk.Frame(inner, bd=1, relief="solid"); f.grid(row=i // 5, column=i % 5, padx=4, pady=4)
            tk.Label(f, image=ph).pack()
            v = tk.BooleanVar(value=True); vars_.append(v)
            tk.Checkbutton(f, text=s["title"][:22], variable=v).pack()
        inner.update_idletasks(); canvas.configure(scrollregion=canvas.bbox("all"))
        def save():
            keep = [s for s, v in zip(shots, vars_) if v.get()]
            out = filedialog.asksaveasfilename(defaultextension=".zip", initialfile=(pkg.split(".")[-1] + "-screenshots.zip"), filetypes=[("ZIP", "*.zip")])
            if not out: return
            size = write_zip(out, info, pkg, keep, **process.extra)
            messagebox.showinfo("AppShots", "تم الحفظ: %s\nالحجم: %.1f MB" % (out, size / 1048576))
            w.destroy()
            try: os.startfile(os.path.dirname(out))
            except Exception: pass
        tk.Button(w, text="حفظ ملف ZIP", font=("Segoe UI", 12, "bold"), command=save).pack(side="bottom", pady=6)
        w.imgs = imgs

    def poll():
        try:
            while True:
                k, v = q.get_nowait()
                if k == "log": logbox.insert("end", v + "\n"); logbox.see("end")
                elif k == "app": add_app(*v)
                elif k == "review":
                    start.config(state="normal"); review(*v)
                elif k == "done": start.config(state="normal")
        except queue.Empty: pass
        root.after(200, poll)

    def go():
        if not apk_var.get().strip() and not pkg_var.get().strip():
            messagebox.showwarning("AppShots", "اختر ملف APK أو تطبيقاً مثبتاً"); return
        state["stop"] = False; start.config(state="disabled"); logbox.delete("1.0", "end")
        threading.Thread(target=work, daemon=True).start()
    start.config(command=go)
    poll(); root.mainloop()

# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk"); ap.add_argument("--package"); ap.add_argument("--out", default="")
    ap.add_argument("--no-install", action="store_true"); ap.add_argument("--no-review", action="store_true")
    ap.add_argument("--serial"); ap.add_argument("--adb"); ap.add_argument("--max-shots", type=int, default=40)
    ap.add_argument("--max-seconds", type=int, default=900); ap.add_argument("--blur", action="store_true"); ap.add_argument("--no-scroll", action="store_true")
    a = ap.parse_args()
    if not (a.apk or a.package):
        return gui()
    adb = Adb(serial=a.serial, exe=a.adb)
    if not adb.serial:
        ds = [d for d in adb.devices() if d[1] == "device"]
        if not ds: print("no device"); return 2
        adb.serial = ds[0][0]
    info, pkg, shots = process(adb, a.apk, a.package, not a.no_install, print, max_shots=a.max_shots, max_seconds=a.max_seconds, blur=a.blur, scroll=not a.no_scroll)
    out = a.out or (pkg.split(".")[-1] + "-screenshots.zip")
    if os.path.isdir(out): out = os.path.join(out, pkg.split(".")[-1] + "-screenshots.zip")
    print("saved", out, write_zip(out, info, pkg, shots, **process.extra), "bytes")


if __name__ == "__main__":
    sys.exit(main() or 0)
