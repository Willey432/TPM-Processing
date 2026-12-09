"""A survey open on one computer is flagged to the others (projects folder shared from the server)."""
import json
import time

from cairn.core import editlock as E


def test_another_computer_is_seen_and_our_own_note_is_not(tmp_path):
    path = str(tmp_path / "A_B_Stockpiles_2026-11-01.tpm")
    E.acquire(path)
    assert E.holder(path) is None                      # our own note
    with open(path + ".editing", "w") as f:            # another computer's, a minute old
        json.dump({"computer": "LAPTOP-2", "user": "sam", "pid": 1, "time": time.time() - 60}, f)
    info = E.holder(path)
    assert info and "LAPTOP-2 (sam)" in E.describe(info)
    E.release(path)                                     # not ours: left alone
    assert E.holder(path) is not None
    with open(path + ".editing", "w") as f:            # left behind by a crash long ago
        json.dump({"computer": "LAPTOP-2", "pid": 1, "time": time.time() - 2 * E.STALE_S}, f)
    assert E.holder(path) is None
    E.acquire(path)
    E.release(path)
    assert not (tmp_path / "A_B_Stockpiles_2026-11-01.tpm.editing").exists()
