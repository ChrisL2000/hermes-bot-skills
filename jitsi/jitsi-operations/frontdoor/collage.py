"""Build the meet.dobbscloud.com front-door collage with ImageMagick.

usage: python3 -I collage.py OUT.jpg [WIDTH HEIGHT]
Inputs are src/NN.jpg (see meta/candidates.json for licences).
"""
import os, random, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
OUT = sys.argv[1]
W, H = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (2400, 1000)
S = W / 2400  # layout is authored for 2400x1000
random.seed(23)

CREAM, INK, RED, PAPER = "#efe6d0", "#141210", "#d7261e", "#f6f0e1"
F_NARROW = "/usr/share/fonts/X11/Type1/NimbusSansNarrow-Bold.pfb"
F_TYPE = "/usr/share/fonts/X11/Type1/c0419bt_.pfb"
F_SERIF = "/usr/share/fonts/opentype/urw-base35/C059-Bold.otf"
F_SYM = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

tmp = tempfile.mkdtemp(prefix="tmp-collage-", dir=os.path.join(HERE, "work"))


def im(*args):
    subprocess.run(["convert", *map(str, args)], check=True)


def s(v):
    return int(round(v * S))


def treat(n, h, style, rot, border=10, crop=None):
    """Return path of a treated, bordered, rotated, shadowed piece of height h."""
    src = os.path.join(SRC, f"{n:02d}.jpg")
    out = os.path.join(tmp, f"p{n:02d}-{style}.png")
    a = [src + "[0]", "-auto-orient"]
    if crop:
        a += ["-gravity", "center", "-crop", crop, "+repage"]
    a += ["-resize", f"x{s(h)}"]
    if style == "ink":        # black ink on newsprint (paper pushed to white first)
        a += ["-colorspace", "gray", "-normalize", "-level", "8%,72%", "-sigmoidal-contrast", "3x50%",
              "+level-colors", f"{INK},{CREAM}"]
    elif style == "red":      # red duotone
        a += ["-colorspace", "gray", "-sigmoidal-contrast", "5x50%", "+level-colors", f"#6e0d09,{CREAM}"]
    elif style == "halftone":  # coarse halftone dots, printed in ink
        a += ["-colorspace", "gray", "-sigmoidal-contrast", "4x45%",
              "-sigmoidal-contrast", "3x50%", "-resize", "70%", "-ordered-dither", "h4x4a", "-filter", "point", "-resize", f"{100/0.7:.2f}%",
              "+level-colors", f"{INK},{CREAM}"]
    elif style == "redtone":   # halftone in red
        a += ["-colorspace", "gray", "-sigmoidal-contrast", "4x45%",
              "-sigmoidal-contrast", "3x50%", "-resize", "70%", "-ordered-dither", "h4x4a", "-filter", "point", "-resize", f"{100/0.7:.2f}%",
              "+level-colors", f"{RED},{CREAM}"]
    elif style == "aged":      # keep colour, push toward old paper
        a += ["-modulate", "100,70", "-fill", CREAM, "-colorize", "12%"]
    a += ["-bordercolor", PAPER, "-border", s(border),
          "-background", "none", "-rotate", rot,
          "(", "+clone", "-background", "#000", "-shadow", "70x5+7+9", ")",
          "+swap", "-background", "none", "-layers", "merge", "+repage", out]
    im(*a)
    return out


layers = []  # (path, x, y, compose)

def put(path, x, y, compose="over"):
    layers.append((path, s(x), s(y), compose))


# --- base: newsprint + giant Soiree poster texture --------------------------------
base = os.path.join(tmp, "base.png")
im("-size", f"{W}x{H}", f"xc:{CREAM}",
   "(", "-size", f"{W}x{H}", "xc:", "+noise", "Random", "-colorspace", "gray", "-blur", "0x0.6",
   "-level", "0%,100%", "+level", "88%,100%", ")", "-compose", "multiply", "-composite", base)
soiree = os.path.join(tmp, "soiree.png")
im(os.path.join(SRC, "16.jpg"), "-resize", f"{s(1500)}x", "-rotate", "-9",
   "-background", "none", "-channel", "A", "-evaluate", "multiply", "0.30", "+channel", soiree)
put(soiree, 520, -360, "multiply")
soiree2 = os.path.join(tmp, "soiree2.png")
im(os.path.join(SRC, "16.jpg"), "-resize", f"{s(900)}x", "-rotate", "14",
   "-background", "none", "-channel", "A", "-evaluate", "multiply", "0.22", "+channel", soiree2)
put(soiree2, -200, 420, "multiply")

# --- left flank: Dada print culture --------------------------------------------------
put(treat(0, 520, "aged", -6), 30, 40)            # Dada Almanach 1920
put(treat(2, 600, "ink", 4), 330, 300)            # Karawane, Hugo Ball
put(treat(11, 380, "ink", 7), 600, -30)          # Picabia 391 Lampe Illusion
put(treat(4, 360, "halftone", -4), 40, 600)       # "Bob" stencil on wall (CC BY)
put(treat(32, 300, "redtone", 9), 600, 640)       # devival TV wall

# --- centre strip (mostly behind the form panel, peeks above/below) ----------------
put(treat(29, 300, "redtone", -3), 900, 10)       # devival stage, Bob projection
put(treat(31, 300, "halftone", 5), 1180, 40)      # Bob portrait wall
put(treat(35, 260, "red", -7), 900, 720)          # BEWARE table
put(treat(38, 290, "halftone", 4), 1200, 700)     # Bob drawings wall
put(treat(3, 260, "aged", -2), 1440, 15)          # Act of SubGenius stencil

# --- right flank: the man himself ----------------------------------------------------
put(treat(13, 380, "aged", 6), 1500, 600)         # Dada 1 (1917)
put(treat(14, 470, "aged", -5), 1580, 300)        # Der Dada
put(treat(7, 900, "ink", 3, border=14), 1720, 40) # 1950s precursor pipe head (PD)
put(treat(9, 300, "halftone", -8), 2150, 680)     # head shop with Bob

# --- typography ------------------------------------------------------------------------
def text(txt, font, pt, fill, rot, x, y, stroke=None, under=None):
    out = os.path.join(tmp, f"t{len(layers)}.png")
    a = ["-background", under or "none", "-fill", fill, "-font", font, "-pointsize", s(pt)]
    if stroke:
        a += ["-stroke", stroke, "-strokewidth", s(2)]
    a += [f"label:{txt}", "-bordercolor", under or "none", "-border", s(8) if under else 0,
          "-background", "none", "-rotate", rot, out]
    im(*a)
    put(out, x, y)

text("SLACK", F_NARROW, 205, RED, -90, 2085, 80)
text("DADA", F_NARROW, 170, INK, 8, 1330, 450)
text("☞", F_SYM, 150, RED, 0, 150, 420)
text("APPROVED BY THE CONSPIRACY?", F_TYPE, 32, RED, -10, 1540, 840, stroke=RED)
text("ETERNAL SALVATION OR TRIPLE YOUR MONEY BACK", F_SERIF, 30, CREAM, 3, 110, 880, under=INK)
text("fnord", F_TYPE, 13, "#b9ae96", 0, 2350, 985)

# --- flatten -----------------------------------------------------------------------------
args = [base]
for path, x, y, comp in layers:
    args += ["(", path, ")", "-geometry", f"+{x}+{y}", "-compose", comp, "-composite"]
args += ["-compose", "over", "(", "-size", f"{W}x{H}", "xc:", "+noise", "Gaussian",
         "-colorspace", "gray", "+level", "92%,100%", ")", "-compose", "multiply", "-composite",
         "-quality", "82", "-interlace", "Plane", "-strip", OUT]
im(*args)
import shutil; shutil.rmtree(tmp)
print("wrote", OUT)
