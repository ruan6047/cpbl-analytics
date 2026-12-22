"""Render staged policy and gate bytes from verified exact identities. No host operation."""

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
    parser.add_argument("--model-root",required=True,type=Path)
    parser.add_argument("--career-base-sha256",required=True)
    parser.add_argument("--dest",required=True,type=Path,help="new private staging directory")
    args=parser.parse_args()
    if not re.fullmatch("[0-9a-f]{64}",args.career_base_sha256):
        parser.error("career anchor SHA-256 is required")
    entries={}
    for name in MODEL_FILES:
        path=args.model_root/name
        if not path.is_file() or path.is_symlink():
            parser.error("all three existing model inputs are required")
        entries[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    args.dest.mkdir(mode=0o700)
    common={"version":1,"year":2026,"expires_at":"2026-12-31T23:59:59+08:00",
            "allow_stats":True,"allow_www":True,"weekly":{"recent_days":14,"max_games":30}}
    for lane,name,features in (("weekly","approved.json",["www"]),
                    ("daily","daily-approved.json",["canonical","pa","labels","advanced","splits","www","matchups"])):
        extra={"career_base_sha256":args.career_base_sha256} if lane=="daily" else {}
        digest=write(args.dest/name,{**common,**extra,"daily":features,"models":entries if lane=="daily" else {}})
        write(args.dest/f"{lane}.gate.candidate.json",
              {"version":1,"scope":f"vps-season-{lane}","year":2026,"policy_sha256":digest})
        print(lane,digest)


if __name__=="__main__":
    main()
