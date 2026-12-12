"""Sending a flight's photos from a phone (core/phone_send + the web page's routes) to the server's NodeODM."""
import io
import json
import os
import threading
import time
import urllib.request

import pytest
from PIL import Image

from cairn.core import collect as C
from cairn.core import phone_send as PS
from cairn.core.project import Project
from cairn.engine import odm
from test_batch import FakeNode
from test_collect import _zip


def _photo(i: int, gps: bool = True) -> bytes:
    im = Image.new("RGB", (32, 24), (i, 90, 120))
    ex = Image.Exif()
    ex[0x010F] = "DJI"
    ex.get_ifd(0x8769)[0x9003] = "2026:12:10 10:%02d:00" % (i % 60)
    if gps:
        g = ex.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = "N", (30.0, 10.0, 5.0 + i / 100), "W", (95.0, 30.0, 2.0)
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex)
    return b.getvalue()


def _up(u, uid, names, gps=True):
    for i, n in enumerate(names):
        data = _photo(i, gps)
        u.put(uid, n, io.BytesIO(data), len(data))


@pytest.mark.parametrize("flip", [False, True])
def test_photos_from_a_phone_become_a_survey_processing_on_the_server(tmp_path, flip, monkeypatch):
    from cairn.engine import odm
    monkeypatch.setitem(odm.SPEED_OPTIONS, "sfm-algorithm", "triangulation")   # the old fast default
    root = str(tmp_path / "lib")
    os.makedirs(root)
    node = FakeNode(_zip(tmp_path), steps=1)
    if flip:
        node.flip_tasks = {"task1"}             # the first run comes out upside down
    expected = []

    class Col:
        def expect(self, key):
            expected.append(key)
    try:
        client = odm.NodeOdmClient(node.url, "", retries=1, retry_wait=0.01)
        u = PS.Uploads(root, lambda: client, Col(), node_url=node.url)
        uid = u.new("Lone Star Paving", "Angleton", "", "volumetric", who="Garrett")
        names = [f"DJI_{i:04d}.JPG" for i in range(8)]
        _up(u, uid, names[:5])
        assert sorted(u.status(uid)["photos"]) == names[:5]          # what a phone that lost signal is told
        _up(u, uid, names[5:])
        with pytest.raises(ValueError):
            u.put(uid, "notes.txt", io.BytesIO(b"x"), 1)
        u.start(uid)
        for _ in range(200):
            st = u.status(uid)
            if st["state"] in ("processing", "failed"):
                break
            time.sleep(0.05)
        assert st["state"] == "processing", st
        sid = st["survey"]
        assert sid.startswith("Lone Star Paving/Angleton/") and "2026-12-10" in sid      # dated from the photos
        path = os.path.join(root, *sid.split("/"))
        p = Project.load(path)
        try:
            assert len(p.images) == 8 and all(os.path.exists(m.path) for m in p.images)
            assert p.processing["task"] == "task1" and p.processing["preset"] == "volumetric"
        finally:
            p.close()
        t = node.tasks["task1"]
        assert t["images"] == 8 and "Garrett (phone)" in t["name"]
        key = C.survey_key(path, [root])
        assert f"[{key}]" in t["name"] and expected == [key]
        assert not os.path.exists(os.path.join(root, PS.DIR, uid))   # the upload's folder is cleared
        # the server brings the results in as soon as the run is done (no sender to wait for)
        col = C.Collector(roots_fn=lambda: [root], client_fn=lambda: client, node_url=node.url,
                          resend_fn=u.resend)
        col.expect(key)
        if flip:
            assert col.run_once() == []                      # not brought in: sent again, carefully
            assert "task1" in node.removed and "upside down" in col.status(key)["message"]
            assert {"name": "sfm-algorithm", "value": "incremental"} in node.tasks["task2"]["options"]
        got = []
        for _ in range(50):
            got = col.run_once()
            if got:
                break
            time.sleep(0.1)
        assert got == [key]
        # "doesn't look right": processed again from the phone, careful alignment; the old results stay
        # until the new ones are in, then the survey takes them
        n0 = len(node.tasks)
        uuid = u.reprocess(path, key, "standard", careful=True, who="Garrett")
        assert expected[-1] == key                       # (on the server: told to the real collector)
        col.expect(key)
        assert len(node.tasks) == n0 + 1
        assert {"name": "sfm-algorithm", "value": "incremental"} in node.tasks[uuid]["options"]
        st = C.read_state(path)
        assert st["task"] == uuid and st["pending"] and st["surface"]
        got = []
        for _ in range(50):
            got = col.run_once()
            if got:
                break
            time.sleep(0.1)
        assert got == [key]
        st = C.read_state(path)
        assert st["task"] == uuid and not st["pending"] and st["surface"]
        assert C.read_state(path)["surface"]
    finally:
        node.close()


def test_photos_without_their_location_are_refused(tmp_path):
    root = str(tmp_path / "lib")
    os.makedirs(root)
    u = PS.Uploads(root, lambda: None)
    uid = u.new("Acme", "Pit", preset="standard")
    _up(u, uid, [f"IMG_{i}.jpg" for i in range(6)], gps=False)
    with pytest.raises(RuntimeError, match="Files app"):
        u.send_now(uid, u._meta(uid))
    with pytest.raises(ValueError):
        u.new("", "Pit")
    assert u.status("../../etc")["state"] == "gone"                # (never a path outside the uploads)
    with pytest.raises(ValueError):
        u.put("../../etc", "a.jpg", io.BytesIO(b"x"), 1)


def test_the_web_page_takes_photos(tmp_path, monkeypatch):
    from cairn.core import users as U
    from cairn.web import server as WS
    root = str(tmp_path / "lib")
    os.makedirs(root)
    srv = WS.make_server(root, port=0, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        U.add_user(srv.app.users_path, "Garrett", "secret1")

        def call(path, body=None, raw=None, cookie=""):
            data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
            r = urllib.request.Request(base + path, data=data, headers={"X-TPM": "1", "Cookie": cookie,
                                                                         "Content-Type": "application/json"})
            with urllib.request.urlopen(r) as resp:
                return json.loads(resp.read()), resp.headers.get("Set-Cookie", "")
        _, ck = call("/api/login", {"name": "Garrett", "password": "secret1"})
        ck = ck.split(";")[0]
        d, _ = call("/api/send/new", {"customer": "Acme", "site": "Pit", "preset": "draft"}, cookie=ck)
        uid = d["id"]
        r, _ = call(f"/api/send/photo?id={uid}&name=DJI_0001.JPG", raw=_photo(1), cookie=ck)
        assert r["count"] == 1
        st, _ = call(f"/api/send?id={uid}", cookie=ck)
        assert st["state"] == "receiving" and list(st["photos"]) == ["DJI_0001.JPG"]
        assert st["meta"]["who"] == "Garrett" and st["meta"]["preset"] == "draft"
        with pytest.raises(urllib.error.HTTPError) as e:                # signed out: nothing
            call("/api/send/new", {"customer": "Acme", "site": "Pit"})
        assert e.value.code == 401
    finally:
        srv.shutdown()
