"""Generate and manage only this checkout's user units, never the system manager."""

from hashlib import sha256
import os
from pathlib import Path
import subprocess

from . import pilot
from .maintenance_backup import require
from .maintenance_config import SWITCHES, absolute, enabled, exclusive_file

ACTIONS = ("install", "enable", "disable", "uninstall")
PREFIX = "rt4-maintenance@"
SERVICE = PREFIX + ".service"


def directory():
    return absolute(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"


def calendar():
    templates = Path("deploy/systemd")
    return {job: (templates / (PREFIX + job + ".timer")).read_text() for job in SWITCHES}


def literal(value):
    require(not any(c in value for c in "\n\r\0"), "UNIT_PATH")
    return value.replace("%", "%%")


def units():
    source = Path("deploy/systemd", SERVICE).read_text()
    cwd = literal(str(Path.cwd()))
    require(cwd == cwd.strip(), "UNIT_PATH")
    lines = []
    for line in source.splitlines():
        if line.startswith(("User=", "EnvironmentFile=", "ProtectSystem=", "ProtectKernelTunables=",
                            "ProtectControlGroups=", "After=")):
            continue
        if line.startswith("WorkingDirectory="):
            line = "WorkingDirectory=" + cwd
            # Only pilot inputs, never the shell's full environment or RESTIC_*.
            env = {k: os.environ[k] for k in (*pilot.ASTROPY_ENV, *pilot.DEFAULTS, "RT4_ARCHIVE_TRANSITIONS_FILE")
                   if k in os.environ}
            env["PATH"] = f"{Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin"
            for key, value in env.items():
                quoted = literal(value).replace("\\", "\\\\").replace('"', '\\"')
                lines.append(f'Environment="{key}={quoted}"')
        lines.append(line)
    result = {SERVICE: "\n".join(lines) + "\n"}
    result.update({PREFIX + job + ".timer": body for job, body in calendar().items()})
    return {name: marker(body) + body for name, body in result.items()}


def marker(body):
    return "# RT4 Online " + sha256((str(Path.cwd()) + "\0" + body).encode()).hexdigest() + "\n"


def owned(path):
    if not os.path.lexists(path):
        return False
    pilot.private_file(path)
    header, _, body = path.read_text().partition("\n")
    require(header + "\n" == marker(body), "FOREIGN_UNIT")
    return True


def command(*args, optional=False):
    try:
        result = subprocess.run(args, text=True, capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
        if not result.returncode or (result.returncode == 4 and "show" in args and "ActiveState=" in result.stdout):
            return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    require(optional, "SYSTEMD_USER_FAILED")
    return None


def user(*args, optional=False):
    return command("systemctl", "--user", *args, optional=optional)


def availability():
    available = user("show", "-p", "Version", "--value", optional=True) is not None
    linger = command("loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value", optional=True)
    state = {"yes": "ENABLED", "no": "DISABLED"}.get(linger, "UNKNOWN")
    diagnostic = "User manager " + ("available" if available else "unavailable, manual jobs still work")
    diagnostic += ". Linger " + state
    if state != "ENABLED":
        diagnostic += ". Jobs may stop after logout or wait for login after boot."
    return dict(available=available, linger=state, diagnostic=diagnostic)


def inspect_unit(name, *, system=False):
    args = ("show", name, "-p", "FragmentPath,ActiveState,UnitFileState,NextElapseUSecRealtime,DropInPaths")
    output = command("systemctl", *args, optional=True) if system else user(*args, optional=True)
    return dict(line.split("=", 1) for line in (output or "").splitlines() if "=" in line)


def schedule(cfg):
    info = availability()
    rows = {}
    for job, template in calendar().items():
        name = PREFIX + job + ".timer"
        state = inspect_unit(name) if info["available"] else {}
        when = next(line for line in template.splitlines() if line.startswith("OnCalendar="))
        rows[job] = dict(configured=enabled(cfg, job), calendar=when,
                         installed=(directory() / name).is_file() and (directory() / SERVICE).is_file(),
                         active=state.get("ActiveState", "unknown"), next=state.get("NextElapseUSecRealtime") or "-")
    active = [r["active"] == "active" for r in rows.values() if r["configured"]]
    status = "UNAVAILABLE" if not info["available"] else "INACTIVE"
    if active and any(active):
        status = "ACTIVE" if all(active) else "PARTIAL"
    return dict(info, timers=rows, scheduler=status)


def manage(cfg, action):
    folder = absolute(directory())
    absolute(folder / "timers.target.wants")
    templates = units()
    present = {name for name in templates if owned(folder / name)}
    require(availability()["available"], "SYSTEMD_USER_UNAVAILABLE")
    timers = {}
    for job in SWITCHES:
        name = PREFIX + job + ".timer"
        for unit, file in ((name, name), (PREFIX + job + ".service", SERVICE)):
            state = inspect_unit(unit)
            require(state, "SYSTEMD_USER_FAILED")
            fragment = state.get("FragmentPath")
            require(not state.get("DropInPaths") and (not fragment or
                    (file in present and fragment == str(folder / file))), "FOREIGN_UNIT")
        link = folder / "timers.target.wants" / name
        if os.path.lexists(link):
            require(link.is_symlink() and link.resolve() == folder / name and name in present, "FOREIGN_UNIT")
        if action == "enable":
            system = inspect_unit(name, system=True)
            require(system and system.get("ActiveState") not in ("active", "activating")
                    and not system.get("UnitFileState", "").startswith("enabled"), "SYSTEM_SCHEDULE_CONFLICT")
        if name in present:
            timers[name] = enabled(cfg, job)
    if action == "install":
        require(all((folder / name).read_text() == templates[name] for name in present), "REINSTALL_REQUIRED")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in templates.keys() - present:
            exclusive_file(folder / name, templates[name].encode())
        user("daemon-reload")
    else:
        if action == "enable":
            require(present == templates.keys(), "INSTALL_REQUIRED")
        for name, active in timers.items():
            user("enable" if action == "enable" and active else "disable", "--now", name)
        if action == "uninstall":
            for name in present:
                if owned(folder / name):
                    (folder / name).unlink()
            user("daemon-reload")
    return schedule(cfg)
