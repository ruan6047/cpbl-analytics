"""#487：stats.cpbl.com.tw 讀取端遇「雙重 gzip」真實回應仍能取出正確內容。

2026-12 起 stats.cpbl.com.tw 回 ``content-encoding: gzip``，但本體是兩層 gzip；httpx 依標頭只解一層，
各讀取端原本的 ``response.json()`` 會在第 2 個位元組 ``0x8b`` 拋 ``UnicodeDecodeError``。

測試資料是 ``tests/fixtures/stats_double_gzip_487/`` 的真實線上位元組（來源與 sha256 見 ``manifest.json``），
經 ``httpx.MockTransport`` 以原標頭送進讀取端，不連網、不連 DB。每個讀取端各跑三種形狀：

* ``double_gzip``：真實雙重 gzip 本體＋``content-encoding: gzip``（缺陷樣本；修正前必紅）。
* ``single_gzip``：同一樣本解掉一層後的單層 gzip＋``content-encoding: gzip``（一般 gzip 控制組）。
* ``uncompressed``：未壓縮 JSON、無 ``content-encoding``（schedule 用規劃階段明示 identity 取得的真實本體）。

三種形狀的預期結果都是「兩層解完再 ``json.loads``」的同一份內容；控制組在修正前後都應通過。
本檔刻意不 import 新增的共用解碼模組，讓它在未修正的 base 上能被收集並因預期原因失敗。
"""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from cpbl.ingest import (
    cpbl_advanced,
    cpbl_live_game,
    cpbl_pitch_tracking,
    game_tm_shadow,
    postseason_evening,
)
from cpbl.ingest.live_game_worker import StatsLiveSource

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "stats_double_gzip_487"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
ENCODINGS = ("double_gzip", "single_gzip", "uncompressed")
STATS_HOST = "stats.cpbl.com.tw"


def _raw(name: str) -> bytes:
    return (FIXTURES / f"{name}.raw.bin").read_bytes()


def _expected(name: str) -> Any:
    return json.loads(gzip.decompress(gzip.decompress(_raw(name))))


def _wire(name: str, encoding: str) -> tuple[bytes, dict[str, str]]:
    raw = _raw(name)
    if encoding == "double_gzip":
        return raw, {"content-type": "application/json", "content-encoding": "gzip"}
    if encoding == "single_gzip":
        return gzip.decompress(raw), {"content-type": "application/json", "content-encoding": "gzip"}
    if name == "E1-schedule":
        return (FIXTURES / "E1-schedule-identity.raw.bin").read_bytes(), {"content-type": "application/json"}
    return gzip.decompress(gzip.decompress(raw)), {"content-type": "application/json"}


def _transport(name: str, encoding: str, seen: list[httpx.Request]) -> httpx.MockTransport:
    body, headers = _wire(name, encoding)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers=headers, content=body)

    return httpx.MockTransport(handler)


def _only_stats_request(seen: list[httpx.Request], path: str) -> None:
    assert len(seen) == 1
    assert seen[0].url.host == STATS_HOST
    assert seen[0].url.path == path


def test_fixtures_are_the_recorded_real_bytes() -> None:
    for sample in MANIFEST["samples"]:
        body = (FIXTURES / sample["file"]).read_bytes()
        assert hashlib.sha256(body).hexdigest() == sample["sha256"], sample["file"]
        if sample["gzip_layers"] == 2:
            once = gzip.decompress(body)
            assert body[:2] == b"\x1f\x8b" and once[:2] == b"\x1f\x8b", sample["file"]
            assert gzip.decompress(once)[:1] == b"{", sample["file"]
        else:
            assert body[:1] == b"{", sample["file"]
    # 未壓縮控制組與雙重 gzip 樣本解完是同一份 schedule 內容。
    assert json.loads((FIXTURES / "E1-schedule-identity.raw.bin").read_bytes()) == _expected("E1-schedule")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_live_worker_fetch_schedule(encoding: str) -> None:
    seen: list[httpx.Request] = []
    observed: list[Any] = []
    trusted: list[Any] = []
    source = StatsLiveSource(client=httpx.Client(transport=_transport("E1-schedule", encoding, seen)))
    source.payload_observer = lambda kind, year, month, payload: observed.append(payload)
    source.trusted_schedule_observer = lambda kind, year, month, payload: trusted.append(payload)
    try:
        games = source.fetch_schedule(2026, 12)
    finally:
        source.close()

    expected = _expected("E1-schedule")
    assert games == expected["Data"]["Games"]
    assert observed == [expected]
    # 信任檢查照舊：真實 stats URL、無轉址 → 信任回呼收到同一份解碼後內容。
    assert trusted == [expected]
    _only_stats_request(seen, "/api/proxy/v1/games/schedule")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_live_worker_fetch_game(encoding: str) -> None:
    seen: list[httpx.Request] = []
    trusted: list[tuple[str, dict]] = []
    source = StatsLiveSource(client=httpx.Client(transport=_transport("E2-game", encoding, seen)))
    source.trusted_game_observer = lambda game_id, game: trusted.append((game_id, game))
    try:
        game = source.fetch_game("2026-A-226")
    finally:
        source.close()

    expected = _expected("E2-game")["Data"]["Game"]
    assert game == expected
    assert game["GameId"] == "2026-A-226"
    assert trusted == [("2026-A-226", expected)]
    _only_stats_request(seen, "/api/proxy/v1/games/2026-A-226")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_advanced_leaderboard_rows(encoding: str) -> None:
    seen: list[httpx.Request] = []
    with httpx.Client(transport=_transport("E4-lb-pr-table", encoding, seen)) as client:
        rows = cpbl_advanced._leaderboard_rows(
            client, "pr-table", {"searchType": "pitcher", "gameKind": "A", "year": "2026"})

    expected = _expected("E4-lb-pr-table")["Data"]["Leaderboard"]
    assert rows == expected
    assert len(rows) > 0
    _only_stats_request(seen, "/api/proxy/v1/leaderboards/pr-table")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_advanced_summary_dict(encoding: str) -> None:
    seen: list[httpx.Request] = []
    with httpx.Client(transport=_transport("E8-lb-summary", encoding, seen)) as client:
        summary = cpbl_advanced._summary_dict(client, "A", 2026)

    expected = _expected("E8-lb-summary")["Data"]["Leaderboard"]
    assert summary == expected
    assert len(summary) > 0
    _only_stats_request(seen, "/api/proxy/v1/leaderboards/summary")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_pitch_tracking_fetch_logs(encoding: str) -> None:
    seen: list[httpx.Request] = []
    with httpx.Client(transport=_transport("E3-players-logs", encoding, seen)) as client:
        logs = cpbl_pitch_tracking._fetch_logs(client, "0000006507", 2026, "A")

    expected = _expected("E3-players-logs")["Data"]["Logs"]
    assert logs == expected
    assert len(logs) > 0
    _only_stats_request(seen, "/api/proxy/v1/players/logs")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_pitch_tracking_fetch_game(encoding: str) -> None:
    seen: list[httpx.Request] = []
    with httpx.Client(transport=_transport("E2-game", encoding, seen)) as client:
        game = cpbl_pitch_tracking._fetch_game(client, 2026, "A", 226)

    assert game == _expected("E2-game")["Data"]["Game"]
    _only_stats_request(seen, "/api/proxy/v1/games/2026-A-226")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_live_game_cli_fetch_game(encoding: str, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    transport = _transport("E2-game", encoding, seen)
    real_client = httpx.Client

    def fake_get(url: str, *, headers: dict | None = None, timeout: float | None = None,
                 follow_redirects: bool = False) -> httpx.Response:
        with real_client(transport=transport, headers=headers, timeout=timeout,
                         follow_redirects=follow_redirects) as client:
            return client.get(url)

    # cpbl_live_game.fetch_game 走模組層 httpx.get；只在本測試期間換成 MockTransport。
    monkeypatch.setattr(cpbl_live_game.httpx, "get", fake_get)
    data = cpbl_live_game.fetch_game(2026, "A", 226)

    assert data == _expected("E2-game")["Data"]
    _only_stats_request(seen, "/api/proxy/v1/games/2026-A-226")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_game_tm_shadow_fetch_schedule_month(encoding: str) -> None:
    seen: list[httpx.Request] = []
    with httpx.Client(transport=_transport("E1-schedule", encoding, seen)) as client:
        games = game_tm_shadow.fetch_schedule_month(client, 2026, "A", 12)

    assert games == _expected("E1-schedule")["Data"]["Games"]
    _only_stats_request(seen, "/api/proxy/v1/games/schedule")


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_postseason_evening_httpx_fetch(encoding: str, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    transport = _transport("E1-schedule", encoding, seen)
    real_client = httpx.Client

    # _httpx_fetch 在函式內建 client；只在本測試期間注入 MockTransport，其餘參數照原樣。
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=transport, **kwargs))
    fetch = postseason_evening._httpx_fetch(10.0)
    payload = fetch("/api/proxy/v1/games/schedule", {"kindCode": "A", "year": "2026", "month": "12"})

    assert payload == _expected("E1-schedule")
    _only_stats_request(seen, "/api/proxy/v1/games/schedule")
