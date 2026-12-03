#!/usr/bin/env python3
"""Security scan: look for common, checkable security problems in the code and add `sec_*` findings.

This is a scan for known patterns, not a penetration test or a full audit. Every finding is a lead with
file:line, a severity and a note on what to check. NO SECRET VALUE IS EVER WRITTEN to the model or printed:
secrets are reported by type and location only.

Findings (kind -> severity):
  sec_secret            hardcoded credentials: cloud/payment/VCS keys, private keys, Supabase service-role
                        JWTs, and password/secret assignments with high-entropy values (high)
  sec_env_committed     .env files that git tracks and that hold real-looking values (high)
  sec_unauth_route      state-changing HTTP routes (POST/PUT/PATCH/DELETE) with no sign of an auth check:
                        no auth middleware, no router-level auth, nothing in the handler (medium)
  sec_open_function     serverless functions (Netlify, Supabase, edge) that never look at credentials,
                        signatures or user identity (medium; public webhooks and APIs are expected)
  sec_sql_concat        SQL built by string interpolation or concatenation instead of parameters (medium)
  sec_dangerous_call    eval, new Function, innerHTML = non-literal, exec with built strings,
                        pickle.loads, os.system, shell=True (medium)
  sec_tls_off           certificate verification switched off (high)
  sec_jwt_unverified    jwt.decode without verification, expired tokens accepted, "none" algorithm (high)
  sec_cors_open         Access-Control-Allow-Origin "*" or cors() with defaults (low)
  sec_weak_default      a secret read from the environment that falls back to a hardcoded value, such as
                        os.environ.get('SECRET_KEY') or 'dev-key' or process.env.JWT_SECRET || 'secret': if the
                        variable is missing in production, the app runs with a key anyone can read (medium)
  sec_client_exposure   secret-looking variables exposed to browser bundles (VITE_/NEXT_PUBLIC_ ...SECRET)
                        or the service-role key used in front-end files (high)
Tests and fixtures are skipped for everything except provider-format keys and private keys.

Usage:
  find_security.py MODEL.json --root REPO [-o OUT.json]
The database checks (RLS off, open policies, SECURITY DEFINER) come from find_db.py. Re-running replaces
earlier sec_* findings. Python stdlib only.
"""
import argparse
import base64
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402

TEXT_EXT = set(sc.EXTS) | {".json", ".yml", ".yaml", ".toml", ".sh", ".env", ".cfg", ".ini", ".tf", ".conf", ".properties"}
SEVERITY = {"sec_secret": "high", "sec_env_committed": "high", "sec_tls_off": "high", "sec_jwt_unverified": "high", "sec_client_exposure": "high",
            "sec_unauth_route": "medium", "sec_open_function": "medium", "sec_sql_concat": "medium", "sec_dangerous_call": "medium", "sec_cors_open": "low", "sec_weak_default": "medium"}
ORDER = list(SEVERITY)
PLACEHOLDER = re.compile(r"env\(|example|your|xxx|placeholder|changeme|change_me|dummy|sample|fake|todo|<|>|\$\{|process\.env|\{\{|%s|\.\.\.|test", re.I)
AUTH_RX = re.compile(r"auth|require\w*|protect|guard|verify|jwt|session|isadmin|admin|permission|role|apikey|api_key|passport|depends|current_user|login", re.I)
BODY_AUTH_RX = re.compile(r"auth|getuser|req\.user|session|verify|token|apikey|api_key|x-api-key|signature|webhook|isadmin|requirerole|jwt|bearer|credential|cookie|current_user|depends\(", re.I)
SECRET_NAME = r"[A-Za-z0-9_]*(?:SECRET|PASSWORD|PASSWD|TOKEN|API_?KEY|PRIVATE_?KEY|SIGNING|SALT|CREDENTIAL)[A-Za-z0-9_]*"
WEAK_DEFAULT = [
    re.compile(r"os\.(?:environ\.get|getenv)\(\s*['\"](" + SECRET_NAME + r")['\"]\s*(?:,\s*(['\"])[^'\"\s<][^'\"\s]*\2\s*\)|\)\s*or\s*(['\"])[^'\"\s<][^'\"\s]*\3)", re.I),
    re.compile(r"(?:process\.env\.(" + SECRET_NAME + r")|process\.env\[\s*['\"](" + SECRET_NAME + r")['\"]\s*\]|Deno\.env\.get\(\s*['\"](" + SECRET_NAME + r")['\"]\s*\))\s*(?:\|\||\?\?)\s*(['\"`])[^'\"`\s<][^'\"`\s]*\4", re.I),
]
SQL_WORD = re.compile(r"\b(select|insert|update|delete|from|where|values)\b", re.I)

PROVIDER_KEYS = [
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Stripe live key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{16,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{30,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
]
JWT_RX = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.(eyJ[A-Za-z0-9_-]{8,})\.[A-Za-z0-9_-]{10,}")
ASSIGN_RX = re.compile(r"""(?i)\b[\w.]*(?:secret|passw(?:or)?d|api_?key|auth_?token|private_?key|client_?secret)\w*\s*[:=]\s*['"]([^'"\s]{16,})['"]""")


def entropy(s):
    c = Counter(s)
    return -sum(n / len(s) * math.log2(n / len(s)) for n in c.values())


def stripped_or_raw(lines, i, n):
    """The call line and the next few lines (1-based i), for options passed on following lines."""
    return lines[i - 1:i - 1 + n]


def is_test(rel):
    return bool(sc.TEST_RE.search(rel)) or "/fixtures/" in rel or "/__mocks__/" in rel or rel.startswith(("fixtures/", "test/", "tests/"))


def tracked_files(root):
    try:
        r = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, text=True, errors="replace")
        if r.returncode == 0:
            return set(x for x in r.stdout.split("\0") if x)
    except FileNotFoundError:
        pass
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("sec_")]
    tracked = tracked_files(root)

    hits = defaultdict(list)  # kind -> [(file, line, detail)]

    def hit(kind, rel, line, detail):
        if len(hits[kind]) < 400:
            hits[kind].append((rel, line, detail))

    files = []
    for d, dirs, fs in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in sc.SKIP_DIRS and not x.startswith("."))
        for fn in sorted(fs):
            full = os.path.join(d, fn)
            ext = os.path.splitext(fn)[1].lower()
            if (ext in TEXT_EXT or fn.startswith(".env")) and os.path.getsize(full) <= sc.MAX_BYTES and not fn.endswith((".lock", ".min.js")) and fn != "package-lock.json":
                files.append(os.path.relpath(full, root).replace(os.sep, "/"))

    routes_in_file = {}
    for rel in files:
        fn = os.path.basename(rel)
        full = os.path.join(root, rel)
        if fn.startswith(".env") and tracked is not None and rel not in tracked:
            continue  # local, uncommitted env files are the right place for secrets; do not even read them
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        except OSError:
            continue
        lang = sc.EXTS.get(os.path.splitext(fn)[1].lower())
        lines = raw.split("\n")
        test = is_test(rel)
        is_env = fn.startswith(".env")

        # ---- secrets (provider formats and private keys apply everywhere, even tests) ----
        for i, ln in enumerate(lines, 1):
            if len(ln) > 2000:
                continue
            for name, rx in PROVIDER_KEYS:
                if rx.search(ln) and not PLACEHOLDER.search(rx.search(ln).group(0)):
                    hit("sec_secret", rel, i, name)
            if test or is_env:
                continue
            for m in JWT_RX.finditer(ln):
                try:
                    pad = m.group(1) + "=" * (-len(m.group(1)) % 4)
                    if json.loads(base64.urlsafe_b64decode(pad)).get("role") == "service_role":
                        hit("sec_secret", rel, i, "Supabase service-role key")
                except (ValueError, UnicodeDecodeError):
                    pass
            m = ASSIGN_RX.search(ln)
            name_part = ln.split("=")[0].split(":")[0].strip().lower() if m else ""
            looks_like_path = bool(m) and (m.group(1).startswith(("/", "./", "../", "http", "~")) or name_part.endswith(("path", "paths", "file", "dir", "url", "uri", "id")) or ("/" in m.group(1) and len(m.group(1)) < 40))
            if m and not looks_like_path and not PLACEHOLDER.search(m.group(1)) and entropy(m.group(1)) >= 3.5 and not ln.lstrip().startswith(("//", "#", "*")):
                hit("sec_secret", rel, i, "hardcoded password or secret assignment")

        # ---- committed env files ----
        if is_env and not re.search(r"\.(example|sample|template|dist)$", fn):
            if tracked is None or rel in tracked:
                real = [i for i, ln in enumerate(lines, 1) if re.match(r"^[A-Z0-9_]*(SECRET|KEY|PASSWORD|TOKEN|PASS)[A-Z0-9_]*\s*=\s*\S{12,}", ln.strip())
                        and not PLACEHOLDER.search(ln.split("=", 1)[1])]
                if real:
                    hit("sec_env_committed", rel, real[0], f"tracked env file with {len(real)} secret-looking value(s)")
        if lang is None or test or is_env:
            continue
        stripped = sc.strip_noise(raw, lang).split("\n")

        # ---- TLS, JWT, CORS, dangerous calls, SQL ----
        for i, ln in enumerate(lines, 1):
            if len(ln) > 2000:
                continue
            sl = stripped[i - 1] if i - 1 < len(stripped) else ""
            code = bool(sl.strip())
            if code and (re.search(r"rejectUnauthorized\s*:\s*false", ln) or re.search(r"NODE_TLS_REJECT_UNAUTHORIZED['\"]?\s*[\]=:]\s*['\"]?0", ln) or re.search(r"verify\s*=\s*False", ln)):
                hit("sec_tls_off", rel, i, "certificate verification disabled")
            if code and not rel.endswith((".tsx", ".jsx")):
                if re.search(r"\bjwt\.decode\(", ln):
                    if rel.endswith(".py"):   # PyJWT / python-jose verify by default; only a switched-off check is a problem
                        window = " ".join(stripped_or_raw(lines, i, 4))
                        if re.search(r"verify_signature['\"]?\s*[:=]\s*False|\bverify\s*=\s*False", window):
                            hit("sec_jwt_unverified", rel, i, "signature verification switched off")
                    else:   # jsonwebtoken's decode() never verifies
                        hit("sec_jwt_unverified", rel, i, "jwt.decode does not check the signature")
                if re.search(r"\bget_unverified_(?:claims|header)\(", ln):
                    hit("sec_jwt_unverified", rel, i, "reads token claims without verifying them")
                if re.search(r"ignoreExpiration\s*:\s*true", ln):
                    hit("sec_jwt_unverified", rel, i, "expired tokens are accepted")
                if re.search(r"algorithms?\s*:\s*\[?\s*['\"]none['\"]", ln, re.I):
                    hit("sec_jwt_unverified", rel, i, "'none' algorithm allowed")
            if code and not is_test(rel):
                for rx in WEAK_DEFAULT:
                    wm = rx.search(ln)
                    if wm:
                        name = next(g for g in wm.groups() if g and re.fullmatch(SECRET_NAME, g, re.I))
                        hit("sec_weak_default", rel, i, f"{name} falls back to a hardcoded value")   # the value itself is never recorded
                        break
            if re.search(r"Access-Control-Allow-Origin['\"]?\s*[:,=]\s*['\"]\*['\"]|origin\s*:\s*(['\"]\*['\"]|true)\b|\bcors\(\s*\)", ln) and not ln.lstrip().startswith(("//", "#", "*")):
                hit("sec_cors_open", rel, i, "any origin may call this")
            if code:
                if re.search(r"(?<![\w.$])eval\(|new Function\(", sl):
                    hit("sec_dangerous_call", rel, i, "eval / new Function")
                if re.search(r"\.innerHTML\s*=\s*[^'\"`\s;=]", ln) or "dangerouslySetInnerHTML" in ln:
                    hit("sec_dangerous_call", rel, i, "innerHTML / dangerouslySetInnerHTML with a non-literal")
                if re.search(r"(?<![\w.])(?:exec|execSync)\(\s*(`[^`]*\$\{|[A-Za-z_]\w*\s*\+|['\"][^'\"]*['\"]\s*\+)", ln):
                    hit("sec_dangerous_call", rel, i, "shell command built from a string")
                if lang == "py" and (re.search(r"\bos\.system\(|\bpickle\.loads?\(|subprocess\.\w+\([^)]*shell\s*=\s*True", ln) or re.search(r"\byaml\.load\((?![^)]*Loader)", ln)):
                    hit("sec_dangerous_call", rel, i, "os.system / pickle / shell=True / yaml.load without Loader")
        if lang == "js":
            for m in re.finditer(r"\.(?:query|execute|raw|unsafe)\(\s*`([^`]*)`", raw, re.S):
                if "${" in m.group(1) and SQL_WORD.search(m.group(1)):
                    hit("sec_sql_concat", rel, raw.count("\n", 0, m.start()) + 1, "SQL template with interpolation")
            for m in re.finditer(r"""\.(?:query|execute|raw|unsafe)\(\s*(['"])([^'"\n]*)\1\s*\+""", raw):
                if SQL_WORD.search(m.group(2)):
                    hit("sec_sql_concat", rel, raw.count("\n", 0, m.start()) + 1, "SQL concatenated with +")
        elif lang == "py":
            for m in re.finditer(r"""\.execute(?:many)?\(\s*(?:f(['"])([^'"\n]*)\1|(['"])([^'"\n]*)\3\s*(?:%|\.format\())""", raw):
                text = m.group(2) or m.group(4) or ""
                if SQL_WORD.search(text) and (m.group(2) is None or "{" in text):
                    hit("sec_sql_concat", rel, raw.count("\n", 0, m.start()) + 1, "SQL built with f-string / % / format")

        # ---- exposure to the browser ----
        for i, ln in enumerate(lines, 1):
            if re.search(r"\b(?:VITE|NEXT_PUBLIC|REACT_APP|PUBLIC)_[A-Z0-9_]*(?:SECRET|SERVICE_ROLE|PRIVATE_KEY|PASSWORD)[A-Z0-9_]*", ln):
                hit("sec_client_exposure", rel, i, "secret-named variable exposed to the browser bundle")
            elif re.search(r"service_role|SERVICE_ROLE_KEY", ln) and (rel.endswith((".tsx", ".jsx")) or rel.startswith(("client/", "frontend/", "public/", "app/", "pages/", "components/"))) and not ln.lstrip().startswith(("//", "*", "#")):
                hit("sec_client_exposure", rel, i, "service-role key referenced in front-end code")

        # ---- routes and functions without any sign of auth ----
        if lang in ("js", "py"):
            try:
                symbols = [s for s in sc.scan_file(full, root) if s["kind"] == "route"]
            except OSError:
                symbols = []
            router_auth_line = None
            for i, ln in enumerate(stripped, 1):
                if re.search(r"\.use\(", ln) and AUTH_RX.search(ln):
                    router_auth_line = router_auth_line or i
            for s in symbols:
                method = s["name"].split(" ", 1)[0]
                if method not in ("POST", "PUT", "PATCH", "DELETE"):
                    continue
                start, end = s["line"], s["end"]
                if lang == "js":
                    recv = re.search(r"([\w$]+)\.(?:post|put|patch|delete|all)\(", lines[start - 1])
                    if rel.endswith((".tsx", ".jsx")) or not recv or not (recv.group(1).lower().endswith("router") or recv.group(1) in ("app", "server", "routes", "route")):
                        continue  # api.post(...) and friends are HTTP client calls, not route definitions
                window = " ".join(lines[start - 1:min(start + 3, end)])
                head = re.split(r"=>|\bfunction\b|\basync\b|\bdef\b", window, maxsplit=1)[0] if lang == "js" else window
                args = head.split(",", 1)[1] if lang == "js" and "," in head else head
                body = " ".join(stripped[start - 1:end])
                if AUTH_RX.search(args) or BODY_AUTH_RX.search(body) or (router_auth_line and router_auth_line < start and lang == "js"):
                    continue
                hit("sec_unauth_route", rel, start, s["name"])
        if re.search(r"(^|/)(netlify/(edge-)?functions/(?!_)[^/]+\.(ts|js|mjs)|supabase/functions/(?!_)[^/]+/index\.(ts|js))$|^api/[^/]+\.(ts|js)$|(^|/)pages/api/[^/]+\.(ts|js)$", rel):
            if not BODY_AUTH_RX.search(raw):
                hit("sec_open_function", rel, 1, "serverless function never checks credentials, signatures or user identity")

    notes = {
        "sec_secret": "Rotate anything real, move it to environment variables or a secrets manager, and check git history: removing it from the file does not remove it from past commits.",
        "sec_env_committed": "A committed .env leaks to everyone with repository access; remove it from git, rotate the values and add it to .gitignore.",
        "sec_unauth_route": "Heuristic: the route shows no auth middleware, router-level auth or identity check in its handler. Auth may be applied where the router is mounted, which this scan cannot see.",
        "sec_open_function": "Public webhooks and APIs are expected to be open, but they should verify a signature or key. Confirm each one is meant to be public.",
        "sec_sql_concat": "Use parameterised queries ($1 / ? / named parameters). Interpolated values can allow SQL injection unless they are fixed identifiers you control.",
        "sec_dangerous_call": "Check what flows into each call. Untrusted input reaching eval, innerHTML or a shell is a code or script injection.",
        "sec_tls_off": "Disabling certificate checks allows man-in-the-middle attacks; fix the certificate instead.",
        "sec_jwt_unverified": "Decode-only tokens can be forged; use verify with a fixed algorithm and keep expiry checks on.",
        "sec_cors_open": "Fine for a truly public, credential-free API. Never combine with cookies or credentials; prefer an allow-list.",
        "sec_weak_default": "If the environment variable is missing in production, the app silently runs with a key that is in the source. Fail at startup when it is unset, and rotate the key if it was ever used for real.",
        "sec_client_exposure": "Anything in a browser bundle is public. Keep secrets and the service-role key on the server.",
    }
    summaries = {
        "sec_secret": "hardcoded credential", "sec_env_committed": "committed env file", "sec_unauth_route": "state-changing route with no visible auth check",
        "sec_open_function": "serverless function with no visible auth", "sec_sql_concat": "SQL built from strings", "sec_dangerous_call": "dangerous call",
        "sec_tls_off": "TLS verification disabled", "sec_jwt_unverified": "unverified or weak JWT handling", "sec_cors_open": "wide-open CORS", "sec_client_exposure": "secret exposed to the browser",
        "sec_weak_default": "secret with a hardcoded fallback",
    }
    findings = []
    for kind in ORDER:
        hs = hits.get(kind)
        if not hs:
            continue
        seen, uniq = set(), []
        for h in hs:
            if h[:2] not in seen:
                seen.add(h[:2])
                uniq.append(h)
        nfiles = len({h[0] for h in uniq})
        kinds = Counter(h[2] for h in uniq)
        extra = "; ".join(f"{n}× {k}" for k, n in kinds.most_common(4)) if kind not in ("sec_unauth_route",) else ", ".join(h[2] for h in uniq[:6])
        findings.append({"kind": kind, "severity": SEVERITY[kind], "score": 1.0, "elements": [], "count": len(uniq),
                         "summary": f"{len(uniq)} {summaries[kind]}{'s' if len(uniq) != 1 else ''} in {nfiles} file{'s' if nfiles != 1 else ''} ({extra})",
                         "examples": [{"file": f_, "line": l_, "detail": d_} for f_, l_, d_ in uniq[:60]],
                         "evidence": [{"file": f_, "line": l_} for f_, l_, _ in uniq[:10]], "note": notes[kind]})
    for i, f in enumerate(findings, 1):
        f["id"] = f"sec{i}"
    model["findings"] += findings
    stamp(model, "find_security", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"{len(files)} files scanned; {len(findings)} kinds of finding")
    for f in findings:
        print(f"  [{f['severity']}] {f['kind']}: {f['summary'][:230]}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
