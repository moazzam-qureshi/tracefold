"""One opt-in numeric expression. No model text ever evaluated by Python.
Trusted host chooses eligible numeric projections and verifies semantics independently.
"""

import hashlib
import json
import re
import secrets
import subprocess
import time

from ._contract import encode, ident, require, snapshot, text

IMAGE = "sha256:b842533ff06352670de854fcbd6939f01dd0f1a0fe4fd40d8e60a943626ee58b"
VERSION = "v24.22.0"
LIMIT = 999999999
JS = r""""use strict";
const fs=require('node:fs');
try {
 if(process.version!=="v24.22.0" || process.getuid()!==65534 || Object.keys(process.env).length!==0) throw 0;
 let b=fs.readFileSync(0); if(b.length>2048)throw 0;
 const {source,input}=JSON.parse(b);
 const x=Object.freeze(Object.assign(Object.create(null),input));
 const f=Function('"use strict";return ('+source+')')();
 const n=f(x);
 if(!Number.isSafeInteger(n)||n<0||n>999999999||Object.is(n,-0))throw 0;
 process.stdout.write(JSON.stringify([process.version,n]));
} catch {process.exitCode=64;}"""
FLAGS = [
    "--pull=never",
    "--rm",
    "--network=none",
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges:true",
    "--user=65534:65534",
    "--pids-limit=16",
    "--memory=96m",
    "--memory-swap=96m",
    "--cpus=0.5",
    "--ulimit=cpu=2:2",
    "--ulimit=nofile=64:64",
    "--ulimit=core=0:0",
    "--ulimit=fsize=0:0",
    "--ipc=none",
    "--log-driver=none",
    "--entrypoint=/usr/bin/env",
    "-i",
]
FLAGS.extend(["--security-opt=apparmor=docker-default"])
SEC = ["no-new-privileges:true", "apparmor=docker-default"]
ARGV = ["-i", "/usr/local/bin/node", "--jitless", "--max-old-space-size=24", "-e", JS]


def sha(b):
    return hashlib.sha256(b).hexdigest()


def grammar(source, fields):
    # Recognizer only. No JS parse/eval on host. No free names, literals, comments,
    # auto-coercible data, method selection, update, loops, recursion or exponentiation.
    require(
        type(source) is str and 0 < len(source) <= 512 and source.isascii() and source.isprintable()
    )
    m = re.fullmatch(r" *(?:x|\( *x *\)) *=> *(.+)", source)
    require(m is not None)
    code = m[1].rstrip()
    require(not any(s in code for s in ("++", "--", "//", "/*", "*/", "**")))
    tokens = []
    used = set()
    while code:
        t = re.match(
            r"(x\.[a-zA-Z][a-zA-Z0-9_]*|Math\.(?:ceil|floor|round|abs)|[()+*/%-]) *",
            code,
        )
        require(t is not None and len(tokens) < 96)
        tokens.append(t[1])
        code = code[t.end() :]

    def expr(depth):
        require(depth <= 12)
        while True:
            a = tokens.pop(0)
            if a.startswith("x."):
                require(a[2:] in fields)
                used.add(a[2:])
            else:
                if a.startswith("Math."):
                    require(tokens.pop(0) == "(")
                else:
                    require(a == "(")
                expr(depth + 1)
                require(tokens.pop(0) == ")")
            if not tokens or tokens[0] == ")":
                return
            require(tokens.pop(0) in ("+", "-", "*", "/", "%"))

    try:
        expr(0)
    except IndexError:
        raise ValueError("incomplete") from None
    require(not tokens and bool(used))
    return used


def docker(*args, data=None, timeout=6):
    r = subprocess.run(
        ["/usr/bin/docker", "--host=unix:///var/run/docker.sock", *args],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": "/nonexistent",
            "DOCKER_CONFIG": "/nonexistent",
        },
        input=data or b"",
        capture_output=True,
        timeout=timeout,
        close_fds=True,
    )
    if r.returncode:
        raise ValueError(("docker", args[0], r.returncode, r.stderr[:160]))
    return r.stdout


def isolated(payload, log):
    require(type(payload) is bytes and len(payload) <= 2048)
    obj = json.loads(payload)
    require(type(obj) is dict and set(obj) == {"source", "input"} and encode(obj) == payload)
    fields = obj["input"]
    require(
        type(fields) is dict
        and 1 <= len(fields) <= 12
        and all(
            ident(k)
            and k not in ("constructor", "prototype")
            and type(v) is int
            and 0 <= v <= LIMIT
            for k, v in fields.items()
        )
    )
    grammar(obj["source"], fields)
    name = "tfpure-" + secrets.token_hex(12)
    log["name"] = name
    start = time.monotonic()
    try:
        cid = docker("create", "--name", name, *FLAGS, IMAGE, *ARGV).decode().strip()
        require(re.fullmatch("[a-f0-9]{64}", cid) is not None)
        cfg = json.loads(docker("inspect", cid))[0]
        h = cfg["HostConfig"]
        c = cfg["Config"]
        log["inspect"] = {
            k: h[k]
            for k in (
                "NetworkMode",
                "ReadonlyRootfs",
                "PidsLimit",
                "NanoCpus",
                "Memory",
                "MemorySwap",
                "Ulimits",
                "CapDrop",
                "SecurityOpt",
                "IpcMode",
                "AutoRemove",
                "Privileged",
                "Binds",
                "LogConfig",
                "Devices",
            )
        }
        log.update(
            id=cid,
            image=cfg["Image"],
            mounts=cfg["Mounts"],
            user=c["User"],
            apparmor=cfg["AppArmorProfile"],
        )
        require(
            cfg["Image"] == IMAGE
            and c["Cmd"] == ARGV
            and c["Entrypoint"] == ["/usr/bin/env"]
            and c["User"] == "65534:65534"
            and not cfg["Mounts"]
            and not h["Binds"]
            and not h["Devices"]
            and not h["Privileged"]
            and h["AutoRemove"]
            and h["NetworkMode"] == "none"
            and h["IpcMode"] == "none"
            and h["ReadonlyRootfs"]
            and h["CapDrop"] == ["ALL"]
            and h["SecurityOpt"] == SEC
            and h["Memory"] == h["MemorySwap"] == 100663296
            and h["NanoCpus"] == 500000000
            and h["PidsLimit"] == 16
            and h["LogConfig"]["Type"] == "none"
            and cfg["AppArmorProfile"] == "docker-default"
        )
        require(
            {u["Name"]: (u["Soft"], u["Hard"]) for u in h["Ulimits"]}
            == {k: (n, n) for k, n in [("core", 0), ("cpu", 2), ("nofile", 64), ("fsize", 0)]}
        )
        # Only the trusted bootstrap can write; one bounded tuple, no stderr from generated source.
        out = docker("start", "-ai", cid, data=payload, timeout=5)
        require(len(out) <= 64)
        version, n = json.loads(out)
        require(
            version == VERSION
            and type(n) is int
            and 0 <= n <= LIMIT
            and out == encode([version, n])
        )
        log.update(runtime=version, bytes=len(out))
        return str(n)
    finally:
        query = ["ps", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$"]
        for _ in range(10):
            if not docker(*query).strip():
                break
            time.sleep(0.05)
        else:
            docker("container", "rm", "--force", name)
        log["removed"] = not docker(*query).strip()
        log["elapsed"] = time.monotonic() - start
        require(log["removed"])


RULE = "One-line JS arrow x => expression on flat integer fields x.field of the named authorized read. Only binary + - * / %, parentheses, single-argument Math.ceil/floor/round/abs. No literals, braces, semicolon, other names or constructs. Return a nonnegative integer <=999999999; delivered as a decimal string."
LANG = (
    """Additional instruction ["pure",dest,readVariable,implementation] at most once at top level; readVariable is the whole variable from a previous eligible read (same authorized numeric fields as pure_js). dest is a decimal string usable as a read argument. Never use pure_js in a read instruction. If the trace has an executed pure_js, use implementation exactly the string "capture" referencing that execution; no rewrite. Otherwise implementation must be an object {"source":"..."} with your own pure JS only if the task and trace determine the computation, else null for the tool. """
    + RULE
    + " For row-key reads only, dest is instead the ordered list of string keys with nonzero expression results (see pure_js); iterate it with each."
    + "\n"
)


class Pure:
    """Opt into a numeric expression, optionally lifted over 1-6 keyed rows.

    The guest receives only one flat numeric object. No keys, lists or new JS.
    Host checks every read, the selected list and each next dispatch. approve
    must verify the plan, pins and semantics independently.
    """

    def __init__(self, fields, audit, approve, *, row_keys=None):
        self.fields = snapshot(fields)
        self.row_keys = {} if row_keys is None else snapshot(row_keys)
        require(type(self.row_keys) is dict)
        for name, key in self.row_keys.items():
            require(name in fields and ident(key) and key not in fields[name])
        self.audit = audit
        self.approve = approve
        require(callable(audit) and callable(approve) and type(fields) is dict and bool(fields))
        for n, keys in fields.items():
            require(
                ident(n)
                and type(keys) is list
                and 1 <= len(keys) <= 12
                and len(set(keys)) == len(keys)
                and all(ident(k) and k not in ("constructor", "prototype") for k in keys)
            )
        self.menu = dict(
            type="function",
            name="pure_js",
            description="Optional exact integer calculation. input_read is the NAME of one already completed read; host supplies its current result. Eligible read fields: "
            + json.dumps(fields)
            + ". source: "
            + RULE,
            parameters=dict(
                type="object",
                properties={k: {"type": "string"} for k in ("input_read", "source")},
                required=["input_read", "source"],
                additionalProperties=False,
            ),
        )
        if self.row_keys:
            self.menu["description"] += (
                " Row-key reads "
                + json.dumps(self.row_keys)
                + ": one numeric x per row, keys not in x. Returns instead a list of the string keys of rows where the expression is nonzero, in input order (1-6 input rows)."
            )

    def pin(self, name, source):
        grammar(source, self.fields[name])
        return dict(
            source=source,
            sha256=sha(source.encode()),
            image=IMAGE,
            node=VERSION,
            runner=sha(encode([FLAGS, ARGV])),
            input_read=name,
            fields=self.fields[name],
            output=(
                dict(type="nonzero-keys-v1", key=self.row_keys[name], limit=6)
                if name in self.row_keys
                else "uint9-string"
            ),
            language="numeric-js-1",
        )

    def compute(self, args, events, guard, allow, check, expected=None):
        require(set(args) == {"input_read", "source"} and not any("compute" in e for e in events))
        name = args["input_read"]
        pin = self.pin(name, args["source"])
        require(expected is None or pin == expected)
        matches = [e for e in events if e.get("read") == name]
        require(len(matches) == 1)
        value = matches[0]["result"]
        key = self.row_keys.get(name)
        rows = [value] if key is None else value
        require(type(rows) is list and 1 <= len(rows) <= 6)
        keys = []
        batch = []
        for row in rows:
            require(type(row) is dict)
            data = row.copy()
            if key is not None:
                ref = data.pop(key)
                require(text(ref) and ref not in keys)
                keys.append(ref)
            require(
                set(data) == set(self.fields[name])
                and all(type(v) is int and 0 <= v <= LIMIT for v in data.values())
            )
            batch.append(data)
        outputs, logs = [], []
        try:
            for data in batch:
                guard(allow, "pure_js", args)
                payload = encode(dict(source=args["source"], input=data))
                log = {"input": data, "pin": pin, "payload": sha(payload)}
                logs.append(log)
                outputs.append(isolated(payload, log))
            out = (
                outputs[0]
                if key is None
                else [ref for ref, n in zip(keys, outputs, strict=True) if n != "0"]
            )
            guard(check, "pure_js", args, out)
            for log, n in zip(logs, outputs, strict=True):
                log["output"] = n
            events.append(
                dict(
                    compute="pure_js",
                    args=snapshot(args),
                    input=snapshot(value),
                    pin=pin,
                    result=snapshot(out),
                )
            )
            return out
        finally:
            for log in logs:
                self.audit(snapshot(log))