"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m


def raw_probe(
    p,
    count=1,
    body=None,
    path="/safe",
    client_certificate=True,
    version=None,
    resume=False,
    parallel=1,
    chunked=False,
):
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
    script = "import sys,types,json,ssl\nsys.path.insert(0,'/tools/h2.zip')\n"
    for name, file in [
        ("probe", "tests/host/probe.py"),
        ("transport", "tests/mesh/transport.py"),
    ]:
        script += (
            name
            + "=types.ModuleType("
            + repr(name)
            + ");exec("
            + repr((m.ROOT / file).read_text())
            + ","
            + name
            + ".__dict__)\n"
        )
    script += (
        "args="
        + repr(args)
        + "\nctx=transport.context(protocol="
        + repr("h2" if target else "http/1.1")
        + ",client_certificate="
        + repr(client_certificate)
        + ",version="
        + ("ssl.TLSVersion." + version if version else "None")
        + ")\nrecords=[];session=None\n"
    )
    script += """import threading,concurrent.futures
def one(session=None,barrier=None):
 try:
  conn,wire=transport.connection(ctx,**args,session=session)
  if barrier is not None:barrier.wait(timeout=8)
  report=probe.observe(args['target'] or args['destination'],body=%r,path=%r,chunked=%r,connection=conn)
  report['session_reused']=wire.reused
  return report,wire.session
 except Exception as error:
  return {'status':0,'fixture':False,'protected_header':False,'body_is_sanitized':True,'error_type':type(error).__name__},None
first,session=one();records=[first]
for start in range(1,%r,%r):
 size=min(%r,%r-start);barrier=threading.Barrier(size)
 with concurrent.futures.ThreadPoolExecutor(max_workers=size) as pool:
  batch=list(pool.map(lambda _:one(session if %r else None,barrier),range(size)))
 records.extend(x[0] for x in batch)
print(json.dumps(records))
""" % (
        body if body is not None else b'{"fixture":"veilguard-phase1"}',
        path,
        chunked,
        count,
        parallel,
        parallel,
        count,
        resume,
    )
    return m.exec_python("sidecar", "raw-client", script)
