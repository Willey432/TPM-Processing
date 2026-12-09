"""Device workloads and processing time estimates."""
from datetime import datetime, timedelta

from cairn.core import workload as W


def test_estimates_and_text():
    assert W.estimate_s(0, "volumetric") == 0
    assert W.estimate_s(97, "volumetric") == W.OVERHEAD_S + 97 * W.DEFAULT_S_PER_IMAGE
    assert W.estimate_s(100, "draft") < W.estimate_s(100, "standard") < W.estimate_s(100, "max")
    assert W.duration_text(30) == "about 1 min"
    assert W.duration_text(25 * 60) == "about 25 min"
    assert W.duration_text(3 * 3600 + 20 * 60) == "about 3 h 20 min"
    assert W.device_key("http://100.64.0.2:3000/") == "100.64.0.2:3000" and W.device_key("") == "local"


def test_wait_before_start():
    assert W.wait_before_start([], [], 1) == 0
    assert W.wait_before_start([600], [1200], 1) == 1800
    assert W.wait_before_start([600], [], 2) == 0                    # a free slot
    assert W.wait_before_start([600], [1200], 2) == 600              # the waiting job takes it
    assert W.wait_before_start([600, 300], [1200], 2) == 600       # 300 + 1200 vs 600


def test_history_learns_speed(tmp_path):
    h = W.History(str(tmp_path / "t.json"))
    assert h.s_per_image("local") == (W.DEFAULT_S_PER_IMAGE, 0)
    assert h.add("local", "volumetric", 100, 120 + 100 * 6.0, key="a")
    assert not h.add("local", "volumetric", 100, 999, key="a")       # once per run
    h.add("http://desk:3000", "standard", 200, 120 + 200 * 0.6 * 3.0, key="b")
    assert abs(h.s_per_image("local")[0] - 6.0) < 1e-6
    assert abs(h.s_per_image("desk:3000/")[0] - 3.0) < 1e-6
    h2 = W.History(str(tmp_path / "t.json"))                         # saved
    assert h2.s_per_image("local")[1] == 1


class FakeNode:
    def __init__(self, url, token=""):
        self.url = url
        self.tasks = {
            "t1": {"status": {"code": 20}, "imagesCount": 100, "processingTime": 600_000, "progress": 50,
                   "name": "Other laptop: Quarry A", "options": [{"name": "pc-quality", "value": "high"}]},
            "t2": {"status": {"code": 10}, "imagesCount": 200, "processingTime": 0, "progress": 0,
                   "name": "Quarry B", "options": [{"name": "pc-quality", "value": "medium"}]},
            "t3": {"status": {"code": 40}, "imagesCount": 100, "processingTime": (120 + 100 * 5.0) * 1000,
                   "progress": 100, "name": "Done", "options": [{"name": "pc-quality", "value": "high"}]},
        }

    def info(self):
        return {"maxParallelTasks": 1, "cpuCores": 16, "totalMemory": 64 * 2 ** 30}

    class _S:
        def __init__(self, node):
            self.node = node

        def get(self, url, timeout=0):
            return [{"uuid": u} for u in self.node.tasks]

    @property
    def s(self):
        return self._S(self)

    def _p(self, path):
        return path

    @staticmethod
    def _json(r):
        return r

    def task_info(self, uid):
        return self.tasks[uid]


def test_server_load_reads_every_task_and_learns(tmp_path):
    h = W.History(str(tmp_path / "t.json"))
    d = W.server_load("Desktop", "http://desk:3000", history=h, queued_here=[("Mine", 50, "volumetric")],
                      client_factory=FakeNode)
    assert d.online and d.slots == 1 and "16 cores" in d.detail
    assert [t.status for t in d.tasks] == ["running", "waiting", "queued here"]
    assert d.learnt_from == 1 and abs(d.s_per_image - 5.0) < 1e-6        # from the finished task
    run = d.tasks[0]
    assert 300 < run.left_s < 700                                      # half done after 10 min
    assert d.wait_s() == run.left_s + d.tasks[1].left_s + d.tasks[2].left_s
    assert "Busy: 1 running, 2 waiting" in d.summary()


def test_server_offline():
    class Down(FakeNode):
        def info(self):
            raise ConnectionError("no route to host")
    d = W.server_load("Desktop", "http://desk:3000", history=W.History("/nonexistent/x.json"),
                      client_factory=Down)
    assert not d.online and "no route" in d.summary()


def test_job_estimate():
    from cairn.core.batch import BatchJob
    h = W.History("/nonexistent/x.json")
    j = BatchJob(id="1", site="S", images_dir="", out_dir="", image_count=100, status="queued")
    kind, s = W.job_estimate(j, "volumetric", h)
    assert kind == "takes" and s == W.estimate_s(100, "volumetric")
    t0 = datetime.now() - timedelta(minutes=30)
    j.status, j.started, j.progress = "processing", t0.isoformat(timespec="seconds"), 50.0
    kind, s = W.job_estimate(j, "volumetric", h)
    assert kind == "left" and 1200 < s < 2000           # half done after 30 min: about 30 min more
    j.status, j.finished = "review", (t0 + timedelta(minutes=40)).isoformat(timespec="seconds")
    assert W.job_estimate(j, "volumetric", h) == ("took", 2400.0)
