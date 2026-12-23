"""CLI：一軍例行賽賽前看點發布（#396；不 migrate、不爬蟲）。

    cpbl-pregame-publish

選出 36 小時內、還沒開打的一軍例行賽，組出看點，內容和最新一版不同才新增一版。結果以一行 JSON 印到
stdout；任一場失敗以退出碼 1 結束。``CPBL_PREGAME_PUBLISH=off`` 停用（不讀不寫）。

預定由正式站 VPS timer 在 ``prod_cpbl_api`` 內執行（unit 檔：``ops/vps/cpbl396-*``；安裝另需授權）。
⛔ 本入口沒有時鐘或場次參數：已開打的比賽不能補發，演練只走 ``scripts/pregame_rehearsal.py``。
"""

from __future__ import annotations

import argparse
import json
import logging

from cpbl.ingest._cli import cli_parser
from cpbl.pregame.publisher import run_publish


def _parser() -> argparse.ArgumentParser:
    return cli_parser("cpbl-pregame-publish", __doc__)


def main() -> None:
    _parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
    code, out = run_publish()
    print(json.dumps(out, ensure_ascii=False, sort_keys=True, default=str), flush=True)
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
