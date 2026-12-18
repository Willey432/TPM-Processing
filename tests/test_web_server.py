"""The phone/tablet web server: sign-in, the survey list, map tiles, pile edits, the report and the edit lock."""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

import pytest

from cairn.core import editlock
from cairn.demo import make_demo
from cairn.web.server import make_server


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp("projects")
    folder = root / "Acme" / "North Pit" / "Stockpiles" / "2026-11-14"
    folder.mkdir(parents=True)
    tpm = make_demo(str(folder))
    os.environ["HOME"] = str(root)          # (sessions file goes here, not in the real home)
    srv = make_server(str(root), port=0, host="127.0.0.1")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield {"root": str(root), "tpm": tpm, "url": f"http://127.0.0.1:{srv.server_address[1]}", "srv": srv}
    srv.shutdown()
    srv.server_close()


def client(base):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(path, body=None, header=True):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"X-TPM": "1"} if header else {})})
        try:
            r = op.open(req, timeout=300)
            data = r.read()
            return r.status, (json.loads(data) if "json" in r.headers.get("Content-Type", "") else data)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    return call


def test_sign_in_and_surveys(site):
    c = client(site["url"])
    assert c("/api/surveys")[0] == 401
    assert c("/api/users", {"name": "Sam", "password": "pw1234"}, header=False)[0] == 400   # needs the app's header
    assert c("/api/users", {"name": "Sam", "password": "pw1234"}) == (200, {"me": "Sam"})
    st, d = c("/api/surveys")
    assert st == 200 and len(d["surveys"]) == 1
    s = d["surveys"][0]
    assert s["id"] == "Acme/North Pit/Stockpiles/2026-11-14/" + os.path.basename(site["tpm"])
    assert s["stage_label"] and s["n_piles"] > 0

    other = client(site["url"])
    assert other("/api/login", {"name": "Sam", "password": "wrong"})[0] == 403
    assert other("/api/login", {"name": "sam", "password": "pw1234"}) == (200, {"me": "Sam"})


def test_paths_stay_inside_the_projects_folder(site):
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    for bad in ("../../etc/passwd", "../x.tpm", "/etc/passwd", ""):
        assert c("/api/survey?id=" + urllib.parse.quote(bad))[0] in (400, 404)
    sid = urllib.parse.quote(c("/api/surveys")[1]["surveys"][0]["id"])
    assert c(f"/api/file?id={sid}&name=..%2F..%2Fsecret.pdf")[0] == 404


def test_tiles_edit_report_and_history(site):
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    sid = c("/api/surveys")[1]["surveys"][0]["id"]
    q = urllib.parse.quote(sid)
    st, sv = c("/api/survey?id=" + q)
    assert st == 200 and sv["map"]["kind"] == "ortho" and sv["piles"]
    st, png = c(f"/api/tile?id={q}&z=0&x=0&y=0")
    assert st == 200 and png[:4] == b"\x89PNG"

    p = sv["piles"][0]
    cx = sum(x for x, _ in p["polygon"]) / len(p["polygon"])
    cy = sum(y for _, y in p["polygon"]) / len(p["polygon"])
    smaller = [[cx + 0.7 * (x - cx), cy + 0.7 * (y - cy)] for x, y in p["polygon"]]
    st, sv2 = c("/api/pile", {"id": sid, "pile": p["id"], "polygon": smaller})
    assert st == 200
    p2 = next(x for x in sv2["piles"] if x["id"] == p["id"])
    assert 0 < p2["m3"] < p["m3"]

    st, sv3 = c("/api/report", {"id": sid})
    assert st == 200 and any(f.endswith(".pdf") for f in sv3["reports"])
    assert sv3["piles_checked"] == "yes"
    assert sv3["history"][0]["who"] == "Sam" and sv3["history"][0]["what"] == "report"
    st, d = c("/api/surveys?fresh=1")
    assert d["surveys"][0]["stage"] == "ready" and "Sam" in d["surveys"][0]["last"]

    st, d = c("/api/sent", {"id": sid, "sent": True})
    assert st == 200 and d["sent"]["by"] == "Sam"


def test_desktop_edit_lock_is_respected(site):
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    sid = c("/api/surveys")[1]["surveys"][0]["id"]
    with open(site["tpm"] + ".editing", "w", encoding="utf-8") as f:
        json.dump(dict(editlock.me(), computer="OFFICE-PC", user="jordan", time=time.time()), f)
    try:
        st, sv = c("/api/survey?id=" + urllib.parse.quote(sid))
        assert "OFFICE-PC" in sv["locked_by"]
        st, d = c("/api/done", {"id": sid, "on": False})
        assert st == 409 and "editing" in d["error"]
        assert c("/api/done", {"id": sid, "on": False, "force": True})[0] == 200
    finally:
        os.remove(site["tpm"] + ".editing")


def test_theme_is_the_desktop_theme(site):
    from cairn.core.theme import THEMES
    st, css = client(site["url"])("/theme.css")
    css = css.decode() if isinstance(css, bytes) else css
    assert st == 200 and THEMES["dark"]["accent"] in css and THEMES["light"]["accent"] in css


def test_desktop_sees_the_phone_editing(site):
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    sid = c("/api/surveys")[1]["surveys"][0]["id"]
    assert c("/api/done", {"id": sid, "on": True})[0] == 200
    h = editlock.holder(site["tpm"])
    assert h and h["web"] and "Sam on a phone or tablet" in editlock.describe(h)
    assert c("/api/close", {"id": sid})[0] == 200
    assert editlock.holder(site["tpm"]) is None


def test_3d_terrain_and_toe_check(site):
    import base64
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    sid = c("/api/surveys")[1]["surveys"][0]["id"]
    q = urllib.parse.quote(sid)
    st, sv = c("/api/survey?id=" + q)
    pid = sv["piles"][0]["id"]
    assert sv["units"]["length"] and sv["units"]["m_per_length"] > 0
    st, t = c(f"/api/terrain?id={q}&pile={pid}")
    assert st == 200 and len(base64.b64decode(t["z"])) == 4 * t["rows"] * t["cols"] and t["zmax"] >= t["zmin"]
    st, jpg = c(t["texture"])
    assert st == 200 and jpg[:2] == b"\xff\xd8"
    st, whole = c(f"/api/terrain?id={q}")
    assert st == 200 and whole["bounds"][2] - whole["bounds"][0] >= t["bounds"][2] - t["bounds"][0]
    st, g = c("/api/groundcheck?id=" + q)
    assert st == 200 and str(pid) in g["piles"]
    r = g["piles"][str(pid)]
    assert r["ok"] + r["high"] + r["low"] + r["unknown"] + r.get("shared", 0) + r.get("wall", 0) == len(r["points"])
    st, sv2 = c("/api/pile/snap-toes", {"id": sid, "pile": pid})
    assert st == 200 and "moved" in sv2
    st, js = c("/view3d.js")
    assert st == 200


def test_status_shows_progress_of_runs_on_the_server(site, monkeypatch):
    from cairn.core import collect as C
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    app = site["srv"].app
    key = C.survey_key(site["tpm"], [app.root])
    monkeypatch.setattr(type(app), "server_tasks", lambda self: [
        {"key": key, "status": "processing", "progress": 46, "run_s": 4500, "where": "SERVER"}])
    s = c("/api/surveys")[1]["surveys"][0]
    assert s["live_progress"] == 46 and "46%" in s["live"] and "1 h 15 min" in s["live"]


def test_join_split_and_base_from_the_phone(site):
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    sid = c("/api/surveys")[1]["surveys"][0]["id"]
    sv = c("/api/survey?id=" + urllib.parse.quote(sid))[1]
    assert "ground" in sv["bases"] and "touching" in sv["piles"][0]
    p = max(sv["piles"], key=lambda q: q["m3"] or 0)
    xs = [x for x, _ in p["polygon"]]
    ys = [y for _, y in p["polygon"]]
    mx = (min(xs) + max(xs)) / 2
    st, sv2 = c("/api/pile/split", {"id": sid, "pile": p["id"], "line": [[mx, min(ys) - 5], [mx, max(ys) + 5]]})
    assert st == 200 and len(sv2["piles"]) == len(sv["piles"]) + 1
    new = sv2["new"]
    assert p["id"] in next(q for q in sv2["piles"] if q["id"] == new)["touching"]
    st, sv3 = c("/api/pile/merge", {"id": sid, "pile": p["id"], "other": new})
    assert st == 200 and len(sv3["piles"]) == len(sv["piles"])
    st, sv4 = c("/api/pile", {"id": sid, "pile": p["id"], "base": "ground"})
    assert st == 200 and next(q for q in sv4["piles"] if q["id"] == p["id"])["base"] == "ground"
    assert c("/api/pile/split", {"id": sid, "pile": p["id"], "line": [[0, 0], [1, 1]]})[0] == 400


def test_sample_zip_for_sending_in(site):
    import io
    import zipfile
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    sid = urllib.parse.quote(c("/api/surveys")[1]["surveys"][0]["id"])
    for extra in ("", "&pile=1"):
        st, data = c(f"/api/sample?id={sid}{extra}")
        assert st == 200
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        assert {"surface.tif", "piles.geojson", "about.txt", "photo.tif"} <= set(names)


def test_pages_come_compressed_and_are_checked_not_sent_again(site):
    """Scripts and JSON go compressed to a phone that asks; a page already held is only checked (304), and
    opening 3D again gives the same toe check without working it out again."""
    import gzip
    from cairn.core import groundcheck as GC
    base = site["url"]

    def get(path, **headers):
        req = urllib.request.Request(base + path, headers=headers)
        try:
            r = urllib.request.urlopen(req, timeout=60)
            return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    st, hd, plain = get("/app.js")
    assert st == 200 and hd.get("Content-Encoding") is None and hd["ETag"]
    st, hd, packed = get("/app.js", **{"Accept-Encoding": "gzip"})
    assert st == 200 and hd["Content-Encoding"] == "gzip" and len(packed) < len(plain) // 2
    assert gzip.decompress(packed) == plain
    st, hd2, body = get("/app.js", **{"If-None-Match": hd["ETag"]})
    assert st == 304 and body == b""
    from cairn.web.server import FONTS
    st, hd, _ = get("/fonts/" + next(f for f in os.listdir(FONTS) if f.endswith(".otf")))
    assert st == 200 and "immutable" in hd["Cache-Control"]

    c = client(base)
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    q = urllib.parse.quote(c("/api/surveys")[1]["surveys"][0]["id"])
    # map tiles: WebP to a browser that takes it (several times smaller), PNG to anything else
    st, png = c(f"/api/tile?id={q}&z=0&x=0&y=0")
    assert st == 200 and png[:4] == b"\x89PNG"
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    op.open(urllib.request.Request(base + "/api/login", data=json.dumps({"name": "Sam", "password": "pw1234"}).encode(),
                                   headers={"Content-Type": "application/json", "X-TPM": "1"}), timeout=60)
    r = op.open(urllib.request.Request(base + f"/api/tile?id={q}&z=0&x=0&y=0",
                                       headers={"Accept": "image/webp,image/png,*/*"}), timeout=60)
    webp = r.read()
    assert r.headers["Content-Type"] == "image/webp" and webp[:4] == b"RIFF" and webp[8:12] == b"WEBP"
    assert len(webp) < len(png)
    first = c("/api/groundcheck?id=" + q)[1]
    n = []
    real = GC.check_project
    GC.check_project = lambda p, *a, **k: n.append(1) or real(p, *a, **k)
    try:
        assert c("/api/groundcheck?id=" + q)[1] == first and not n       # the same survey, unchanged: kept
        os.utime(site["tpm"], None)
        assert c("/api/groundcheck?id=" + q)[1] == first and n == [1]    # changed (saved again): checked again
    finally:
        GC.check_project = real
    pts = [xy for p in c("/api/survey?id=" + q)[1]["piles"] for xy in p["polygon"]]
    nd = 4 if any(abs(v) > 360 for xy in pts for v in xy) else 9        # map units: to a tenth of a mm
    assert pts and all(len(repr(v).split(".")[-1]) <= nd for xy in pts for v in xy)


def test_elevation_map(site):
    """Find stockpiles and Edit toe can show the ground's elevation in colour instead of the photo."""
    import io

    import numpy as np
    from PIL import Image
    c = client(site["url"])
    c("/api/login", {"name": "Sam", "password": "pw1234"})
    q = urllib.parse.quote(c("/api/surveys")[1]["surveys"][0]["id"])
    st, sv = c("/api/survey?id=" + q)
    assert st == 200 and sv["map"]["elev"] is True
    st, photo = c(f"/api/tile?id={q}&z=0&x=0&y=0")
    st2, elev = c(f"/api/tile?id={q}&z=0&x=0&y=0&layer=elev")
    assert st == st2 == 200 and elev[:4] == b"\x89PNG" and elev != photo
    a = np.asarray(Image.open(io.BytesIO(elev)).convert("RGBA"))
    seen = a[..., 3] > 0
    assert seen.mean() > 0.2
    # coloured (Viridis: low ground blue-purple, high ground yellow-green), not grey
    rgb = a[seen][:, :3].astype(int)
    assert np.mean(rgb.max(axis=1) - rgb.min(axis=1)) > 40
    st, lg = c("/api/elevation?id=" + q)
    assert st == 200 and len(lg["colors"]) == 11 and lg["colors"][0].startswith("#")
    assert lg["title"].startswith("Elevation (") and len(lg["ticks"]) == 5
    vals = [float(v.replace(",", "")) for _p, v in lg["ticks"]]
    assert vals == sorted(vals) and vals[-1] > vals[0]
