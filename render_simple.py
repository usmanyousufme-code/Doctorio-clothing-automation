#!/usr/bin/env python3
"""Fallback: a plain vertical slideshow made with ffmpeg only (no Pillow, no animated templates).
Used automatically when the animated template render fails, so a video is always produced."""
import base64, json, os, shutil, subprocess, sys, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dda_upload

job = os.environ["JOB"]
cfg = json.loads(base64.b64decode(os.environ["PAYLOAD"]).decode("utf-8"))
HERE = os.path.dirname(os.path.abspath(__file__)); work = "work"; os.makedirs(work, exist_ok=True)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

files = []
for i, u in enumerate(cfg.get("images", [])[:6]):
    p = "%s/simple%d.img" % (work, i)
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(p, "wb") as f: f.write(r.read())
        files.append(p)
    except Exception as e:
        print("simple: image failed:", u, e)
if not files: sys.exit("no picture could be downloaded (simple video)")
if not shutil.which("ffmpeg"): sys.exit("ffmpeg is not installed on the GitHub runner")

sec = 3.0; n = len(files); cmd = ["ffmpeg", "-y"]; chain = ""; labels = ""
for i, f in enumerate(files):
    cmd += ["-loop", "1", "-t", str(sec), "-i", f]
    chain += "[%d:v]scale=720:1000:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:90:color=black,setsar=1,fps=30,format=yuv420p[v%d];" % (i, i)
    labels += "[v%d]" % i
chain += labels + "concat=n=%d:v=1:a=0[c];" % n
if os.path.exists(FONT):
    price = "Rs " + str(cfg.get("price_num", "")).replace("Rs", "").strip()
    open(work + "/s1.txt", "w", encoding="utf-8").write(price)
    open(work + "/s2.txt", "w", encoding="utf-8").write("BUY NOW  |  CHECK BIO FOR LINK")
    chain += ("[c]drawtext=fontfile=%s:textfile=%s/s1.txt:fontsize=52:fontcolor=#FFCC40:x=(w-text_w)/2:y=1110,"
              "drawtext=fontfile=%s:textfile=%s/s2.txt:fontsize=34:fontcolor=white:x=(w-text_w)/2:y=1190[out]") % (FONT, work, FONT, work)
else:
    chain += "[c]null[out]"
audio = []
music = os.path.join(HERE, "music", "t%s.m4a" % (cfg.get("tpl", 1) if str(cfg.get("tpl", 1)) in "1234" else 1))
if os.path.exists(music):
    cmd += ["-stream_loop", "-1", "-i", music]
    audio = ["-map", "%d:a" % n, "-c:a", "aac", "-b:a", "128k", "-shortest"]
out = "%s/%s.mp4" % (work, job)
cmd += ["-filter_complex", chain, "-map", "[out]"] + audio + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-r", "30", out]
subprocess.run(cmd, check=True)
why = dda_upload.upload(open(out, "rb").read(), "video/%s.mp4" % job, "video/mp4")
if why: sys.exit("UPLOAD TO SUPABASE FAILED: " + why)
print("simple video uploaded", flush=True)
