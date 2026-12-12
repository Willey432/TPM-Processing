"""Batch queue tests against a fake NodeODM server (no real photogrammetry)."""
import io
import json
import os
import re
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from PIL import Image

from cairn import is_project_file
from cairn.core.batch import BatchQueue, BatchRunner, Node, deliver
from cairn.core.project import Project
from cairn.engine import odm
from cairn.engine.odm import parse_extra_args


# ------------------------------------------------------------- fake server
class FakeNode:
    """Speaks enough of the NodeODM API. Each task needs `steps` polls to finish.

    Like NodeODM, errors come back as {"error": …} with HTTP 200. Switches for the
    network trouble a laptop sees: `offline` (every request is dropped), `drop_upload_at`
    (that upload request is dropped and the server goes offline), `forget_at_upload` (at
    that upload request the server has lost the half-sent task) and `drop_commit_answer`
    (the commit goes through but its answer is lost)."""

    def __init__(self, zip_bytes: bytes, steps: int = 3, fail: bool = False):
        self.zip_bytes, self.steps, self.fail = zip_bytes, steps, fail
        self.tasks = {}
        self.removed, self.cancelled = [], []
        self.lock = threading.Lock()
        self.offline = False
        self.drop_upload_at = None
        self.forget_at_upload = None
        self.drop_commit_answer = False
        self.flip_tasks = set()             # tasks whose run comes out upside down (ODM's flipped Z-axis)
        self.ignore_options = False         # an old/odd server that drops the init settings
        self.uploads = 0                    # upload requests received
        self.upload_starts = []             # (task, first photo name) of each upload request
        self.committed_twice = 0
        node = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _drop(self):
                """Hang up without an answer (what the client sees when the network goes)."""
                self.close_connection = True

            def _json(self, obj, code=200):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def _body(self):
                n = int(self.headers.get("Content-Length", 0))
                return self.rfile.read(n) if n else b""

            def do_POST(self):
                u = urlparse(self.path)
                body = self._body()
                parts = u.path.strip("/").split("/")
                with node.lock:
                    if node.offline:
                        return self._drop()
                    if u.path == "/task/new/init":
                        node.made = getattr(node, "made", 0) + 1
                        uid = f"task{node.made}"
                        # like NodeODM: the init form is read only as multipart form data
                        ctype = self.headers.get("Content-Type", "")
                        form = {}
                        if ctype.startswith("multipart/form-data") and not node.ignore_options:
                            for k, v in re.findall(rb'name="([^"]+)"\r\n\r\n(.*?)\r\n--', body, re.S):
                                form[k.decode()] = [v.decode()]
                        node.init_types = getattr(node, "init_types", []) + [ctype.split(";")[0]]
                        node.tasks[uid] = {"images": 0, "files": set(), "polls": 0, "committed": False,
                                           "options": json.loads(form.get("options", ["[]"])[0]),
                                           "outputs": json.loads(form.get("outputs", ["null"])[0]),
                                           "skip_post": form.get("skipPostProcessing", [""])[0],
                                           "name": form.get("name", [""])[0], "created": time.time() * 1000}
                        return self._json({"uuid": uid})
                    if parts[:3] == ["task", "new", "upload"]:
                        node.uploads += 1
                        if node.uploads == node.drop_upload_at:
                            node.offline = True
                            return self._drop()
                        if node.uploads == node.forget_at_upload:
                            node.tasks.pop(parts[3], None)          # e.g. the server was reset
                        t = node.tasks.get(parts[3])
                        if t is None or t["committed"]:
                            return self._json({"error": "Invalid uuid (not found)"})
                        names = [n.decode() for n in re.findall(rb'filename="([^"]+)"', body)]
                        node.upload_starts.append((parts[3], names[0] if names else ""))
                        t["files"] |= set(names)                    # a photo sent twice overwrites itself
                        t["images"] = len(t["files"])
                        return self._json({"success": True})
                    if parts[:3] == ["task", "new", "commit"]:
                        t = node.tasks.get(parts[3])
                        if t is None or t["committed"]:
                            node.committed_twice += 1
                            return self._json({"error": "Invalid uuid (not found)"})
                        t["committed"] = True
                        if node.drop_commit_answer:
                            node.drop_commit_answer = False
                            return self._drop()
                        return self._json({"uuid": parts[3]})
                    if u.path in ("/task/remove", "/task/cancel"):
                        uid = parse_qs(body.decode())["uuid"][0]
                        (node.removed if u.path.endswith("remove") else node.cancelled).append(uid)
                        return self._json({"success": True})
                self._json({"error": "?"}, 404)

            def do_GET(self):
                u = urlparse(self.path)
                parts = u.path.strip("/").split("/")
                if node.offline:
                    return self._drop()
                if u.path == "/info":
                    return self._json({"version": "fake", "engineVersion": "x"})
                if u.path == "/task/list":
                    with node.lock:
                        return self._json([{"uuid": k} for k, t in node.tasks.items()
                                           if t["committed"] and k not in node.removed])
                with node.lock:
                    t = node.tasks.get(parts[1]) if len(parts) > 1 else None
                    if t is None or not t["committed"]:
                        return self._json({"error": f"{parts[1] if len(parts) > 1 else ''} not found"})
                    if parts[2] == "info":
                        t["polls"] += 1
                        done = t["polls"] >= node.steps
                        code = (30 if node.fail else 40) if done else 20
                        return self._json({"status": {"code": code, "errorMessage": "out of memory" if node.fail else ""},
                                           "progress": 100 if done else 100 * t["polls"] / node.steps,
                                           "imagesCount": t["images"], "options": t["options"],
                                           "uuid": parts[1], "name": t.get("name", ""),
                                           "dateCreated": t.get("created", 0), "processingTime": 1000})
                    if parts[2] == "output":
                        line = int(parse_qs(u.query).get("line", ["0"])[0])
                        allv = ["Running opensfm stage", "Running openmvs stage", "Running odm_dem stage"]
                        if parts[1] in node.flip_tasks:
                            allv[0] = "[WARNING] Negative GSD estimated, this might indicate a flipped Z-axis."
                        return self._json(allv[line:min(t["polls"], 3)])
                    if parts[2] == "download":
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(node.zip_bytes)))
                        self.end_headers()
                        self.wfile.write(node.zip_bytes)
                        return
                self._json({"error": "?"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    from cairn.demo import make_demo
    d = tmp_path_factory.mktemp("demo")
    proj = make_demo(str(d), cell=0.2)
    out = d / "outputs"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:     # what NodeODM's all.zip holds
        z.write(out / "dsm.tif", "odm_dem/dsm.tif")
        z.write(out / "dtm.tif", "odm_dem/dtm.tif")
        z.write(out / "orthomosaic.tif", "odm_orthophoto/odm_orthophoto.tif")
    imgs = d / "flight"
    (imgs / "DCIM" / "100MEDIA").mkdir(parents=True)
    for i in range(45):
        Image.new("RGB", (32, 24), (i, 90, 120)).save(imgs / "DCIM" / "100MEDIA" / f"DJI_{i:04d}.JPG")
    return {"project": proj, "zip": buf.getvalue(), "images": str(imgs)}


def wait_for(cond, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.2)
    return False


def make_queue(tmp_path, node):
    q = BatchQueue(str(tmp_path / "queue.json"))
    q.nodes.append(Node(node.url, slots=1))
    q.settings.output_root = str(tmp_path / "Sites")
    q.settings.delivery_root = str(tmp_path / "Deliver")
    q.settings.company = "Acme Aerial"
    return q


# ----------------------------------------------------------------- tests
def test_parse_extra_args():
    o = parse_extra_args("--split 400 --split-overlap=100 --fast-orthophoto --crop 0.5 --pc-filter x")
    d = {x["name"]: x["value"] for x in o}
    assert d == {"split": 400, "split-overlap": 100, "fast-orthophoto": True, "crop": 0.5, "pc-filter": "x"}


def test_auto_split_for_big_sites(tmp_path):
    q = BatchQueue(str(tmp_path / "q.json"))
    r = BatchRunner(q)
    j = q.add_job("Big", str(tmp_path))
    names = lambda n: {x["name"] for x in __import__("cairn.engine.odm", fromlist=["x"]).nodeodm_options(r.options(j, n))}
    assert "split" not in names(800)
    assert {"split", "split-overlap"} <= names(2500)


def test_two_sites_end_to_end(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=3)
    try:
        q = make_queue(tmp_path, node)
        a = q.add_job("North Pit", demo["images"], customer="Granite Co")       # no template: auto-detect
        b = q.add_job("Demo Quarry", demo["images"], template=demo["project"])  # last month's survey
        r = BatchRunner(q, poll_s=0.05)
        r.run_until_idle(report=lambda s: None)
        q2 = BatchQueue.load(q.path)                 # everything was persisted
        a, b = q2.job(a.id), q2.job(b.id)
        assert a.status == "review", a.message
        assert b.status == "review", b.message
        assert all(t["images"] == 45 and t["committed"] for t in node.tasks.values())
        assert sorted(node.removed) == ["task1", "task2"]          # node disk freed
        pa = Project.load(a.project_path)
        assert len(pa.stockpiles) == 7                             # auto-detected
        assert pa.report.customer == "Granite Co" and pa.report.company == "Acme Aerial"
        assert any("auto-detected" in n for n in a.review_notes)
        assert all(p.result is not None for p in pa.stockpiles)
        assert any(f.endswith("_Stockpiles.pdf") for f in a.report_files)
        assert all(os.path.exists(f) for f in a.report_files)
        pb = Project.load(b.project_path)
        tpl = Project.load(demo["project"])
        assert [p.name for p in pb.stockpiles] == [p.name for p in tpl.stockpiles]
        assert [p.material for p in pb.stockpiles] == [p.material for p in tpl.stockpiles]
        assert pb.report.customer == tpl.report.customer
        assert any("_CutFill.pdf" in f for f in b.report_files)    # change report vs last survey
        # volumes from the reused toes match the template's
        for p, t in zip(pb.stockpiles, tpl.stockpiles):
            if t.result:
                assert abs(p.result.cut_m3 - t.result.cut_m3) / t.result.cut_m3 < 0.05
        # site history: next month's job for this site picks its template automatically
        c = q2.add_job("North Pit", demo["images"])
        assert c.template == a.project_path and c.customer == "Granite Co"
        dest = deliver(q2, a)
        assert q2.job(a.id).status == "delivered"
        assert os.path.exists(os.path.join(dest, os.path.basename(a.report_files[0])))
        assert "Granite_Co" in dest and os.path.basename(dest).startswith("North_Pit_")
    finally:
        node.close()


def test_resume_after_restart(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=40)
    try:
        q = make_queue(tmp_path, node)
        j = q.add_job("Resume Site", demo["images"], auto_detect=False)
        r = BatchRunner(q, poll_s=0.05)
        r.start()
        assert wait_for(lambda: q.job(j.id).status == "processing" and q.job(j.id).log_line >= 1)
        r.stop(wait=True)                               # the program is closed mid-processing
        assert q.job(j.id).status == "processing"
        node.steps = 3                                  # meanwhile the server finishes
        q2 = BatchQueue.load(q.path)
        BatchRunner(q2, poll_s=0.05).run_until_idle(report=lambda s: None)
        j2 = q2.job(j.id)
        assert j2.status == "review", j2.message
        assert len(node.tasks) == 1                     # it was not uploaded again
        assert j2.summary == "No piles"
    finally:
        node.close()


def test_failure_and_cancel(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=2, fail=True)
    try:
        q = make_queue(tmp_path, node)
        q.settings.prefetch = False
        bad = q.add_job("Bad Site", demo["images"])
        later = q.add_job("Later Site", demo["images"])
        r = BatchRunner(q, poll_s=0.05)
        r.cancel(later.id)                              # cancel before it starts
        r.run_until_idle(report=lambda s: None)
        assert q.job(bad.id).status == "failed" and "out of memory" in q.job(bad.id).message
        assert q.job(later.id).status == "cancelled"
        assert os.path.exists(q.job(bad.id).log_path)
        q.retry_job(bad.id)
        assert q.job(bad.id).status == "queued"
        # cancel while processing on the server
        node.fail, node.steps = False, 500
        r = BatchRunner(q, poll_s=0.05)
        r.start()
        assert wait_for(lambda: q.job(bad.id).status == "processing")
        r.cancel(bad.id)
        assert wait_for(lambda: q.job(bad.id).status == "cancelled")
        r.stop(wait=True)
        assert q.job(bad.id).task_uuid in node.cancelled
    finally:
        node.close()


def test_docker_run_has_stable_name(tmp_path):
    from cairn.engine import odm
    wd = str(tmp_path / "processing")
    cmd = odm.docker_command(wd, odm.OdmOptions())
    name = cmd[cmd.index("--name") + 1]
    assert name == odm.container_name(wd) == odm.container_name(wd + os.sep + ".")
    assert name != odm.container_name(str(tmp_path / "other"))


# ------------------------------------- laptop -> desktop server over a flaky network
def quick_client(n):
    """Few, fast retries inside one request: outages are left to the runner to wait out."""
    return odm.NodeOdmClient(n.url, n.token, retries=1, retry_wait=0.01)


class Resp:
    """Just enough of a requests.Response for NodeOdmClient._json."""

    def __init__(self, code, obj=None, text=""):
        self.status_code, self._obj, self.text = code, obj, text

    def json(self):
        if self._obj is None:
            raise ValueError("not JSON")
        return self._obj

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code), response=self)


def test_server_answers_read_like_nodeodm():
    j = odm.NodeOdmClient._json
    assert j(Resp(200, {"uuid": "abc"})) == {"uuid": "abc"}
    with pytest.raises(odm.TaskGone):
        j(Resp(200, {"error": "8a2b not found"}))              # NodeODM: unknown task, HTTP 200
    with pytest.raises(odm.TaskGone):
        j(Resp(200, {"error": "Invalid uuid (not found)"}))
    with pytest.raises(odm.TaskGone):
        j(Resp(404, {"error": "no task"}))                     # the same from a 404
    with pytest.raises(odm.NodeOdmError, match="token"):
        j(Resp(200, {"error": "Invalid authentication token"}))
    with pytest.raises(odm.NodeOdmError, match="Unexpected"):
        j(Resp(200, None, "<html>captive portal</html>"))     # e.g. a hotel wifi login page
    with pytest.raises(Exception) as e:
        j(Resp(502, None, "<html>Bad gateway</html>"))         # restarting: try again later
    assert odm.is_network_error(e.value)
    with pytest.raises(Exception) as e:
        j(Resp(401, None, "Unauthorized"))
    assert not odm.is_network_error(e.value)


def test_unique_names():
    paths = [os.path.join("f", "100MEDIA", "DJI_0001.JPG"), os.path.join("f", "101MEDIA", "dji_0001.jpg"),
             os.path.join("f", "100MEDIA", "DJI_0002.JPG"), os.path.join("f", "x", "100MEDIA_DJI_0001.JPG")]
    names = odm.unique_names(paths)
    assert names[:3] == ["100MEDIA_DJI_0001.JPG", "101MEDIA_dji_0001.jpg", "DJI_0002.JPG"]
    assert len({n.lower() for n in names}) == 4                # no photo overwrites another


def test_upload_resumes_after_the_network_drops(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=3)
    node.drop_upload_at = 3                     # the connection goes after 20 of the 45 photos
    try:
        q = make_queue(tmp_path, node)
        j = q.add_job("Flaky Site", demo["images"], auto_detect=False)
        r = BatchRunner(q, client_factory=quick_client, poll_s=0.05)
        r.start()
        try:
            assert wait_for(lambda: q.job(j.id).offline_since != "")
            time.sleep(1.0)
            jj = q.job(j.id)
            # photos go up several batches at once: the upload carries on after the last photo before
            # the first batch that didn't arrive (all of them if that was the very first)
            sent = jj.uploaded
            assert jj.status == "uploading" and sent in (0, 10, 20), jj.message     # waiting, not failed
            assert "not reachable" in jj.message and "the upload carries on" in jj.message
            node.offline = False                # back on a network
            assert wait_for(lambda: q.job(j.id).status == "review"), q.job(j.id).message
        finally:
            r.stop(wait=True)
        jj = q.job(j.id)
        assert jj.offline_since == ""
        assert list(node.tasks) == ["task1"] and jj.task_uuid == "task1"        # the same task
        assert node.tasks["task1"]["images"] == 45 and node.tasks["task1"]["committed"]
        starts = [n for _t, n in node.upload_starts]
        assert {f"DJI_{i:04d}.JPG" for i in (0, 10, 20, 30, 40)} <= set(starts)   # every photo went up
        assert starts.count(f"DJI_{sent:04d}.JPG") >= 1
        with open(jj.log_path, encoding="utf-8") as f:
            log = f.read()
        assert "reachable again" in log
        if sent:
            assert f"Resuming the upload at photo {sent + 1}" in log
    finally:
        node.close()


def test_server_out_of_reach_while_processing(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=12)
    try:
        q = make_queue(tmp_path, node)
        j = q.add_job("Overnight Site", demo["images"], auto_detect=False)
        r = BatchRunner(q, client_factory=quick_client, poll_s=0.05)
        r.start()
        try:
            assert wait_for(lambda: q.job(j.id).status == "processing" and q.job(j.id).log_line >= 1)
            node.offline = True                 # the laptop is closed / leaves the network
            assert wait_for(lambda: q.job(j.id).offline_since != "")
            time.sleep(1.5)
            jj = q.job(j.id)
            assert jj.status == "processing" and "not reachable" in jj.message, jj.message
            node.offline = False
            assert wait_for(lambda: q.job(j.id).status == "review"), q.job(j.id).message
        finally:
            r.stop(wait=True)
        assert q.job(j.id).offline_since == "" and len(node.tasks) == 1
    finally:
        node.close()


def test_upload_starts_again_when_the_server_lost_it(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=2)
    node.forget_at_upload = 3                   # the server was reset during the upload
    node.drop_commit_answer = True              # and the answer to "start processing" is lost
    try:
        q = make_queue(tmp_path, node)
        j = q.add_job("Reset Site", demo["images"], auto_detect=False)
        BatchRunner(q, client_factory=quick_client, poll_s=0.05).run_until_idle(report=lambda s: None)
        jj = q.job(j.id)
        assert jj.status == "review", jj.message
        assert list(node.tasks) == ["task2"] and jj.task_uuid == "task2"
        assert node.tasks["task2"]["images"] == 45
        assert node.committed_twice == 1        # the commit was sent again, and that was fine
        with open(jj.log_path, encoding="utf-8") as f:
            assert "starting the upload again" in f.read()
    finally:
        node.close()


def test_task_gone_from_the_server(tmp_path, demo):
    node = FakeNode(demo["zip"], steps=500)
    try:
        q = make_queue(tmp_path, node)
        j = q.add_job("Lost Site", demo["images"], auto_detect=False)
        r = BatchRunner(q, client_factory=quick_client, poll_s=0.05)
        r.start()
        try:
            assert wait_for(lambda: q.job(j.id).status == "processing")
            with node.lock:
                node.tasks.clear()              # removed on the server, or cleaned up after 14 days
            assert wait_for(lambda: q.job(j.id).status == "failed")
        finally:
            r.stop(wait=True)
        assert "no longer has this task" in q.job(j.id).message
    finally:
        node.close()


def test_survey_processed_on_the_chosen_server(tmp_path):
    """Projects › New survey… › "Process them on Desktop": the photos go to that server and the
    results, piles and reports come back into the survey's own folder and project."""
    import months
    from cairn.core import library as L
    from cairn.core.exif import read_image_meta
    from cairn.core.project import Stockpile
    root = str(tmp_path / "TPM Processing Surveys")
    oc = L.create_survey(root, "Granite Co", "Yard", "2026-10-30")
    oc.dsm_path = months.write(os.path.join(oc.folder, "Results"), 0)
    for pid, name, mat, poly in months.PREV_PILES[:4]:
        oc.stockpiles.append(Stockpile(id=pid, name=name, polygon=poly, material=mat))
    oc.apply_results(oc.compute_piles(oc.stockpiles))
    oc.save()
    oc.close()
    nov = L.create_survey(root, "Granite Co", "Yard", "2026-11-29", previous_path=oc.path)
    imgs = os.path.join(nov.folder, "Images")
    os.makedirs(imgs)
    for i in range(12):
        Image.new("RGB", (32, 24), (i, 90, 120)).save(os.path.join(imgs, f"DJI_{i:04d}.JPG"))
    nov.images_dir = imgs
    nov.images = [read_image_meta(os.path.join(imgs, f)) for f in sorted(os.listdir(imgs))]
    nov.save()
    nov.close()
    folder = os.path.dirname(os.path.abspath(nov.path))
    buf = io.BytesIO()                          # what the desktop makes: November's surface
    with zipfile.ZipFile(buf, "w") as z:
        z.write(months.write(str(tmp_path / "made"), 1), "odm_dem/dsm.tif")
    office, desktop = FakeNode(buf.getvalue(), steps=2), FakeNode(buf.getvalue(), steps=2)
    try:
        q = BatchQueue(str(tmp_path / "queue.json"))
        q.nodes += [Node(office.url, label="Office"), Node(desktop.url, label="Desktop")]
        j = q.add_survey(nov.path, node_url=desktop.url)
        assert q.add_survey(nov.path, node_url=desktop.url).id == j.id      # sent once
        assert (j.out_dir, j.customer, j.site) == (folder, "Granite Co", "Yard")
        assert j.template == os.path.abspath(oc.path) and j.images_dir == imgs
        BatchRunner(q, client_factory=quick_client, poll_s=0.05).run_until_idle(report=lambda s: None)
        jj = q.job(j.id)
        assert jj.status == "review", jj.message
        assert not office.tasks and list(desktop.tasks) == ["task1"]          # the chosen server
        t = desktop.tasks["task1"]
        assert t["images"] == 12 and t["skip_post"] == "true" and "odm_dem/dsm.tif" in t["outputs"]
        assert {"name": "dsm", "value": True} in t["options"]                # the settings arrived
        assert desktop.init_types == ["multipart/form-data"]
        assert jj.project_path == os.path.abspath(nov.path)
        assert [f for f in os.listdir(folder) if is_project_file(f)] == [os.path.basename(nov.path)]
        p = Project.load(nov.path)
        try:
            assert os.path.normcase(p.dsm_path).startswith(os.path.normcase(os.path.join(folder, "processing")))
            assert p.previous_survey == os.path.abspath(oc.path)
            assert {"Sand A", "North 57", "Screenings"} <= {s.name for s in p.stockpiles}
            assert all(s.result is not None for s in p.stockpiles)
            assert p.report.customer == "Granite Co" and p.report.survey_date == "2026-11-29"
            assert p.report.piles_checked == "no"       # found by the server: still to be checked
        finally:
            p.close()
        assert jj.report_files == []                    # the report is made on the Report page

        # processed again at a higher quality (Projects › Process again at): the survey's own piles stay
        p = Project.load(nov.path)
        p.stockpiles[0].name = "Checked by hand"
        dropped = p.stockpiles.pop().name
        kept = [s.name for s in p.stockpiles]
        p.save()
        p.close()
        again = q.add_survey(nov.path, node_url=desktop.url, preset="max")
        assert again.id != j.id and again.preset == "max"
        BatchRunner(q, client_factory=quick_client, poll_s=0.05).run_until_idle(report=lambda s: None)
        assert q.job(again.id).status == "review", q.job(again.id).message
        t2 = desktop.tasks["task2"]
        assert {"name": "pc-quality", "value": "ultra"} in t2["options"]     # Maximum detail
        p = Project.load(nov.path)
        try:
            assert [s.name for s in p.stockpiles] == kept and dropped not in kept
            assert all(s.result is not None for s in p.stockpiles)          # measured on the new surface
            assert p.processing["preset"] == "max"
        finally:
            p.close()
    finally:
        office.close()
        desktop.close()


def test_server_that_ignores_settings_is_stopped_at_once(tmp_path):
    """If the server runs on ODM's defaults (no DSM) the task is stopped right after the commit,
    with a plain message, instead of 'finishing' without a surface much later."""
    from cairn.engine import odm
    node = FakeNode(b"", steps=50)
    node.ignore_options = True
    imgs = tmp_path / "imgs"
    imgs.mkdir()
    for i in range(3):
        Image.new("RGB", (32, 24), (i, 90, 120)).save(str(imgs / f"DJI_{i:04d}.JPG"))
    try:
        c = odm.NodeOdmClient(node.url, retries=0)
        with pytest.raises(odm.NodeOdmError, match="ignored"):
            c.create("Site", sorted(str(p) for p in imgs.iterdir()), odm.OdmOptions())
        assert node.cancelled == ["task1"] and node.removed == ["task1"]
    finally:
        node.close()


def test_a_run_that_comes_out_upside_down_is_sent_again(tmp_path, demo, monkeypatch):
    from cairn.engine import odm
    monkeypatch.setitem(odm.SPEED_OPTIONS, "sfm-algorithm", "triangulation")   # the old fast default
    node = FakeNode(demo["zip"], steps=3)
    node.flip_tasks = {"task1"}
    try:
        q = make_queue(tmp_path, node)
        a = q.add_job("Tulsa", demo["images"], customer="Lone Star")
        BatchRunner(q, poll_s=0.05).run_until_idle(report=lambda s: None)
        a = BatchQueue.load(q.path).job(a.id)
        assert a.status == "review", a.message
        assert "task1" in node.removed
        assert {"name": "sfm-algorithm", "value": "incremental"} in node.tasks["task2"]["options"]
        assert "--sfm-algorithm incremental" in a.extra_args
    finally:
        node.close()


def test_a_damaged_photo_is_left_out(tmp_path, demo):
    import shutil
    from cairn.core.exif import damaged_photos
    imgs = tmp_path / "flight"
    shutil.copytree(demo["images"], imgs)
    bad = imgs / "DCIM" / "100MEDIA" / "DJI_0007.JPG"
    big = tmp_path / "big.jpg"
    Image.new("RGB", (640, 480), (200, 10, 10)).save(big, quality=95)
    bad.write_bytes(big.read_bytes()[:2000])                 # cut off while copying
    assert damaged_photos([str(bad), str(big)]) == [str(bad)]
    node = FakeNode(demo["zip"], steps=2)
    try:
        q = make_queue(tmp_path, node)
        a = q.add_job("Tulsa", str(imgs), customer="Lone Star")
        BatchRunner(q, poll_s=0.05).run_until_idle(report=lambda s: None)
        a = BatchQueue.load(q.path).job(a.id)
        assert a.status == "review", a.message
        assert node.tasks["task1"]["images"] == 44
        assert "DJI_0007.JPG" in open(a.log_path).read() if getattr(a, "log_path", "") else True
    finally:
        node.close()
