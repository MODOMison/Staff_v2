"""
talent_tree.py  —  Concept Staff  ·  Talent Tree mode  (v2)
============================================================================

A full-window RPG-style talent-tree navigation for the Staff app.

This version (v2):
  * WIRES THE REAL ABILITIES.  Each node launches the genuine ConceptStaff
    feature (Spirit chat, Scrying Glass, Terminal, Image Forge, Key Ring …).
    It does this WITHOUT touching StaffPanel.py: it subclasses ConceptStaff
    with a headless __init__ so it inherits every ability method but builds
    none of the old panel UI.
  * Renders nodes / edges / background through PIL (super-sampled + LANCZOS),
    so discs, rings and diagonal lines are smooth — no more jagged Canvas
    aliasing.
  * Is DPI-aware, so it is crisp on high-DPI / scaled Windows displays.
  * Uses the golden staff art as the literal TRUNK on the left, faded into a
    deep-space nebula so the node field stays readable.
  * Has real depth: branches run several TIERS deep with RARITY ranks
    (Common / Rare / Epic / Legendary), rank-gate "mastery" nodes, a Pro
    membership tier, and a Legendary capstone that opens the full classic
    Staff panel.

Run it directly:

    python talent_tree.py

StaffPanel.py and Staff.py are never modified.
"""

import os
import sys
import math
import queue
import random
import subprocess
import tkinter as tk
from tkinter import messagebox

import licensing

# ── DPI awareness (must run before any Tk root) ───────────────────────────────
# Without this, Windows bitmap-stretches the window on scaled displays, which is
# what made the previous build look blurry / pixelated.
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor v2
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()        # system DPI fallback
except Exception:
    pass

# Borrow the existing visual language AND the real ability implementations.
# Importing StaffPanel is side-effect free (it has an __main__ guard).
from StaffPanel import (
    ConceptStaff,
    ICON_DIR, draw_vector_icon, _mix, _font, PIL_AVAILABLE,
    GOLD, GOLD_DARK, GOLD_BRIGHT, NAVY_0, NAVY_1, NAVY_2, SAPPHIRE, SAPPHIRE_H,
)

if PIL_AVAILABLE:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk, ImageOps, ImageChops

HERE = os.path.dirname(os.path.abspath(__file__))
BG_IMAGE   = os.path.join(HERE, "background.png")

# ── Palette ───────────────────────────────────────────────────────────────────
BG_TOP   = "#05070f"
BG_BOT   = "#0a1530"
LOCK_RING  = "#3a3f4d"
LOCK_FILL  = "#0b0e16"
LOCK_ICON  = "#5a6070"
PRO_PURPLE = "#9a5cff"
PRO_GOLD   = "#ffcf5a"
CYAN       = "#7fd4ff"

# Rarity rank → accent ring colour (used when a node is unlocked / available).
RANK_RING = {
    "common": "#ffd36a",   # gold
    "rare":   "#5fd0ff",   # sapphire-cyan
    "epic":   "#b483ff",   # arcane purple
    "legend": "#ff9a3c",   # legendary amber
}
RANK_NAME = {"common": "Common", "rare": "Rare", "epic": "Epic", "legend": "Legendary"}

# ── Global UI scale ───────────────────────────────────────────────────────────
# The process is DPI-aware (crisp), which means 1x pixels are physically TINY on
# a high-DPI / scaled display. So the whole design is authored at 1x and then
# multiplied up by SCALE, derived from the system DPI so the UI is the same
# physical size as every other app. Bump UI_ZOOM if you want it bigger still.
UI_ZOOM = 0.7
def _detect_scale():
    try:
        import ctypes
        dpi = ctypes.windll.user32.GetDpiForSystem()
        return max(1.0, min(2.25, dpi / 96.0))
    except Exception:
        return 1.5
DPI_SCALE = _detect_scale()        # the OS display scale (e.g. 2.0 at 200%)
SCALE     = DPI_SCALE * UI_ZOOM    # GRAPHICS scale — tune via UI_ZOOM
# Fonts are scaled separately (FONT_SCALE) so the TEXT stays readable at the OS
# size even when the graphics are zoomed down with UI_ZOOM.
FONT_SCALE = DPI_SCALE

def S(v):
    """Scale a 1x design value to physical pixels."""
    return int(round(v * SCALE))

RADII = {k: S(v) for k, v in
         {"root": 50, "hub": 42, "skill": 34, "passive": 24, "capstone": 48}.items()}

# Canvas scroll region — large enough that the nebula fills a maximised /
# fullscreen window with the tree centred (no dead band at the edges).
REGION = tuple(S(v) for v in (-360, -180, 1820, 1140))
CONTENT_CENTER = (S(950), S(515))   # the point we keep centred in the viewport
SS = 4   # node super-sampling factor
ES = 2   # edge-layer super-sampling factor
GLOW_FRAMES = 18   # pulse-halo frames — more = smoother breathing

# Staff trunk placement (tree-space top-left) and rendered height.
# The staff is the backdrop trunk on the left; the tree ROOT sits just off its
# right side (at the spot the user marked) so the staff art is never obscured.
STAFF_H  = S(1180)
STAFF_XY = (S(-320), S(-55))
CRYSTAL_POS = (S(200), S(380))   # staff's blue star-crystal (aura sits here)
ROOT_POS    = (S(430), S(500))


# ── Tree definition ───────────────────────────────────────────────────────────
# One dict per node.  This mirrors StaffPanel._actions() and adds the fields
# that shape the tree:
#   pos       where it sits (tree space, 1x — scaled by S() below)
#   requires  parent ids — these draw the connecting branch lines ONLY; they
#             no longer gate anything (free items always work, see state_of)
#   rank      rarity            (common | rare | epic | legend)  → colour
#   tier      depth band        (0 = trunk … 3 = capstone)       → footer
#   pro       True  = a paid ability — locked until the user buys Pro
#             False = free — works immediately
#   act       name of the REAL ConceptStaff method to run, or:
#               None        → structural node (hub / mastery passive)
#               "__grand__" → open the full classic Staff panel
#
# Adding a feature later is still one entry here, exactly like the registry.
#
# Layout note: positions are deliberately IRREGULAR — branches fan out at
# uneven angles and distances and curl, so it reads like an organic arcane
# tree rather than three tidy rows.

NODES = [
    # ── Trunk ─────────────────────────────────────────────────────────────
    {"id": "root", "label": "The Staff", "icon": "trident", "kind": "root",
     "pos": (430, 520), "requires": [], "rank": "legend", "tier": 0, "pro": False,
     "act": None, "desc": "The artifact itself. All power flows from here."},

    # ── Branch hubs (uneven angles off the root) ──────────────────────────
    {"id": "gw", "label": "Gateways", "icon": None, "kind": "hub",
     "pos": (612, 296), "requires": ["root"], "rank": "rare", "tier": 1, "pro": False,
     "act": None, "desc": "Portals to tools and the hidden corners of your machine."},
    {"id": "dv", "label": "Divination", "icon": None, "kind": "hub",
     "pos": (706, 532), "requires": ["root"], "rank": "rare", "tier": 1, "pro": False,
     "act": None, "desc": "Sight, communion and command over the system."},
    {"id": "fg", "label": "The Forge", "icon": None, "kind": "hub",
     "pos": (588, 742), "requires": ["root"], "rank": "rare", "tier": 1, "pro": False,
     "act": None, "desc": "Creation and secrets — image, lore and vault."},

    # ── Gateways branch (curls up and to the right) ───────────────────────
    {"id": "attune", "label": "Attune", "icon": "atune", "kind": "skill",
     "pos": (628, 122), "requires": ["gw"], "rank": "common", "tier": 2, "pro": False,
     "act": "atune_staff", "desc": "Bind or release sites from the Portals roster."},
    {"id": "portals", "label": "Portals", "icon": "target", "kind": "skill",
     "pos": (792, 188), "requires": ["gw"], "rank": "common", "tier": 2, "pro": False,
     "act": "open_websites", "desc": "Open your roster of AI tool sites in one gesture."},
    {"id": "gw_rank", "label": "Gatekeeper", "icon": None, "kind": "passive",
     "pos": (986, 236), "requires": ["portals"], "rank": "rare", "tier": 2, "pro": False,
     "act": None, "desc": "Master of thresholds — heart of the Gateway arts."},
    {"id": "godmode", "label": "God Mode", "icon": "god", "kind": "skill",
     "pos": (1168, 118), "requires": ["gw_rank"], "rank": "epic", "tier": 3, "pro": True,
     "act": "create_god_mode_panel", "desc": "Summon the Windows master control panel."},
    {"id": "veil", "label": "Hidden Zone", "icon": "portal", "kind": "skill",
     "pos": (1252, 296), "requires": ["gw_rank"], "rank": "rare", "tier": 3, "pro": True,
     "act": "create_hidden_zone", "desc": "Conjure an invisible folder on your Desktop."},

    # ── Divination branch (thrusts straight out to the right) ─────────────
    {"id": "spirit", "label": "Spirit", "icon": "spirit", "kind": "skill",
     "pos": (884, 426), "requires": ["dv"], "rank": "rare", "tier": 2, "pro": False,
     "act": "commune_with_spirit", "desc": "Commune with the Spirit of the Staff (AI chat)."},
    {"id": "scry", "label": "Scry", "icon": "scry", "kind": "skill",
     "pos": (912, 566), "requires": ["dv"], "rank": "common", "tier": 2, "pro": False,
     "act": "scrying_glass", "desc": "Scrying Glass — live CPU, RAM and disk meters."},
    {"id": "teleport", "label": "Teleport", "icon": "teleport", "kind": "skill",
     "pos": (838, 678), "requires": ["dv"], "rank": "common", "tier": 2, "pro": False,
     "act": "teleport", "desc": "Leap instantly to any of your key folders."},
    {"id": "dv_rank", "label": "Seer", "icon": None, "kind": "passive",
     "pos": (1094, 508), "requires": ["scry"], "rank": "rare", "tier": 2, "pro": False,
     "act": None, "desc": "Deepened sight — heart of the greater Divinations."},
    {"id": "terminal", "label": "Terminal", "icon": "terminal", "kind": "skill",
     "pos": (1288, 432), "requires": ["dv_rank"], "rank": "rare", "tier": 3, "pro": False,
     "act": "summon_terminal", "desc": "Summon PowerShell, CMD, or Windows Terminal."},
    {"id": "mana", "label": "Mana", "icon": "mana", "kind": "skill",
     "pos": (1336, 596), "requires": ["dv_rank"], "rank": "epic", "tier": 3, "pro": True,
     "act": "sense_mana", "desc": "Sense Mana — live process list with the power to banish."},

    # ── Forge branch (curls down and to the right) ────────────────────────
    {"id": "forge", "label": "Forge", "icon": "forge", "kind": "skill",
     "pos": (786, 806), "requires": ["fg"], "rank": "rare", "tier": 2, "pro": False,
     "act": "image_forge", "desc": "Image Forge — conjure pictures from a prompt."},
    {"id": "lore", "label": "Lore", "icon": "lore", "kind": "skill",
     "pos": (642, 912), "requires": ["fg"], "rank": "common", "tier": 2, "pro": False,
     "act": "lore_engine", "desc": "Lore Engine — a chat that remembers across sessions."},
    {"id": "fg_rank", "label": "Artificer", "icon": None, "kind": "passive",
     "pos": (998, 806), "requires": ["forge"], "rank": "rare", "tier": 2, "pro": False,
     "act": None, "desc": "Hands of creation — heart of the master Forge works."},
    {"id": "keyring", "label": "Key Ring", "icon": "keyring", "kind": "skill",
     "pos": (1262, 722), "requires": ["fg_rank"], "rank": "epic", "tier": 3, "pro": True,
     "act": "key_ring", "desc": "Vault of credentials, sealed with Windows DPAPI."},
    {"id": "capture", "label": "Capture", "icon": "capture", "kind": "skill",
     "pos": (1196, 902), "requires": ["fg_rank"], "rank": "rare", "tier": 3, "pro": True,
     "act": "screen_capture", "desc": "Screen Capture — freeze the moment to an image."},

    # ── Legendary capstone ────────────────────────────────────────────────
    {"id": "archmage", "label": "The Grand Staff", "icon": None, "kind": "capstone",
     "pos": (1512, 476), "requires": ["gw_rank", "dv_rank", "fg_rank"],
     "rank": "legend", "tier": 3, "pro": False, "act": "__grand__",
     "desc": "Channel every art at once — open the full Concept Staff panel."},
]

# Ids of the paid abilities (used by the Buy-Pro window to list perks).
PRO_IDS = [n["id"] for n in NODES if n["pro"]]

NODE_BY_ID = {n["id"]: n for n in NODES}

# Positions above are authored at 1x; scale them to physical pixels once.
for _n in NODES:
    _n["pos"] = (S(_n["pos"][0]), S(_n["pos"][1]))


# ══════════════════════════════════════════════════════════════════════════════
#  Headless ability host  —  the bridge to the REAL features
# ══════════════════════════════════════════════════════════════════════════════
class AbilityHost(ConceptStaff):
    """ConceptStaff with a headless __init__: it sets up only the state the
    ability methods touch (root, websites, spirit_history, the photo handles
    and a hidden status label) and builds NONE of the old panel UI.  Every
    real ability method is inherited unchanged from StaffPanel.ConceptStaff."""

    def __init__(self, root):
        self.root = root
        # Same default roster the classic panel ships with.
        self.websites = [
            "https://www.blackbox.ai/",
            "https://chat.openai.com/",
            "https://gemini.google.com/",
            "https://poe.com/",
            "https://civitai.com/",
            "https://huggingface.co/",
            "https://github.com/oobabooga/text-generation-webui",
            "https://app.diagrams.net/",
            "https://github.com/AUTOMATIC1111",
            "https://voyant-tools.org/",
        ]
        self.spirit_history = []
        self._particles     = []
        self._forge_photo   = None
        self._capture_photo = None
        # _set_status() writes here; it never has to be visible.
        self.label = tk.Label(root)


# ══════════════════════════════════════════════════════════════════════════════
#  PIL rendering helpers  (anti-aliased nodes, glows, edges, background)
# ══════════════════════════════════════════════════════════════════════════════

_PIL_ICON_CACHE = {}

def _pil_icon(name, size, locked):
    """Return a PIL RGBA icon, desaturated+dimmed when locked, or None."""
    if not (PIL_AVAILABLE and name):
        return None
    key = (name, size, locked)
    if key in _PIL_ICON_CACHE:
        return _PIL_ICON_CACHE[key]
    path = os.path.join(ICON_DIR, f"{name}.png")
    if not os.path.exists(path):
        _PIL_ICON_CACHE[key] = None
        return None
    try:
        img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
        if locked:
            r, g, b, a = img.split()
            gray = ImageOps.grayscale(img).point(lambda p: int(p * 0.5))
            a = a.point(lambda p: int(p * 0.55))
            img = Image.merge("RGBA", (gray, gray, gray, a))
    except Exception:
        img = None
    _PIL_ICON_CACHE[key] = img
    return img


def _palette(rank, state):
    """(ring, fill_edge, fill_center, label_colour) for a node state."""
    if state == "unlocked":
        return RANK_RING[rank], SAPPHIRE, NAVY_2, "#f7ead0"
    if state == "available":
        ring = _mix(RANK_RING[rank], "#7f8aa3", 0.25)
        return ring, "#0a1830", NAVY_1, "#cfe6ff"
    if state == "locked_pro":
        return PRO_PURPLE, "#1c1130", "#10081f", "#c9b3ff"
    return LOCK_RING, "#11151f", LOCK_FILL, "#5a6070"   # locked


def _radial(draw, cx, cy, r, edge_hex, center_hex):
    """Filled radial gradient disc (center → edge) via shrinking circles."""
    steps = max(2, r)
    for i in range(steps, 0, -1):
        t = i / steps
        col = _mix(center_hex, edge_hex, t)
        draw.ellipse([cx - i, cy - i, cx + i, cy + i], fill=col)


def _diamond_pts(cx, cy, r):
    return [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]


_NODE_PHOTO_CACHE = {}

def _node_photo(node, state):
    """Anti-aliased PhotoImage for a node body (+icon/glyph) in a given state."""
    key = (node["id"], state)
    if key in _NODE_PHOTO_CACHE:
        return _NODE_PHOTO_CACHE[key]

    kind = node["kind"]
    rank = node["rank"]
    R    = RADII[kind]
    pad  = S(12)
    D    = (R + pad) * 2
    locked = state in ("locked", "locked_pro")
    ring, fill_edge, fill_center, _ = _palette(rank, state)

    if not PIL_AVAILABLE:
        _NODE_PHOTO_CACHE[key] = None
        return None

    BIG = D * SS
    c   = BIG // 2
    rr  = R * SS
    img = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)
    ring_w = (S(3) if state == "unlocked" else S(2)) * SS

    if kind in ("root", "hub", "capstone"):
        pts = _diamond_pts(c, c, rr)
        d.polygon(pts, fill=fill_edge)
        # subtle inner gradient hint
        for k in range(4):
            t = k / 4
            ip = _diamond_pts(c, c, int(rr * (1 - 0.18 * (k + 1))))
            d.polygon(ip, fill=_mix(fill_center, fill_edge, t))
        d.line(pts + [pts[0]], fill=ring, width=ring_w, joint="curve")
        hi = _mix(ring, "#ffffff", 0.35)
        ip = _diamond_pts(c, c, rr - S(7) * SS)
        d.line(ip + [ip[0]], fill=hi, width=max(1, SS), joint="curve")
    else:
        _radial(d, c, c, rr, fill_edge, fill_center)
        d.ellipse([c - rr, c - rr, c + rr, c + rr], outline=ring, width=ring_w)
        hi = _mix(ring, "#ffffff", 0.30)
        off = S(5) * SS
        d.ellipse([c - rr + off, c - rr + off, c + rr - off, c + rr - off],
                  outline=hi, width=max(1, SS))

    # Downscale the body to its display size (this is what kills the jaggies).
    body = img.resize((D, D), Image.LANCZOS)

    # Icon / glyph centred on the body.
    if node["icon"]:
        ic = _pil_icon(node["icon"], int(R * 1.15), locked)
        if ic is not None:
            body.alpha_composite(ic, (D // 2 - ic.width // 2, D // 2 - ic.height // 2))
        else:
            # vector fallback would need a Tk canvas; skip — rare (PNGs exist).
            pass
    else:
        _glyph(body, D // 2, kind, ring, locked)

    # Lock / crown corner badge.
    if state == "locked":
        _lock_badge(body, D - R // 2 - 2, R // 2 + 2, LOCK_ICON)
    elif state == "locked_pro":
        _crown_badge(body, D - R // 2 - 2, R // 2)

    photo = ImageTk.PhotoImage(body)
    _NODE_PHOTO_CACHE[key] = photo
    return photo


def _glyph(body, c, kind, ring, locked):
    """Draw a rune (passive / hub) or radiant star (capstone) onto the body."""
    col = LOCK_ICON if locked else ring
    # render the glyph supersampled on a temp layer, then paste
    s = 64
    g = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(g)
    m = s // 2
    if kind == "capstone":
        # eight-point radiant star
        pts = []
        for i in range(16):
            ang = math.pi * i / 8
            rad = (m - 6) if i % 2 == 0 else (m - 22)
            pts.append((m + rad * math.cos(ang), m + rad * math.sin(ang)))
        gd.polygon(pts, fill=col)
        gd.ellipse([m - 7, m - 7, m + 7, m + 7], fill=_mix(col, "#ffffff", 0.4))
    else:
        # mastery rune: concentric diamond pips
        gd.polygon(_diamond_pts(m, m, m - 10), outline=col, width=3)
        gd.polygon(_diamond_pts(m, m, m - 22), fill=col)
    gs = S(44)
    g = g.resize((gs, gs), Image.LANCZOS)
    body.alpha_composite(g, (c - gs // 2, c - gs // 2))


def _lock_badge(body, x, y, col):
    s = 28
    g = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(g)
    gd.ellipse([1, 1, s - 1, s - 1], fill="#0b0e16", outline=col, width=2)
    gd.rounded_rectangle([9, 13, 19, 22], radius=2, outline=col, width=2)
    gd.arc([10, 7, 18, 17], start=180, end=360, fill=col, width=2)
    gs = S(28)
    g = g.resize((gs, gs), Image.LANCZOS)
    body.alpha_composite(g, (int(x - gs / 2), int(y - gs / 2)))


def _crown_badge(body, x, y):
    s = 30
    g = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(g)
    gd.ellipse([1, 1, s - 1, s - 1], fill="#140a26", outline=PRO_GOLD, width=2)
    gd.polygon([(7, 21), (7, 11), (12, 16), (15, 8), (18, 16), (23, 11), (23, 21)],
               fill=PRO_GOLD)
    gs = S(30)
    g = g.resize((gs, gs), Image.LANCZOS)
    body.alpha_composite(g, (int(x - gs / 2), int(y - gs / 2)))


_GLOW_CACHE = {}

def _glow_frames(color):
    """Six pre-rendered soft halo frames (pulsing radius/alpha) for a colour."""
    if color in _GLOW_CACHE:
        return _GLOW_CACHE[color]
    frames = []
    rgb = tuple(int(_mix("#000000", color, 1.0)[i:i + 2], 16) for i in (1, 3, 5))
    # Render at a fixed canvas size and only vary radius/alpha, so swapping
    # frames is a clean centred breath with no size-snap.
    maxrad = S(74)
    size = maxrad * 2
    ins = S(6)
    for k in range(GLOW_FRAMES):
        t = k / (GLOW_FRAMES - 1)
        rad = S(54) + int(S(16) * t)
        g = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        gd = ImageDraw.Draw(g)
        alpha = int(70 + 95 * t)
        c = size // 2
        gd.ellipse([c - rad, c - rad, c + rad, c + rad],
                   outline=rgb + (alpha,), width=S(6))
        g = g.filter(ImageFilter.GaussianBlur(int(7 * SCALE)))
        frames.append(ImageTk.PhotoImage(g))
    _GLOW_CACHE[color] = frames
    return frames


_SPARK_PHOTO = None

def _spark_photo():
    global _SPARK_PHOTO
    if _SPARK_PHOTO is None and PIL_AVAILABLE:
        s = S(22)
        ins = S(5)
        g = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        gd = ImageDraw.Draw(g)
        gd.ellipse([ins, ins, s - ins, s - ins], fill=(255, 221, 130, 230))
        g = g.filter(ImageFilter.GaussianBlur(int(3 * SCALE)))
        _SPARK_PHOTO = ImageTk.PhotoImage(g)
    return _SPARK_PHOTO


def _edges_photo(state_of):
    """Anti-aliased PhotoImage of the edge network. Returns (photo, ox, oy)
    where (ox, oy) is where to place it on the canvas. Free (usable) branches
    glow in their rank colour; branches leading into a locked Pro node glow
    purple as a lead-in to the paywall."""
    if not PIL_AVAILABLE:
        return None
    xs = [n["pos"][0] for n in NODES]
    ys = [n["pos"][1] for n in NODES]
    pad = S(90)
    ox, oy = min(xs) - pad, min(ys) - pad
    W = int(max(xs) + pad - ox)
    H = int(max(ys) + pad - oy)
    img = Image.new("RGBA", (W * ES, H * ES), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    for node in NODES:
        for pid in node["requires"]:
            p = NODE_BY_ID[pid]
            ax, ay = p["pos"]; bx, by = node["pos"]
            ns = state_of(node["id"])
            if ns == "unlocked" and state_of(pid) == "unlocked":
                col, wd = RANK_RING[node["rank"]], 3      # free + usable
            elif ns == "locked_pro":
                col, wd = "#46307a", 2                    # lead-in to a Pro node
            else:
                col, wd = "#161d2e", 2
            a = ((ax - ox) * ES, (ay - oy) * ES)
            b = ((bx - ox) * ES, (by - oy) * ES)
            d.line([a, b], fill=col, width=S(wd) * ES)
    img = img.resize((W, H), Image.LANCZOS)
    return ImageTk.PhotoImage(img), ox, oy


_BG_PHOTO = None

def _bg_photo():
    """Deep-space nebula with the golden staff faded in as the trunk."""
    global _BG_PHOTO
    if _BG_PHOTO is not None:
        return _BG_PHOTO
    if not PIL_AVAILABLE:
        return None
    x0, y0, x1, y1 = REGION
    W, H = x1 - x0, y1 - y0

    # vertical nebula gradient
    base = Image.new("RGB", (1, H))
    bd = ImageDraw.Draw(base)
    for yy in range(H):
        bd.point((0, yy), fill=_mix(BG_TOP, BG_BOT, yy / H))
    bg = base.resize((W, H)).convert("RGBA")

    # starfield (soft, on its own layer, gently blurred)
    stars = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stars)
    random.seed(7)
    for _ in range(280):
        sx, sy = random.randint(0, W), random.randint(0, H)
        s = random.choice([1, 1, 1, 2, 2, 3])
        col = random.choice(["#2a3b66", "#39508c", "#4a63a8", "#6f86c8", "#243358"])
        a = random.randint(60, 190)
        rgb = tuple(int(col[i:i + 2], 16) for i in (1, 3, 5)) + (a,)
        sd.ellipse([sx, sy, sx + s, sy + s], fill=rgb)
    stars = stars.filter(ImageFilter.GaussianBlur(0.4))
    bg.alpha_composite(stars)

    # the staff trunk
    try:
        staff = Image.open(BG_IMAGE).convert("RGBA")
        sw = int(STAFF_H * staff.width / staff.height)
        staff = staff.resize((sw, STAFF_H), Image.LANCZOS)
        # Feather ALL four edges so the photo's rectangle melts into the nebula
        # (no hard box), plus an extra fade on the right toward the node field.
        mx, my = int(sw * 0.11), int(STAFF_H * 0.07)
        mask = Image.new("L", (sw, STAFF_H), 0)
        ImageDraw.Draw(mask).rectangle([mx, my, sw - mx, STAFF_H - my], fill=225)
        mask = mask.filter(ImageFilter.GaussianBlur(max(mx, my)))
        grad = Image.new("L", (sw, STAFF_H), 0)
        gd = ImageDraw.Draw(grad)
        rs = int(sw * 0.62)
        for xx in range(sw):
            gv = 255 if xx < rs else int(255 * max(0.0, 1 - (xx - rs) / (sw - rs)))
            gd.line([(xx, 0), (xx, STAFF_H)], fill=gv)
        mask = ImageChops.multiply(mask, grad)
        a = staff.split()[3]
        a = Image.composite(a, Image.new("L", a.size, 0), mask)
        staff.putalpha(a)
        px = STAFF_XY[0] - x0
        py = STAFF_XY[1] - y0
        # blue aura behind the star-crystal
        aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ad = ImageDraw.Draw(aura)
        gx, gy = px + int(sw * 0.505), py + int(STAFF_H * 0.37)
        gr = S(150)
        ad.ellipse([gx - gr, gy - gr, gx + gr, gy + gr], fill=(45, 130, 230, 80))
        aura = aura.filter(ImageFilter.GaussianBlur(S(40)))
        bg.alpha_composite(aura)
        bg.alpha_composite(staff, (px, py))
    except Exception:
        pass

    _BG_PHOTO = ImageTk.PhotoImage(bg)
    return _BG_PHOTO


# ══════════════════════════════════════════════════════════════════════════════
#  The tree canvas
# ══════════════════════════════════════════════════════════════════════════════
class TalentTree(tk.Canvas):
    def __init__(self, master, app):
        super().__init__(master, bd=0, highlightthickness=0, bg=BG_TOP,
                         scrollregion=REGION)
        self.app = app
        self._hitboxes = {}
        self._refs = []          # keep PhotoImage refs alive
        self._focus = None
        self._press_xy = None
        self._moved = False
        self._press_hit = None
        self._pulse_t = 0.0
        self._glow = []
        self._sparks = []
        self._edge_photo = None

        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_hover)

        self._last_size = None
        self.bind("<Configure>", self._on_configure)

        self._draw_bg()
        self.redraw()
        self.after(40, self._pulse)
        self.after(80, self.center_view)

    # ── Keep the tree centred in the viewport (kills dead-space bands) ─────
    def center_view(self):
        self.update_idletasks()
        cw, ch = self.winfo_width(), self.winfo_height()
        if cw <= 1 or ch <= 1:
            self.after(80, self.center_view)
            return
        x0, y0, x1, y1 = REGION
        W, H = x1 - x0, y1 - y0
        cx, cy = CONTENT_CENTER
        self.xview_moveto(min(1, max(0, (cx - cw / 2 - x0) / W)))
        self.yview_moveto(min(1, max(0, (cy - ch / 2 - y0) / H)))

    def _on_configure(self, e):
        # Recenter only when the window actually resizes (panning doesn't fire this).
        if self._last_size != (e.width, e.height):
            self._last_size = (e.width, e.height)
            self.center_view()

    # ── State machine ─────────────────────────────────────────────────────
    # Free model: every node is usable ("unlocked") unless it is a paid (Pro)
    # ability and Pro hasn't been purchased — then it's "locked_pro".
    def state_of(self, nid):
        node = NODE_BY_ID[nid]
        if node["pro"] and not self.app.pro:
            return "locked_pro"
        return "unlocked"

    # ── Background (drawn once) ───────────────────────────────────────────
    def _draw_bg(self):
        photo = _bg_photo()
        x0, y0, _, _ = REGION
        if photo is not None:
            self.create_image(x0, y0, image=photo, anchor="nw", tags="bg")
            self._bg_ref = photo
        else:
            self.configure(bg=BG_TOP)

    # ── Full redraw of edges + nodes ──────────────────────────────────────
    def redraw(self):
        self.delete("dyn")
        self.delete("edges")
        self._refs.clear()
        self._hitboxes.clear()

        res = _edges_photo(self.state_of)
        if res is not None:
            self._edge_photo, eox, eoy = res
            self.create_image(eox, eoy, image=self._edge_photo, anchor="nw",
                              tags="edges")
        self.tag_raise("edges", "bg")

        for node in NODES:
            self._draw_node(node)
        self._build_anim()
        self.app.update_footer()

    def _draw_node(self, node):
        nid = node["id"]
        cx, cy = node["pos"]
        state = self.state_of(nid)
        R = RADII[node["kind"]]
        self._hitboxes[nid] = (cx, cy, R + S(4))

        photo = _node_photo(node, state)
        if photo is not None:
            self._refs.append(photo)
            self.create_image(cx, cy, image=photo, tags=("dyn", f"id:{nid}"))
        else:  # extreme fallback (no PIL)
            col = GOLD_BRIGHT if state == "unlocked" else LOCK_RING
            self.create_oval(cx - R, cy - R, cx + R, cy + R, outline=col, width=2,
                             tags=("dyn", f"id:{nid}"))

        # Label + rank caption
        _, _, _, label_col = _palette(node["rank"], state)
        ly = cy + R + S(14)
        font = (_font("Georgia", 12, "bold") if node["kind"] != "skill"
                else _font("Georgia", 10, "bold"))
        self.create_text(cx, ly, text=node["label"], fill=label_col, font=font,
                         tags="dyn")
        if node["kind"] == "hub":
            self.create_text(cx, cy, text=node["label"][0], fill=label_col,
                             font=_font("Georgia", 20, "bold"), tags="dyn")
        if node["pro"]:
            self.create_text(cx, ly + S(14), text="◆ PRO", fill=PRO_GOLD,
                             font=_font("Georgia", 7, "bold"), tags="dyn")

    # ── Persistent glow + spark items (built on redraw, animated cheaply) ──
    def _build_anim(self):
        self._glow = []
        self._sparks = []
        # Locked Pro nodes pulse purple — the conversion hook draws the eye.
        for node in NODES:
            if self.state_of(node["id"]) == "locked_pro":
                frames = _glow_frames(PRO_PURPLE)
                if frames:
                    cx, cy = node["pos"]
                    item = self.create_image(cx, cy, image=frames[0], tags="glow")
                    self._glow.append((item, frames))
        # Sparks travel along every free (usable) branch.
        sp = _spark_photo()
        if sp is not None:
            for node in NODES:
                if self.state_of(node["id"]) != "unlocked":
                    continue
                for pid in node["requires"]:
                    if self.state_of(pid) != "unlocked":
                        continue
                    ax, ay = NODE_BY_ID[pid]["pos"]
                    bx, by = node["pos"]
                    item = self.create_image(ax, ay, image=sp, tags="spark")
                    self._sparks.append((item, ax, ay, bx, by))
        # layering: bg < edges < glow < spark < nodes (guard: tags may be empty)
        if self._sparks:
            self.tag_lower("spark", "dyn")
        if self._glow:
            self.tag_lower("glow", "spark" if self._sparks else "dyn")

    def _pulse(self):
        # Cheap per-frame update: swap glow images + move sparks. No canvas item
        # churn, so it stays smooth (~25 fps).
        if not self.winfo_exists():
            return
        self._pulse_t += 0.13
        frame = int((math.sin(self._pulse_t) + 1) / 2 * (GLOW_FRAMES - 1))
        for item, frames in self._glow:
            self.itemconfigure(item, image=frames[frame])
        u = (self._pulse_t * 0.14) % 1.0
        for item, ax, ay, bx, by in self._sparks:
            self.coords(item, ax + (bx - ax) * u, ay + (by - ay) * u)
        self.after(40, self._pulse)

    # ── Hit-testing + interaction ─────────────────────────────────────────
    def _hit(self, event):
        cx, cy = self.canvasx(event.x), self.canvasy(event.y)
        for nid, (x, y, r) in self._hitboxes.items():
            if (cx - x) ** 2 + (cy - y) ** 2 <= r * r:
                return nid
        return None

    def _on_press(self, event):
        self.scan_mark(event.x, event.y)
        self._press_xy = (event.x, event.y)
        self._moved = False
        self._press_hit = self._hit(event)

    def _on_drag(self, event):
        if self._press_xy is None:
            return
        dx = event.x - self._press_xy[0]
        dy = event.y - self._press_xy[1]
        if not self._moved and (dx * dx + dy * dy) > 16:
            self._moved = True
        if self._moved:
            self.scan_dragto(event.x, event.y, gain=1)

    def _on_release(self, event):
        if not self._moved and self._press_hit:
            self.app.activate(self._press_hit)
        self._press_xy = None
        self._press_hit = None

    def _on_hover(self, event):
        nid = self._hit(event)
        if nid != self._focus:
            self._focus = nid
            self.config(cursor="hand2" if nid else "fleur")
            self.app.set_focus(nid)


# ══════════════════════════════════════════════════════════════════════════════
#  App shell
# ══════════════════════════════════════════════════════════════════════════════
class TalentTreeApp:
    def __init__(self, root):
        self.root = root
        root.title("Concept Staff — Talent Tree")
        root.geometry("1380x900")
        root.configure(bg=BG_TOP)
        root.minsize(1000, 680)

        # Window modes: start maximised; F11 = fullscreen; Esc / F11 leaves it.
        self._fs = False
        root.bind("<F11>", self._toggle_fullscreen)
        root.bind("<Escape>", lambda e: self._set_fullscreen(False))
        try:
            root.state("zoomed")           # maximised with title bar (Windows)
        except Exception:
            pass

        # Pro entitlement comes from the licensing module (Stripe-backed).
        # Trust the cached license at startup, then re-verify online in the
        # background. The worker thread can't touch Tk, so it drops its result
        # into a queue that the main thread polls (see _poll_pro).
        self.pro = licensing.is_pro_cached()
        self._pro_q = queue.Queue()
        licensing.refresh(self._pro_q.put)

        # Real abilities live here.
        self.host = AbilityHost(root)

        # Header
        header = tk.Frame(root, bg=NAVY_0)
        header.pack(fill=tk.X)
        tk.Label(header, text="✦  THE STAFF  ·  TALENT TREE  ✦", bg=NAVY_0,
                 fg=GOLD_BRIGHT, font=_font("Georgia", 17, "bold")).pack(pady=(8, 0))
        tk.Label(header,
                 text="Drag to roam  ·  hover for detail  ·  click to channel  ·  ◆ Pro nodes need membership  ·  F11 fullscreen",
                 bg=NAVY_0, fg="#7f8aa3", font=_font("Georgia", 9)).pack(pady=(0, 8))

        # Tree
        self.tree = TalentTree(root, self)
        self.tree.pack(fill=tk.BOTH, expand=True)

        # Footer
        footer = tk.Frame(root, bg=NAVY_0)
        footer.pack(fill=tk.X)

        info = tk.Frame(footer, bg=NAVY_0)
        info.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=16, pady=8)
        self.f_title = tk.Label(info, text="", bg=NAVY_0, fg=GOLD_BRIGHT,
                                font=_font("Georgia", 13, "bold"), anchor="w")
        self.f_title.pack(fill=tk.X)
        self.f_meta = tk.Label(info, text="", bg=NAVY_0, fg="#8b97b3",
                               font=_font("Georgia", 9, "bold"), anchor="w")
        self.f_meta.pack(fill=tk.X)
        self.f_desc = tk.Label(info, text="", bg=NAVY_0, fg="#aebbd6",
                               font=_font("Georgia", 10), anchor="w", justify="left")
        self.f_desc.pack(fill=tk.X)
        self.f_state = tk.Label(info, text="", bg=NAVY_0, fg=CYAN,
                                font=_font("Georgia", 9, "bold"), anchor="w")
        self.f_state.pack(fill=tk.X)

        ctrl = tk.Frame(footer, bg=NAVY_0)
        ctrl.pack(side=tk.RIGHT, padx=16, pady=8)
        self._legend(ctrl)
        self.pro_btn = tk.Button(ctrl, text="✦ Unlock Pro", command=self._buy_window,
                                 relief=tk.FLAT, bg="#635bff", fg="white",
                                 font=_font("Georgia", 9, "bold"),
                                 activebackground="#7a73ff", padx=10, pady=4, cursor="hand2")
        self.pro_btn.pack(side=tk.LEFT, padx=4)

        self._refresh_pro_btn()
        self.set_focus("root")
        self.root.after(400, self._poll_pro)

    # ── Window modes ──────────────────────────────────────────────────────
    def _toggle_fullscreen(self, e=None):
        self._set_fullscreen(not self._fs)

    def _set_fullscreen(self, val):
        self._fs = val
        try:
            self.root.attributes("-fullscreen", val)
            if not val:
                self.root.state("zoomed")   # fall back to maximised, not tiny
        except Exception:
            pass

    # ── Legend ────────────────────────────────────────────────────────────
    def _legend(self, parent):
        leg = tk.Frame(parent, bg=NAVY_0)
        leg.pack(side=tk.LEFT, padx=(0, 12))
        items = [(RANK_RING["common"], "Common"), (RANK_RING["rare"], "Rare"),
                 (RANK_RING["epic"], "Epic"), (RANK_RING["legend"], "Legendary"),
                 (PRO_PURPLE, "Pro"), (LOCK_RING, "Locked")]
        for col, txt in items:
            cell = tk.Frame(leg, bg=NAVY_0)
            cell.pack(side=tk.LEFT, padx=4)
            dot = tk.Canvas(cell, width=12, height=12, bg=NAVY_0, highlightthickness=0)
            dot.create_oval(2, 2, 11, 11, fill=col, outline="")
            dot.pack(side=tk.LEFT)
            tk.Label(cell, text=txt, bg=NAVY_0, fg="#8b97b3",
                     font=_font("Georgia", 8)).pack(side=tk.LEFT, padx=(3, 0))

    # ── Focus / footer ────────────────────────────────────────────────────
    def set_focus(self, nid):
        if not nid:
            nid = "root"
        node = NODE_BY_ID[nid]
        st = self.tree.state_of(nid)
        self.f_title.config(text=node["label"] + ("   ◆ PRO" if node["pro"] else ""))
        self.f_meta.config(
            text=f"{RANK_NAME[node['rank']]}   ·   Tier {['0','I','II','III'][node['tier']]}",
            fg=RANK_RING[node["rank"]])
        self.f_desc.config(text=node["desc"])
        if st == "locked_pro":
            txt, col = ("Pro ability — Unlock Pro to channel it.", PRO_GOLD)
        elif node["act"] is None:
            txt, col = ("Click to read its lore.", "#8b97b3")
        else:
            txt, col = ("Free — click to channel this ability.", "#7fe0a0")
        self.f_state.config(text=txt, fg=col)

    def update_footer(self):
        if not hasattr(self, "f_state") or not hasattr(self, "tree"):
            return
        if self.tree._focus:
            self.set_focus(self.tree._focus)

    # ── Activation ────────────────────────────────────────────────────────
    def activate(self, nid):
        st = self.tree.state_of(nid)
        node = NODE_BY_ID[nid]
        if st == "locked_pro":
            self._buy_window(node)
        else:
            self._channel(node)

    def _channel(self, node):
        """Run the REAL ability behind this node."""
        act = node.get("act")
        try:
            if act == "__grand__":
                subprocess.Popen([sys.executable, "StaffPanel.py"], cwd=HERE)
            elif act:
                getattr(self.host, act)()
            else:
                self._lore_popup(node)   # structural node → flavour
        except Exception as e:
            self._error_popup(node, e)

    def _lore_popup(self, node):
        win = tk.Toplevel(self.root)
        win.title(node["label"])
        win.geometry("360x180")
        win.configure(bg=NAVY_1)
        win.resizable(False, False)
        tk.Label(win, text=node["label"], bg=NAVY_1, fg=GOLD_BRIGHT,
                 font=_font("Georgia", 14, "bold")).pack(pady=(20, 6))
        tk.Label(win, text=node["desc"], bg=NAVY_1, fg="#aebbd6",
                 font=_font("Georgia", 10), wraplength=320).pack(pady=4)
        tk.Label(win, text="A mastery node — it opens the arts beyond it.",
                 bg=NAVY_1, fg="#5a6070", font=_font("Georgia", 8)).pack(pady=(8, 0))

    def _error_popup(self, node, err):
        win = tk.Toplevel(self.root)
        win.title(node["label"])
        win.geometry("380x170")
        win.configure(bg="#1a0d0d")
        tk.Label(win, text=f"{node['label']} faltered", bg="#1a0d0d", fg="#ff8888",
                 font=_font("Georgia", 13, "bold")).pack(pady=(18, 6))
        tk.Label(win, text=str(err), bg="#1a0d0d", fg="#d6aebb",
                 font=_font("Georgia", 9), wraplength=340).pack(pady=4)

    # ── Buy Pro (Stripe) ──────────────────────────────────────────────────
    def _buy_window(self, node=None):
        cfg = licensing.load_config()
        win = tk.Toplevel(self.root)
        win.title("Unlock Concept Staff Pro")
        win.geometry("460x470")
        win.configure(bg="#140a26")
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()

        tk.Label(win, text="⟡  " + cfg.get("product_name", "Concept Staff Pro") + "  ⟡",
                 bg="#140a26", fg=PRO_GOLD,
                 font=_font("Georgia", 16, "bold")).pack(pady=(18, 2))
        tk.Label(win, text=cfg.get("price_display", ""), bg="#140a26", fg="#d8c8ff",
                 font=_font("Georgia", 11)).pack()

        if node is not None and node.get("pro"):
            tk.Label(win, text=f"“{node['label']}” is a Pro ability.",
                     bg="#140a26", fg="#9a8fc0",
                     font=_font("Georgia", 10)).pack(pady=(6, 0))

        perks = ", ".join(NODE_BY_ID[p]["label"] for p in PRO_IDS)
        tk.Label(win, text="Pro unlocks:  " + perks, bg="#140a26", fg="#b9a9e0",
                 font=_font("Georgia", 9), wraplength=400,
                 justify="center").pack(pady=(8, 12))

        # Step 1 — pay
        def buy():
            if not licensing.open_checkout():
                messagebox.showinfo(
                    "Not configured",
                    "No Stripe Payment Link is set yet.\n\nAdd payment_link_url to "
                    "pay_config.json (see stripe_backend/README.md).",
                    parent=win)
        tk.Button(win, text="①   Buy Pro   →  opens Stripe", command=buy,
                  relief=tk.FLAT, bg="#635bff", fg="white",
                  font=_font("Georgia", 11, "bold"), activebackground="#7a73ff",
                  padx=14, pady=7, cursor="hand2").pack(pady=4)
        tk.Label(win, text="Pay in your browser, then copy the license key you’re given.",
                 bg="#140a26", fg="#7c719c", font=_font("Georgia", 8)).pack()

        # Step 2 — activate key
        tk.Label(win, text="②   Paste your license key", bg="#140a26", fg="#d8c8ff",
                 font=_font("Georgia", 10, "bold")).pack(pady=(14, 2))
        entry = tk.Entry(win, width=34, font=_font("Consolas", 11), justify="center")
        entry.pack(pady=2)
        status = tk.Label(win, text="", bg="#140a26", fg=CYAN,
                          font=_font("Georgia", 9), wraplength=400)
        status.pack(pady=(4, 0))

        def do_activate():
            ok, msg = licensing.activate(entry.get())
            status.config(text=msg, fg="#7fe0a0" if ok else "#ff9a9a")
            if ok:
                self._apply_pro(True)
                win.after(900, win.destroy)
        tk.Button(win, text="Activate", command=do_activate, relief=tk.FLAT,
                  bg="#1d6e3a", fg="white", font=_font("Georgia", 10, "bold"),
                  activebackground="#2a8a4d", padx=12, pady=5,
                  cursor="hand2").pack(pady=8)
        entry.bind("<Return>", lambda e: do_activate())

        # Developer tools — REMOVE this block before shipping to buyers.
        tk.Label(win, text="— developer —", bg="#140a26", fg="#41384f",
                 font=_font("Georgia", 7)).pack(pady=(6, 0))
        dev = tk.Frame(win, bg="#140a26")
        dev.pack()
        tk.Button(dev, text="Preview Pro (dev)",
                  command=lambda: (self._dev_preview(True), win.destroy()),
                  relief=tk.FLAT, bg="#2a2438", fg="#8b7fb0",
                  font=_font("Georgia", 8), padx=8, pady=2,
                  cursor="hand2").pack(side=tk.LEFT, padx=3)
        tk.Button(dev, text="Clear license (dev)",
                  command=lambda: (self._dev_preview(False), win.destroy()),
                  relief=tk.FLAT, bg="#3a1414", fg="#b08080",
                  font=_font("Georgia", 8), padx=8, pady=2,
                  cursor="hand2").pack(side=tk.LEFT, padx=3)

    # ── Pro state ─────────────────────────────────────────────────────────
    def _poll_pro(self):
        """Main-thread drain of the background license re-verify result."""
        if not self.root.winfo_exists():
            return
        try:
            while True:
                self._apply_pro(self._pro_q.get_nowait())
        except queue.Empty:
            pass
        self.root.after(1500, self._poll_pro)

    def _apply_pro(self, val):
        """Set the live Pro entitlement and refresh the UI if it changed."""
        if val != self.pro:
            self.pro = val
            self.tree.redraw()
        self._refresh_pro_btn()

    def _refresh_pro_btn(self):
        if not hasattr(self, "pro_btn"):
            return
        self.pro_btn.config(
            text="Pro: ACTIVE ✓" if self.pro else "✦ Unlock Pro",
            bg="#1d6e3a" if self.pro else "#635bff",
            activebackground="#2a8a4d" if self.pro else "#7a73ff")

    def _dev_preview(self, val):
        """Developer-only Pro toggle (writes/clears a local demo flag)."""
        licensing.set_demo(val)
        if not val:
            licensing.clear_license()
        self._apply_pro(licensing.is_pro_cached())


def main():
    root = tk.Tk()
    try:
        # Keep text at the full OS-readable size (independent of UI_ZOOM, so the
        # graphics can be zoomed down without shrinking the words).
        root.tk.call("tk", "scaling", 1.333 * FONT_SCALE)
    except Exception:
        pass
    TalentTreeApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
