#!/usr/bin/env python3
"""Entry point of the GitHub job.
1. runs render_core.py (the animated templates);
2. if that fails for any reason, makes a plain slideshow instead (render_simple.py), so a video always exists;
3. writes what went wrong to Supabase (video/<job>.error.txt or video/<job>.warn.txt) so the WordPress plugin can show it
   in its Log and email, without anybody having to open GitHub."""
import os, runpy, sys, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dda_upload

JOB = os.environ.get("JOB", "job")

def run(name):
    """Returns '' when the script finished, else the reason."""
    try:
        runpy.run_path(os.path.join(HERE, name), run_name="__main__")
        return ""
    except SystemExit as e:
        return "" if e.code in (0, None) else str(e.code)
    except BaseException:
        return traceback.format_exc()[-1800:]

def note(kind, text):
    print("%s: %s" % (kind.upper(), text), flush=True)
    why = dda_upload.upload(text.encode("utf-8"), "video/%s.%s.txt" % (JOB, kind), "text/plain; charset=utf-8")
    if why: print("(could not store the %s note in Supabase: %s)" % (kind, why), flush=True)

core_err = run("render_core.py")
if not core_err:
    sys.exit(0)
print("TEMPLATE RENDER FAILED:\n" + core_err, flush=True)
simple_err = run("render_simple.py")
if not simple_err:
    note("warn", "The animated template could not be rendered, a plain slideshow was used instead. Reason: " + core_err)
    sys.exit(0)
note("error", "Template render failed: " + core_err + "\n\nPlain slideshow failed too: " + simple_err)
sys.exit(1)
