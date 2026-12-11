"""Saving through Windows' "Access is denied" (a file briefly held by antivirus, OneDrive, another copy)."""
import json
import os

import pytest

from cairn.core import fileio


def test_a_busy_file_is_retried_not_failed(tmp_path, monkeypatch):
    real = os.replace
    calls = []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "Access is denied")
        real(a, b)
    monkeypatch.setattr(fileio.os, "replace", flaky)
    p = str(tmp_path / "queue.json")
    fileio.write_json(p, {"a": 1})
    assert json.load(open(p)) == {"a": 1} and len(calls) == 3
    assert os.listdir(tmp_path) == ["queue.json"]                # (no temporary file left behind)


def test_still_busy_gives_up_cleanly(tmp_path, monkeypatch):
    def never(a, b):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(fileio.os, "replace", never)
    with pytest.raises(PermissionError):
        fileio.write_json(str(tmp_path / "x.json"), {}, wait_s=0.2)
    assert os.listdir(tmp_path) == []


def test_the_queue_carries_on_when_it_cant_be_saved(tmp_path, monkeypatch):
    from cairn.core import batch as B
    q = B.BatchQueue(str(tmp_path / "queue.json"))
    monkeypatch.setattr(fileio, "TRIES_S", 0.1)

    def never(a, b, wait_s=0.1):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(fileio, "replace", never)
    assert q.save() is False and "denied" in q.save_error
    monkeypatch.undo()
    assert q.save() is True and q.save_error == ""


def test_two_writers_never_share_a_temporary_file(tmp_path):
    a = fileio.tmp_name(str(tmp_path / "q.json"))
    assert str(os.getpid()) in a and a.endswith(".tmp")
