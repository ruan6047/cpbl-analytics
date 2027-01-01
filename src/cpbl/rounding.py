"""成績數字的四捨五入（剛好 5 進位）。

⛔ 成績率值不要用內建 ``round``：它遇到剛好 5 時取偶數（5/16＝.3125 → .312，官方是 .313），
而且 4.725 這類值在二進位裡略小於 5，會被捨去。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import overload


@overload
def round_half_up(x: None, ndigits: int | None = None) -> None: ...
@overload
def round_half_up(x: float, ndigits: None = None) -> int: ...
@overload
def round_half_up(x: float, ndigits: int) -> float: ...
def round_half_up(x: float | None, ndigits: int | None = None) -> float | int | None:
    """四捨五入到 ``ndigits`` 位；不給位數回整數；None 回 None。

    先收斂到小數 10 位去掉浮點誤差。成績的分母（出局數、打數、打席）遠小於兩萬，不剛好是 5 的值
    離 5 至少 2.5e-7，不會被這一步推過去。
    """
    if x is None:
        return None
    exact = Decimal(repr(round(float(x), 10)))
    if ndigits is None:
        return int(exact.quantize(Decimal(1), ROUND_HALF_UP))
    return float(exact.quantize(Decimal(1).scaleb(-ndigits), ROUND_HALF_UP))
