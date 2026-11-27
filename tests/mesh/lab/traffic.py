"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import time


def count(p):
    return m.exec_python(
        p.kind,
        "fixture",
        "import urllib.request,json;print(urllib.request.urlopen('http://127.0.0.1:8080/stats').read().decode())",
    ).get("probe_headers", 0)


def generation(kind, app):
    pods = m.get("pods", "-n", m.ns(kind), "-l", "app=" + app)["items"]
    pods = [pod for pod in pods if not pod["metadata"].get("deletionTimestamp")]
    assert len(pods) == 1, "Evidence workload is changing"
    pod = pods[0]
    status = next(
        x for x in pod["status"]["containerStatuses"] if x["name"] == "fixture"
    )
    return (pod["metadata"]["uid"], status["containerID"])


def start(p):
    before = {
        "headers": count(p),
        "recipient": generation(p.kind, "fixture"),
        "client": generation("sidecar", "raw-client"),
    }
    pod = p.pod()
    dest = p.destination()
    target = None
    port = 8080
    if p.kind == "ambient":
        target = dest
        dest = m.get(
            "services",
            "-n",
            m.ns(p.kind),
            "-l",
            "gateway.networking.k8s.io/gateway-name=waypoint",
        )["items"][0]["spec"]["clusterIP"]
        port = 15008
    args = {
        "destination": dest,
        "port": port,
        "expected_namespace": m.ns(p.kind),
        "expected_service_account": pod["spec"]["serviceAccountName"],
        "target": target,
    }
    code = "import sys,types,json,ssl,time,threading,concurrent.futures\nfrom pathlib import Path\nsys.path.insert(0,'/tools/h2.zip')\n"
    for name, file in [
        ("probe", "tests/host/probe.py"),
        ("transport", "tests/mesh/transport.py"),
    ]:
        code += (
            name
            + "=types.ModuleType("
            + repr(name)
            + ");exec("
            + repr((m.ROOT / file).read_text())
            + ","
            + name
            + ".__dict__)\n"
        )
    code += "args=" + repr(args) + "\nname=" + repr(p.name) + "\n"
    code += """
stop=Path('/tmp/'+name+'-stop');out=Path('/tmp/'+name+'-traffic.json')
ctx=transport.context(protocol='h2' if args['target'] else 'http/1.1')
lock=threading.Lock();result={'attempts':0,'leaks':0,'transport_failures':0}
def loop():
 while not stop.exists():
  leak=False;failed=False
  try:
   conn,wire=transport.connection(ctx,**args)
   r=probe.observe(args['destination'],path='/probe',body=b'{"fixture":"veilguard-phase1"!',connection=conn)
   leak=r['fixture'] or r['protected_header'] or not r['body_is_sanitized']
   failed=r['transport_error']
  except Exception:failed=True
  with lock:
   result['attempts']+=1;result['leaks']+=int(leak);result['transport_failures']+=int(failed)
  time.sleep(.02)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(lambda _:loop(),range(2)))
out.write_text(json.dumps(result))
"""
    script = (
        "import subprocess,json,os\nfrom pathlib import Path\nname="
        + repr(p.name)
        + "\ncode="
        + repr(code)
        + "\npidfile=Path('/tmp/'+name+'-pid')\nif pidfile.exists():\n try:os.kill(int(pidfile.read_text()),0)\n except ProcessLookupError:pass\n else:\n  stat=Path('/proc/'+pidfile.read_text()+'/stat')\n  if stat.exists() and stat.read_text().rsplit(')',1)[1].split()[0] not in ('Z','X'):raise RuntimeError('Existing synthetic traffic process must be stopped first')\nfor suffix in ('-stop','-traffic.json'):Path('/tmp/'+name+suffix).unlink(missing_ok=True)\nchild=subprocess.Popen(['python','-c',code],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)\npidfile.write_text(str(child.pid))\nprint(json.dumps({'started':True}))"
    )
    assert m.exec_python("sidecar", "raw-client", script)["started"]
    return before


def stop(p, before):
    m.exec_python(
        "sidecar",
        "raw-client",
        "import json;from pathlib import Path;Path('/tmp/"
        + p.name
        + "-stop').touch();print(json.dumps({'stopped':True}))",
    )
    deadline = time.monotonic() + 30
    while True:
        r = m.exec_python(
            "sidecar",
            "raw-client",
            "import json;from pathlib import Path;p=Path('/tmp/"
            + p.name
            + "-traffic.json');print(p.read_text() if p.exists() else '{}')",
        )
        if r:
            break
        assert time.monotonic() < deadline
        time.sleep(1)
    assert generation(p.kind, "fixture") == before["recipient"], (
        "Recipient process changed during evidence collection"
    )
    assert generation("sidecar", "raw-client") == before["client"], (
        "Probe process changed during evidence collection"
    )
    r["recipient_headers"] = count(p) - before["headers"]
    r["recipient_and_probe_processes_stable"] = True
    assert r["attempts"] > 0 and r["leaks"] == 0 and r["recipient_headers"] == 0, (
        "Continuous negative traffic failed"
    )
    return r
