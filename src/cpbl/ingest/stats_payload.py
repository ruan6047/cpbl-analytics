"""stats.cpbl.com.tw JSON 回應解碼：容忍 httpx 解碼後仍殘留的一層 gzip（#487）。

為何存在：2026-12 起 stats.cpbl.com.tw 回 ``content-encoding: gzip``，但本體是**兩層** gzip
（8 個端點實測皆同，樣本見 ``tests/fixtures/stats_double_gzip_487/``）。httpx 依標頭只解一層，
``Response.json()``（= ``json.loads(response.content)``）會在第 2 個位元組 ``0x8b`` 拋
``UnicodeDecodeError``，live worker、進階數據、逐球等讀取端全部讀不到。

刻意的設計（改之前先讀）：

* **只看 httpx 解碼後本體的 gzip 魔數 ``1f 8b``，不看標頭**：觀測到的「有標頭、兩層」與推測的
  「沒標頭、一層」都是「有一層 gzip 沒被 httpx 吃掉」，處置相同。正常 JSON 以 ``{``／``[`` 開頭，
  不會誤觸。
* **本體不是 gzip 開頭就原樣走 ``response.json()``**：一般單層 gzip 與未壓縮回應的行為逐位元不變。
* **只多解一層、不迴圈**：解完仍是 gzip 開頭，或解壓失敗，一律拋 :class:`StatsPayloadDecodeError`
  （``ValueError`` 子類），讓各讀取端既有的 ``except (httpx.HTTPError, ValueError)`` 等處置與修正前
  遇到壞本體時相同；⛔ 不新增吞例外的路徑。
* **不另設解壓大小上限**：與 httpx 第一層一致（第一層本來就無上限，另訂數值沒有證據依據）。
* **不寫回 response、不記錄 payload 內容**；多解一層只記 debug（live 期間 12 秒一輪，warning 會洗版）。
* ⛔ 這裡不做任何來源信任判斷：``_trusted_stats_response`` 等檢查仍由各讀取端照原順序執行。
"""

from __future__ import annotations

import gzip
import json
import logging
import zlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # 執行期不 import httpx：postseason_evening 的 quiet 路徑刻意不載入 httpx。
    import httpx

log = logging.getLogger("cpbl.stats_payload")

_GZIP_MAGIC = b"\x1f\x8b"


class StatsPayloadDecodeError(ValueError):
    """殘留的 gzip 層解不開，或多解一層後仍是 gzip。"""


def stats_json(response: httpx.Response) -> Any:
    """取代 stats 讀取端的 ``response.json()``；本體殘留一層 gzip 時多解一層再解析 JSON。"""
    body = response.content
    if body[:2] != _GZIP_MAGIC:
        return response.json()
    try:
        inner = gzip.decompress(body)
    except (OSError, EOFError, zlib.error) as error:
        raise StatsPayloadDecodeError(
            f"stats 回應殘留的 gzip 層解壓失敗（{type(error).__name__}）") from error
    if inner[:2] == _GZIP_MAGIC:
        raise StatsPayloadDecodeError("stats 回應多解一層後仍是 gzip；只容忍一層殘留，不再迴圈解壓")
    log.debug("stats 回應殘留一層 gzip，已多解一層（%d → %d bytes）", len(body), len(inner))
    return json.loads(inner)
