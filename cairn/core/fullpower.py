"""Let the processing server give every survey all of this PC.

OpenDroneMap already uses every CPU thread it can see, and NodeODM runs one survey at a time, so the
whole machine goes to the survey in front. On Windows two things stand in the way:

* Docker Desktop runs in WSL 2, which by default may only use **half the PC's memory**. Dense point
  clouds at high quality need a lot of it; short of it, ODM slows down (or stops with "out of
  memory"). ``%USERPROFILE%\\.wslconfig`` sets how much WSL 2 may use: here nearly all of it.
* The **Balanced power plan** lets the processor clock down and the PC sleep in the middle of a run.
  The server is switched to High performance and never sleeps on mains power.

Qt-free; the commands it runs are Windows ones and are skipped elsewhere."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field

GB = 1024 ** 3
KEEP_FOR_WINDOWS_GB = 6         # left to Windows and TPM Processing itself
SWAP_GB = 16                    # spill-over for the very biggest sites instead of failing
HIGH_PERFORMANCE = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
FULL_SHARE = 0.8                # Docker with at least this much of the PC's memory counts as all of it
DOCKER_EXE = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Docker", "Docker",
                          "Docker Desktop.exe")


def _run(cmd: list[str], timeout: float = 15.0) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


# ---------------------------------------------------------------- what the PC has
def host_threads() -> int:
    return os.cpu_count() or 1


def host_memory() -> int:
    """The PC's memory in bytes (0 if it can't be told)."""
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(m)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullTotalPhys)
        except (AttributeError, OSError):
            return 0
        return 0
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return 0


def docker_resources() -> tuple[int, int] | None:
    """(CPU threads, memory in bytes) that Docker's processing has, or None when Docker isn't running."""
    code, out = _run(["docker", "info", "--format", "{{.NCPU}}|{{.MemTotal}}"], timeout=10)
    m = re.search(r"(\d+)\|(\d+)", out or "")
    if code != 0 or not m:
        return None
    return int(m.group(1)), int(m.group(2))


def power_plan() -> tuple[str, str]:
    """(GUID, name) of the active Windows power plan ('', '' elsewhere)."""
    if sys.platform != "win32":
        return "", ""
    _c, out = _run(["powercfg", "/getactivescheme"])
    m = re.search(r"([0-9a-fA-F-]{36})\s*\((.*)\)", out or "")
    return (m.group(1).lower(), m.group(2).strip()) if m else ("", "")


def fast_plan(guid: str, name: str) -> bool:
    n = name.lower()
    return guid in (HIGH_PERFORMANCE, ULTIMATE) or "high performance" in n or "ultimate" in n


# ---------------------------------------------------------------- the check
@dataclass
class Power:
    host_threads: int
    host_memory: int
    docker: tuple[int, int] | None          # (threads, memory) Docker has; None: Docker not running
    plan: tuple[str, str] = ("", "")
    notes: list = field(default_factory=list)

    @property
    def memory_short(self) -> bool:
        return bool(self.docker and self.host_memory and self.docker[1] < FULL_SHARE * self.host_memory)

    @property
    def threads_short(self) -> bool:
        return bool(self.docker and self.docker[0] < self.host_threads)

    @property
    def plan_slow(self) -> bool:
        return bool(self.plan[0]) and not fast_plan(*self.plan)

    @property
    def full(self) -> bool:
        return not (self.memory_short or self.threads_short or self.plan_slow)

    def describe(self) -> str:
        """'16 of 16 CPU threads · 58 of 64 GB memory · High performance' for the server panel."""
        if not self.docker:
            return ""
        parts = [f"{self.docker[0]} of {self.host_threads} CPU threads"]
        if self.host_memory:
            parts.append(f"{self.docker[1] / GB:.0f} of {self.host_memory / GB:.0f} GB memory")
        else:
            parts.append(f"{self.docker[1] / GB:.0f} GB memory")
        if self.plan[1]:
            parts.append(f"{self.plan[1]} power plan")
        return " · ".join(parts)

    def problems(self) -> list[str]:
        out = []
        if self.memory_short:
            out.append(f"processing may only use {self.docker[1] / GB:.0f} GB of this PC's "
                       f"{self.host_memory / GB:.0f} GB memory")
        if self.threads_short:
            out.append(f"processing may only use {self.docker[0]} of this PC's {self.host_threads} CPU threads")
        if self.plan_slow:
            out.append(f"the {self.plan[1]} power plan lets the processor slow down")
        return out


def check() -> Power:
    return Power(host_threads(), host_memory(), docker_resources(), power_plan())


# ---------------------------------------------------------------- the fix
def recommended(host_mem: int, threads: int) -> dict:
    """What WSL 2 (so Docker, so ODM) may use: every thread, all but a few GB of memory."""
    total_gb = host_mem / GB if host_mem else 0
    mem_gb = max(4, int(total_gb - max(KEEP_FOR_WINDOWS_GB, 0.08 * total_gb))) if total_gb else 0
    return {"memory": f"{mem_gb}GB" if mem_gb else "", "processors": str(max(1, threads)), "swap": f"{SWAP_GB}GB"}


def wslconfig_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".wslconfig")


def merge_wslconfig(text: str, values: dict) -> str:
    """``text`` (a .wslconfig, maybe empty) with ``values`` set in its [wsl2] section; every other line
    and section is kept as it was."""
    values = {k: v for k, v in values.items() if v}
    lines = (text or "").splitlines()
    out, in_wsl2, seen_wsl2, done = [], False, False, set()

    def flush():
        for k, v in values.items():
            if k not in done:
                out.append(f"{k}={v}")
                done.add(k)

    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            if in_wsl2:
                flush()
            in_wsl2 = s[1:-1].strip().lower() == "wsl2"
            seen_wsl2 = seen_wsl2 or in_wsl2
            out.append(ln)
            continue
        if in_wsl2 and "=" in s and not s.startswith(("#", ";")):
            k = s.split("=", 1)[0].strip()
            if k.lower() in {x.lower() for x in values}:
                key = next(x for x in values if x.lower() == k.lower())
                if key not in done:
                    out.append(f"{key}={values[key]}")
                    done.add(key)
                continue
        out.append(ln)
    if in_wsl2:
        flush()
    if not seen_wsl2:
        if out and out[-1].strip():
            out.append("")
        out.append("[wsl2]")
        out.append("# TPM Processing: let the processing server use (nearly) all of this PC")
        flush()
    return "\n".join(out) + "\n"


def set_wslconfig(host_mem: int | None = None, threads: int | None = None) -> bool:
    """Write the [wsl2] limits. True when the file changed (Docker must restart to use them)."""
    path = wslconfig_path()
    try:
        with open(path, encoding="utf-8-sig") as f:
            old = f.read()
    except OSError:
        old = ""
    new = merge_wslconfig(old, recommended(host_mem if host_mem is not None else host_memory(),
                                           threads if threads is not None else host_threads()))
    if new.replace("\r\n", "\n") == old.replace("\r\n", "\n"):
        return False
    with open(path, "w", encoding="utf-8", newline="\r\n" if sys.platform == "win32" else "\n") as f:
        f.write(new)
    return True


def set_power_plan(log=print) -> bool:
    """High performance, and never sleep or hibernate on mains power. True if the plan changed."""
    if sys.platform != "win32":
        return False
    guid, name = power_plan()
    changed = False
    if not fast_plan(guid, name):
        code, _ = _run(["powercfg", "/setactive", HIGH_PERFORMANCE])
        if code != 0:                       # hidden on some PCs: bring it back, then use it
            _c, out = _run(["powercfg", "-duplicatescheme", HIGH_PERFORMANCE])
            m = re.search(r"([0-9a-fA-F-]{36})", out or "")
            code = _run(["powercfg", "/setactive", m.group(1)])[0] if m else 1
        if code == 0:
            log(f"Power plan: High performance (was {name or 'another plan'}).")
            changed = True
        else:
            log("Power plan: could not switch to High performance - set it in Control Panel > Power Options.")
    for what in ("standby-timeout-ac", "hibernate-timeout-ac"):
        _run(["powercfg", "/change", what, "0"])
    log("Sleep: never, while plugged in.")
    return changed


def restart_docker(log=print, wait_s: float = 240.0) -> bool:
    """Stop WSL (so it reads .wslconfig again) and start Docker Desktop; the processing server comes
    back by itself. True once Docker answers again."""
    if sys.platform != "win32":
        return False
    log("Restarting Docker so processing can use the new limits (about a minute)...")
    _run(["wsl", "--shutdown"], timeout=120)
    if os.path.exists(DOCKER_EXE):
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            subprocess.Popen([DOCKER_EXE], creationflags=flags, close_fds=True)
        except OSError:
            pass
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if docker_resources() is not None:
            log("Docker is running again.")
            return True
        time.sleep(4)
    log("Docker has not come back yet: open Docker Desktop and wait until it says Engine running.")
    return False


def apply(restart: bool = False, log=print) -> int:
    """Give processing all of this PC. Returns 0 when it already can, 3 when Docker still has to be
    restarted to take the new limits (``restart`` does that now), 1 when this isn't Windows."""
    if sys.platform != "win32":
        log("This is for the Windows PC that runs the processing server.")
        return 1
    before = check()
    set_power_plan(log)
    wrote = set_wslconfig(before.host_memory, before.host_threads)
    rec = recommended(before.host_memory, before.host_threads)
    if wrote:
        log(f"Docker (WSL 2) may now use {rec['processors']} CPU threads and {rec['memory']} of memory "
            f"(.wslconfig in your user folder).")
    need = wrote or before.memory_short or before.threads_short
    if not need:
        log(f"Processing already has all of this PC: {before.describe()}.")
        return 0
    if not restart:
        return 3
    if restart_docker(log):
        after = check()
        log(f"Processing now has {after.describe()}.")
        if after.memory_short or after.threads_short:
            log("Docker still has less than the PC: in Docker Desktop > Settings > Resources, turn on the "
                "WSL 2 engine (or move the Memory and CPU sliders all the way up), then Apply & restart.")
    return 0
