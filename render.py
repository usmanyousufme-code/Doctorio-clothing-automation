#!/usr/bin/env python3
"""Renders the vertical product video (1080x1920) and uploads it to Supabase Storage at video/<job>.mp4"""
import base64, json, os, subprocess, sys, textwrap, urllib.request, urllib.parse

job = os.environ["JOB"]
cfg = json.loads(base64.b64decode(os.environ["PAYLOAD"]).decode("utf-8"))
sb_url = os.environ["SUPABASE_URL"].rstrip("/")
sb_key = os.environ["SUPABASE_KEY"].strip()
bucket = os.environ.get("SUPABASE_BUCKET") or "dda-media"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
work = "work"; os.makedirs(work, exist_ok=True)

def fetch(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        f.write(r.read())

images = []
for i, u in enumerate(cfg.get("images", [])[:8]):
    p = f"{work}/img{i}.jpg"
    try:
        fetch(u, p); images.append(p)
    except Exception as e:
        print("image failed:", u, e)
if not images:
    sys.exit("no picture could be downloaded")

def write(name, text):
    p = f"{work}/{name}.txt"
    with open(p, "w", encoding="utf-8") as f: f.write(text if text.strip() else " ")
    return p

t1 = write("t1", "\n".join(textwrap.wrap(cfg.get("title", ""), 26)))
t2 = write("t2", f'{cfg.get("price", "")}  |  Shop now')
t3 = write("t3", "\n".join([x for x in (cfg.get("sizes", ""), cfg.get("colors", "")) if x]))
t4 = write("t4", cfg.get("link", ""))

sec = max(1.5, float(cfg.get("sec", 2.5)))
inputs = []; chain = ""; labels = ""
for i, f in enumerate(images):
    inputs += ["-loop", "1", "-t", str(sec), "-i", f]
    chain += f"[{i}:v]scale=1080:1500:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:120:color=black,setsar=1,fps=30,format=yuv420p[v{i}];"
    labels += f"[v{i}]"
n = len(images); total = n * sec
chain += labels + f"concat=n={n}:v=1:a=0[c];"
chain += (f"[c]drawbox=x=0:y=ih-560:w=iw:h=560:color=black@0.62:t=fill,"
          f"drawtext=fontfile={FONT}:textfile={t1}:fontsize=54:fontcolor=white:line_spacing=8:x=(w-text_w)/2:y=h-535,"
          f"drawtext=fontfile={FONT}:textfile={t2}:fontsize=64:fontcolor=#FFCC40:x=(w-text_w)/2:y=h-395,"
          f"drawtext=fontfile={FONT}:textfile={t3}:fontsize=38:fontcolor=white:line_spacing=10:x=(w-text_w)/2:y=h-290,"
          f"drawtext=fontfile={FONT}:textfile={t4}:fontsize=34:fontcolor=#9BD1FF:x=(w-text_w)/2:y=h-110[out]")

cmd = ["ffmpeg", "-y"] + inputs
audio_args = []
music = cfg.get("music", "")
if music:
    try:
        fetch(music, f"{work}/music.mp3")
        cmd += ["-stream_loop", "-1", "-i", f"{work}/music.mp3"]
        audio_args = ["-map", f"{n}:a", "-c:a", "aac", "-b:a", "128k", "-af", f"afade=t_out:st={max(0, total - 1)}:d=1", "-shortest"]
    except Exception as e:
        print("music failed, rendering without music:", e)
out = f"{work}/{job}.mp4"
cmd += ["-filter_complex", chain, "-map", "[out]"] + audio_args + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-r", "30", out]
print("running ffmpeg")
subprocess.run(cmd, check=True)

# upload (legacy JWT keys also need the Authorization header; new sb_secret_ keys use apikey only)
path = f"video/{job}.mp4"
headers = {"apikey": sb_key, "Content-Type": "video/mp4", "x-upsert": "true"}
if sb_key.startswith("eyJ"): headers["Authorization"] = "Bearer " + sb_key
with open(out, "rb") as f: data = f.read()
req = urllib.request.Request(f"{sb_url}/storage/v1/object/{urllib.parse.quote(bucket)}/{path}", data=data, headers=headers, method="POST")
with urllib.request.urlopen(req, timeout=300) as r:
    print("uploaded:", r.status, path)
