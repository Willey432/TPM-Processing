"""The Status board says which part of the processing a survey is on (aligning the photos, generating
points, …): from the note of the computer that sent it, or from the server's own processing log."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from cairn.core import stages as G  # noqa: E402
from test_queue_hold import _client, _note, portal  # noqa: E402,F401


def test_steps_in_plain_words():
    assert G.step_text("Aligning cameras") == "Aligning the photos"
    assert G.step_text("Densifying point cloud") == "Generating points"
    assert G.step_text("Building orthomosaic") == "Making the photo map"
    assert G.step_text("Processing") == "" and G.step_text("") == "" and G.step_text(None) == ""
    lines = ["[INFO]    Running dataset stage", "[INFO]    Loaded 120 images",
             "[INFO]    Running opensfm stage", "[INFO]    Detecting features"]
    assert G.stage_of_log(lines) == "Aligning cameras"
    assert G.stage_of_log(["just output"], "Aligning cameras") == "Aligning cameras"


class _Odm:
    def __init__(self, log):
        self.log, self.asked = log, []

    def output(self, uuid, line=0):
        self.asked.append(line)
        return self.log[line:]


def test_the_server_reads_only_new_log_lines(portal, monkeypatch):  # noqa: F811
    from cairn.web import server as WS
    app = WS.App(portal["root"])
    log = ["[INFO]    Running dataset stage", "x", "[INFO]    Running opensfm stage"]
    odm = _Odm(log)
    notes = [{"task": "u1", "status": "processing"}, {"task": "u2", "status": "queued"}]
    app._task_stages(odm, notes)
    assert notes[0]["stage"] == "Aligning cameras" and "stage" not in notes[1]
    log += ["features…", "[INFO]    Running openmvs stage"]
    notes = [{"task": "u1", "status": "processing"}]
    app._task_stages(odm, notes)
    assert odm.asked == [0, 3] and notes[0]["stage"] == "Densifying point cloud"
    notes = [{"task": "u1", "status": "processing"}]
    app._task_stages(odm, notes)                      # nothing new: the step stays
    assert notes[0]["stage"] == "Densifying point cloud"


def test_a_card_says_what_its_run_is_doing(portal):  # noqa: F811
    c = _client(portal["url"])
    assert c("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
    rel = portal["rel"]
    note = {k: v for k, v in _note(rel, "processing").items() if k != "rel"}
    note.update(progress=35, stage="Aligning cameras")
    assert c("/api/hub/note", {"rel": rel, "note": note}, hub=True)[0] == 200
    s = c("/api/surveys")[1]["surveys"][0]
    assert s["step"] == "Aligning the photos"
    assert c("/api/hub/note", {"rel": rel, "note": dict(note, stage="Densifying point cloud")}, hub=True)[0] == 200
    assert c("/api/surveys")[1]["surveys"][0]["step"] == "Generating points"
    assert c("/api/hub/note", {"rel": rel, "note": dict(note, status="queued")}, hub=True)[0] == 200
    assert c("/api/surveys")[1]["surveys"][0]["step"] == ""
