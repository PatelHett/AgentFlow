#!/usr/bin/env python3
"""List, pause, resume or delete schedules on the local dev stack (dev login).

usage: python3 scripts/schedule.py list
       python3 scripts/schedule.py pause|resume|delete <schedule id>
"""

import json
import sys
import urllib.request as u

API = "http://localhost:8000"
H = {"Content-Type": "application/json"}


def call(method, path):
    req = u.Request(API + path, method=method, headers=H, data=b"{}" if method == "POST" else None)
    with u.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


H["Authorization"] = (
    "Bearer "
    + json.load(
        u.urlopen(
            u.Request(
                API + "/auth/login",
                data=json.dumps({"credential": "dev:owner@agentflow.dev"}).encode(),
                headers={"Content-Type": "application/json"},
            )
        )
    )["access_token"]
)
org = call("GET", "/auth/me")["memberships"][0]["organization_id"]
base = f"/organizations/{org}/schedules"
cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
if cmd == "list":
    for s in call("GET", base):
        print(s["id"], "enabled" if s["enabled"] else "paused", s["cron"], s["name"])
else:
    sid = sys.argv[2]
    path = {"pause": f"{base}/{sid}/disable", "resume": f"{base}/{sid}/enable"}.get(cmd)
    if cmd == "delete":
        call("DELETE", f"{base}/{sid}")
    elif path:
        call("POST", path)
    else:
        sys.exit(__doc__)
    print(cmd, "done")
