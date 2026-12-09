from cairn.core import activity as A
from cairn.core import users as U
from cairn.core.project import Project


def test_users_and_passwords(tmp_path):
    path = U.users_path(str(tmp_path))
    assert U.names(path) == []
    U.add_user(path, "  Sam   Lee ", "rock1")
    assert U.names(path) == ["Sam Lee"]
    assert U.check(path, "sam lee", "rock1") == "Sam Lee"
    assert U.check(path, "Sam Lee", "wrong") is None
    assert U.check(path, "Nobody", "rock1") is None
    try:
        U.add_user(path, "sam lee", "other")
        raise AssertionError("duplicate allowed")
    except ValueError:
        pass
    U.set_password(path, "Sam Lee", "rock1", "gravel2")
    assert U.check(path, "Sam Lee", "gravel2") and not U.check(path, "Sam Lee", "rock1")
    assert "rock1" not in open(path).read()


def test_history_saved_in_the_survey(tmp_path):
    A.set_user("Sam")
    p = Project(name="x")
    A.log(p, A.PROCESSING, "on Desktop")
    A.log(p, A.EDITED)
    A.log(p, A.EDITED)                    # a repeat soon after is merged
    A.log(p, A.REPORT, "Stockpile report: PDF", who="Alex")
    assert [e["what"] for e in p.history] == [A.PROCESSING, A.EDITED, A.REPORT]
    p.save(str(tmp_path / "s.tpm"))
    q = Project.load(str(tmp_path / "s.tpm"))
    assert q.history[-1]["who"] == "Alex" and A.last(q.history, A.PROCESSING)["who"] == "Sam"
    assert A.when_text(q.history[0]["when"]).startswith("today")
