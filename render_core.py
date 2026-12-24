#!/usr/bin/env python3
"""(render_core.py) Renders the vertical product video (720x1280, 30 fps) from one of 4 animated templates and uploads it to Supabase Storage.

Templates (each has its own song, taken from the template videos supplied by the shop owner):
  1 Showcase : coloured background, white frame that slides in, "New Collection", shop-name label
  2 Bold     : black, big words (NEW ARRIVAL / BEST DEAL / SHOP NOW), strip transitions
  3 Swipe    : dark shop look, floating picture card, colour name chip, band transitions
  4 Flash    : warm wardrobe look, quick zoom + white flash + colour-split glitch between colours
Every template shows the pictures of the product (colour pictures first) and a bottom text
"BUY NOW | CHECK BIO FOR LINK" on every frame. Output: video/<job>.mp4 in the Supabase bucket.
"""
import base64, json, math, os, subprocess, sys, traceback, urllib.error, urllib.parse, urllib.request

def _hook(t, v, tb):
    traceback.print_exception(t, v, tb)
    print("RENDER ERROR: %s: %s" % (t.__name__, v), flush=True)
sys.excepthook = _hook
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops

import shutil
W, H, FPS = 720, 1280, 30
CTA = "BUY NOW  |  CHECK BIO FOR LINK"
FD = "/usr/share/fonts/truetype/dejavu/"
HERE = os.path.dirname(os.path.abspath(__file__))

def font(name, size): return ImageFont.truetype(FD + name, int(size))
SANS = "DejaVuSans-Bold.ttf"; SERIF = "DejaVuSerif.ttf"

# ------------------------------------------------------------------ small helpers
def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def ease_out(x): x = clamp(x); return 1 - (1 - x) ** 3
def ease_io(x): x = clamp(x); return 3 * x * x - 2 * x ** 3
def lerp(a, b, t): return a + (b - a) * t

def contain(img, w, h):
    s = min(w / img.width, h / img.height)
    return img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.LANCZOS)

def rmask(w, h, r):
    m = Image.new("L", (w, h), 0); ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255); return m

def put(base, img, xy, radius=0, alpha=1.0):
    """Paste an RGB image (rounded corners / opacity) onto base."""
    m = rmask(img.width, img.height, radius) if radius else Image.new("L", img.size, 255)
    if alpha < 0.999: m = m.point(lambda v: int(v * alpha))
    base.paste(img, (int(xy[0]), int(xy[1])), m)

def text(base, xy, s, f, fill=(255, 255, 255), anchor="la", alpha=1.0, stroke=0, stroke_fill=(0, 0, 0)):
    if alpha <= 0.01 or not s: return
    d0 = ImageDraw.Draw(base)
    if alpha >= 0.99:
        d0.text(xy, s, font=f, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=stroke_fill); return
    x0, y0, x1, y1 = [int(round(v)) for v in d0.textbbox(xy, s, font=f, anchor=anchor, stroke_width=stroke)]
    tmp = Image.new("L", (x1 - x0 + 8, y1 - y0 + 8), 0)
    ImageDraw.Draw(tmp).text((xy[0] - x0 + 4, xy[1] - y0 + 4), s, font=f, fill=255, anchor=anchor, stroke_width=stroke)
    base.paste(Image.new("RGB", tmp.size, fill), (x0 - 4, y0 - 4), tmp.point(lambda v: int(v * alpha)))

def pill(base, box, fill, radius=None):
    x0, y0, x1, y1 = box
    ImageDraw.Draw(base).rounded_rectangle(box, radius if radius is not None else (y1 - y0) // 2, fill=fill)

def cta(base):
    """Bottom text on every template: BUY NOW | CHECK BIO FOR LINK."""
    f = font(SANS, 25)
    tw = ImageDraw.Draw(base).textlength(CTA, font=f)
    x0, x1, y0, y1 = (W - tw) / 2 - 30, (W + tw) / 2 + 30, 1068, 1130
    pill(base, (x0, y0, x1, y1), (255, 255, 255))
    text(base, (W / 2, (y0 + y1) / 2 + 1), CTA, f, (17, 17, 17), "mm")

def gradient(top, bottom):
    g = Image.new("RGB", (1, H))
    for y in range(H):
        t = y / (H - 1); g.putpixel((0, y), tuple(int(lerp(top[i], bottom[i], t)) for i in range(3)))
    return g.resize((W, H))

def shadow_card(base, box, radius, blur=18, opacity=110):
    x0, y0, x1, y1 = box
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle((x0, y0 + 14, x1, y1 + 14), radius, fill=opacity)
    base.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), sh.filter(ImageFilter.GaussianBlur(blur)))

# ------------------------------------------------------------------ early self-checks (plain messages)
if not shutil.which("ffmpeg"): sys.exit("ffmpeg is not installed on the GitHub runner (the install step above must succeed).")
for _f in ("DejaVuSans-Bold.ttf", "DejaVuSerif.ttf"):
    if not os.path.exists(FD + _f): sys.exit("Font %s is missing on the runner (package fonts-dejavu-core)." % _f)
for _k in ("JOB", "PAYLOAD"):
    if not os.environ.get(_k): sys.exit("The workflow did not pass %s to render.py." % _k)

# ------------------------------------------------------------------ job data
job = os.environ["JOB"]
cfg = json.loads(base64.b64decode(os.environ["PAYLOAD"]).decode("utf-8"))
for _k in ("SUPABASE_URL", "SUPABASE_KEY"):
    if not os.environ.get(_k, "").strip(): sys.exit("The repository secret %s is empty or missing (GitHub > repository > Settings > Secrets and variables > Actions)." % _k)
sb_url = os.environ["SUPABASE_URL"].rstrip("/")
sb_key = os.environ["SUPABASE_KEY"].strip()
bucket = os.environ.get("SUPABASE_BUCKET") or "dda-media"
work = "work"; os.makedirs(work, exist_ok=True)

def fetch(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        f.write(r.read())

def load_slides():
    imgs, labels = [], list(cfg.get("labels") or [])
    for i, u in enumerate(cfg.get("images", [])[:6]):
        p = f"{work}/img{i}.jpg"
        try:
            fetch(u, p); im = Image.open(p).convert("RGB"); imgs.append((im, (labels[i] if i < len(labels) else "") or ""))
        except Exception as e:
            print("image failed:", u, e)
    if not imgs: sys.exit("no picture could be downloaded")
    k = 0
    while len(imgs) < 3:               # one or two pictures: show them again so the video is never static
        imgs.append((imgs[k % len(imgs)][0], "")); k += 1
    return imgs

print('downloading pictures ...', flush=True)
SL = load_slides()
N = len(SL)
SHOP = str(cfg.get("shop", "")).strip() or "Our Shop"
PRICE = "Rs " + str(cfg.get("price_num", "")).replace("Rs", "").strip()
TPL = int(cfg.get("tpl", 1)) if str(cfg.get("tpl", "1")).isdigit() else 1
TPL = TPL if TPL in (1, 2, 3, 4, 5) else 1
DUR = {1: 17.0, 2: 20.0, 3: 18.0, 4: 15.0, 5: 15.0}[TPL]       # = length of the template's song
OUTRO = 2.2
SEG = (DUR - OUTRO) / N
TR = 0.5                                              # transition length (s)
_cache = {}
def sized(i, w, h):
    k = (i, w, h)
    if k not in _cache: _cache[k] = contain(SL[i][0], w, h)
    return _cache[k]

def slide_state(t):
    """index of the current slide, local time in it, and (previous index, progress 0..1) while a transition runs."""
    i = min(N - 1, int(t // SEG)); lt = t - i * SEG
    prev, p = None, 1.0
    if i > 0 and lt < TR: prev, p = i - 1, lt / TR
    return i, lt, prev, p

def photo_card(idx, cw, ch, zoom, bg=(250, 250, 250)):
    c = Image.new("RGB", (cw, ch), bg)
    im = sized(idx, int((cw - 30) * zoom), int((ch - 30) * zoom))
    c.paste(im, ((cw - im.width) // 2, (ch - im.height) // 2))
    return c

# ------------------------------------------------------------------ template 1: Showcase
PAL = [(143, 179, 184), (214, 178, 142), (160, 184, 214), (196, 152, 168)]
def tpl1(t):
    col = PAL[int(cfg.get("pid", 0)) % 4]
    base = Image.new("RGB", (W, H), col)
    d = ImageDraw.Draw(base)
    for r in range(4):                                         # dotted decorations
        for c in range(5):
            d.ellipse((560 + c * 24, 40 + r * 24, 568 + c * 24, 48 + r * 24), fill=(255, 255, 255))
            d.ellipse((30 + c * 24, 1110 + r * 24, 38 + c * 24, 1118 + r * 24), fill=(255, 255, 255))
    d.rectangle((0, 930, 150, 1010), fill=tuple(max(0, v - 28) for v in col))
    i, lt, prev, p = slide_state(t)
    FX, FY, FW, FH = 50, 230, 620, 700
    def frame(idx, x, zoom=1.0):
        ImageDraw.Draw(base).rectangle((x, FY, x + FW, FY + FH), fill=(255, 255, 255))
        base.paste(photo_card(idx, FW - 28, FH - 28, zoom, (238, 238, 240)), (x + 14, FY + 14))
    zoom = 1.0 + 0.06 * (lt / SEG)
    if prev is not None:
        e = ease_io(p)
        frame(prev, int(lerp(FX, -FW - 20, e)))
        frame(i, int(lerp(W + 20, FX, e)), zoom)
    else:
        frame(i, FX, zoom)
    if i == 0:
        text(base, (50, 60), "New", font(SERIF, 54), (255, 255, 255), "la", clamp(lt / 0.6))
        text(base, (50, 124), "Collection", font(SERIF, 54), (255, 255, 255), "la", clamp((lt - 0.15) / 0.6))
    else:
        text(base, (50, 70), SL[i][1] or "Trendy", font(SERIF, 56), (255, 255, 255), "la", 1.0 if prev is None else ease_out(p))
    pill(base, (170, 960, 550, 1022), (255, 255, 255), 0)
    text(base, (360, 992), SHOP, font(SERIF, 30), (20, 20, 20), "mm")
    pill(base, (500, 200, 690, 262), (20, 20, 20), 31)
    text(base, (595, 232), PRICE, font(SANS, 28), (255, 255, 255), "mm")
    if t > DUR - OUTRO:
        a = ease_out((t - (DUR - OUTRO)) / 0.5)
        base.paste(Image.new("RGB", (W, 150), col), (0, 20), Image.new("L", (W, 150), int(255 * a)))
        text(base, (W / 2, 70), "ORDER NOW", font(SANS, 54), (255, 255, 255), "mm", a)
        text(base, (W / 2, 124), SHOP, font(SERIF, 28), (255, 255, 255), "mm", a)
    cta(base)
    return base

# ------------------------------------------------------------------ template 2: Bold
def tpl2(t):
    base = gradient((8, 8, 10), (34, 30, 28))
    i, lt, prev, p = slide_state(t)
    CX, CY, CW, CH = 40, 130, 640, 880
    cur = photo_card(i, CW, CH, 1.0 + 0.07 * (lt / SEG))
    if prev is not None:                                       # 4 vertical strips slide in from alternating directions
        out = photo_card(prev, CW, CH, 1.07); e = ease_io(p); sw = CW // 4
        for k in range(4):
            dy = int((1 - e) * CH * (1 if k % 2 == 0 else -1))
            out.paste(cur.crop((k * sw, 0, (k + 1) * sw, CH)), (k * sw, dy))
        cur = out
    shadow_card(base, (CX, CY, CX + CW, CY + CH), 22)
    put(base, cur, (CX, CY), 22)
    text(base, (W / 2, 70), SHOP.upper(), font(SANS, 26), (255, 204, 64), "mm")
    word = "NEW\nARRIVAL" if i == 0 else ("BEST\nDEAL" if i == N - 2 else None)
    if word and lt < SEG * 0.9:
        a = ease_out(lt / 0.5) * (1 - ease_io((lt - SEG * 0.6) / (SEG * 0.3)))
        yy = 590
        for ln in word.split("\n"):
            text(base, (W / 2, yy), ln, font(SANS, 118 if len(ln) < 6 else 100), (255, 255, 255), "mm", a, 6, (0, 0, 0)); yy += 125
    else:
        lab = (SL[i][1] or "").upper()
        if lab: text(base, (W / 2, 930), lab, font(SANS, 64), (255, 255, 255), "mm", ease_out(lt / 0.4), 5, (0, 0, 0))
        pill(base, (210, 970, 510, 1034), (255, 204, 64)); text(base, (360, 1002), "ONLY " + PRICE, font(SANS, 28), (20, 20, 20), "mm")
    if t > DUR - OUTRO:
        a = ease_out((t - (DUR - OUTRO)) / 0.45)
        base.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), Image.new("L", (W, H), int(170 * a)))
        text(base, (W / 2, 520), "SHOP", font(SANS, 150), (255, 255, 255), "mm", a, 4, (255, 255, 255))
        text(base, (W / 2, 670), "NOW", font(SANS, 150), (255, 204, 64), "mm", a, 4, (255, 204, 64))
    cta(base)
    return base

# ------------------------------------------------------------------ template 3: Swipe
def bg3():
    if "bg3" not in _cache:
        g = gradient((18, 18, 24), (56, 46, 38)); d = ImageDraw.Draw(g)
        d.ellipse((60, 1010, 660, 1110), fill=(88, 74, 60))
        for k in range(5): d.rectangle((k * 150 - 20, 0, k * 150 + 20, 700), fill=(24, 24, 30))
        _cache["bg3"] = g.filter(ImageFilter.GaussianBlur(3))
    return _cache["bg3"].copy()
def tpl3(t):
    base = bg3()
    i, lt, prev, p = slide_state(t)
    CW, CH, CX = 560, 700, 80
    cy = 165 + int(math.sin(t * 2.2) * 6)
    cur = photo_card(i, CW, CH, 1.0 + 0.05 * (lt / SEG))
    if prev is not None:                                       # 3 horizontal bands slide in with a stagger
        out = photo_card(prev, CW, CH, 1.05); bh = CH // 3
        for k in range(3):
            e = ease_io(clamp((p - k * 0.12) / 0.7)); dx = int((1 - e) * CW * (1 if k % 2 == 0 else -1))
            out.paste(cur.crop((0, k * bh, CW, (k + 1) * bh if k < 2 else CH)), (dx, k * bh))
        cur = out
    shadow_card(base, (CX, cy, CX + CW, cy + CH), 26)
    put(base, cur, (CX, cy), 26)
    outro = t > DUR - OUTRO
    a = ease_out((t - (DUR - OUTRO)) / 0.4) if outro else 0.0
    text(base, (W / 2, 64), "NEW ARRIVAL", font(SANS, 34), (255, 255, 255), "mm", 1 - a)
    text(base, (W / 2, 104), SHOP.upper(), font(SANS, 22), (255, 204, 64), "mm")
    text(base, (W / 2, 64), "ORDER NOW", font(SANS, 46), (255, 255, 255), "mm", a)
    lab = SL[i][1]
    if lab:
        f = font(SANS, 30); wl = ImageDraw.Draw(base).textlength(lab, font=f) + 56
        pill(base, (W / 2 - wl / 2, 885, W / 2 + wl / 2, 943), (255, 255, 255))
        text(base, (W / 2, 914), lab, f, (20, 20, 20), "mm", ease_out(lt / 0.4))
    pill(base, (190, 968, 530, 1030), (255, 204, 64)); text(base, (360, 999), PRICE, font(SANS, 32), (20, 20, 20), "mm")
    cta(base)
    return base

# ------------------------------------------------------------------ template 4: Flash
def bg4():
    if "bg4" not in _cache:
        g = gradient((46, 24, 12), (14, 8, 5)); d = ImageDraw.Draw(g)
        for k in range(0, W, 120): d.rectangle((k, 0, k + 6, H), fill=(112, 70, 30))
        for k in range(0, H, 160): d.rectangle((0, k, W, k + 4), fill=(80, 50, 24))
        _cache["bg4"] = g
    return _cache["bg4"].copy()
def tpl4(t):
    base = bg4()
    i, lt, prev, p = slide_state(t)
    z = 1.0 + 0.08 * (lt / SEG)
    zz = 1.0
    if prev is not None: zz = 1.0 + 0.35 * (1 - ease_out(p))   # zoom punch when a new colour arrives
    c = photo_card(i, 620, 820, z * zz)
    if prev is not None and p < 0.6:                           # colour split (glitch)
        r, g, b = c.split(); s = int((1 - p / 0.6) * 18)
        c = Image.merge("RGB", (ImageChops.offset(r, s, 0), g, ImageChops.offset(b, -s, 0)))
    shadow_card(base, (50, 170, 670, 990), 20)
    put(base, c, (50, 170), 20)
    if prev is not None and p < 0.35:
        base.paste(Image.new("RGB", (W, H), (255, 255, 255)), (0, 0), Image.new("L", (W, H), int(220 * (1 - p / 0.35))))
    text(base, (50, 66), "NEW", font(SANS, 52), (255, 204, 64), "lm")
    text(base, (190, 66), SHOP.upper(), font(SANS, 26), (255, 255, 255), "lm")
    if SL[i][1]: text(base, (50, 128), SL[i][1].upper(), font(SANS, 38), (255, 255, 255), "lm", ease_out(lt / 0.3))
    tag = Image.new("RGBA", (260, 84), (0, 0, 0, 0)); td = ImageDraw.Draw(tag)
    td.rounded_rectangle((0, 0, 259, 83), 16, fill=(255, 204, 64, 255)); td.text((130, 42), PRICE, font=font(SANS, 34), fill=(20, 20, 20, 255), anchor="mm")
    tag = tag.rotate(7, expand=True, resample=Image.BICUBIC)
    base.paste(tag, (430, 892), tag)
    if t > DUR - OUTRO:
        text(base, (W / 2, 1026), "SHOP NOW", font(SANS, 50), (255, 255, 255), "mm", ease_out((t - (DUR - OUTRO)) / 0.4), 3, (0, 0, 0))
    cta(base)
    return base

def tpl5(t):
    """Bold lookbook: full photo card sliding in, big price band."""
    i, lt, prev, p = slide_state(t)
    b = Image.new("RGB", (W, H), (16, 16, 18))
    cw, ch, z = W - 60, 800, 0.94 + 0.06 * clamp(lt / SEG)
    if prev is not None: put(b, photo_card(prev, cw, ch, 1.0), (30, 120), 34)
    put(b, photo_card(i, cw, ch, z), (30 + (1 - ease_out(p)) * W, 120), 34)
    text(b, (W / 2, 62), SHOP.upper(), font(SANS, 34), (255, 255, 255), "mm")
    pill(b, (110, 945, W - 110, 1040), (255, 196, 0))
    text(b, (W / 2, 993), PRICE, font(SANS, 52), (16, 16, 18), "mm")
    cta(b)
    return b

RENDER = {1: tpl1, 2: tpl2, 3: tpl3, 4: tpl4, 5: tpl5}[TPL]

# ------------------------------------------------------------------ encode: frames -> ffmpeg (stdin) + the template's song
audio_in = []
if cfg.get("music"):
    try: fetch(cfg["music"], f"{work}/song.mp3"); audio_in = ["-i", f"{work}/song.mp3"]
    except Exception as e: print("custom music failed, template song used:", e)
if not audio_in:
    import glob, random
    own = [f for f in glob.glob(os.path.join(HERE, "music", "*")) if f.lower().endswith((".mp3", ".m4a")) and os.path.basename(f) not in ("t1.m4a", "t2.m4a", "t3.m4a", "t4.m4a")]
    local = random.choice(own) if own else os.path.join(HERE, "music", f"t{min(TPL, 4)}.m4a")
    if os.path.exists(local): audio_in = ["-i", local]
if not audio_in: audio_in = ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
out = f"{work}/{job}.mp4"
cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"] + audio_in + [
    "-map", "0:v", "-map", "1:a", "-af", f"afade=t=out:st={DUR - 1.2}:d=1.2", "-t", str(DUR),
    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
    "-c:a", "aac", "-b:a", "128k", "-shortest", out]
print("template", TPL, "slides", N, "duration", DUR, "- drawing frames ...", flush=True)
pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
for n in range(int(DUR * FPS)):
    pr.stdin.write(RENDER(n / FPS).convert("RGB").tobytes())
pr.stdin.close()
if pr.wait() != 0: sys.exit("ffmpeg failed")

print('encoding finished, uploading ...', flush=True)
# upload (legacy JWT keys also need the Authorization header; new sb_secret_ keys use apikey only)
path = f"video/{job}.mp4"
headers = {"apikey": sb_key, "Content-Type": "video/mp4", "x-upsert": "true"}
if sb_key.startswith("eyJ"): headers["Authorization"] = "Bearer " + sb_key
with open(out, "rb") as f: data = f.read()
req = urllib.request.Request(f"{sb_url}/storage/v1/object/{urllib.parse.quote(bucket)}/{path}", data=data, headers=headers, method="POST")
try:
    with urllib.request.urlopen(req, timeout=300) as r:
        print("uploaded:", r.status, path, len(data), "bytes")
except urllib.error.HTTPError as e:
    sys.exit("UPLOAD TO SUPABASE FAILED: HTTP %s %s  (check the repository secrets SUPABASE_URL / SUPABASE_KEY / SUPABASE_BUCKET and that the bucket exists)" % (e.code, e.read().decode("utf-8", "ignore")[:300]))
except Exception as e:
    sys.exit("UPLOAD TO SUPABASE FAILED: %s" % e)
