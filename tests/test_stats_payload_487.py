"""#487：``cpbl.ingest.stats_payload.stats_json`` 的邊界（真實樣本＋由真實樣本衍生的變體）。

讀取端整合見 ``tests/test_stats_double_gzip_readers_487.py``；本檔只驗共用函式本身的契約：
非 gzip 本體原樣走 ``response.json()``、只多解一層、解不開或仍是 gzip 時拋 ``ValueError`` 子類、
不改動 response。
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import httpx
import pytest

from cpbl.ingest.stats_payload import StatsPayloadDecodeError, stats_json

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "stats_double_gzip_487"
GZIP_HEADERS = {"content-type": "application/json", "content-encoding": "gzip"}
PLAIN_HEADERS = {"content-type": "application/json"}


def _raw(name: str) -> bytes:
    return (FIXTURES / f"{name}.raw.bin").read_bytes()


def _response(body: bytes, headers: dict[str, str]) -> httpx.Response:
    # httpx.Response(content=...) 會依 content-encoding 解碼一次，與實際收線上回應相同。
    return httpx.Response(200, headers=headers, content=body)


@pytest.mark.parametrize("name", ["E1-schedule", "E2-game", "E8-lb-summary"])
def test_real_double_gzip_is_decoded_one_more_layer(name: str) -> None:
    raw = _raw(name)
    response = _response(raw, GZIP_HEADERS)
    assert response.content[:2] == b"\x1f\x8b"  # httpx 只解一層，殘留一層

    assert stats_json(response) == json.loads(gzip.decompress(gzip.decompress(raw)))
    # 不寫回 response：本體仍是 httpx 解碼後的原樣。
    assert response.content == gzip.decompress(raw)


def test_residual_gzip_without_header_is_decoded() -> None:
    # #471 診斷推測的形狀：沒有 content-encoding、本體是一層 gzip。判斷只看魔數，處置相同。
    single = gzip.decompress(_raw("E2-game"))
    response = _response(single, PLAIN_HEADERS)
    assert stats_json(response) == json.loads(gzip.decompress(single))


@pytest.mark.parametrize(("body", "headers"), [
    ((FIXTURES / "E1-schedule-identity.raw.bin").read_bytes(), PLAIN_HEADERS),
    (gzip.decompress(_raw("E2-game")), GZIP_HEADERS),
    (gzip.decompress(gzip.decompress(_raw("E8-lb-summary"))), PLAIN_HEADERS),
    (b"[]", PLAIN_HEADERS),
])
def test_non_gzip_body_matches_response_json(body: bytes, headers: dict[str, str]) -> None:
    assert stats_json(_response(body, headers)) == _response(body, headers).json()


def test_non_gzip_invalid_body_raises_same_as_response_json() -> None:
    body = b"<html>not json</html>"
    with pytest.raises(json.JSONDecodeError) as expected:
        _response(body, PLAIN_HEADERS).json()
    with pytest.raises(json.JSONDecodeError) as actual:
        stats_json(_response(body, PLAIN_HEADERS))
    assert str(actual.value) == str(expected.value)


def test_three_layers_are_not_looped() -> None:
    # httpx 解一層、本函式再解一層後仍是 gzip → 不迴圈，拋 ValueError 子類。
    triple = gzip.compress(_raw("E1-schedule"))
    with pytest.raises(StatsPayloadDecodeError) as error:
        stats_json(_response(triple, GZIP_HEADERS))
    assert isinstance(error.value, ValueError)


def _truncated() -> bytes:
    single = gzip.decompress(_raw("E2-game"))
    return single[: len(single) // 2]


def _bad_crc() -> bytes:
    single = bytearray(gzip.decompress(_raw("E2-game")))
    single[-8] ^= 0xFF  # gzip trailer 的 CRC32
    return bytes(single)


def _bad_deflate() -> bytes:
    single = bytearray(gzip.decompress(_raw("E2-game")))
    single[10:30] = b"\xff" * 20  # 破壞 deflate 資料開頭
    return bytes(single)


@pytest.mark.parametrize("make", [_truncated, _bad_crc, _bad_deflate, lambda: b"\x1f\x8bnot-gzip"])
def test_corrupt_residual_layer_raises_value_error_subclass(make) -> None:
    body = make()
    assert body[:2] == b"\x1f\x8b"
    with pytest.raises(StatsPayloadDecodeError) as error:
        stats_json(_response(body, PLAIN_HEADERS))
    # 既有讀取端以 (httpx.HTTPError, ValueError) 接住壞本體；新例外仍落在同一個分支。
    assert isinstance(error.value, ValueError)
