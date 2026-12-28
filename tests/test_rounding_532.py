"""#532 成績數字的四捨五入：剛好 5 進位、不受浮點誤差影響，率值算式各頁共用。"""

from __future__ import annotations

import pytest

from cpbl.api.helpers import batting_rates, pitching_rates
from cpbl.rounding import round_half_up


def _exact(num: int, den: int, ndigits: int) -> float:
    """整數算法：不經過浮點除法的四捨五入。"""
    scale = 10 ** ndigits
    return (2 * num * scale + den) // (2 * den) / scale


def test_exact_fives_round_up():
    assert round_half_up(5 / 16, 3) == 0.313       # 內建 round 取偶數得 .312
    assert round_half_up(4.725, 2) == 4.73         # 二進位略小於 4.725，內建 round 得 4.72
    assert round_half_up(100.5) == 101
    assert isinstance(round_half_up(100.5), int)


def test_other_values_none_and_negatives():
    assert round_half_up(1.2349, 2) == 1.23
    assert round_half_up(0.0, 3) == 0.0
    assert round_half_up(-0.125, 2) == -0.13
    assert round_half_up(None, 2) is None
    assert round_half_up(None) is None


def test_matches_integer_arithmetic_for_every_rate_in_range():
    for outs in range(1, 400):
        ip = outs // 3 + outs % 3 / 3
        for er in range(0, 60):
            assert round_half_up(er * 9 / ip, 2) == _exact(27 * er, outs, 2), (er, outs)
            assert round_half_up(er / ip, 2) == _exact(3 * er, outs, 2), (er, outs)
    for ab in range(1, 400):
        for h in range(ab + 1):
            assert round_half_up(h / ab, 3) == _exact(h, ab, 3), (h, ab)


def test_batting_rates_ops_is_the_sum_of_rounded_rates():
    r = batting_rates({"ab": 16, "h": 5, "bb": 1, "hbp": 0, "sf": 0, "tb": 7})
    assert r == {"avg": 0.313, "obp": 0.353, "slg": 0.438, "ops": 0.791}
    assert round_half_up(6 / 17 + 7 / 16, 3) == 0.79   # 先相加再捨入會不同


def test_batting_rates_without_at_bats():
    """只有保送、沒有打數：打擊率、長打率、OPS 都沒有值，不是 .000。"""
    assert batting_rates({"ab": 0, "h": 0, "bb": 1, "hbp": 0, "sf": 0, "tb": 0}) == {
        "avg": None, "obp": 1.0, "slg": None, "ops": None}
    assert batting_rates({"ab": None}) == {"avg": None, "obp": None, "slg": None, "ops": None}


@pytest.mark.parametrize(("ip", "er", "era"), [(40, 21, 4.73), (5 + 1 / 3, 2, 3.38), (0, 0, None), (None, 1, None)])
def test_pitching_rates_era(ip, er, era):
    assert pitching_rates({"er": er, "h": 0, "bb": 0, "so": 0}, ip)["era"] == era


def test_pitching_rates_all_fields():
    assert pitching_rates({"er": 2, "h": 5, "bb": 1, "so": 7}, 5 + 1 / 3) == {"era": 3.38, "whip": 1.13, "k9": 11.81}
