from datetime import datetime

from cairn.core import batch as B
from cairn.core import workload as W


def _q(tmp_path, n_jobs=3, nodes=2):
    q = B.BatchQueue(str(tmp_path / "queue.json"))
    q.nodes = [B.Node(url=f"http://s{i}:3000", label=f"S{i}") for i in range(nodes)]
    for k in range(n_jobs):
        j = q.add_job(f"Site {k}", str(tmp_path))
        j.image_count = 100
    return q


def test_forecast_adds_up_the_queue(tmp_path):
    q = _q(tmp_path, 3, nodes=1)
    h = W.History(str(tmp_path / "h.json"))
    now = datetime(2026, 12, 9, 8, 0)
    fc = W.queue_forecast(q.jobs, q.nodes, "volumetric", h, now)
    d = [fc[j.id].done for j in q.jobs]
    assert d[0] < d[1] < d[2]
    one = W.estimate_s(100, "volumetric")
    assert abs((d[2] - now).total_seconds() - 3 * one) < 1
    assert [fc[j.id].ahead for j in q.jobs] == [0, 1, 2]


def test_forecast_spreads_over_servers_and_honours_choice(tmp_path):
    q = _q(tmp_path, 2, nodes=2)
    h = W.History(str(tmp_path / "h.json"))
    fc = W.queue_forecast(q.jobs, q.nodes, "volumetric", h)
    assert {fc[j.id].server for j in q.jobs} == {n.url for n in q.nodes}
    q.send_to(q.jobs[1].id, q.nodes[0].url)
    fc = W.queue_forecast(q.jobs, q.nodes, "volumetric", h)
    assert fc[q.jobs[1].id].server == q.nodes[0].url and fc[q.jobs[1].id].ahead == 1


def test_prioritize_and_move_to(tmp_path):
    q = _q(tmp_path, 3, nodes=1)
    last = q.jobs[2].id
    q.prioritize(last)
    assert q.jobs[0].id == last
    q.move_to(last, 99)
    assert q.jobs[-1].id == last
