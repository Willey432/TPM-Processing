"""Results for every device (core/collect): a run on the processing server says which survey it is for, the
server brings finished runs into its own library, and any device can ask for a survey's results."""
import io
import os
import shutil
import zipfile

from PIL import Image

from cairn.core import collect as C
from cairn.core import serverhost as SH
from cairn.core.batch import BatchQueue, BatchRunner, Node
from cairn.core.project import Project
from cairn.engine import odm
from test_batch import FakeNode, quick_client

HOUR = 3600.0


def _library(root, piles=True):
    """A site with October's survey (piles measured) and November's (photos, not processed)."""
    import months
    from cairn.core import library as L
    from cairn.core.exif import read_image_meta
    from cairn.core.project import Stockpile
    oc = L.create_survey(root, "Granite Co", "Yard", "2026-10-30")
    oc.dsm_path = months.write(os.path.join(oc.folder, "Results"), 0)
    if piles:
        for pid, name, mat, poly in months.PREV_PILES[:4]:
            oc.stockpiles.append(Stockpile(id=pid, name=name, polygon=poly, material=mat))
        oc.apply_results(oc.compute_piles(oc.stockpiles))
    oc.save()
    oc.close()
    nov = L.create_survey(root, "Granite Co", "Yard", "2026-11-29", previous_path=oc.path)
    imgs = os.path.join(nov.folder, "Images")
    os.makedirs(imgs)
    for i in range(6):
        Image.new("RGB", (32, 24), (i, 90, 120)).save(os.path.join(imgs, f"DJI_{i:04d}.JPG"))
    nov.images_dir = imgs
    nov.images = [read_image_meta(os.path.join(imgs, f)) for f in sorted(os.listdir(imgs))]
    nov.save()
    nov.close()
    return oc.path, nov.path


def _zip(tmp_path):
    import months
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(months.write(str(tmp_path / "made"), 1), "odm_dem/dsm.tif")
    return buf.getvalue()


def _copy_library(src, dst):
    """Another computer's copy of the library (the photos stay on the computer that flew it)."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("Images"))


def test_a_run_says_which_survey_it_is_for(tmp_path):
    root = str(tmp_path / "lib")
    survey = os.path.join(root, "Granite Co", "Yard", "2026-11-29", "Yard.tpm")
    key = C.survey_key(survey, [str(tmp_path / "other"), root])
    assert key == "Granite Co/Yard/2026-11-29"
    assert C.survey_key(str(tmp_path / "elsewhere" / "x.tpm"), [root]) == ""
    name = SH.task_name("Yard", "2026-12-12", key)
    assert name.startswith("Yard 2026-12-12 [Granite Co/Yard/2026-11-29] · from ")
    j = SH.job_from_info({"uuid": "u1", "name": name, "status": {"code": 40}, "dateCreated": 1.7e12})
    assert (j.name, j.key, j.status) == ("Yard 2026-12-12", key, "finished")   # the queue shows the plain name
    old = SH.job_from_info({"uuid": "u0", "name": "Yard 2026-12-01 · from LAPTOP", "status": {"code": 40}})
    assert (old.name, old.key, old.sender) == ("Yard 2026-12-01", "", "LAPTOP")
    assert C.split_key("Odd [name] here") == ("Odd [name] here", "")


def test_which_run_a_survey_wants():
    def job(uuid, created, key="k", status="finished"):
        return SH.ServerJob(uuid=uuid, name="", sender="", status=status, progress=100, images=5, created=created,
                            run_s=60, key=key)
    a, b, c = job("a", 100), job("b", 200), job("c", 300, status="running")
    assert C.match([a, b, c], key="k") is b                    # the newest finished one sent for it
    assert C.match([a, job("x", 50, key="")], uuid="x").uuid == "x"   # (a run sent before runs said which)
    assert C.match([a], key="other") is None
    assert C.wants({"task": "", "applied": 0, "surface": False}, a)
    assert not C.wants({"task": "a", "applied": 150, "surface": True}, a)
    assert C.wants({"task": "a", "applied": 150, "surface": False}, a)   # its files never arrived
    assert C.wants({"task": "a", "applied": 150, "surface": True}, b)    # processed again since
    assert not C.wants({}, a)


def test_the_server_brings_in_a_run_another_computer_sent(tmp_path):
    """The laptop sends November; it never brings the results in (closed, or its copy didn't come up). After
    the laptop's head start the server brings them into its own library, then removes the run."""
    server_lib, laptop_lib = str(tmp_path / "server"), str(tmp_path / "laptop")
    _oc, nov_server = _library(server_lib)
    shutil.copytree(server_lib, laptop_lib)
    nov_laptop = nov_server.replace(server_lib, laptop_lib)
    node = FakeNode(_zip(tmp_path), steps=2)
    try:
        q = BatchQueue(str(tmp_path / "queue.json"))
        q.nodes.append(Node(node.url, label="Desktop"))
        key = C.survey_key(nov_laptop, [laptop_lib])
        j = q.add_survey(nov_laptop, node_url=node.url, survey_key=key)
        BatchRunner(q, client_factory=quick_client, poll_s=0.05).run_until_idle(report=lambda s: None)
        assert q.job(j.id).status == "review", q.job(j.id).message
        t = node.tasks["task1"]
        assert f"[{key}]" in t["name"]
        assert node.removed == []                    # a library survey's run is left for the server

        client = odm.NodeOdmClient(node.url, "", retries=1, retry_wait=0.01)
        col = C.Collector(roots_fn=lambda: [server_lib], client_fn=lambda: client, node_url=node.url)
        t0 = 1_000_000.0
        assert col.run_once(now=t0) == []            # the laptop's turn first
        assert not C.read_state(nov_server)["surface"]
        assert col.run_once(now=t0 + 31 * 60) == [key]
        st = C.read_state(nov_server)
        assert st["surface"] and st["task"] == "task1"
        p = Project.load(nov_server)
        try:
            assert {"Sand A", "North 57", "Screenings"} <= {s.name for s in p.stockpiles}   # found from October
            assert all(s.result is not None for s in p.stockpiles)
            assert len(p.images) == 6                 # (the photos aren't on the server: their list is kept)
            assert p.processing["preset"] and p.report.piles_checked == "no"
            assert p.processing["run_s"] == 1                 # the server's own processing time (1 s here)
        finally:
            p.close()
        assert os.path.exists(os.path.join(os.path.dirname(nov_server), "processing_log.txt"))
        assert col.run_once(now=t0 + 62 * 60) == []  # in the library for good: off the server's disk
        assert node.removed == ["task1"]
        # a computer whose copy came down from the library before it got to its own download: it isn't
        # downloaded again
        assert C.already_applied(nov_server, "task1") and not C.already_applied(nov_server, "task9")
        late = q.add_survey(nov_server, node_url=node.url, survey_key=key)
        late.status, late.task_uuid = "downloading", "task1"
        BatchRunner(q, client_factory=quick_client, poll_s=0.05)._download(late, client)
        assert late.status == "review" and late.message == "Results brought in by the server"
    finally:
        node.close()


def test_get_results_from_server_on_any_computer(tmp_path):
    """A third computer (no hub) asks for November's results: it finds the run on the server and brings it in.
    Asking the server through the hub: it collects at once, then the files come down."""
    server_lib, other_lib = str(tmp_path / "server"), str(tmp_path / "other")
    _oc, nov_server = _library(server_lib)
    _copy_library(server_lib, other_lib)
    nov_other = nov_server.replace(server_lib, other_lib)
    node = FakeNode(_zip(tmp_path), steps=1)
    try:
        q = BatchQueue(str(tmp_path / "queue.json"))
        q.nodes.append(Node(node.url))
        q.add_survey(nov_server, node_url=node.url, survey_key=C.survey_key(nov_server, [server_lib]))
        # (sent, and the sender went away before bringing anything in)
        j = q.jobs[0]
        client = quick_client(q.nodes[0])
        uuid = client.init_task(SH.task_name("Yard", "2026-12-12", j.survey_key), odm.OdmOptions())
        node.tasks[uuid]["committed"] = True
        node.tasks[uuid]["polls"] = 5

        key = C.survey_key(nov_other, [other_lib])
        msg = C.get_results(nov_other, nodes=[(node.url, "")], key=key,
                            progress=lambda pc, m: None)
        assert "brought in" in msg, msg
        assert C.read_state(nov_other)["surface"]
        assert C.get_results(nov_other, nodes=[(node.url, "")], key=key).startswith("This survey already has")
        nothing = str(tmp_path / "nothing")
        _library(nothing)
        lone = os.path.join(nothing, "Granite Co", "Yard", "2026-11-29", os.path.basename(nov_server))
        assert C.get_results(lone, nodes=[(node.url, "")], key="Granite Co/Yard/1999-01-01") == C.NOT_FOUND

        # through the hub: the server works, this computer polls, then the files come down
        class Hub:
            def __init__(self):
                self.asked, self.polls = [], 0

            def collect(self, rel):
                self.asked.append(rel)
                return {"state": "looking", "progress": 0}

            def collect_state(self, rel):
                self.polls += 1
                return {"state": "working", "progress": 50, "message": "Downloading"} if self.polls < 2 \
                    else {"state": "ready", "progress": 100}
        hub, fetched = Hub(), []
        mirror = str(tmp_path / "mirror")
        _copy_library(server_lib, mirror)
        nov_m = nov_server.replace(server_lib, mirror)
        said = []
        msg = C.get_results(nov_m, hub=hub, folder="Granite Co/Yard/2026-11-29", fetch=lambda: fetched.append(1),
                            progress=lambda pc, m: said.append(m), sleep=lambda s: None)
        assert hub.asked == ["Granite Co/Yard/2026-11-29"] and len(fetched) == 2
        assert "brought into the library" in msg and any(m.startswith("On the server") for m in said)
    finally:
        node.close()


def test_the_server_answers_get_results_through_the_hub(tmp_path, monkeypatch):
    from cairn.core import hub as H
    from cairn.web import server as WS
    lib = str(tmp_path / "lib")
    _oc, nov = _library(lib, piles=False)
    monkeypatch.setattr(WS.App, "hub_token", staticmethod(lambda: "tok"))
    monkeypatch.setattr(WS.App, "_local_node", lambda self: None)          # NodeODM not running
    srv = WS.make_server(lib, port=0, host="127.0.0.1")
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = H.HubClient(f"http://127.0.0.1:{srv.server_address[1]}", "tok")
        rel = "Granite Co/Yard/2026-11-29"
        assert c.collect(rel)["state"] == "looking"
        srv.app.collector().run_once()
        s = c.collect_state(rel)
        assert s["state"] == "failed" and "not running" in s["message"]
        try:
            c.collect("../outside")
            raise AssertionError("a path outside the library was taken")
        except H.HubError:
            pass
    finally:
        srv.shutdown()
