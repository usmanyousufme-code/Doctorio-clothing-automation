"""Tiny Supabase Storage helper shared by render.py and render_simple.py."""
import os, urllib.error, urllib.parse, urllib.request

def upload(data, remote_path, content_type):
    """POST bytes to Supabase Storage (bucket from the repository secrets). Returns '' on success, else the reason."""
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_KEY", "").strip()
    bucket = os.environ.get("SUPABASE_BUCKET", "").strip() or "dda-media"
    if not url or not key:
        return "the repository secret SUPABASE_URL or SUPABASE_KEY is empty or missing"
    headers = {"apikey": key, "Content-Type": content_type, "x-upsert": "true"}
    if key.startswith("eyJ"): headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request("%s/storage/v1/object/%s/%s" % (url, urllib.parse.quote(bucket), remote_path), data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return "" if 200 <= r.status < 300 else "HTTP %s" % r.status
    except urllib.error.HTTPError as e:
        return "HTTP %s %s" % (e.code, e.read().decode("utf-8", "ignore")[:300])
    except Exception as e:
        return str(e)
