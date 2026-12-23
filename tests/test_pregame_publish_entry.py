"""#396 發布入口與 ``ops/vps/cpbl396-*`` unit 的靜態契約（不連 DB、不安裝、不連 VPS）。

``--help`` 零副作用由 ``tests/test_cli_help_guard.py`` 依 pyproject 自動涵蓋。
"""

from __future__ import annotations

import ast
import configparser
import json
import tomllib
from pathlib import Path

import pytest

import cpbl.ingest.run_pregame_publish as cli
from cpbl.pregame import publisher, reader, rules, view

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "ops" / "vps" / "cpbl396-pregame-publish.service"
TIMER = ROOT / "ops" / "vps" / "cpbl396-pregame-publish.timer"


class _UnitParser(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


def _unit(path: Path) -> configparser.ConfigParser:
    parser = _UnitParser(interpolation=None, strict=True)
    parser.read_string(path.read_text(encoding="utf-8"))
    return parser


def test_service_runs_the_declared_entry_inside_the_api_container():
    svc = _unit(SERVICE)["Service"]
    # 容器內的期限先到，主機端的 docker exec 才不會丟下還在跑的寫入者。
    assert (svc["Type"], svc["ExecStart"]) == (
        "oneshot", "/usr/bin/docker exec prod_cpbl_api timeout 240 cpbl-pregame-publish")
    assert int(svc["TimeoutStartSec"]) > 240
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["cpbl-pregame-publish"] == "cpbl.ingest.run_pregame_publish:main"


def test_timer_runs_twice_an_hour_in_taipei_time():
    unit = _unit(TIMER)
    assert unit["Timer"]["OnCalendar"] == "*-*-* *:05,35:00 Asia/Taipei"
    assert unit["Timer"]["Unit"] == SERVICE.name
    assert unit["Install"]["WantedBy"] == "timers.target"


@pytest.mark.parametrize("module", [cli, publisher, reader, rules, view])
def test_nothing_on_the_publish_path_migrates(module):
    names = {n.attr if isinstance(n, ast.Attribute) else n.id if isinstance(n, ast.Name) else n.name
             for n in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8")))
             if isinstance(n, ast.Attribute | ast.Name | ast.alias)}
    assert not any(n.rsplit(".", 1)[-1] == "migrate" for n in names)


@pytest.mark.parametrize(("code", "raises"), [(0, False), (1, True)])
def test_main_prints_one_json_line_and_exits_with_the_result(monkeypatch, capsys, code, raises):
    monkeypatch.setattr(cli, "run_publish", lambda: (code, {"action": "x"}))
    monkeypatch.setattr("sys.argv", ["cpbl-pregame-publish"])
    if raises:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
    else:
        cli.main()
    assert json.loads(capsys.readouterr().out) == {"action": "x"}


def test_entry_has_no_clock_or_game_argument():
    """已開打的比賽不能從正式入口補發：除了 ``--help`` 沒有任何參數。"""
    assert [a.dest for a in cli._parser()._actions] == ["help"]
