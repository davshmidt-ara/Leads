"""Inbound lead capture (landing page + form/JSON endpoint) and a token-protected dashboard.

  GET  /            landing page built from business.json -> "landing"
  POST /lead        form-encoded or JSON; honeypot field "website_url" must stay empty
  GET  /admin?token dashboard (requires LEADGEN_ADMIN_TOKEN; disabled if unset)
  POST /admin/status  update a lead's status
UTM params on the landing URL are stored in the lead's notes so you can see which ad/channel worked.
"""
import hmac
import html
import json
import os
import re
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, outreach, scoring
from .db import STATUSES, Store, display_name

e = html.escape
MAX_BODY = 20_000
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
RATE = (5, 600)  # max form posts per IP per window (seconds)


def page(title, body):
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{e(title)}</title><style>body{{font:16px/1.5 system-ui;max-width:60rem;margin:2rem auto;padding:0 1rem}}"
            f"input,textarea,select,button{{font:inherit;padding:.5rem;margin:.25rem 0;width:100%;box-sizing:border-box}}"
            f"table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border-bottom:1px solid #ddd;padding:.3rem;text-align:left;vertical-align:top}}"
            f"button{{cursor:pointer}}.hot{{color:#b00020;font-weight:700}}pre{{white-space:pre-wrap;font-size:13px}}form{{max-width:36rem}}td select{{min-width:9.5rem}}.warm{{color:#b26a00}}</style>{body}")


def landing_html(cfg, utm):
    l = cfg["landing"]
    bullets = "".join(f"<li>{e(b)}</li>" for b in l.get("bullets", []))
    hidden = "".join(f"<input type=hidden name='{e(k)}' value='{e(v)}'>" for k, v in utm.items())
    return page(cfg["name"], f"""<h1>{e(l.get('headline', cfg['name']))}</h1><p>{e(l.get('subhead', cfg['offer']['summary']))}</p>
<ul>{bullets}</ul><form method=post action=/lead>{hidden}
<input name=name placeholder='Your name' required><input name=email type=email placeholder='Email' required>
<input name=phone placeholder='Phone (optional)'><input name=company placeholder='Company (optional)'>
<textarea name=message placeholder='What are you looking for?'></textarea>
<input name=website_url style='display:none' tabindex=-1 autocomplete=off>
<button>{e(l.get('button', 'Get in touch'))}</button>
<small>{e(l.get('consent', 'By submitting you agree to be contacted about this request.'))}</small></form>""")


def make_handler(slug, open_app=False, home="landing"):
    """open_app: serve the interactive app without a password (own computer only).
    home: what "/" shows - the public "landing" page or the "app"."""
    from .app import PAGE, ApiError, App
    cfg = config.load(slug)
    app = App(slug)
    store_path = config.db_path(slug)
    token = os.environ.get("LEADGEN_ADMIN_TOKEN", "")
    hits = {}

    def limited(ip):
        now = time.time()
        recent = [t for t in hits.get(ip, []) if now - t < RATE[1]]
        hits[ip] = recent + [now]
        return len(recent) >= RATE[0]

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def _authed(self, qs, form=None):
            if not token:
                return False
            given = (qs.get("token") or (form or {}).get("token") or [""])[0]
            return hmac.compare_digest(given, token)

        def _app_ok(self, qs):
            if open_app:
                return True
            given = self.headers.get("X-Token") or (qs.get("token") or [""])[0]
            return bool(token) and hmac.compare_digest(given, token)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, default=str), "application/json")

        def _api(self, method, name, qs):
            if not self._app_ok(qs):
                return self._json(403, {"error": "Not allowed. Open the app with its ?token= link."})
            try:
                if method == "GET" and name == "export.csv":
                    return self._send(200, app.export_csv(qs), "text/csv; charset=utf-8",
                                      [("Content-Disposition", f'attachment; filename="{slug}-leads.csv"')])
                table = App.GET if method == "GET" else App.POST
                if name not in table:
                    return self._json(404, {"error": "Unknown action."})
                if method == "POST":
                    if self.headers.get("X-Leadgen") != "1":      # blocks cross-site form posts
                        return self._json(403, {"error": "Not allowed."})
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > (6_000_000 if name == "import" else 200_000):
                        return self._json(413, {"error": "Too large."})
                    arg = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                    if not isinstance(arg, dict):
                        raise ApiError("Bad request.")
                else:
                    arg = qs
                return self._json(200, table[name](app, arg))
            except ApiError as ex:
                return self._json(ex.code, {"error": str(ex)})
            except (ValueError, OSError) as ex:
                return self._json(400, {"error": str(ex)})

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                return None
            raw = self.rfile.read(n).decode("utf-8", "replace")
            if "json" in (self.headers.get("Content-Type") or ""):
                return {k: [str(v)] for k, v in json.loads(raw or "{}").items()}
            return urllib.parse.parse_qs(raw)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(u.query)
            if u.path.startswith("/api/"):
                return self._api("GET", u.path[5:], qs)
            if u.path == "/app" or (u.path == "/" and home == "app"):
                if not self._app_ok(qs):
                    return self._send(403, "Forbidden (open the app with its ?token= link)")
                return self._send(200, PAGE, headers=[("Cache-Control", "no-store")])
            if u.path in ("/", "/landing"):
                utm = {k: v[0][:100] for k, v in qs.items() if k.startswith("utm_")}
                return self._send(200, landing_html(cfg, utm))
            if u.path == "/admin":
                if not self._authed(qs):
                    return self._send(403, "Forbidden (set LEADGEN_ADMIN_TOKEN and pass ?token=)")
                return self._send(200, self._dashboard())
            self._send(404, "Not found")

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            if u.path.startswith("/api/"):
                return self._api("POST", u.path[5:], urllib.parse.parse_qs(u.query))
            try:
                form = self._body()
            except ValueError:
                return self._send(400, "Bad request")
            if form is None:
                return self._send(413, "Too large")
            g = lambda k: (form.get(k) or [""])[0].strip()
            if u.path == "/lead":
                if g("website_url"):  # honeypot tripped
                    return self._send(200, page("Thanks", "<h1>Thanks!</h1>"))
                if limited(self.client_address[0]):
                    return self._send(429, page("Slow down", "<p>Too many submissions. Please try again later.</p>"))
                if not EMAIL_RE.match(g("email")) or not g("name"):
                    return self._send(400, page("Error", "<p>Name and a valid email are required.</p>"))
                utm = ", ".join(f"{k}={g(k)}" for k in form if k.startswith("utm_"))
                store = Store(store_path)
                store.add("inbound", {"name": g("name")[:200], "email": g("email")[:200],
                                      "phone": g("phone")[:50], "company": g("company")[:200],
                                      "signal": g("message")[:1000], "notes": utm[:300]})
                scoring.score_all(store, cfg)
                store.conn.close()
                return self._send(200, page("Thanks", f"<h1>{e(cfg['landing'].get('thanks', 'Thanks - we will be in touch.'))}</h1>"))
            if u.path == "/admin/status":
                if not self._authed({}, form):
                    return self._send(403, "Forbidden")
                if g("status") in STATUSES and g("id").isdigit():
                    st = Store(store_path)
                    st.mark(int(g("id")), g("status"))
                    st.conn.close()
                return self._send(303, "", headers=[("Location", f"/admin?token={urllib.parse.quote(token)}")])
            self._send(404, "Not found")

        def _dashboard(self):
            store = Store(store_path)
            st = store.stats()
            rows = ""
            for l in store.all(limit=300):
                opts = "".join(f"<option{' selected' if s == l['status'] else ''}>{s}</option>" for s in STATUSES)
                t = scoring.tier(l["score"], cfg)
                who = e(display_name(l))
                link = f"<a href='{e(l['url'])}' rel=noreferrer>{who}</a>" if (l["url"] or "").startswith("http") else who
                due = " <b>follow-up due</b>" if outreach.is_due(l, cfg) else ""
                draft = (f"<details><summary>draft</summary><pre>{e(l['draft'])}</pre></details>" if l["draft"] else "")
                rows += (f"<tr><td class={t}>{l['score']}</td><td>{link}<br><small>{e(l['title'] or '')} {e(l['segment'] or '')}</small>{draft}</td>"
                         f"<td>{e(l['email'] or '')}<br>{e(l['phone'] or '')}</td><td>{e(l['source'])}</td>"
                         f"<td><small>{e((l['signal'] or '')[:120])}</small></td>"
                         f"<td><form method=post action=/admin/status><input type=hidden name=token value='{e(token)}'>"
                         f"<input type=hidden name=id value={l['id']}><select name=status onchange=this.form.submit()>{opts}</select></form>"
                         f"<small>touches: {l['touches']}{due}</small></td></tr>")
            funnel = "".join(f"<tr><td>{e(str(r['grp']))}<td>{r['leads']}<td>{r['contacted']}<td>{r['replied']}<td>{r['won']}<td>{r['reply_rate']}</tr>"
                             for r in store.report("source"))
            store.conn.close()
            return page(f"{cfg['name']} leads",
                        f"<h1>{e(cfg['name'])} - {st['total']} leads</h1>"
                        f"<table><tr><th>Source<th>Leads<th>Contacted<th>Replied<th>Won<th>Reply rate</tr>{funnel}</table><br>"
                        f"<table><tr><th>Score<th>Lead<th>Contact<th>Source<th>Signal<th>Status</tr>{rows}</table>")

        def log_message(self, *a):
            pass

    return H


def serve(slug, host="127.0.0.1", port=8000, open_app=False, home="landing"):
    token = os.environ.get("LEADGEN_ADMIN_TOKEN", "")
    if open_app and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("The app without a password only runs on 127.0.0.1. Set LEADGEN_ADMIN_TOKEN to expose it.")
    base = f"http://{host}:{port}"
    if home == "app":
        print(f"Lead Finder for {slug}: {base}/" + ("" if open_app else f"?token={token}"))
        print(f"Public landing page: {base}/landing")
    else:
        print(f"Landing page: {base}/   App: {base}/app?token=...   Dashboard: {base}/admin?token=...  "
              f"({'enabled' if token else 'disabled - set LEADGEN_ADMIN_TOKEN'})")
    ThreadingHTTPServer((host, port), make_handler(slug, open_app, home)).serve_forever()
