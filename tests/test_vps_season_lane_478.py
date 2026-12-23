"""#478：VPS 賽季 lane 的年度授權——啟動器、授權檔產生器、systemd 條件與 compose 疊加檔。

不連 VPS、不啟動 Docker：啟動器的 ``execve`` 換成擷取器，檔案擁有者檢查（root 專屬）換成記錄用替身；
擁有者與權限檢查本身由 ``test_sealed_*`` 直接測。
"""

from __future__ import annotations

import configparser
import hashlib
import importlib.util
import json
import re
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
import yaml

LANE = Path(__file__).resolve().parents[1] / "ops" / "vps" / "season-lane"
HOST_ROOT = "/var/lib/cpbl393-scoped-publish"
FAKE_BASE = "ab" * 32  # 假值：生涯基底指紋
FAKE_MATCHUPS = "ef" * 32  # 假值：投打對戰的生涯基底指紋
WITH_MATCHUPS = ("--matchup-base-sha256", FAKE_MATCHUPS)
FAKE_IMAGE = "sha256:" + "cd" * 32  # 假值：lane 專用映像


def _module(name):
    spec = importlib.util.spec_from_file_location("lane_" + name, LANE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _render(tmp_path, year, *extra):
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    for name in ("mv2023.csv", "mv2024.csv", "mv2025.csv"):
        (models / name).write_text("fake " + name)
    dest = tmp_path / f"policy-{year}"
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(LANE / "render_policy.py"), "--year", str(year),
         "--model-root", str(models), "--career-base-sha256", FAKE_BASE, "--dest", str(dest), *extra],
        capture_output=True, text=True)
    return result, dest


# ------------------------------------------------------------------ 授權檔與啟用檔產生器

def test_render_policy_binds_every_file_to_the_requested_year(tmp_path):
    result, dest = _render(tmp_path, 2027, *WITH_MATCHUPS)
    assert result.returncode == 0, result.stderr
    weekly, daily = (json.loads((dest / name).read_bytes()) for name in ("approved.json", "daily-approved.json"))
    for policy in (weekly, daily):
        assert policy["year"] == 2027
        assert policy["expires_at"] == "2027-12-31T23:59:59+08:00"
        assert policy["weekly"] == {"recent_days": 14, "max_games": 30}
    assert daily["career_base_sha256"] == FAKE_BASE and "career_base_sha256" not in weekly
    assert daily["matchup_base_sha256"] == FAKE_MATCHUPS and "matchup_base_sha256" not in weekly
    digest = {name: hashlib.sha256((dest / name).read_bytes()).hexdigest()
              for name in ("approved.json", "daily-approved.json")}
    gates = {path.name: json.loads(path.read_bytes()) for path in dest.glob("*writer-go")}
    assert gates == {
        "weekly-pitches-vps-2027-writer-go": {"version": 1, "scope": "vps-season-weekly", "year": 2027,
                                              "policy_sha256": digest["approved.json"]},
        "daily-pitches-vps-2027-writer-go": {"version": 1, "scope": "vps-season-daily", "year": 2027,
                                             "policy_sha256": digest["daily-approved.json"]},
        "non-a-results-2027-writer-go": {"version": 1, "scope": "non-a-results", "year": 2027,
                                         "policy_sha256": digest["daily-approved.json"]},
    }


def test_render_policy_requires_an_explicit_plausible_year(tmp_path):
    result, dest = _render(tmp_path, 27)
    assert result.returncode == 2 and not dest.exists()
    missing = subprocess.run([sys.executable, "-I", "-B", str(LANE / "render_policy.py"), "--model-root", str(tmp_path),
                              "--career-base-sha256", FAKE_BASE, "--dest", str(tmp_path / "x")],
                             capture_output=True, text=True)
    assert missing.returncode == 2 and "--year" in missing.stderr


def _accepted(path, monkeypatch, at=(2027, 3, 28, 11, 10), **changes):
    """容器端讀這份授權檔；``changes`` 先改掉幾個欄位（``None``＝拿掉）。"""
    from zoneinfo import ZoneInfo

    from cpbl.ingest import vps_season_pipeline as pipeline

    path.chmod(0o600)
    policy = {**json.loads(path.read_bytes()), **changes}
    path.write_text(json.dumps({name: value for name, value in policy.items() if value is not None}))
    path.chmod(0o440)
    real = Path.lstat

    class Root:  # 容器內授權檔由 root 擁有；測試機上只替換擁有者欄位。
        def __init__(self, info):
            self._info = info

        def __getattr__(self, name):
            return {"st_uid": 0, "st_gid": pipeline.os.getgid()}.get(name, getattr(self._info, name))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", lambda self: Root(real(self)) if self == path else real(self))
        return pipeline.read_policy(path, hashlib.sha256(path.read_bytes()).hexdigest(),
                                    datetime(*at, tzinfo=ZoneInfo("Asia/Taipei")))


def test_rendered_daily_policy_is_accepted_by_the_container_side_reader(tmp_path, monkeypatch):
    from cpbl.ingest import vps_season_pipeline as pipeline

    result, dest = _render(tmp_path, 2027, *WITH_MATCHUPS)
    assert result.returncode == 0, result.stderr
    path = dest / "daily-approved.json"
    policy = _accepted(path, monkeypatch)
    assert policy["year"] == 2027
    assert policy["daily"] == ["canonical", "pa", "labels", "advanced", "splits", "www", "sabr", "f_box", "matchups"]
    assert set(policy["daily"]) == pipeline.DAILY
    for wrong in ((2026, 12, 31, 11, 10), (2028, 1, 1, 0, 0)):
        with pytest.raises(ValueError, match="season_pipeline_policy"):
            _accepted(path, monkeypatch, wrong)


def test_matchups_are_approved_only_together_with_their_base(tmp_path, monkeypatch):
    """補正還沒做，或要停掉這一組時，產生器不帶指紋，授權檔就沒有這一組；容器端兩者缺一都不收。"""
    result, dest = _render(tmp_path, 2027)
    assert result.returncode == 0, result.stderr
    path = dest / "daily-approved.json"
    without = _accepted(path, monkeypatch)
    assert "matchups" not in without["daily"] and "matchup_base_sha256" not in without
    for changes in ({"matchup_base_sha256": FAKE_MATCHUPS}, {"daily": [*without["daily"], "matchups"], "matchup_base_sha256": None},
                    {"daily": [*without["daily"], "matchups"], "matchup_base_sha256": "短"}):
        with pytest.raises(ValueError, match="season_pipeline_career_anchor_scope"):
            _accepted(path, monkeypatch, **changes)
    result, dest = _render(tmp_path, 2028, "--matchup-base-sha256", "短")
    assert result.returncode == 2 and not dest.exists()


def test_the_lane_reads_no_official_matchup_page_and_never_touches_pregame_snapshots():
    ingest = LANE.parents[2] / "src" / "cpbl" / "ingest"
    sources = [path for path in (*LANE.iterdir(), *ingest.glob("vps_*.py"), *ingest.glob("pi_www_*.py"),
                                 *ingest.glob("matchup_*.py")) if path.is_file()]
    assert len(sources) > 15

    def mention(*words):
        return {path.name for path in sources if any(word in path.read_text() for word in words)}

    assert mention("cpbl_fighting", "/team/fighting", "pregame_snapshots") == set()
    assert mention("batter_pitcher_matchups") == {"matchup_calc.py", "matchup_store.py", "matchup_correction.py"}


# ------------------------------------------------------------------ 啟動器

class Launcher:
    """在 tmp 目錄重現主機布局；``year`` 是台北今年。"""

    def __init__(self, tmp_path, monkeypatch, year):
        self.module, self.calls, self.sealed = _module("run"), [], []
        self.root = tmp_path / "host"
        (self.root / "enabled").mkdir(parents=True)
        self.base = self.root / self.module.BASE.name
        self.base.mkdir()
        monkeypatch.setattr(self.module, "ROOT", self.root)
        monkeypatch.setattr(self.module, "BASE", self.base)
        monkeypatch.setattr(self.module.os, "getuid", lambda: 0)
        monkeypatch.setattr(self.module.os, "execve", lambda *args: self.calls.append(args))

        def sealed(path, mode, group):
            self.sealed.append((path.name, mode, group))
            return path.read_bytes()

        monkeypatch.setattr(self.module, "sealed", sealed)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                assert str(tz) == "Asia/Taipei"
                return datetime(year, 3, 28, 11, 10, tzinfo=tz)

        monkeypatch.setattr(self.module, "datetime", Clock)

    def install(self, rendered, *, gates=True):
        for name in ("approved.json", "daily-approved.json"):
            (self.base / name).write_bytes((rendered / name).read_bytes())
        (self.base / "image-id").write_text(FAKE_IMAGE + "\n")
        if gates:
            for gate in rendered.glob("*writer-go"):
                (self.root / "enabled" / gate.name).write_bytes(gate.read_bytes())


@pytest.mark.parametrize("lane", ["daily", "weekly"])
def test_launcher_runs_only_with_this_years_gate(tmp_path, monkeypatch, lane):
    _, rendered = _render(tmp_path, 2027)
    host = Launcher(tmp_path, monkeypatch, 2027)
    host.install(rendered)
    host.module.launch(lane)
    (program, argv, env), = host.calls
    assert program == "/usr/bin/docker" and argv[-3:] == ("--name", f"cpbl393-vps-season-{lane}-once", "publish")
    card = "daily-approved.json" if lane == "daily" else "approved.json"
    assert env["VPS_SEASON_JOB"] == f"vps-season-{lane}"
    assert env["VPS_SEASON_POLICY_FILE"] == str(host.base / card)
    assert env["VPS_SEASON_POLICY_SHA256"] == hashlib.sha256((host.base / card).read_bytes()).hexdigest()


@pytest.mark.parametrize("lane", ["daily", "weekly"])
@pytest.mark.parametrize("gate_year", [2026, 2028])
def test_other_years_gate_never_starts_a_container(tmp_path, monkeypatch, lane, gate_year):
    """今年 2027，現場只有別年的啟用檔（含留在原地的 2026 檔）→ 不啟動、不當成錯誤。"""
    _, rendered = _render(tmp_path, 2027)
    host = Launcher(tmp_path, monkeypatch, 2027)
    host.install(rendered, gates=False)
    _, other = _render(tmp_path, gate_year)
    for gate in other.glob("*writer-go"):
        (host.root / "enabled" / gate.name).write_bytes(gate.read_bytes())
    assert host.module.launch(lane) == {"lane": lane, "state": "held_no_policy"}
    assert host.calls == []


@pytest.mark.parametrize("change", [{"year": 2026}, {"policy_sha256": "0" * 64}, {"scope": "other"}, {"version": 2}])
def test_gate_named_for_this_year_but_bound_to_something_else_is_refused(tmp_path, monkeypatch, change):
    _, rendered = _render(tmp_path, 2027)
    host = Launcher(tmp_path, monkeypatch, 2027)
    host.install(rendered)
    gate = host.root / "enabled/daily-pitches-vps-2027-writer-go"
    gate.write_text(json.dumps({**json.loads(gate.read_bytes()), **change}))
    with pytest.raises(ValueError, match="season_gate_binding"):
        host.module.launch("daily")
    assert host.calls == []


# ------------------------------------------------------------------ 只給 lane 用的映像

def _files(argv):
    return [argv[i + 1] for i, item in enumerate(argv) if item == "-f"]


def test_lane_image_comes_from_its_own_root_only_record(tmp_path, monkeypatch):
    _, rendered = _render(tmp_path, 2027)
    host = Launcher(tmp_path, monkeypatch, 2027)
    host.install(rendered)
    host.module.launch("daily")
    (_, argv, env), = host.calls
    assert env["VPS_SEASON_IMAGE"] == FAKE_IMAGE
    assert ("image-id", 0o600, 0) in host.sealed
    # 共用 compose 先載入、lane 疊加檔在後：image 由後者覆蓋，共用檔本身不動。
    assert _files(argv) == [str(host.root / "compose.yml"), *(str(host.base / name) for name in (
        "compose.season.yml", "compose.season-models.yml", "compose.season-pi-source.yml"))]
    host.calls.clear()
    host.module.launch("weekly")
    assert _files(host.calls[0][1]) == [str(host.root / "compose.yml"), *(str(host.base / name) for name in (
        "compose.season.yml", "compose.season-pi-source.yml"))]


@pytest.mark.parametrize("change", [{"allow_www": False}, {"daily": []}])
def test_the_request_folder_for_the_pi_is_mounted_only_when_box_requests_are_approved(tmp_path, monkeypatch, change):
    _, rendered = _render(tmp_path, 2027)
    host = Launcher(tmp_path, monkeypatch, 2027)
    host.install(rendered)
    card, gate = host.base / "approved.json", host.root / "enabled/weekly-pitches-vps-2027-writer-go"
    card.write_text(json.dumps({**json.loads(card.read_bytes()), **change}))
    gate.write_text(json.dumps({**json.loads(gate.read_bytes()), "policy_sha256": hashlib.sha256(card.read_bytes()).hexdigest()}))
    host.module.launch("weekly")
    assert _files(host.calls[0][1]) == [str(host.root / "compose.yml"), str(host.base / "compose.season.yml")]


@pytest.mark.parametrize("body", ["", "cpbl-analytics-runtime-jobs:latest", "sha256:" + "cd" * 31, FAKE_IMAGE + "\nextra"])
def test_lane_image_must_be_an_immutable_id(tmp_path, monkeypatch, body):
    _, rendered = _render(tmp_path, 2027)
    host = Launcher(tmp_path, monkeypatch, 2027)
    host.install(rendered)
    (host.base / "image-id").write_text(body)
    with pytest.raises(ValueError, match="season_image"):
        host.module.launch("daily")
    assert host.calls == []


def _compose(name):
    return yaml.safe_load((LANE / name).read_text(encoding="utf-8"))["services"]


def test_overlay_pins_the_lane_image_and_mounts_no_source_over_it():
    """舊疊加檔把 16 支主機程式 bind 進容器；換映像後若留著，舊程式會蓋掉新映像。"""
    services = _compose("compose.season.yml")
    assert list(services) == ["publish"]
    publish = services["publish"]
    assert publish["image"].startswith("${VPS_SEASON_IMAGE:?")
    assert [(mount["source"], mount["target"], mount["read_only"]) for mount in publish["volumes"]] == [
        ("${VPS_SEASON_POLICY_FILE:?bound policy required}", "/run/cpbl-season-policy.json", True)]
    assert publish["command"][0].startswith("${VPS_SEASON_JOB:?")
    for path in LANE.glob("compose*.yml"):
        for mount in _compose(path.name)["publish"].get("volumes", []):
            assert not mount["target"].startswith(("/app/.venv", "/app/src", "/app/jobs")), path.name
    models, = _compose("compose.season-models.yml")["publish"]["volumes"]
    assert (models["source"], models["target"]) == (f"{HOST_ROOT}/lane-478/model-data", "/app/data/mlb")


def test_launcher_source_has_no_fixed_season():
    assert not re.search(r"20[2-9]\d", (LANE / "run.py").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ systemd

class _UnitParser(configparser.ConfigParser):
    def optionxform(self, optionstr):
        return optionstr


def _unit(name):
    parser = _UnitParser(interpolation=None, strict=False)
    parser.read_string((LANE / name).read_text(encoding="utf-8"))
    return parser


@pytest.mark.parametrize(("name", "lane", "card"), [
    ("cpbl393-vps-season-daily.service", " daily", "daily-approved.json"),
    ("cpbl393-vps-weekly-pitches.service", "", "approved.json"),
])
def test_lane_units_leave_the_year_to_the_launcher(name, lane, card):
    text = (LANE / name).read_text(encoding="utf-8")
    assert not re.search(r"20[2-9]\d|writer-go", text)
    base = f"{HOST_ROOT}/lane-478"
    assert re.findall(r"^ConditionPathExists=(.*)$", text, re.M) == [f"{base}/{card}"]
    assert _unit(name)["Service"]["ExecStart"] == f"/usr/bin/python3 -I -B {base}/run.py{lane}"
    assert str(_module("run").BASE) == base


def _non_a_condition():
    name = "cpbl393-scoped-non-a-results.service.d/20-df-authority.conf"
    text = (LANE / name).read_text(encoding="utf-8")
    assert not re.search(r"20[2-9]\d", text) and "ConditionPathExists" not in text
    command, = re.findall(r"^ExecCondition=(.*)$", text, re.M)
    assert not set("%$\\") & set(command), "systemd 會展開這些字元"
    return shlex.split(command)


@pytest.mark.parametrize(("gate_year", "body", "starts"), [
    (0, '{"version":1,"scope":"non-a-results","year":%d}', True),
    (0, '{"scope":"current-sabr-non-a-df/2026","pi_exit_sha256":"x"}', False),  # 2026 交接格式沒有 year
    (0, '{"version":1,"scope":"non-a-results","year":2001}', False),
    (0, "not json", False),
    (0, "[]", False),
    (-1, '{"version":1,"scope":"non-a-results","year":%d}', False),  # 只有去年的檔
    (None, "", False),
])
def test_non_a_publisher_condition_follows_this_years_gate(tmp_path, gate_year, body, starts):
    argv = _non_a_condition()
    assert argv[:4] == ["/usr/bin/python3", "-I", "-B", "-c"] and len(argv) == 5
    assert f"{HOST_ROOT}/enabled/non-a-results-" in argv[4]
    from zoneinfo import ZoneInfo

    year = datetime.now(ZoneInfo("Asia/Taipei")).year
    if gate_year is not None:
        text = body % (year + gate_year) if "%d" in body else body
        (tmp_path / f"non-a-results-{year + gate_year}-writer-go").write_text(text)
    code = argv[4].replace(f"{HOST_ROOT}/enabled", str(tmp_path))
    done = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True)
    # systemd：ExecCondition 0＝執行；1–254＝略過而不算失敗；255 或被訊號中止才算失敗。
    assert done.returncode == (0 if starts else 1), done.stderr
