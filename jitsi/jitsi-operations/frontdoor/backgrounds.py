"""Build the meet.dobbscloud.com meeting backgrounds (stage + virtual backgrounds).

usage: python3 -I backgrounds.py OUTDIR [N ...]
Writes OUTDIR/bg-1..15.jpg at 2880x1620 (the size of Jitsi's stock virtual backgrounds).
Inputs are src/NN.jpg (see meta/candidates.json for licences). Only artwork,
print and object photos are used - no photos of identifiable devival attendees.

Design notes: a virtual background sits *behind the speaker*, so the centre
of each image is kept calmer and text sits towards the edges. Your own
self-view is mirrored, so text reads backwards to you but correctly to others.
"""
import math, os, random, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
OUTDIR = sys.argv[1]
ONLY = {int(a) for a in sys.argv[2:]}
W, H = 2880, 1620
S = W / 1920  # layouts are authored for 1920x1080

CREAM, INK, RED, PAPER, DARKRED = "#efe6d0", "#141210", "#d7261e", "#f6f0e1", "#6e0d09"
F_NARROW = "/usr/share/fonts/X11/Type1/NimbusSansNarrow-Bold.pfb"
F_TYPE = "/usr/share/fonts/X11/Type1/c0419bt_.pfb"
F_SERIF = "/usr/share/fonts/opentype/urw-base35/C059-Bold.otf"
F_SYM = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

os.makedirs(OUTDIR, exist_ok=True)
os.makedirs(os.path.join(HERE, "work"), exist_ok=True)
tmp = tempfile.mkdtemp(prefix="tmp-bg-", dir=os.path.join(HERE, "work"))


def im(*args):
    subprocess.run(["convert", *map(str, args)], check=True)


def s(v):
    return int(round(v * S))


_n = [0]


def t(name):
    _n[0] += 1
    return os.path.join(tmp, f"{_n[0]:03d}-{name}.png")


TONES = {
    "ink": ["-colorspace", "gray", "-normalize", "-level", "8%,72%", "-sigmoidal-contrast", "3x50%",
            "+level-colors", f"{INK},{CREAM}"],
    "red": ["-colorspace", "gray", "-sigmoidal-contrast", "5x50%", "+level-colors", f"{DARKRED},{CREAM}"],
    "redink": ["-colorspace", "gray", "-normalize", "-level", "8%,72%", "-sigmoidal-contrast", "3x50%",
               "+level-colors", f"{RED},{CREAM}"],
    "negative": ["-colorspace", "gray", "-normalize", "-level", "8%,72%", "-negate",
                 "+level-colors", f"{INK},{CREAM}"],
    "aged": ["-modulate", "100,70", "-fill", CREAM, "-colorize", "12%"],
}
for name, (ink, paper) in {"halftone": (INK, CREAM), "redtone": (RED, CREAM),
                           "nighttone": (INK, RED)}.items():
    TONES[name] = ["-colorspace", "gray", "-sigmoidal-contrast", "4x45%", "-sigmoidal-contrast", "3x50%",
                   "-resize", "70%", "-ordered-dither", "h4x4a", "-filter", "point", "-resize", f"{100/0.7:.2f}%",
                   "+level-colors", f"{ink},{paper}"]


def tone(n, h, style, crop=None):
    """Toned, unbordered piece of height h (layout px)."""
    out = t(f"tone{n}")
    a = [os.path.join(SRC, f"{n:02d}.jpg") + "[0]", "-auto-orient"]
    if crop:
        a += ["-gravity", "center", "-crop", crop, "+repage"]
    im(*a, "-resize", f"x{s(h)}", *TONES[style], out)
    return out


def piece(n, h, style, rot, border=10, crop=None, shadow=True):
    """Toned piece with paper border, rotation and drop shadow (as on the front page)."""
    out = t(f"piece{n}")
    a = [tone(n, h, style, crop), "-bordercolor", PAPER, "-border", s(border),
         "-background", "none", "-rotate", rot]
    if shadow:
        a += ["(", "+clone", "-background", "#000", "-shadow", "70x5+7+9", ")",
              "+swap", "-background", "none", "-layers", "merge"]
    im(*a, "+repage", out)
    return out


def label(txt, font, pt, fill, rot=0, stroke=None, under=None, pad=8):
    out = t("text")
    a = ["-background", under or "none", "-fill", fill, "-font", font, "-pointsize", s(pt)]
    if stroke:
        a += ["-stroke", stroke, "-strokewidth", s(2)]
    a += [f"label:{txt}", "-bordercolor", under or "none", "-border", s(pad) if under else 0,
          "-background", "none", "-rotate", rot, out]
    im(*a)
    return out


def paper(color=CREAM, grain=(88, 100)):
    out = t("paper")
    im("-size", f"{W}x{H}", f"xc:{color}",
       "(", "-size", f"{W}x{H}", "xc:", "+noise", "Random", "-colorspace", "gray", "-blur", "0x0.6",
       "+level", f"{grain[0]}%,{grain[1]}%", ")", "-compose", "multiply", "-composite", out)
    return out


def ghost(n, width, rot, alpha):
    """Large, faint texture layer (e.g. the Soiree poster) for multiply compositing."""
    out = t(f"ghost{n}")
    im(os.path.join(SRC, f"{n:02d}.jpg"), "-resize", f"{s(width)}x", "-rotate", rot,
       "-background", "none", "-alpha", "set", "-channel", "A", "-evaluate", "multiply", alpha, "+channel", out)
    return out


def flatten(base, layers, out, vignette=0.0):
    """layers: (path, x, y[, compose]) in layout px; x/y may be 'c' to centre."""
    args = [base]
    for L in layers:
        path, x, y, comp = (*L, "over")[:4]
        args += ["(", path, ")", "-geometry", f"+{s(x)}+{s(y)}", "-compose", comp, "-composite"]
    if vignette:
        args += ["(", "-size", f"{W}x{H}", "radial-gradient:white-black", "-evaluate", "pow", "0.6",
                 "+level", f"{int(100*(1-vignette))}%,100%", ")", "-compose", "multiply", "-composite"]
    args += ["-compose", "over", "(", "-size", f"{W}x{H}", "xc:", "+noise", "Gaussian",
             "-colorspace", "gray", "+level", "92%,100%", ")", "-compose", "multiply", "-composite",
             "-quality", "80", "-sampling-factor", "4:2:0", "-interlace", "Plane", "-strip", out]
    im(*args)
    print("wrote", out)


def rays(color_a, color_b, cx, cy, n=28, out=None):
    """Tract-style sunburst centred on (cx, cy) layout px."""
    out = out or t("rays")
    R = 4000
    draw = []
    for i in range(n):
        if i % 2:
            continue
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        pts = [(s(cx), s(cy)), (s(cx) + R * math.cos(a0), s(cy) + R * math.sin(a0)),
               (s(cx) + R * math.cos(a1), s(cy) + R * math.sin(a1))]
        draw.append("polygon " + " ".join(f"{x:.0f},{y:.0f}" for x, y in pts))
    im("-size", f"{W}x{H}", f"xc:{color_a}", "-fill", color_b, "-draw", " ".join(draw), out)
    return out


# ------------------------------------------------------------------------------------------
def bg1(out):
    """The front-page collage, re-laid for 16:9: Dada left, Bob right, quieter centre."""
    L = [(ghost(16, 1300, -9, 0.30), 380, -330, "multiply"),
         (ghost(16, 800, 14, 0.22), -180, 480, "multiply"),
         (piece(0, 430, "aged", -6), 20, 30),
         (piece(2, 470, "ink", 4), 240, 360),
         (piece(4, 300, "halftone", -4), 30, 760),
         (piece(11, 300, "ink", 7), 520, -40),
         (piece(32, 230, "redtone", 9), 560, 860),
         (piece(14, 360, "aged", -5), 1180, 690),
         (piece(13, 300, "aged", 6), 1440, 740),
         (piece(7, 640, "ink", 3, border=14), 1330, 40),
         (piece(9, 240, "halftone", -8), 1680, 820),
         (label("SLACK", F_NARROW, 150, RED, -90), 1765, 70),
         (label("☞", F_SYM, 120, RED), 80, 560),
         (label("ETERNAL SALVATION OR TRIPLE YOUR MONEY BACK", F_SERIF, 24, CREAM, 2, under=INK), 520, 1020),
         (label("fnord", F_TYPE, 11, "#b9ae96"), 1860, 1062)]
    flatten(paper(), L, out)


def bg2(out):
    """Bob wallpaper: a Warhol grid of the precursor head, ink and red, brick-offset."""
    ink_t, red_t = tone(7, 270, "ink"), tone(7, 270, "redink")
    w = int(subprocess.run(["identify", "-format", "%w", ink_t], capture_output=True, text=True).stdout)
    tw = w / S
    L, row = [], 0
    for y in range(-60, 1080, 270):
        off = -tw / 2 if row % 2 else 0
        x, col = off, 0
        while x < 1920:
            L.append((red_t if (row + col) % 3 == 0 else ink_t, x, y))
            x += tw
            col += 1
        row += 1
    L.append((label("“Bob” wants you to have SLACK", F_SERIF, 26, CREAM, 0, under=RED, pad=12), 60, 990))
    flatten(paper(), L, out, vignette=0.25)


def bg3(out):
    """Revival tent: red/ink sunburst from behind the speaker, head bottom-left."""
    base = rays("#b81f18", RED, 960, 640, n=32)
    L = [(piece(7, 380, "ink", -6, border=12), 60, 620),
         (label("PRAISE", F_NARROW, 150, CREAM, -8, under=INK, pad=14), 1430, 40),
         (label("“BOB”", F_NARROW, 150, INK, -8), 1520, 270),
         (label("REPENT! QUIT YOUR JOB! SLACK OFF!", F_SERIF, 30, CREAM, 0, under=INK, pad=12), 1180, 1000),
         (label("fnord", F_TYPE, 11, "#e2766f"), 1860, 1062)]
    flatten(base, L, out, vignette=0.35)


def bg4(out):
    """Dada typography: Karawane and scattered letterpress words on newsprint."""
    L = [(ghost(16, 1500, 6, 0.28), 200, -350, "multiply"),
         (piece(2, 620, "ink", -3), 40, 220),
         (piece(15, 160, "ink", 6, border=8), 1460, 820),
         (label("DADA", F_NARROW, 260, RED, -90), 1660, 40),
         (label("SLACK", F_NARROW, 130, INK, 7), 1350, 70),
         (label("☞", F_SYM, 150, INK), 1250, 420),
         (label("gadji beri bimba", F_TYPE, 40, RED, -4), 520, 60),
         (label("391", F_SERIF, 120, INK, 0), 560, 880),
         (label("glandridi laula lonni cadori", F_TYPE, 26, INK, 3), 900, 1000)]
    flatten(paper(), L, out)


def bg5(out):
    """Picabia: 391 covers on an ink ground with a red rule."""
    base = t("ink-ground")
    im("-size", f"{W}x{H}", f"xc:{INK}", "-fill", RED, "-draw",
       f"rectangle 0,{s(930)} {W},{s(960)}", base)
    L = [(piece(10, 560, "aged", -5), 80, 140),
         (piece(12, 520, "aged", 4), 470, 330),
         (piece(11, 480, "aged", -3), 1390, 90),
         (label("391", F_NARROW, 200, CREAM, 0), 1460, 680),
         (label("ARTS • LETTRES • FNORDS", F_TYPE, 26, "#c9bfa8", 0), 80, 990)]
    flatten(base, L, out)


def bg6(out):
    """Devival night: halftoned TV wall and Bob drawings, dark and red."""
    base = paper("#1d1916", (85, 100))
    L = [(tone(32, 1080, "nighttone"), -40, 0),
         (piece(38, 620, "halftone", 4), 1230, 120),
         (piece(35, 260, "red", -7), 1360, 760),
         (label("DEVIVAL", F_NARROW, 120, CREAM, -4), 60, 50),
         (label("TONIGHT • NO ADMISSION • BRING A FNORD", F_TYPE, 24, CREAM, 0, under=RED, pad=10), 420, 1020)]
    flatten(base, L, out, vignette=0.3)


def bg7(out):
    """Quiet: newsprint, faint Soiree, thin red frame, small head - for real work calls."""
    base = paper()
    frame = t("frame")
    im("-size", f"{W}x{H}", "xc:none", "-fill", "none", "-stroke", RED, "-strokewidth", s(6),
       "-draw", f"rectangle {s(40)},{s(40)} {W - s(40)},{H - s(40)}",
       "-strokewidth", s(2), "-draw", f"rectangle {s(56)},{s(56)} {W - s(56)},{H - s(56)}", frame)
    L = [(ghost(16, 1700, -4, 0.16), 120, -420, "multiply"),
         (frame, 0, 0),
         (piece(7, 230, "ink", 5, border=8), 1640, 90),
         (label("☞", F_SYM, 40, RED), 90, 975),
         (label("meet.dobbscloud", F_NARROW, 38, INK), 145, 980),
         (label("fnord", F_TYPE, 11, "#b9ae96"), 1830, 1030)]
    flatten(base, L, out)



def dots(color, out=None, cell=6, dense="right", cover=0.55):
    """Coarse halftone-dot screen in `color` on transparent: up to `cover` ink at one side, fading to none."""
    out = out or t("dots")
    mask = t("dotmask")
    q = 4  # dither at 1/q size, then point-scale up, for big visible dots
    grad = "gradient:black-white" if dense == "right" else "gradient:white-black"
    im("-size", f"{H//q}x{W//q}", grad, "-rotate", "-90", "+level", f"0%,{int(cover*100)}%",
       "-ordered-dither", f"h{cell}x{cell}a", "-filter", "point", "-resize", f"{W}x{H}!", mask)  # white = dot
    im("-size", f"{W}x{H}", f"xc:{color}", mask, "-alpha", "off", "-compose", "CopyOpacity", "-composite", out)
    return out


def bg8(out):
    """X-Day: the strange light over the tent, as a red-and-ink night sky."""
    sky = t("sky")
    im(os.path.join(SRC, "46.jpg"), "-resize", f"{W}x{H}^", "-gravity", "center", "-extent", f"{W}x{H}",
       "-colorspace", "gray", "-normalize", "-sigmoidal-contrast", "4x30%",
       "+level-colors", f"{INK},#f2c94c", sky)
    L = [(label("X-DAY", F_NARROW, 220, RED, -90), 40, 160),
         (label("THE SAUCERS ARE COMING", F_TYPE, 30, CREAM, 0, under=RED, pad=10), 1260, 990),
         (piece(7, 200, "ink", 8, border=8), 1680, 60),
         (label("fnord", F_TYPE, 11, "#5b4f3a"), 1860, 1062)]
    flatten(sky, L, out, vignette=0.3)


def bg9(out):
    """JHVH-1 looms over a dark sunburst."""
    base = rays(INK, "#2a211b", 1480, 500, n=36)
    L = [(piece(6, 840, "aged", -4, border=14), 1080, 90),
         (label("JHVH-1", F_NARROW, 170, RED, 0), 70, 60),
         (label("IS WATCHING", F_NARROW, 80, CREAM, 0), 80, 260),
         (label("…and he is not amused", F_SERIF, 26, "#c9bfa8", -3), 90, 980)]
    flatten(base, L, out, vignette=0.25)


def bg10(out):
    """Paperwork: the Official Divine All-Inclusive Excuse, pinned up with buttons."""
    L = [(ghost(16, 1400, 8, 0.14), 300, -200, "multiply"),
         (dots(RED), 0, 0),
         (piece(20, 760, "aged", 4, border=12, crop="88%x100%"), 1320, 120),
         (piece(24, 300, "aged", -6), 40, 700),
         (label("EXCUSED", F_NARROW, 150, INK, -7), 60, 70),
         (label("FROM THIS MEETING", F_NARROW, 60, CREAM, -7, under=RED, pad=10), 80, 260),
         (label("void where prohibited", F_TYPE, 20, INK, 0), 1460, 1020)]
    flatten(paper(), L, out)


def bg11(out):
    """Erste Internationale Dada-Messe, Berlin 1920, as a wall-sized halftone."""
    base = paper()
    hall = t("hall")
    im(os.path.join(SRC, "01.jpg"), "-crop", "100%x80%+0+0", "+repage", "-resize", f"{W}x{H}^",
       "-gravity", "center", "-extent", f"{W}x{H}", *TONES["halftone"], hall)
    L = [(hall, 0, 0, "multiply"),
         (label("ERSTE INTERNATIONALE DADA-MESSE", F_NARROW, 64, CREAM, 0, under=RED, pad=14), 60, 960),
         (label("KUNST IST TOT", F_NARROW, 90, RED, -90), 1800, 80),
         (label("Berlin 1920", F_TYPE, 22, INK, 0), 1650, 1030)]
    flatten(base, L, out, vignette=0.2)


def bg12(out):
    """Stencil wall: SubGenius street art, toned and stacked."""
    base = paper("#d9cfb8", (80, 100))
    L = [(tone(3, 1080, "redtone", crop="80%x100%"), -60, 0, "multiply"),
         (piece(4, 420, "halftone", -5), 1420, 60),
         (piece(9, 340, "halftone", 6), 1460, 600),
         (label("SLACK", F_NARROW, 200, INK, -6), 980, 760),
         (label("RELAX IN THE SAFETY OF YOUR OWN DELUSIONS", F_TYPE, 22, CREAM, 0, under=INK, pad=10), 60, 30)]
    flatten(base, L, out)


def bg13(out):
    """Constructivist stripes with a red sun and a small Bob."""
    stripes = t("stripes")
    st = s(90)
    im("-size", f"{W*3}x{H*3}", f"xc:{CREAM}", "-fill", INK, "-draw",
       " ".join(f"rectangle {x},0 {x + st - 1},{H*3}" for x in range(0, W * 3, st * 2)),
       "-background", CREAM, "-rotate", "-30", "-gravity", "center", "-crop", f"{W}x{H}+0+0", "+repage", stripes)
    cover = t("cover")  # calm cream field in the middle-lower area behind the speaker
    im("-size", f"{W}x{H}", "xc:none", "-fill", CREAM, "-draw",
       f"rectangle {s(560)},{s(300)} {s(1360)},{H}", cover)
    sun = t("sun")
    im("-size", f"{s(460)}x{s(460)}", "xc:none", "-fill", RED, "-draw",
       f"circle {s(230)},{s(230)} {s(230)},{s(10)}", sun)
    L = [(sun, 1380, 70),
         (piece(7, 240, "ink", -4, border=8), 1490, 160),
         (piece(15, 120, "ink", 4, border=8), 80, 900),
         (label("DADA", F_NARROW, 130, RED, 0, under=CREAM, pad=18), 120, 120)]
    flatten(stripes, L, out)


def bg14(out):
    """You can't see the fnords: faint fnords everywhere on ink, one in red."""
    rnd = random.Random(5)
    base = paper("#1a1613", (86, 100))
    L = []
    for i in range(46):
        pt = rnd.choice([16, 22, 30, 44, 64, 90])
        x, y = rnd.randint(-40, 1880), rnd.randint(-20, 1060)
        if 520 < x < 1300 and y > 280 and pt > 30:
            pt = 16  # keep the speaker's area quiet
        L.append((label("fnord", F_TYPE, pt, rnd.choice(["#2c2622", "#332b26", "#3a312b"]), rnd.choice([0, 0, -8, 6, 90])), x, y))
    L += [(label("fnord", F_TYPE, 40, RED, -6), 1620, 820),
          (piece(5, 320, "aged", 5), 60, 680),
          (label("YOU CAN'T SEE THE FNORDS", F_NARROW, 54, CREAM, 0), 70, 70)]
    flatten(base, L, out, vignette=0.2)


def bg15(out):
    """For your favorite guy: the 1950s tobacco ad, red dot screen, pipe smoke."""
    L = [(dots(RED, cell=6), 0, 0),
         (piece(8, 880, "aged", -3, border=14), 1260, 70),
         (label("FOR YOUR", F_SERIF, 60, INK, -4), 70, 70),
         (label("FAVORITE GUY", F_NARROW, 130, RED, -4), 60, 150),
         (label("pipes • lighters • slack", F_TYPE, 26, INK, 0), 80, 1000)]
    flatten(paper(), L, out)

ALL = [bg1, bg2, bg3, bg4, bg5, bg6, bg7, bg8, bg9, bg10, bg11, bg12, bg13, bg14, bg15]
try:
    for i, fn in enumerate(ALL, 1):
        if not ONLY or i in ONLY:
            fn(os.path.join(OUTDIR, f"bg-{i}.jpg"))
finally:
    shutil.rmtree(tmp)
