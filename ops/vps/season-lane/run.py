"""Root launcher for the held VPS season pipeline candidate."""

import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path("/var/lib/cpbl393-scoped-publish")
BASE = ROOT / "lane-478"
# 容器環境檔（含連線設定）沿用原目錄那一份：只讀、不複製，機密只留一處。
ENV_FILE = ROOT / "weekly-pitches-vps" / "weekly-pitches.env"
TZ = ZoneInfo("Asia/Taipei")
# 啟用檔名帶年份、內容的 year 也要相符：只有「台北今年」核准的檔能啟動，舊年度的檔留在原地也無效。
IDENTITY = {"weekly": ("weekly-pitches-vps-{year}-writer-go","approved.json","vps-season-weekly"),
            "daily": ("daily-pitches-vps-{year}-writer-go","daily-approved.json","vps-season-daily")}


def sealed(path, mode, group):
    s = path.lstat()
    if (not stat.S_ISREG(s.st_mode) or path.resolve()!=path or s.st_uid!=0 or s.st_gid!=group
            or stat.S_IMODE(s.st_mode)!=mode or s.st_nlink!=1 or not 0<s.st_size<=8192):
        raise ValueError("season_authority_metadata")
    return path.read_bytes()


def launch(lane):
    if os.getuid()!=0 or lane not in (*IDENTITY,"box"):
        raise ValueError("season_actor")
    year=datetime.now(TZ).year
    if lane=="box":
        gate=ROOT/f"enabled/www-box-{year}-writer-go"
        if not os.path.lexists(gate):
            return {"lane":lane,"state":"held_no_policy"}
        if json.loads(sealed(gate,0o600,0))!={"version":1,"scope":"vps-season-box","year":year}:
            raise ValueError("season_gate_binding")
        base_cmd=("/usr/bin/docker","compose","--project-name","cpbl393-scoped-publish","--env-file",
                  str(ENV_FILE),"-f",str(ROOT/"compose.yml"),"-f",str(BASE/"compose.season-box.yml"),
                  "--profile","scoped-publish","run","--rm","--no-deps","-T",
                  "--name","cpbl393-vps-season-box-once","publish")
        os.execve(base_cmd[0],base_cmd,{"PATH":"/usr/bin:/bin","LANG":"C","LC_ALL":"C"})
    gate_name,card_name,job=IDENTITY[lane]
    gate,card=ROOT/"enabled"/gate_name.format(year=year),BASE/card_name
    if not os.path.lexists(gate) or not os.path.lexists(card):
        return {"lane":lane,"state":"held_no_policy"}
    body=sealed(card,0o440,999)
    hashvalue=hashlib.sha256(body).hexdigest()
    binding=json.loads(sealed(gate,0o600,0))
    if binding!={"version":1,"scope":job,"year":year,"policy_sha256":hashvalue}:
        raise ValueError("season_gate_binding")
    # lane 專用映像：共用 compose.yml 釘的映像屬於發布端，不在這裡改，只由 lane 的疊加檔覆蓋。
    image=sealed(BASE/"image-id",0o600,0).decode("ascii").removesuffix("\n")
    if not re.fullmatch("sha256:[0-9a-f]{64}",image):
        raise ValueError("season_image")
    policy=json.loads(body)
    config=("-f",str(BASE/"compose.season-models.yml")) if lane=="daily" and "labels" in policy.get("daily",[]) else ()
    if policy.get("allow_www") is True and (
        "www" in policy.get("daily",[]) or lane=="daily" and "matchups" in policy.get("daily",[])
    ):
        config+=("-f",str(BASE/"compose.season-pi-source.yml"))
    env={"PATH":"/usr/bin:/bin","LC_ALL":"C","LANG":"C","VPS_SEASON_POLICY_FILE":str(card),
         "VPS_SEASON_POLICY_SHA256":hashvalue,"VPS_SEASON_JOB":job,"VPS_SEASON_IMAGE":image}
    cmd=("/usr/bin/docker","compose","--project-name","cpbl393-scoped-publish","--env-file",
         str(ENV_FILE),"-f",str(ROOT/"compose.yml"),"-f",str(BASE/"compose.season.yml"),
         *config,"--profile","scoped-publish","run","--rm","--no-deps","-T",
         "--name",f"cpbl393-vps-season-{lane}-once","publish")
    os.execve(cmd[0],cmd,env)


if __name__=="__main__":
    try:
        if len(sys.argv)>2:
            raise ValueError("season_actor")
        result=launch(sys.argv[1] if len(sys.argv)==2 else "weekly")
        print(json.dumps(result,sort_keys=True))
    except (OSError,ValueError,TypeError,KeyError) as err:
        print(json.dumps({"state":"held","reason":type(err).__name__}))
        raise SystemExit(78) from None
