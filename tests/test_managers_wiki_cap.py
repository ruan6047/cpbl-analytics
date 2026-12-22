"""#476：維基總教練爬蟲只收 2025 以前。2026 起的戰績由站方逐場算，維基列再帶 2026 就會重複計算。"""

from __future__ import annotations

from cpbl.ingest.cpbl_managers import _parse_managers

_HTML = """<table><tr><th>球季</th><th>總教練</th><th>出賽</th><th>勝</th><th>敗</th><th>和</th></tr>
<tr><td>2024年</td><td rowspan="3">葉君璋</td><td>120</td><td>60</td><td>58</td><td>2</td></tr>
<tr><td>2025年</td><td>120</td><td>61</td><td>59</td><td>0</td></tr>
<tr><td>2026年</td><td>120</td><td>67</td><td>53</td><td>0</td></tr>
<tr><td>2026年</td><td>後藤光尊</td><td>120</td><td>59</td><td>61</td><td>0</td></tr></table>"""


def test_wiki_rows_stop_at_2025():
    rows = _parse_managers(_HTML)

    assert [(r["name"], r["from_year"], r["to_year"], r["g"], r["w"], r["l"], r["t"]) for r in rows] == [
        ("葉君璋", 2024, 2025, 240, 121, 117, 2)]
