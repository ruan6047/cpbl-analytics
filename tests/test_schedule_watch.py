"""排程偵測器的行為守衛（OPS-SCHEDULE-FAILURE-BLIND1／#132）。

**這一檔的主體是變異檢驗，不是正常路徑。** 卡面驗收條件第 3 條逐字要求「必須驗證告警
機制自己會響：刻意讓一個排程失敗，確認訊號真的出現。沒做過這件事的偵測器不算數」。
因此每一種判定都有一個 case **人為讓該情境成立**，斷言偵測器真的報出來；正常路徑另有
負控制（`test_healthy_schedule_reports_nothing`），確保這些斷言不是恆真。

決定性：全部走假 repo ＋ `now` 覆寫 ＋ 注入式 launchctl／開機探針。**不觸網、不碰真實
launchd、不觸發任何爬蟲。**
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
WATCH = ROOT / "scripts" / "schedule_watch.py"
REAL_REGISTRY = ROOT / "scripts" / "schedule-registry.json"
TAIPEI = timezone(timedelta(hours=8))


def _load_module():
    spec = importlib.util.spec_from_file_location("_schedule_watch", WATCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sw = _load_module()

DAILY = {"kind": "daily", "hour": 10, "minute": 10}
WEEKLY_MON = {"kind": "weekly", "weekday": 1, "hour": 14, "minute": 10}

PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>StartCalendarInterval</key>
  <dict>
{interval}  </dict>
</dict>
</plist>
"""


def _write_plist(path: Path, label: str, cadence: dict) -> None:
    lines = ""
    if cadence["kind"] == "weekly":
        lines += f"    <key>Weekday</key><integer>{cadence['weekday']}</integer>\n"
    lines += f"    <key>Hour</key><integer>{cadence['hour']}</integer>\n"
    lines += f"    <key>Minute</key><integer>{cadence['minute']}</integer>\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(PLIST_TEMPLATE.format(label=label, interval=lines), encoding="utf-8")


def _job(label: str, cadence: dict, *, effective_from="2026-08-01", history_from="2026-08-01",
         expected_installed=True) -> dict:
    return {
        "label": label,
        "plist": f"scripts/{label}.plist",
        "cadence": cadence,
        "effective_from": effective_from,
        "expected_installed": expected_installed,
        "expected_installed_reason": "測試用",
        "status_path": f"logs/last-{label}.json",
        "history_path": f"logs/schedule-history/{label}.jsonl",
        "history_from": history_from,
    }


def _build_repo(tmp_path: Path, jobs: list, *, anchor: str = "2026-01-01") -> tuple[Path, dict]:
    """假 repo。`anchor` 預設落在很早的過去＝「這套機制早就部署好了」。

    ⚠️ 必須明寫，不能讓它由第一次執行自己產生：那樣錨點會等於 `now`，判定下界把所有
    被測週期都擋掉，於是每一條缺席／失敗測試都變成恆真的空斷言。錨點自己的行為另有
    專門的一組測試（見檔尾「部署錨點」節）。
    """
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    for job in jobs:
        _write_plist(repo / job["plist"], job["label"], job["cadence"])
    if anchor is not None:
        path = repo / sw.ANCHOR_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"anchor_date": anchor, "anchor_at": f"{anchor}T00:00:00+08:00"}),
                        encoding="utf-8")
    return repo, {"schema_version": 1, "jobs": jobs}


def _write_history(repo: Path, label: str, records: list) -> None:
    path = repo / "logs" / "schedule-history" / f"{label}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _record(started: str, state: str, *, trigger="launchd", exit_code=None,
            failed_phase=None, log=None, finished: str | None = None) -> dict:
    """`finished` 與 `started` 分開很重要：終態列的 `observed_at` 才是它**何時存在**。

    2026-08-10 那次 10:10 起跑、11:50:37 才寫入 failed——若把兩者混為一談，`--now`
    回放會在 11:00 就「看到」還不存在的終態，把偵測器的能力誇大成它沒有的。
    """
    ended = None if state == "running" else (finished or started)
    return {"schema_version": 1, "label": "x", "state": state, "trigger": trigger,
            "started_at": started, "finished_at": ended,
            "exit_code": exit_code, "failed_phase": failed_phase, "log": log,
            "note": None, "observed_at": ended or started}


def _evaluate(repo: Path, registry: dict, now: str, *, installed=True, listing=(),
              api_url="none", boots=(), logins=()) -> dict:
    return sw.evaluate(
        registry, repo, sw.parse_timestamp(now), api_url, 1.0, 60,
        installed_probe=(installed if callable(installed) else (lambda _label: installed)),
        listing_probe=lambda: list(listing),
        boot_probe=lambda: list(boots), login_probe=lambda: list(logins),
    )


def _verdicts(report: dict) -> set:
    found = {f["verdict"] for f in report["registry_findings"]}
    found |= {f["verdict"] for f in report["global_findings"]}
    for job in report["jobs"]:
        found |= {f["verdict"] for f in job["findings"]}
    return found


# ----------------------------------------------------------------- 週期數學

@pytest.mark.parametrize(("now", "expected"), [
    ("2026-08-15T09:00:00+0800", "2026-08-14T10:10:00+08:00"),   # 還沒到今天的觸發點
    ("2026-08-15T10:10:00+0800", "2026-08-15T10:10:00+08:00"),   # 剛好命中
    ("2026-08-15T21:10:00+0800", "2026-08-15T10:10:00+08:00"),   # 偵測器實際執行的時刻
])
def test_daily_current_cycle(now: str, expected: str) -> None:
    assert sw.previous_fire(DAILY, sw.parse_timestamp(now)).isoformat() == expected


@pytest.mark.parametrize(("now", "expected"), [
    ("2026-08-15T21:10:00+0800", "2026-08-10T14:10:00+08:00"),   # 週六 → 回到週一
    ("2026-08-10T14:09:59+0800", "2026-08-03T14:10:00+08:00"),   # 差一秒還沒觸發
])
def test_weekly_current_cycle(now: str, expected: str) -> None:
    assert sw.previous_fire(WEEKLY_MON, sw.parse_timestamp(now)).isoformat() == expected


def test_launchd_weekday_zero_is_sunday() -> None:
    """launchd 的 Weekday 0 與 7 都是週日；Python isoweekday 只認 7。搞錯會整整差一天。"""
    cadence = {"kind": "weekly", "weekday": 0, "hour": 9, "minute": 0}
    fire = sw.previous_fire(cadence, sw.parse_timestamp("2026-08-15T21:00:00+0800"))
    assert fire.isoweekday() == 7 and fire.isoformat() == "2026-08-09T09:00:00+08:00"


# ------------------------------------------------- 負控制：正常時必須完全安靜

def test_healthy_schedule_reports_nothing(tmp_path: Path) -> None:
    """負控制。少了這個，下面每一條「會響」的斷言都可能只是因為它恆響。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-13T10:10:00+0800", "running"),
        _record("2026-08-13T10:40:00+0800", "succeeded", exit_code=0),
        _record("2026-08-14T10:10:00+0800", "running"),
        _record("2026-08-14T10:40:00+0800", "succeeded", exit_code=0),
        _record("2026-08-15T10:10:00+0800", "running"),
        _record("2026-08-15T10:40:00+0800", "succeeded", exit_code=0),
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert report["verdict"] == "OK"
    assert report["exit_code"] == 0
    assert report["message"] == "排程一切正常"


# ------------------------------------------------------- 變異檢驗：逐一讓它成立

def test_mutation_missing_cycle_is_reported(tmp_path: Path) -> None:
    """**缺席**：昨天完全沒有紀錄。這是最難的一種——沒跑不會產生任何痕跡，
    只能靠「預期每天有一列而某天沒有」反推。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-13T10:10:00+0800", "succeeded", exit_code=0),
        # 08-14 整天沒有任何列 ← 人為造成的缺席
        _record("2026-08-15T10:10:00+0800", "succeeded", exit_code=0),
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "MISSING" in _verdicts(report)
    assert report["exit_code"] == sw.EXIT_MISSING
    assert "沒跑" in report["message"]


def test_mutation_failed_cycle_is_reported_with_streak(tmp_path: Path) -> None:
    """**失敗**，且訊息必須帶連續次數（需求方裁定四：第 1 天與第 5 天讀起來要不一樣）。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-12T10:10:00+0800", "succeeded", exit_code=0),
        _record("2026-08-13T10:10:00+0800", "failed", exit_code=1, failed_phase="scrape"),
        _record("2026-08-14T10:10:00+0800", "failed", exit_code=1, failed_phase="scrape"),
        _record("2026-08-15T10:10:00+0800", "failed", exit_code=1, failed_phase="sync"),
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert report["exit_code"] == sw.EXIT_FAILED
    assert report["jobs"][0]["streak"] == 3
    assert "連續第 3 天" in report["message"]


def test_mutation_incomplete_run_is_distinguishable_from_absence(tmp_path: Path) -> None:
    """**開跑後死掉**：停在 `running` 而後繼週期已觸發。

    這是「歷史在動工前就寫 running」買到的唯一東西——沒有它，崩潰與從未開跑在觀測上
    完全相同。
    """
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-14T10:10:00+0800", "running"),   # 沒有終態列 ← 被 kill 掉
        _record("2026-08-15T10:10:00+0800", "succeeded", exit_code=0),
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "INCOMPLETE" in _verdicts(report)
    assert "MISSING" not in _verdicts(report)     # 與缺席分得開
    assert report["exit_code"] == sw.EXIT_INCOMPLETE


def test_single_skip_is_silent_but_consecutive_skips_alarm(tmp_path: Path) -> None:
    """單次 lock 撞期是設計內的正常行為（週跑刻意讓路給每日鏈），不該告警。

    真正的病是**永久跳過**——stale lock 留下即永遠 skip、永遠 exit 75、永遠沒訊號。
    以「連續」為判準才打中病灶而不製造噪音。
    """
    job = _job("com.cpbl.weekly", WEEKLY_MON)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.weekly", [
        _record("2026-08-03T14:10:00+0800", "succeeded", exit_code=0),
        _record("2026-08-10T14:10:00+0800", "skipped", exit_code=75),
    ])
    quiet = _evaluate(repo, registry, "2026-08-11T21:10:00+0800")
    assert quiet["exit_code"] == 0

    _write_history(repo, "com.cpbl.weekly", [
        _record("2026-08-17T14:10:00+0800", "skipped", exit_code=75),
    ])
    loud = _evaluate(repo, registry, "2026-08-18T21:10:00+0800")
    assert "SKIPPED_CONSECUTIVE" in _verdicts(loud)
    assert loud["exit_code"] == sw.EXIT_SKIPPED_CONSECUTIVE
    assert "連續第 2 週" in loud["message"]


def test_mutation_job_declared_but_not_installed(tmp_path: Path) -> None:
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", installed=False)

    assert "JOB_NOT_INSTALLED" in _verdicts(report)


def test_mutation_history_corruption_is_counted_not_swallowed(tmp_path: Path) -> None:
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-14T10:10:00+0800", "succeeded", exit_code=0),
        _record("2026-08-15T10:10:00+0800", "succeeded", exit_code=0),
    ])
    path = repo / "logs" / "schedule-history" / "com.cpbl.daily.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"state": "succ\n')            # 截斷的一列（崩潰時可能出現）
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "HISTORY_CORRUPT" in _verdicts(report)
    assert report["jobs"][0]["corrupt_lines"] == 1


# --------------------------------------- 變異檢驗：fail closed 對登記表告警

def test_mutation_plist_on_disk_missing_from_registry(tmp_path: Path) -> None:
    """磁碟有 plist 而登記表沒有 → **對登記表告警，不對 job 告警**（需求方裁定一）。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_plist(repo / "scripts" / "com.cpbl.stranger.plist", "com.cpbl.stranger", DAILY)
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "REGISTRY_INCOMPLETE" in _verdicts(report)
    assert report["exit_code"] == sw.EXIT_REGISTRY


def test_mutation_launchctl_has_a_job_the_registry_does_not(tmp_path: Path) -> None:
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800",
                       listing=["com.cpbl.daily", "com.cpbl.surprise"])

    assert "REGISTRY_INCOMPLETE" in _verdicts(report)


def test_deliberately_uninstalled_job_is_not_reported_as_broken(tmp_path: Path) -> None:
    """#115 死於把刻意邊界當缺陷。`expected_installed=false` 且真的沒裝 ⇒ 完全安靜。"""
    job = _job("com.cpbl.dormant", WEEKLY_MON, effective_from=None, history_from=None,
               expected_installed=False)
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", installed=False)

    assert report["exit_code"] == 0
    assert report["jobs"] == []          # 不判缺席，連評估都不做


def test_mutation_dormant_job_that_got_installed_is_a_registry_conflict(tmp_path: Path) -> None:
    """反向：宣告不該裝卻裝了。方向仍是「先確認是刻意 cutover 還是誤裝」而非指控 job。"""
    job = _job("com.cpbl.dormant", WEEKLY_MON, effective_from=None, history_from=None,
               expected_installed=False)
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", installed=True)

    assert "REGISTRY_CONFLICT" in _verdicts(report)


def test_mutation_cadence_drift_between_registry_and_plist(tmp_path: Path) -> None:
    """cadence 在兩處重複必然漂移，故機械對帳。plist 才是 launchd 真正吃的那份。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_plist(repo / job["plist"], job["label"], {"kind": "daily", "hour": 3, "minute": 10})
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "REGISTRY_INVALID" in _verdicts(report)


def test_mutation_missing_plist_and_missing_field(tmp_path: Path) -> None:
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    (repo / job["plist"]).unlink()
    assert "REGISTRY_INVALID" in _verdicts(_evaluate(repo, registry, "2026-08-15T21:10:00+0800"))

    broken = _job("com.cpbl.daily", DAILY)
    del broken["history_from"]
    repo2, registry2 = _build_repo(tmp_path / "b", [broken])
    assert "REGISTRY_INVALID" in _verdicts(
        _evaluate(repo2, registry2, "2026-08-15T21:10:00+0800"))


def test_mutation_history_from_in_the_future_is_rejected(tmp_path: Path) -> None:
    """`history_from` 落在未來會讓偵測器永久靜默——那是 fail **open**，必須擋掉。"""
    job = _job("com.cpbl.daily", DAILY, history_from="2099-01-01")
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "REGISTRY_INVALID" in _verdicts(report)


def test_registry_problems_suppress_job_claims(tmp_path: Path) -> None:
    """登記表不可信時其餘判定一律不宣稱（優先序最高）。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_plist(repo / "scripts" / "com.cpbl.stranger.plist", "com.cpbl.stranger", DAILY)
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert report["registry_blocked"] is True
    assert report["jobs"] == []


# -------------------------------------------- 部署當天不得整片誤報（#115 的死法）

def test_cycles_before_history_from_are_not_reported_missing(tmp_path: Path) -> None:
    """`effective_from`（job 生效日）與 `history_from`（歷史寫入器生效日）必須分開。

    不分開的話，部署當天整段既有歷史會被報成一片 MISSING，然後告警被關掉——與登記表
    本身要擋的是同一個死法，只是換一個維度。
    """
    job = _job("com.cpbl.daily", DAILY, effective_from="2026-07-19", history_from="2026-08-15")
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert report["exit_code"] == 0
    assert report["jobs"][0]["cycles"] == []    # 08-14 在 history_from 之前，不判


def test_manual_run_does_not_satisfy_a_scheduled_cycle(tmp_path: Path) -> None:
    """手動補跑不算「排程有跑」——否則手動救火會把壞掉的排程蓋成健康。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-14T19:00:00+0800", "succeeded", trigger="manual", exit_code=0),
        _record("2026-08-15T10:10:00+0800", "succeeded", exit_code=0),
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert "MISSING" in _verdicts(report)


def test_machine_off_for_days_aggregates_into_one_message(tmp_path: Path) -> None:
    """launchd 把錯過的多個 interval 合併成一次補跑，故 3 天關機只有 1 次補跑、
    2 個週期是真的缺席。偵測器如實報出，但訊息**聚合**成一則（不逐週期轟炸）。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-11T10:10:00+0800", "succeeded", exit_code=0),
        # 08-12、08-13、08-14 關機 ← 三個週期缺席（08-15 是 F0，無紀錄故不判）
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800")

    assert report["jobs"][0]["streak"] == 3
    assert report["message"].count("；") == 0        # 一則，不是三則
    assert "連續第 3 天" in report["message"]


def test_current_cycle_still_running_is_never_accused(tmp_path: Path) -> None:
    """`running` 不指控——那可能只是還在跑。實測 27 次排程有 8 次在 11:00 仍在執行，
    而 2026-08-04 那次真的跑了 287 分鐘且正常結束。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-14T10:10:00+0800", "succeeded", exit_code=0),
        _record("2026-08-15T10:10:00+0800", "running"),
    ])
    report = _evaluate(repo, registry, "2026-08-15T11:00:00+0800")

    assert report["exit_code"] == 0
    assert [c["role"] for c in report["jobs"][0]["cycles"]] == ["F1"]


# --------------------------------------------------------- 偵測器 B（生產側）

def _api_fixture(tmp_path: Path, metrics: dict) -> str:
    path = tmp_path / "info.json"
    path.write_text(json.dumps({"status": "running", "version": "x", "metrics": metrics}),
                    encoding="utf-8")
    return path.as_uri()


def test_mutation_production_stall_is_reported(tmp_path: Path) -> None:
    job = _job("com.cpbl.daily", DAILY, history_from="2026-08-15")
    repo, registry = _build_repo(tmp_path, [job])
    api = _api_fixture(tmp_path, {"prod_sync_stalled": True, "results_pending_games": 2,
                                  "prod_sync_age_hours": 1371.4,
                                  "prod_sync_last_at": "2026-10-30T10:16:58+08:00"})
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", api_url=api)

    assert "B_STALLED" in _verdicts(report)
    assert report["exit_code"] == sw.EXIT_B_STALLED == 8
    assert "正式站缺賽果" in report["message"] and "2 場" in report["message"]
    assert "1371.4" not in report["message"], "停用的標記不得再出現在訊息裡（#477）"


def test_production_stall_without_a_count_is_still_reported(tmp_path: Path) -> None:
    """正式站還是舊版時沒有場數：照報，但說明可能只是舊標記。"""
    job = _job("com.cpbl.daily", DAILY, history_from="2026-08-15")
    repo, registry = _build_repo(tmp_path, [job])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800",
                       api_url=_api_fixture(tmp_path, {"prod_sync_stalled": True}))
    assert report["exit_code"] == sw.EXIT_B_STALLED
    assert "None" not in report["message"] and "舊標記" in report["message"]


def test_production_healthy_is_silent(tmp_path: Path) -> None:
    job = _job("com.cpbl.daily", DAILY, history_from="2026-08-15")
    repo, registry = _build_repo(tmp_path, [job])
    api = _api_fixture(tmp_path, {"prod_sync_stalled": False, "prod_sync_age_hours": 11.0,
                                  "prod_sync_last_at": "2026-08-15T10:40:00+08:00",
                                  "prod_sync_stall_after_h": 36})
    assert _evaluate(repo, registry, "2026-08-15T21:10:00+0800", api_url=api)["exit_code"] == 0


def test_mutation_production_unreachable_and_fields_absent_are_different(tmp_path: Path) -> None:
    """「取不到訊號」與「B 說一切正常」必須是兩件事。把不確定讀成健康正是本卡的病。"""
    job = _job("com.cpbl.daily", DAILY, history_from="2026-08-15")
    repo, registry = _build_repo(tmp_path, [job])

    gone = _evaluate(repo, registry, "2026-08-15T21:10:00+0800",
                     api_url=(tmp_path / "nope.json").as_uri())
    assert "B_UNREACHABLE" in _verdicts(gone)

    stale_api = _api_fixture(tmp_path, {"games_indexed": 1})     # 舊版 /api/info
    absent = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", api_url=stale_api)
    assert "B_UNAVAILABLE" in _verdicts(absent)


def test_local_failure_outranks_production_signal_loss(tmp_path: Path) -> None:
    """退出碼取**嚴重度**最高者，不是數值最大者：B 取不到訊號（7）不該蓋掉本機失敗（3）。"""
    job = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-08-14T10:10:00+0800", "failed", exit_code=1, failed_phase="scrape"),
    ])
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800",
                       api_url=(tmp_path / "nope.json").as_uri())

    assert {"FAILED", "B_UNREACHABLE"} <= _verdicts(report)
    assert report["exit_code"] == sw.EXIT_FAILED


# -------------------------------------------- RunAtLoad 的自證不變量（開機對帳）

def test_mutation_boot_without_a_watchdog_run_proves_runatload_failed(tmp_path: Path) -> None:
    """bootout/bootstrap 只證明「load 時會啟動」；一次真正的冷開機本卡沒有觀測到。

    這個不變量把那個推導換成**會自己舉手的可證偽預測**：開機後寬限期內沒有偵測器的
    執行紀錄，就是 RunAtLoad 沒兌現的反證。下一次自然關機就是實驗。
    """
    job = _job("com.cpbl.schedule-watchdog", {"kind": "daily", "hour": 21, "minute": 10})
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.schedule-watchdog", [
        _record("2026-08-15T21:10:00+0800", "succeeded", exit_code=0),
    ])
    boot = datetime(2026, 8, 15, 8, 0, tzinfo=TAIPEI)          # 早上開機，沒有對應紀錄

    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", boots=[boot])
    assert "RUNATLOAD_NOT_HONORED" in _verdicts(report)

    _write_history(repo, "com.cpbl.schedule-watchdog", [
        _record("2026-08-15T08:02:00+0800", "succeeded", exit_code=0),
    ])
    healed = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", boots=[boot])
    assert "RUNATLOAD_NOT_HONORED" not in _verdicts(healed)


_BOOT_1123 = datetime(2026, 11, 23, 14, 35, tzinfo=TAIPEI)
_LOGIN_1123 = datetime(2026, 11, 23, 16, 43, tzinfo=TAIPEI)


@pytest.mark.parametrize("name,logins,run,now,reported", [
    ("2026-11-23 實況：開機兩小時後才登入，登入後一分鐘就執行",
     [_LOGIN_1123, datetime(2026, 10, 23, 22, 16, tzinfo=TAIPEI)], "2026-11-23T16:44:21+0800",
     "2026-12-26T21:10:00+0800", False),
    ("登入後真的沒執行", [_LOGIN_1123], None, "2026-12-26T21:10:00+0800", True),
    ("登入後太晚才執行", [_LOGIN_1123], "2026-11-23T17:14:00+0800", "2026-12-26T21:10:00+0800", True),
    ("登入還在寬限期內", [_LOGIN_1123], None, "2026-11-23T17:00:00+0800", False),
    ("只認第一次登入：之後再登入不會把起算點往後推",
     [_LOGIN_1123 + timedelta(hours=4, minutes=20), _LOGIN_1123], "2026-11-23T21:10:06+0800",
     "2026-12-26T21:10:00+0800", True),
    ("查不到登入時間：照舊從開機起算並回報", [], "2026-11-23T16:44:21+0800", "2026-12-26T21:10:00+0800", True),
    ("只有上一次開機期間的登入：等同查不到",
     [datetime(2026, 10, 23, 22, 16, tzinfo=TAIPEI)], "2026-11-23T16:44:21+0800", "2026-12-26T21:10:00+0800", True),
])
def test_runatload_is_judged_from_the_first_login_after_boot(
        tmp_path: Path, name, logins, run, now, reported) -> None:
    """watchdog 是登入後才載入的 LaunchAgent，沒人登入之前不可能執行（#477 裁定 4）。"""
    job = _job("com.cpbl.schedule-watchdog", {"kind": "daily", "hour": 21, "minute": 10})
    repo, registry = _build_repo(tmp_path, [job])
    if run:
        _write_history(repo, "com.cpbl.schedule-watchdog", [_record(run, "succeeded", exit_code=0)])
    report = _evaluate(repo, registry, now, boots=[_BOOT_1123], logins=logins)
    assert ("RUNATLOAD_NOT_HONORED" in _verdicts(report)) is reported, name
    if not logins:
        assert "查不到這次開機後的登入時間" in json.dumps(report, ensure_ascii=False)


@pytest.mark.parametrize("login", [_LOGIN_1123, _BOOT_1123])   # 後者＝開機同一分鐘就登入（10-23 實況）
def test_login_of_a_later_boot_does_not_excuse_an_earlier_boot(tmp_path: Path, login) -> None:
    """開機沒人登入又重開：後一次的登入與執行不得算成前一次的。"""
    job = _job("com.cpbl.schedule-watchdog", {"kind": "daily", "hour": 21, "minute": 10})
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.schedule-watchdog",
                   [_record((login + timedelta(minutes=1)).isoformat(), "succeeded", exit_code=0)])
    earlier = _BOOT_1123 - timedelta(hours=5)
    report = _evaluate(repo, registry, "2026-12-26T21:10:00+0800",
                       boots=[_BOOT_1123, earlier], logins=[login])
    found = [f["detail"] for f in report["global_findings"] if f["verdict"] == "RUNATLOAD_NOT_HONORED"]
    assert len(found) == 1 and earlier.isoformat() in found[0]


def test_a_run_after_the_next_boot_does_not_excuse_the_earlier_boot(tmp_path: Path) -> None:
    """登入後沒跑、30 分鐘內又重開：重開之後的執行只算後一次的（#477 審核第 1 輪）。"""
    job = _job("com.cpbl.schedule-watchdog", {"kind": "daily", "hour": 21, "minute": 10})
    repo, registry = _build_repo(tmp_path, [job])
    first, second = (datetime(2026, 12, 1, 16, m, tzinfo=TAIPEI) for m in (30, 50))
    _write_history(repo, "com.cpbl.schedule-watchdog", [_record("2026-12-01T16:51:00+0800", "succeeded", exit_code=0)])

    def missed(logins):
        report = _evaluate(repo, registry, "2026-12-26T21:10:00+0800", boots=[second, first], logins=logins)
        return [f["detail"][:16] for f in report["global_findings"] if f["verdict"] == "RUNATLOAD_NOT_HONORED"]
    assert missed([second, first + timedelta(minutes=1)]) == ["2026-12-01T16:30"]
    assert missed([second]) == ["2026-12-01T16:30"]                  # 前一次查不到登入時間也一樣
    # 兩次都有自己的紀錄就都不報
    _write_history(repo, "com.cpbl.schedule-watchdog", [_record("2026-12-01T16:32:00+0800", "succeeded", exit_code=0),
                                                         _record("2026-12-01T16:51:00+0800", "succeeded", exit_code=0)])
    assert missed([second, first + timedelta(minutes=1)]) == []


@pytest.mark.parametrize(("label", "kept"), [
    ("com.cpbl.scrape-daily", ["OPS-REFRESH1 已部署", "src/cpbl/ingest/daily_gate.py", "沒有紀錄照樣是 MISSING，不是刻意略過。"]),
    ("com.cpbl.weekly-box-revisions", ["DATA-BOX-REVISION-SNAPSHOT1 深度層已部署"]),
    ("com.cpbl.weekly-game-pitches", ["需求方 2026-09-23 決定保留安裝。", "已於同一 PR 修掉。"]),
    ("com.cpbl.postseason-evening", [
        f"https://github.com/ruan6047/cpbl-analytics/issues/{ref}" for ref in (
            "365#issuecomment-6361271444", "365#issuecomment-6361794329", "365#issuecomment-6361900121",
            "268#issuecomment-6162203207", "268#issuecomment-6162265836")] + ["⛔ 不再於系列結束後改回 false。"]),
])
def test_stopped_jobs_keep_their_original_install_reason(label, kept) -> None:
    """停用說明加在前面；當初為什麼安裝、誰裁定的，原文與連結都要留著（#477）。"""
    job = next(j for j in json.loads((ROOT / "scripts/schedule-registry.json").read_text(encoding="utf-8"))["jobs"]
               if j["label"] == label)
    stopped, original = job["expected_installed_reason"].split("停用前的原文：")
    assert job["expected_installed"] is False
    assert stopped.startswith("已停用：") and "issues/393#issuecomment-" in stopped
    assert {"#393", "#517", "#477"} <= set(re.findall(r"#\d+", stopped))
    assert [text for text in kept if text not in original] == []


def test_boot_and_login_times_are_read_from_last_output(monkeypatch) -> None:
    """本機 `last` 的真實輸出格式（帳號改名）；不記年份，未來的日期算去年。"""
    out = {
        "reboot": "reboot time                                Mon Nov 23 14:35\n"
                  "reboot time                                Fri Oct 23 22:16\n\nwtmp begins Fri Oct 16 11:32:04 CST 2026\n",
        "console": "someone    console                         Mon Nov 23 16:43   still logged in\n"
                   "someone    console                         Fri Oct 23 22:16 - 14:34 (30+16:17)\n"
                   "someone    ttys001                         Fri Dec 25 12:41   still logged in\n"
                   "\nwtmp begins Fri Oct 16 11:32:04 CST 2026\n",
    }
    monkeypatch.setattr(sw.subprocess, "run", lambda args, **_: subprocess.CompletedProcess(args, 0, out[args[1]]))
    assert [t.strftime("%m-%d %H:%M") for t in sw.last_boot_times()] == ["11-23 14:35", "10-23 22:16"]
    assert [t.strftime("%m-%d %H:%M") for t in sw.last_login_times()] == ["11-23 16:43", "10-23 22:16"]
    assert all(t.date() <= datetime.now(TAIPEI).date() for t in sw.last_login_times())

    def broken(*_a, **_k):
        raise OSError("last 不存在")
    monkeypatch.setattr(sw.subprocess, "run", broken)
    assert sw.last_login_times() == []


def test_boot_inside_grace_window_is_not_yet_an_accusation(tmp_path: Path) -> None:
    job = _job("com.cpbl.schedule-watchdog", {"kind": "daily", "hour": 21, "minute": 10})
    repo, registry = _build_repo(tmp_path, [job])
    boot = datetime(2026, 8, 15, 21, 5, tzinfo=TAIPEI)
    report = _evaluate(repo, registry, "2026-08-15T21:10:00+0800", boots=[boot])

    assert "RUNATLOAD_NOT_HONORED" not in _verdicts(report)


# ------------------------------------------------------- 真實登記表本身的健檢

def test_shipped_registry_is_internally_consistent() -> None:
    """交付的登記表對真實 plist 逐欄對帳。cadence 打錯會讓每個週期都算在錯的時點上。"""
    registry = json.loads(REAL_REGISTRY.read_text(encoding="utf-8"))
    labels = [job["label"] for job in registry["jobs"]]
    on_disk = sorted(p.name[: -len(".plist")] for p in (ROOT / "scripts").glob("com.cpbl.*.plist"))

    ops = sorted(p.name[: -len(".plist")] for p in (ROOT / "ops" / "launchd").glob("com.cpbl.*.plist"))
    assert sorted(labels) == sorted(on_disk + ops), "登記表與 scripts/、ops/launchd/ 下的 plist 必須一一對應"
    for job in registry["jobs"]:
        assert (ROOT / job["plist"]).exists(), job["label"]
        for field in sw.REQUIRED_JOB_FIELDS:
            assert field in job, f"{job.get('label')} 缺 {field}"
        expected = dict(job["cadence"])
        if expected.get("kind") == "weekly":
            expected["weekday"] = sw._launchd_weekday_to_iso(expected["weekday"])
        assert sw.plist_cadence(ROOT / job["plist"]) == expected, job["label"]
        if job["expected_installed"]:
            assert job["effective_from"] and job["history_from"], job["label"]


# ------------------------------------------------- 2026-08-10 回放（卡面驗證 1）

# 取自**真實存檔** logs/refresh-20260810-101000.log 的三行（該檔在 logs/ 內、不入版控，
# 故此處固定為 fixture 以保 CI 可重現；本機的完整回放輸出見交付報告）：
#   [2026-08-10 10:10:00] start: cpbl-refresh-recent
#   [2026-08-10 11:50:37] scrape exit=1
#   [2026-08-10 11:50:37] overall exit=1
# ⚠️ 失敗相是 **scrape** 不是 sync（該檔內 "sync prod" 出現 0 次——爬取先失敗，
# 同步根本沒被嘗試）。Plan 的預先登記預測寫成 `FAILED(sync, exit=1)`，相標錯了；
# 時點預測（當晚報出）成立。見交付報告。
REPLAY_2026_08_10 = [
    _record("2026-08-10T10:10:00+0800", "running", log="logs/refresh-20260810-101000.log"),
    _record("2026-08-10T10:10:00+0800", "failed", finished="2026-08-10T11:50:37+0800",
            exit_code=1, failed_phase="scrape", log="logs/refresh-20260810-101000.log"),
    # 隔日的成功——正是它把 last-launchd-status.json 覆寫成 succeeded，讓那次失敗
    # 在「只讀最近一次」的世界裡徹底消失（實測 logs/refresh-20260811-101138.log
    # start 10:11:38、overall exit=0 @ 10:44:08）。
    _record("2026-08-11T10:11:38+0800", "running", log="logs/refresh-20260811-101138.log"),
    _record("2026-08-11T10:11:38+0800", "succeeded", finished="2026-08-11T10:44:08+0800",
            exit_code=0, log="logs/refresh-20260811-101138.log"),
]

# history_from 設在回放歷史的第一天：那是「歷史寫入器在這個回放世界裡的生效日」。
# 設更早會把 08-10 之前沒有紀錄的日子全報成 MISSING，正是 history_from 存在的理由。
REPLAY_HISTORY_FROM = "2026-08-10"


def _replay_repo(tmp_path: Path) -> tuple[Path, dict]:
    job = _job("com.cpbl.scrape-daily", DAILY,
               effective_from="2026-07-19", history_from=REPLAY_HISTORY_FROM)
    repo, registry = _build_repo(tmp_path, [job])
    _write_history(repo, "com.cpbl.scrape-daily", REPLAY_2026_08_10)
    return repo, registry


def test_replay_alerts_the_same_evening_via_the_terminal_current_cycle(tmp_path: Path) -> None:
    """**預先登記的預測 1**：偵測器 21:10 執行 → 當天晚上（2026-08-10）就報出來。

    這條路徑是 Plan 質疑 2 追加的「F0 已是終態就一併判」。沒有它，08-10 要等到隔日。
    """
    repo, registry = _replay_repo(tmp_path)
    report = _evaluate(repo, registry, "2026-08-10T21:10:00+0800")

    assert report["exit_code"] == sw.EXIT_FAILED
    cycles = {c["role"]: c["verdict"] for c in report["jobs"][0]["cycles"]}
    assert cycles["F0"] == "FAILED"
    assert "連續第 1 天" in report["message"]


def test_replay_still_alerts_next_day_even_if_the_detector_ran_at_1100(tmp_path: Path) -> None:
    """**預先登記的預測 2**：若偵測器剛好在 11:00 跑（該次仍 `running`），當下不指控，
    但隔日由 F1 補上——**兩條路徑都沒有偽陰性**，這是嚴格優於「只判上一個週期」的下界。
    """
    repo, registry = _replay_repo(tmp_path)

    during = _evaluate(repo, registry, "2026-08-10T11:00:00+0800")
    assert during["exit_code"] == 0                      # running 不指控

    after = _evaluate(repo, registry, "2026-08-11T21:10:00+0800")
    assert after["exit_code"] == sw.EXIT_FAILED
    cycles = {c["role"]: c["verdict"] for c in after["jobs"][0]["cycles"]}
    assert cycles["F1"] == "FAILED" and cycles["F0"] == "OK"


def test_replay_shows_what_the_old_last_status_surface_lost(tmp_path: Path) -> None:
    """08-13（PM 碰巧翻到的那天）：只讀「最近一次」的世界裡狀態是 `succeeded`。

    這就是為什麼歷史必須持久化——`logs/refresh-*.log` 只留 30 份、輪替上限早已咬住，
    而 `last-launchd-status.json` 只留最近一次。
    """
    repo, registry = _replay_repo(tmp_path)
    report = _evaluate(repo, registry, "2026-08-13T21:10:00+0800")

    # F1（08-12）沒有紀錄 → MISSING。F0（08-13）同樣沒有紀錄，但**不判**——「還沒跑」
    # 與「不會跑了」在無紀錄時分不開，保守的一方是不指控，隔日由 F1 補上。
    assert report["exit_code"] == sw.EXIT_MISSING
    assert report["jobs"][0]["streak"] == 1
    assert [c["role"] for c in report["jobs"][0]["cycles"]] == ["F1"]




# ============================ 推播管道能力：量的是「送得到嗎」，不是「送到了嗎」
#
# 需求方 2026-08-17 裁定改採全域專注模式狀態。這一組的重點有兩個：
#   1. **不得把「管道通」講成「有人看到」**——本卡在「rc=0 講成送達」上已經栽過一次，
#      新欄位不准重演。故 `goal_observed` **永遠不會是 2**。
#   2. fixture 一律用**真實擷取的日誌行**（tests/fixtures/*.log），不自己編格式。
#
# ⚠️ 誠實聲明：`blocked` 那一半**無法在本機現場製造**——那需要開啟需求方的專注模式，
# 而修改使用者設定是明令禁止的。改用 2026-08-16 09:00–10:00（該模式當時確實啟用）
# 擷取下來的**真實** donotdisturbd 行當 fixture。那比假樁強，但**弱於一次現場切換**，
# 這個限制寫在這裡而不是藏起來。

FIXTURES = ROOT / "tests" / "fixtures"


class _FakeProc:
    def __init__(self, returncode: int, stdout: bytes = b"") -> None:
        self.returncode = returncode
        self.stdout = stdout


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _patch_notify(monkeypatch, *, osascript_rc: int = 0, log_rc: int = 0,
                  log_out: bytes = b""):
    """`osascript` 與 `/usr/bin/log` 都換成假樁。

    ⚠️ 本檔不得真的彈通知、也不得真的查系統日誌：前者干擾使用者，後者讓測試結果隨
    當下的專注模式漂移（今天綠明天紅，而且紅得沒有道理）。
    """
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        if argv[0] == "osascript":
            return _FakeProc(osascript_rc)
        if argv[0] == "/usr/bin/log":
            return _FakeProc(log_rc, log_out)
        raise AssertionError(f"未預期的外部指令：{argv}")

    monkeypatch.setattr(sw.subprocess, "run", fake_run)
    return calls


def test_focus_mode_active_is_reported_as_blocked(monkeypatch) -> None:
    """真實 fixture：專注模式啟用中，本 app 的裁決是 suppressed ⇒ 管道 blocked。"""
    _patch_notify(monkeypatch, log_out=_fixture("dnd_blocked_scripteditor.log"))

    verdict = sw.notify("t", "m")
    channel = verdict["push_channel"]

    assert channel["state"] == sw.PUSH_CHANNEL_BLOCKED
    assert channel["active_mode"] and channel["active_mode"] != "null"
    assert "delay" in channel.get("suppression_type", ""), "應記錄抑制型態"
    assert "設計時點沒有送到" in channel["reason"]
    assert verdict["on_time"]["state"] == sw.ON_TIME_MISSED


def test_no_focus_mode_is_reported_as_open(monkeypatch) -> None:
    """真實 fixture：無專注模式，裁決是 allowed ⇒ 管道 open。"""
    _patch_notify(monkeypatch, log_out=_fixture("dnd_open_scripteditor.log"))

    verdict = sw.notify("t", "m")

    assert verdict["push_channel"]["state"] == sw.PUSH_CHANNEL_OPEN


def test_channel_state_never_becomes_a_goal_claim(monkeypatch) -> None:
    """**本組最重要的一條。**

    管道能力不得被推成目標層級。R6 曾用 `blocked → goal 3`，理由是「抑制是全域的 ⇒
    那一則確定沒出現」——**那個推論已被實測推翻**：`delay delivery` 是延後不是丟棄，
    2026-08-16 10:12:40 使用者關閉專注模式時 14 則 ScriptEditor2 通知被 `Re-add` 補送。
    而「延後多久算失效」本專案沒有任何文件訂過界線，自己訂一條就是把猜測寫成判準。
    故本卡**不再有 goal_observed**。
    """
    _patch_notify(monkeypatch, log_out=_fixture("dnd_open_scripteditor.log"))
    assert "goal_observed" not in sw.notify("t", "m")

    _patch_notify(monkeypatch, log_out=_fixture("dnd_blocked_scripteditor.log"))
    assert "goal_observed" not in sw.notify("t", "m")

    assert not hasattr(sw, "_GOAL_BY_CHANNEL"), "不得留下把管道狀態映射成目標的表"


def test_the_field_says_what_it_measures(monkeypatch) -> None:
    """欄位要自己講清楚量的是什麼——讀者不該需要翻原始碼才知道它不是投遞結果。"""
    _patch_notify(monkeypatch, log_out=_fixture("dnd_open_scripteditor.log"))

    channel = sw.notify("t", "m")["push_channel"]

    assert "管道能力" in channel["measures"]
    assert "不是本則通知的投遞結果" in channel["measures"]


def test_mode_change_mid_window_is_unknown_not_a_pick(monkeypatch) -> None:
    """視窗內同一 app 出現不一致的裁決 ⇒ 模式中途改變 ⇒ 不取其一。"""
    mixed = _fixture("dnd_blocked_scripteditor.log") + _fixture("dnd_open_scripteditor.log")
    _patch_notify(monkeypatch, log_out=mixed)

    verdict = sw.notify("t", "m")

    assert verdict["push_channel"]["state"] == sw.PUSH_CHANNEL_UNKNOWN
    assert "中途改變" in verdict["push_channel"]["reason"]


def test_other_apps_resolutions_are_not_read_as_ours(monkeypatch) -> None:
    """裁決要按 bundleIdentifier 挑。別的 app 被擋不代表我們被擋。"""
    other = _fixture("dnd_blocked_scripteditor.log").replace(
        b"com.apple.ScriptEditor2", b"com.some.other.app")
    _patch_notify(monkeypatch, log_out=other)

    verdict = sw.notify("t", "m")

    assert verdict["push_channel"]["state"] == sw.PUSH_CHANNEL_UNKNOWN
    assert "沒有" in verdict["push_channel"]["reason"]


@pytest.mark.parametrize(("log_rc", "log_out", "why"),
                         [(1, b"", "/usr/bin/log 非零退出"),
                          (0, b"", "查得到但沒有本 app 的裁決")])
def test_unreadable_state_is_unknown_and_claims_nothing(
    monkeypatch, log_rc: int, log_out: bytes, why: str,
) -> None:
    """**fail closed**：量不到就是 unknown，不准退化成 open。"""
    _patch_notify(monkeypatch, log_rc=log_rc, log_out=log_out)

    verdict = sw.notify("t", "m")

    assert verdict["push_channel"]["state"] == sw.PUSH_CHANNEL_UNKNOWN, why


def test_probe_uses_absolute_log_path_not_the_shell_builtin(monkeypatch) -> None:
    """`log` 在 zsh 是內建指令；裸寫 `log show` 會被 shell 吃掉並看起來像沒有紀錄。"""
    calls = _patch_notify(monkeypatch, log_out=_fixture("dnd_open_scripteditor.log"))

    sw.notify("t", "m")

    log_calls = [c for c in calls if "log" in c[0]]
    assert log_calls and log_calls[0][0] == "/usr/bin/log"


def test_alert_artifact_carries_the_channel_state(tmp_path: Path, monkeypatch) -> None:
    """讀到 alert 的人必須立刻知道推播管道當時是不是死的。"""
    _patch_notify(monkeypatch, log_out=_fixture("dnd_blocked_scripteditor.log"))
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    sw.write_notify_artifacts(repo, {"exit_code": sw.EXIT_FAILED,
                                     "verdict": "FAILED", "message": "假的失敗"})

    alert = json.loads((repo / "logs" / "schedule-alert.json").read_text(encoding="utf-8"))
    assert alert["notification"]["push_channel"]["state"] == sw.PUSH_CHANNEL_BLOCKED
    assert alert["reader"]["goal_floor"] == 3
    assert "不宣稱" in alert["reader"]["no_per_notification_claim"]


def test_healthy_run_sends_no_notification_and_removes_the_alert(tmp_path: Path,
                                                                 monkeypatch) -> None:
    """負控制：正常時不得彈通知，且要把上一輪的 alert 收掉（『檔案在』才是訊號）。"""
    def explode(*args, **kwargs):
        raise AssertionError("正常路徑不該呼叫任何外部指令")

    monkeypatch.setattr(sw.subprocess, "run", explode)
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    stale = repo / "logs" / "schedule-alert.json"
    stale.write_text("{}", encoding="utf-8")

    sw.write_notify_artifacts(repo, {"exit_code": sw.EXIT_OK, "verdict": "OK", "message": ""})

    assert not stale.exists(), "條件解除後 alert 必須自動消失"


# ============================================ 讀者投遞：pytest header 是唯一有保證的那個
#
# 卡面驗收條件 2 要求指名「誰會看到」。推播已實測是死的（見上一組），所以讀者落在
# `tests/conftest.py` 的 `pytest_report_header`——CLAUDE.md 明訂 push 前必跑 pytest，
# 故這個表面**不需要任何人記得**就會被執行。下面這組證明它真的會出現、也真的會消失。


def _conftest():
    spec = importlib.util.spec_from_file_location(
        "_cpbl_conftest", ROOT / "tests" / "conftest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_alert_file_means_a_completely_silent_header(monkeypatch) -> None:
    """負控制：沒有告警時 header 必須一個字都不多印。

    這條若不存在，下面那條就可能只是「永遠都在喊」而不是「壞了才喊」。
    """
    conf = _conftest()
    monkeypatch.setattr(conf, "_SCHEDULE_ALERT", ROOT / "logs" / "does-not-exist.json")

    assert conf._schedule_alert_header() == []


def test_alert_file_surfaces_in_the_header_with_the_channel_truth(
    tmp_path: Path, monkeypatch,
) -> None:
    """告警在，header 要印出訊息、檔案位置，以及**當時推播管道的狀態**。"""
    conf = _conftest()
    alert = tmp_path / "schedule-alert.json"
    alert.write_text(json.dumps({
        "observed_at": "2026-08-15T21:10:00+0800",
        "verdict": "FAILED", "message": "每日鏈失敗",
        "notification": {"command_failed": False,
                         "push_channel": {"state": "blocked"}},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(conf, "_SCHEDULE_ALERT", alert)

    lines = conf._schedule_alert_header()

    assert any("每日鏈失敗" in ln for ln in lines)
    assert any(str(alert) in ln for ln in lines)
    assert any("當晚沒有送到" in ln for ln in lines)


def _header_for(conf, tmp_path: Path, monkeypatch, state: str) -> str:
    alert = tmp_path / f"alert-{state}.json"
    alert.write_text(json.dumps({
        "observed_at": "x", "message": "m",
        "notification": {"command_failed": False,
                         "push_channel": {"state": state}},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(conf, "_SCHEDULE_ALERT", alert)
    return "\n".join(conf._schedule_alert_header())


def test_the_three_channel_states_each_say_something_different(
    tmp_path: Path, monkeypatch,
) -> None:
    """三態講三種話，且 `open` **不得**被講成「有人看到」。"""
    conf = _conftest()
    texts = {st: _header_for(conf, tmp_path, monkeypatch, st)
             for st in ("open", "blocked", "unknown")}

    assert len(set(texts.values())) == 3, "有兩個狀態講了一模一樣的話"
    assert "當晚沒有送到" in texts["blocked"]
    assert "既不代表送到" in texts["unknown"] and "也不代表沒送到" in texts["unknown"]
    assert "當晚沒有送到" not in texts["unknown"], "把『量不到』講成『沒送到』"
    assert "這不代表有人看到" in texts["open"], "把『管道通』講成『有人看到』"


def test_corrupt_alert_file_degrades_to_a_line_and_never_breaks_pytest(
    tmp_path: Path, monkeypatch,
) -> None:
    """觀測器不得把被觀測的東西弄掛：壞掉的 alert 只降級成一行提示，不是例外。"""
    conf = _conftest()
    alert = tmp_path / "schedule-alert.json"
    alert.write_text("{ this is not json", encoding="utf-8")
    monkeypatch.setattr(conf, "_SCHEDULE_ALERT", alert)

    lines = conf._schedule_alert_header()

    assert len(lines) == 1 and "讀不開" in lines[0]


def test_reader_contract_separates_the_guaranteed_floor_from_the_channel_measurement() -> None:
    """floor 是不靠使用者設定就成立的那一半；管道狀態是量出來的，且**永遠不宣稱目標 2**。"""
    assert sw.READER_CONTRACT["goal_floor"] == 3
    assert "goal" not in sw.READER_CONTRACT, "不得再有一個會被誤讀成常態宣稱的 goal 欄"
    assert "pytest" in sw.READER_CONTRACT["when"]
    assert "管道能力" in sw.READER_CONTRACT["push_channel_note"]
    assert "delay delivery" in sw.READER_CONTRACT["no_per_notification_claim"]
    assert "goal_observed" not in sw.READER_CONTRACT


# ================================================================== 部署錨點
#
# R1 把登記表的 `history_from` 填成**交付日**，並自承那是最弱的一環：部署是 merge
# 之後才發生的另一件事，中間差幾天，那幾天的週期就會被判成一片 MISSING。原本的補救
# 是註解裡寫「部署者記得改成實際安裝日」——但本卡的整個立論就是「靠人記得不算數」，
# 對自己的部署程序當然也一樣。
#
# 改法：把宣告換成量測。下面這組證明錨點真的擋掉了那場誤報洪水，且不會反過來把真
# 缺席也吃掉。


def _repo_without_anchor(tmp_path: Path):
    return _build_repo(tmp_path, [_job("com.cpbl.scrape-daily", DAILY,
                                       effective_from="2026-08-01",
                                       history_from="2026-08-01")], anchor=None)


def test_anchor_is_created_on_first_run_and_then_never_moves(tmp_path: Path) -> None:
    repo, _ = _repo_without_anchor(tmp_path)
    first = datetime(2026, 8, 15, 21, 10, tzinfo=TAIPEI)

    assert sw.deployment_anchor(repo, first) == first.date()
    # 隔天再跑：錨點必須還是第一天，否則判定面會隨時間往前漂、永遠判不到東西
    later = datetime(2026, 8, 20, 21, 10, tzinfo=TAIPEI)
    assert sw.deployment_anchor(repo, later) == first.date()


def test_deploying_late_does_not_produce_a_flood_of_false_missing(tmp_path: Path) -> None:
    """**R1 的病灶本體**：登記表宣告 08-01 生效，但機制其實 08-15 才裝上。

    沒有錨點時，08-01→08-15 這 14 個週期全都沒有歷史 ⇒ 一片 MISSING ⇒ 部署當天噴一
    整串誤報，然後偵測器被關掉（#115 就是死於這個形狀）。
    """
    repo, registry = _repo_without_anchor(tmp_path)
    now = "2026-08-15T21:10:00+0800"

    # 錨點尚未建立 → 第一次執行當場建立成今天 → 不指控任何過去週期
    report = _evaluate(repo, registry, now)
    assert report["exit_code"] == 0, f"部署當天不得誤報：{report['message']}"
    assert report["deployment_anchor"] == "2026-08-15"

    # 負控制：把錨點挪到宣告日，同一份資料就會噴出 MISSING——證明上面那條不是恆真
    (repo / sw.ANCHOR_PATH).write_text(
        json.dumps({"anchor_date": "2026-08-01"}), encoding="utf-8")
    flooded = _evaluate(repo, registry, now)
    assert flooded["exit_code"] == sw.EXIT_MISSING
    assert flooded["jobs"][0]["streak"] > 1, "沒有錨點時本來就該是一整串誤報"


def test_anchor_still_lets_real_absence_through_afterwards(tmp_path: Path) -> None:
    """錨點只擋部署前，不得把部署**之後**的真缺席也吃掉——否則就是換一種形式的失明。"""
    repo, registry = _build_repo(
        tmp_path, [_job("com.cpbl.scrape-daily", DAILY,
                        effective_from="2026-08-01", history_from="2026-08-01")],
        anchor="2026-08-15")

    report = _evaluate(repo, registry, "2026-08-18T21:10:00+0800")

    assert report["exit_code"] == sw.EXIT_MISSING, "錨點之後的缺席仍然要報"


def test_corrupt_anchor_is_rebuilt_as_now_not_treated_as_absent(tmp_path: Path) -> None:
    """錨點檔壞掉不得讓判定面突然放寬（那會在最不該的時候噴誤報）。"""
    repo, _ = _repo_without_anchor(tmp_path)
    (repo / sw.ANCHOR_PATH).parent.mkdir(parents=True, exist_ok=True)
    (repo / sw.ANCHOR_PATH).write_text("{ not json", encoding="utf-8")
    now = datetime(2026, 8, 15, 21, 10, tzinfo=TAIPEI)

    assert sw.deployment_anchor(repo, now) == now.date()


def test_floor_takes_the_latest_of_all_three_bounds() -> None:
    """下界＝max(effective_from, history_from, anchor)，三者任一為 None ⇒ 不判。"""
    job = {"effective_from": "2026-08-01", "history_from": "2026-08-05"}
    from datetime import date as _date

    assert sw._floor(job, _date(2026, 8, 10)) == _date(2026, 8, 10)   # anchor 最晚
    assert sw._floor(job, _date(2026, 8, 2)) == _date(2026, 8, 5)     # history 最晚
    assert sw._floor(job, None) is None                               # 錨點拿不到 ⇒ 不判
    assert sw._floor({"effective_from": None, "history_from": "2026-08-05"},
                     _date(2026, 8, 10)) is None


def test_boots_before_the_deployment_anchor_are_not_runatload_failures(tmp_path: Path) -> None:
    """RunAtLoad 檢查必須與 `_floor()` 用同一組界線，**含部署錨點**。

    偵測器裝上之前的每一次開機當然都沒有它的紀錄——拿宣告日當下界，那些開機會全部
    被報成「RunAtLoad 未兌現」。這與 history_from 那個病灶是同一個，只是換一個出口；
    修一個不修另一個等於沒修，所以這裡單獨釘一條。
    """
    job = _job("com.cpbl.schedule-watchdog", {"kind": "daily", "hour": 21, "minute": 10},
               effective_from="2026-08-01", history_from="2026-08-01")
    repo, registry = _build_repo(tmp_path, [job], anchor="2026-08-15")
    _write_history(repo, "com.cpbl.schedule-watchdog", [
        _record("2026-08-16T21:10:00+0800", "succeeded", exit_code=0),
    ])
    before = datetime(2026, 8, 10, 8, 0, tzinfo=TAIPEI)   # 部署前開機，當然沒有紀錄
    after = datetime(2026, 8, 16, 8, 0, tzinfo=TAIPEI)    # 部署後開機，也沒有紀錄

    only_before = _evaluate(repo, registry, "2026-08-16T21:10:00+0800", boots=[before])
    assert "RUNATLOAD_NOT_HONORED" not in _verdicts(only_before), (
        "部署前的開機被報成 RunAtLoad 未兌現＝誤報洪水的另一個出口")

    # 負控制：錨點**之後**的同一種開機仍然要被抓——否則上一句只是把檢查關掉了
    with_after = _evaluate(repo, registry, "2026-08-16T21:10:00+0800", boots=[after])
    assert "RUNATLOAD_NOT_HONORED" in _verdicts(with_after)





# ============================ 通知指令自己失敗（R6 誤刪的守衛）
#
# 「rc=0 講成送達」是本卡最原始的痛點；它的**反面**是 rc≠0 卻沒有人看到。R6 移除關聯
# 機制時把 osascript 非零退出的守衛一起刪了，於是指令失敗只剩 JSON 裡一個數字，
# 讀者摘要完全不提。這一組把兩面都釘住。


def test_osascript_nonzero_exit_is_flagged_not_buried(monkeypatch) -> None:
    _patch_notify(monkeypatch, osascript_rc=3,
                  log_out=_fixture("dnd_open_scripteditor.log"))

    verdict = sw.notify("t", "m")

    assert verdict["osascript_rc"] == 3
    assert verdict["command_failed"] is True
    assert "非零退出" in verdict["command_error"]
    assert verdict["push_channel"]["state"] == sw.PUSH_CHANNEL_UNKNOWN, (
        "指令沒送出時不得回報管道 open——那會讓讀者以為通知發出去了")


def test_successful_command_is_not_flagged_as_failed(monkeypatch) -> None:
    """負控制：正常送出時不得誤報失敗，否則上一條會是恆真的。"""
    _patch_notify(monkeypatch, osascript_rc=0,
                  log_out=_fixture("dnd_open_scripteditor.log"))

    verdict = sw.notify("t", "m")

    assert verdict["command_failed"] is False
    assert verdict["push_channel"]["state"] == sw.PUSH_CHANNEL_OPEN


def test_command_failure_appears_in_the_reader_summary(tmp_path: Path,
                                                       monkeypatch) -> None:
    """**阻擋二的重點**：指令失敗必須出現在讀者摘要，不能只躺在 JSON 裡。"""
    conf = _conftest()
    alert = tmp_path / "schedule-alert.json"
    alert.write_text(json.dumps({
        "observed_at": "x", "message": "每日鏈失敗",
        "notification": {"command_failed": True,
                         "command_error": "osascript 非零退出（3）：通知沒有送出",
                         "push_channel": {"state": "unknown"}},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(conf, "_SCHEDULE_ALERT", alert)

    text = "\n".join(conf._schedule_alert_header())

    assert "通知指令**失敗**" in text
    assert "非零退出（3）" in text
    assert "完全沒有送出" in text
    # 且不得同時把管道狀態的話也講出來——那會讓讀者以為送出了只是被擋
    assert "被專注模式擋住" not in text


# ================================ 時效軸與抑制型態（R7 兩個錯的修正）


def test_on_time_axis_cites_the_card_not_a_paraphrase(monkeypatch) -> None:
    """時效依據必須逐字引用卡面，不得引用 PM 或查核者的轉述。

    ⚠️ R7 判定「沒有時效依據」是錯的——我只搜了 docs/（ROADMAP、AI_RUNBOOK、卡片 .md），
    而依據寫在**卡面本身**（GitHub Issue body），那份 .md 只是 26 行的 stub。
    """
    assert "#132 卡面" in sw.TIMELINESS_BASIS
    assert "21:10" in sw.TIMELINESS_BASIS and "當晚就報" in sw.TIMELINESS_BASIS

    _patch_notify(monkeypatch, log_out=_fixture("dnd_blocked_scripteditor.log"))
    assert sw.notify("t", "m")["on_time"]["basis"] == sw.TIMELINESS_BASIS


def test_blocked_means_missed_the_design_moment_not_never_appears(monkeypatch) -> None:
    """軸是「設計時點有沒有送到」，**不是**「最終有沒有出現」。

    後者要看未來、量不到；前者當下就答得出來。兩者混為一談正是 R6/R7 各自的錯。
    """
    _patch_notify(monkeypatch, log_out=_fixture("dnd_blocked_scripteditor.log"))

    on_time = sw.notify("t", "m")["on_time"]

    assert on_time["state"] == sw.ON_TIME_MISSED
    assert "當晚沒有送到" in on_time["why"]
    assert "另一回事" in on_time["why"], "必須明說『之後會不會補送』是另一個問題"


def test_open_channel_is_not_blocked_but_never_claims_someone_saw_it(monkeypatch) -> None:
    """負控制：管道通只給 `not_blocked`，不得升格成「有人看到」。"""
    _patch_notify(monkeypatch, log_out=_fixture("dnd_open_scripteditor.log"))

    on_time = sw.notify("t", "m")["on_time"]

    assert on_time["state"] == sw.ON_TIME_NOT_BLOCKED
    assert "不等於" in on_time["why"] and "有人看到" in on_time["why"]


def test_command_failure_also_misses_the_design_moment(monkeypatch) -> None:
    _patch_notify(monkeypatch, osascript_rc=3,
                  log_out=_fixture("dnd_open_scripteditor.log"))

    assert sw.notify("t", "m")["on_time"]["state"] == sw.ON_TIME_MISSED


@pytest.mark.parametrize(("kind", "expect_redelivery", "must_say"),
                         [("delay delivery", True, "補送"),
                          ("silence", False, "不保證補送"),
                          ("some future type", False, "可能永遠不會出現")])
def test_suppression_types_are_worded_separately(kind: str, expect_redelivery: bool,
                                                 must_say: str) -> None:
    """**R7 的錯**：只看 fixture 就把所有抑制講成 `delay delivery` 會補送。

    實測值域窮舉（2026-08-17）：none 7830、delay delivery 996、silence 4、空 94。
    `silence` 只有 4 筆且全為 presentation mode，**不足以判斷會不會補送**，故不宣稱。
    未知型態一律 fail closed 走最嚴重語意——對告警系統而言，讓讀者低估嚴重性不可接受。
    """
    note, known = sw.suppression_semantics(kind)

    assert known is expect_redelivery
    assert must_say in note


def test_unknown_suppression_type_fails_closed_to_the_worst_case() -> None:
    """列舉法證不了完整性，所以預設值必須是最嚴重的那一支。"""
    note, known = sw.suppression_semantics("")
    assert known is False and "可能永遠不會出現" in note
    assert sw.suppression_semantics("silence")[1] is False
    assert sw.suppression_semantics("delay delivery")[1] is True


# ------------------------------------- 固定間隔 job（#268 季後晚間鏈，StartInterval）

EVENING = "com.cpbl.postseason-evening"
INTERVAL = {"kind": "interval", "seconds": 300}

INTERVAL_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>StartInterval</key><integer>{seconds}</integer>
  <key>RunAtLoad</key><false/>
</dict>
</plist>
"""


def _interval_repo(tmp_path: Path, *, expected_installed: bool, seconds: int = 300,
                   register: bool = True) -> tuple[Path, dict]:
    """每日 job（有完整歷史，維持安靜）＋ ops/launchd/ 下的晚間 interval job。"""
    daily = _job("com.cpbl.daily", DAILY)
    repo, registry = _build_repo(tmp_path, [daily])
    _write_history(repo, "com.cpbl.daily", [
        _record("2026-10-13T10:10:00+0800", "succeeded", exit_code=0),
        _record("2026-10-14T10:10:00+0800", "succeeded", exit_code=0),
    ])
    plist = repo / "ops" / "launchd" / f"{EVENING}.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_text(INTERVAL_PLIST.format(label=EVENING, seconds=seconds), encoding="utf-8")
    if register:
        registry["jobs"].append({
            **_job(EVENING, INTERVAL, effective_from=None, history_from="2026-10-14",
                   expected_installed=expected_installed),
            "plist": f"ops/launchd/{EVENING}.plist",
            "status_path": "logs/last-postseason-evening.json",
        })
    return repo, registry


def _installed(*labels: str):
    return lambda label: label in labels


NOW = "2026-10-14T21:10:00+0800"


def test_interval_plist_is_parsed_and_malformed_interval_fails_closed(tmp_path: Path) -> None:
    """舊碼只認 StartCalendarInterval：interval plist 一律 None → 登記即 REGISTRY_INVALID。"""
    good = tmp_path / "good.plist"
    good.write_text(INTERVAL_PLIST.format(label=EVENING, seconds=300), encoding="utf-8")
    assert sw.plist_cadence(good) == INTERVAL
    for bad in ("0", "-5"):
        path = tmp_path / f"bad{bad}.plist"
        path.write_text(INTERVAL_PLIST.format(label=EVENING, seconds=bad), encoding="utf-8")
        assert sw.plist_cadence(path) is None
    assert sw.plist_cadence(ROOT / "ops" / "launchd" / f"{EVENING}.plist") == INTERVAL
    mixed = tmp_path / "mixed.plist"   # 審核二 N1：兩種 trigger 並存不得被當成 daily
    mixed.write_text(INTERVAL_PLIST.format(label=EVENING, seconds=300).replace(
        "<key>RunAtLoad</key>",
        "<key>StartCalendarInterval</key><dict><key>Hour</key><integer>10</integer>"
        "<key>Minute</key><integer>10</integer></dict>\n  <key>RunAtLoad</key>"), encoding="utf-8")
    assert sw.plist_cadence(mixed) is None


def test_dormant_interval_job_is_silent_and_unauthorised_install_is_a_conflict(tmp_path: Path) -> None:
    repo, registry = _interval_repo(tmp_path, expected_installed=False)
    quiet = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily"))
    assert quiet["exit_code"] == 0, quiet["message"]
    assert [j["label"] for j in quiet["jobs"]] == ["com.cpbl.daily"]

    conflict = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily", EVENING),
                         listing=["com.cpbl.daily", EVENING])
    assert "REGISTRY_CONFLICT" in _verdicts(conflict)


def test_enabled_interval_job_without_history_is_not_reported_missing(tmp_path: Path) -> None:
    """負控：每 5 分鐘、無事件不寫歷史 ⇒ 不得被週期判定報成 MISSING（舊碼在 previous_fire 直接 ValueError）。"""
    repo, registry = _interval_repo(tmp_path, expected_installed=True)
    report = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily", EVENING),
                       listing=["com.cpbl.daily", EVENING])
    assert report["exit_code"] == 0, report["message"]
    evening = next(j for j in report["jobs"] if j["label"] == EVENING)
    assert evening["findings"] == [] and evening["cycles"] == []


def test_halted_interval_job_is_reported_and_bootout_is_not_installed(tmp_path: Path) -> None:
    """錯誤即停後沒人處理：bootout 成功 → JOB_NOT_INSTALLED；bootout 失敗仍裝著 → 狀態檔 halted 報 FAILED。"""
    repo, registry = _interval_repo(tmp_path, expected_installed=True)
    status = repo / "logs" / "last-postseason-evening.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text(json.dumps({"halted": {"at": "2026-10-14T13:00:00+00:00", "reason": "sync_exit_67"}}),
                      encoding="utf-8")

    still_installed = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily", EVENING),
                                listing=["com.cpbl.daily", EVENING])
    assert "FAILED" in _verdicts(still_installed)
    assert "季後晚間鏈失敗" in still_installed["message"]

    booted_out = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily"),
                           listing=["com.cpbl.daily"])
    assert {"JOB_NOT_INSTALLED", "FAILED"} <= _verdicts(booted_out)

    status.write_text(json.dumps({"halted": None, "pending_sync": False}), encoding="utf-8")
    cleared = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily", EVENING),
                        listing=["com.cpbl.daily", EVENING])
    assert cleared["exit_code"] == 0, cleared["message"]


def test_interval_cadence_drift_and_unregistered_ops_plist_alarm_the_registry(tmp_path: Path) -> None:
    drift_repo, drift = _interval_repo(tmp_path / "drift", expected_installed=False, seconds=600)
    assert "REGISTRY_INVALID" in _verdicts(_evaluate(drift_repo, drift, NOW,
                                                     installed=_installed("com.cpbl.daily")))

    stray_repo, stray = _interval_repo(tmp_path / "stray", expected_installed=False, register=False)
    report = _evaluate(stray_repo, stray, NOW, installed=_installed("com.cpbl.daily"))
    assert "REGISTRY_INCOMPLETE" in _verdicts(report), "舊碼只掃 scripts/，ops/launchd/ 的 plist 不被看見"
    assert report["registry_blocked"] is True


MAKING_RULING = "6160858879"   # 「製作啟用包」的裁定，不是啟用授權本身
STOP_EVIDENCE = "7210934512"   # #393 結案留言：每日與晚間更新改由 VPS／樹莓派執行，Mac 排程停用


def _evening_registration_problems(job: dict) -> list[str]:
    """晚間 job 登記只有三種合法形狀（#268 審核二 F1；#477 加第三種）：

    * **休眠**（授權前）：`expected_installed=false` 且 `effective_from=null`。未授權卻被安裝由偵測器
      執行期報 REGISTRY_CONFLICT（見 test_dormant_interval_job_is_silent_and_unauthorised_install_is_a_conflict）。
    * **已授權啟用**（操作包 §1.3 的 PR）：`expected_installed=true`、`effective_from` 為不早於
      `history_from` 的日期，且 `expected_installed_reason` 引用需求方**啟用授權**留言
      `issuecomment-<id>`（不得只引製作裁定 6160858879）。
    * **已停用**（#477）：`expected_installed=false`、保留 `effective_from`（`scripts/jobs.py` 的 Linux 模式仍讀它），
      且 `expected_installed_reason` 引用停用依據 STOP_EVIDENCE。

    其他（半翻轉、無授權來源的翻轉、非 bool）一律是問題——CI 擋的是「沒有授權來源的翻轉」，
    不是「翻轉本身」，所以核定的啟用 PR 能綠。"""
    problems = []
    if job.get("cadence") != INTERVAL:
        problems.append("cadence 必須是 interval 300")
    if job.get("status_path") != "logs/last-postseason-evening.json":
        problems.append("status_path 必須是晚間鏈的最終狀態檔")
    installed, effective = job.get("expected_installed"), job.get("effective_from")
    refs = set(re.findall(r"issuecomment-(\d+)", job.get("expected_installed_reason") or ""))
    if installed is False:
        if effective is not None and STOP_EVIDENCE not in refs:
            problems.append("不安裝卻帶 effective_from：不是休眠，也沒有引用停用依據")
    elif installed is True:
        if not effective:
            problems.append("啟用須填 effective_from（實際 bootstrap 日）")
        elif datetime.fromisoformat(effective).date() < datetime.fromisoformat(job["history_from"]).date():
            problems.append("effective_from 不得早於 history_from")
        if STOP_EVIDENCE in refs:   # 停用說明後面留著當年的授權連結，那不能拿來重新安裝
            problems.append("還寫著停用依據：重新啟用要換成新的授權")
        if not refs - {MAKING_RULING}:
            problems.append("啟用須引用需求方啟用授權留言 issuecomment-<id>（不是製作裁定）")
    else:
        problems.append("expected_installed 必須是 bool")
    return problems


def _shipped_evening_job() -> dict:
    registry = json.loads(REAL_REGISTRY.read_text(encoding="utf-8"))
    return next(j for j in registry["jobs"] if j["label"] == EVENING)


def test_shipped_evening_registration_is_dormant_or_authorised() -> None:
    """取代舊的無條件 `expected_installed is False`：那條讓操作包 §1.3 的啟用 PR 必然 CI 紅。"""
    assert _evening_registration_problems(_shipped_evening_job()) == []


def _activation_pr(job: dict, **overrides) -> dict:
    """操作包 §1.3 的四項翻轉（值為合成示例）。"""
    return {**job, "expected_installed": True, "effective_from": "2026-10-16",
            "effective_from_evidence": "2026-10-16 20:05 台北 bootstrap（合成示例）",
            "expected_installed_reason": "需求方啟用授權 https://github.com/ruan6047/cpbl-analytics/issues/268"
                                         "#issuecomment-6170000000（合成示例）", **overrides}


def test_activation_pr_from_the_package_passes_ci() -> None:
    dormant = _shipped_evening_job()
    flipped = _activation_pr({**dormant, "expected_installed": False, "effective_from": None})
    assert _evening_registration_problems(flipped) == []


@pytest.mark.parametrize("overrides", [
    {"expected_installed_reason": "照計畫啟用"},                                    # 沒有授權來源
    {"expected_installed_reason": f"依 issuecomment-{MAKING_RULING} 啟用"},          # 只引製作裁定
    {"effective_from": None},                                                      # 半翻轉：沒填生效日
    {"effective_from": "2026-10-01"},                                              # 早於 history_from
    {"expected_installed": "true"},                                                # 非 bool
])
def test_unauthorised_or_half_flips_are_caught(overrides: dict) -> None:
    assert _evening_registration_problems(_activation_pr(_shipped_evening_job(), **overrides))


@pytest.mark.parametrize("reason", [None, "先關掉", f"依 issuecomment-{MAKING_RULING}"])
def test_an_uninstalled_registration_with_a_date_needs_the_stop_evidence(reason) -> None:
    assert _evening_registration_problems({**_shipped_evening_job(), "expected_installed_reason": reason})


def test_the_stop_evidence_does_not_authorise_an_installation() -> None:
    assert _evening_registration_problems({**_shipped_evening_job(), "expected_installed": True})


# —— #365 S6 常設化，#477 改為已停用 ——

def test_shipped_evening_registration_is_stopped() -> None:
    """晚間鏈曾是常設安裝（#365），#393 後停用：不安裝，但保留生效日與其他欄位。"""
    job = _shipped_evening_job()
    assert job["expected_installed"] is False and job["effective_from"] == "2026-10-14"
    assert _evening_registration_problems(job) == []


@pytest.mark.parametrize("overrides", [
    {"expected_installed_reason": f"常設，依 issuecomment-{MAKING_RULING}"},   # 只引製作裁定
    {"effective_from": None},                                                # 生效日留空
    {"effective_from": ""},
])
def test_standing_registration_without_authorisation_or_date_is_caught(overrides: dict) -> None:
    assert _evening_registration_problems(_activation_pr(_shipped_evening_job(), **overrides))


def test_standing_evening_job_with_no_status_file_is_silent(tmp_path: Path) -> None:
    """休賽季：job 常設安裝、plan 一直回 quiet（不寫狀態檔）→ 狀態檔從未寫過，或停在很久以前的最後一晚。
    兩種都必須安靜（不是 MISSING、不是 FAILED）。"""
    repo, registry = _interval_repo(tmp_path, expected_installed=True)
    never = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily", EVENING),
                      listing=["com.cpbl.daily", EVENING])
    assert never["exit_code"] == 0, never["message"]
    status = repo / "logs" / "last-postseason-evening.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text(json.dumps({"finished_at": "2026-10-01T15:00:00+00:00", "halted": None}), encoding="utf-8")
    stale = _evaluate(repo, registry, NOW, installed=_installed("com.cpbl.daily", EVENING),
                      listing=["com.cpbl.daily", EVENING])
    assert stale["exit_code"] == 0, stale["message"]
    evening = next(j for j in stale["jobs"] if j["label"] == EVENING)
    assert evening["findings"] == [] and evening["cycles"] == []


# —— #477：Mac 停用四支排程後，watchdog 對真實登記表的判定 ——

MAC_STOPPED = {"com.cpbl.scrape-daily", "com.cpbl.weekly-box-revisions", "com.cpbl.weekly-game-pitches", EVENING}
MAC_ACTIVE = {"com.cpbl.schedule-watchdog", "com.cpbl.alert-watch"}


def test_shipped_registry_marks_the_stopped_mac_jobs() -> None:
    jobs = {j["label"]: j for j in json.loads(REAL_REGISTRY.read_text(encoding="utf-8"))["jobs"]}
    assert {label for label, job in jobs.items() if not job["expected_installed"]} == MAC_STOPPED
    assert {label for label, job in jobs.items() if job["expected_installed"]} == MAC_ACTIVE
    for label in MAC_STOPPED:
        assert STOP_EVIDENCE in jobs[label]["expected_installed_reason"], label
        assert jobs[label]["effective_from"], f"{label}：Linux 模式要用生效日，不得清空"


@pytest.mark.parametrize(("name", "installed", "production", "verdict", "exit_code"), [
    ("休季正常", MAC_ACTIVE, {"state": "ok"}, "OK", 0),
    ("alert-watch 沒載入", {"com.cpbl.schedule-watchdog"}, {"state": "ok"}, "JOB_NOT_INSTALLED", 2),
    ("停用的排程被載回", MAC_ACTIVE | {"com.cpbl.scrape-daily"}, {"state": "ok"}, "REGISTRY_CONFLICT", 6),
    ("缺賽果", MAC_ACTIVE, {"state": "stalled", "pending_games": 1}, "B_STALLED", 8),
    ("正式站連不上", MAC_ACTIVE, {"state": "unreachable", "error": "x"}, "B_UNREACHABLE", 7),
])
def test_shipped_registry_only_reports_real_problems(tmp_path, monkeypatch, name, installed, production,
                                                     verdict, exit_code) -> None:
    import shutil

    registry = json.loads(REAL_REGISTRY.read_text(encoding="utf-8"))
    for job in registry["jobs"]:
        (tmp_path / job["plist"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / job["plist"], tmp_path / job["plist"])
    now = "2026-12-26T21:10:00+0800"
    anchor = tmp_path / sw.ANCHOR_PATH
    anchor.parent.mkdir(parents=True, exist_ok=True)
    anchor.write_text(json.dumps({"anchor_date": "2026-08-16", "anchor_at": "2026-08-16T00:00:00+08:00"}), encoding="utf-8")
    _write_history(tmp_path, "com.cpbl.schedule-watchdog", [
        _record(f"2026-{day:%m-%d}T21:10:00+0800", "succeeded", exit_code=0)
        for day in (datetime(2026, 8, 16) + timedelta(days=n) for n in range(133))
    ] + [_record("2026-11-23T16:44:21+0800", "succeeded", exit_code=0)])
    monkeypatch.setattr(sw, "probe_production", lambda *_: production)
    report = sw.evaluate(registry, tmp_path, sw.parse_timestamp(now), "x", 1.0, 60,
                         installed_probe=lambda label: label in installed, listing_probe=lambda: sorted(installed),
                         boot_probe=lambda: [_BOOT_1123], login_probe=lambda: [_LOGIN_1123],
                         alert_probe=lambda *_: [])
    assert (report["verdict"], report["exit_code"]) == (verdict, exit_code), (name, report["message"])
