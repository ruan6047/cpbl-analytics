"""#417：`pa_build.build_game` 拆出的階段函式，各自的直接測試（全部無 DB）。

每一支階段函式都是 `build_game` 原本一段連續程式的原樣搬移；這裡只釘住各階段**自己的**
輸入、輸出與發出的語句。階段之間的先後由既有的行為式守衛
（`tests/test_pa_accept_reconciliation.py`、`tests/test_pa_official_revision_gate.py`）
與 #417 的改前改後對照負責，不在這裡重複。

事件沿用 `tests/test_pa_official_revision_gate.py` 的合成情境（同一份 `ev`／`old_events`／
`new_events`／`scenario`），不另造一套欄位形狀。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

from cpbl.ingest import pa_build as pb
from tests import test_pa_official_revision_gate as gate

TAX = pb.load_taxonomy()
YEAR, KIND, GAME = KEY = gate.KEY
LISTED = (2026, "D", 119)  # 在 ACCEPTED_RECONCILIATIONS 內、沒有 pin 規則的場次


class _Cur:
    """依呼叫順序吐出預先排好的結果，並逐句記下語句與參數。"""

    def __init__(self, *results: list[dict[str, Any]], rowcount: int = 0) -> None:
        self.calls: list[tuple[str, Any]] = []
        self._results = list(results)
        self._rows: list[dict[str, Any]] = []
        self.rowcount = rowcount

    def execute(self, sql: str, params: Any = None) -> _Cur:
        self.calls.append((" ".join(sql.split()), params))
        self._rows = self._results.pop(0) if self._results else []
        return self

    def executemany(self, sql: str, rows: Any) -> None:
        self.calls.append((" ".join(sql.split()), list(rows)))

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)


def _pas(events: list[dict]) -> list[pb.PlateAppearance]:
    return pb.plate_appearances(*KEY, events, TAX)


def _fingerprints(events: list[dict]) -> dict[str, str]:
    return {str(pa.pa_id): pa.pa_fingerprint() for pa in _pas(events)}


def _published_rows(events: list[dict]) -> list[dict[str, Any]]:
    """`_published_pa_fingerprints` 那句 SELECT 的回傳形狀。"""
    return [{"pa_id": pa.pa_id, "hitter_acnt": pa.hitter_acnt, "end_hitter_acnt": pa.end_hitter_acnt,
             "start_pitcher_acnt": pa.start_pitcher_acnt, "end_pitcher_acnt": pa.end_pitcher_acnt,
             "result_action": pa.result_action, "start_event_no": pa.start_event_no,
             "end_event_no": pa.end_event_no, "member_fps": [m.fingerprint for m in pa.members]}
            for pa in _pas(events)]


def _violating_events() -> list[dict]:
    """同半局第 4 個打者出局打席（H2、H3、H4 之外再加 H5）。"""
    return [*gate.old_events(), gate.ev(6, "H5", "三振")]


def _end_marker_only() -> tuple[list[dict], list[dict]]:
    """(舊, 新)：只有末事件由結束標記還原，其餘不變。"""
    old = gate.old_events()
    new = gate.old_events()
    new[4] = gate.new_events()[4]
    return old, new


def _outstanding(*build_ids: str, violations: list | None = None) -> list[dict[str, Any]]:
    return [{"build_id": b, "livelog_revision_id": 9, "built_at": None,
             "invariant_violations": violations or []} for b in build_ids]


# ── 1 接受路徑前置 ──────────────────────────────────────────────────────────────────
def test_accept_precheck_returns_the_reviewed_set_from_one_read() -> None:
    cur = _Cur(_outstanding("b1", "b2"))
    assert pb._accept_precheck(cur, *LISTED) == (2, ["b1", "b2"])
    assert len(cur.calls) == 1
    assert "state='reconciliation_required'" in cur.calls[0][0] and cur.calls[0][1] == LISTED


@pytest.mark.parametrize(("key", "rows", "reason"), [
    (LISTED, [], pb.REJECT_NOTHING_OUTSTANDING),
    (LISTED, _outstanding("b1", violations=[{"half": "1", "inning": 1, "out_pa": 4}]),
     pb.REJECT_INVARIANT),
    ((2026, "D", 215), _outstanding("b1"), pb.REJECT_NOT_ALLOWLISTED),
])
def test_accept_precheck_rejects(key: tuple, rows: list, reason: str) -> None:
    with pytest.raises(pb.ReconciliationAcceptRejected) as exc:
        pb._accept_precheck(_Cur(rows), *key)
    assert [r.split(":")[0] for r in exc.value.reasons] == [reason]


# ── 2 三道 pin ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("meta_rows", [[{"build_id": "pub-1"}], []])
def test_require_accept_pins_calls_source_then_pa_then_transaction(
    monkeypatch: pytest.MonkeyPatch, meta_rows: list,
) -> None:
    seen: list[tuple[str, tuple]] = []
    for name in ("require_reconciliation_source_pin", "require_reconciliation_pa_pin",
                 "require_conditional_reconciliation_transaction"):
        monkeypatch.setattr(pb, name, lambda *a, _n=name: seen.append((_n, a)))
    events = gate.new_events()
    pitches = [{"pitcher_acnt": "P1", "pitch_cnt": 1, "hitter_acnt": "H1"}]
    sha, rows, max_key = pb._livelog_manifest(events)
    cur = _Cur(meta_rows)

    pb._require_accept_pins(cur, *KEY, events=events, pitches=pitches, ll_sha=sha, ll_rows=rows,
                            ll_max=max_key, taxonomy=TAX, reviewed_build_ids=["r1"])

    assert [name for name, _ in seen] == [
        "require_reconciliation_source_pin", "require_reconciliation_pa_pin",
        "require_conditional_reconciliation_transaction"]
    baseline = "pub-1" if meta_rows else None
    assert seen[0][1] == (*KEY, (sha, rows, max_key), pb._tracking_manifest(pitches), baseline, ["r1"])
    assert seen[1][1][:4] == (cur, *KEY)
    assert [str(pa.pa_id) for pa in seen[1][1][4]] == [str(pa.pa_id) for pa in _pas(events)]
    assert seen[2][1] == (cur, *KEY, ["r1"])
    assert len(cur.calls) == 1 and "state='published'" in cur.calls[0][0]  # 只讀了 published 身分


def test_require_accept_pins_is_a_single_read_for_an_unpinned_game() -> None:
    events = gate.new_events()
    sha, rows, max_key = pb._livelog_manifest(events)
    cur = _Cur([])
    pb._require_accept_pins(cur, *KEY, events=events, pitches=[], ll_sha=sha, ll_rows=rows,
                            ll_max=max_key, taxonomy=TAX, reviewed_build_ids=["r1"])
    assert [sql.split()[0] for sql, _ in cur.calls] == ["SELECT"]


# ── 3 來源修訂（第一個寫入）──────────────────────────────────────────────────────────
def test_upsert_source_revisions_writes_livelog_then_tracking() -> None:
    pitches = [{"pitcher_acnt": "P1", "pitch_cnt": 1, "hitter_acnt": "H1"}]
    cur = _Cur([{"id": 11}], [{"id": 12}])
    out = pb._upsert_source_revisions(cur, *KEY, ll_sha="a" * 64, ll_rows=5, ll_max="0000000005",
                                      pitches=pitches, game_has_tracking=True)
    assert out == (11, 12)
    tk_sha, tk_rows, tk_max = pb._tracking_manifest(pitches)
    assert [params for _, params in cur.calls] == [
        (*KEY, "livelog", "a" * 64, pb.PARSER_VERSION, 5, "0000000005"),
        (*KEY, "tracking", tk_sha, pb.PARSER_VERSION, tk_rows, tk_max)]
    assert all(sql.startswith("INSERT INTO cpbl.game_recap_source_revisions") for sql, _ in cur.calls)


def test_upsert_source_revisions_skips_tracking_when_the_game_has_none() -> None:
    cur = _Cur([{"id": 11}])
    out = pb._upsert_source_revisions(cur, *KEY, ll_sha="a" * 64, ll_rows=5, ll_max=None,
                                      pitches=[], game_has_tracking=False)
    assert out == (11, None) and len(cur.calls) == 1


# ── 4 等價短路 ───────────────────────────────────────────────────────────────────────
def test_noop_same_source_returns_noop_without_touching_the_db() -> None:
    cur = _Cur()
    existing = {"build_id": "b1", "state": "published", "validation_summary": {}}
    res = pb._noop_same_source(cur, *KEY, existing=existing, livelog_rev=5)
    assert (res.action, res.build_id, res.build_state, res.summary) == ("noop", "b1", "published", {})
    assert cur.calls == []


def test_noop_same_source_repairs_same_source_demotion() -> None:
    cur = _Cur(rowcount=1)
    existing = {"build_id": "b1", "state": pb.STATE_RECONCILIATION,
                "validation_summary": {"invariant_violations": [{"inning": 1, "half": "1", "out_pa": 4}]}}
    res = pb._noop_same_source(cur, *KEY, existing=existing, livelog_rev=5)
    assert (res.action, res.build_state, res.summary) == (
        "noop", pb.STATE_RECONCILIATION, {"repaired_demotion": True})
    assert len(cur.calls) == 1 and cur.calls[0][1] == (*KEY, 5)
    assert cur.calls[0][0].startswith("UPDATE cpbl.game_recap_builds SET state='superseded'")


# ── 5 與既有 published 對帳 ──────────────────────────────────────────────────────────
def _meta(livelog_rev: int, builder: str = pb.BUILDER_VERSION) -> list[dict[str, Any]]:
    return [{"build_id": "pub-1", "builder_version": builder, "taxonomy_version": TAX.version,
             "livelog_revision_id": livelog_rev, "tracking_revision_id": None}]


def test_reconcile_against_published_first_build_publishes() -> None:
    cur = _Cur([], [])
    meta, published, rec = pb._reconcile_against_published(
        cur, *KEY, pas=_pas(gate.new_events()), livelog_rev=5, taxonomy=TAX)
    assert (meta, published, rec.action) == (None, {}, "publish")
    assert len(cur.calls) == 2  # published 身分、published 打席指紋，各讀一次


def test_reconcile_against_published_source_drift_reconciles() -> None:
    cur = _Cur(_meta(4), _published_rows(gate.old_events()))
    meta, published, rec = pb._reconcile_against_published(
        cur, *KEY, pas=_pas(gate.new_events()), livelog_rev=5, taxonomy=TAX)
    assert meta is not None and meta["build_id"] == "pub-1"
    assert published == _fingerprints(gate.old_events())
    assert rec.action == "reconcile" and len(rec.changed_pa_ids) == 2 and not rec.builder_upgrade


def test_reconcile_against_published_builder_upgrade_on_the_same_source_publishes() -> None:
    cur = _Cur(_meta(5, builder="pa-build-0.9.0"), _published_rows(gate.old_events()))
    _meta_row, _published, rec = pb._reconcile_against_published(
        cur, *KEY, pas=_pas(gate.new_events()), livelog_rev=5, taxonomy=TAX)
    assert rec.action == "publish" and rec.builder_upgrade and len(rec.changed_pa_ids) == 2


def test_reconcile_against_published_same_builder_same_source_is_not_an_upgrade() -> None:
    cur = _Cur(_meta(5), _published_rows(gate.old_events()))
    _meta_row, _published, rec = pb._reconcile_against_published(
        cur, *KEY, pas=_pas(gate.new_events()), livelog_rev=5, taxonomy=TAX)
    assert rec.action == "reconcile" and not rec.builder_upgrade


# ── 6 半局出局不變式 ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("published_rev", "demote"), [(5, True), (4, False), (None, False)])
def test_enforce_invariants_forces_reconcile_and_decides_same_source_demotion(
    caplog: pytest.LogCaptureFixture, published_rev: int | None, demote: bool,
) -> None:
    pas = _pas(_violating_events())
    rec = pb.ReconcileResult(action="publish", changed_pa_ids=["c"], added_pa_ids=["a"],
                             removed_pa_ids=["r"])
    meta = None if published_rev is None else {"livelog_revision_id": published_rev}
    with caplog.at_level(logging.ERROR, logger="cpbl.pa_build"):
        violations, out, demoted = pb._enforce_invariants(
            *KEY, pas=pas, rec=rec, published_meta=meta, livelog_rev=5)
    assert violations == [{"inning": 1, "half": "1", "out_pa": 4}]
    assert (out.action, out.changed_pa_ids, out.added_pa_ids, out.removed_pa_ids) == (
        "reconcile", ["c"], ["a"], ["r"])
    assert demoted is demote
    # 違反半局的打席整個半局都標（不只超出的那一個）；另一個半局的 H9 不受影響。
    assert [pa.hitter_acnt for pa in pas
            if pa.reconciliation_reason == pb.INVARIANT_OUT_OVERFLOW] == ["H1", "H2", "H3", "H4", "H5"]
    assert [pa.state for pa in pas if pa.hitter_acnt == "H9"] == [pb.STATE_READY]
    assert [r.levelname for r in caplog.records] == ["ERROR"]
    assert f"demote_same_source_published={demote}" in caplog.records[0].getMessage()


def test_enforce_invariants_leaves_a_clean_game_alone(caplog: pytest.LogCaptureFixture) -> None:
    pas = _pas(gate.new_events())
    rec = pb.ReconcileResult(action="publish")
    with caplog.at_level(logging.DEBUG, logger="cpbl.pa_build"):
        violations, out, demoted = pb._enforce_invariants(
            *KEY, pas=pas, rec=rec, published_meta={"livelog_revision_id": 5}, livelog_rev=5)
    assert (violations, demoted) == ([], False) and out is rec
    assert caplog.records == []


# ── 7 型態受控接受 ───────────────────────────────────────────────────────────────────
def test_accept_shape_restoration_publishes_the_end_marker_shape(
    caplog: pytest.LogCaptureFixture,
) -> None:
    old, new = _end_marker_only()
    pas, published = _pas(new), _fingerprints(old)
    rec = pb.reconcile(pas, published)
    assert rec.action == "reconcile" and len(rec.changed_pa_ids) == 1  # 前提：原路徑會擋
    with caplog.at_level(logging.WARNING, logger="cpbl.pa_build"):
        restored, out = pb._accept_shape_restoration(
            *KEY, pas=pas, published=published, events=new, rec=rec, violations=[],
            accept_reconciliation=False)
    assert restored is not None and restored["shape"] == pb.ACCEPT_SHAPE_END_MARKER
    assert out.action == "publish" and out.changed_pa_ids == rec.changed_pa_ids
    assert ["accepted end-marker restoration" in r.getMessage() for r in caplog.records] == [True]


@pytest.mark.parametrize(("accept", "violations"), [
    (True, []),                                            # 人工清單路徑不混用
    (False, [{"inning": 1, "half": "1", "out_pa": 4}]),    # 不變式違反永遠勝出
])
def test_accept_shape_restoration_does_not_apply(accept: bool, violations: list) -> None:
    old, new = _end_marker_only()
    pas, published = _pas(new), _fingerprints(old)
    rec = pb.reconcile(pas, published)
    restored, out = pb._accept_shape_restoration(
        *KEY, pas=pas, published=published, events=new, rec=rec, violations=violations,
        accept_reconciliation=accept)
    assert restored is None and out is rec


def test_accept_shape_restoration_rejects_another_shape() -> None:
    pas, published = _pas(gate.new_events()), _fingerprints(gate.old_events())
    rec = pb.reconcile(pas, published)
    restored, out = pb._accept_shape_restoration(
        *KEY, pas=pas, published=published, events=gate.new_events(), rec=rec, violations=[],
        accept_reconciliation=False)
    assert restored is None and out is rec


# ── 8 人工清單第二道閘門 ─────────────────────────────────────────────────────────────
def _reconcile_rec() -> pb.ReconcileResult:
    return pb.ReconcileResult(action="reconcile", changed_pa_ids=["c"], added_pa_ids=["a"])


def test_accept_listed_reconciliation_turns_reconcile_into_publish() -> None:
    accepted, out = pb._accept_listed_reconciliation(
        *LISTED, rec=_reconcile_rec(), violations=[], outstanding_count=1,
        accept_reconciliation=True)
    assert accepted is True
    assert (out.action, out.changed_pa_ids, out.added_pa_ids) == ("publish", ["c"], ["a"])


@pytest.mark.parametrize(("accept", "action"), [(False, "reconcile"), (True, "publish")])
def test_accept_listed_reconciliation_is_inert_off_the_accept_path(accept: bool, action: str) -> None:
    rec = pb.ReconcileResult(action=action)
    accepted, out = pb._accept_listed_reconciliation(
        2026, "D", 215, rec=rec, violations=[{"x": 1}], outstanding_count=0,
        accept_reconciliation=accept)
    assert accepted is False and out is rec  # 清單外、有違反、無待收尾都沒被評估


@pytest.mark.parametrize(("key", "violations", "outstanding", "reason"), [
    (LISTED, [{"inning": 1, "half": "1", "out_pa": 4}], 1, pb.REJECT_INVARIANT),
    (LISTED, [], 0, pb.REJECT_NOTHING_OUTSTANDING),
    ((2026, "D", 215), [], 1, pb.REJECT_NOT_ALLOWLISTED),
])
def test_accept_listed_reconciliation_rechecks_all_three_inputs(
    key: tuple, violations: list, outstanding: int, reason: str,
) -> None:
    with pytest.raises(pb.ReconciliationAcceptRejected) as exc:
        pb._accept_listed_reconciliation(
            *key, rec=_reconcile_rec(), violations=violations, outstanding_count=outstanding,
            accept_reconciliation=True)
    assert [r.split(":")[0] for r in exc.value.reasons] == [reason]


# ── 9 官方改值閘門 ───────────────────────────────────────────────────────────────────
def _official_call(monkeypatch: pytest.MonkeyPatch, s: dict, **overrides: Any) -> tuple:
    """回 (階段函式的回傳, 讀事實時收到的參數, 查待收尾的次數)。"""
    facts_calls: list[dict] = []
    outstanding_calls: list[tuple] = []

    def facts(_cur: Any, *key: Any, **kwargs: Any) -> pb.OfficialRevisionFacts:
        facts_calls.append({"key": key, **kwargs})
        return s["facts"]

    def outstanding(_cur: Any, *key: Any) -> list[dict[str, Any]]:
        outstanding_calls.append(key)
        return _outstanding("r1", "r2")

    monkeypatch.setattr(pb, "_official_revision_facts", facts)
    monkeypatch.setattr(pb, "outstanding_reconciliations", outstanding)
    kwargs: dict[str, Any] = {
        "pas": s["pas"], "events": s["events"], "rec": s["rec"], "taxonomy": TAX, "violations": [],
        "published_meta": {"build_id": "pub-1"}, "published": _fingerprints(gate.old_events()),
        "ll_sha": s["facts"].current_manifest_sha256, "restored": None, "accept_reconciliation": False,
        **overrides}
    return pb._evaluate_official_revision(object(), *KEY, **kwargs), facts_calls, outstanding_calls


def test_evaluate_official_revision_accepts_and_lists_what_it_will_close(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    s = gate.scenario()
    with caplog.at_level(logging.WARNING, logger="cpbl.pa_build"):
        (official, resolve, rec), facts_calls, outstanding_calls = _official_call(monkeypatch, s)
    assert official["accepted"] is True and official["resolved_builds"] == ["r1", "r2"]
    assert resolve == ["r1", "r2"] and outstanding_calls == [KEY]
    assert (rec.action, rec.changed_pa_ids) == ("publish", s["rec"].changed_pa_ids)
    assert facts_calls == [{"key": KEY, "published_build_id": "pub-1",
                            "current_manifest": s["facts"].current_manifest_sha256}]
    assert ["accepted official revision" in r.getMessage() for r in caplog.records] == [True]


def test_evaluate_official_revision_rejects_without_reading_outstanding(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    bad = {**gate.BOX_BAT, "H2": {**gate.BOX_BAT["H2"], "hits": 0}}
    s = gate.scenario(box_batting=bad)
    with caplog.at_level(logging.WARNING, logger="cpbl.pa_build"):
        (official, resolve, rec), _facts, outstanding_calls = _official_call(monkeypatch, s)
    assert official["accepted"] is False and official["failed"] == ["4_box"]
    assert resolve == [] and outstanding_calls == [] and rec is s["rec"]
    assert ["official revision gate rejected" in r.getMessage() for r in caplog.records] == [True]


@pytest.mark.parametrize("overrides", [
    {"accept_reconciliation": True},               # 人工清單路徑不評估
    {"restored": {"shape": "end_marker_restored"}},  # 型態受控接受已接住
    {"published_meta": None},                      # 沒有既有 published
    {"published": {}},
    {"rec": pb.ReconcileResult(action="publish")},  # reconcile() 已判發布
])
def test_evaluate_official_revision_is_skipped(
    monkeypatch: pytest.MonkeyPatch, overrides: dict,
) -> None:
    s = gate.scenario()
    (official, resolve, rec), facts_calls, outstanding_calls = _official_call(
        monkeypatch, s, **overrides)
    assert (official, resolve) == (None, []) and rec is overrides.get("rec", s["rec"])
    assert facts_calls == [] and outstanding_calls == []


# ── 10 validation_summary ───────────────────────────────────────────────────────────
def _summary(**overrides: Any) -> dict[str, Any]:
    pas = _pas(gate.new_events())
    kwargs: dict[str, Any] = {
        "pas": pas, "plan": pb.plan_pitch_mappings(pas, []), "taxonomy": TAX,
        "rec": pb.ReconcileResult(action="publish", changed_pa_ids=["c"], added_pa_ids=["a"],
                                  removed_pa_ids=["r"], builder_upgrade=True),
        "accepted": False, "reviewed_build_ids": ["r1"], "restored": None, "official": None,
        "violations": [], "demote_published": False, **overrides}
    return pb._build_summary(**kwargs)


def test_build_summary_records_the_decision() -> None:
    out = _summary()
    assert out["reconcile"] == {
        "action": "publish", "changed": ["c"], "added": ["a"], "removed": ["r"],
        "builder_upgrade": True, "accepted_reconciliation": False, "resolved_builds": [],
        "accepted_shape": None, "official_revision": None}
    assert (out["invariant_violations"], out["published_demoted_same_source"]) == ([], False)
    assert (out["builder_version"], out["taxonomy_version"]) == (pb.BUILDER_VERSION, TAX.version)
    assert out["island_total"] == 5
    json.dumps(out, ensure_ascii=False)  # 寫得進 validation_summary


def test_build_summary_lists_resolved_builds_only_when_accepted() -> None:
    out = _summary(accepted=True, violations=[{"x": 1}], demote_published=True)
    assert out["reconcile"]["accepted_reconciliation"] is True
    assert out["reconcile"]["resolved_builds"] == ["r1"]
    assert (out["invariant_violations"], out["published_demoted_same_source"]) == ([{"x": 1}], True)


def test_build_summary_accepted_shape_comes_from_restoration_or_official_gate() -> None:
    shape = {"shape": pb.ACCEPT_SHAPE_END_MARKER}
    accepted = {"accepted": True, "official_revision_id": 777}
    rejected = {"accepted": False, "official_revision_id": 777, "failed": ["4_box"]}
    assert _summary(restored=shape)["reconcile"]["accepted_shape"] == shape
    out = _summary(official=accepted)["reconcile"]
    assert out["accepted_shape"] == {"shape": pb.ACCEPT_SHAPE_OFFICIAL_REVISION,
                                     "official_revision_id": 777}
    assert out["official_revision"] == accepted
    out = _summary(official=rejected)["reconcile"]
    assert out["accepted_shape"] is None and out["official_revision"] == rejected


# ── 11 INSERT build 列 ──────────────────────────────────────────────────────────────
def test_insert_build_writes_one_building_row() -> None:
    cur = _Cur()
    summary = {"reconcile": {"action": "publish"}, "註": "中文不轉義"}
    pb._insert_build(cur, "b-new", *KEY, livelog_rev=5, tracking_rev=None, taxonomy=TAX,
                     summary=summary)
    assert len(cur.calls) == 1
    sql, params = cur.calls[0]
    assert sql.startswith("INSERT INTO cpbl.game_recap_builds") and "'building'" in sql
    assert params == ("b-new", *KEY, 5, None, pb.BUILDER_VERSION, TAX.version,
                      json.dumps(summary, ensure_ascii=False))


# ── 12 狀態收尾 ─────────────────────────────────────────────────────────────────────
DEMOTE_PUBLISHED = ("UPDATE cpbl.game_recap_builds SET state='superseded' WHERE year=%s AND "
                    "kind_code=%s AND game_sno=%s AND state='published'")
PUBLISH_NEW = "UPDATE cpbl.game_recap_builds SET state='published' WHERE build_id=%s"
CLOSE_LISTED = ("UPDATE cpbl.game_recap_builds SET state='superseded' WHERE build_id = "
                "ANY(%s::uuid[]) AND state='reconciliation_required'")
MARK_RECONCILIATION = ("UPDATE cpbl.game_recap_builds SET state='reconciliation_required' "
                       "WHERE build_id=%s")


def _finalize(cur: _Cur, **overrides: Any) -> str:
    kwargs: dict[str, Any] = {
        "rec": pb.ReconcileResult(action="publish"), "accepted": False, "reviewed_build_ids": [],
        "official_resolve": [], "demote_published": False, "livelog_rev": 5, **overrides}
    return pb._finalize_build_state(cur, "b-new", *KEY, **kwargs)


def test_finalize_publish_demotes_the_old_published_before_publishing_the_new_one() -> None:
    cur = _Cur()
    assert _finalize(cur) == "published"
    assert cur.calls == [(DEMOTE_PUBLISHED, KEY), (PUBLISH_NEW, ("b-new",))]


def test_finalize_publish_closes_only_the_listed_builds_after_publishing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cur = _Cur(rowcount=1)
    with caplog.at_level(logging.WARNING, logger="cpbl.pa_build"):
        state = _finalize(cur, accepted=True, reviewed_build_ids=["r1"], official_resolve=["o1"])
    assert state == "published"
    assert cur.calls == [(DEMOTE_PUBLISHED, KEY), (PUBLISH_NEW, ("b-new",)),
                         (CLOSE_LISTED, (["o1"],)), (CLOSE_LISTED, (["r1"],))]
    assert [r.getMessage() for r in caplog.records] == [
        "accepted reconciliation for 2026/A/1: build=b-new livelog_rev=5 "
        "(changed=0 added=0 removed=0，resolved 1/1 reviewed build)"]


@pytest.mark.parametrize(("demote", "expected"), [
    (False, [(MARK_RECONCILIATION, ("b-new",))]),
    (True, [(MARK_RECONCILIATION, ("b-new",)), (DEMOTE_PUBLISHED, KEY)]),
])
def test_finalize_reconcile_marks_the_new_build_then_demotes_same_source_published(
    demote: bool, expected: list,
) -> None:
    cur = _Cur()
    state = _finalize(cur, rec=pb.ReconcileResult(action="reconcile"), demote_published=demote,
                      accepted=True, reviewed_build_ids=["r1"], official_resolve=["o1"])
    assert state == "reconciliation_required"
    assert cur.calls == expected  # 待對帳時不收尾任何 build


# ── 13 打席、事件、逐球對應 ──────────────────────────────────────────────────────────
class _PaCur(_Cur):
    """每個打席 INSERT 回一個遞增的 pa_row_id（從 101 起）。"""

    def __init__(self) -> None:
        super().__init__()
        self._next = 100

    def execute(self, sql: str, params: Any = None) -> _PaCur:
        super().execute(sql, params)
        self._next += 1
        self._rows = [{"pa_row_id": self._next}]
        return self


def _built() -> tuple[list[pb.PlateAppearance], pb.PitchPlan]:
    pas = _pas(gate.new_events())
    pitches = [{"pitcher_acnt": "P1", "pitch_cnt": n, "hitter_acnt": f"H{n}"} for n in (1, 2, 3)]
    plan = pb.plan_pitch_mappings(pas, pitches)
    assert [m.mapping_state for m in plan.mappings] == ["mapped"] * 3  # 前提：三球都對得上
    return pas, plan


def test_write_pas_writes_plate_appearances_then_events_then_pitch_mappings() -> None:
    pas, plan = _built()
    cur = _PaCur()
    pb._write_pas(cur, "b-new", pas, plan, 7)

    inserts, events, mappings = cur.calls[:5], cur.calls[5], cur.calls[6]
    assert len(cur.calls) == 7
    assert all(sql.startswith("INSERT INTO cpbl.game_plate_appearances") for sql, _ in inserts)
    assert [(p[0], p[1], p[5]) for _, p in inserts] == [
        (str(pa.pa_id), "b-new", pa.pa_index) for pa in pas]
    assert events[0].startswith("INSERT INTO cpbl.game_pa_events")
    assert [(row[0], row[1], row[5]) for row in events[1]] == [
        (101 + i, str(pa.pa_id), m.event_no) for i, pa in enumerate(pas) for m in pa.members]
    assert mappings[0].startswith("INSERT INTO cpbl.game_pa_pitch_mappings")
    assert [(row[0], row[2], row[3], row[7], row[8]) for row in mappings[1]] == [
        (101 + m.pa_index, "b-new", 7, m.pitcher_acnt, m.pitch_cnt) for m in plan.mappings]


def test_write_pas_writes_no_pitch_mappings_without_a_tracking_revision() -> None:
    pas, plan = _built()
    cur = _PaCur()
    pb._write_pas(cur, "b-new", pas, plan, None)
    assert len(cur.calls) == 6
    assert not any("game_pa_pitch_mappings" in sql for sql, _ in cur.calls)
