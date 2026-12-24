"""Build a static agency graph in an ephemeral Neo4j container on the Actions runner."""
import base64
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

IMAGE = "neo4j:5.26-community@sha256:1d8d184679210c332c1ce719bc6b4d17dbed03ee80c419d0c10296fe6ecf3fd5"


def aggregate(data):
    records = data["records"]
    units = base64.b64decode(records["u"])
    ids = struct.iter_unpack("<I", base64.b64decode(records["i"]))
    sizes = struct.iter_unpack("<H", base64.b64decode(records["k"]))
    groups = defaultdict(set)
    for u, (incident,), (size,) in zip(units, ids, sizes, strict=True):
        if size > 1:
            groups[incident].add(u)
    # Only aggregate counts and integer agency IDs enter Neo4j.
    combinations = Counter(tuple(sorted(group)) for group in groups.values())
    dispatches = Counter(units)
    shared = Counter(u for group in groups.values() for u in group)
    return {"totals": [[dispatches[u], shared[u]] for u in range(len(data["agencies"]))],
            "groups": [[list(group), count] for group, count in combinations.items()]}


def docker_run(name):
    """Unprivileged, disposable server: everything it writes is removed with the container."""
    owner = "uid=7474,gid=7474,mode=700"
    return ["docker", "run", "--detach", "--name", name,
            "--publish", "127.0.0.1::7474",
            "--user", "7474:7474", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", "512", "--memory", "2g", "--memory-swap", "2g",
            "--read-only",
            "--tmpfs", "/data:rw,noexec,nosuid,nodev,size=768m," + owner,
            "--tmpfs", "/logs:rw,noexec,nosuid,nodev,size=64m," + owner,
            "--tmpfs", "/var/lib/neo4j/run:rw,noexec,nosuid,nodev,size=1m," + owner,
            # Netty and JNA load native libraries from /tmp, so it must allow exec.
            "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=64m",
            # The entrypoint edits its configuration; an anonymous volume keeps the image defaults.
            "--volume", "/var/lib/neo4j/conf",
            "--env", "NEO4J_AUTH", "--env", "NEO4J_dbms_usage__report_enabled=false", IMAGE]


def project(inputs):
    password = secrets.token_hex(24)
    auth = base64.b64encode(f"neo4j:{password}".encode()).decode()
    container = "oneida-network-" + secrets.token_hex(8)
    try:
        subprocess.run(docker_run(container), env=dict(os.environ, NEO4J_AUTH="neo4j/" + password),
                       stdout=subprocess.DEVNULL, check=True, timeout=240)
        address = subprocess.check_output(["docker", "port", container, "7474/tcp"], text=True).strip()
        url = "http://" + address + "/db/neo4j/tx/commit"

        def query(statement, **params):
            body = json.dumps({"statements": [{"statement": statement, "parameters": params}]}).encode()
            req = Request(url, body, {"Content-Type": "application/json", "Authorization": "Basic " + auth})
            with urlopen(req, timeout=60) as response:
                result = json.load(response)
            if result["errors"]:
                raise RuntimeError(result["errors"][0]["message"])
            return [item["row"] for item in result["results"][0]["data"]]

        for attempt in range(60):
            try:
                query("RETURN 1")
                break
            except (URLError, ConnectionError, OSError):
                state = subprocess.check_output(
                    ["docker", "inspect", "--format", "{{.State.Running}}", container], text=True, timeout=45)
                if attempt == 59 or state.strip() != "true":
                    subprocess.run(["docker", "logs", "--tail", "40", container], timeout=45)
                    raise
                time.sleep(2)
        query("CREATE CONSTRAINT FOR (a:Agency) REQUIRE a.id IS UNIQUE")
        query("""UNWIND range(0,size($totals)-1) AS i
                 CREATE (:Agency {id:i, dispatches:$totals[i][0], shared:$totals[i][1]})""",
              totals=inputs["totals"])
        links = query("""UNWIND $groups AS g
                         UNWIND g[0] AS x UNWIND g[0] AS y
                         WITH x,y,g WHERE x < y
                         WITH x,y,sum(g[1]) AS n
                         MATCH (a:Agency {id:x}), (b:Agency {id:y})
                         CREATE (a)-[r:CO_DISPATCHED {incidents:n}]->(b)
                         RETURN a.id,b.id,r.incidents ORDER BY a.id,b.id""", groups=inputs["groups"])
        return {"totals": inputs["totals"], "links": links}
    finally:
        # The name is known even if startup timed out, so nothing can be left running.
        subprocess.run(["docker", "rm", "--force", "--volumes", container],
                       stdout=subprocess.DEVNULL, timeout=45)


if __name__ == "__main__":
    path = Path(__file__).with_name("map_data.json")
    data = json.loads(path.read_bytes())
    data["network"] = project(aggregate(data))
    path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"Neo4j exported {len(data['network']['links'])} agency pairs")
