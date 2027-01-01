"""Render one year's staged policy and gate bytes from verified exact identities. No host operation.

每年核准一次：``--year`` 決定授權檔與三個啟用檔的年份，授權在該年 12-31（台北）到期。
輸出是私有暫存檔，不得提交到 repo；啟用檔的檔名就是安裝後的檔名。
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

MODEL_FILES=("mv2023.csv","mv2024.csv","mv2025.csv")


def write(path,doc):
    raw=json.dumps(doc,sort_keys=True,separators=(",",":"),allow_nan=False).encode()+b"\n"
    with path.open("xb") as stream:
        stream.write(raw)
    path.chmod(0o600)
    return hashlib.sha256(raw).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year",required=True,type=int,help="approved season (Taipei calendar year)")
    parser.add_argument("--model-root",required=True,type=Path)
    parser.add_argument("--career-base-sha256",required=True)
    parser.add_argument("--matchup-base-sha256",help="omit to leave the matchups group out (before the one-time correction, or to stop it)")
    parser.add_argument("--dest",required=True,type=Path,help="new private staging directory")
    args=parser.parse_args()
    if not 2026<=args.year<=2099:
        parser.error("--year must be a four-digit season from 2026 on")
    if not re.fullmatch("[0-9a-f]{64}",args.career_base_sha256):
        parser.error("career anchor SHA-256 is required")
    if args.matchup_base_sha256 is not None and not re.fullmatch("[0-9a-f]{64}",args.matchup_base_sha256):
        parser.error("matchup base must be a SHA-256")
    entries={}
    for name in MODEL_FILES:
        path=args.model_root/name
        if not path.is_file() or path.is_symlink():
            parser.error("all three existing model inputs are required")
        entries[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    args.dest.mkdir(mode=0o700)
    common={"version":1,"year":args.year,"expires_at":f"{args.year}-12-31T23:59:59+08:00",
            "allow_stats":True,"allow_www":True,"weekly":{"recent_days":14,"max_games":30}}
    for lane,name,features in (("weekly","approved.json",["www"]),
                    ("daily","daily-approved.json",["canonical","pa","labels","advanced","splits","www","sabr","f_box"])):
        extra={"career_base_sha256":args.career_base_sha256} if lane=="daily" else {}
        if lane=="daily" and args.matchup_base_sha256 is not None:
            features=[*features,"matchups"]
            extra["matchup_base_sha256"]=args.matchup_base_sha256
        digest=write(args.dest/name,{**common,**extra,"daily":features,"models":entries if lane=="daily" else {}})
        write(args.dest/f"{lane}-pitches-vps-{args.year}-writer-go",
              {"version":1,"scope":f"vps-season-{lane}","year":args.year,"policy_sha256":digest})
        print(lane,digest)
    # 二軍賽程發布端沒有自己的授權檔：綁當年 daily 授權檔，與 lane 同形。
    write(args.dest/f"non-a-results-{args.year}-writer-go",
          {"version":1,"scope":"non-a-results","year":args.year,"policy_sha256":digest})


if __name__=="__main__":
    main()
