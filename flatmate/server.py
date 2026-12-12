#!/usr/bin/env python3
"""FlatMate - flatmate matching app. Zero dependencies (Python 3.9+ standard library only).

Run:  python server.py        then open http://localhost:8000
"""
import hashlib, hmac, json, logging, os, re, secrets, shutil, sqlite3, sys, threading, time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("FM_DB", os.path.join(BASE, "flatmate.db"))
PBKDF2_ITER = int(os.environ.get("FM_PBKDF2_ITER", "200000"))
SESSION_HOURS = 24 * 7
GUEST_HOURS = 24
MAX_BODY = 64 * 1024
VERSION = "2.0.0"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    handlers=[logging.StreamHandler(), logging.FileHandler(os.path.join(BASE, "app.log"))])
log = logging.getLogger("flatmate")

# Bengaluru areas: lat, lng (used by the map and by the matching distance score)
AREAS = {
    "Koramangala": (12.9352, 77.6245), "Indiranagar": (12.9784, 77.6408),
    "HSR Layout": (12.9116, 77.6474), "BTM Layout": (12.9166, 77.6101),
    "Jayanagar": (12.9308, 77.5838), "JP Nagar": (12.9063, 77.5857),
    "Bellandur": (12.9304, 77.6784), "Marathahalli": (12.9569, 77.7011),
    "Whitefield": (12.9698, 77.7500), "Electronic City": (12.8452, 77.6602),
}
CLEAN = {"daily": 2, "weekly": 1, "rarely": 0}
SMOKE = {"no": 0, "outside": 1, "yes": 2}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  salt TEXT NOT NULL, pw_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('seeker','host','admin')),
  is_guest INTEGER DEFAULT 0, expires_at TEXT, verified INTEGER DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  age INTEGER, gender TEXT, occupation TEXT, bio TEXT, budget_min INTEGER, budget_max INTEGER,
  area TEXT, sleep_hour INTEGER, cleaning TEXT, smoking TEXT, pets INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS listings(
  id INTEGER PRIMARY KEY, host_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, area TEXT NOT NULL, rent INTEGER NOT NULL, description TEXT,
  lat REAL, lng REAL, active INTEGER DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, from_id INTEGER NOT NULL, to_id INTEGER NOT NULL, body TEXT NOT NULL,
  created_at TEXT NOT NULL, read INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_msg_pair ON messages(from_id, to_id);
CREATE TABLE IF NOT EXISTS meetings(
  id INTEGER PRIMARY KEY, from_id INTEGER NOT NULL, to_id INTEGER NOT NULL, when_text TEXT NOT NULL,
  place TEXT NOT NULL, status TEXT DEFAULT 'pending', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS verifications(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, id_type TEXT NOT NULL, id_last4 TEXT NOT NULL,
  status TEXT DEFAULT 'pending', note TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at TEXT, user_id INTEGER, action TEXT, detail TEXT);
"""

def now(): return datetime.now(timezone.utc)
def iso(dt): return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

_db_lock = threading.Lock()
def db():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c

from contextlib import contextmanager
@contextmanager
def tx():
    """One request = one transaction: commit on success, roll back on error, always close."""
    c = db()
    try:
        yield c; c.commit()
    except Exception:
        c.rollback(); raise
    finally:
        c.close()

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), PBKDF2_ITER).hex()
    return salt, h

def audit(c, uid, action, detail=""):
    c.execute("INSERT INTO audit(at,user_id,action,detail) VALUES(?,?,?,?)", (iso(now()), uid, action, detail[:300]))

class ApiError(Exception):
    def __init__(self, code, msg): self.code, self.msg = code, msg

# ---------- validation ----------
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
def clean_str(v, field, maxlen=200, required=False):
    v = ("" if v is None else str(v)).strip()
    if required and not v: raise ApiError(400, f"{field} is required")
    if len(v) > maxlen: raise ApiError(400, f"{field} too long (max {maxlen})")
    return v
def clean_int(v, field, lo, hi, default=None):
    if v in (None, ""):
        if default is None: raise ApiError(400, f"{field} is required")
        return default
    try: n = int(v)
    except (TypeError, ValueError): raise ApiError(400, f"{field} must be a number")
    if not lo <= n <= hi: raise ApiError(400, f"{field} must be between {lo} and {hi}")
    return n

# ---------- matching ----------
def km(a, b):
    import math
    (la1, lo1), (la2, lo2) = a, b
    p = math.pi / 180
    x = math.sin((la2-la1)*p/2)**2 + math.cos(la1*p)*math.cos(la2*p)*math.sin((lo2-lo1)*p/2)**2
    return 12742 * math.asin(math.sqrt(x))

def match_score(a, b):
    """0-100 lifestyle compatibility between two profile dicts, with a per-factor breakdown."""
    if not a or not b: return 0, {}
    f = {}
    # budget overlap (30)
    lo, hi = max(a["budget_min"], b["budget_min"]), min(a["budget_max"], b["budget_max"])
    if hi >= lo:
        span = max(1, min(a["budget_max"]-a["budget_min"], b["budget_max"]-b["budget_min"]))
        f["budget"] = round(30 * min(1, 0.6 + 0.4 * (hi-lo) / span))
    else:
        gap = lo - hi
        f["budget"] = max(0, round(30 * (1 - gap / 10000)) - 12)
    # area (20)
    if a["area"] == b["area"]: f["area"] = 20
    elif a["area"] in AREAS and b["area"] in AREAS:
        f["area"] = max(0, round(20 * (1 - km(AREAS[a["area"]], AREAS[b["area"]]) / 12)))
    else: f["area"] = 0
    # sleep (20): circular hour difference
    d = abs(a["sleep_hour"] - b["sleep_hour"]); d = min(d, 24 - d)
    f["sleep"] = max(0, round(20 * (1 - d / 4)))
    # cleaning (15)
    f["cleaning"] = max(0, 15 - 7 * abs(CLEAN.get(a["cleaning"], 1) - CLEAN.get(b["cleaning"], 1)))
    # smoking (10)
    f["smoking"] = max(0, 10 - 5 * abs(SMOKE.get(a["smoking"], 0) - SMOKE.get(b["smoking"], 0)))
    if {a["smoking"], b["smoking"]} == {"no", "yes"}: f["smoking"] = 0
    # pets (5)
    f["pets"] = 5 if a["pets"] == b["pets"] else 2
    return min(100, sum(f.values())), f

def profile_of(c, uid):
    r = c.execute("SELECT * FROM profiles WHERE user_id=?", (uid,)).fetchone()
    return dict(r) if r else None

def public_user(c, u, me_profile=None):
    p = profile_of(c, u["id"])
    out = {"id": u["id"], "name": u["name"], "role": u["role"], "verified": u["verified"] == 2,
           "is_guest": bool(u["is_guest"]), "profile": p}
    if me_profile and p:
        out["score"], out["breakdown"] = match_score(me_profile, p)
    if u["role"] == "host":
        out["listings"] = [dict(r) for r in c.execute(
            "SELECT id,title,area,rent,description,lat,lng FROM listings WHERE host_id=? AND active=1", (u["id"],))]
    return out

# ---------- core operations ----------
def create_user(c, email, name, password, role, guest=False, expires=None, verified=0):
    salt, h = hash_pw(password)
    cur = c.execute("INSERT INTO users(email,name,salt,pw_hash,role,is_guest,expires_at,verified,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (email, name, salt, h, role, int(guest), expires, verified, iso(now())))
    return cur.lastrowid

def default_profile(c, uid, **kw):
    d = dict(age=25, gender="", occupation="", bio="", budget_min=10000, budget_max=20000, area="Koramangala",
             sleep_hour=23, cleaning="weekly", smoking="no", pets=0); d.update(kw)
    c.execute("""INSERT OR REPLACE INTO profiles(user_id,age,gender,occupation,bio,budget_min,budget_max,area,sleep_hour,cleaning,smoking,pets)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (uid, d["age"], d["gender"], d["occupation"], d["bio"], d["budget_min"],
                 d["budget_max"], d["area"], d["sleep_hour"], d["cleaning"], d["smoking"], d["pets"]))

def new_session(c, uid, hours=SESSION_HOURS):
    t = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(?,?,?)", (t, uid, iso(now() + timedelta(hours=hours))))
    return t

def cleanup(c):
    """Maintenance: delete expired sessions and expired guest accounts (cascades to profile/listings)."""
    t = iso(now())
    s = c.execute("DELETE FROM sessions WHERE expires_at < ?", (t,)).rowcount
    ids = [r[0] for r in c.execute("SELECT id FROM users WHERE is_guest=1 AND expires_at < ?", (t,))]
    for i in ids:
        c.execute("DELETE FROM messages WHERE from_id=? OR to_id=?", (i, i))
        c.execute("DELETE FROM meetings WHERE from_id=? OR to_id=?", (i, i))
        c.execute("DELETE FROM verifications WHERE user_id=?", (i,))
        c.execute("DELETE FROM users WHERE id=?", (i,))
    c.execute("DELETE FROM audit WHERE at < ?", (iso(now() - timedelta(days=90)),))
    return {"sessions_removed": s, "guests_removed": len(ids)}

_fail = {}
def check_rate(key):
    t = time.time(); _fail[key] = [x for x in _fail.get(key, []) if t - x < 300]
    if len(_fail[key]) >= 5: raise ApiError(429, "Too many failed attempts. Try again in 5 minutes.")
def note_fail(key): _fail.setdefault(key, []).append(time.time())

def seed(c):
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0]: return
    pw = "Demo@1234"
    admin = create_user(c, "admin@flatmate.app", "Admin", "Admin@1234", "admin", verified=2)
    people = [
     ("kabir@demo.in", "Kabir", "seeker", dict(age=24, gender="M", occupation="Product designer", bio="Parties at 2 AM, dishes never. Kidding - mostly.", budget_min=15000, budget_max=20000, area="Koramangala", sleep_hour=2, cleaning="rarely", smoking="no", pets=0), 2),
     ("ananya@demo.in", "Ananya", "seeker", dict(age=26, gender="F", occupation="Software engineer", bio="Early sleeper, cleans every day, loves cooking.", budget_min=14000, budget_max=22000, area="Koramangala", sleep_hour=23, cleaning="daily", smoking="no", pets=1), 2),
     ("rohan@demo.in", "Rohan", "seeker", dict(age=27, gender="M", occupation="Data analyst", bio="WFH, quiet, gym at 6.", budget_min=12000, budget_max=18000, area="HSR Layout", sleep_hour=22, cleaning="weekly", smoking="no", pets=0), 0),
     ("meera@demo.in", "Meera", "seeker", dict(age=25, gender="F", occupation="Marketing", bio="Social but tidy. Cat person.", budget_min=15000, budget_max=25000, area="Indiranagar", sleep_hour=0, cleaning="weekly", smoking="outside", pets=1), 2),
     ("vikram@demo.in", "Vikram", "seeker", dict(age=29, gender="M", occupation="Consultant", bio="Travel a lot, flat is mostly for sleeping.", budget_min=18000, budget_max=30000, area="Bellandur", sleep_hour=1, cleaning="weekly", smoking="yes", pets=0), 0),
     ("sana@demo.in", "Sana", "seeker", dict(age=23, gender="F", occupation="Student", bio="MBA student, budget conscious.", budget_min=8000, budget_max=13000, area="BTM Layout", sleep_hour=23, cleaning="daily", smoking="no", pets=0), 1),
     ("host.priya@demo.in", "Priya (Host)", "host", dict(age=31, gender="F", occupation="Landlord / HR lead", bio="Own a 3BHK, looking for tidy flatmates.", budget_min=15000, budget_max=20000, area="Koramangala", sleep_hour=23, cleaning="daily", smoking="no", pets=0), 2),
     ("host.arjun@demo.in", "Arjun (Host)", "host", dict(age=34, gender="M", occupation="Founder", bio="Two spare rooms near the metro.", budget_min=12000, budget_max=18000, area="Indiranagar", sleep_hour=0, cleaning="weekly", smoking="outside", pets=1), 2),
     ("host.lakshmi@demo.in", "Lakshmi (Host)", "host", dict(age=45, gender="F", occupation="Teacher", bio="Quiet family building, rooms for working women.", budget_min=9000, budget_max=14000, area="Jayanagar", sleep_hour=22, cleaning="daily", smoking="no", pets=0), 2),
     ("host.sam@demo.in", "Sam (Host)", "host", dict(age=30, gender="M", occupation="Engineer", bio="Big flat, big balcony, bigger Wi-Fi.", budget_min=13000, budget_max=19000, area="HSR Layout", sleep_hour=1, cleaning="weekly", smoking="no", pets=0), 0),
    ]
    ids = {}
    for email, name, role, prof, ver in people:
        uid = create_user(c, email, name, pw, role, verified=ver); ids[email] = uid
        default_profile(c, uid, **prof)
    L = [("host.priya@demo.in", "Sunny 3BHK room, 5 min from Forum Mall", "Koramangala", 17500),
         ("host.arjun@demo.in", "Spacious room near Indiranagar metro", "Indiranagar", 15000),
         ("host.arjun@demo.in", "Terrace room, pet friendly", "Indiranagar", 13000),
         ("host.lakshmi@demo.in", "Quiet room for working women", "Jayanagar", 11000),
         ("host.sam@demo.in", "Furnished room with balcony", "HSR Layout", 16000)]
    for em, title, area, rent in L:
        la, lo = AREAS[area]
        c.execute("INSERT INTO listings(host_id,title,area,rent,description,lat,lng,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (ids[em], title, area, rent, "Fully furnished, 24x7 water, high-speed internet.", la + secrets.randbelow(60)/10000 - .003, lo + secrets.randbelow(60)/10000 - .003, iso(now())))
    c.execute("INSERT INTO messages(from_id,to_id,body,created_at) VALUES(?,?,?,?)",
              (ids["ananya@demo.in"], ids["kabir@demo.in"], "Hey! Saw your profile - are you ok with a daily cleaning rota?", iso(now())))
    log.info("Seeded demo data. Demo password: %s  Admin: admin@flatmate.app / Admin@1234", pw)

def init_db():
    with _db_lock, tx() as c:
        c.executescript(SCHEMA); seed(c); cleanup(c)

# ---------- request handling ----------
class Handler(BaseHTTPRequestHandler):
    server_version = "FlatMate/" + VERSION
    def log_message(self, fmt, *a): log.info("%s %s", self.address_string(), fmt % a)

    def _send(self, code, obj, ctype="application/json"):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store" if ctype == "application/json" else "no-cache")
        self.end_headers()
        if not getattr(self, "_head", False): self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY: raise ApiError(413, "Request too large")
        if not n: return {}
        try: d = json.loads(self.rfile.read(n))
        except ValueError: raise ApiError(400, "Invalid JSON")
        if not isinstance(d, dict): raise ApiError(400, "JSON object expected")
        return d

    def _user(self, c, required=True):
        tok = (self.headers.get("Authorization") or "").replace("Bearer ", "").strip()
        r = c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires_at>?", (tok, iso(now()))).fetchone() if tok else None
        if not r and required: raise ApiError(401, "Please log in")
        return r

    def do_HEAD(self):
        self._head = True; self._route("GET")
    def do_GET(self): self._route("GET")
    def do_POST(self): self._route("POST")
    def do_PUT(self): self._route("PUT")
    def do_DELETE(self): self._route("DELETE")

    def _route(self, method):
        u = urlparse(self.path); path = u.path; q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if path.startswith("/api/"):
                with _db_lock, tx() as c:
                    out = self._api(c, method, path[5:].strip("/"), q)
                self._send(200, out)
            elif method == "GET": self._static(path)
            else: raise ApiError(405, "Method not allowed")
        except ApiError as e: self._send(e.code, {"error": e.msg})
        except Exception:
            log.exception("Unhandled error on %s %s", method, path)
            self._send(500, {"error": "Something went wrong. Please try again."})

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.realpath(os.path.join(BASE, "static", rel))
        root = os.path.realpath(os.path.join(BASE, "static"))
        if not full.startswith(root + os.sep) or not os.path.isfile(full): raise ApiError(404, "Not found")
        ct = {".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}.get(os.path.splitext(full)[1], "application/octet-stream")
        with open(full, "rb") as f: self._send(200, f.read(), ct)

    # ----- API -----
    def _api(self, c, m, route, q):
        parts = route.split("/")
        if route == "health" and m == "GET":
            c.execute("SELECT 1"); return {"ok": True, "version": VERSION, "time": iso(now())}
        if route == "meta" and m == "GET":
            return {"areas": {k: {"lat": v[0], "lng": v[1]} for k, v in AREAS.items()}}
        if route == "register" and m == "POST": return self._register(c)
        if route == "login" and m == "POST": return self._login(c)
        if route == "guest" and m == "POST": return self._guest(c)
        me = self._user(c)
        if route == "logout" and m == "POST":
            c.execute("DELETE FROM sessions WHERE user_id=? AND token=?", (me["id"], (self.headers.get("Authorization") or "")[7:])); return {"ok": True}
        if route == "me" and m == "GET": return self._me(c, me)
        if route == "profile" and m == "PUT": return self._save_profile(c, me)
        if route == "discover" and m == "GET": return self._discover(c, me, q)
        if route == "map" and m == "GET": return self._map(c, me)
        if parts[0] == "user" and len(parts) == 2 and m == "GET":
            u = c.execute("SELECT * FROM users WHERE id=? AND role!='admin'", (clean_int(parts[1], "id", 1, 10**9),)).fetchone()
            if not u: raise ApiError(404, "User not found")
            return public_user(c, u, profile_of(c, me["id"]))
        if route == "listings" and m == "POST": return self._add_listing(c, me)
        if parts[0] == "listings" and len(parts) == 2 and m == "DELETE": return self._del_listing(c, me, parts[1])
        if route == "conversations" and m == "GET": return self._conversations(c, me)
        if route == "messages" and m == "GET": return self._get_messages(c, me, q)
        if route == "messages" and m == "POST": return self._send_message(c, me)
        if route == "meetings" and m == "GET": return self._meetings(c, me)
        if route == "meetings" and m == "POST": return self._add_meeting(c, me)
        if parts[0] == "meetings" and len(parts) == 2 and m == "POST": return self._answer_meeting(c, me, parts[1])
        if route == "verify" and m == "POST": return self._verify(c, me)
        if parts[0] == "admin":
            if me["role"] != "admin": raise ApiError(403, "Admin only")
            return self._admin(c, me, m, parts[1:])
        raise ApiError(404, "Unknown endpoint")

    def _register(self, c):
        d = self._body()
        email = clean_str(d.get("email"), "email", 255, True).lower()
        if not EMAIL_RE.match(email): raise ApiError(400, "Enter a valid email")
        name = clean_str(d.get("name"), "name", 60, True)
        pw = clean_str(d.get("password"), "password", 128, True)
        if len(pw) < 8 or not re.search(r"\d", pw) or not re.search(r"[A-Za-z]", pw): raise ApiError(400, "Password needs 8+ characters with letters and numbers")
        role = d.get("role")
        if role not in ("seeker", "host"): raise ApiError(400, "Role must be seeker or host")
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone(): raise ApiError(409, "Email already registered")
        uid = create_user(c, email, name, pw, role); default_profile(c, uid)
        audit(c, uid, "register", role)
        return {"token": new_session(c, uid), "user": self._me(c, c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())}

    def _login(self, c):
        d = self._body(); email = clean_str(d.get("email"), "email", 255, True).lower()
        key = f"{self.client_address[0]}|{email}"; check_rate(key)
        u = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        salt = u["salt"] if u else "00" * 16
        _, h = hash_pw(str(d.get("password", "")), salt)
        if not u or not hmac.compare_digest(h, u["pw_hash"]):
            note_fail(key); raise ApiError(401, "Wrong email or password")
        if u["is_guest"] and u["expires_at"] < iso(now()): raise ApiError(401, "This temporary login has expired")
        _fail.pop(key, None); audit(c, u["id"], "login")
        return {"token": new_session(c, u["id"]), "user": self._me(c, u)}

    def _guest(self, c):
        """Temporary login: creates a throw-away account that expires (and is auto-deleted) after 24 hours."""
        role = (self._body().get("role") or "seeker")
        if role not in ("seeker", "host"): raise ApiError(400, "Role must be seeker or host")
        n = secrets.token_hex(3)
        exp = iso(now() + timedelta(hours=GUEST_HOURS))
        uid = create_user(c, f"guest-{n}@temp.flatmate", f"Guest {n}", secrets.token_urlsafe(12) + "1a", role, guest=True, expires=exp)
        default_profile(c, uid, bio="Temporary guest profile")
        audit(c, uid, "guest", role)
        return {"token": new_session(c, uid, GUEST_HOURS), "user": self._me(c, c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()), "expires_at": exp}

    def _me(self, c, u):
        p = profile_of(c, u["id"])
        done = bool(p and p["bio"] and p["occupation"] and p["gender"])
        out = {"id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"], "verified": u["verified"],
               "is_guest": bool(u["is_guest"]), "expires_at": u["expires_at"], "profile": p, "profile_complete": done,
               "unread": c.execute("SELECT COUNT(*) FROM messages WHERE to_id=? AND read=0", (u["id"],)).fetchone()[0]}
        if u["role"] == "host":
            out["listings"] = [dict(r) for r in c.execute("SELECT * FROM listings WHERE host_id=? AND active=1", (u["id"],))]
        return out

    def _save_profile(self, c, me):
        d = self._body(); p = profile_of(c, me["id"]) or {}
        name = clean_str(d.get("name", me["name"]), "name", 60, True)
        bmin = clean_int(d.get("budget_min"), "budget_min", 1000, 500000, p.get("budget_min", 10000))
        bmax = clean_int(d.get("budget_max"), "budget_max", 1000, 500000, p.get("budget_max", 20000))
        if bmin > bmax: raise ApiError(400, "Minimum budget cannot exceed maximum")
        area = d.get("area", p.get("area"))
        if area not in AREAS: raise ApiError(400, "Choose an area from the list")
        cleaning = d.get("cleaning", p.get("cleaning"))
        smoking = d.get("smoking", p.get("smoking"))
        if cleaning not in CLEAN: raise ApiError(400, "Invalid cleaning value")
        if smoking not in SMOKE: raise ApiError(400, "Invalid smoking value")
        default_profile(c, me["id"], age=clean_int(d.get("age"), "age", 18, 80, p.get("age", 25)),
            gender=clean_str(d.get("gender", p.get("gender")), "gender", 20),
            occupation=clean_str(d.get("occupation", p.get("occupation")), "occupation", 80),
            bio=clean_str(d.get("bio", p.get("bio")), "bio", 400), budget_min=bmin, budget_max=bmax, area=area,
            sleep_hour=clean_int(d.get("sleep_hour"), "sleep_hour", 0, 23, p.get("sleep_hour", 23)),
            cleaning=cleaning, smoking=smoking, pets=1 if d.get("pets") in (1, True, "1", "yes") else 0)
        c.execute("UPDATE users SET name=? WHERE id=?", (name, me["id"]))
        return self._me(c, c.execute("SELECT * FROM users WHERE id=?", (me["id"],)).fetchone())

    def _discover(self, c, me, q):
        mp = profile_of(c, me["id"])
        role = q.get("role") or ("host" if me["role"] == "seeker" else "seeker")
        if role not in ("seeker", "host"): raise ApiError(400, "Bad role filter")
        rows = c.execute("SELECT * FROM users WHERE role=? AND id!=? AND (is_guest=0 OR expires_at>?)", (role, me["id"], iso(now()))).fetchall()
        res = [public_user(c, u, mp) for u in rows if profile_of(c, u["id"])]
        if q.get("area"): res = [r for r in res if r["profile"]["area"] == q["area"]]
        if q.get("verified") == "1": res = [r for r in res if r["verified"]]
        mn = clean_int(q.get("min_score"), "min_score", 0, 100, 0)
        res = [r for r in res if r.get("score", 0) >= mn]
        res.sort(key=lambda r: -r.get("score", 0))
        return {"results": res}

    def _map(self, c, me):
        mp = profile_of(c, me["id"]); pins = []
        for r in c.execute("SELECT l.*,u.name,u.id uid,u.verified FROM listings l JOIN users u ON u.id=l.host_id WHERE l.active=1"):
            hp = profile_of(c, r["uid"]); s = match_score(mp, hp)[0] if hp and mp else None
            pins.append({"type": "listing", "id": r["id"], "user_id": r["uid"], "title": r["title"], "area": r["area"], "rent": r["rent"], "lat": r["lat"], "lng": r["lng"], "host": r["name"], "verified": r["verified"] == 2, "score": s})
        for r in c.execute("SELECT u.id,u.name,u.verified,p.area FROM users u JOIN profiles p ON p.user_id=u.id WHERE u.role='seeker' AND u.id!=? AND (u.is_guest=0 OR u.expires_at>?)", (me["id"], iso(now()))):
            la, lo = AREAS[r["area"]]  # area-level only (privacy), spread on a ring so pins never stack
            import math; ang = (r["id"] * 137.5) % 360 * math.pi / 180; rad = 0.004 + (r["id"] % 3) * 0.0015
            la, lo = la + rad * math.sin(ang), lo + rad * math.cos(ang)
            sp = profile_of(c, r["id"])
            pins.append({"type": "seeker", "user_id": r["id"], "title": r["name"], "area": r["area"], "lat": la, "lng": lo, "verified": r["verified"] == 2, "score": match_score(mp, sp)[0] if mp and sp else None})
        return {"pins": pins, "areas": {k: {"lat": v[0], "lng": v[1]} for k, v in AREAS.items()}}

    def _add_listing(self, c, me):
        if me["role"] != "host": raise ApiError(403, "Only hosts can add listings")
        d = self._body(); area = d.get("area")
        if area not in AREAS: raise ApiError(400, "Choose an area from the list")
        if c.execute("SELECT COUNT(*) FROM listings WHERE host_id=? AND active=1", (me["id"],)).fetchone()[0] >= 10: raise ApiError(400, "Listing limit reached (10)")
        la, lo = AREAS[area]
        lat = d.get("lat"); lng = d.get("lng")
        try:
            lat, lng = (float(lat), float(lng)) if lat is not None and lng is not None else (la, lo)
        except (TypeError, ValueError): raise ApiError(400, "Invalid map position")
        if km((lat, lng), (la, lo)) > 15: raise ApiError(400, "Pin must be within 15 km of the chosen area")
        c.execute("INSERT INTO listings(host_id,title,area,rent,description,lat,lng,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (me["id"], clean_str(d.get("title"), "title", 100, True), area, clean_int(d.get("rent"), "rent", 1000, 500000),
                   clean_str(d.get("description"), "description", 500), lat, lng, iso(now())))
        audit(c, me["id"], "listing_add", area)
        return self._me(c, me)

    def _del_listing(self, c, me, lid):
        n = c.execute("UPDATE listings SET active=0 WHERE id=? AND host_id=?", (clean_int(lid, "id", 1, 10**9), me["id"])).rowcount
        if not n: raise ApiError(404, "Listing not found")
        return self._me(c, me)

    def _conversations(self, c, me):
        rows = c.execute("""SELECT CASE WHEN from_id=? THEN to_id ELSE from_id END other, MAX(id) last_id,
                            SUM(CASE WHEN to_id=? AND read=0 THEN 1 ELSE 0 END) unread
                            FROM messages WHERE from_id=? OR to_id=? GROUP BY other ORDER BY last_id DESC""", (me["id"],)*4).fetchall()
        out = []
        for r in rows:
            u = c.execute("SELECT id,name,verified FROM users WHERE id=?", (r["other"],)).fetchone()
            if not u: continue
            m = c.execute("SELECT body,created_at FROM messages WHERE id=?", (r["last_id"],)).fetchone()
            out.append({"user_id": u["id"], "name": u["name"], "verified": u["verified"] == 2, "last": m["body"], "at": m["created_at"], "unread": r["unread"]})
        return {"conversations": out}

    def _get_messages(self, c, me, q):
        other = clean_int(q.get("with"), "with", 1, 10**9)
        c.execute("UPDATE messages SET read=1 WHERE to_id=? AND from_id=?", (me["id"], other))
        rows = c.execute("SELECT id,from_id,body,created_at FROM messages WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?) ORDER BY id LIMIT 500",
                         (me["id"], other, other, me["id"])).fetchall()
        return {"messages": [dict(r) for r in rows]}

    def _send_message(self, c, me):
        d = self._body(); to = clean_int(d.get("to"), "to", 1, 10**9); body = clean_str(d.get("body"), "message", 1000, True)
        if to == me["id"]: raise ApiError(400, "You cannot message yourself")
        if not c.execute("SELECT 1 FROM users WHERE id=? AND role!='admin'", (to,)).fetchone(): raise ApiError(404, "User not found")
        recent = c.execute("SELECT COUNT(*) FROM messages WHERE from_id=? AND created_at>?", (me["id"], iso(now() - timedelta(minutes=1)))).fetchone()[0]
        if recent >= 20: raise ApiError(429, "Slow down - too many messages")
        c.execute("INSERT INTO messages(from_id,to_id,body,created_at) VALUES(?,?,?,?)", (me["id"], to, body, iso(now())))
        return {"ok": True}

    def _meetings(self, c, me):
        rows = c.execute("""SELECT m.*, a.name from_name, b.name to_name FROM meetings m JOIN users a ON a.id=m.from_id JOIN users b ON b.id=m.to_id
                            WHERE m.from_id=? OR m.to_id=? ORDER BY m.id DESC""", (me["id"], me["id"])).fetchall()
        return {"meetings": [dict(r) for r in rows]}

    def _add_meeting(self, c, me):
        d = self._body(); to = clean_int(d.get("to"), "to", 1, 10**9)
        # Product rule from the plan: chat first (vibe check), then meet.
        talked = c.execute("SELECT COUNT(DISTINCT from_id) FROM messages WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)", (me["id"], to, to, me["id"])).fetchone()[0]
        if talked < 2: raise ApiError(400, "Chat with each other first - both of you need to have sent a message")
        c.execute("INSERT INTO meetings(from_id,to_id,when_text,place,created_at) VALUES(?,?,?,?,?)",
                  (me["id"], to, clean_str(d.get("when"), "when", 80, True), clean_str(d.get("place"), "place", 120, True), iso(now())))
        return {"ok": True}

    def _answer_meeting(self, c, me, mid):
        st = self._body().get("status")
        if st not in ("accepted", "declined"): raise ApiError(400, "status must be accepted or declined")
        n = c.execute("UPDATE meetings SET status=? WHERE id=? AND to_id=? AND status='pending'", (st, clean_int(mid, "id", 1, 10**9), me["id"])).rowcount
        if not n: raise ApiError(404, "Meeting request not found")
        return {"ok": True}

    def _verify(self, c, me):
        d = self._body(); t = d.get("id_type")
        if t not in ("aadhaar", "pan", "passport", "driving_licence"): raise ApiError(400, "Choose an ID type")
        last4 = clean_str(d.get("id_last4"), "id_last4", 4, True)
        if not re.fullmatch(r"[A-Za-z0-9]{4}", last4): raise ApiError(400, "Enter only the last 4 characters of the ID")
        if me["verified"] == 2: raise ApiError(400, "Already verified")
        c.execute("INSERT INTO verifications(user_id,id_type,id_last4,created_at) VALUES(?,?,?,?)", (me["id"], t, last4.upper(), iso(now())))
        c.execute("UPDATE users SET verified=1 WHERE id=?", (me["id"],))
        return {"ok": True, "status": "pending"}

    def _admin(self, c, me, m, p):
        if p == ["stats"] and m == "GET":
            one = lambda s, *a: c.execute(s, a).fetchone()[0]
            return {"users": one("SELECT COUNT(*) FROM users WHERE role!='admin'"), "guests": one("SELECT COUNT(*) FROM users WHERE is_guest=1"),
                    "hosts": one("SELECT COUNT(*) FROM users WHERE role='host'"), "listings": one("SELECT COUNT(*) FROM listings WHERE active=1"),
                    "messages": one("SELECT COUNT(*) FROM messages"), "meetings": one("SELECT COUNT(*) FROM meetings"),
                    "pending_verifications": one("SELECT COUNT(*) FROM verifications WHERE status='pending'"), "version": VERSION}
        if p == ["verifications"] and m == "GET":
            return {"items": [dict(r) for r in c.execute("SELECT v.*,u.name,u.email FROM verifications v JOIN users u ON u.id=v.user_id WHERE v.status='pending' ORDER BY v.id")]}
        if len(p) == 2 and p[0] == "verifications" and m == "POST":
            st = self._body().get("status")
            if st not in ("approved", "rejected"): raise ApiError(400, "status must be approved or rejected")
            v = c.execute("SELECT * FROM verifications WHERE id=? AND status='pending'", (clean_int(p[1], "id", 1, 10**9),)).fetchone()
            if not v: raise ApiError(404, "Not found")
            c.execute("UPDATE verifications SET status=? WHERE id=?", (st, v["id"]))
            c.execute("UPDATE users SET verified=? WHERE id=?", (2 if st == "approved" else 0, v["user_id"]))
            audit(c, me["id"], "verify_" + st, str(v["user_id"])); return {"ok": True}
        if p == ["cleanup"] and m == "POST": return cleanup(c)
        if p == ["audit"] and m == "GET": return {"items": [dict(r) for r in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 100")]}
        raise ApiError(404, "Unknown admin endpoint")

def maintenance_loop(stop):
    """Background maintenance: hourly cleanup of expired sessions/guests; daily DB backup (keeps last 7)."""
    last_backup = 0
    while not stop.wait(3600):
        try:
            with _db_lock, tx() as c: log.info("cleanup: %s", cleanup(c))
            if time.time() - last_backup > 86400: backup(); last_backup = time.time()
        except Exception: log.exception("maintenance failed")

def backup():
    d = os.path.join(BASE, "backups"); os.makedirs(d, exist_ok=True)
    dest = os.path.join(d, "flatmate-" + now().strftime("%Y%m%d-%H%M%S") + ".db")
    with _db_lock:
        src = sqlite3.connect(DB_PATH); dst = sqlite3.connect(dest); src.backup(dst); dst.close(); src.close()
    for old in sorted(os.listdir(d))[:-7]: os.remove(os.path.join(d, old))
    log.info("backup written: %s", dest); return dest

def make_server(host="127.0.0.1", port=8000):
    init_db(); return ThreadingHTTPServer((host, port), Handler)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "backup": init_db(); print(backup()); sys.exit()
    if len(sys.argv) > 1 and sys.argv[1] == "cleanup":
        init_db()
        with _db_lock, tx() as c: print(cleanup(c))
        sys.exit()
    port = int(os.environ.get("PORT", "8000")); host = os.environ.get("HOST", "127.0.0.1")
    srv = make_server(host, port); stop = threading.Event()
    threading.Thread(target=maintenance_loop, args=(stop,), daemon=True).start()
    log.info("FlatMate %s running on http://%s:%d", VERSION, host, port)
    try: srv.serve_forever()
    except KeyboardInterrupt: log.info("Shutting down"); stop.set(); srv.server_close()
