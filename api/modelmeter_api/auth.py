"""Session auth for the site. Enabled iff MM_USERS is set ("user:pass,user2:pw2").

The runner's ingest endpoints (POST runs/comments) are exempt: they carry their
own Bearer key. Everything the browser sees sits behind a signed-cookie login.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

COOKIE = "mm_session"
SESSION_DAYS = 7

USERS = {}
for _pair in os.environ.get("MM_USERS", "").split(","):
    if ":" in _pair:
        _u, _p = _pair.split(":", 1)
        USERS[_u.strip()] = _p.strip()
SECRET = os.environ.get("MM_AUTH_SECRET", "").encode()

_attempts: dict[str, tuple[int, float]] = {}
_lock = threading.Lock()
MAX_FAILS = 10
LOCKOUT_S = 300

RUNS_POST = re.compile(r"^/api/v1/runs$")
COMMENTS = re.compile(r"^/api/v1/runs/\d+/comments(/\d+)?$")


def _sign(body: bytes) -> str:
    return hmac.new(SECRET, body, hashlib.sha256).hexdigest()


def make_token(user: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps(
        {"u": user, "exp": time.time() + SESSION_DAYS * 86400}
    ).encode())
    return body.decode() + "." + _sign(body)


def check_token(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(body.encode())):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body.encode()))
    except Exception:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return data.get("u") if data.get("u") in USERS else None


def safe_next(n: str | None) -> str:
    if n and n.startswith("/") and not n.startswith("//") and "\\" not in n:
        return n
    return "/"


LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in: ModelMeter</title>
<style>
body {{ font: 15px/1.5 system-ui, sans-serif; background:#101418; color:#e8e4dc;
  display:grid; place-items:center; min-height:100vh; margin:0 }}
main {{ width:min(340px, 90vw) }}
h1 {{ font-size:1.2rem; display:flex; gap:.45rem; align-items:center }}
h1 svg {{ color:#f5a623 }}
p {{ color:#98a2ab; font-size:.9rem }}
label {{ display:block; margin:.7rem 0 .2rem; font-size:.8rem; color:#98a2ab }}
input {{ width:100%; padding:.55rem .6rem; background:#151b21; color:#e8e4dc;
  border:1px solid #242d36; border-radius:3px; font:.95rem monospace }}
button {{ margin-top:1.1rem; width:100%; padding:.6rem; background:#f5a623;
  color:#101418; border:0; border-radius:3px; font:600 .95rem system-ui;
  cursor:pointer }}
button:hover {{ filter:brightness(1.08) }}
:focus-visible {{ outline:2px solid #f5a623; outline-offset:2px }}
.err {{ color:#e5484d; font-size:.85rem; margin-top:.8rem }}
</style></head><body><main>
<h1><svg width="22" height="22" viewBox="0 0 32 32" aria-hidden="true"><path
 d="M6 22 L12 12 L18 19 L26 8" stroke="currentColor" stroke-width="3.5"
 fill="none"/></svg>ModelMeter</h1>
<p>The benchmark registry is private for now. Sign in to browse it.</p>
<form method="post" action="/login">
  <label for="u">username</label>
  <input id="u" name="username" autocomplete="username" required>
  <label for="p">password</label>
  <input id="p" name="password" type="password" autocomplete="current-password" required>
  <input type="hidden" name="next" value="{next}">
  <button type="submit">Sign in</button>
</form>
{error}</main></body></html>"""


def install(app: FastAPI) -> None:
    if not USERS:
        return
    if not SECRET:
        raise RuntimeError("MM_USERS is set but MM_AUTH_SECRET is empty")

    def allow_public(path: str, method: str) -> bool:
        if path in ("/login", "/logout", "/healthz", "/install.sh"):
            return True
        if method == "POST" and RUNS_POST.match(path):
            return True          # modelmeter push
        if method in ("POST", "DELETE") and COMMENTS.match(path):
            return True          # modelmeter comment
        return False

    def blocked_ip(ip: str) -> bool:
        with _lock:
            count, until = _attempts.get(ip, (0, 0))
            return time.time() < until

    def fail_ip(ip: str):
        with _lock:
            count, until = _attempts.get(ip, (0, 0))
            count += 1
            _attempts[ip] = (count, time.time() + LOCKOUT_S if count >= MAX_FAILS else until)

    def clear_ip(ip: str):
        with _lock:
            _attempts.pop(ip, None)

    @app.middleware("http")
    async def gate(request: Request, call_next):
        # always resolve session user when present (public-exempt endpoints
        # like the comment POST still want to know who the browser operator is)
        request.state.user = check_token(request.cookies.get(COOKIE))
        if allow_public(request.url.path, request.method):
            return await call_next(request)
        user = check_token(request.cookies.get(COOKIE))
        if user:
            request.state.user = user
            return await call_next(request)
        accept = request.headers.get("accept", "")
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "login required"}, status_code=401)
        nxt = quote(request.url.path + ("?" + request.url.query if request.url.query else ""))
        return RedirectResponse(f"/login?next={nxt}", status_code=302)

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    def login_form(request: Request, next: str = "/"):
        return LOGIN_PAGE.format(next=safe_next(next), error="")

    @app.post("/login", include_in_schema=False)
    async def login_post(request: Request):
        raw = (await request.body()).decode(errors="replace")
        form = {k: v[0] for k, v in parse_qs(raw).items()}
        nxt = safe_next(form.get("next"))
        ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
              or request.client.host if request.client else "?")
        if blocked_ip(ip):
            return HTMLResponse(LOGIN_PAGE.format(
                next=nxt, error='<p class="err">Too many failed attempts. '
                "Wait a few minutes.</p>"), status_code=429)
        u, p = form.get("username", ""), form.get("password", "")
        if u in USERS and hmac.compare_digest(USERS[u], p):
            clear_ip(ip)
            resp = RedirectResponse(nxt, status_code=303)
            secure = request.headers.get("x-forwarded-proto", "") == "https"
            resp.set_cookie(COOKIE, make_token(u), max_age=SESSION_DAYS * 86400,
                            httponly=True, samesite="lax", secure=secure, path="/")
            return resp
        fail_ip(ip)
        return HTMLResponse(LOGIN_PAGE.format(
            next=nxt, error='<p class="err">Wrong username or password.</p>'),
            status_code=401)

    @app.get("/logout", include_in_schema=False)
    def logout():
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE, path="/")
        return resp
