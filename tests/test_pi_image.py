"""#491 樹莓派映像檔、指紋與停擺通知的行為測試。

不連網、不碰真實主機：``ssh``／``curl``／``systemctl`` 全是替身。做映像檔的測試讓替身 ``ssh``
執行真正的 ``ops/backup/cpbl491-pi``（只把裝置、狀態檔與目錄改指到 tmp），兩端一起驗。
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.machinery
import importlib.util
import os
import shutil
import stat
import struct
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKUP = ROOT / "ops" / "backup"
SCRIPT = ROOT / "scripts" / "pi_image.sh"
URL = "https://hc-ping.com/00000000-0000-4000-8000-000000000001"


def _exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def load_pi(tree: Path):
    """載入 cpbl491-pi，把所有路徑改指到 tree。"""
    loader = importlib.machinery.SourceFileLoader("cpbl491_pi", str(BACKUP / "cpbl491-pi"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("cpbl491_pi", loader))
    loader.exec_module(module)
    module.DEVICE = tree / "device"
    module.SYSFS = tree / "sys" / "mmcblk0"
    module.STATE = tree / "state" / "image-fingerprint"
    module.UNITS = tree / "units"
    module.SBIN = tree / "sbin"
    module.SOURCE_ETC = tree / "etc-source"
    module.HOME = tree / "home"
    module.CRONTAB = tree / "crontab"
    module.READ_FLAGS = os.O_RDONLY
    module.busy_reason = lambda: None
    module.systemctl = lambda *args: subprocess.CompletedProcess(args, 0, "enabled\n", "")
    return module


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "pi"
    for name in ("state", "sbin", "etc-source", "home/.ssh", "units/timers.target.wants",
                 "units/cpbl393-a.service.d", "home/.cpbl393-app/runtime/logs",
                 "home/.cpbl393-app/pgdata", "home/.cpbl393-app/logs", "home/cpbl-fetcher/www-supply",
                 "home/cpbl393-backups", "home/Desktop"):
        (root / name).mkdir(parents=True)
    (root / "units/cpbl393-a.timer").write_text("[Timer]\nOnCalendar=*-*-* 10:10:00 Asia/Taipei\n")
    (root / "units/cpbl393-a.service.d/x.conf").write_text("[Service]\n")
    (root / "units/timers.target.wants/cpbl393-a.timer").symlink_to("/x/cpbl393-a.timer")
    (root / "units/other.service").write_text("x")
    (root / "etc-source/features.env").write_text("SECRET=topsecret\n")
    (root / "home/.ssh/key").write_text("PRIVATE-KEY-BODY\n")
    (root / "home/.cpbl393-app/runtime/app.py").write_text("print(1)\n")
    mbr = bytearray(512)
    for slot, part in enumerate(((16, 32), (48, 64))):
        struct.pack_into("<II", mbr, 446 + 16 * slot + 8, *part)
        place = root / f"sys/mmcblk0/mmcblk0p{slot + 1}"
        place.mkdir(parents=True)
        (place / "start").write_text(f"{part[0]}\n")
        (place / "size").write_text(f"{part[1]}\n")
    mbr[510:] = b"\x55\xaa"
    # 大於一個讀取區塊（8 MiB），走到迴圈第二輪。
    (root / "device").write_bytes(bytes(mbr) + os.urandom(1 << 20) + bytes((9 << 20) - 512))
    return root


# ------------------------------------------------------------------ 指紋


@pytest.mark.parametrize("change", [
    "home/.cpbl393-app/runtime/empty",          # WP3 的「加一個空檔」
    "home/.cpbl393-new-version",                # 日後新增的 cpbl 目錄或檔案
    "home/.cpbl393-app/runtime/logs/code.py",   # 只有第一層的 logs 才排除
    "units/cpbl393-a.service.d/y.conf",
    "units/cpbl491-b.timer",
    "etc-source/new.conf",
    "home/.ssh/known_hosts",
    "sbin/cpbl491-pi",
    "crontab",
])
def test_fingerprint_sees_what_a_rebuild_needs(tree: Path, change: str) -> None:
    pi = load_pi(tree)
    before = pi.fingerprint()
    assert before == pi.fingerprint()
    (tree / change).write_text("")
    assert pi.fingerprint() != before


@pytest.mark.parametrize("change", [
    "home/.cpbl393-app/pgdata/base",
    "home/.cpbl393-app/logs/today",
    "home/cpbl-fetcher/www-supply/request",
    "home/cpbl393-backups/x.archive",
    "home/Desktop/x",
    "units/unrelated.timer",
    "state/image-fingerprint",
])
def test_fingerprint_ignores_daily_and_restorable_data(tree: Path, change: str) -> None:
    pi = load_pi(tree)
    before = pi.fingerprint()
    (tree / change).write_text("changed")
    assert pi.fingerprint() == before


def test_fingerprint_sees_removed_enablement_link_and_same_size_edit(tree: Path) -> None:
    pi = load_pi(tree)
    before = pi.fingerprint()
    (tree / "etc-source/features.env").write_text("SECRET=topsecreT\n")
    edited = pi.fingerprint()
    assert edited != before
    (tree / "units/timers.target.wants/cpbl393-a.timer").unlink()
    assert pi.fingerprint() != edited


def test_check_is_red_until_an_image_matches(tree: Path) -> None:
    pi = load_pi(tree)
    assert pi.main(["check"]) == 1
    pi.write_state(pi.fingerprint())
    assert pi.main(["check"]) == 0
    assert pi.main(["invalidate"]) == 0
    assert pi.main(["check"]) == 1


def test_missing_required_directory_is_an_error_not_a_quiet_match(tree: Path) -> None:
    pi = load_pi(tree)
    shutil.rmtree(tree / "etc-source")
    with pytest.raises(FileNotFoundError):
        pi.main(["check"])


@pytest.mark.parametrize("argv", [[], ["--help"], ["image", "x"], ["image; id"], ["shell"]])
def test_only_fixed_subcommands_are_accepted(tree: Path, argv: list[str]) -> None:
    pi = load_pi(tree)
    assert pi.main(argv) == 64
    assert not pi.STATE.exists()


@pytest.mark.parametrize(("when", "expected"), [
    ("2026-12-22 09:54", False), ("2026-12-22 09:55", True), ("2026-12-22 11:44", True),
    ("2026-12-22 11:45", False), ("2026-12-22 13:10", False),
    ("2026-12-21 13:00", True), ("2026-12-21 14:29", True), ("2026-12-21 14:30", False),
])
def test_blackout_windows(tree: Path, when: str, expected: bool) -> None:
    assert load_pi(tree).in_blackout(datetime.fromisoformat(when)) is expected


# ------------------------------------------------------------------ 做映像檔（兩端一起）


@pytest.fixture
def mac(tmp_path: Path, tree: Path) -> dict:
    """替身 ssh 執行真正的 cpbl491-pi；FAULT 決定哪裡壞掉。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "ssh.log"
    _exec(bin_dir / "ssh", f"""#!{sys.executable} -B
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT / 'tests')!r})
fault = os.environ.get("FAULT", "")
command = sys.argv[-1]
if "INNER" not in os.environ:
    with open({str(log)!r}, "a") as handle:
        handle.write(command + "\\n")
prefix = "sudo -n /usr/local/sbin/cpbl491-pi "
assert command.startswith(prefix), command
if fault == "unreachable":
    sys.exit(255)
if "INNER" not in os.environ:
    done = subprocess.run([sys.executable, "-B", *sys.argv], env=dict(os.environ, INNER="1"),
                          capture_output=True)
    out, err, rc = done.stdout, done.stderr, done.returncode
    if command.endswith(" image"):
        if fault == "truncated":
            out = out[: len(out) // 2]
        if fault == "dropped":
            out, rc = out[: len(out) // 2], 255
        if fault == "sha":
            err = err.replace(b"sha256=", b"sha256=0")
        if fault == "report":
            err = err.replace(b"cpbl491 end\\n", b"")
    sys.stdout.buffer.write(out)
    sys.stderr.buffer.write(err)
    sys.exit(rc)
from test_pi_image import load_pi
pi = load_pi(Path({str(tree)!r}))
if fault == "busy":
    pi.busy_reason = lambda: "busy"
if fault == "partitions":
    pi.SYSFS = Path({str(tree)!r}) / "sys-missing" / "mmcblk0"
if fault == "busy-later":
    answers = iter([None, "busy"])
    pi.busy_reason = lambda: next(answers)
sys.exit(pi.main(command.removeprefix(prefix).split()))
""")
    _exec(bin_dir / "caffeinate", "#!/bin/sh\nexit 0\n")
    images = tmp_path / "backups-491" / "pi-image"
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "PI_HOST": "stub@harness.invalid", "PI_IMAGE_DIR": str(images)}
    return {"env": env, "images": images, "log": log, "bin": bin_dir, "tree": tree}


def _make(mac: dict, *argv: str, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/bash", str(SCRIPT), *argv], env={**mac["env"], **extra},
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)


def _old_image(images: Path, name: str) -> Path:
    path = images / name
    path.mkdir(parents=True)
    (path / "image.img.gz").write_text(name)
    (path / "manifest.txt").write_text("gzip_bytes=1\ndevice_bytes=1\nfingerprint=x\n")
    return path


def _calls(mac: dict) -> list[str]:
    return [line.split()[-1] for line in mac["log"].read_text().splitlines()] if mac["log"].exists() else []


def test_image_round_trip(mac: dict) -> None:
    result = _make(mac)
    assert result.returncode == 0, result.stderr
    (made,) = mac["images"].iterdir()
    device = (mac["tree"] / "device").read_bytes()
    assert gzip.decompress((made / "image.img.gz").read_bytes()) == device
    manifest = (made / "manifest.txt").read_text()
    pi = load_pi(mac["tree"])
    for line in (f"device_bytes={len(device)}", f"sha256={hashlib.sha256(device).hexdigest()}",
                 "partitions=16:32,48:64", f"fingerprint={pi.fingerprint()}",
                 "timer cpbl393-a.timer enabled *-*-* 10:10:00 Asia/Taipei"):
        assert line in manifest.splitlines()
    assert pi.main(["check"]) == 0
    assert _calls(mac) == ["image"]
    assert stat.S_IMODE(mac["images"].stat().st_mode) == 0o700
    assert stat.S_IMODE((made / "image.img.gz").stat().st_mode) == 0o600
    # 金鑰、設定原文與金鑰的個別雜湊都不得外流。
    everything = manifest + result.stdout + result.stderr
    assert "topsecret" not in everything and "PRIVATE-KEY" not in everything
    assert hashlib.sha256((mac["tree"] / "home/.ssh/key").read_bytes()).hexdigest() not in everything


@pytest.mark.parametrize(("fault", "message"), [
    ("truncated", "壓縮檔不完整"), ("dropped", "SSH 退出碼 255"), ("sha", "雜湊"),
    ("partitions", "分割表"), ("report", "報告不完整"), ("busy-later", "SSH 退出碼 1"),
])
def test_failure_leaves_nothing_keeps_old_images_and_invalidates(mac: dict, fault: str, message: str) -> None:
    old = [_old_image(mac["images"], f"pi-2026010{day}T000000") for day in (1, 2, 3)]
    result = _make(mac, FAULT=fault)
    assert result.returncode not in (0, 75)
    assert message in result.stderr
    assert sorted(mac["images"].iterdir()) == old
    assert _calls(mac) == ["image", "invalidate"]
    assert load_pi(mac["tree"]).main(["check"]) == 1


@pytest.mark.parametrize("how", ["reader-gone", "terminated"])
def test_pi_invalidates_by_itself_when_the_mac_disappears(mac: dict, how: str) -> None:
    """Mac 斷線時沒人能下 invalidate，樹莓派端要自己作廢。"""
    process = subprocess.Popen(
        [mac["bin"] / "ssh", "sudo -n /usr/local/sbin/cpbl491-pi image"], env={**mac["env"], "INNER": "1"},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    process.stdout.read(10)
    if how == "terminated":
        process.terminate()
    process.stdout.close()
    assert process.wait(timeout=30) != 0
    assert (mac["tree"] / "state/image-fingerprint").read_text() == "invalid\n"


def test_refusal_keeps_the_recorded_fingerprint(mac: dict) -> None:
    pi = load_pi(mac["tree"])
    pi.write_state(pi.fingerprint())
    result = _make(mac, FAULT="busy")
    assert result.returncode == 75
    assert not list(mac["images"].iterdir())
    assert _calls(mac) == ["image"]
    assert pi.main(["check"]) == 0


def test_unreachable_host_says_the_state_may_be_stale(mac: dict) -> None:
    result = _make(mac, FAULT="unreachable")
    assert result.returncode == 1
    assert "可能誤報綠燈" in result.stderr
    assert not list(mac["images"].iterdir())


def test_low_disk_space_stops_before_connecting(mac: dict) -> None:
    _exec(mac["bin"] / "df", "#!/bin/sh\necho header\necho x 1 1 39062500 1% /\n")
    result = _make(mac)
    assert result.returncode == 1 and "40 GB" in result.stderr
    assert not _calls(mac) and not list(mac["images"].iterdir())


def test_rotation_keeps_two_and_touches_only_its_own_names(mac: dict) -> None:
    images = mac["images"]
    old = [_old_image(images, f"pi-2026010{day}T000000") for day in (1, 2, 3)]
    foreign = [_old_image(images, "pi-keep"), _old_image(images, "alphadb-prod-20261221"),
               _old_image(images.parent.parent / "backups-491-interim", "pi-20250101T000000")]
    incomplete = images / "pi-20250101T000000"
    incomplete.mkdir()
    result = _make(mac)
    assert result.returncode == 0, result.stderr
    assert [path.exists() for path in old] == [False, False, True]
    assert all((path / "image.img.gz").exists() for path in foreign) and incomplete.exists()
    assert len([p for p in images.glob("pi-20*") if (p / "manifest.txt").exists()]) == 2


def test_second_run_is_refused_while_a_partial_exists(mac: dict) -> None:
    (mac["images"] / ".partial").mkdir(parents=True)
    result = _make(mac)
    assert result.returncode == 1
    assert (mac["images"] / ".partial").exists() and not _calls(mac)


def test_status_and_help_do_not_connect_or_write(mac: dict) -> None:
    assert "還沒有映像檔" in _make(mac, "status").stdout
    assert _make(mac, "--help").returncode == 0
    assert _make(mac, "status", "x").returncode == 64
    assert not mac["images"].exists() and not _calls(mac)
    _old_image(mac["images"], "pi-20260101T000000")
    assert "pi-20260101T000000" in _make(mac, "status").stdout
    assert not _calls(mac)


# ------------------------------------------------------------------ 停擺通知


@pytest.fixture
def host(tmp_path: Path) -> dict:
    etc, state, bin_dir = tmp_path / "etc", tmp_path / "state", tmp_path / "bin"
    for path in (etc, state, bin_dir):
        path.mkdir()
    (etc / "alive.url").write_text(URL + "\n")
    (etc / "image.url").write_text(URL[:-1] + "2\n")
    body = (BACKUP / "cpbl491-heartbeat").read_text(encoding="utf-8")
    for old, new in (("/etc/cpbl491", etc), ("/var/lib/cpbl491", state),
                     ("/dev/shm/cpbl491-pause", tmp_path / "pause"),
                     ("/usr/local/sbin/cpbl491-pi", tmp_path / "cpbl491-pi")):
        assert old in body
        body = body.replace(old, str(new))
    _exec(tmp_path / "heartbeat", body)
    _exec(bin_dir / "curl", f'#!/bin/sh\necho "$@" >> {tmp_path}/argv\ncat >> {tmp_path}/pings\n'
                            'exit "${CURL_RC:-0}"\n')
    return {"dir": tmp_path, "etc": etc, "state": state, "bin": bin_dir}


def _beat(host: dict, **extra: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    pings = host["dir"] / "pings"
    pings.unlink(missing_ok=True)
    result = subprocess.run(["/bin/bash", str(host["dir"] / "heartbeat")], capture_output=True, text=True,
                            env={"PATH": f"{host['bin']}:/usr/bin:/bin", **extra}, check=False)
    sent = pings.read_text().splitlines() if pings.exists() else []
    assert "hc-ping" not in result.stdout + result.stderr
    assert "hc-ping" not in ((host["dir"] / "argv").read_text() if (host["dir"] / "argv").exists() else "")
    return result, [line.removeprefix('url = "').removesuffix('"').rsplit("-", 1)[1][-6:] for line in sent]


def _pi_check(host: dict, rc: int) -> None:
    _exec(host["dir"] / "cpbl491-pi", f'#!/bin/sh\n[ "$1" = check ] && exit {rc}\nexit 9\n')


def test_heartbeat_on_vps_only_reports_alive(host: dict) -> None:
    result, sent = _beat(host)
    assert result.returncode == 0 and sent == ["000001"]


def test_heartbeat_reports_failure_when_the_disk_is_not_writable(host: dict) -> None:
    (host["state"] / "probe").mkdir()
    result, sent = _beat(host)
    assert result.returncode == 1 and sent == ["1/fail"]


def test_image_check_runs_daily_and_again_after_the_state_changes(host: dict) -> None:
    _pi_check(host, 1)
    assert _beat(host)[1] == ["000001", "2/fail"]
    assert _beat(host)[1] == ["000001"]
    _pi_check(host, 0)
    checked = host["state"] / "image-checked"
    os.utime(checked, (1, 1))
    (host["state"] / "image-fingerprint").write_text("x")
    assert _beat(host)[1] == ["000001", "000002"]
    checked.write_text("2000-01-01\n")
    assert _beat(host)[1] == ["000001", "000002"]


def test_unsent_image_result_is_retried_next_hour(host: dict) -> None:
    _pi_check(host, 1)
    assert _beat(host, CURL_RC="22")[0].returncode == 1
    assert _beat(host)[1] == ["000001", "2/fail"]


def test_pause_flag_silences_and_bad_url_is_an_error(host: dict) -> None:
    (host["dir"] / "pause").write_text("")
    assert _beat(host)[1] == []
    (host["dir"] / "pause").unlink()
    (host["etc"] / "alive.url").write_text("https://example.invalid/x\n")
    result, sent = _beat(host)
    assert result.returncode == 1 and sent == []


# ------------------------------------------------------------------ 安裝


def _install(tmp_path: Path, role: str, stdin: str, tamper: str = "") -> tuple[subprocess.CompletedProcess, Path]:
    stage, system, bin_dir = tmp_path / "stage", tmp_path / "system", tmp_path / "ibin"
    if not stage.exists():
        stage.mkdir()
        bin_dir.mkdir()
        for name in ("usr/local/sbin", "etc/sudoers.d", "etc/systemd/system", "var/lib"):
            (system / name).mkdir(parents=True)
        lines = []
        for path in BACKUP.glob("cpbl491-*"):
            shutil.copy2(path, stage / path.name)
            lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
        (stage / "SHA256SUMS").write_text("".join(lines))
        body = (BACKUP / "install.sh").read_text(encoding="utf-8")
        for old in ("/etc/", "/var/lib/", "/usr/local/sbin/"):
            body = body.replace(old, f"{system}{old}")
        _exec(stage / "install.sh", body)
        _exec(bin_dir / "id", "#!/bin/sh\necho 0\n")
        for name in ("systemctl", "systemd-analyze", "visudo"):
            _exec(bin_dir / name, f'#!/bin/sh\necho "{name} $@" >> {tmp_path}/system.log\n')
    if tamper:
        (stage / tamper).write_text("tampered\n")
    python_dir = Path(sys.executable).parent
    result = subprocess.run(["/bin/bash", str(stage / "install.sh"), role], input=stdin, text=True,
                            capture_output=True, check=False,
                            env={"PATH": f"{bin_dir}:{python_dir}:/usr/bin:/bin:/sbin"})
    return result, system


def _installed(system: Path) -> dict[str, int]:
    return {str(p.relative_to(system)): stat.S_IMODE(p.stat().st_mode) for p in system.rglob("*") if p.is_file()}


@pytest.mark.skipif(shutil.which("sha256sum", path="/usr/bin:/bin:/sbin") is None, reason="需要 sha256sum")
class TestInstall:
    def test_pi_install_is_complete_and_repeatable(self, tmp_path: Path) -> None:
        result, system = _install(tmp_path, "pi", f"{URL}\n {URL} \n")
        assert result.returncode == 0, result.stderr
        expected = {
            "etc/cpbl491/alive.url": 0o600, "etc/cpbl491/image.url": 0o600,
            "etc/sudoers.d/cpbl491-pi": 0o440, "usr/local/sbin/cpbl491-pi": 0o755,
            "usr/local/sbin/cpbl491-heartbeat": 0o755,
            "etc/systemd/system/cpbl491-heartbeat.service": 0o644,
            "etc/systemd/system/cpbl491-heartbeat.timer": 0o644,
        }
        assert _installed(system) == expected
        assert URL not in result.stdout + result.stderr
        again, _ = _install(tmp_path, "pi", "\n\n")
        assert again.returncode == 0, again.stderr
        assert (system / "etc/cpbl491/image.url").read_text() == URL + "\n"

    def test_vps_install_has_no_card_reader(self, tmp_path: Path) -> None:
        result, system = _install(tmp_path, "vps", URL + "\n")
        assert result.returncode == 0, result.stderr
        assert not any("cpbl491-pi" in name or "image" in name for name in _installed(system))

    @pytest.mark.parametrize(("stdin", "tamper"), [
        ("https://example.invalid/x\n", ""), ("\n", ""), (f"{URL}\n{URL}\n", "cpbl491-pi.sudoers"),
    ])
    def test_refused_install_changes_nothing(self, tmp_path: Path, stdin: str, tamper: str) -> None:
        result, system = _install(tmp_path, "pi", stdin, tamper)
        assert result.returncode != 0
        assert _installed(system) == {}
        log = tmp_path / "system.log"
        assert "systemctl" not in (log.read_text() if log.exists() else "")


def test_sudoers_allows_exactly_two_fixed_commands() -> None:
    text = (BACKUP / "cpbl491-pi.sudoers").read_text(encoding="utf-8")
    (rule,) = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert rule == ("ruan ALL=(root) NOPASSWD: /usr/local/sbin/cpbl491-pi image, "
                    "/usr/local/sbin/cpbl491-pi invalidate")
    visudo = shutil.which("visudo", path="/usr/sbin:/usr/bin")
    if visudo:
        subprocess.run([visudo, "-cf", str(BACKUP / "cpbl491-pi.sudoers")], check=True, capture_output=True)


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="需要 systemd-analyze（CI 的 Linux 才有）")
def test_units_pass_systemd_verify(tmp_path: Path) -> None:
    service = (BACKUP / "cpbl491-heartbeat.service").read_text(encoding="utf-8")
    (tmp_path / "cpbl491-heartbeat.service").write_text(
        service.replace("/usr/local/sbin/cpbl491-heartbeat", "/bin/true"))
    shutil.copy2(BACKUP / "cpbl491-heartbeat.timer", tmp_path)
    units = [str(tmp_path / f"cpbl491-heartbeat.{kind}") for kind in ("service", "timer")]
    result = subprocess.run(["systemd-analyze", "verify", "--recursive-errors=no", *units],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
