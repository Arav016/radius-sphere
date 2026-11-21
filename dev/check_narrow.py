import json, sys
v = json.load(open("dev/out/cls_validate.json"))["narrowed"]
lab = json.load(open(sys.argv[1]))["commits"]
ok = bad = 0
for c, d in sorted(lab.items()):
    fail = set(d["failing"]); keep = set(v[c])
    out = fail - keep
    if out or d.get("unseen"):
        bad += 1; print("PROBLEM", c, "failing outside narrowed:", sorted(out), "unseen:", len(d.get("unseen", [])))
    else:
        ok += 1; print(c, "ok", len(fail), "failing, all inside", len(keep))
print(ok, "ok,", bad, "problems")
