"""The Server app's check every two minutes that processing (NodeODM in Docker) is running must never stop a
run. A slow `docker ps` (the last steps of a big survey load the PC) used to count as "not running", and the
container was removed and made anew: the survey then started over on the server, near the end every time."""
from cairn.core import nodeodm_docker as ND


def _docker(monkeypatch, answers):
    calls = []

    def run(cmd, timeout=60.0):
        calls.append(cmd)
        for key, out in answers.items():
            if key in " ".join(cmd):
                return out
        return 0, ""
    monkeypatch.setattr(ND, "_run", run)
    monkeypatch.setattr(ND.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(ND, "token", lambda: "tok")
    return calls


def _ensure(**kw):
    kw.setdefault("answers", lambda: False)
    return ND.ensure(log=lambda m: None, **kw)


def test_a_busy_server_is_left_alone(monkeypatch):
    # NodeODM answers: Docker isn't even asked
    calls = _docker(monkeypatch, {})
    assert "running" in _ensure(answers=lambda: True) and calls == []

    # Docker too slow to list its containers: nothing is touched
    calls = _docker(monkeypatch, {"docker ps": (1, "timed out")})
    assert "busy" in _ensure()
    assert not any(c[:2] == ["docker", "rm"] or c[:2] == ["docker", "run"] for c in calls)

    # the container is there and running (NodeODM just slow to answer)
    calls = _docker(monkeypatch, {"docker ps": (0, "running\n")})
    assert "running" in _ensure()
    assert not any(c[:2] in (["docker", "rm"], ["docker", "run"], ["docker", "start"]) for c in calls)

    # Docker itself not answering: said, nothing removed
    calls = _docker(monkeypatch, {"docker info": (1, "timed out")})
    assert "not running" in _ensure()
    assert not any(c[:2] == ["docker", "rm"] for c in calls)


def test_a_stopped_container_starts_again_with_its_tasks(monkeypatch):
    calls = _docker(monkeypatch, {"docker ps": (0, "exited\n")})
    assert "started again" in _ensure()
    assert ["docker", "start", ND.CONTAINER] in calls
    assert not any(c[:2] in (["docker", "rm"], ["docker", "run"]) for c in calls)


def test_only_a_missing_container_is_made(monkeypatch):
    calls = _docker(monkeypatch, {"docker ps": (0, "")})
    monkeypatch.setattr(ND.shutil, "which", lambda name: None if name == "nvidia-smi" else "/usr/bin/" + name)
    assert "running" in _ensure()
    assert any(c[:2] == ["docker", "run"] for c in calls)


class _Server:
    """A run at 60% whose server was restarted: it is waiting again, then runs through to the end."""
    def __init__(self):
        self.infos = [{"status": {"code": 10}, "progress": 0}, {"status": {"code": 20}, "progress": 50},
                      {"status": {"code": 40}, "progress": 100}]
        self.asked = []

    def task_info(self, uuid):
        return self.infos.pop(0)

    def output(self, uuid, line=0):
        self.asked.append(line)
        return ["[INFO]    Running dataset stage"] if len(self.asked) == 2 else []


def test_the_laptop_says_when_the_server_started_a_survey_over(tmp_path):
    from cairn.core import batch as B
    q = B.BatchQueue(str(tmp_path / "queue.json"))
    (tmp_path / "Conroe").mkdir()
    j = q.add_job("Conroe", str(tmp_path / "Conroe"))
    j.status, j.task_uuid, j.progress, j.log_line = "processing", "u1", 58.0, 900
    r = B.BatchRunner(q, poll_s=0.01)
    seen = []
    r.on_change = lambda job: seen.append(job.message)
    srv = _Server()
    r._follow(j, srv)
    assert "Started over on the server (its processing was restarted)" in seen
    assert srv.asked == [900, 0, 1]                     # its new log is read from the start
    with open(j.log_path, encoding="utf-8") as f:
        assert "started this survey over" in f.read()
    assert j.status == "downloading"
