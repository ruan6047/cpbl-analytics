"""GAME-RECAP-PA1-BUILD1：canonical 打席 [plate appearance / PA] 批次 builder。

依 [[GAME-RECAP-PA1_CONTRACT]] 與 TAXONOMY1（消費 ``docs/design/pa_transition_taxonomy.v1.json``，
載入其版本化 taxonomy）把來源 revision 物化為 deterministic、持久化的 ``pa_id``、event
membership 與 ordered pitch mapping，寫入 EXPAND1（migration 066）建的表。

設計（供跨家族查核者複核）:

* **純核心 + 薄 DB 層**：island 偵測、分類、``pa_id`` 生成、fingerprint、逐球映射、
  reconciliation 全為純函式（對 event/pitch dict list 操作，無 DB），便於紅燈測試；
  DB 層只做 fetch/upsert/atomic publish。
* **island 語意不重定義**：分組規則對齊 TAXONOMY1 ``island_rule``（連續同
  ``(inning, half, hitter)``、換人列附掛不切界、``main_event_no::bigint`` 全序），
  **但打者變化不等於打席變化**——打席中途代打換人不切界，見
  :func:`continues_same_plate_appearance`（FIX1）；
  ``tests/test_pa_builder.py`` 有 conformance 測試釘住與 ``scripts.pa_transition_taxonomy``
  ``_island_starts`` 的一致性，杜絕語意漂移。分類 role/outcome_family 直接讀版本化 JSON。
* **狀態數值不信來源欄位**：``pre_state``／``post_state`` 的 outs 由
  :func:`derive_half_inning_outs` 自 ``content`` 敘述推導，不讀會落後的 ``out_cnt``（FIX1）。
* **打席可跨兩位打者**：代打中途接替時 ``hitter_acnt`` 依記錄規則 9.15(b) 決定記錄歸屬、
  ``end_hitter_acnt`` 記實際完成者，見 :func:`charged_hitter`（FIX1，migration 068）。
* **不變式 fail closed**：任一半局的打者出局 PA > 3 → 整場不 publish，
  見 :func:`half_inning_out_violations`（FIX1）。
* **穩定 ``pa_id``**：deterministic UUIDv5，seed = ``year|kind|game|start_event_no|event_order_version``；
  同一 start 事件跨 build/revision 產生相同 ``pa_id``（契約不變量 #1/#2）。
* **逐球映射**：pitch_tracking ``(pitcher_acnt, pitch_cnt)`` 全場逐投手唯一，映射靠
  member event ``(pitcher_acnt, pitch_cnt, hitter_acnt)`` 對齊（牽制列沿用前 pitch_cnt 但
  hitter 可能已換人 → 用 hitter 排除跨 PA 誤綁）。候選相異島 >1 或投打不一致 → ``failed``
  （契約紅燈：每顆球至多綁定一個 PA）。
* **reconciliation / fail closed**：晚到或修正 revision 先比對既有 published build 的
  ``pa_id`` × PA fingerprint；有變更 → 產出 ``reconciliation_required`` build（**不** publish、
  **不** 刪舊、**不** 換 ID），保留舊 published 供稽核；完全等價才 atomic swap 發布。

紅線: 逐球來源 (pitch_tracking) **唯讀**；不改逐球 parser／refresh 正式路徑／schema。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from cpbl.ingest.game_source_revisions import canonical_source_version

log = logging.getLogger("cpbl.pa_build")

Event = dict[str, Any]
Pitch = dict[str, Any]

# ---------------------------------------------------------------------------
# 版本 pin（改動任一者都會改變 build 身分；pa_id seed 只含 event_order_version）
# ---------------------------------------------------------------------------
# 版本紀律（iteration 5 查核 Critical 的教訓）：**任何 build 行為變更必須進位**——
# 等價 noop 檢查以 builder_version 判定「同邏輯」，版本不動就會把不同邏輯產的 build
# 當等價而跳過必要的 side effect（如同源降級）。1.2.0 期間曾違反此紀律。
# ⚠️ 判準（不是放寬，是把「build 行為」講清楚，免得每次都要重新吵）：**會改變預設路徑
# 的等價判定或其必要 side effect** 的改動才在射程內——PA 推導、fingerprint、reconcile
# 決策、noop 短路與降級。顯式政策操作（`accept_reconciliation`，本就刻意繞過
# `_existing_equivalent_build`）不改變預設路徑的等價語意，不在射程內；
# ⚠️ 拿不準時進位，代價只是重跑一輪，判錯的代價是靜默跳過 side effect。
# 1.4.0（#357 WP2-d）：預設路徑的 reconcile 決策新增「結束標記還原」受控接受
# （:func:`end_marker_restoration`）——改變預設路徑的等價判定，依上方判準必須進位。
# 1.5.0（#357 WP2 第 5 項）：預設路徑再新增 20 場逐場黃金值受控接受
# （:func:`end_marker_change_player_restoration`）——同樣改變預設路徑的 reconcile 決策，必須進位。
# 1.6.0（#357 WP2 審核 1 項 2）：清單內場次改為只走逐場判定、黃金值加鎖新值——收緊 1.5.0 的
# 接受集合，仍屬預設路徑 reconcile 決策變更，依判準進位（1.5.0 只在隔離庫測試跑過）。
# 1.7.0（#383 WP1-c）：預設路徑新增官方改值接受閘門（:func:`official_revision_gate`）與拒收 build
# 的重評——改變預設路徑的 reconcile 決策與 noop 短路，依判準進位（不進位時 1.6.0 的 reconcile
# build 會被當成等價而 noop，閘門永遠不會被評估）。
BUILDER_VERSION = "pa-build-1.7.0"
EVENT_ORDER_VERSION = "evord-1.0"  # main_event_no::bigint 嚴格全序
# 固定 UUIDv5 namespace（勿更動：更動會使全部 pa_id 漂移）。
PA_ID_NAMESPACE = uuid.UUID("5f3b9d2a-1c47-5e60-9a8b-6d2f0c1e7a44")

_TAXONOMY_FILENAME = "pa_transition_taxonomy.v1.json"


def _default_taxonomy_path() -> Path:
    """解析 taxonomy JSON 路徑。

    優先用**隨 wheel 打包**的 package data（``src/cpbl/resources/``→ 安裝後
    ``site-packages/cpbl/resources/``），使生產容器（Dockerfile 只 COPY src，不含 repo
    ``docs/``）也能載入；本機 editable／repo 佈局則退回 canonical ``docs/design/``。
    （不用 ``data/`` 目錄名：專案 .gitignore 忽略 ``data/``，會使檔案未被 commit／打包。）
    """
    packaged = Path(__file__).resolve().parent.parent / "resources" / _TAXONOMY_FILENAME
    if packaged.exists():
        return packaged
    return Path(__file__).resolve().parents[3] / "docs" / "design" / _TAXONOMY_FILENAME


_TAXONOMY_PATH = _default_taxonomy_path()

# taxonomy role（**與 PA state 是不同命名空間**，字面值恰好相同勿混用）
ROLE_NON_PA = "non_pa"

# PA state（對齊 migration 066 CHECK 值域）
STATE_READY = "ready"
STATE_UNRELIABLE = "unreliable"
STATE_TRUNCATED = "truncated"
STATE_NON_PA = "non_pa"
STATE_RECONCILIATION = "reconciliation_required"

# tracking_availability（契約固定 public 值域）
AVAIL_AVAILABLE = "available"
AVAIL_SOURCE_MISSING = "source_missing"
AVAIL_MAPPING_FAILED = "mapping_failed"


# ===========================================================================
# taxonomy 消費
# ===========================================================================
@dataclass(frozen=True)
class Taxonomy:
    version: str
    actions: dict[str, dict[str, str]]  # action_name -> {role, outcome_family}

    def entry(self, action_name: str) -> dict[str, str] | None:
        return self.actions.get(action_name)


@lru_cache(maxsize=1)
def load_taxonomy(path: str | None = None) -> Taxonomy:
    """讀版本化 taxonomy JSON（builder 消費前置產物，不重定義語意）。"""
    p = Path(path) if path else _TAXONOMY_PATH
    doc = json.loads(p.read_text(encoding="utf-8"))
    actions = {
        a["action_name"]: {"role": a["role"], "outcome_family": a.get("outcome_family", "")}
        for a in doc["actions"]
    }
    return Taxonomy(version=str(doc["taxonomy_version"]), actions=actions)


def is_non_pa_action(action_name: Any, taxonomy: Taxonomy) -> bool:
    """該 action 是否為 taxonomy 登錄的 **non_pa 角色**（現行唯一成員：突破僵局上壘）。

    **單一擁有者**：canonical PA builder（:func:`classify_island`）與季彙總 RE24
    （``models/sabr.build_re24``）共用這一個判準，兩邊都不自己比對中文字串。新增
    non_pa action 只要改 taxonomy JSON，兩條路徑同時生效、不會漂移。

    未登錄 taxonomy 的 action 回 ``False``（不是 non_pa）——「未知」的 fail-closed 由
    呼叫端各自處理（builder 標 ``unreliable``），本判準只回答「是不是已知的非打席」。
    """
    action = _clean(action_name)
    if not action:
        return False
    entry = taxonomy.entry(str(action))
    return entry is not None and entry["role"] == ROLE_NON_PA


# ===========================================================================
# 純核心：排序、fingerprint、pa_id
# ===========================================================================
def event_sort_key(event: Event) -> tuple[int, str]:
    """main_event_no::bigint 嚴格全序（非數字排最後，再以字串 tie-break）。"""
    raw = str(event.get("main_event_no") or "")
    if raw.isdigit():
        return (0, f"{int(raw):020d}")
    return (1, raw)


def _clean(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    return text or None


def event_fingerprint(event: Event) -> str:
    """事件顯著欄位雜湊；晚到/修正比對用。含結果與狀態欄位，排除 name 冗餘。"""
    significant = {
        "main_event_no": str(event.get("main_event_no") or ""),
        "inning_seq": _clean(event.get("inning_seq")),
        "visiting_home_type": _clean(event.get("visiting_home_type")),
        "batting_order": _clean(event.get("batting_order")),
        "hitter_acnt": _clean(event.get("hitter_acnt")),
        "pitcher_acnt": _clean(event.get("pitcher_acnt")),
        "pitch_cnt": _clean(event.get("pitch_cnt")),
        "out_cnt": _clean(event.get("out_cnt")),
        "ball_cnt": _clean(event.get("ball_cnt")),
        "strike_cnt": _clean(event.get("strike_cnt")),
        "action_name": _clean(event.get("action_name")),
        "batting_action_name": _clean(event.get("batting_action_name")),
        "content": _clean(event.get("content")),
        "is_score": bool(event.get("is_score")),
        "is_change_player": bool(event.get("is_change_player")),
        "is_special_event": bool(event.get("is_special_event")),
        "first_base": _clean(event.get("first_base")),
        "second_base": _clean(event.get("second_base")),
        "third_base": _clean(event.get("third_base")),
        "visiting_score": _clean(event.get("visiting_score")),
        "home_score": _clean(event.get("home_score")),
    }
    return canonical_source_version(significant)


def pa_seed(year: int, kind_code: str, game_sno: int, start_event_no: str) -> str:
    return f"{year}|{kind_code}|{game_sno}|{start_event_no}|{EVENT_ORDER_VERSION}"


def pa_id_for(year: int, kind_code: str, game_sno: int, start_event_no: str) -> uuid.UUID:
    """deterministic UUIDv5：同 start 事件跨 build/revision 相同（契約不變量 #1/#2）。"""
    return uuid.uuid5(PA_ID_NAMESPACE, pa_seed(year, kind_code, game_sno, start_event_no))


# ===========================================================================
# 純核心：island 偵測（對齊 TAXONOMY1 island_rule）
# ===========================================================================
def _usable(event: Event) -> bool:
    return not event.get("is_change_player") and bool(_clean(event.get("hitter_acnt")))


PINCH_HIT_MARKER = "更換代打"


def _count_of(event: Event) -> tuple[int | None, int | None]:
    b, s = event.get("ball_cnt"), event.get("strike_cnt")
    return (
        int(b) if b not in (None, "") else None,
        int(s) if s not in (None, "") else None,
    )


def _last_member(island: list[Event]) -> Event | None:
    """island 中最後一個非換人成員列（換人列不帶球數/棒次可比對資訊）。"""
    for ev in reversed(island):
        if not ev.get("is_change_player"):
            return ev
    return None


def _trailing_change_rows(island: list[Event]) -> list[Event]:
    """附掛在 island 尾端（最後一個成員列之後）的換人公告列。"""
    trailing: list[Event] = []
    for ev in reversed(island):
        if not ev.get("is_change_player"):
            break
        trailing.append(ev)
    return trailing


def continues_same_plate_appearance(island: list[Event], event: Event) -> str | None:
    """判定「打者變化」是否為**同一打席內的代打換人**，而非新打席開始。

    為什麼需要這條規則：livelog 的 ``action_name`` 是**打席層級的最終結果，被複製到
    該打席的每一列**（證據：``2018/A/116`` 的 ``0720010000``／``0720011000`` 在三振
    發生前就已標 ``三振``）。而打席中途換代打會使 ``hitter_acnt`` 在打席內就改變，
    若照打者切界，兩段碎片會各自被 ``_terminal_event`` 取到**同一個被複製的結果**，
    同一打席被記成兩個 PA、同一個出局被記兩次（全庫 296 對，見 GAME-RECAP-PA1-FIX1）。

    **必要條件**：兩段同一 ``batting_order``（livelog 語意＝該半局第幾位打者；代打接替
    不另開棒次槽，換下一位打者才會進位）。棒次槽前進即為兩個真打席，一律切界。

    在該必要條件上，下列任一佐證成立即視為同一打席：

    * ``count_continues``：新打者首列球數 ≥2 且相對前一列未回退。此判準**不要求公告列**
      ——官方偶有漏記代打公告（``2023/A/73`` 8 局下）；``batting_order`` 為 0 的早年資料
      只要兩段同為 0 仍適用（``2020/A/239`` 3 局上）。
    * ``pinch_hit_slot``：有 ``更換代打`` 公告列，**且**原打者未面對任何真實投球
      （只有牽制／公告列）或球數未回退。

    **為什麼球數不能單獨成立**（iteration 1 查核 Critical，實證推翻）：原先假設
    「新打席首列球數必 ≤1」，實測**為假**——部分來源列的球數在換打者時不歸零：
    ``2021/D/64`` 6 局下棒次 5 於 1-1 結束（「2人出局。」），棒次 6 首列是 **2-1**；
    ``2018/A/4`` 棒次 11 的 (1,0) 接棒次 12 的 (2,0)。全母體有 7 對這種假象，
    若只看球數會合併兩個真打席（違反紅線 1）。棒次槽是擋住它們的必要條件。

    不得合併的邊界（查核重點）：**零投球故意四壞完成的打席 + 緊接著的打席間代打**
    （``2018/A/9`` 9 局上、``2018/A/16`` 8 局下）——棒次槽已前進，兩條佐證皆不適用。
    """
    prev = _last_member(island)
    if prev is None:
        return None
    bo_a, bo_b = prev.get("batting_order"), event.get("batting_order")
    if bo_a is None or bo_b is None or bo_a != bo_b:
        return None
    b_a, s_a = _count_of(prev)
    b_b, s_b = _count_of(event)
    non_decreasing = False
    if b_a is not None and s_a is not None and b_b is not None and s_b is not None:
        non_decreasing = b_b >= b_a and s_b >= s_a
        if non_decreasing and b_b + s_b >= 2:
            return "count_continues"
    if not any(PINCH_HIT_MARKER in str(c.get("content") or "")
               for c in _trailing_change_rows(island)):
        return None
    if not bo_a:  # batting_order=0 是早年資料的缺值哨兵，不足以單獨支撐弱佐證
        return None
    if not any(_is_real_pitch(ev) for ev in island):
        return "pinch_hit_slot"
    return "pinch_hit_slot" if non_decreasing else None


def build_islands(events: list[Event]) -> list[list[Event]]:
    """把逐事件切成 island（候選 PA）。

    語意對齊 TAXONOMY1 ``island_rule``：
    * 換人列 (``is_change_player``) 與空 hitter 列不 seed／不切界，附掛於當前 island。
    * 以 ``(inning_seq, visiting_home_type, hitter_acnt)`` 變化切界，**但**同半局內的
      打者變化若經 :func:`continues_same_plate_appearance` 判定為打席中途代打換人，
      則不切界（FIX1；打者變化不等於打席變化）。
    * 事件先以 ``main_event_no::bigint`` 全序排序。
    """
    ordered = sorted(events, key=event_sort_key)
    islands: list[list[Event]] = []
    prev_key: tuple[Any, str, Any] | None = None
    for ev in ordered:
        if not _usable(ev):
            if islands:  # 換人／空 hitter 列附掛於當前 PA，不切界、不 seed
                islands[-1].append(ev)
            continue
        key = (
            ev.get("inning_seq"),
            str(ev.get("visiting_home_type")),
            _clean(ev.get("hitter_acnt")),
        )
        if key != prev_key:
            same_half = prev_key is not None and key[:2] == prev_key[:2]
            if (islands and same_half
                    and continues_same_plate_appearance(islands[-1], ev)):
                prev_key = key  # 代打續打席：沿用當前 island，只更新打者
            else:
                islands.append([])
                prev_key = key
        islands[-1].append(ev)
    return islands


# ===========================================================================
# 純核心：island 分類（島 → island_class → PA state）
# ===========================================================================
def _terminal_event(island: list[Event]) -> Event | None:
    """終結事件 = 事件序中最後一個非換人、action 非空的成員事件。"""
    for ev in reversed(island):
        if ev.get("is_change_player"):
            continue
        if _clean(ev.get("action_name")):
            return ev
    return None


def _distinct_pitches(island: list[Event]) -> int:
    return len({
        int(ev["pitch_cnt"])
        for ev in island
        if ev.get("pitch_cnt") not in (None, "") and int(ev["pitch_cnt"]) > 0
    })


@dataclass(frozen=True)
class IslandClass:
    island_class: str  # completed_pa / truncated_fragment / non_pa_tiebreak / non_pa_running_fragment / unknown_action
    state: str         # migration 066 PA state
    result_action: str | None
    outcome_family: str | None


def classify_island(island: list[Event], taxonomy: Taxonomy) -> IslandClass:
    """把 island 歸入 canonical 分類並映射為 PA state（fail-closed）。

    對齊 TAXONOMY1 ``island_classes`` 與 migration 066 state 映射：
      completed_pa            → ready       （登錄 pa_terminal；含無投球 award）
      unknown_action          → unreliable  （有 action 未登錄 → fail closed）
      truncated_fragment      → truncated   （空 action 但有投球）
      non_pa_tiebreak         → non_pa      （突破僵局跑者）
      non_pa_running_fragment → non_pa      （空 action 無投球純跑壘殘列）
    """
    terminal = _terminal_event(island)
    action = _clean(terminal.get("action_name")) if terminal else None
    has_pitch = _distinct_pitches(island) > 0

    if not action:
        if has_pitch:
            return IslandClass("truncated_fragment", STATE_TRUNCATED, None, None)
        return IslandClass("non_pa_running_fragment", STATE_NON_PA, None, None)

    entry = taxonomy.entry(action)
    if entry is None:
        # 有 action 但未登錄 taxonomy → fail closed（保留成員事件，state=unreliable）
        return IslandClass("unknown_action", STATE_UNRELIABLE, action, None)
    if is_non_pa_action(action, taxonomy):
        return IslandClass("non_pa_tiebreak", STATE_NON_PA, action, entry.get("outcome_family"))
    # pa_terminal：無投球但為 award（故意四壞/妨礙打擊）仍是完成 PA。
    return IslandClass("completed_pa", STATE_READY, action, entry.get("outcome_family"))


# ===========================================================================
# 純核心：把 island 物化為 PlateAppearance
# ===========================================================================
def _occupied_bases(event: Event) -> list[str]:
    bases = []
    for slot, name in (("first_base", "1"), ("second_base", "2"), ("third_base", "3")):
        if _clean(event.get(slot)):
            bases.append(name)
    return bases


_OUT_MARKER = re.compile(r"([0-9])人出局")


def derive_half_inning_outs(events: list[Event]) -> dict[str, tuple[int, int]]:
    """逐事件推導 ``(該事件前, 該事件後)`` 的半局累計出局數。

    權威來源是 livelog ``content`` 的「N人出局」敘述（＝該事件**後**的半局累計出局數），
    **不是** ``out_cnt`` 欄位——後者會落後：診斷時（2026-07-29，母體 4,276 場、
    330,386 個有真實投球 island）2,157 個（0.653%）與本推導值不一致，差值 ``-1``
    佔 2,148 例（見 GAME-RECAP-PA1-FIX1；**數字隨資料增長**，現值以
    ``docs/research/game_recap_pa1_fix1_metrics.json`` 為準）。推導值自身可對帳。

    半局界線以 ``(inning_seq, visiting_home_type)`` 變化判定。累計值取 ``max`` 保持
    單調（出局數不可能減少），使單一敘述異常不會讓後續事件整段偏移。
    """
    derived: dict[str, tuple[int, int]] = {}
    running = 0
    prev_half: tuple[Any, str] | None = None
    for ev in sorted(events, key=event_sort_key):
        half = (ev.get("inning_seq"), str(ev.get("visiting_home_type")))
        if half != prev_half:
            running = 0
            prev_half = half
        before = running
        marks = _OUT_MARKER.findall(str(ev.get("content") or ""))
        if marks:
            running = max(running, max(int(m) for m in marks))
        derived[str(ev.get("main_event_no"))] = (before, running)
    return derived


def _state_snapshot(event: Event, outs: int | None) -> dict[str, Any]:
    """PA 邊界狀態快照。``outs`` 由 :func:`derive_half_inning_outs` 提供（不讀 out_cnt）。"""
    return {
        "inning": _clean(event.get("inning_seq")),
        "half": _clean(event.get("visiting_home_type")),
        "outs": outs,
        "bases": _occupied_bases(event),
        "away_score": _clean(event.get("visiting_score")),
        "home_score": _clean(event.get("home_score")),
    }


def compute_pa_fingerprint(
    *,
    members: list[str],
    hitter: str | None,
    start_pitcher: str | None,
    end_pitcher: str | None,
    result_action: str | None,
    start_event_no: str | None,
    end_event_no: str | None,
    end_hitter: str | None = None,
) -> str:
    """PA 內容指紋的單一實作；新 build 與 published 重建共用，杜絕算法漂移。"""
    return canonical_source_version({
        "members": list(members),
        "hitter": hitter,
        "end_hitter": end_hitter,
        "start_pitcher": start_pitcher,
        "end_pitcher": end_pitcher,
        "result_action": result_action,
        "start_event_no": start_event_no,
        "end_event_no": end_event_no,
    })


@dataclass
class MemberEvent:
    event_no: str
    event_position: int
    fingerprint: str


@dataclass
class PlateAppearance:
    pa_id: uuid.UUID
    pa_index: int
    year: int
    kind_code: str
    game_sno: int
    start_event_no: str
    end_event_no: str | None
    hitter_acnt: str | None       # 記錄歸屬打者（記錄規則 9.15(b)）
    end_hitter_acnt: str | None   # 實際完成打席者（無代打接替時同上）
    start_pitcher_acnt: str | None
    end_pitcher_acnt: str | None
    state: str
    island_class: str
    result_action: str | None
    outcome_family: str | None
    pre_state: dict[str, Any]
    post_state: dict[str, Any]
    members: list[MemberEvent]
    # 逐球映射前置：本 PA 內「真實投球」member 的 (pitcher_acnt, pitch_cnt, hitter, min_event_no)
    pitch_slots: list[tuple[str, int, str, str]] = field(default_factory=list)
    tracking_availability: str | None = None
    reconciliation_reason: str | None = None

    def pa_fingerprint(self) -> str:
        """PA 內容指紋（reconciliation 比對）：成員指紋序 + 投打身份 + 起訖事件 + 終結 action。

        只由「published build 已儲存的欄位」組成，故可自 DB 無損重建
        （見 ``compute_pa_fingerprint``）；不含 build-assigned state（state 會在
        reconciliation 中被改寫，不屬來源內容身分）。
        """
        return compute_pa_fingerprint(
            members=[m.fingerprint for m in self.members],
            hitter=self.hitter_acnt,
            end_hitter=self.end_hitter_acnt,
            start_pitcher=self.start_pitcher_acnt,
            end_pitcher=self.end_pitcher_acnt,
            result_action=self.result_action,
            start_event_no=self.start_event_no,
            end_event_no=self.end_event_no,
        )


# 9.15(b) 的「以三振完成打擊」＝ 9.15(a) 定義的三振全集。規則 9.15(a) 明列四種
# 「應記錄為三振」的情形，其中 **(3) 捕手未能確實接捕第 3 好球、擊球員成為跑壘員**
# ——故**不死三振仍是三振**，同樣適用 9.15(b) 第一句。
# （iteration 2 曾把不死三振當「其他結果」排除，是只讀 9.15(b) 未回頭套 9.15(a) 的
#  定義所致，經查核以 Major 退回。全庫不死三振 1,118 筆、2018–2026 每年皆有，
#  只是目前尚無跨打者實例——canonical builder 不能對未來事件歸錯。）
# 與 taxonomy 的一致性由 tests 釘住（含「三振」字樣的 action 必須恰好等於本集合），
# 新增三振變體時會紅，杜絕靜默漏列。
STRIKEOUT_ACTIONS = frozenset({
    "三振", "三振/妨礙", "三振/第三好球觸擊失敗", "三振/遭捕手傳一壘刺殺", "裁定三振",
    "不死三振 捕逸", "不死三振 暴投", "不死三振 趁傳",
    "不死三振 捕手傳一壘傳球失誤", "不死三振 捕手傳一壘接球失誤",
})


def charged_hitter(members: list[Event], result_action: str | None) -> tuple[str | None, str | None]:
    """依記錄規則 9.15(b) 回傳 ``(記錄歸屬打者, 完成打席者)``。

    規則原文（``docs/reference/棒球規則.txt`` 9.15(b)）：「擊球員於第 2 好球後退出，
    替代的擊球員以三振完成打擊，記為**最初擊球員**的三振與打數，若替代擊球員以其他結果
    完成打擊（包括四壞球），皆視為**該替代擊球員**之行為。」
    【註】「同一打席中分別由 3 位球員替換出場打擊，最後被三振時，其中**被判第 2 好球**之
    擊球員，應被記為三振及打數。」——故三振時取「球數首次達 2 好球那一列」的打者，
    不是無條件取最初擊球員（本語料目前無 3 人以上的實例，仍照規則實作）。

    無代打接替（島內只有一位打者）時兩者相同。
    """
    hitters = [h for h in (_clean(e.get("hitter_acnt")) for e in members) if h]
    if not hitters:
        return None, None
    completing = hitters[-1]
    if result_action not in STRIKEOUT_ACTIONS or len(set(hitters)) < 2:
        return completing, completing
    for ev in members:
        sc = ev.get("strike_cnt")
        if sc not in (None, "") and int(sc) >= 2:
            return (_clean(ev.get("hitter_acnt")) or completing), completing
    return completing, completing


def _is_real_pitch(event: Event) -> bool:
    """真實投球 member 列：pitch_cnt>0 且 (好球或壞球)。牽制/暫停列 is_strike=is_ball=false。"""
    if event.get("is_change_player"):
        return False
    pc = event.get("pitch_cnt")
    if pc in (None, "") or int(pc) <= 0:
        return False
    return bool(event.get("is_strike")) or bool(event.get("is_ball"))


def plate_appearances(
    year: int, kind_code: str, game_sno: int, events: list[Event], taxonomy: Taxonomy
) -> list[PlateAppearance]:
    """把單場逐事件物化為有序 PlateAppearance list（純函式）。"""
    islands = build_islands(events)
    outs_by_event = derive_half_inning_outs(events)
    pas: list[PlateAppearance] = []
    for pa_index, island in enumerate(islands):
        ordered = sorted(island, key=event_sort_key)
        non_change = [e for e in ordered if not e.get("is_change_player")]
        start_ev = non_change[0] if non_change else ordered[0]
        start_event_no = str(start_ev.get("main_event_no"))
        cls = classify_island(ordered, taxonomy)
        terminal = _terminal_event(ordered)

        members = [
            MemberEvent(
                event_no=str(ev.get("main_event_no")),
                event_position=pos,
                fingerprint=event_fingerprint(ev),
            )
            for pos, ev in enumerate(ordered)
        ]

        # 真實投球 slot（逐球映射用）：dedupe (pitcher, pitch_cnt)，保留最早 event_no
        slot_min: dict[tuple[str, int], tuple[str, str]] = {}
        for ev in ordered:
            if not _is_real_pitch(ev):
                continue
            pitcher = _clean(ev.get("pitcher_acnt"))
            hitter = _clean(ev.get("hitter_acnt"))
            if not pitcher or not hitter:
                continue
            key = (pitcher, int(ev["pitch_cnt"]))
            ev_no = str(ev.get("main_event_no"))
            prev = slot_min.get(key)
            if prev is None or event_sort_key({"main_event_no": ev_no}) < event_sort_key(
                {"main_event_no": prev[1]}
            ):
                slot_min[key] = (hitter, ev_no)
        pitch_slots = sorted(
            [(p, pc, h, ev_no) for (p, pc), (h, ev_no) in slot_min.items()],
            key=lambda s: event_sort_key({"main_event_no": s[3]}),
        )

        pitchers_in_order = [
            _clean(e.get("pitcher_acnt")) for e in non_change if _clean(e.get("pitcher_acnt"))
        ]
        # 打席可跨兩位打者（代打中途接替）：記錄歸屬依 9.15(b)，完成者另存。
        charged, completing = charged_hitter(non_change, cls.result_action)
        pas.append(
            PlateAppearance(
                pa_id=pa_id_for(year, kind_code, game_sno, start_event_no),
                pa_index=pa_index,
                year=year,
                kind_code=kind_code,
                game_sno=game_sno,
                start_event_no=start_event_no,
                end_event_no=str(terminal.get("main_event_no")) if terminal else None,
                hitter_acnt=charged, end_hitter_acnt=completing,
                start_pitcher_acnt=pitchers_in_order[0] if pitchers_in_order else None,
                end_pitcher_acnt=pitchers_in_order[-1] if pitchers_in_order else None,
                state=cls.state,
                island_class=cls.island_class,
                result_action=cls.result_action,
                outcome_family=cls.outcome_family,
                # pre＝起始事件「前」、post＝終結事件「後」的半局累計出局數
                pre_state=_state_snapshot(
                    start_ev, outs_by_event.get(start_event_no, (None, None))[0]
                ),
                post_state=_state_snapshot(
                    terminal,
                    outs_by_event.get(str(terminal.get("main_event_no")), (None, None))[1],
                ) if terminal else {},
                members=members,
                pitch_slots=pitch_slots,
            )
        )
    return pas


# ===========================================================================
# 純核心：逐球映射
# ===========================================================================
@dataclass
class PitchMapping:
    pa_index: int  # 綁定的 PA（pas list 索引）
    pitcher_acnt: str
    pitch_cnt: int
    pitch_position: int
    mapping_state: str  # mapped / failed
    mapping_reason: str | None


@dataclass
class PitchPlan:
    mappings: list[PitchMapping]
    mapped: int
    failed: int
    orphan: int  # 無任何 PA 成員擁有的逐球（fail closed，不虛構歸屬）
    orphan_samples: list[dict[str, Any]] = field(default_factory=list)


def plan_pitch_mappings(pas: list[PlateAppearance], pitches: list[Pitch]) -> PitchPlan:
    """把 pitch_tracking 逐球對應到 PA（純函式）。

    ownership：pitch (pitcher, pitch_cnt, hitter) 對齊 PA 的 ``pitch_slots``。
    * 恰好一個相異 PA 擁有 → 該 PA ready 則 ``mapped``；PA 非 ready 則 ``failed``。
    * >1 相異 PA → ``failed`` (ambiguous_candidate)，綁定最早的 PA（每球仍至多一個 PA）。
    * 0 PA 擁有 → orphan（不產生 mapping 列；FK 需 pa_row_id）。
    """
    # 建 (pitcher, pitch_cnt, hitter) -> set(pa_index) 索引
    owner_index: dict[tuple[str, int, str], list[int]] = defaultdict(list)
    for idx, pa in enumerate(pas):
        for pitcher, pc, hitter, _ev_no in pa.pitch_slots:
            owner_index[(pitcher, pc, hitter)].append(idx)

    # 每 PA 的映射（先收集，最後按 pitch order 指派 pitch_position）
    per_pa: dict[int, list[tuple[str, int, str | None]]] = defaultdict(list)
    orphan = 0
    orphan_samples: list[dict[str, Any]] = []
    for pitch in pitches:
        pitcher = _clean(pitch.get("pitcher_acnt"))
        hitter = _clean(pitch.get("hitter_acnt"))
        pc_raw = pitch.get("pitch_cnt")
        if not pitcher or pc_raw in (None, ""):
            orphan += 1
            if len(orphan_samples) < 20:
                orphan_samples.append({"pitcher_acnt": pitcher, "pitch_cnt": pc_raw,
                                       "reason": "missing_key"})
            continue
        pc = int(pc_raw)
        owners = owner_index.get((pitcher, pc, hitter), [])
        distinct_owners = sorted(set(owners))
        if not distinct_owners:
            orphan += 1
            if len(orphan_samples) < 20:
                orphan_samples.append({"pitcher_acnt": pitcher, "pitch_cnt": pc,
                                       "hitter_acnt": hitter, "reason": "no_pa_member"})
            continue
        if len(distinct_owners) > 1:
            per_pa[distinct_owners[0]].append((pitcher, pc, "ambiguous_candidate"))
            continue
        pa_idx = distinct_owners[0]
        pa = pas[pa_idx]
        if pa.state == STATE_READY:
            per_pa[pa_idx].append((pitcher, pc, None))  # mapped（reason 稍後補）
        else:
            per_pa[pa_idx].append((pitcher, pc, f"pa_not_ready:{pa.state}"))

    mappings: list[PitchMapping] = []
    mapped = failed = 0
    for pa_idx, pitch_list in per_pa.items():
        pa = pas[pa_idx]
        # pitch order 依 PA pitch_slots 的事件序（跨換投正確）；未在 slot 者退回 pitch_cnt
        slot_order = {(p, pc): i for i, (p, pc, _h, _e) in enumerate(pa.pitch_slots)}
        ordered = sorted(
            pitch_list, key=lambda t: (slot_order.get((t[0], t[1]), 10**9), t[0], t[1])
        )
        # 順序倒退偵測：同投手 pitch_cnt 應隨 position 遞增
        last_pc_by_pitcher: dict[str, int] = {}
        for position, (pitcher, pc, reason) in enumerate(ordered):
            state = "failed" if reason else "mapped"
            eff_reason = reason
            if state == "mapped":
                prev = last_pc_by_pitcher.get(pitcher)
                if prev is not None and pc <= prev:
                    state, eff_reason = "failed", "order_regression"
                else:
                    last_pc_by_pitcher[pitcher] = pc
            if state == "mapped":
                mapped += 1
            else:
                failed += 1
            mappings.append(
                PitchMapping(pa_index=pa_idx, pitcher_acnt=pitcher, pitch_cnt=pc,
                             pitch_position=position, mapping_state=state,
                             mapping_reason=eff_reason)
            )
    return PitchPlan(mappings=mappings, mapped=mapped, failed=failed,
                     orphan=orphan, orphan_samples=orphan_samples)


def assign_tracking_availability(
    pas: list[PlateAppearance], plan: PitchPlan, game_has_tracking: bool
) -> None:
    """設定每個 PA 的 tracking_availability（in-place）。

    * 無逐球來源 → source_missing (reason=source_not_collected)。
    * 有逐球來源：全部期望投球 mapped 且無 failed → available；否則 mapping_failed。
    * 無設備 (no_equipment) 需 STATUS1 正證據，本 builder 不由「未觀測到」推論。
    """
    per_pa_mapped: Counter = Counter()
    per_pa_failed: Counter = Counter()
    per_pa_reason: dict[int, str] = {}
    for m in plan.mappings:
        if m.mapping_state == "mapped":
            per_pa_mapped[m.pa_index] += 1
        else:
            per_pa_failed[m.pa_index] += 1
            per_pa_reason.setdefault(m.pa_index, m.mapping_reason or "mapping_failed")

    for idx, pa in enumerate(pas):
        if pa.state == STATE_NON_PA:
            continue  # 非 PA：不設 availability
        if not game_has_tracking:
            pa.tracking_availability = AVAIL_SOURCE_MISSING
            if not pa.reconciliation_reason:
                pa.reconciliation_reason = "source_not_collected"
            continue
        expected = len(pa.pitch_slots)
        mapped = per_pa_mapped.get(idx, 0)
        failed = per_pa_failed.get(idx, 0)
        if failed == 0 and mapped >= expected:
            pa.tracking_availability = AVAIL_AVAILABLE
        else:
            pa.tracking_availability = AVAIL_MAPPING_FAILED
            if not pa.reconciliation_reason:
                pa.reconciliation_reason = per_pa_reason.get(idx, "partial_pitch_coverage")


# ===========================================================================
# 純核心：不變式（fail closed）
# ===========================================================================
MAX_OUT_PA_PER_HALF_INNING = 3
INVARIANT_OUT_OVERFLOW = "half_inning_out_overflow"
# 打者出局的 outcome_family。fielders_choice／uncaught_third_strike 打者上壘、
# 出局記在跑者身上，不計入——本不變式刻意寬鬆（雙殺打只算 1 筆 out-PA 卻製造 2 個
# 出局），只在**物理上不可能**時觸發，不會因邊界口徑誤殺。
BATTER_OUT_FAMILIES = frozenset({"out", "sacrifice"})


def half_inning_out_violations(pas: list[PlateAppearance]) -> list[dict[str, Any]]:
    """不變式：任一半局的「打者出局 PA」不得超過 3 筆（一個半局最多 3 個出局）。

    違反代表打席切分或結果分類有誤——不是可容忍的雜訊，故 :func:`build_game`
    以此**逐場 fail closed**（該場不 publish、保留舊 published 供稽核），不只記 log。

    已知會違反的真實案例只有 ``2019/A/173``：來源列 ``0110002000`` 的 ``inning_seq``
    誤標成 7（應為 1）且 ``0110001000`` 帶 ``action_name=三振``（該打席實際是四壞球），
    屬**來源資料損壞**。正確處置是隔離該場，**不得加白名單繞過**。
    """
    counts: Counter = Counter()
    for pa in pas:
        if pa.state != STATE_READY or pa.outcome_family not in BATTER_OUT_FAMILIES:
            continue
        inning, half = pa.pre_state.get("inning"), pa.pre_state.get("half")
        if inning is None or half is None:
            continue
        counts[(inning, str(half))] += 1
    return [
        {"inning": inning, "half": half, "out_pa": n}
        for (inning, half), n in sorted(counts.items(), key=lambda kv: str(kv[0]))
        if n > MAX_OUT_PA_PER_HALF_INNING
    ]


def apply_invariant_states(
    pas: list[PlateAppearance], violations: list[dict[str, Any]]
) -> None:
    """把違反半局的 PA 標為 ``unreliable``（in-place）。呼叫端負責整場不 publish。"""
    if not violations:
        return
    bad = {(v["inning"], str(v["half"])) for v in violations}
    for pa in pas:
        key = (pa.pre_state.get("inning"), str(pa.pre_state.get("half")))
        if key in bad and pa.state in (STATE_READY, STATE_TRUNCATED):
            pa.state = STATE_UNRELIABLE
            pa.reconciliation_reason = INVARIANT_OUT_OVERFLOW


# ===========================================================================
# 純核心：reconciliation
# ===========================================================================
@dataclass
class ReconcileResult:
    action: str  # publish | reconcile | noop
    changed_pa_ids: list[str] = field(default_factory=list)
    added_pa_ids: list[str] = field(default_factory=list)
    removed_pa_ids: list[str] = field(default_factory=list)
    builder_upgrade: bool = False  # 差異歸因於 builder/taxonomy 進版而非來源漂移


def reconcile(
    new_pas: list[PlateAppearance],
    published: dict[str, str] | None,
    *,
    builder_upgrade_same_source: bool = False,
) -> ReconcileResult:
    """比對新 PA 與既有 published build（``pa_id -> pa_fingerprint``）。

    * 無 published → ``publish``（首次 canonical）。
    * 完全等價（相同 pa_id 集合 + 相同 fingerprint） → ``publish``（乾淨重建，atomic swap）。
    * 任一 PA 成員／投打／終點變更、或有新增／消失 pa_id → ``reconcile``：
      產出 reconciliation_required build，**不** publish、**不** 動舊 published（契約不變量 #3）。

    ``builder_upgrade_same_source`` 是唯一例外，且**不削弱 fail closed**：
    reconciliation 的用途是攔截**來源漂移**，不是攔截 builder 升級。呼叫端只有在
    新舊 build 的 ``livelog_revision_id`` **完全相同**（manifest 由 sha256 決定，相同即 livelog 逐列未變；tracking 刻意不比對——pa_fingerprint 是 livelog 的純函式，tracking 漂移不可能造成 fingerprint 差異）而 ``builder_version``／
    ``taxonomy_version`` 不同時才可傳 ``True``——此時 fingerprint 變更**只可能**
    來自我們對來源的解讀改變。livelog 一旦有任何變動，此旗標即為 ``False``，
    行為與過去完全一致（fail closed）。差異仍逐筆記入 ``validation_summary`` 供稽核。
    """
    if not published:
        return ReconcileResult(action="publish")

    new_map = {str(pa.pa_id): pa.pa_fingerprint() for pa in new_pas}
    new_ids = set(new_map)
    old_ids = set(published)

    changed = [pid for pid in (new_ids & old_ids) if new_map[pid] != published[pid]]
    added = sorted(new_ids - old_ids)
    removed = sorted(old_ids - new_ids)

    if not changed and not added and not removed:
        return ReconcileResult(action="publish")
    return ReconcileResult(
        action="publish" if builder_upgrade_same_source else "reconcile",
        changed_pa_ids=sorted(changed), added_pa_ids=added, removed_pa_ids=removed,
        builder_upgrade=builder_upgrade_same_source,
    )


def apply_reconciliation_states(new_pas: list[PlateAppearance], result: ReconcileResult) -> None:
    """reconcile 時把變更／新增的 PA 標為 reconciliation_required（in-place，fail closed）。

    不變式違反（``half_inning_out_overflow``）優先：那是「資料本身錯了」的判定，
    強於「與既有發布不一致」的簿記，不得被覆寫。
    """
    if result.action != "reconcile":
        return
    flagged = set(result.changed_pa_ids) | set(result.added_pa_ids)
    for pa in new_pas:
        if pa.reconciliation_reason == INVARIANT_OUT_OVERFLOW:
            continue
        if str(pa.pa_id) in flagged and pa.state in (STATE_READY, STATE_UNRELIABLE,
                                                      STATE_TRUNCATED):
            pa.state = STATE_RECONCILIATION
            pa.reconciliation_reason = (
                "membership_changed" if str(pa.pa_id) in set(result.changed_pa_ids)
                else "late_added_pa"
            )


# ===========================================================================
# 受控接受（型態）：結束標記還原（#357 WP2-d，PLAN-v2 §2.3③）
# ===========================================================================
# 為什麼需要它：`game_livelog` 每場最後事件的 content 曾被同號的「比賽結束／主審裁定比賽
# 結束」標記覆蓋（#357）。修正寫入端並回補後，4,510 場既有 published build 的最後一個 PA
# 最後成員指紋都會變 → 每一場都產出 reconciliation_required、舊（錯的）published 留著。
# 逐場加進 `ACCEPTED_RECONCILIATIONS` 無法審（那張清單是給人逐場看的個案）。
#
# ⚠️ 這是需求方核定的**單一型態**（issuecomment-6359816077 第 5 項＋PLAN-v2 §2.3③），
# 不是放寬 fail closed。謂詞逐欄比對、全部用 fingerprint 推回舊值，任一條不成立就回 None，
# 呼叫端照原路徑 reconcile：
#   1. 差異只有「一個 changed PA」，沒有 added／removed；
#   2. 那個 PA 是本場最後一個 PA，且只有它的**最後成員**指紋變了；
#   3. 該成員是本場最後一個事件（結束標記只跟在最後事件號下）；
#   4. 新 content 不是結束標記；
#   5. 把新事件的 content 換成結束標記字面（封閉集合）、`is_special_event` 換成 True／False，
#      重算出的舊成員指紋＋其餘成員與 PA 層欄位**原樣**，必須重現 published 的 PA 指紋——
#      即「只有 content、is_special_event 兩欄不同，且舊值是結束標記」；
#   6. 不變式乾淨（違反永遠勝出）。
# ⛔ 不得擴充成「最後成員任意 content 變動」或拿掉第 5 條的封閉字面；要接受其他型態另開卡。
END_MARKER_CONTENTS: tuple[str, ...] = (
    "比賽結束", "比賽結束。", "主審裁定比賽結束", "主審裁定比賽結束。",
)
ACCEPT_SHAPE_END_MARKER = "end_marker_restored"


def _is_end_marker_content(content: Any) -> bool:
    return _clean(content) in END_MARKER_CONTENTS


def end_marker_restoration(
    new_pas: list[PlateAppearance], published: dict[str, str] | None,
    events: list[Event], rec: ReconcileResult, *, invariant_violations: Any = None,
) -> dict[str, Any] | None:
    """`rec` 若恰為「結束標記還原」型態，回傳留痕 dict；否則 None（照原路徑 fail closed）。

    純函式。謂詞逐條見上方小節；回傳值寫進 ``validation_summary.reconcile.accepted_shape``。
    """
    if (rec.action != "reconcile" or invariant_violations or not published
            or rec.added_pa_ids or rec.removed_pa_ids or len(rec.changed_pa_ids) != 1
            or not new_pas or not events):
        return None
    last_pa = max(new_pas, key=lambda pa: pa.pa_index)
    pid = str(last_pa.pa_id)
    if rec.changed_pa_ids != [pid] or pid not in published or not last_pa.members:
        return None
    final_event = max(events, key=event_sort_key)
    final_no = str(final_event.get("main_event_no"))
    last_member = last_pa.members[-1]
    if last_member.event_no != final_no or last_member.fingerprint != event_fingerprint(final_event):
        return None
    if _is_end_marker_content(final_event.get("content")):
        return None
    head = [m.fingerprint for m in last_pa.members[:-1]]
    for old_content in END_MARKER_CONTENTS:
        for old_special in (True, False):
            old_fp = event_fingerprint(
                {**final_event, "content": old_content, "is_special_event": old_special})
            rebuilt = compute_pa_fingerprint(
                members=[*head, old_fp],
                hitter=last_pa.hitter_acnt, end_hitter=last_pa.end_hitter_acnt,
                start_pitcher=last_pa.start_pitcher_acnt, end_pitcher=last_pa.end_pitcher_acnt,
                result_action=last_pa.result_action,
                start_event_no=last_pa.start_event_no, end_event_no=last_pa.end_event_no,
            )
            if rebuilt == published[pid]:
                return {
                    "shape": ACCEPT_SHAPE_END_MARKER, "pa_id": pid, "event_no": final_no,
                    "old_content": old_content, "old_is_special_event": old_special,
                    "new_is_special_event": bool(final_event.get("is_special_event")),
                    "before_fingerprint": old_fp, "after_fingerprint": last_member.fingerprint,
                }
    return None


# ===========================================================================
# 受控接受（逐場黃金值）：標記列 IsChangePlayer=1 的 20 場（#357 WP2 第 5 項）
# ===========================================================================
# 為什麼上面的型態謂詞接不住：2018–2020 有 20 場的「主審裁定比賽結束」標記列 IsChangePlayer='1'。
# 修正前寫入端（後到者勝）把整列標記寫進 game_livelog，末事件因此被當成換人列——換人列附掛、
# 不算打席結果，所以舊 PA 不只末成員指紋不同，還有三種結構差（WP2 實跑 20 場，
# `pa20-shape.json` sha256 b766bafb…7e49）：
#   A 型 3 場：PA 結構零差異，只有末事件 content／is_special_event／is_change_player 不同；
#   B 型 15 場：另外末 PA 的 end_event_no 由舊值推進到末事件；
#   C 型 2 場：舊末 PA 帶著標記列當最後成員；新 build 末事件自成一個新的末打席。
#
# ⚠️ 需求方裁定 issuecomment-6437358761：**封閉清單＋逐場黃金值**，不是型態放寬。
# 黃金值 `cpbl/resources/pa_end_marker_change_player.v1.json`（由 WP1 原文機械產生、隨 wheel
# 打包）逐場**同時鎖新值與舊值**：末事件號、末事件三欄的新舊值、被改 PA 的新舊全部欄位與成員、
# C 型新末打席的全部欄位與成員。謂詞先逐欄比對新 build＝黃金值新值，再用黃金值舊值**重建**
# 舊 PA 指紋，必須逐位元等於 published；任一不符回 None，呼叫端照原路徑 reconcile。
# ⚠️ 清單內場次**只走**本謂詞（:func:`controlled_restoration` 分派），不得先被型態謂詞接受——
# 審核 1 實測：新末事件保留 is_change_player=True 時型態謂詞會接受一個未核定的 PA 結構。
# ⛔ 不得把清單外場次加進黃金值檔來「放行」：要接受其他場次另開卡、另經需求方裁定。
ACCEPT_SHAPE_CHANGE_PLAYER = "end_marker_change_player_restored"
_CHANGE_PLAYER_GOLDEN_PATH = (Path(__file__).resolve().parent.parent / "resources"
                              / "pa_end_marker_change_player.v1.json")
_PA_FIELDS = ("start_event_no", "end_event_no", "hitter_acnt", "end_hitter_acnt",
              "start_pitcher_acnt", "end_pitcher_acnt", "result_action")


@lru_cache(maxsize=1)
def change_player_golden() -> dict[str, dict[str, Any]]:
    """逐場黃金值（鍵 `YEAR-KIND-SNO`）。"""
    return json.loads(_CHANGE_PLAYER_GOLDEN_PATH.read_text(encoding="utf-8"))["games"]


def _pa_view(pa: PlateAppearance) -> dict[str, Any]:
    return {**{f: getattr(pa, f) for f in _PA_FIELDS}, "members": [m.event_no for m in pa.members]}


def end_marker_change_player_restoration(
    new_pas: list[PlateAppearance], published: dict[str, str] | None,
    events: list[Event], rec: ReconcileResult, *, invariant_violations: Any = None,
) -> dict[str, Any] | None:
    """`rec` 若恰為該場黃金值描述的差異（新值與舊值都相符），回傳留痕 dict；否則 None。"""
    if (rec.action != "reconcile" or invariant_violations or not published or rec.removed_pa_ids
            or len(rec.changed_pa_ids) != 1 or not new_pas or not events):
        return None
    head = new_pas[0]
    name = f"{head.year}-{head.kind_code}-{head.game_sno}"
    g = change_player_golden().get(name)
    if g is None:
        return None
    final_event = max(events, key=event_sort_key)
    final_no = str(final_event.get("main_event_no"))
    if final_no != g["final_event_no"]:
        return None
    new_three = {"content": final_event.get("content"),
                 "is_special_event": bool(final_event.get("is_special_event")),
                 "is_change_player": bool(final_event.get("is_change_player"))}
    if new_three != g["new_final_event"]:
        return None
    by_id = {str(pa.pa_id): pa for pa in new_pas}
    cid = rec.changed_pa_ids[0]
    changed = by_id.get(cid)
    if changed is None or cid not in published or _pa_view(changed) != g["changed_pa_new"]:
        return None
    added = sorted((by_id[i] for i in rec.added_pa_ids if i in by_id), key=lambda p: p.pa_index)
    if len(added) != len(rec.added_pa_ids) or [_pa_view(pa) for pa in added] != g["added_pas"]:
        return None
    fp_by_no = {m.event_no: m.fingerprint for pa in new_pas for m in pa.members}
    if fp_by_no.get(final_no) != event_fingerprint(final_event):
        return None
    old = g["changed_pa_old"]
    old_fp = event_fingerprint({**final_event, **g["old_final_event"]})
    if any(no != final_no and no not in fp_by_no for no in old["members"]):
        return None
    rebuilt = compute_pa_fingerprint(
        members=[old_fp if no == final_no else fp_by_no[no] for no in old["members"]],
        hitter=old["hitter_acnt"], end_hitter=old["end_hitter_acnt"],
        start_pitcher=old["start_pitcher_acnt"], end_pitcher=old["end_pitcher_acnt"],
        result_action=old["result_action"],
        start_event_no=old["start_event_no"], end_event_no=old["end_event_no"],
    )
    if rebuilt != published[cid]:
        return None
    return {"shape": ACCEPT_SHAPE_CHANGE_PLAYER, "game": name, "golden_shape": g["shape"],
            "pa_id": cid, "added_pa_ids": list(rec.added_pa_ids), "event_no": final_no,
            "old_final_event": g["old_final_event"],
            "before_fingerprint": old_fp, "after_fingerprint": fp_by_no[final_no]}


def controlled_restoration(
    new_pas: list[PlateAppearance], published: dict[str, str] | None,
    events: list[Event], rec: ReconcileResult, *, invariant_violations: Any = None,
) -> dict[str, Any] | None:
    """預設路徑的受控接受分派：黃金值清單內的場次**只**走逐場判定，其餘走型態謂詞。"""
    head = new_pas[0] if new_pas else None
    if head is not None and f"{head.year}-{head.kind_code}-{head.game_sno}" in change_player_golden():
        return end_marker_change_player_restoration(
            new_pas, published, events, rec, invariant_violations=invariant_violations)
    return end_marker_restoration(new_pas, published, events, rec,
                                  invariant_violations=invariant_violations)


# ===========================================================================
# 官方改值接受閘門（#383 段 1，PLAN §2.1 C 條件 1–6）
# ===========================================================================
# 為什麼需要它：官方事後改「非最後一個事件」時，`reconcile()` 判 changed、保留舊 published
# （fail closed），官方新值永遠傳不進 PA。需求方裁定（#383 issuecomment-6440067804 第 1 項）：
# 另立閘門、**不算放寬** `reconcile()`——`reconcile()`、:func:`controlled_restoration`、
# `ACCEPTED_RECONCILIATIONS`、pins 全部原樣；本閘門只在它們都判「reconcile」之後才評估，
# 六條**全部**成立才 publish，否則照舊 reconciliation_required（由每日鏈出 69）。
#   1. 不變式為空（違反永遠勝出）。
#   2. 歸因：該場最新一筆官方 livelog 原文 revision（`game_source_revisions`，outcome=available，
#      依 last_seen_at）的 `fetched_at`（＝首次看到）晚於現行 published 的 `built_at`。
#   3. 來源綁定：那筆 revision 在寫入當下記錄的 manifest（`cpbl_gamelog._write_livelog` 同交易
#      讀回）＝現行 `game_livelog` 的 manifest，且寫入當下沒有殘列、寫入規則版本＝現行。
#   4. 同次原文對帳：差異 PA 涉及的打者／投手（新舊 build 都算），以新 build 推得的單場計數
#      ＝官方 box。欄位由 #383 WP0 B4 固定（⛔ 不增減）：打者 PA、H、HR、BB（含 IBB）、IBB、
#      HBP、SO；投手 H、HR、IBB、HBP、SO。歸屬：打者＝hitter_acnt、投手＝end_pitcher_acnt。
#      涉及的球員沒有官方 box 列＝無從對帳，拒收（缺列不得當成全 0）。
#   5. 內部一致性：livelog 末事件比分＝`game_scoreboard` 逐局加總＝`games` 比分。
#   6. 與 #357 組合：差異含末事件時，末事件那部分必須恰好是 1.6.0 結束標記還原的型態
#      （以 END_MARKER_CONTENTS 重建舊指紋；⛔ 不改 1.6.0 謂詞）；黃金值清單場次不經本條放行。
# ⛔ 不得刪條件、放寬欄位或改成「多數成立即可」；殘留風險見 #383 PLAN §2.1（官方 box 與 livelog
# 同時錯／一致地改到一半，條件 4 擋不住——需求方已接受的主風險範圍）。
ACCEPT_SHAPE_OFFICIAL_REVISION = "official_revision"
# 寫入規則版本：`cpbl_gamelog` 寫 livelog 主列的規則（#357 B1 主列選取）。規則一改就進位，
# 舊 revision 的 manifest 便不再被條件 3 承認（那些列是舊規則的產物）。
LIVELOG_WRITER_VERSION = "livelog-writer-357b1.1"

OFFICIAL_CONDITIONS: tuple[str, ...] = (
    "1_invariants", "2_attribution", "3_source_binding", "4_box", "5_score", "6_final_event",
)
BOX_BATTING_FIELDS: dict[str, str] = {
    "PA": "plate_appearances", "H": "hits", "HR": "home_runs", "BB": "bb",
    "IBB": "ibb", "HBP": "hbp", "SO": "so",
}
BOX_PITCHING_FIELDS: dict[str, str] = {
    "H": "hits", "HR": "home_runs", "IBB": "ibb", "HBP": "hbp", "SO": "so",
}
_HOME_RUN_ACTIONS = frozenset({"全壘打", "場內全壘打"})
_IBB_ACTION = "故意四壞球"


@dataclass
class OfficialRevisionFacts:
    """閘門的 DB 事實（薄 DB 層 :func:`_official_revision_facts` 讀出，純函式只看這裡）。"""
    published_built_at: Any = None
    revision: dict[str, Any] | None = None          # id, fetched_at, last_seen_at, detail
    current_manifest_sha256: str | None = None
    box_batting: dict[str, dict[str, Any]] = field(default_factory=dict)
    box_pitching: dict[str, dict[str, Any]] = field(default_factory=dict)
    scoreboard_runs: dict[str, Any] = field(default_factory=dict)   # visiting_home_type → 加總
    games_scores: list[tuple[Any, Any]] = field(default_factory=list)  # (away, home)
    published_pas: dict[str, dict[str, Any]] = field(default_factory=dict)
    published_event_fps: dict[str, str] = field(default_factory=dict)
    golden_game: bool = False


def _is_strikeout(action: str | None, taxonomy: Taxonomy) -> bool:
    if action is None:
        return False
    entry = taxonomy.entry(action)
    return (action.startswith("三振") or action == "裁定三振"
            or (entry is not None and entry["outcome_family"] == "uncaught_third_strike"))


def box_counts_from_pas(
    rows: list[tuple[Any, Any, Any]], taxonomy: Taxonomy,
) -> tuple[dict[str, Counter], dict[str, Counter]]:
    """(hitter_acnt, end_pitcher_acnt, result_action) → (打者計數, 投手計數)。

    判準照 #383 WP0 B4 預先登記的腳本（b4_box_calib.preregistered.py）：完成 PA＝result_action
    的 taxonomy role 為 pa_terminal；BB＝family walk（含故意四壞）。
    """
    bat: dict[str, Counter] = defaultdict(Counter)
    pit: dict[str, Counter] = defaultdict(Counter)
    for hitter, pitcher, action in rows:
        entry = taxonomy.entry(action) if action else None
        if not entry or entry["role"] != "pa_terminal":
            continue
        family = entry["outcome_family"]
        inc = {"PA": 1, "H": family == "hit", "HR": action in _HOME_RUN_ACTIONS,
               "BB": family == "walk", "IBB": action == _IBB_ACTION, "HBP": family == "hbp",
               "SO": _is_strikeout(action, taxonomy)}
        for key, value in inc.items():
            bat[_clean(hitter)][key] += int(value)
            if key != "PA":
                pit[_clean(pitcher)][key] += int(value)
    return bat, pit


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _cond_invariants(violations: Any, **_: Any) -> dict[str, Any]:
    return {"ok": not violations, "violations": violations or []}


def _cond_attribution(facts: OfficialRevisionFacts, **_: Any) -> dict[str, Any]:
    rev, built = facts.revision, facts.published_built_at
    fetched = rev.get("fetched_at") if rev else None
    ok = fetched is not None and built is not None and fetched > built
    return {"ok": ok, "revision_id": rev.get("id") if rev else None,
            "revision_first_seen": _iso(fetched), "published_built_at": _iso(built)}


def _cond_source_binding(facts: OfficialRevisionFacts, **_: Any) -> dict[str, Any]:
    detail = (facts.revision or {}).get("detail") or {}
    recorded = detail.get("livelog_manifest_sha256")
    residual = detail.get("livelog_residual_rows")
    writer = detail.get("livelog_writer")
    ok = (recorded is not None and recorded == facts.current_manifest_sha256
          and residual == 0 and writer == LIVELOG_WRITER_VERSION)
    return {"ok": ok, "recorded_manifest": recorded, "current_manifest": facts.current_manifest_sha256,
            "residual_rows": residual, "writer": writer}


def _cond_box(new_pas: list[PlateAppearance], rec: ReconcileResult, facts: OfficialRevisionFacts,
              taxonomy: Taxonomy, **_: Any) -> dict[str, Any]:
    diff_ids = set(rec.changed_pa_ids) | set(rec.added_pa_ids) | set(rec.removed_pa_ids)
    batters: set[str] = set()
    pitchers: set[str] = set()
    sources = [{"hitter_acnt": pa.hitter_acnt, "end_hitter_acnt": pa.end_hitter_acnt,
                "start_pitcher_acnt": pa.start_pitcher_acnt, "end_pitcher_acnt": pa.end_pitcher_acnt}
               for pa in new_pas if str(pa.pa_id) in diff_ids]
    sources += [row for pid, row in facts.published_pas.items() if pid in diff_ids]
    for row in sources:
        batters |= {h for h in (_clean(row.get("hitter_acnt")), _clean(row.get("end_hitter_acnt"))) if h}
        pitchers |= {p for p in (_clean(row.get("start_pitcher_acnt")),
                                 _clean(row.get("end_pitcher_acnt"))) if p}
    bat, pit = box_counts_from_pas(
        [(pa.hitter_acnt, pa.end_pitcher_acnt, pa.result_action) for pa in new_pas], taxonomy)
    mismatches: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for side, players, derived, box, fields in (
        ("bat", batters, bat, facts.box_batting, BOX_BATTING_FIELDS),
        ("pit", pitchers, pit, facts.box_pitching, BOX_PITCHING_FIELDS),
    ):
        for player in sorted(players):
            row = box.get(player)
            if row is None:
                # ⛔ 缺列≠官方記為 0（審核 r1 F1）：涉及的球員沒有官方 box 列＝無從對帳 → 拒收。
                missing.append({"side": side, "player": player})
                continue
            for key, col in fields.items():
                want = row.get(col)
                want = 0 if want is None else int(want)
                got = derived.get(player, Counter())[key]
                if got != want:
                    mismatches.append({"side": side, "player": player, "field": key,
                                       "pa_derived": got, "box": want})
    has_box = bool(facts.box_batting or facts.box_pitching)
    ok = has_box and bool(diff_ids) and not mismatches and not missing
    return {"ok": ok, "has_box": has_box, "batters": sorted(batters), "pitchers": sorted(pitchers),
            "missing_box_rows": missing,
            "mismatches": mismatches[:50]}


def _cond_score(events: list[Event], facts: OfficialRevisionFacts, **_: Any) -> dict[str, Any]:
    final = max(events, key=event_sort_key) if events else {}
    livelog = (_clean(final.get("visiting_score")), _clean(final.get("home_score")))
    board = (_clean(facts.scoreboard_runs.get("1")), _clean(facts.scoreboard_runs.get("2")))
    games = [(_clean(a), _clean(h)) for a, h in facts.games_scores]
    ok = (None not in livelog and len(games) == 1
          and livelog == board == games[0])
    return {"ok": ok, "livelog": list(livelog), "scoreboard": list(board),
            "games": [list(g) for g in games]}


def _cond_final_event(new_pas: list[PlateAppearance], events: list[Event],
                      facts: OfficialRevisionFacts, **_: Any) -> dict[str, Any]:
    if not events:
        return {"ok": False, "reason": "no_events"}
    final = max(events, key=event_sort_key)
    final_no = str(final.get("main_event_no"))
    new_fp = event_fingerprint(final)
    pub = facts.published_event_fps
    pub_final = max(pub, key=lambda no: event_sort_key({"main_event_no": no})) if pub else None
    base = {"event_no": final_no, "published_final_event_no": pub_final}
    if pub_final != final_no:
        return {**base, "ok": False, "reason": "final_event_no_changed"}
    if pub[final_no] == new_fp:
        return {**base, "ok": True, "final_in_diff": False}
    if facts.golden_game:
        return {**base, "ok": False, "reason": "golden_list_game"}
    if _is_end_marker_content(final.get("content")):
        return {**base, "ok": False, "reason": "new_final_is_end_marker"}
    for old_content in END_MARKER_CONTENTS:
        for old_special in (True, False):
            if event_fingerprint({**final, "content": old_content,
                                  "is_special_event": old_special}) == pub[final_no]:
                return {**base, "ok": True, "final_in_diff": True,
                        "shape": ACCEPT_SHAPE_END_MARKER, "old_content": old_content,
                        "old_is_special_event": old_special}
    return {**base, "ok": False, "reason": "final_diff_not_end_marker_shape"}


# 逐條評估、**不短路**（一次看到全部拒收原因）。測試以替換本表任一項驗證每條都承重（變異自證）。
OFFICIAL_CONDITION_CHECKS: dict[str, Any] = {
    "1_invariants": _cond_invariants,
    "2_attribution": _cond_attribution,
    "3_source_binding": _cond_source_binding,
    "4_box": _cond_box,
    "5_score": _cond_score,
    "6_final_event": _cond_final_event,
}


def official_revision_gate(
    new_pas: list[PlateAppearance], events: list[Event], rec: ReconcileResult,
    facts: OfficialRevisionFacts, taxonomy: Taxonomy, *, invariant_violations: Any = None,
) -> dict[str, Any]:
    """純函式：六條全部成立才 ``accepted=True``。回傳值寫進 ``validation_summary.reconcile``。"""
    results = {
        cid: OFFICIAL_CONDITION_CHECKS[cid](
            new_pas=new_pas, events=events, rec=rec, facts=facts, taxonomy=taxonomy,
            violations=invariant_violations)
        for cid in OFFICIAL_CONDITIONS
    }
    failed = [cid for cid in OFFICIAL_CONDITIONS if not results[cid]["ok"]]
    applicable = rec.action == "reconcile" and not rec.builder_upgrade
    if not applicable:
        failed = ["0_not_applicable", *failed]
    return {
        "shape": ACCEPT_SHAPE_OFFICIAL_REVISION,
        "accepted": applicable and not failed,
        "failed": failed,
        "official_revision_id": (facts.revision or {}).get("id"),
        "conditions": results,
    }


# ===========================================================================
# 受控接受路徑：碼內封閉清單 ＋ 不變式硬拒（DATA-PA-REBUILD-GAP1 Q2／Q6）
# ===========================================================================
# 為什麼需要它：``reconcile()`` 對任一 changed／added／removed 一律產出
# ``reconciliation_required`` 且**不動舊 published**——那是正確的 fail closed（來源漂移
# 不得靜默覆寫），但收尾路徑在本卡之前**完全不存在**：`2026/D/119` 於 2026-08-09 走完
# 全程後卡了 12 天，舊 published 持續服務殘缺資料。於是「衍生資料必須跟著重建」在構造
# 上到不了。本節開的門就是那個收尾路徑。
#
# ⚠️ 開這扇門是**安全性決定**，由需求方於 2026-08-21 Design Gate 裁定（Q2 乙／Q6 丙），
# 不是實作者可自行放寬的範圍。門的鎖法刻意選「碼內封閉清單」而非「執行時自由文字理由」：
#   * 全庫 12,913 筆 build 中 `reconcile` 只有 3 筆——review 成本可忽略，
#     「續賽是常態、每次開卡會發散」的前提經量測為假。
#   * 自由文字擋不住敷衍；清單要進 commit、要過查核，代價落在對的地方。
#   * 比照本 repo 既有先例：`cpbl_standings.HISTORY_SUPPORTED`、`#131` 的 `allow_partial`。
#
# ⚠️ 加一場進這個集合＝一次 commit ＋ 一次查核。**不得**改成讀環境變數／CLI 自由參數；
# 那會把「需要人看過」退化成「需要人打字」。
ACCEPTED_RECONCILIATIONS: frozenset[tuple[int, str, int]] = frozenset({
    # 2026/D/119：2026-07-24 因雨保留（livelog 177 列、box_pa 39），2026-08-09 續賽打完
    # （livelog 315 列、官方 box PA 72）。08-09 的 build 產出
    # `added=33 changed=1 removed=0`、invariant=0——`added` 是續賽後才發生的打席，
    # 那個 `changed` 是中斷點當下未完成的打席被續完。屬「來源本來就該長大」的續賽，
    # 非改判、非污染。舊 published 仍指向 177 列的殘缺來源。
    (2026, "D", 119),
    # 2026/D/97：2026-07-19 因雨保留（livelog 115 列、box_pa 31），2026-08-09 續賽打完
    # （livelog 333 列、官方 box PA 82）。窗 [game_date, game_date+1] 早已過期，
    # 續賽後從未被重選，published 停在 115 列的來源達 12 天。同上，屬續賽增長。
    (2026, "D", 97),
    # 2026/A/209：2026-07-15、2:3 完成（非保留賽）。最新 revision 381 列 vs 現行 382 列，
    # 官方 box PA 88 與現行 published 的 box_pa 88 相同——差的一列不改變打席集合。
    # 收進清單的理由是**讓 published 指回現行來源**，使偵測器歸零、狀態自洽；
    # 它同時證明本缺陷不只發生在續賽（Design Gate 更正 1）。
    (2026, "A", 209),
    # --- 2026-09-23 應需求方要求處理待收尾對帳而提出；是否接受以本 commit 的查核為準 ---
    # 五場證據逐場取自本機 DB（現行 published build 對照最新 reconciliation_required build）。
    # 共同形狀：removed=0、invariant_violations=[]、changed＝中斷當下未打完的 1–2 個打席、
    # added＝之後才發生的打席；最新 reconciliation build 的 livelog 列數＝現行 game_livelog。
    #
    # 2026/A/304：2026-09-07 澄清湖（games.delay_kind='延賽'，但對帳成因不是續賽）。
    # published build 建於 2026-09-07 20:10:52，落在當晚 19:50–20:22 的手動 refresh 內；
    # 當時來源只有 livelog 140 列、box_pa 35（完整為 331 列），即比賽尚未打完——
    # `completion.completed_games_sql` 只看「比分>0 且日期未過」，打到一半的場次因而
    # 被當成完成場發布。09-08 每日鏈拿到完整來源（livelog 331 列、官方 box PA 83）→
    # added=48 changed=2 removed=0、invariant=0。屬「賽中快照被發布」，非改判、非污染。
    (2026, "A", 304),
    # 2026/A/306：2026-09-07 樂天桃園，成因同 A/304——同一次手動 refresh 於 20:10:52 發布
    # （livelog 134 列、box_pa 39）；09-08 完整來源 livelog 244 列、官方 box PA 67 →
    # added=27 changed=1 removed=0、invariant=0。
    (2026, "A", 306),
    # 2026/D/117：保留賽（delay_kind='保留'）。published build 建於 2026-07-29、指向中斷前
    # 來源（livelog 154 列、box_pa 41）；2026-09-19 斗六續賽打完，09-20 build：livelog 320 列、
    # 官方 box PA 86 → added=45 changed=1 removed=0、invariant=0。續賽增長，同 D/119。
    (2026, "D", 117),
    # 2026/D/118：保留賽。published build 建於 2026-07-29、指向中斷前來源（livelog 61 列、
    # box_pa 17）；2026-09-22 園區續賽打完，09-23 build：livelog 258 列、官方 box PA 70 →
    # added=53 changed=1 removed=0、invariant=0。續賽增長。
    (2026, "D", 118),
    # 2026/D/165：保留賽，2026-09-15 斗六續賽打完。現行 published 是 2026-09-20 手動
    # `cpbl-build-pa --game` 所建，但仍指向中斷前來源（livelog 85 列、box_pa 20）；
    # 09-22 每日鏈拿到續賽後來源（livelog 283 列、官方 box PA 75）→ added=54 changed=1
    # removed=0、invariant=0。續賽增長。
    (2026, "D", 165),
    # --- 2026-09-23 同日追加：重建 8/25–9/05 共 33 場過期 build 時浮現的原地修正 ---
    # 2026/A/312：2026-09-05 洲際、8:0 完成（非保留／延賽）。published build 建於
    # 2026-09-07 20:10:52（livelog 288 列、box_pa 73）；2026-09-23 重建時 livelog 仍為 288 列
    # 但內容已變（新 revision）→ added=0 changed=1 removed=0、invariant=0。唯一變動的是
    # 一局下 pa_index 9（打者 0000004636 對投手 0000006497，兩出局二壘有人）：
    # result_action「接球失誤」→「一壘安打 內野安打」、outcome_family reach_on_error→hit。
    # 官方 box（batting_gamelog）該打者本場 4 打數 2 安打（2 支一壘安打），與新來源的兩支
    # 安打（pa 9、pa 60）一致、與舊 published 的一支不一致——屬官方賽後改判的原地修正，
    # 列數不變故 `_pa_build_targets` 的過期偵測看不到；同 A/209「讓 published 指回現行來源」。
    (2026, "A", 312),
    # #236：官方賽後來源修訂；只接受下方封存指紋，不給場次永久漂移權限。
    # A14：新增壞球／投球序號；85 PA 語意不變，補公開322球映射。
    (2026, "A", 14),
    # A129：換人公告／棒次槽；70 PA身份與結果不變，沒有tracking來源。
    (2026, "A", 129),
    # A229：擦棒被捕球敘述；三振結果不變，保留truncated造成309/312限制。
    (2026, "A", 229),
    # A251：四事件球數／內容修訂；四壞球結果不變，326球重新綁定。
    (2026, "A", 251),
    # A253：好球沒揮棒敘述；飛球接殺結果不變，275球對應。
    (2026, "A", 253),
    # #236條件接受：只移除指定教練暫停member；候選必須建於清理的同一交易。
    (2026, "A", 341),
    (2026, "A", 360),
})

REJECT_NOT_ALLOWLISTED = "not_in_allowlist"
REJECT_INVARIANT = "invariant_violations"
REJECT_NOTHING_OUTSTANDING = "no_outstanding_reconciliation"


class ReconciliationAcceptRejected(RuntimeError):
    """接受路徑被閘門拒絕。``reasons`` 逐條列出，**不短路**——一次看到全部問題。"""

    def __init__(self, year: int, kind: str, game: int, reasons: list[str]) -> None:
        self.year, self.kind_code, self.game_sno = year, kind, game
        self.reasons = reasons
        super().__init__(f"拒絕接受 {year}/{kind}/{game}：" + "；".join(reasons))


def reconciliation_accept_rejections(
    year: int, kind: str, game: int, *,
    invariant_violations: Any = None,
    outstanding_builds: int | None = None,
) -> list[str]:
    """回傳所有**不通過**的閘門理由（空 list ＝ 可接受）。純函式，不碰 DB。

    刻意**不短路**：三道閘門各自獨立評估，一次回報全部理由。`2019/A/173` 同時踩到
    「不在清單」與「不變式非空」兩條，短路會讓其中一條永遠沒被證明過。

    * ``invariant_violations`` 非空 → 一律拒絕，**任何理由都不能覆寫**（Q6 機器閘門）。
      這是「資料本身錯了」的判定，強於「有人決定接受」。
    * ``outstanding_builds`` 為 0 → 拒絕：接受路徑只能**收尾既有的**
      reconciliation，不能被拿來對任意場次強制發布。
      ⚠️ ``None`` 是「此刻不知道」＝**這一道不評估**，它不是安全預設值。寫入路徑
      （:func:`build_game`）一律傳實際筆數；iteration 1 的缺陷正是那裡傳了 ``None``，
      使「有東西可收尾」在寫入原語上從未被檢查過。
    """
    reasons: list[str] = []
    if (year, kind, game) not in ACCEPTED_RECONCILIATIONS:
        reasons.append(
            f"{REJECT_NOT_ALLOWLISTED}: ({year}, {kind!r}, {game}) 不在 "
            f"ACCEPTED_RECONCILIATIONS（目前 {len(ACCEPTED_RECONCILIATIONS)} 場）。"
            "要接受請把該場加進碼內清單並附理由註解，經 commit ＋ 查核。"
        )
    if invariant_violations:
        reasons.append(
            f"{REJECT_INVARIANT}: {invariant_violations!r} —— 不變式違反代表資料本身錯了，"
            "接受清單不能覆寫它。"
        )
    if outstanding_builds == 0:
        reasons.append(
            f"{REJECT_NOTHING_OUTSTANDING}: 該場無 reconciliation_required build，"
            "接受路徑只收尾既有 reconciliation，不對任意場次強制發布。"
        )
    return reasons


def require_reconciliation_accepted(
    year: int, kind: str, game: int, *,
    invariant_violations: Any = None,
    outstanding_builds: int | None = None,
) -> None:
    """閘門本身。**寫入路徑限制**，不是 CLI 參數檢查。

    `cpbl_standings._parse_history_table` 的教訓：擋 CLI 擋不住任何 import 這個模組的
    呼叫端。⚠️ 但「在寫入原語裡呼叫閘門」還不夠——iteration 1 查核實證：閘門若只拿到
    一半輸入（`outstanding_builds=None`、歷史 invariant 由 wrapper 查），呼叫端照樣繞得過，
    只是把 CLI 換成 wrapper 而已。故 :func:`build_game` 自己查 ``outstanding_reconciliations``
    並彙整歷史 invariant，三個輸入全部在寫入原語內取得。
    """
    reasons = reconciliation_accept_rejections(
        year, kind, game,
        invariant_violations=invariant_violations, outstanding_builds=outstanding_builds,
    )
    if reasons:
        raise ReconciliationAcceptRejected(year, kind, game, reasons)



@lru_cache(maxsize=1)
def reconciliation_pins() -> dict[str, Any]:
    """#236核定的不可變來源／11 PA成員接受版本；不是任意場次清單。"""
    return json.loads(Path(__file__).with_name("pa_reconciliation_pins.json").read_text())


def expected_member_deltas(rule: dict[str, Any]) -> dict[str, Any]:
    return {pa["pa_id"]: {e["event_no"]: [e["before_fingerprint"], e["after_fingerprint"]]
                           for e in pa["member_events"]} for pa in rule["pa_deltas"]}


def member_fingerprint_deltas(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    changed = {}
    for pa_id in before.keys() | after.keys():
        old, new = before.get(pa_id, {}), after.get(pa_id, {})
        delta = {event: [old.get(event), new.get(event)] for event in old.keys() | new.keys()
                 if old.get(event) != new.get(event)}
        if delta:
            changed[pa_id] = delta
    return changed


def require_reconciliation_source_pin(
    year: int, kind: str, game: int, livelog: Any, tracking: Any,
    baseline_build_id: str | None, pending_build_ids: list[str],
) -> None:
    rule = reconciliation_pins().get(f"{year}:{kind}:{game}")
    if rule is None:  # 原已核定九場仍用原有閘門。
        return
    if (list(livelog) != rule["livelog_manifest"]
            or list(tracking) != rule["tracking_manifest"]
            or baseline_build_id != rule["baseline_build_id"]
            or (len(pending_build_ids) != 1 if rule.get("conditional_cleanup")
                else sorted(pending_build_ids) != sorted(rule["pending_build_ids"]))):
        raise ReconciliationAcceptRejected(year, kind, game, ["source_pin: 封存來源或發布前值漂移"])



def require_conditional_reconciliation_transaction(
    cur: Any, year: int, kind: str, game: int, pending_build_ids: list[str],
) -> None:
    rule = reconciliation_pins().get(f"{year}:{kind}:{game}", {})
    if not rule.get("conditional_cleanup"):
        return
    # 兩LL候選不能跨交易留存後才接受：原始清理／候選／發布由同一控制器交易持有。
    cur.execute(
        "SELECT b.build_id, "
        "b.xmin::text = pg_current_xact_id_if_assigned()::text AS same_transaction "
        "FROM cpbl.game_recap_builds b JOIN cpbl.game_recap_source_revisions r "
        "ON r.id=b.livelog_revision_id WHERE b.build_id=ANY(%s::uuid[]) "
        "AND r.source_sha256=%s", (pending_build_ids, rule["livelog_manifest"][0]),
    )
    rows = cur.fetchall()
    if (len(rows) != 1 or not rows[0]["same_transaction"]
            or [str(rows[0]["build_id"])] != pending_build_ids):
        raise ReconciliationAcceptRejected(
            year, kind, game, ["cleanup_transaction: 候選不是核定清理同交易建立"],
        )


_PIN_STABLE_FIELDS = (
    "pa_index", "start_event_no", "end_event_no", "hitter_acnt", "end_hitter_acnt",
    "start_pitcher_acnt", "end_pitcher_acnt", "result_action", "outcome_family",
    "pre_state", "post_state",
)


def require_reconciliation_pa_pin(
    cur: Any, year: int, kind: str, game: int, pas: list[PlateAppearance],
) -> None:
    rule = reconciliation_pins().get(f"{year}:{kind}:{game}")
    if rule is None:
        return
    cur.execute(
        "SELECT * FROM cpbl.game_plate_appearances WHERE build_id=%s",
        (rule["baseline_build_id"],),
    )
    old = {str(r["pa_id"]): dict(r) for r in cur.fetchall()}
    new = {str(pa.pa_id): pa for pa in pas}
    if (len(new) != rule["pa_count"] or old.keys() != new.keys()
            or any(old[key][f] != getattr(pa, f)
                   for key, pa in new.items() for f in _PIN_STABLE_FIELDS)):
        raise ReconciliationAcceptRejected(year, kind, game, ["pa_pin: PA集合或穩定語意漂移"])
    cur.execute(
        "SELECT pa_id,event_no,event_fingerprint FROM cpbl.game_pa_events "
        "WHERE pa_row_id=ANY(%s)", ([r["pa_row_id"] for r in old.values()],),
    )
    old_members: dict[str, Any] = {}
    for r in cur.fetchall():
        old_members.setdefault(str(r["pa_id"]), {})[r["event_no"]] = r["event_fingerprint"]
    new_members = {key: {m.event_no: m.fingerprint for m in pa.members}
                   for key, pa in new.items()}
    if member_fingerprint_deltas(old_members, new_members) != expected_member_deltas(rule):
        raise ReconciliationAcceptRejected(year, kind, game, ["pa_pin: 非核定11PA成員指紋漂移"])

# 接受重建後**必然過期**的季級物化表（Q4：本卡不重算，但接受路徑不得靜默完成）。
# ⚠️ 語意校正：這兩張表由 `models.sabr.build_re24` 直接讀 `game_livelog` 產生，
# **不是**從 `game_plate_appearances` 派生——所以它們早在 livelog 變動當下就過期了，
# 不是被本次接受弄髒的。整季 DELETE+INSERT；當季 A 由每日鏈重建（#222，
# `run_refresh_recent._derived_step`），所以接受後到下一次每日鏈之間仍是過期的。
# 歷史年度、其他 kind 與 `run_expectancy` 仍未接上，另外評估。
# `wired_into_daily_refresh`：False＝完全沒接；"current_season_A"＝只有當季 A 由每日鏈重建。
PA_DOWNSTREAM_TABLES: tuple[dict[str, Any], ...] = (
    {"table": "cpbl.batter_re24", "producer": "cpbl.models.sabr.build_re24",
     "grain": "season", "rebuild": "整季 DELETE+INSERT", "owner_card": "#222（當季 A）",
     "wired_into_daily_refresh": "current_season_A"},
    {"table": "cpbl.pitcher_re24", "producer": "cpbl.models.sabr.build_re24",
     "grain": "season", "rebuild": "整季 DELETE+INSERT", "owner_card": "#222（當季 A）",
     "wired_into_daily_refresh": "current_season_A"},
    # span 級（多年）矩陣：單場變動對它的影響量級極小，但它同樣讀 livelog、同樣不在
    # 每日鏈上。列出而非省略——過度回報是安全方向，漏報不是。
    {"table": "cpbl.run_expectancy", "producer": "cpbl.models.sabr.build_run_expectancy",
     "grain": "span", "rebuild": "span UPSERT（cpbl-build-sabr）", "owner_card": "#119",
     "wired_into_daily_refresh": False},
)


def downstream_staleness(cur: Any, year: int, kind: str) -> list[dict[str, Any]]:
    """列出接受後過期的下游物化表現況（唯讀）。**不重算**，只讓過期可見。"""
    out: list[dict[str, Any]] = []
    for spec in PA_DOWNSTREAM_TABLES:
        entry = dict(spec)
        if entry["grain"] == "season":
            cur.execute(
                f"SELECT count(*) AS n FROM {entry['table']} WHERE year=%s AND kind_code=%s",  # noqa: S608 — 表名來自本模組常數，非外部輸入
                (year, kind),
            )
            entry["rows_for_scope"] = int(cur.fetchone()["n"])
            entry["scope"] = f"{year}/{kind}"
        else:
            cur.execute(f"SELECT count(*) AS n FROM {entry['table']} WHERE kind_code=%s", (kind,))  # noqa: S608 — 同上
            entry["rows_for_scope"] = int(cur.fetchone()["n"])
            entry["scope"] = f"kind={kind}（span 級）"
        entry["stale"] = True
        out.append(entry)
    return out


# ===========================================================================
# DB 層：fetch / source manifest / atomic publish / build_game / backfill
# ===========================================================================
PARSER_VERSION = "pa-build-read-1.0"  # builder 讀取/物化契約版本（非重新解析原始 HTML）

_EVENT_COLS = (
    "year, kind_code, game_sno, main_event_no, inning_seq, visiting_home_type, "
    "batting_order, out_cnt, ball_cnt, strike_cnt, pitch_cnt, content, action_name, "
    "batting_action_name, hitter_acnt, pitcher_acnt, first_base, second_base, third_base, "
    "is_strike, is_ball, is_score, is_change_player, is_special_event, visiting_score, home_score"
)

_PITCH_COLS = (
    "year, kind_code, game_sno, pitcher_acnt, pitch_cnt, hitter_acnt, inning_seq, "
    "ball_cnt, strike_cnt, out_cnt, batting_order, pitch_call, content"
)


def _fetch_events(cur: Any, year: int, kind: str, game: int) -> list[Event]:
    cur.execute(
        f"SELECT {_EVENT_COLS} FROM cpbl.game_livelog "  # noqa: S608 (固定欄位常數，非使用者輸入)
        "WHERE year=%s AND kind_code=%s AND game_sno=%s",
        (year, kind, game),
    )
    return [dict(r) for r in cur.fetchall()]


def _fetch_pitches(cur: Any, year: int, kind: str, game: int) -> list[Pitch]:
    cur.execute(
        f"SELECT {_PITCH_COLS} FROM cpbl.pitch_tracking "  # noqa: S608
        "WHERE year=%s AND kind_code=%s AND game_sno=%s",
        (year, kind, game),
    )
    return [dict(r) for r in cur.fetchall()]


def _livelog_manifest(events: list[Event]) -> tuple[str, int, str | None]:
    """(sha256, row_count, max_source_key=max main_event_no)。"""
    ordered = sorted(events, key=event_sort_key)
    sha = canonical_source_version([event_fingerprint(e) for e in ordered])
    max_key = str(ordered[-1].get("main_event_no")) if ordered else None
    return sha, len(ordered), max_key


def _pitch_identity(pitch: Pitch) -> dict[str, Any]:
    return {
        "pitcher_acnt": _clean(pitch.get("pitcher_acnt")),
        "pitch_cnt": _clean(pitch.get("pitch_cnt")),
        "hitter_acnt": _clean(pitch.get("hitter_acnt")),
        "inning_seq": _clean(pitch.get("inning_seq")),
        "ball_cnt": _clean(pitch.get("ball_cnt")),
        "strike_cnt": _clean(pitch.get("strike_cnt")),
        "out_cnt": _clean(pitch.get("out_cnt")),
        "pitch_call": _clean(pitch.get("pitch_call")),
        "content": _clean(pitch.get("content")),
    }


def _tracking_manifest(pitches: list[Pitch]) -> tuple[str, int, str | None]:
    ordered = sorted(
        pitches,
        key=lambda p: (str(p.get("pitcher_acnt") or ""), int(p.get("pitch_cnt") or 0)),
    )
    sha = canonical_source_version([_pitch_identity(p) for p in ordered])
    if ordered:
        last = ordered[-1]
        max_key = f"{last.get('pitcher_acnt')}:{last.get('pitch_cnt')}"
    else:
        max_key = None
    return sha, len(ordered), max_key


def upsert_source_revision(
    cur: Any, *, year: int, kind: str, game: int, source_kind: str,
    sha256: str, row_count: int, max_source_key: str | None,
) -> int:
    """冪等寫入 immutable source manifest；同 (game, kind, hash) 回既有 id。"""
    cur.execute(
        """
        INSERT INTO cpbl.game_recap_source_revisions
            (year, kind_code, game_sno, source_kind, source_sha256, parser_version,
             row_count, max_source_key)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (year, kind_code, game_sno, source_kind, source_sha256)
        DO UPDATE SET row_count = EXCLUDED.row_count
        RETURNING id
        """,
        (year, kind, game, source_kind, sha256, PARSER_VERSION, row_count, max_source_key),
    )
    return int(cur.fetchone()["id"])


def _published_build_meta(cur: Any, year: int, kind: str, game: int) -> dict[str, Any] | None:
    """既有 published build 的身分欄位（判定 fingerprint 差異可否歸因於 builder 升級）。"""
    cur.execute(
        """
        SELECT build_id, builder_version, taxonomy_version,
               livelog_revision_id, tracking_revision_id
        FROM cpbl.game_recap_builds
        WHERE year=%s AND kind_code=%s AND game_sno=%s AND state='published'
        """,
        (year, kind, game),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _published_pa_fingerprints(cur: Any, year: int, kind: str, game: int) -> dict[str, str]:
    """讀既有 published build 的 PA → {pa_id: pa_fingerprint}（自儲存欄位無損重建）。"""
    cur.execute(
        """
        SELECT pa.pa_id, pa.hitter_acnt, pa.end_hitter_acnt,
               pa.start_pitcher_acnt, pa.end_pitcher_acnt,
               pa.result_action, pa.start_event_no, pa.end_event_no,
               COALESCE(array_agg(e.event_fingerprint ORDER BY e.event_position)
                        FILTER (WHERE e.event_fingerprint IS NOT NULL), '{}') AS member_fps
        FROM cpbl.game_plate_appearances pa
        JOIN cpbl.game_recap_builds b
          ON b.build_id = pa.build_id AND b.state = 'published'
        LEFT JOIN cpbl.game_pa_events e ON e.pa_row_id = pa.pa_row_id
        WHERE pa.year=%s AND pa.kind_code=%s AND pa.game_sno=%s
        GROUP BY pa.pa_row_id, pa.pa_id, pa.hitter_acnt, pa.end_hitter_acnt,
                 pa.start_pitcher_acnt,
                 pa.end_pitcher_acnt, pa.result_action, pa.start_event_no, pa.end_event_no
        """,
        (year, kind, game),
    )
    out: dict[str, str] = {}
    for r in cur.fetchall():
        out[str(r["pa_id"])] = compute_pa_fingerprint(
            members=list(r["member_fps"]),
            hitter=r["hitter_acnt"],
            end_hitter=r["end_hitter_acnt"],
            start_pitcher=r["start_pitcher_acnt"],
            end_pitcher=r["end_pitcher_acnt"],
            result_action=r["result_action"],
            start_event_no=r["start_event_no"],
            end_event_no=r["end_event_no"],
        )
    return out


def _existing_equivalent_build(
    cur: Any, *, year: int, kind: str, game: int,
    livelog_rev: int, tracking_rev: int | None,
) -> dict[str, Any] | None:
    """同 (game, livelog_rev, tracking_rev, builder, taxonomy) 的既有 build（冪等重跑用）。"""
    cur.execute(
        """
        SELECT build_id, state, validation_summary FROM cpbl.game_recap_builds
        WHERE year=%s AND kind_code=%s AND game_sno=%s
          AND livelog_revision_id=%s
          AND tracking_revision_id IS NOT DISTINCT FROM %s
          AND builder_version=%s AND taxonomy_version=%s
        ORDER BY built_at DESC LIMIT 1
        """,
        (year, kind, game, livelog_rev, tracking_rev, BUILDER_VERSION, load_taxonomy().version),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _repair_same_source_demotion(
    cur: Any, *, year: int, kind: str, game: int,
    existing: dict[str, Any], livelog_rev: int,
) -> bool:
    """noop 路徑的一致性修復（冪等）。

    「等價 reconciliation_required build 帶不變式違反」＋「同 livelog revision 的舊
    published 仍 consumable」是**不一致狀態**：依同源降級語意，該 published 應已在
    build 產生時降級。此狀態只會由「同版本下改邏輯」的紀律違反產生（iteration 5 查核
    Critical 實證：等價 noop 會跳過降級 side effect，使已知損壞的資料持續可消費）。
    純 noop 不修復＝把錯誤狀態當冪等；此處補救並留 log，**不刪任何 build**。
    """
    if existing.get("state") != STATE_RECONCILIATION:
        return False
    summary = existing.get("validation_summary") or {}
    if not summary.get("invariant_violations"):
        return False
    cur.execute(
        "UPDATE cpbl.game_recap_builds SET state='superseded' "
        "WHERE year=%s AND kind_code=%s AND game_sno=%s AND state='published' "
        "  AND livelog_revision_id=%s",
        (year, kind, game, livelog_rev),
    )
    if cur.rowcount:
        log.warning(
            "repaired same-source demotion on noop path for %s/%s/%s "
            "(published with livelog_rev=%s demoted; invariant build=%s)",
            year, kind, game, livelog_rev, existing["build_id"],
        )
        return True
    return False


def _official_revision_facts(
    cur: Any, year: int, kind: str, game: int, *, published_build_id: str, current_manifest: str,
) -> OfficialRevisionFacts:
    """官方改值閘門的 DB 事實（唯讀；在 :func:`build_game` 的同場鎖內呼叫）。"""
    key = (year, kind, game)
    cur.execute("SELECT built_at FROM cpbl.game_recap_builds WHERE build_id=%s",
                (published_build_id,))
    row = cur.fetchone()
    built_at = row["built_at"] if row else None
    cur.execute(
        """
        SELECT id, fetched_at, last_seen_at, detail FROM cpbl.game_source_revisions
        WHERE year=%s AND kind_code=%s AND game_sno=%s AND source='livelog' AND outcome='available'
        ORDER BY last_seen_at DESC, id DESC LIMIT 1
        """,
        key,
    )
    rev = cur.fetchone()
    cur.execute(
        "SELECT hitter_acnt, plate_appearances, hits, home_runs, bb, ibb, hbp, so "
        "FROM cpbl.batting_gamelog WHERE year=%s AND kind_code=%s AND game_sno=%s", key)
    box_bat = {_clean(r["hitter_acnt"]): dict(r) for r in cur.fetchall()}
    cur.execute(
        "SELECT pitcher_acnt, hits, home_runs, ibb, hbp, so "
        "FROM cpbl.pitching_gamelog WHERE year=%s AND kind_code=%s AND game_sno=%s", key)
    box_pit = {_clean(r["pitcher_acnt"]): dict(r) for r in cur.fetchall()}
    cur.execute(
        "SELECT visiting_home_type, sum(score_cnt) AS runs FROM cpbl.game_scoreboard "
        "WHERE year=%s AND kind_code=%s AND game_sno=%s GROUP BY visiting_home_type", key)
    board = {str(r["visiting_home_type"]): (None if r["runs"] is None else int(r["runs"]))
             for r in cur.fetchall()}
    cur.execute(
        "SELECT away_score, home_score FROM cpbl.games WHERE year=%s AND kind_code=%s AND game_sno=%s",
        key)
    games_scores = [(r["away_score"], r["home_score"]) for r in cur.fetchall()]
    cur.execute(
        """
        SELECT pa.pa_id, pa.hitter_acnt, pa.end_hitter_acnt, pa.start_pitcher_acnt, pa.end_pitcher_acnt
        FROM cpbl.game_plate_appearances pa
        JOIN cpbl.game_recap_builds b ON b.build_id = pa.build_id AND b.state = 'published'
        WHERE pa.year=%s AND pa.kind_code=%s AND pa.game_sno=%s
        """,
        key,
    )
    published_pas = {str(r["pa_id"]): dict(r) for r in cur.fetchall()}
    cur.execute(
        """
        SELECT e.event_no, e.event_fingerprint
        FROM cpbl.game_pa_events e
        JOIN cpbl.game_plate_appearances pa ON pa.pa_row_id = e.pa_row_id
        JOIN cpbl.game_recap_builds b ON b.build_id = pa.build_id AND b.state = 'published'
        WHERE pa.year=%s AND pa.kind_code=%s AND pa.game_sno=%s AND e.event_fingerprint IS NOT NULL
        """,
        key,
    )
    event_fps = {str(r["event_no"]): r["event_fingerprint"] for r in cur.fetchall()}
    return OfficialRevisionFacts(
        published_built_at=built_at, revision=dict(rev) if rev else None,
        current_manifest_sha256=current_manifest, box_batting=box_bat, box_pitching=box_pit,
        scoreboard_runs=board, games_scores=games_scores, published_pas=published_pas,
        published_event_fps=event_fps,
        golden_game=f"{year}-{kind}-{game}" in change_player_golden(),
    )


def _official_gate_reevaluable(existing: dict[str, Any] | None) -> bool:
    """等價短路的唯一例外：本閘門拒收過、且無不變式違反的 reconciliation build。

    為什麼不能 noop：閘門的輸入不只 livelog——官方「改到一半」時 box 晚一步才改對，
    livelog revision 不變、等價 build 存在，短路會讓這場永遠卡在拒收。重評只讀不寫：
    仍拒收就照樣 noop（:func:`build_game`），通過才寫新 build。不變式違反的 build 走原
    noop＋降級修復路徑（同 livelog 重算必然同一違反，重評沒有意義）。
    """
    if not existing or existing.get("state") != STATE_RECONCILIATION:
        return False
    summary = existing.get("validation_summary") or {}
    gate = (summary.get("reconcile") or {}).get("official_revision")
    return isinstance(gate, dict) and not summary.get("invariant_violations")


@dataclass
class GameBuildResult:
    year: int
    kind_code: str
    game_sno: int
    build_id: str | None
    action: str  # publish | reconcile | noop | skip_no_events | accept_publish | shape_publish | official_publish
    build_state: str | None
    summary: dict[str, Any] = field(default_factory=dict)
    # 接受路徑實際收尾掉的 build（**鎖內查核過的那一組**，不是收尾時符合場次條件的任意列）。
    # 由寫入原語回傳而非由 wrapper 自己再查一次：兩份查詢會漂移，一份不會（R2-001）。
    resolved_builds: list[str] = field(default_factory=list)


def _pa_summary(pas: list[PlateAppearance], plan: PitchPlan, taxonomy: Taxonomy) -> dict[str, Any]:
    state_counts: Counter = Counter(pa.state for pa in pas)
    completed = sum(1 for pa in pas if pa.island_class == "completed_pa")
    unknown_samples = [
        {"start_event_no": pa.start_event_no, "result_action": pa.result_action}
        for pa in pas if pa.island_class == "unknown_action"
    ][:20]
    return {
        "taxonomy_version": taxonomy.version,
        "builder_version": BUILDER_VERSION,
        "island_total": len(pas),
        "box_pa": completed,  # 完成 PA（ready + reconciliation 中曾 ready）以 island_class 計
        "candidate_pa": len(pas),
        "ready": state_counts.get(STATE_READY, 0),
        "unreliable": state_counts.get(STATE_UNRELIABLE, 0),
        "truncated": state_counts.get(STATE_TRUNCATED, 0),
        "non_pa": state_counts.get(STATE_NON_PA, 0),
        "reconciliation_required": state_counts.get(STATE_RECONCILIATION, 0),
        "mapped_pitches": plan.mapped,
        "failed_pitches": plan.failed,
        "orphan_pitches": plan.orphan,
        "orphan_samples": plan.orphan_samples,
        "unknown_action_samples": unknown_samples,
    }


# ===========================================================================
# 同場序列化：以 (year, kind, game) 為鍵的 transaction-scoped advisory lock
# ===========================================================================
# 為什麼需要它（iteration 2 查核 R2-001）：接受路徑的**判定**與**收尾**之間有一段窗。
# 本專案跑在 READ COMMITTED（本機 PG 17.9 實測 `current_setting('transaction_isolation')`
# ＝ `read committed`），該層級下**每個 statement 各取一次 snapshot**，看得見交易開始後
# 才提交的列。於是這個交錯完全合法：
#
#   T1(accept)  查 outstanding → 得到集合 S，據 S 過 allowlist／invariant 閘門
#   T2(normal)  同一場的普通 `build_game` → INSERT 一筆新的 reconciliation_required
#               build N → COMMIT
#   T1(accept)  收尾 UPDATE（原為 year/kind/game/state 的**場次級**條件）→ **看得見 N**
#               → 把從未經任何閘門審核的 N 一併 supersede
#
# 後果有兩層：(1) N 沒有人看過就被收掉，偵測器歸零但審核從未發生；(2) 若 N 建自**更新後**
# 的 livelog，T1 發布的會是**較舊**的輸入，而較新的那筆被標成 superseded。
#
# ⚠️ 為什麼 `SELECT … FOR UPDATE` 不夠：row lock 只鎖得住**查詢當下已存在**的列，
# 擋不住另一交易**新增**一列——而這裡要防的正是新增。要鎖的是「這一場」這個尚未具體化
# 的集合。Postgres 沒有可用的 predicate lock（除非整條路徑升到 SERIALIZABLE，那會讓
# 每日回填必須處理序列化失敗重試，代價與新風險都大於一把鎖），故用 advisory lock。
#
# ⚠️ 為什麼是 **xact**（交易級）而非 session 級：鎖隨 commit/rollback 自動釋放，
# 呼叫端不可能忘記解鎖，也不會因為連線池把殘留的鎖帶給下一個借用者。
#
# ⚠️ 呼叫端契約：**一個交易只處理一場**（`build_scope` 逐場 commit）。若有人在單一交易
# 內連跑多場，鎖會累積，兩個取鎖順序相反的呼叫端就能互鎖。所以「逐場 commit」不是效能
# 選擇，是這把鎖的前提；`tests/test_pa_accept_reconciliation.py` 有守衛釘住它。
PA_BUILD_LOCK_NAMESPACE = "cpbl.pa_build.game"


def game_lock_key(year: int, kind: str, game: int) -> int:
    """(year, kind, game) → 穩定的 signed 64-bit advisory lock key。

    ⚠️ 鍵刻意在**應用層**算而不是交給 `hashtext()`：值在 Python 端可預測，守衛才驗得到
    「不同場拿到不同鍵、同場跨行程拿到同一把」，而不是只比對 SQL 字串。碰撞的後果只是
    兩場多餘地互相等待（正確性不受影響）；64-bit 空間對全庫 ~1.3 萬場約 5e-12。
    """
    digest = hashlib.blake2b(
        f"{PA_BUILD_LOCK_NAMESPACE}:{year}/{kind}/{game}".encode(), digest_size=8
    ).digest()
    return int.from_bytes(digest, "big", signed=True)


def lock_game_for_build(cur: Any, year: int, kind: str, game: int) -> int:
    """取得該場的交易級 advisory lock（阻塞至取得）。回傳實際使用的鍵，供留痕與守衛。"""
    key = game_lock_key(year, kind, game)
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
    return key


# ---------------------------------------------------------------------------
# build_game 的階段函式（#417）。每一支都是 build_game 原本一段**連續**程式的原樣搬移，
# 段內順序沒有動；階段之間的先後由 build_game 主流程一行一個階段地寫出來，承重的
# 順序理由留在主流程的註解裡。⚠️ 一律以模組全域名稱呼叫其他函式與常數——測試以
# monkeypatch 替換模組屬性，改成預設參數或區域別名會讓替換失效而測試照樣通過。
# ---------------------------------------------------------------------------
def _accept_precheck(cur: Any, year: int, kind: str, game: int) -> tuple[int, list[str]]:
    """接受路徑前置：查鎖內的待收尾 build、彙整歷史不變式、過第一道閘門（全部唯讀）。

    回傳 ``(outstanding_count, reviewed_build_ids)``；不通過拋
    :class:`ReconciliationAcceptRejected`。必須在取鎖之後、任何寫入之前呼叫。
    """
    outstanding = outstanding_reconciliations(cur, year, kind, game)
    outstanding_count = len(outstanding)
    reviewed_build_ids = [str(b["build_id"]) for b in outstanding]
    historical_violations: list[Any] = []
    for b in outstanding:
        historical_violations.extend(b["invariant_violations"] or [])
    require_reconciliation_accepted(
        year, kind, game,
        invariant_violations=historical_violations,
        outstanding_builds=outstanding_count,
    )
    return outstanding_count, reviewed_build_ids


def _require_accept_pins(
    cur: Any, year: int, kind: str, game: int, *, events: list[Event], pitches: list[Pitch],
    ll_sha: str, ll_rows: int, ll_max: str | None, taxonomy: Taxonomy,
    reviewed_build_ids: list[str],
) -> None:
    """接受路徑的三道 pin（來源 → PA → 同交易），全部唯讀；不通過拋例外。

    必須在第一個寫入（:func:`_upsert_source_revisions`）之前呼叫。
    """
    meta = _published_build_meta(cur, year, kind, game)
    require_reconciliation_source_pin(
        year, kind, game, (ll_sha, ll_rows, ll_max), _tracking_manifest(pitches),
        str(meta["build_id"]) if meta else None, reviewed_build_ids,
    )
    require_reconciliation_pa_pin(
        cur, year, kind, game, plate_appearances(year, kind, game, events, taxonomy),
    )
    require_conditional_reconciliation_transaction(
        cur, year, kind, game, reviewed_build_ids,
    )


def _upsert_source_revisions(
    cur: Any, year: int, kind: str, game: int, *, ll_sha: str, ll_rows: int,
    ll_max: str | None, pitches: list[Pitch], game_has_tracking: bool,
) -> tuple[int, int | None]:
    """寫入 livelog／tracking 來源修訂（**整個 build 的第一個寫入**）。

    回傳 ``(livelog_rev, tracking_rev)``；沒有逐球時 ``tracking_rev`` 為 None、不寫 tracking 修訂。
    """
    livelog_rev = upsert_source_revision(
        cur, year=year, kind=kind, game=game, source_kind="livelog",
        sha256=ll_sha, row_count=ll_rows, max_source_key=ll_max,
    )
    tracking_rev: int | None = None
    if game_has_tracking:
        tk_sha, tk_rows, tk_max = _tracking_manifest(pitches)
        tracking_rev = upsert_source_revision(
            cur, year=year, kind=kind, game=game, source_kind="tracking",
            sha256=tk_sha, row_count=tk_rows, max_source_key=tk_max,
        )
    return livelog_rev, tracking_rev


def _noop_same_source(
    cur: Any, year: int, kind: str, game: int, *, existing: dict[str, Any], livelog_rev: int,
) -> GameBuildResult:
    """等價 build 已存在時的短路回傳（``noop``）；必要時補做同源降級（唯一可能的寫入）。"""
    repaired = _repair_same_source_demotion(cur, year=year, kind=kind, game=game,
                                            existing=existing, livelog_rev=livelog_rev)
    return GameBuildResult(
        year, kind, game, str(existing["build_id"]), "noop", existing["state"],
        summary={"repaired_demotion": True} if repaired else {},
    )


def _reconcile_against_published(
    cur: Any, year: int, kind: str, game: int, *, pas: list[PlateAppearance],
    livelog_rev: int, taxonomy: Taxonomy,
) -> tuple[dict[str, Any] | None, dict[str, str], ReconcileResult]:
    """讀既有 published、判定是否為同來源的 builder 進版，再跑 :func:`reconcile`（唯讀）。

    回傳 ``(published_meta, published, rec)``。
    """
    published_meta = _published_build_meta(cur, year, kind, game)
    published = _published_pa_fingerprints(cur, year, kind, game)
    # livelog manifest（sha256 決定）完全相同、只有 builder/taxonomy 進版 → fingerprint
    # 差異只可能來自解讀改變，非來源漂移；livelog 有任何變動則此旗標為 False（fail closed）。
    # **只比對 livelog revision，刻意不比對 tracking revision**：pa_fingerprint 是
    # livelog 列的純函式（成員指紋／打者／投手／事件號／result_action），tracking 從不
    # 進入 fingerprint——tracking 漂移不可能造成 fingerprint 差異，卻常態發生
    # （TrackMan 晚發布補資料，如 2026/A/215）。這與既有語意一致：builder 版本不變時，
    # tracking-only 變動本就走「fingerprint 全等 → 乾淨 republish 帶新映射」路徑，
    # 從不阻擋發布。
    builder_upgrade = bool(
        published_meta
        and published_meta["livelog_revision_id"] == livelog_rev
        and (published_meta["builder_version"] != BUILDER_VERSION
             or published_meta["taxonomy_version"] != taxonomy.version)
    )
    rec = reconcile(pas, published, builder_upgrade_same_source=builder_upgrade)
    return published_meta, published, rec


def _enforce_invariants(
    year: int, kind: str, game: int, *, pas: list[PlateAppearance], rec: ReconcileResult,
    published_meta: dict[str, Any] | None, livelog_rev: int,
) -> tuple[list[dict[str, Any]], ReconcileResult, bool]:
    """半局出局不變式：違反時把 ``rec`` 強制成 reconcile，並決定是否同源降級（不碰 DB）。

    會就地改 ``pas`` 的狀態。回傳 ``(violations, rec, demote_published)``。必須在
    :func:`apply_reconciliation_states` 之前呼叫。
    """
    violations = half_inning_out_violations(pas)
    apply_invariant_states(pas, violations)
    demote_published = False
    if violations:
        rec = ReconcileResult(
            action="reconcile", changed_pa_ids=rec.changed_pa_ids,
            added_pa_ids=rec.added_pa_ids, removed_pa_ids=rec.removed_pa_ids,
        )
        # 同源降級：舊 published 與本次 build 的 livelog revision **相同**時，舊 build
        # 是從同一份（已證損壞的）來源建的、必然帶有同一違反——留在 published 視圖等於
        # 持續供應已知錯誤資料。fail closed 到「該場無 published」（列保留稽核，狀態轉
        # superseded）。revision 不同則保留舊 published：那是「舊資料乾淨、新資料可疑」
        # 的來源漂移情境（rehearsal v5 覆蓋該側）。實例：2019/A/173（同 revision 561）。
        demote_published = bool(
            published_meta and published_meta["livelog_revision_id"] == livelog_rev
        )
        log.error(
            "invariant violated (half-inning out PA > %d), not publishing %s/%s/%s"
            " (demote_same_source_published=%s): %s",
            MAX_OUT_PA_PER_HALF_INNING, year, kind, game, demote_published, violations,
        )
    return violations, rec, demote_published


def _accept_shape_restoration(
    year: int, kind: str, game: int, *, pas: list[PlateAppearance], published: dict[str, str],
    events: list[Event], rec: ReconcileResult, violations: list[dict[str, Any]],
    accept_reconciliation: bool,
) -> tuple[dict[str, Any] | None, ReconcileResult]:
    """型態受控接受（結束標記還原／換人列黃金值）；人工清單路徑不評估（不碰 DB）。

    回傳 ``(restored, rec)``；接受時 ``rec`` 轉為 publish。必須在不變式之後呼叫。
    """
    restored = None if accept_reconciliation else controlled_restoration(
        pas, published, events, rec, invariant_violations=violations)
    if restored:
        rec = ReconcileResult(
            action="publish", changed_pa_ids=rec.changed_pa_ids,
            added_pa_ids=rec.added_pa_ids, removed_pa_ids=rec.removed_pa_ids,
        )
        log.warning("accepted end-marker restoration for %s/%s/%s: %s", year, kind, game, restored)
    return restored, rec


def _accept_listed_reconciliation(
    year: int, kind: str, game: int, *, rec: ReconcileResult,
    violations: list[dict[str, Any]], outstanding_count: int | None,
    accept_reconciliation: bool,
) -> tuple[bool, ReconcileResult]:
    """接受路徑的第二道閘門：帶本次重算的不變式完整複查，通過才把 ``rec`` 轉為 publish（不碰 DB）。

    回傳 ``(accepted, rec)``；不通過拋 :class:`ReconciliationAcceptRejected`。必須在不變式之後呼叫。
    """
    accepted = False
    if accept_reconciliation and rec.action == "reconcile":
        require_reconciliation_accepted(
            year, kind, game,
            invariant_violations=violations, outstanding_builds=outstanding_count,
        )
        rec = ReconcileResult(
            action="publish", changed_pa_ids=rec.changed_pa_ids,
            added_pa_ids=rec.added_pa_ids, removed_pa_ids=rec.removed_pa_ids,
        )
        accepted = True
    return accepted, rec


def _evaluate_official_revision(
    cur: Any, year: int, kind: str, game: int, *, pas: list[PlateAppearance],
    events: list[Event], rec: ReconcileResult, taxonomy: Taxonomy,
    violations: list[dict[str, Any]], published_meta: dict[str, Any] | None,
    published: dict[str, str], ll_sha: str, restored: dict[str, Any] | None,
    accept_reconciliation: bool,
) -> tuple[dict[str, Any] | None, list[str], ReconcileResult]:
    """#383 官方改值閘門：條件成立才讀事實並評估；通過時取鎖內的待收尾清單（唯讀）。

    回傳 ``(official, official_resolve, rec)``；未評估時 ``official`` 為 None。必須在型態受控
    接受與人工清單閘門之後呼叫。
    """
    official: dict[str, Any] | None = None
    official_resolve: list[str] = []
    if (not accept_reconciliation and not restored and rec.action == "reconcile"
            and published_meta and published):
        facts = _official_revision_facts(
            cur, year, kind, game, published_build_id=str(published_meta["build_id"]),
            current_manifest=ll_sha)
        official = official_revision_gate(pas, events, rec, facts, taxonomy,
                                          invariant_violations=violations)
        if official["accepted"]:
            # 鎖內讀到的待收尾 build＝本次要收掉的那一組（以 build_id 列舉，同 R2-001）。
            official_resolve = [str(b["build_id"])
                                for b in outstanding_reconciliations(cur, year, kind, game)]
            official["resolved_builds"] = official_resolve
            rec = ReconcileResult(
                action="publish", changed_pa_ids=rec.changed_pa_ids,
                added_pa_ids=rec.added_pa_ids, removed_pa_ids=rec.removed_pa_ids,
            )
            log.warning("accepted official revision for %s/%s/%s: revision=%s changed=%d added=%d",
                        year, kind, game, official["official_revision_id"],
                        len(rec.changed_pa_ids), len(rec.added_pa_ids))
        else:
            log.warning("official revision gate rejected %s/%s/%s: %s",
                        year, kind, game, official["failed"])
    return official, official_resolve, rec


def _build_summary(
    *, pas: list[PlateAppearance], plan: PitchPlan, taxonomy: Taxonomy, rec: ReconcileResult,
    accepted: bool, reviewed_build_ids: list[str], restored: dict[str, Any] | None,
    official: dict[str, Any] | None, violations: list[dict[str, Any]],
    demote_published: bool,
) -> dict[str, Any]:
    """組 ``validation_summary``（純資料，不碰 DB）。必須在 :func:`apply_reconciliation_states` 之後呼叫。"""
    summary = _pa_summary(pas, plan, taxonomy)
    summary["reconcile"] = {
        "action": rec.action, "changed": rec.changed_pa_ids,
        "added": rec.added_pa_ids, "removed": rec.removed_pa_ids,
        "builder_upgrade": rec.builder_upgrade,
        # 留痕：這筆 publish 是「乾淨等價」還是「有人按照清單決定接受漂移」，
        # 兩者在 published 視圖裡長得一樣，只有這個旗標分得出來。
        "accepted_reconciliation": accepted,
        # 收尾對象逐筆入庫：事後要能回答「當初到底審了哪幾筆」，而不是重跑一次場次
        # 級查詢去猜（那個查詢的答案會隨時間改變）。
        "resolved_builds": reviewed_build_ids if accepted else [],
        # #357：型態受控接受的留痕（None＝不是這個型態）。與 accepted_reconciliation
        # （人工清單）分開，published 視圖裡兩者才分得出來。
        "accepted_shape": restored or (
            {"shape": ACCEPT_SHAPE_OFFICIAL_REVISION,
             "official_revision_id": official["official_revision_id"]}
            if official and official["accepted"] else None),
        # #383：官方改值閘門的逐條結果（None＝未評估）。拒收時 failed 列條件號，供每日鏈 69 note。
        "official_revision": official,
    }
    summary["invariant_violations"] = violations
    summary["published_demoted_same_source"] = demote_published
    return summary


def _insert_build(
    cur: Any, build_id: str, year: int, kind: str, game: int, *, livelog_rev: int,
    tracking_rev: int | None, taxonomy: Taxonomy, summary: dict[str, Any],
) -> None:
    """INSERT build 列（state=``building``）；打席寫入與狀態收尾在這之後。"""
    cur.execute(
        """
        INSERT INTO cpbl.game_recap_builds
            (build_id, year, kind_code, game_sno, livelog_revision_id, tracking_revision_id,
             builder_version, taxonomy_version, state, validation_summary)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'building',%s::jsonb)
        """,
        (build_id, year, kind, game, livelog_rev, tracking_rev, BUILDER_VERSION,
         taxonomy.version, json.dumps(summary, ensure_ascii=False)),
    )


def _finalize_build_state(
    cur: Any, build_id: str, year: int, kind: str, game: int, *, rec: ReconcileResult,
    accepted: bool, reviewed_build_ids: list[str], official_resolve: list[str],
    demote_published: bool, livelog_rev: int,
) -> str:
    """狀態收尾：發布（舊 published 降級 → 新 build 發布 → 收掉待收尾）或標待對帳（必要時同源降級）。

    回傳 ``build_state``。收尾只動 ``official_resolve``／``reviewed_build_ids`` 列舉的 build。
    """
    if rec.action == "publish":
        # atomic swap：同交易 demote 舊 published → 發布新 build（partial unique index 保證唯一）
        cur.execute(
            "UPDATE cpbl.game_recap_builds SET state='superseded' "
            "WHERE year=%s AND kind_code=%s AND game_sno=%s AND state='published'",
            (year, kind, game),
        )
        cur.execute("UPDATE cpbl.game_recap_builds SET state='published' WHERE build_id=%s",
                    (build_id,))
        build_state = "published"
        if official_resolve:
            # #383：官方改值通過後，鎖內查核過的待收尾 build 一併收尾（列保留供稽核，不刪），
            # 否則 reconciliation_outstanding 不會歸零、每日鏈的 69 永遠亮著。
            cur.execute(
                "UPDATE cpbl.game_recap_builds SET state='superseded' "
                "WHERE build_id = ANY(%s::uuid[]) AND state='reconciliation_required'",
                (official_resolve,),
            )
        if accepted:
            # 收尾：把**鎖內查核過的那一組** reconciliation_required 降級，否則
            # `_pa_build_coverage` 的 reconciliation_outstanding 永遠不會歸零——
            # 「重建了但沒收掉」正是本卡要消滅的狀態。列保留供稽核，不刪。
            # ⚠️ 條件是 `build_id = ANY(:reviewed)` 而**不是** year/kind/game 場次級條件
            # （R2-001）：場次級條件會連上「這個交易從未看過、更未經閘門審核」的列一起
            # 收掉。鎖已讓另一條 `build_game` 不可能在這中間插入新列；這裡的列舉是第二道
            # ——它連不走這把鎖的寫入端都擋得住，而鎖擋不住。
            cur.execute(
                "UPDATE cpbl.game_recap_builds SET state='superseded' "
                "WHERE build_id = ANY(%s::uuid[]) AND state='reconciliation_required'",
                (reviewed_build_ids,),
            )
            log.warning(
                "accepted reconciliation for %s/%s/%s: build=%s livelog_rev=%s "
                "(changed=%d added=%d removed=%d，resolved %d/%d reviewed build)",
                year, kind, game, build_id, livelog_rev, len(rec.changed_pa_ids),
                len(rec.added_pa_ids), len(rec.removed_pa_ids),
                cur.rowcount, len(reviewed_build_ids),
            )
    else:
        cur.execute(
            "UPDATE cpbl.game_recap_builds SET state='reconciliation_required' WHERE build_id=%s",
            (build_id,),
        )
        if demote_published:  # 同源不變式違反：舊 published 一併降級（該場轉為無 published）
            cur.execute(
                "UPDATE cpbl.game_recap_builds SET state='superseded' "
                "WHERE year=%s AND kind_code=%s AND game_sno=%s AND state='published'",
                (year, kind, game),
            )
        build_state = "reconciliation_required"
    return build_state


def build_game(
    cur: Any, year: int, kind: str, game: int, *, taxonomy: Taxonomy | None = None,
    accept_reconciliation: bool = False,
) -> GameBuildResult:
    """物化單場 canonical PA build（冪等；atomic publish / reconciliation）。

    呼叫者提供 cursor（row_factory=dict_row）並負責交易邊界；本函式在單一交易內
    完成 revision upsert、PA/event/mapping 寫入與 publish/reconcile 決策。

    ⚠️ **第一件事是鎖住這一場**（`pg_advisory_xact_lock`，見上方小節）：正常與接受路徑
    共用同一個入口，於是同場的兩個 build 交易在構造上不可能越過彼此。呼叫端契約：一個
    交易只跑一場（`build_scope` 逐場 commit），否則鎖會累積而有互鎖風險。

    ``accept_reconciliation``（DATA-PA-REBUILD-GAP1 Q2／Q6）＝收尾路徑。**預設 False，
    批次／每日鏈一律走預設**——`build_scope` 連這個參數都沒有，構造上遞不進來。
    為 True 時：
      1. 先過 :func:`require_reconciliation_accepted`，且三道閘門的**輸入在這裡就備齊**
         （清單 ＋ 該場既有 ``reconciliation_required`` 的筆數與歷史 invariant）——
         全部在**任何寫入之前**，包含第一個 ``upsert_source_revision``；
      2. 跳過 ``_existing_equivalent_build`` 短路（同來源的 reconciliation build 已存在，
         不跳過就會 noop 而永遠收不掉）；
      3. reconcile 判定為 ``reconcile`` 且**不變式為空**時才覆寫成 publish，
         並把**步驟 1 在鎖內實際查核過的那一組** ``reconciliation_required`` build
         轉 ``superseded``（以 ``build_id`` 列舉，不是場次級條件——見 R2-001），
         同一組由 ``resolved_builds`` 回傳。
    ⚠️ 不變式違反永遠勝出：違反時 rec 已被強制為 ``reconcile``，此處**不覆寫**，
    且閘門會再拒一次。

    預設路徑另有 #383 官方改值接受閘門（:func:`official_revision_gate`）：只在 reconcile()
    與受控接受都判 reconcile 時評估，六條全過才 publish，並收掉鎖內讀到的待收尾 build。
    閘門拒收過的等價 build 不走 noop 短路而是重評（只讀不寫，見 :func:`_official_gate_reevaluable`）。
    """
    # ⭐ R2-001：**任何判定或讀取之前**先鎖住這一場。正常與接受路徑都必經這一行，
    # 於是同場的兩個 build 交易不可能越過彼此。位置是承重的——鎖必須早於
    # `outstanding_reconciliations`（接受判定的輸入）與 `_fetch_events`（來源讀取），
    # 否則判定與重建仍建立在鎖外看到的快照上，窗只是變窄而沒有關掉。
    lock_game_for_build(cur, year, kind, game)

    outstanding_count: int | None = None
    # 鎖內實際受審的 build 集合。收尾只准動這一組（見下方 accept 收尾），於是即使有
    # 不走這把鎖的寫入端（手打原生 SQL）新增了列，也不會被順手 supersede 掉。
    reviewed_build_ids: list[str] = []
    if accept_reconciliation:
        # ⭐ 閘門的**輸入**必須在寫入原語內自己取得，不能靠 wrapper 餵。
        # iteration 1 查核以兩個密封 cursor 實證：首道閘門只傳 year/kind/game
        # （`outstanding_builds=None` ＝ 明示略過該檢查）、歷史 invariant 只在 wrapper 查，
        # 於是直接 `build_game(..., accept_reconciliation=True)` 可在 0 筆待收尾時寫入，
        # 也可完全不讀歷史 invariant 就 accept_publish。閘門邏輯是對的，位置錯了——
        # 那正是 `cpbl_standings._parse_history_table`「擋 CLI 擋不住 import 呼叫端」
        # 的同一個形狀，只是把 CLI 換成 wrapper。
        # 這兩個 SELECT 刻意放在 `_fetch_events` 之前：讀無副作用，而它們的結果決定
        # 要不要往下走到第一個寫入（`upsert_source_revision`）。
        outstanding_count, reviewed_build_ids = _accept_precheck(cur, year, kind, game)
    taxonomy = taxonomy or load_taxonomy()
    events = _fetch_events(cur, year, kind, game)
    if not events:
        return GameBuildResult(year, kind, game, None, "skip_no_events", None)
    pitches = _fetch_pitches(cur, year, kind, game)
    game_has_tracking = len(pitches) > 0

    ll_sha, ll_rows, ll_max = _livelog_manifest(events)
    if accept_reconciliation:
        _require_accept_pins(
            cur, year, kind, game, events=events, pitches=pitches, ll_sha=ll_sha,
            ll_rows=ll_rows, ll_max=ll_max, taxonomy=taxonomy,
            reviewed_build_ids=reviewed_build_ids,
        )
    livelog_rev, tracking_rev = _upsert_source_revisions(
        cur, year, kind, game, ll_sha=ll_sha, ll_rows=ll_rows, ll_max=ll_max,
        pitches=pitches, game_has_tracking=game_has_tracking,
    )

    # 接受路徑必須跳過等價短路：待收尾的 reconciliation build 正是「同 livelog_rev、
    # 同 builder、同 taxonomy」的那一筆，不跳過就會 noop，門開了也永遠收不掉（機制事實 F）。
    existing = None if accept_reconciliation else _existing_equivalent_build(
        cur, year=year, kind=kind, game=game, livelog_rev=livelog_rev, tracking_rev=tracking_rev
    )
    # #383：官方改值閘門拒收過的等價 reconciliation build 要重評（見 _official_gate_reevaluable）。
    reevaluate = _official_gate_reevaluable(existing)
    if existing and not reevaluate:  # 同一來源重跑 → 完全相同，冪等 no-op（含不一致狀態的自癒修復）
        return _noop_same_source(cur, year, kind, game, existing=existing, livelog_rev=livelog_rev)

    pas = plate_appearances(year, kind, game, events, taxonomy)
    plan = plan_pitch_mappings(pas, pitches)
    assign_tracking_availability(pas, plan, game_has_tracking)

    published_meta, published, rec = _reconcile_against_published(
        cur, year, kind, game, pas=pas, livelog_rev=livelog_rev, taxonomy=taxonomy)

    # 不變式 fail closed：任一半局出局 PA > 3 → 整場不 publish、保留舊 published 供稽核。
    # **必須在 reconciliation 標記之前評估**：不變式看的是分類結果本身，若先套用
    # reconciliation 會把 ready 改成 reconciliation_required，使不變式看不到違反而靜默放行。
    violations, rec, demote_published = _enforce_invariants(
        year, kind, game, pas=pas, rec=rec, published_meta=published_meta, livelog_rev=livelog_rev)
    # #357 結束標記還原（型態受控接受）：同樣在不變式區塊之後，違反時謂詞直接回 None。
    # 接受路徑（accept_reconciliation）有自己的清單閘門，不混用。
    # #357 WP2 第 5 項：黃金值清單內的 20 場只走逐場判定，其餘走型態謂詞（見 controlled_restoration）。
    restored, rec = _accept_shape_restoration(
        year, kind, game, pas=pas, published=published, events=events, rec=rec,
        violations=violations, accept_reconciliation=accept_reconciliation)
    # 受控接受：**必須在不變式區塊之後**——違反時 rec 已被強制為 reconcile，
    # 此處的閘門帶著剛算出的 violations 再拒一次，接受清單覆寫不了它。
    # ⚠️ 三個輸入全帶：`violations` 是本次重算的（歷史的已在函式開頭那道擋過），
    # `outstanding_count` 沿用開頭同一交易內查到的值——第二道是完整複查，不是半道。
    accepted, rec = _accept_listed_reconciliation(
        year, kind, game, rec=rec, violations=violations, outstanding_count=outstanding_count,
        accept_reconciliation=accept_reconciliation)

    # #383 官方改值接受閘門：只在 reconcile()、受控接受（型態／黃金值）都判 reconcile、且非
    # 人工清單路徑時評估；不變式違反時條件 1 必拒（rec 已被強制 reconcile）。
    official, official_resolve, rec = _evaluate_official_revision(
        cur, year, kind, game, pas=pas, events=events, rec=rec, taxonomy=taxonomy,
        violations=violations, published_meta=published_meta, published=published, ll_sha=ll_sha,
        restored=restored, accept_reconciliation=accept_reconciliation)
    if reevaluate and rec.action != "publish":
        # 重評仍拒收：不寫新 build（等價的拒收 build 已在），只回報本次重評結果。
        return GameBuildResult(
            year, kind, game, str(existing["build_id"]), "noop", existing["state"],
            summary={"official_revision": official, "official_reevaluated": True},
        )

    apply_reconciliation_states(pas, rec)

    build_id = str(uuid.uuid4())
    summary = _build_summary(
        pas=pas, plan=plan, taxonomy=taxonomy, rec=rec, accepted=accepted,
        reviewed_build_ids=reviewed_build_ids, restored=restored, official=official,
        violations=violations, demote_published=demote_published)
    _insert_build(cur, build_id, year, kind, game, livelog_rev=livelog_rev,
                  tracking_rev=tracking_rev, taxonomy=taxonomy, summary=summary)

    _write_pas(cur, build_id, pas, plan, tracking_rev)

    build_state = _finalize_build_state(
        cur, build_id, year, kind, game, rec=rec, accepted=accepted,
        reviewed_build_ids=reviewed_build_ids, official_resolve=official_resolve,
        demote_published=demote_published, livelog_rev=livelog_rev)

    # action 自描述：published 視圖看不出「乾淨等價」與「受控接受」的差別，回傳值要看得出。
    return GameBuildResult(
        year, kind, game, build_id,
        "accept_publish" if accepted else ("shape_publish" if restored else (
            "official_publish" if official and official["accepted"] else rec.action)),
        build_state, summary, resolved_builds=reviewed_build_ids if accepted else [],
    )


def _write_pas(
    cur: Any, build_id: str, pas: list[PlateAppearance], plan: PitchPlan, tracking_rev: int | None
) -> None:
    """寫入 PA、成員事件與逐球映射（每 PA 一 INSERT RETURNING 取代理鍵）。"""
    pa_row_ids: list[int] = []
    for pa in pas:
        cur.execute(
            """
            INSERT INTO cpbl.game_plate_appearances
                (pa_id, build_id, year, kind_code, game_sno, pa_index, start_event_no,
                 end_event_no, event_order_version, hitter_acnt, end_hitter_acnt,
                 start_pitcher_acnt,
                 end_pitcher_acnt, pre_state, post_state, result_action, outcome_family,
                 state, tracking_availability, reconciliation_reason)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s)
            RETURNING pa_row_id
            """,
            (str(pa.pa_id), build_id, pa.year, pa.kind_code, pa.game_sno, pa.pa_index,
             pa.start_event_no, pa.end_event_no, EVENT_ORDER_VERSION, pa.hitter_acnt,
             pa.end_hitter_acnt, pa.start_pitcher_acnt, pa.end_pitcher_acnt,
             json.dumps(pa.pre_state, ensure_ascii=False),
             json.dumps(pa.post_state, ensure_ascii=False),
             pa.result_action, pa.outcome_family, pa.state, pa.tracking_availability,
             pa.reconciliation_reason),
        )
        pa_row_ids.append(int(cur.fetchone()["pa_row_id"]))

    # 成員事件
    event_rows = [
        (pa_row_ids[i], str(pa.pa_id), pa.year, pa.kind_code, pa.game_sno,
         m.event_no, m.event_position, m.fingerprint)
        for i, pa in enumerate(pas) for m in pa.members
    ]
    if event_rows:
        cur.executemany(
            """
            INSERT INTO cpbl.game_pa_events
                (pa_row_id, pa_id, year, kind_code, game_sno, event_no, event_position,
                 event_fingerprint)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            event_rows,
        )

    # 逐球映射（需 tracking_rev；plan 的 pa_index 對齊 pas list 索引）
    if plan.mappings and tracking_rev is not None:
        map_rows = [
            (pa_row_ids[m.pa_index], str(pas[m.pa_index].pa_id), build_id, tracking_rev,
             pas[m.pa_index].year, pas[m.pa_index].kind_code, pas[m.pa_index].game_sno,
             m.pitcher_acnt, m.pitch_cnt, m.pitch_position, m.mapping_state, m.mapping_reason)
            for m in plan.mappings
        ]
        cur.executemany(
            """
            INSERT INTO cpbl.game_pa_pitch_mappings
                (pa_row_id, pa_id, build_id, source_revision_id, year, kind_code, game_sno,
                 pitcher_acnt, pitch_cnt, pitch_position, mapping_state, mapping_reason)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            map_rows,
        )


def outstanding_reconciliations(cur: Any, year: int, kind: str, game: int) -> list[dict[str, Any]]:
    """該場**未收尾**的 reconciliation_required build（唯讀），連 invariant 一併取出。"""
    cur.execute(
        """
        SELECT build_id, livelog_revision_id, built_at,
               COALESCE(validation_summary->'invariant_violations', '[]'::jsonb)
                   AS invariant_violations
        FROM cpbl.game_recap_builds
        WHERE year=%s AND kind_code=%s AND game_sno=%s AND state='reconciliation_required'
        ORDER BY built_at
        """,
        (year, kind, game),
    )
    return [dict(r) for r in cur.fetchall()]


def accept_reconciliation(year: int, kind: str, game: int) -> dict[str, Any]:
    """收尾單場 ``reconciliation_required``：受控接受 → 重建並 republish（Q2／Q6）。

    交易邊界由本函式持有：**任何閘門拒絕都不留下寫入**（閘門在 :func:`build_game`
    的第一個寫入之前就拒；拒絕與 build 期間的任何例外一律 rollback）。成功時回傳一律帶
    ``downstream_stale``——Q4 要求接受路徑**不得靜默完成**，否則就是用同一個方式製造
    本缺陷的上層版本。

    ⚠️ **閘門刻意不在這裡複製一份**：本函式只是 CLI 的便利外殼，把閘門放在這裡等於
    只擋走這條路的人（iteration 1 查核實證：直接 import `build_game` 可全部繞過）。
    唯一權威在寫入原語內。``resolved_builds`` 同理**由 :func:`build_game` 回傳**，
    本函式不自己查一次：wrapper 的查詢發生在**取得該場 advisory lock 之前**，回報的集合
    可能與鎖內實際收尾的那一組不同——兩份查詢會漂移，一份不會（R2-001）。
    """
    from psycopg.rows import dict_row

    from cpbl.db import conn

    with conn() as c:
        cur = c.cursor(row_factory=dict_row)

        try:
            res = build_game(cur, year, kind, game, accept_reconciliation=True)
        except Exception:
            c.rollback()
            raise
        if res.build_state != "published":
            c.rollback()
            raise ReconciliationAcceptRejected(
                year, kind, game,
                [f"build_did_not_publish: action={res.action} state={res.build_state}"],
            )
        stale = downstream_staleness(cur, year, kind)
        c.commit()

    log.warning(
        "接受後下游物化表已過期（接受路徑不重算；當季 A 的 RE24 由下一次每日鏈重建"
        "（#222），歷史年度與 run_expectancy 未接上、另外評估）：%s",
        [f"{s['table']}@{s['scope']}({s['rows_for_scope']} 列)" for s in stale],
    )
    return {
        "game": f"{year}/{kind}/{game}",
        "build_id": res.build_id,
        "action": res.action,
        "build_state": res.build_state,
        "resolved_builds": res.resolved_builds,
        "reconcile": res.summary.get("reconcile", {}),
        "box_pa": res.summary.get("box_pa"),
        "downstream_stale": stale,
    }


# ===========================================================================
# backfill 編排（可續跑：逐場 commit + 冪等 no-op skip）＋ QA 聚合
# ===========================================================================
def _list_games(
    cur: Any, from_year: int, to_year: int, kinds: list[str],
    only_games: list[tuple[int, str, int]] | None,
) -> list[tuple[int, str, int]]:
    if only_games:
        return list(only_games)
    cur.execute(
        """
        SELECT DISTINCT year, kind_code, game_sno
        FROM cpbl.game_livelog
        WHERE year BETWEEN %s AND %s AND kind_code = ANY(%s)
        ORDER BY year, kind_code, game_sno
        """,
        (from_year, to_year, kinds),
    )
    return [(r["year"], r["kind_code"], r["game_sno"]) for r in cur.fetchall()]


def build_scope(
    from_year: int, to_year: int, kinds: list[str], *,
    only_games: list[tuple[int, str, int]] | None = None, log_every: int = 200,
) -> dict[str, Any]:
    """回填/重建整個範圍。逐場 commit → 可續跑（crash 後重跑冪等 skip 已完成場）。"""
    from psycopg.rows import dict_row

    from cpbl.db import conn

    taxonomy = load_taxonomy()
    action_counts: Counter = Counter()
    state_counts: Counter = Counter()
    errors: list[dict[str, Any]] = []
    with conn() as c:
        cur = c.cursor(row_factory=dict_row)
        games = _list_games(cur, from_year, to_year, kinds, only_games)
        total = len(games)
        log.info("build_scope: %d games in %s..%s kinds=%s", total, from_year, to_year, kinds)
        for i, (year, kind, game) in enumerate(games):
            try:
                res = build_game(cur, year, kind, game, taxonomy=taxonomy)
                c.commit()
                action_counts[res.action] += 1
                if res.build_state:
                    state_counts[res.build_state] += 1
            except Exception as exc:  # noqa: BLE001 — 單場失敗不阻斷回填；記錄後續跑
                c.rollback()
                errors.append({"game": f"{year}/{kind}/{game}", "error": str(exc)[:300]})
                log.exception("build_game failed for %s/%s/%s", year, kind, game)
            if (i + 1) % log_every == 0:
                log.info("… %d/%d games processed", i + 1, total)
    return {
        "games": total,
        "actions": dict(action_counts),
        "build_states": dict(state_counts),
        "errors": errors,
    }


def collect_qa(from_year: int, to_year: int, kinds: list[str]) -> list[dict[str, Any]]:
    """由 published build 的 validation_summary 聚合每 年/賽制/球場 QA 對帳。"""
    from psycopg.rows import dict_row

    from cpbl.db import conn

    with conn() as c:
        c.execute("SET TRANSACTION READ ONLY")
        cur = c.cursor(row_factory=dict_row)
        cur.execute(
            """
            SELECT b.year, b.kind_code, g.venue,
                   count(*) AS games,
                   sum((b.validation_summary->>'box_pa')::int) AS box_pa,
                   sum((b.validation_summary->>'candidate_pa')::int) AS candidate_pa,
                   sum((b.validation_summary->>'ready')::int) AS ready,
                   sum((b.validation_summary->>'unreliable')::int) AS unreliable,
                   sum((b.validation_summary->>'truncated')::int) AS truncated,
                   sum((b.validation_summary->>'non_pa')::int) AS non_pa,
                   sum((b.validation_summary->>'mapped_pitches')::int) AS mapped_pitch,
                   sum((b.validation_summary->>'failed_pitches')::int) AS failed_pitch,
                   sum((b.validation_summary->>'orphan_pitches')::int) AS orphan_pitch
            FROM cpbl.game_recap_builds b
            LEFT JOIN (SELECT year, kind_code, game_sno, max(venue) AS venue
                       FROM cpbl.games GROUP BY 1, 2, 3) g USING (year, kind_code, game_sno)
            WHERE b.state = 'published'
              AND b.year BETWEEN %s AND %s AND b.kind_code = ANY(%s)
            GROUP BY b.year, b.kind_code, g.venue
            ORDER BY b.year, b.kind_code, g.venue
            """,
            (from_year, to_year, kinds),
        )
        return [dict(r) for r in cur.fetchall()]
