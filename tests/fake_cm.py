"""A stand-in for Plastic's cm, enough for the publishing tests (no Plastic server needed).

State lives in <workspace>/.plastic/fake.json:
    {"user": "austin", "locks": {path: user}, "checkedout": [paths], "changesets": [{"id", "owner", "comment",
     "paths": [...]}], "triggers": [...], "controlled": {path: sha}}
Run as: python fake_cm.py <args>  (tests point GMS_CM at a wrapper script). The current user is $FAKE_CM_USER.
"""
import hashlib
import json
import os
import sys


def ws_of(path):
    d = os.path.abspath(path)
    while True:
        if os.path.isdir(os.path.join(d, ".plastic")):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            return ""
        d = nd


def load(ws):
    p = os.path.join(ws, ".plastic", "fake.json")
    try:
        return json.load(open(p))
    except (OSError, ValueError):
        return {"locks": {}, "checkedout": [], "changesets": [], "triggers": [], "controlled": {}}


def save(ws, st):
    json.dump(st, open(os.path.join(ws, ".plastic", "fake.json"), "w"), indent=1)


def sha(p):
    return hashlib.sha1(open(p, "rb").read()).hexdigest()


def files_under(p):
    if os.path.isfile(p):
        return [os.path.abspath(p)]
    out = []
    for dp, dn, fn in os.walk(p):
        dn[:] = [d for d in dn if d != ".plastic"]
        out += [os.path.abspath(os.path.join(dp, f)) for f in fn]
    return out


def main(argv):
    me = os.environ.get("FAKE_CM_USER", "austin")
    cmd, args = argv[0], argv[1:]
    if cmd == "whoami":
        print(me)
        return 0
    server_file = os.environ.get("FAKE_CM_SERVER", "")
    if cmd == "profile":
        srv = json.load(open(server_file)) if server_file and os.path.isfile(server_file) else {}
        profs = srv.get("profiles", [])
        if args and args[0] in ("delete", "rm"):
            name = args[1].split("=", 1)[-1]
            srv["profiles"] = [p for p in profs if p["name"] != name]
            json.dump(srv, open(server_file, "w"))
            return 0
        fmt = next((a.split("=", 1)[1] for a in args if a.startswith("--format=")), "{server}")
        for i, p in enumerate(profs):
            print(fmt.replace("{index}", str(i)).replace("{name}", p["name"]).replace("{server}", p["server"])
                  .replace("{user}", p.get("user", "")))
        return 0
    if cmd in ("repo", "wk") or (cmd == "find" and "repository" in args):
        srv = json.load(open(server_file)) if server_file and os.path.isfile(server_file) else \
            {"server": "testorg@cloud", "repos": {}}
        if cmd == "repo" and args[0] in ("ls", "list"):
            asked = next((a for a in args[1:] if not a.startswith("--")), "")
            if asked and asked in srv.get("signed_out", []):
                print(f"The user is not authenticated on {asked}", file=sys.stderr)
                return 1
            fmt = next((a.split("=", 1)[1] for a in args if a.startswith("--format=")), "{repname}")
            for name in sorted(srv["repos"]):
                print(fmt.replace("{repname}", name).replace("{repserver}", srv["server"]))
            return 0
        if cmd == "repo" and args[0] in ("mk", "create"):
            srv["repos"][args[-1]] = srv["repos"].get(args[-1], 0)
        elif cmd == "wk" and args[0] in ("ls", "list"):
            for w in srv.get("workspaces", []):
                print(f"{w['name']}#~#{w['path']}")
            return 0
        elif cmd == "wk" and args[0] in ("mk", "create"):
            name, path, spec = args[1], args[2], args[3]
            if os.path.isdir(os.path.join(path, ".plastic")):
                print("The workspace already exists", file=sys.stderr)
                return 1
            os.makedirs(os.path.join(path, ".plastic"), exist_ok=True)
            json.dump({"locks": {}, "checkedout": [], "changesets": [], "triggers": [], "controlled": {},
                       "repo": spec, "name": name}, open(os.path.join(path, ".plastic", "fake.json"), "w"))
            srv.setdefault("workspaces", []).append({"name": name, "path": path})
        elif cmd == "find":
            spec = next(a for a in args if a.startswith("'")).strip("'")
            print("0")
            for i in range(srv["repos"].get(spec.split("@")[0], 0)):
                print(i + 1)
            return 0
        if server_file:
            json.dump(srv, open(server_file, "w"))
        return 0
    ws = ws_of(os.getcwd()) or (ws_of(args[0]) if args and os.path.exists(args[0]) else "")
    if cmd == "wi":
        if not ws:
            return 1
        print(f"Branch /main@{load(ws).get('repo', 'test@testorg@cloud')}")
        return 0
    if cmd == "trigger":
        st = load(ws) if ws else {"triggers": []}
        if args[0] == "list":
            print("\n".join(t["name"] for t in st.get("triggers", [])))
            return 0
        if args[0] == "create":
            if any(c in args[2] for c in "@#/:\"?'\n\r"):
                print("Trigger name cannot contain any of the following characters: @#/:\"?'\\n\\r",
                      file=sys.stderr)
                return 1
            st.setdefault("triggers", []).append({"type": args[1], "name": args[2], "script": args[3],
                                                  "server": next((a.split("=", 1)[1] for a in args
                                                                  if a.startswith("--server=")), "")})
            save(ws, st)
            print("Trigger created")
            return 0
    if not ws:
        print("Not in a workspace", file=sys.stderr)
        return 1
    st = load(ws)
    if cmd == "co":
        p = os.path.abspath(args[0])
        owner = st["locks"].get(p)
        if owner and owner != me:
            print(f"The item {p} is exclusively checked out by {owner}", file=sys.stderr)
            return 1
        if p.lower().endswith((".blend", ".spp", ".uasset", ".umap")):
            st["locks"][p] = me
        if p not in st["checkedout"]:
            st["checkedout"].append(p)
        save(ws, st)
        print(f"Checking out {p}")
        return 0
    if cmd == "fileinfo":
        print(st["locks"].get(os.path.abspath(args[0]), ""))
        return 0
    if cmd == "status":
        target = os.path.abspath(args[0])
        for f in files_under(target):
            if st["controlled"].get(f) != sha(f) or f in st["checkedout"]:
                print(f)
        return 0
    if cmd in ("add", "uncounchanged"):
        return 0
    if cmd == "ci":
        comment = args[args.index("-c") + 1]
        paths = [a for a in args if not a.startswith("-") and a != comment]
        changed = []
        for p in paths:
            for f in files_under(p):
                if st["controlled"].get(f) != sha(f):
                    st["controlled"][f] = sha(f)
                    changed.append(f)
        for f in list(st["checkedout"]):
            if any(f == os.path.abspath(p) or f.startswith(os.path.abspath(p) + os.sep) for p in paths):
                st["checkedout"].remove(f)
                st["locks"].pop(f, None)
        if not changed:
            print("No changes to check in")
            return 1
        cid = len(st["changesets"]) + 1
        st["changesets"].append({"id": cid, "owner": me, "comment": comment, "paths": changed})
        save(ws, st)
        print(f"Created changeset cs:{cid}@br:/main@rep:test@repserver:local")
        return 0
    if cmd == "undo":
        for p in [a for a in args if not a.startswith("-")]:
            for f in list(st["checkedout"]):
                if f.startswith(os.path.abspath(p)):
                    st["checkedout"].remove(f)
                    st["locks"].pop(f, None)
        save(ws, st)
        return 0
    if cmd == "history":
        target = os.path.abspath(args[0])
        fs = set(files_under(target)) if os.path.exists(target) else {target}
        for c in reversed(st["changesets"]):
            if fs & set(c["paths"]):
                print(c["id"])
        return 0
    if cmd == "rm":
        target = os.path.abspath([a for a in args if not a.startswith("-")][0])
        hit = False
        for f in files_under(target):
            if f in st["controlled"]:
                os.remove(f)
                st.setdefault("removed", []).append(f)
                hit = True
        save(ws, st)
        return 0 if hit else 1
    if cmd == "find":
        q = args[1] if len(args) > 1 and not args[1].startswith("--") else ""
        fmt = next(a.split("=", 1)[1] for a in args if a.startswith("--format="))
        out = []
        for c in st["changesets"]:
            if "owner = 'me'" in q and c["owner"] != me:
                continue
            if "changesetid >" in q and c["id"] <= int(q.split("changesetid >")[1].split()[0]):
                continue
            if "changesetid =" in q and c["id"] != int(q.split("changesetid =")[1].split()[0]):
                continue
            out.append(fmt.replace("{changesetid}", str(c["id"])).replace("{comment}", c["comment"]))
        sys.stdout.write("\n".join(out) + ("\n" if out else ""))
        return 0
    if cmd == "diff":
        cid = int(args[0].split(":")[1])
        c = next(c for c in st["changesets"] if c["id"] == cid)
        for p in c["paths"]:
            print("C#" + "/" + os.path.relpath(p, ws).replace(os.sep, "/"))
        return 0
    print(f"fake cm: unknown {cmd}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
