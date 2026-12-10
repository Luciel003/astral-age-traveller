#!/usr/bin/env python3
"""
generate.py  -  Astral Age Sprint entry generator.

Procedurally renders an original 80s "New Age space magic fantasy" vertical
pilot (1080x1920, H.264 + AAC) end to end: every pixel and every sound is
synthesised here from code (NumPy + Pillow + ffmpeg). No stock footage, no
sample packs, no borrowed art, music or characters.

Recurring original character: THE ASTRAL TRAVELLER - a hooded figure whose
face is a window onto the stars, carrying a crystal-tipped staff. It arrives
in the opening shot and is remembered in the last.

Usage:
    python3 generate.py            # render video.mp4 + audio
    python3 generate.py --stills   # dump the 8 judge-sample stills as PNGs (preview)
"""
import os, sys, math, subprocess, struct, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

W, H = 1080, 1920
FPS = 24
NSCENES = 8
SCENE_LEN = 8.0                      # seconds per scene
DURATION = NSCENES * SCENE_LEN       # 64 s
XFADE = 0.9                          # crossfade seconds
SR = 44100                           # audio sample rate
ROOT = os.path.dirname(os.path.abspath(__file__))

# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0 + 1e-9), 0.0, 1.0)
    return t * t * (3 - 2 * t)

def value_noise(w, h, cells, seed, octaves=4, persistence=0.55):
    """Fractal value noise in [0,1] via upscaled random grids (bilinear)."""
    rng = np.random.RandomState(seed)
    acc = np.zeros((h, w), np.float32)
    amp = 1.0
    tot = 0.0
    c = cells
    for o in range(octaves):
        g = rng.rand(max(2, int(c)), max(2, int(c))).astype(np.float32)
        img = Image.fromarray((g * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
        acc += amp * (np.asarray(img, np.float32) / 255.0)
        tot += amp
        amp *= persistence
        c *= 2.0
    acc /= tot
    acc -= acc.min()
    acc /= (acc.max() + 1e-9)
    return acc

def lerp(a, b, t):
    return a + (b - a) * t

def vgrad(top, bottom, h=H, w=W):
    """Vertical linear gradient between two RGB colours (0..1)."""
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    out = np.empty((h, w, 3), np.float32)
    for i in range(3):
        out[:, :, i] = lerp(top[i], bottom[i], t)[:, 0][:, None]
    return out

def to_img(arr):
    return Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8), "RGB")

def from_rgba(img):
    a = np.asarray(img, np.float32) / 255.0
    return a[:, :, :3], a[:, :, 3]

def add_glow(base, layer_img, glow_radius=18, glow_gain=1.1):
    """Composite an RGBA PIL layer onto float base, plus an additive bloom."""
    rgb, alpha = from_rgba(layer_img)
    a3 = alpha[:, :, None]
    base = base * (1 - a3) + rgb * a3
    blurred = layer_img.filter(ImageFilter.GaussianBlur(glow_radius))
    brgb, balpha = from_rgba(blurred)
    base = base + brgb * balpha[:, :, None] * glow_gain
    return base

def new_layer():
    return Image.new("RGBA", (W, H), (0, 0, 0, 0))

# ----------------------------------------------------------------------------
# static backgrounds (precomputed once per scene for speed + smooth motion)
# ----------------------------------------------------------------------------
# A nebula canvas is rendered larger than the frame so the camera can pan/zoom
# across it -> genuine continuous motion within every shot.
PANW, PANH = int(W * 1.25), int(H * 1.25)

_NEB_CACHE = {}
def nebula_canvas(seed, col_a, col_b, col_c, density=1.0):
    key = (seed, col_a, col_b, col_c, round(density, 3))
    if key in _NEB_CACHE:
        return _NEB_CACHE[key]
    base = value_noise(PANW, PANH, 3, seed, octaves=5, persistence=0.58)
    clouds = value_noise(PANW, PANH, 6, seed + 7, octaves=5, persistence=0.5)
    mask = np.clip((base * 0.7 + clouds * 0.6) * density, 0, 1)
    mask = mask ** 1.4
    # colour ramp col_a (dark) -> col_b (mid) -> col_c (hot)
    out = np.empty((PANH, PANW, 3), np.float32)
    m = mask[:, :, None]
    lo = np.array(col_a, np.float32)
    mid = np.array(col_b, np.float32)
    hi = np.array(col_c, np.float32)
    t1 = np.clip(mask / 0.5, 0, 1)[:, :, None]
    t2 = np.clip((mask - 0.5) / 0.5, 0, 1)[:, :, None]
    out = lo * (1 - t1) + mid * t1
    out = out * (1 - t2) + hi * t2
    # subtle vertical darkening toward the floor
    vt = np.linspace(0.78, 1.08, PANH, dtype=np.float32)[:, None, None]
    out = out * vt
    _NEB_CACHE[key] = out
    return out

_STAR_CACHE = {}
def star_field(seed, n=520):
    key = (seed, n)
    if key in _STAR_CACHE:
        return _STAR_CACHE[key]
    rng = np.random.RandomState(seed)
    xs = rng.rand(n) * PANW
    ys = rng.rand(n) * PANH
    br = rng.rand(n) ** 2.2
    ph = rng.rand(n) * math.tau
    size = rng.rand(n)
    _STAR_CACHE[key] = (xs, ys, br, ph, size)
    return _STAR_CACHE[key]

def pan_window(canvas, cx, cy, zoom):
    """Crop a W*zoom x H*zoom window centred at (cx,cy) of the pan canvas,
    resized to the frame. cx,cy in [0,1]. Returns float [H,W,3]."""
    vw, vh = W / zoom, H / zoom
    x0 = cx * (PANW - vw)
    y0 = cy * (PANH - vh)
    x0 = float(np.clip(x0, 0, PANW - vw))
    y0 = float(np.clip(y0, 0, PANH - vh))
    img = Image.fromarray((np.clip(canvas, 0, 1) * 255).astype(np.uint8))
    crop = img.resize((W, H), Image.BILINEAR,
                      box=(x0, y0, x0 + vw, y0 + vh))
    return np.asarray(crop, np.float32) / 255.0

def draw_stars(dr, seed, lt, cx, cy, zoom, twinkle=1.0):
    xs, ys, br, ph, size = star_field(seed)
    vw, vh = W / zoom, H / zoom
    x0 = float(np.clip(cx * (PANW - vw), 0, PANW - vw))
    y0 = float(np.clip(cy * (PANH - vh), 0, PANH - vh))
    for i in range(len(xs)):
        sx = (xs[i] - x0) / vw * W
        sy = (ys[i] - y0) / vh * H
        if -5 <= sx <= W + 5 and -5 <= sy <= H + 5:
            tw = 0.55 + 0.45 * math.sin(lt * 2.0 + ph[i])
            b = int(255 * br[i] * tw * twinkle)
            if b <= 4:
                continue
            r = 1 + size[i] * 1.8
            dr.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(b, b, min(255, b + 30), b))

# ----------------------------------------------------------------------------
# recurring character: THE ASTRAL TRAVELLER
# ----------------------------------------------------------------------------
def draw_traveller(layer, cx, cy, scale, lt, rim=(90, 240, 255),
                   crystal=(120, 240, 255), staff_side=1, face_stars_seed=42,
                   glow_pulse=0.0):
    """Draw the hooded traveller on an RGBA layer, centred on head at (cx,cy)."""
    dr = ImageDraw.Draw(layer)
    s = scale
    # ---- cloak (bell silhouette), drawn rim-first for an edge glow ----
    # shoulders at cy, flares to the bottom
    top = cy + 0.05 * s
    wsh = 0.52 * s          # shoulder half width
    wbot = 1.25 * s         # bottom half width
    bot = cy + 2.6 * s
    sway = math.sin(lt * 0.8) * 0.03 * s
    cloak = [
        (cx - wsh, top),
        (cx - wsh * 1.15, cy + 0.6 * s),
        (cx - wbot + sway, bot),
        (cx - 0.35 * s, bot),
        (cx, bot - 0.25 * s),
        (cx + 0.35 * s, bot),
        (cx + wbot + sway, bot),
        (cx + wsh * 1.15, cy + 0.6 * s),
        (cx + wsh, top),
    ]
    # rim: slightly larger lighter polygon behind
    rimpoly = [(cx + (x - cx) * 1.04, cy + (y - cy) * 1.03) for (x, y) in cloak]
    dr.polygon(rimpoly, fill=(rim[0], rim[1], rim[2], 150))
    dr.polygon(cloak, fill=(14, 10, 30, 255))
    # inner shading highlight down the centre fold
    dr.line([(cx, cy + 0.4 * s), (cx, bot - 0.3 * s)], fill=(60, 50, 110, 150),
            width=max(2, int(0.04 * s)))

    # ---- hood ----
    hr = 0.52 * s
    hx0, hy0 = cx - hr, cy - hr * 1.15
    hx1, hy1 = cx + hr, cy + hr * 0.95
    dr.pieslice([hx0 - 2, hy0 - 2, hx1 + 2, hy1 + 2], 180, 360,
                fill=(rim[0], rim[1], rim[2], 140))   # rim glow top
    dr.chord([hx0, hy0, hx1, hy1], 150, 390, fill=(18, 12, 34, 255))
    # hood point
    dr.polygon([(cx, cy - hr * 1.45), (cx - hr * 0.5, cy - hr * 0.6),
                (cx + hr * 0.5, cy - hr * 0.6)], fill=(18, 12, 34, 255))

    # ---- face void: a window of stars ----
    fr_x, fr_y = 0.33 * s, 0.42 * s
    fcx, fcy = cx, cy - 0.02 * s
    fbox = [fcx - fr_x, fcy - fr_y, fcx + fr_x, fcy + fr_y]
    dr.ellipse(fbox, fill=(4, 2, 14, 255))
    rng = np.random.RandomState(face_stars_seed)
    for _ in range(26):
        ang = rng.rand() * math.tau
        rad = rng.rand() ** 0.5
        px = fcx + math.cos(ang) * rad * fr_x * 0.92
        py = fcy + math.sin(ang) * rad * fr_y * 0.92
        tw = 0.5 + 0.5 * math.sin(lt * 3 + rad * 10 + ang)
        b = int(200 * tw)
        dr.ellipse([px - 1.3, py - 1.3, px + 1.3, py + 1.3],
                   fill=(b, b, 255, b))
    # two soft glowing eyes
    ey = fcy - 0.02 * s
    for dx in (-0.12 * s, 0.12 * s):
        eb = int(200 + 55 * math.sin(lt * 2 + glow_pulse))
        dr.ellipse([fcx + dx - 0.05 * s, ey - 0.03 * s,
                    fcx + dx + 0.05 * s, ey + 0.05 * s],
                   fill=(crystal[0], crystal[1], crystal[2], eb))

    # ---- staff + crystal ----
    sx = cx + staff_side * 0.95 * s
    s_top = cy - 1.25 * s
    s_bot = bot + 0.05 * s
    for off, col in ((2.5, (40, 40, 60, 220)), (0, (190, 200, 230, 255)),
                     (-2.0, (240, 250, 255, 220))):
        dr.line([(sx + off, s_top), (sx + off, s_bot)], fill=col,
                width=max(2, int(0.05 * s)))
    # crystal orb at the top (diamond + glow)
    pulse = 0.5 + 0.5 * math.sin(lt * 2.4 + glow_pulse)
    cr = (0.34 + 0.06 * pulse) * s
    diamond = [(sx, s_top - cr), (sx + cr * 0.75, s_top),
               (sx, s_top + cr), (sx - cr * 0.75, s_top)]
    dr.ellipse([sx - cr * 1.6, s_top - cr * 1.6, sx + cr * 1.6, s_top + cr * 1.6],
               fill=(crystal[0], crystal[1], crystal[2], int(70 + 60 * pulse)))
    dr.polygon(diamond, fill=(crystal[0], crystal[1], crystal[2],
                              int(200 + 55 * pulse)))
    dr.line([(sx, s_top - cr), (sx, s_top + cr)], fill=(255, 255, 255, 230), width=2)
    return layer

# ----------------------------------------------------------------------------
# set-pieces
# ----------------------------------------------------------------------------
def draw_planet(layer, cx, cy, r, body, ring=None, lt=0.0):
    dr = ImageDraw.Draw(layer)
    # glow halo
    dr.ellipse([cx - r * 1.5, cy - r * 1.5, cx + r * 1.5, cy + r * 1.5],
               fill=(body[0], body[1], body[2], 40))
    # body with simple terminator shading
    steps = 60
    for i in range(steps, 0, -1):
        f = i / steps
        rr = r * f
        shade = 0.35 + 0.65 * f
        off = r * (1 - f) * 0.5
        col = (int(body[0] * shade), int(body[1] * shade), int(body[2] * shade), 255)
        dr.ellipse([cx - rr - off, cy - rr - off, cx + rr - off, cy + rr - off], fill=col)
    # bright limb
    dr.arc([cx - r, cy - r, cx + r, cy + r], 200, 340,
           fill=(255, 255, 255, 180), width=max(2, int(r * 0.03)))
    if ring:
        for k in range(3):
            rw = r * (1.7 + k * 0.28)
            rh = rw * 0.26
            a = 120 - k * 30
            bbox = [cx - rw, cy - rh, cx + rw, cy + rh]
            dr.arc(bbox, 0, 360, fill=(ring[0], ring[1], ring[2], a),
                   width=max(2, int(r * 0.05)))

def draw_grid(layer, horizon_y, col=(255, 70, 190), lt=0.0):
    """80s synthwave perspective floor grid."""
    dr = ImageDraw.Draw(layer)
    cx = W / 2
    # vanishing lines
    for i in range(-12, 13):
        x_bottom = cx + i * (W / 10)
        dr.line([(cx + i * 22, horizon_y), (x_bottom, H)], fill=(col[0], col[1], col[2], 150), width=2)
    # horizontal lines accelerating toward viewer, scrolling
    scroll = (lt * 0.35) % 1.0
    for j in range(0, 22):
        f = (j + scroll) / 22.0
        yy = horizon_y + (H - horizon_y) * (f ** 2.4)
        a = int(180 * f)
        dr.line([(0, yy), (W, yy)], fill=(col[0], col[1], col[2], a), width=2)
    # horizon glow
    dr.line([(0, horizon_y), (W, horizon_y)], fill=(255, 230, 255, 220), width=4)

def draw_sigil(layer, cx, cy, r, lt, col=(255, 210, 110), spin=1.0):
    dr = ImageDraw.Draw(layer)
    a = lt * spin
    # outer rings
    for rr, al, wd in ((r, 200, 4), (r * 0.82, 150, 2), (r * 0.55, 150, 2)):
        dr.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                   outline=(col[0], col[1], col[2], al), width=wd)
    # rotating runes around the ring
    n = 12
    for k in range(n):
        ang = a + k * math.tau / n
        rx = cx + math.cos(ang) * r * 0.91
        ry = cy + math.sin(ang) * r * 0.91
        sz = r * 0.05
        # little glyph: rotated triangle
        pts = []
        for t in range(3):
            tt = ang * 1.5 + t * math.tau / 3
            pts.append((rx + math.cos(tt) * sz, ry + math.sin(tt) * sz))
        dr.polygon(pts, fill=(col[0], col[1], col[2], 220))
    # inner star polygon (rotating opposite)
    pts = []
    pn = 7
    for k in range(pn * 2):
        ang = -a * 1.4 + k * math.pi / pn
        rad = r * 0.42 if k % 2 == 0 else r * 0.18
        pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    dr.polygon(pts, outline=(255, 250, 220, 230), width=2)
    # radial spokes
    for k in range(n):
        ang = -a + k * math.tau / n
        dr.line([(cx, cy), (cx + math.cos(ang) * r * 0.5, cy + math.sin(ang) * r * 0.5)],
                fill=(col[0], col[1], col[2], 70), width=1)
    # core
    dr.ellipse([cx - r * 0.08, cy - r * 0.08, cx + r * 0.08, cy + r * 0.08],
               fill=(255, 255, 240, 255))

def draw_crystal(dr, cx, base_y, w, h, col, lt, phase=0.0):
    rise = smoothstep(0, 1, (math.sin(lt * 0.9 + phase) * 0.5 + 0.5))
    top = base_y - h * (0.7 + 0.3 * rise)
    pts = [(cx, top), (cx + w * 0.5, base_y - h * 0.35),
           (cx + w * 0.32, base_y), (cx - w * 0.32, base_y),
           (cx - w * 0.5, base_y - h * 0.35)]
    dr.polygon(pts, fill=(col[0], col[1], col[2], 220))
    # facet highlight
    dr.polygon([(cx, top), (cx + w * 0.5, base_y - h * 0.35), (cx, base_y - h * 0.4)],
               fill=(min(255, col[0] + 60), min(255, col[1] + 60), min(255, col[2] + 60), 230))
    dr.line([(cx, top), (cx, base_y)], fill=(255, 255, 255, 180), width=2)

def draw_ring_chrome(dr, cx, cy, rw, rh, lt, hue_shift=0.0):
    """A tilted chrome torus suggestion via stacked bright/dark arcs."""
    segs = 48
    for k in range(segs):
        a0 = k / segs * math.tau + lt * 0.5
        a1 = (k + 1) / segs * math.tau + lt * 0.5
        x0 = cx + math.cos(a0) * rw
        y0 = cy + math.sin(a0) * rh
        x1 = cx + math.cos(a1) * rw
        y1 = cy + math.sin(a1) * rh
        sh = 0.5 + 0.5 * math.sin(a0 * 2 + lt + hue_shift)
        c = (int(140 + 115 * sh), int(170 + 85 * sh), int(220 + 35 * sh))
        dr.line([(x0, y0), (x1, y1)], fill=(c[0], c[1], c[2], 255), width=max(3, int(rh * 0.14)))

# ----------------------------------------------------------------------------
# scene palettes
# ----------------------------------------------------------------------------
PAL = [
    # (nebula dark, mid, hot), seed
    ((0.02, 0.01, 0.08), (0.16, 0.05, 0.34), (0.55, 0.18, 0.62), 11),   # 0 indigo-magenta
    ((0.01, 0.03, 0.09), (0.04, 0.20, 0.33), (0.20, 0.72, 0.82), 23),   # 1 teal
    ((0.03, 0.01, 0.07), (0.12, 0.03, 0.22), (0.42, 0.12, 0.55), 31),   # 2 violet
    ((0.05, 0.02, 0.05), (0.28, 0.10, 0.14), (0.86, 0.40, 0.30), 44),   # 3 ember-pink
    ((0.01, 0.03, 0.08), (0.05, 0.18, 0.28), (0.35, 0.80, 0.70), 52),   # 4 aurora teal-green
    ((0.03, 0.01, 0.09), (0.18, 0.04, 0.30), (0.70, 0.22, 0.60), 63),   # 5 magenta
    ((0.02, 0.02, 0.10), (0.10, 0.08, 0.34), (0.30, 0.35, 0.90), 74),   # 6 cosmic blue
    ((0.03, 0.01, 0.08), (0.20, 0.06, 0.30), (0.78, 0.30, 0.66), 85),   # 7 grand finale
]

# ----------------------------------------------------------------------------
# per-scene renderers  (lt in [0, SCENE_LEN))
# ----------------------------------------------------------------------------
def scene_bg(idx, lt, cx_pan, cy_pan, zoom):
    da, mb, hc, seed = PAL[idx]
    neb = nebula_canvas(seed, da, mb, hc)
    base = pan_window(neb, cx_pan, cy_pan, zoom)
    return base, seed

def scene0(lt):  # arrival sky + grid + distant traveller
    p = lt / SCENE_LEN
    base, seed = scene_bg(0, lt, 0.5, lerp(0.15, 0.05, p), lerp(1.06, 1.16, p))
    L = new_layer(); dr = ImageDraw.Draw(L)
    draw_stars(dr, seed, lt, 0.5, 0.1, 1.1, 1.0)
    draw_planet(L, W * 0.70, H * 0.26, 150, (255, 150, 90), ring=(255, 210, 160), lt=lt)
    draw_planet(L, W * 0.26, H * 0.18, 60, (150, 200, 255), lt=lt)
    base = add_glow(base, L, 16, 0.5)
    # grid + horizon
    G = new_layer(); draw_grid(G, H * 0.70, (255, 70, 190), lt)
    base = add_glow(base, G, 10, 0.45)
    # distant lone traveller on the horizon
    T = new_layer()
    draw_traveller(T, W * 0.5, H * 0.66, 46, lt, rim=(255, 120, 220),
                   crystal=(255, 220, 160), glow_pulse=0.0)
    base = add_glow(base, T, 12, 0.8)
    return base

def scene1(lt):  # close-up of the Traveller
    p = lt / SCENE_LEN
    base, seed = scene_bg(1, lt, lerp(0.42, 0.58, p), 0.4, lerp(1.18, 1.05, p))
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.4, 1.1, 1.0)
    base = add_glow(base, S, 6, 0.3)
    # soft aurora sigil behind the head
    A = new_layer(); draw_sigil(A, W * 0.5, H * 0.34, 210, lt, (120, 230, 255), spin=0.5)
    base = add_glow(base, A, 22, 0.5)
    T = new_layer()
    draw_traveller(T, W * 0.5, H * 0.40, 300, lt, rim=(90, 240, 255),
                   crystal=(150, 245, 255), glow_pulse=0.0)
    base = add_glow(base, T, 16, 0.9)
    return base

def scene2(lt):  # the sigil awakens
    p = lt / SCENE_LEN
    base, seed = scene_bg(2, lt, 0.5, lerp(0.55, 0.45, p), lerp(1.04, 1.12, p))
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.5, 1.05, 1.0)
    base = add_glow(base, S, 6, 0.3)
    grow = smoothstep(0, SCENE_LEN * 0.7, lt)
    SG = new_layer()
    draw_sigil(SG, W * 0.5, H * 0.37, 120 + 300 * grow, lt, (255, 210, 110), spin=0.9)
    base = add_glow(base, SG, 24, 0.85)
    # traveller below reaching up (fully framed)
    T = new_layer()
    draw_traveller(T, W * 0.5, H * 0.72, 125, lt, rim=(255, 190, 120),
                   crystal=(255, 220, 140), glow_pulse=1.0)
    base = add_glow(base, T, 14, 0.8)
    return base

def scene3(lt):  # chrome geometry
    p = lt / SCENE_LEN
    base, seed = scene_bg(3, lt, lerp(0.4, 0.6, p), 0.5, 1.1)
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.5, 1.1, 0.8)
    base = add_glow(base, S, 6, 0.3)
    cx, cy = W * 0.5, H * 0.42
    # big tilted chrome rings (torus suggestion)
    C = new_layer(); dr = ImageDraw.Draw(C)
    draw_ring_chrome(dr, cx, cy, 430, 150, lt, 0.0)
    draw_ring_chrome(dr, cx, cy, 300, 320, lt * 1.25 + 1, 2.0)
    base = add_glow(base, C, 18, 0.55)
    # faceted chrome octahedron cluster at the centre
    P = new_layer(); dr2 = ImageDraw.Draw(P)
    spin = lt * 0.7
    def octa(ox, oy, rw, rh, tint):
        top = (ox, oy - rh); bot = (ox, oy + rh)
        wob = math.sin(spin) * rw * 0.35
        l = (ox - rw, oy + wob * 0.2); r = (ox + rw, oy - wob * 0.2)
        # four faces with chrome shading
        faces = [((top, r, (ox, oy)), 1.0), ((top, l, (ox, oy)), 0.7),
                 ((bot, r, (ox, oy)), 0.55), ((bot, l, (ox, oy)), 0.4)]
        for pts, sh in faces:
            c = (int(tint[0]*sh), int(tint[1]*sh), int(tint[2]*sh), 240)
            dr2.polygon(list(pts), fill=c)
        dr2.line([top, l], fill=(255,255,255,220), width=3)
        dr2.line([top, r], fill=(255,255,255,180), width=3)
        dr2.line([top, bot], fill=(230,245,255,150), width=2)
    octa(cx, cy, 190, 300, (180, 220, 255))
    octa(cx - 300, cy + 240, 70, 120, (200, 180, 255))
    octa(cx + 300, cy - 40, 60, 100, (160, 255, 230))
    base = add_glow(base, P, 14, 0.7)
    return base

def scene4(lt):  # crystal fields with mirror plane
    p = lt / SCENE_LEN
    base, seed = scene_bg(4, lt, 0.5, lerp(0.35, 0.25, p), 1.08)
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.3, 1.05, 1.0)
    base = add_glow(base, S, 6, 0.3)
    # aurora bands
    A = new_layer(); dr = ImageDraw.Draw(A)
    for k in range(4):
        yy = H * (0.18 + k * 0.05) + math.sin(lt + k) * 14
        dr.line([(0, yy), (W, yy + math.sin(lt * 0.7 + k) * 40)],
                fill=(120, 255, 200, 70), width=40)
    base = add_glow(base, A, 40, 0.5)
    # mirror plane
    plane_y = int(H * 0.66)
    base[plane_y:, :, :] *= 0.55
    # crystals
    Cl = new_layer(); dr2 = ImageDraw.Draw(Cl)
    cols = [(150, 240, 255), (180, 160, 255), (255, 180, 240), (160, 255, 220)]
    xs = [0.16, 0.34, 0.5, 0.66, 0.84]
    for i, xx in enumerate(xs):
        hgt = 230 + (i % 3) * 90
        draw_crystal(dr2, W * xx, plane_y, 90 + (i % 2) * 40, hgt,
                     cols[i % len(cols)], lt, phase=i)
        # reflection
    base = add_glow(base, Cl, 12, 0.7)
    # reflection: flip crystal layer below plane
    refl = Cl.transpose(Image.FLIP_TOP_BOTTOM)
    ra = np.asarray(refl, np.float32) / 255.0
    rr = np.roll(ra, plane_y * 2 - H, axis=0)
    # simpler: composite faint mirrored crystals
    base = add_glow(base, refl, 18, 0.18)
    return base

def scene5(lt):  # invocation - beam to the sky
    p = lt / SCENE_LEN
    base, seed = scene_bg(5, lt, 0.5, lerp(0.5, 0.4, p), 1.1)
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.45, 1.05, 1.0)
    base = add_glow(base, S, 6, 0.3)
    # overhead sigil
    SG = new_layer(); draw_sigil(SG, W * 0.5, H * 0.20, 260, lt, (180, 220, 255), spin=0.8)
    base = add_glow(base, SG, 22, 0.7)
    # beam
    B = new_layer(); dr = ImageDraw.Draw(B)
    bw = 42 + 18 * math.sin(lt * 3)
    dr.polygon([(W * 0.5 - bw, H * 0.20), (W * 0.5 + bw, H * 0.20),
                (W * 0.5 + bw * 0.5, H * 0.52), (W * 0.5 - bw * 0.5, H * 0.52)],
               fill=(180, 240, 255, 150))
    base = add_glow(base, B, 28, 0.8)
    # traveller raising staff (staff on screen-left, crystal near beam base)
    T = new_layer()
    draw_traveller(T, W * 0.5, H * 0.56, 240, lt, rim=(120, 230, 255),
                   crystal=(200, 245, 255), staff_side=-1, glow_pulse=2.0)
    base = add_glow(base, T, 16, 0.95)
    return base

def scene6(lt):  # the portal
    p = lt / SCENE_LEN
    base, seed = scene_bg(6, lt, 0.5, 0.45, lerp(1.14, 1.04, p))
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.45, 1.1, 1.0)
    base = add_glow(base, S, 6, 0.3)
    # concentric portal rings
    PT = new_layer(); dr = ImageDraw.Draw(PT)
    for k in range(10):
        rr = 90 + k * 46 + math.sin(lt * 1.2 - k * 0.5) * 8
        a = int(200 - k * 16)
        hue = (120 + k * 12) % 255
        dr.ellipse([W * 0.5 - rr, H * 0.36 - rr, W * 0.5 + rr, H * 0.36 + rr],
                   outline=(120 + k * 10, 180, 255 - k * 8, a), width=4)
    dr.ellipse([W * 0.5 - 80, H * 0.36 - 80, W * 0.5 + 80, H * 0.36 + 80],
               fill=(230, 245, 255, 220))
    base = add_glow(base, PT, 26, 0.8)
    # traveller silhouette before the portal (remembered)
    T = new_layer()
    draw_traveller(T, W * 0.5, H * 0.60, 230, lt, rim=(150, 200, 255),
                   crystal=(210, 240, 255), glow_pulse=0.0)
    base = add_glow(base, T, 14, 0.8)
    return base

def scene7(lt):  # finale - the traveller remembered, halo sigil
    p = lt / SCENE_LEN
    base, seed = scene_bg(7, lt, 0.5, lerp(0.42, 0.34, p), lerp(1.1, 1.0, p))
    S = new_layer(); draw_stars(ImageDraw.Draw(S), seed, lt, 0.5, 0.4, 1.05, 1.0)
    base = add_glow(base, S, 6, 0.35)
    # halo sigil behind the head
    HA = new_layer(); draw_sigil(HA, W * 0.5, H * 0.33, 300, lt, (255, 220, 150), spin=0.4)
    base = add_glow(base, HA, 26, 0.75)
    T = new_layer()
    draw_traveller(T, W * 0.5, H * 0.42, 320, lt, rim=(255, 180, 230),
                   crystal=(255, 235, 180), glow_pulse=0.0)
    base = add_glow(base, T, 18, 1.0)
    # drifting stardust rising
    D = new_layer(); dr = ImageDraw.Draw(D)
    rng = np.random.RandomState(99)
    for _ in range(60):
        x = rng.rand() * W
        y = (rng.rand() * H + lt * 40) % H
        b = int(180 * rng.rand())
        dr.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=(255, 240, 210, b))
    base = add_glow(base, D, 8, 0.5)
    return base

SCENES = [scene0, scene1, scene2, scene3, scene4, scene5, scene6, scene7]

def render_frame(t):
    """Global time t -> float [H,W,3] with crossfades between scenes."""
    idx = min(int(t // SCENE_LEN), NSCENES - 1)
    lt = t - idx * SCENE_LEN
    frame = SCENES[idx](lt)
    # crossfade into the next scene at the tail
    if idx < NSCENES - 1 and lt > SCENE_LEN - XFADE:
        f = (lt - (SCENE_LEN - XFADE)) / XFADE
        nxt = SCENES[idx + 1](0.0 + (lt - (SCENE_LEN - XFADE)))
        frame = frame * (1 - f) + nxt * f
    # gentle filmic vignette + tone
    frame = finish(frame, t)
    return frame

_VIGN = None
def finish(frame, t):
    global _VIGN
    if _VIGN is None:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = ((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2
        _VIGN = np.clip(1.08 - 0.35 * d, 0.35, 1.08)[:, :, None]
    frame = frame * _VIGN
    # subtle film grain
    g = (np.random.RandomState(int(t * 1000) & 0xffff).rand(H // 4, W // 4) - 0.5) * 0.04
    gi = np.asarray(Image.fromarray(((g + 0.5) * 255).astype(np.uint8)).resize((W, H))) / 255.0 - 0.5
    frame = frame + gi[:, :, None] * 0.05
    # soft tone curve
    frame = np.clip(frame, 0, 1)
    frame = frame ** 0.92
    return np.clip(frame, 0, 1)

# ----------------------------------------------------------------------------
# audio: original 80s New Age synth score (pads + arpeggio + shimmer)
# ----------------------------------------------------------------------------
def synth_audio(path):
    n = int(DURATION * SR)
    t = np.arange(n) / SR
    out = np.zeros(n, np.float32)

    def adsr(dur, a=0.01, d=0.1, s=0.7, r=0.1):
        m = int(dur * SR)
        env = np.ones(m, np.float32) * s
        ai = int(a * SR); di = int(d * SR); ri = int(r * SR)
        env[:ai] = np.linspace(0, 1, ai)
        env[ai:ai + di] = np.linspace(1, s, di)
        env[max(0, m - ri):] = np.linspace(env[max(0, m - ri)] if m - ri > 0 else s, 0, min(ri, m))
        return env

    def note(freq, start, dur, amp, kind="pad", detune=0.0):
        s0 = int(start * SR)
        m = int(dur * SR)
        if s0 + m > n:
            m = n - s0
        if m <= 0:
            return
        tt = np.arange(m) / SR
        if kind == "pad":
            w = (np.sin(tt * freq * math.tau)
                 + 0.5 * np.sin(tt * (freq * (1 + detune)) * math.tau)
                 + 0.25 * np.sin(tt * freq * 2 * math.tau))
            env = adsr(dur, 0.6, 0.4, 0.75, 1.2)
        elif kind == "arp":
            w = np.sign(np.sin(tt * freq * math.tau)) * 0.4 + 0.6 * np.sin(tt * freq * math.tau)
            env = adsr(dur, 0.005, 0.08, 0.3, 0.25)
        else:  # bell/shimmer
            w = np.sin(tt * freq * math.tau) + 0.4 * np.sin(tt * freq * 3 * math.tau)
            env = adsr(dur, 0.002, 0.3, 0.2, 0.6)
        env = env[:m]
        out[s0:s0 + m] += (w[:m] * env * amp).astype(np.float32)

    # chord progression (New Age, lush): Dmaj9 - Amaj - Bmin7 - Gmaj
    def f(semi):
        return 220.0 * (2 ** (semi / 12.0))
    chords = [
        [f(2), f(6), f(9), f(13)],    # D F# A C#
        [f(-3), f(1), f(4), f(8)],    # A C# E G#
        [f(-1), f(2), f(6), f(9)],    # B D F# A
        [f(-5), f(-1), f(2), f(7)],   # G B D F#
    ]
    bar = 8.0
    for i in range(int(DURATION / bar) + 1):
        ch = chords[i % len(chords)]
        st = i * bar
        for note_f in ch:
            note(note_f, st, bar, 0.09, "pad", detune=0.004)
        # bass
        note(ch[0] / 2, st, bar, 0.12, "pad")
    # arpeggio shimmer
    arp_step = 0.25
    k = 0
    tcur = 0.0
    while tcur < DURATION:
        ch = chords[int(tcur / bar) % len(chords)]
        nf = ch[k % len(ch)] * 2
        note(nf, tcur, arp_step * 1.6, 0.05, "arp")
        k += 1
        tcur += arp_step
    # sparse bells accents
    for i in range(int(DURATION)):
        if i % 4 == 0:
            ch = chords[int(i / bar) % len(chords)]
            note(ch[-1] * 2, i, 2.0, 0.06, "bell")

    # soft lowpass via moving average + gentle reverb (comb)
    k = np.ones(40, np.float32) / 40
    out = np.convolve(out, k, mode="same")
    rev = np.zeros_like(out)
    for delay, g in ((int(0.09 * SR), 0.3), (int(0.15 * SR), 0.22), (int(0.23 * SR), 0.15)):
        rev[delay:] += out[:-delay] * g
    out = out + rev
    # fade in/out, normalise
    fade = int(2.0 * SR)
    out[:fade] *= np.linspace(0, 1, fade)
    out[-fade:] *= np.linspace(1, 0, fade)
    out /= (np.max(np.abs(out)) + 1e-9)
    out *= 0.85
    # stereo widen
    left = out
    right = np.convolve(out, np.ones(12, np.float32) / 12, mode="same")
    stereo = np.stack([left, right], axis=1)
    data = (stereo * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes(data.tobytes())

# ----------------------------------------------------------------------------
# drivers
# ----------------------------------------------------------------------------
def dump_stills():
    outdir = os.path.join(ROOT, "preview")
    os.makedirs(outdir, exist_ok=True)
    for i in range(8):
        t = (i + 0.5) * DURATION / 8.0
        fr = render_frame(t)
        to_img(fr).save(os.path.join(outdir, f"sample-{i}.png"))
        print("still", i, "t=%.2f" % t)
    # contact sheet
    tiles = [Image.open(os.path.join(outdir, f"sample-{i}.png")).resize((248, 441)) for i in range(8)]
    sheet = Image.new("RGB", (248 * 4 + 12, 441 * 2 + 4), "black")
    for i, tl in enumerate(tiles):
        r, c = divmod(i, 4)
        sheet.paste(tl, (c * (248 + 4), r * (441 + 4)))
    sheet.save(os.path.join(outdir, "contact.png"))
    print("wrote", outdir)

def render_video():
    audio = os.path.join(ROOT, "audio.wav")
    print("synthesising audio...")
    synth_audio(audio)
    out = os.path.join(ROOT, "video.mp4")
    nframes = int(DURATION * FPS)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
        "-i", "-",
        "-i", audio,
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-c:a", "aac", "-b:a", "160k",
        "-shortest", "-movflags", "+faststart",
        out,
    ]
    print(f"rendering {nframes} frames -> {out}")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(nframes):
        t = i / FPS
        fr = render_frame(t)
        proc.stdin.write((np.clip(fr, 0, 1) * 255).astype(np.uint8).tobytes())
        if i % 48 == 0:
            print(f"  frame {i}/{nframes} (t={t:.1f}s)", flush=True)
    proc.stdin.close()
    proc.wait()
    print("done:", out)

if __name__ == "__main__":
    if "--stills" in sys.argv:
        dump_stills()
    else:
        render_video()
