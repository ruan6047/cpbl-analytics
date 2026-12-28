"""球員姓名的官網登錄標記。

官網在部分姓名前面加「#」「*」「◎」「＃」表示登錄身分，爬蟲照原樣存；二軍逐球紀錄的文字裡，
每個姓名前面也有。這些不是姓名的一部分，讀出來給人看之前要去掉。
⛔ 不能靠比對球員主檔換掉姓名：真的改過名的人會被改到（曾用名要保留）。
"""

from __future__ import annotations

import re
from typing import LiteralString, overload

_MARKS = "*＊#＃◎●○◇"
_MARK = re.compile(rf"[{_MARKS}]+(?=\w)")


@overload
def clean_name(text: str) -> str: ...
@overload
def clean_name(text: None) -> None: ...
@overload
def clean_name(text: str | None) -> str | None: ...
def clean_name(text: str | None) -> str | None:
    """去掉姓名前面的登錄標記；也可以傳含姓名的敘述（逐球紀錄文字）。"""
    return _MARK.sub("", text) if text else text


def clean_name_sql(expr: LiteralString) -> LiteralString:
    """同 :func:`clean_name` 的 SQL 版，給要在 SQL 裡用姓名搜尋或排序的查詢；只處理開頭的標記。"""
    return f"regexp_replace({expr}, '^[{_MARKS}]+', '')"
