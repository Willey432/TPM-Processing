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


def _flight(folder, n):
    from PIL import Image
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        Image.new("RGB", (8, 6)).save(folder / f"DJI_{i:04d}.JPG")
    return str(folder)


def test_a_survey_still_waiting_is_timed_by_its_photos_not_two_minutes(tmp_path):
    # before its upload starts a job doesn't know its photo count; it was timed at the 2 minute start-up
    q = B.BatchQueue(str(tmp_path / "queue.json"))
    q.nodes = [B.Node(url="http://s0:3000", label="S0")]
    a = q.add_job("Big", _flight(tmp_path / "big", 300))
    b = q.add_job("Small", _flight(tmp_path / "small", 60))
    assert a.image_count == 0
    h = W.History(str(tmp_path / "h.json"))
    now = datetime(2026, 12, 9, 8, 0)
    fc = W.queue_forecast(q.jobs, q.nodes, "volumetric", h, now)
    big, small = W.estimate_s(300, "volumetric"), W.estimate_s(60, "volumetric")
    assert abs((fc[a.id].done - now).total_seconds() - big) < 1
    assert abs((fc[b.id].start - now).total_seconds() - big) < 1             # starts once Big is done
    assert abs((fc[b.id].done - now).total_seconds() - (big + small)) < 1
    assert W.job_estimate(b, "volumetric", h) == ("takes", small)


def test_surveys_other_computers_have_on_the_server_come_first(tmp_path):
    from cairn.core.serverhost import ServerJob
    q = _q(tmp_path, 1, nodes=1)
    url = q.nodes[0].url
    h = W.History(str(tmp_path / "h.json"))
    now = datetime(2026, 12, 9, 8, 0)
    running = ServerJob("u1", "Conroe", "LAPTOP", "running", 50.0, 200, 1.0, 1000.0, preset="volumetric")
    waiting = ServerJob("u2", "Ardmore", "LAPTOP", "waiting", 0.0, 100, 2.0, 0.0, preset="standard")
    fc = W.queue_forecast(q.jobs, q.nodes, "volumetric", h, now, server_tasks={url: [waiting, running]})
    r, w, mine = fc["task:u1"], fc["task:u2"], fc[q.jobs[0].id]
    assert r.start == now and r.done < w.done < mine.done
    assert w.start == r.done and mine.start == w.done
    assert abs((w.done - w.start).total_seconds() - W.estimate_s(100, "standard")) < 1
    assert mine.ahead == 2


def test_finished_server_runs_teach_the_real_speed(tmp_path):
    from cairn.core.serverhost import ServerJob
    h = W.History(str(tmp_path / "h.json"))
    url = "http://s0:3000"
    done = [ServerJob(f"d{i}", "Site", "", "finished", 100.0, 200, 0.0, 200 * 40.0 + W.OVERHEAD_S,
                      preset="volumetric") for i in range(3)]
    assert W.learn_from_server(h, url, done)
    assert not W.learn_from_server(h, url, done)                            # each run once
    rate, n = h.s_per_image(url)
    assert n == 3 and abs(rate - 40.0) < 0.01                             # 40 s a photo, not the 14 s default
