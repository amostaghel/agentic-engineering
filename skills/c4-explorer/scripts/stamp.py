"""Record when an analysis step ran (shared by the generate_/pin_/find_ scripts).

Writes into the model:
  analysis.layers[NAME].at   ISO-8601 time with UTC offset when that step last ran
  analysis.at                the latest of those (what the viewer shows)
  analysis.commit            short git HEAD of the repo that was analyzed (null outside git)
  analysis.dirty             true when the working tree had uncommitted changes at that moment
Python stdlib only.
"""
import datetime
import subprocess


def _git(root, *args):
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, errors="replace", timeout=30)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def stamp(model, layer, root):
    now = datetime.datetime.now(datetime.timezone.utc).astimezone().replace(microsecond=0).isoformat()
    a = model.setdefault("analysis", {})
    a.setdefault("layers", {})[layer] = {"at": now}
    a["at"] = max(v["at"] for v in a["layers"].values())
    sha = _git(root, "rev-parse", "--short=9", "HEAD")
    a["commit"] = sha
    a["dirty"] = bool(_git(root, "status", "--porcelain")) if sha else False
    return a
