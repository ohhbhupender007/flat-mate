import json, os, sys, tempfile, threading, unittest, urllib.request, urllib.error
os.environ["FM_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["FM_PBKDF2_ITER"] = "1000"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown(); cls.srv.server_close()

    def call(self, method, path, body=None, token=None):
        req = urllib.request.Request(self.base + path, method=method, data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Content-Type", "application/json")
        if token: req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")

    def login(self, email, pw="Demo@1234"):
        s, d = self.call("POST", "/api/login", {"email": email, "password": pw}); self.assertEqual(s, 200, d); return d["token"]

    # --- health / static
    def test_health_and_static(self):
        self.assertEqual(self.call("GET", "/api/health")[1]["ok"], True)
        with urllib.request.urlopen(self.base + "/") as r: self.assertIn(b"FlatMate", r.read())
        with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(self.base + "/..%2fserver.py")
        self.assertEqual(e.exception.code, 404)

    # --- auth
    def test_register_validation_and_login(self):
        self.assertEqual(self.call("POST", "/api/register", {"email": "bad", "name": "x", "password": "Abcdef12", "role": "seeker"})[0], 400)
        self.assertEqual(self.call("POST", "/api/register", {"email": "a@b.in", "name": "x", "password": "short", "role": "seeker"})[0], 400)
        self.assertEqual(self.call("POST", "/api/register", {"email": "a@b.in", "name": "x", "password": "Abcdef12", "role": "admin"})[0], 400)
        s, d = self.call("POST", "/api/register", {"email": "new@user.in", "name": "New", "password": "Abcdef12", "role": "seeker"})
        self.assertEqual(s, 200); self.assertFalse(d["user"]["profile_complete"])
        self.assertEqual(self.call("POST", "/api/register", {"email": "NEW@user.in", "name": "N", "password": "Abcdef12", "role": "host"})[0], 409)
        self.login("new@user.in", "Abcdef12")

    def test_login_rate_limit(self):
        for _ in range(5): self.assertEqual(self.call("POST", "/api/login", {"email": "kabir@demo.in", "password": "wrong"})[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"email": "kabir@demo.in", "password": "wrong"})[0], 429)
        server._fail.clear()

    def test_requires_auth(self):
        self.assertEqual(self.call("GET", "/api/me")[0], 401)
        self.assertEqual(self.call("GET", "/api/discover", token="nope")[0], 401)

    # --- guest / temp login
    def test_guest_login_and_expiry_cleanup(self):
        s, d = self.call("POST", "/api/guest", {"role": "host"}); self.assertEqual(s, 200)
        self.assertTrue(d["user"]["is_guest"]); tok = d["token"]; gid = d["user"]["id"]
        self.assertEqual(self.call("GET", "/api/me", token=tok)[0], 200)
        with server.tx() as c:
            c.execute("UPDATE users SET expires_at='2000-01-01T00:00:00Z' WHERE id=?", (gid,))
            c.execute("UPDATE sessions SET expires_at='2000-01-01T00:00:00Z' WHERE user_id=?", (gid,))
            r = server.cleanup(c)
        self.assertGreaterEqual(r["guests_removed"], 1)
        self.assertEqual(self.call("GET", "/api/me", token=tok)[0], 401)

    # --- profile + matching
    def test_profile_update_and_validation(self):
        t = self.login("rohan@demo.in")
        self.assertEqual(self.call("PUT", "/api/profile", {"budget_min": 30000, "budget_max": 1000}, t)[0], 400)
        self.assertEqual(self.call("PUT", "/api/profile", {"area": "Mars"}, t)[0], 400)
        self.assertEqual(self.call("PUT", "/api/profile", {"sleep_hour": 99}, t)[0], 400)
        s, d = self.call("PUT", "/api/profile", {"bio": "Updated bio", "sleep_hour": 23}, t)
        self.assertEqual(s, 200); self.assertEqual(d["profile"]["bio"], "Updated bio")

    def test_match_score_logic(self):
        a = dict(budget_min=15000, budget_max=20000, area="Koramangala", sleep_hour=23, cleaning="daily", smoking="no", pets=0)
        self.assertEqual(server.match_score(a, dict(a))[0], 100)
        b = dict(a, area="Whitefield", sleep_hour=3, cleaning="rarely", smoking="yes", pets=1, budget_min=40000, budget_max=50000)
        self.assertLess(server.match_score(a, b)[0], 25)
        self.assertEqual(server.match_score(dict(a, sleep_hour=23), dict(a, sleep_hour=1))[1]["sleep"], 10)  # wraps midnight

    def test_discover_sorted_and_filters(self):
        t = self.login("kabir@demo.in")
        s, d = self.call("GET", "/api/discover", token=t); self.assertEqual(s, 200)
        sc = [r["score"] for r in d["results"]]; self.assertEqual(sc, sorted(sc, reverse=True))
        self.assertTrue(all(r["role"] == "host" for r in d["results"]))
        s, d = self.call("GET", "/api/discover?area=Jayanagar", token=t)
        self.assertTrue(all(r["profile"]["area"] == "Jayanagar" for r in d["results"]))
        self.assertEqual(self.call("GET", "/api/discover?role=admin", token=t)[0], 400)
        self.assertEqual(self.call("GET", "/api/discover?min_score=abc", token=t)[0], 400)

    # --- map
    def test_map_has_listings_and_seekers(self):
        t = self.login("kabir@demo.in"); s, d = self.call("GET", "/api/map", token=t)
        types = {p["type"] for p in d["pins"]}; self.assertEqual(types, {"listing", "seeker"})
        self.assertNotIn(1, [p["user_id"] for p in d["pins"] if p["type"] == "seeker" and p["title"] == "Kabir"])

    def test_seeker_pins_do_not_stack(self):
        t = self.login("kabir@demo.in"); pins = [p for p in self.call("GET", "/api/map", token=t)[1]["pins"] if p["type"] == "seeker"]
        coords = [(round(p["lat"], 6), round(p["lng"], 6)) for p in pins]; self.assertEqual(len(coords), len(set(coords)))

    def test_head_request(self):
        req = urllib.request.Request(self.base + "/", method="HEAD")
        with urllib.request.urlopen(req) as r: self.assertEqual(r.status, 200); self.assertEqual(r.read(), b"")

    # --- hosts / listings
    def test_listing_rules(self):
        seeker = self.login("kabir@demo.in")
        self.assertEqual(self.call("POST", "/api/listings", {"title": "x", "area": "Koramangala", "rent": 9000}, seeker)[0], 403)
        host = self.login("host.sam@demo.in")
        self.assertEqual(self.call("POST", "/api/listings", {"title": "x", "area": "Koramangala", "rent": 9000, "lat": 28.6, "lng": 77.2}, host)[0], 400)
        s, d = self.call("POST", "/api/listings", {"title": "New room", "area": "HSR Layout", "rent": 14000}, host)
        self.assertEqual(s, 200); lid = d["listings"][-1]["id"]
        other = self.login("host.priya@demo.in")
        self.assertEqual(self.call("DELETE", f"/api/listings/{lid}", token=other)[0], 404)  # not your listing
        self.assertEqual(self.call("DELETE", f"/api/listings/{lid}", token=host)[0], 200)

    # --- chat + meet-first rule
    def test_chat_then_meeting_flow(self):
        a = self.login("sana@demo.in"); b = self.login("host.lakshmi@demo.in")
        uid = lambda t: self.call("GET", "/api/me", token=t)[1]["id"]; ia, ib = uid(a), uid(b)
        self.assertEqual(self.call("POST", "/api/meetings", {"to": ib, "when": "Sat 5pm", "place": "Cafe"}, a)[0], 400)
        self.assertEqual(self.call("POST", "/api/messages", {"to": ib, "body": "Hi, is the room free?"}, a)[0], 200)
        self.assertEqual(self.call("POST", "/api/meetings", {"to": ib, "when": "Sat 5pm", "place": "Cafe"}, a)[0], 400)  # only one side has spoken
        self.assertEqual(self.call("POST", "/api/messages", {"to": ia, "body": "Yes, come see it"}, b)[0], 200)
        self.assertEqual(self.call("POST", "/api/meetings", {"to": ib, "when": "Sat 5pm", "place": "Cafe"}, a)[0], 200)
        s, d = self.call("GET", "/api/meetings", token=b); mid = d["meetings"][0]["id"]
        self.assertEqual(self.call("POST", f"/api/meetings/{mid}", {"status": "accepted"}, a)[0], 404)  # requester cannot accept
        self.assertEqual(self.call("POST", f"/api/meetings/{mid}", {"status": "accepted"}, b)[0], 200)
        self.assertEqual(self.call("GET", f"/api/messages?with={ib}", token=a)[1]["messages"][0]["body"], "Hi, is the room free?")
        self.assertEqual(self.call("POST", "/api/messages", {"to": ia, "body": " "}, a)[0], 400)
        self.assertEqual(self.call("POST", "/api/messages", {"to": ia, "body": "me"}, a)[0], 400)

    # --- verification + admin
    def test_verification_admin_flow(self):
        u = self.login("rohan@demo.in")
        self.assertEqual(self.call("POST", "/api/verify", {"id_type": "aadhaar", "id_last4": "12"}, u)[0], 400)
        self.assertEqual(self.call("POST", "/api/verify", {"id_type": "aadhaar", "id_last4": "1234"}, u)[0], 200)
        self.assertEqual(self.call("GET", "/api/admin/stats", token=u)[0], 403)
        adm = self.login("admin@flatmate.app", "Admin@1234")
        items = self.call("GET", "/api/admin/verifications", token=adm)[1]["items"]
        vid = [i for i in items if i["email"] == "rohan@demo.in"][0]["id"]
        self.assertEqual(self.call("POST", f"/api/admin/verifications/{vid}", {"status": "approved"}, adm)[0], 200)
        self.assertEqual(self.call("GET", "/api/me", token=u)[1]["verified"], 2)
        self.assertGreater(self.call("GET", "/api/admin/stats", token=adm)[1]["users"], 5)
        self.assertEqual(self.call("POST", "/api/admin/cleanup", {}, adm)[0], 200)

    def test_injection_and_xss_are_stored_inert(self):
        t = self.login("meera@demo.in")
        s, d = self.call("PUT", "/api/profile", {"bio": "'; DROP TABLE users;-- <script>alert(1)</script>"}, t)
        self.assertEqual(s, 200); self.assertEqual(self.call("GET", "/api/me", token=t)[0], 200)

    def test_backup(self):
        p = server.backup(); self.assertTrue(os.path.exists(p))

if __name__ == "__main__":
    unittest.main(verbosity=2)
