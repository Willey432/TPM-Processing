"""The processing server gets all of the PC for every survey: one survey at a time, every CPU thread,
nearly all the memory (Docker on Windows otherwise only gets half), High performance, no sleep."""
import os
import sys
import time
import types

import pytest

from cairn.core import fullpower as FP

GB = FP.GB


def test_recommended_limits_leave_a_little_for_windows():
    r = FP.recommended(64 * GB, 16)
    assert r == {"memory": "58GB", "processors": "16", "swap": "16GB"}
    assert FP.recommended(128 * GB, 32)["memory"] == "117GB"        # 8% kept on a big PC
    assert FP.recommended(8 * GB, 4)["memory"] == "4GB"
    assert FP.recommended(0, 8)["memory"] == ""                      # unknown: leave memory as it is


def test_wslconfig_is_merged_not_overwritten():
    new = FP.merge_wslconfig("", {"memory": "58GB", "processors": "16", "swap": "16GB"})
    assert "[wsl2]" in new and "memory=58GB" in new and "processors=16" in new and "swap=16GB" in new
    old = ("[wsl2]\nMemory=8GB\nlocalhostForwarding=true\n# keep me\n\n[experimental]\nautoMemoryReclaim=gradual\n")
    new = FP.merge_wslconfig(old, {"memory": "58GB", "processors": "16", "swap": "16GB"})
    lines = new.splitlines()
    assert "memory=58GB" in lines and "Memory=8GB" not in lines
    assert "localhostForwarding=true" in lines and "# keep me" in lines
    assert "[experimental]" in lines and "autoMemoryReclaim=gradual" in lines
    # the new keys land in [wsl2], before the next section
    assert lines.index("processors=16") < lines.index("[experimental]")
    assert new.count("memory=") == 1
    # a second time changes nothing
    assert FP.merge_wslconfig(new, {"memory": "58GB", "processors": "16", "swap": "16GB"}) == new


def test_power_says_what_is_short():
    half = FP.Power(16, 64 * GB, (16, 31 * GB), ("381b4222-f694-41f0-9685-ff5bb260df2e", "Balanced"))
    assert not half.full and half.memory_short and half.plan_slow and not half.threads_short
    assert "31 GB of this PC's 64 GB" in " ".join(half.problems())
    assert "Balanced" in " ".join(half.problems())
    full = FP.Power(16, 64 * GB, (16, 58 * GB), (FP.HIGH_PERFORMANCE, "High performance"))
    assert full.full and full.problems() == []
    assert full.describe() == "16 of 16 CPU threads · 58 of 64 GB memory · High performance power plan"
    assert FP.Power(16, 64 * GB, None).describe() == "" and FP.Power(16, 64 * GB, None).full


def test_apply_on_windows(tmp_path, monkeypatch):
    ran = []
    plan = {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Balanced"}

    def run(cmd, timeout=15.0):
        ran.append(cmd)
        if cmd[:2] == ["powercfg", "/getactivescheme"]:
            return 0, f"Power Scheme GUID: {plan['guid']}  ({plan['name']})"
        if cmd[:2] == ["powercfg", "/setactive"]:
            plan.update(guid=cmd[2], name="High performance")
            return 0, ""
        if cmd[:2] == ["docker", "info"]:
            return 0, f"16|{31 * GB}"
        return 0, ""
    monkeypatch.setattr(FP, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(FP, "_run", run)
    monkeypatch.setattr(FP, "host_memory", lambda: 64 * GB)
    monkeypatch.setattr(FP, "host_threads", lambda: 16)
    cfg = tmp_path / ".wslconfig"
    cfg.write_text("[wsl2]\nmemory=8GB\nnestedVirtualization=true\n")
    monkeypatch.setattr(FP, "wslconfig_path", lambda: str(cfg))
    said = []
    assert FP.apply(restart=False, log=said.append) == 3          # Docker must restart to take it
    text = cfg.read_text()
    assert "memory=58GB" in text and "processors=16" in text and "nestedVirtualization=true" in text
    assert ["powercfg", "/setactive", FP.HIGH_PERFORMANCE] in ran
    assert ["powercfg", "/change", "standby-timeout-ac", "0"] in ran
    assert any("High performance" in s for s in said)
    # restarting: WSL is shut down and Docker Desktop started again
    started = []
    monkeypatch.setattr(FP.subprocess, "Popen", lambda cmd, **k: started.append(cmd))
    monkeypatch.setattr(FP.os.path, "exists", lambda p: p == FP.DOCKER_EXE or os.path.isfile(p))

    def run2(cmd, timeout=15.0):          # Docker has the new memory once WSL has restarted
        if cmd[:2] == ["docker", "info"]:
            return 0, f"16|{(58 if ['wsl', '--shutdown'] in ran else 31) * GB}"
        return run(cmd, timeout)
    monkeypatch.setattr(FP, "_run", run2)
    monkeypatch.setattr(FP.time, "sleep", lambda s: None)
    ran.clear()
    said.clear()
    assert FP.apply(restart=True, log=said.append) == 0
    assert ["wsl", "--shutdown"] in ran and started == [[FP.DOCKER_EXE]]
    assert any("16 of 16 CPU threads · 58 of 64 GB" in s for s in said)


def test_not_windows_and_the_command_line(monkeypatch):
    if sys.platform == "win32":
        pytest.skip("checks the message elsewhere")
    assert FP.apply(log=lambda *_: None) == 1
    pytest.importorskip("PySide6")
    from cairn.gui.main_window import cli
    assert cli(["tpm", "--full-power"]) == 1


def test_server_script_runs_one_survey_at_a_time_with_all_of_the_pc():
    bat = open(os.path.join(os.path.dirname(__file__), "..", "processing_server.bat"), encoding="utf-8").read()
    assert "--parallel_queue_processing 1" in bat
    start = bat.index(":start\n")
    assert bat.index("call :fullpower", start) < bat.index("docker rm -f %NAME%", start)
    assert '"%PY%" -m cairn --full-power' in bat and "--restart-docker" in bat
    assert 'if /i "%~1"=="full" goto :fullonly' in bat
    assert bat.count("\n:fullpower\n") == 1 and bat.count("\n:notadmin\n") == 1
    assert "if errorlevel 1 goto :notadmin" in bat


def _wait(app, cond, secs=10):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.02)
    return cond()


def test_server_panel_offers_all_of_the_pc(monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from cairn.core import serverhost as SH
    from cairn.gui import server_panel as P
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(SH, "local_token", lambda: "tok")
    monkeypatch.setattr(SH, "addresses", lambda: [])
    monkeypatch.setattr(SH, "uses_gpu", lambda: True)
    monkeypatch.setattr(P.ServerPanel, "CAN_SET_POWER", True)

    class Idle:
        def task_list(self):
            return []
    short = FP.Power(16, 64 * GB, (16, 31 * GB), ("x" * 36, "Balanced"))
    full = FP.Power(16, 64 * GB, (16, 58 * GB), (FP.HIGH_PERFORMANCE, "High performance"))
    panel = P.ServerPanel(client_factory=lambda tok: Idle())
    panel._check_power = lambda: short
    panel.resize(900, 300)
    panel.show()
    assert _wait(app, lambda: "Not all of this PC" in panel.power.text())
    assert "31 GB of this PC's 64 GB" in panel.power.text() and panel.btn_full.isVisible()

    calls = []
    monkeypatch.setattr(P.fullpower, "apply", lambda restart=False, log=print: (calls.append(restart), 0)[1])
    monkeypatch.setattr(P.fullpower, "check", lambda: full)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    panel.btn_full.click()
    assert _wait(app, lambda: "Every survey gets all of this PC" in panel.power.text())
    assert calls == [True] and not panel.btn_full.isVisible()
    assert "58 of 64 GB" in panel.power.text()
    panel.shutdown()
    panel.close()


def test_server_panel_wont_restart_docker_mid_survey(monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from cairn.core import serverhost as SH
    from cairn.gui import server_panel as P
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    panel = P.ServerPanel(client_factory=lambda tok: None)
    panel._jobs = [SH.ServerJob("u", "Eagle Pass 2026-12-09", "LAPTOP", "running", 40, 90, 0, 60)]
    told, applied = [], []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(P.fullpower, "apply", lambda **k: applied.append(k))
    panel.use_full_power()
    assert told and "Eagle Pass" in told[0] and not applied
    panel.close()
