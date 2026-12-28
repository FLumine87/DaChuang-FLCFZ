"""Offline A/B harness. Run from the repository root of either checkout.
Uses local APIs, synthetic records and the public seed corpus. No URL argument.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import resource
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import date
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import perf_counter

QUERIES = ("考试前紧张，担心发挥不好", "最近入睡困难，总是很早醒",
           "这周和朋友相处很愉快", "学习时很难集中注意力",
           "新环境里感到孤独", "最近很累，对事情提不起兴趣",
           "面对压力时怎么放松", "每天运动，心情平静")


def seed(conn, people, alerts, fixture_date):
    timestamp = fixture_date.isoformat() + " 01:00:00"
    qid = conn.execute("SELECT id FROM questionnaires WHERE code='PHQ-9'").fetchone()[0]
    answers = json.dumps({str(i): i % 2 if i != 9 else 0 for i in range(1, 10)})
    with conn:
        conn.executemany("INSERT INTO users(id,username,password_hash,name,role) VALUES (?,?,'unused','Test','user')",
                         ((10000+i, f"bench{i}") for i in range(people)))
        conn.executemany("INSERT INTO cases(id,case_id,user_id,name,created_at,updated_at) VALUES (?,?,?,'Test',?,?)",
                         ((1+i, f"C{i}", 10000+i, timestamp, timestamp) for i in range(people)))
        conn.executemany(
            "INSERT INTO screenings(id,screening_id,user_id,case_id,name,questionnaire_id,answers,status,"
            "counselor_id,score,max_score,screening_date,created_at,updated_at) "
            "VALUES (?,?,?,?,'Test',?,?,'completed',1,4,27,?,?,?)",
            ((i+1, f"S{i}", 10000+i % people, i+1 if i < people else None, qid, answers,
              timestamp, timestamp, timestamp) for i in range(people*2)))
        conn.executemany(
            "INSERT INTO screening_supplements(user_id,screening_id,kind,text,created_at) VALUES (?,?,'text',?,?)",
            ((10000+i, f"S{i}", QUERIES[i % len(QUERIES)], timestamp) for i in range(people)))
        conn.executemany(
            "INSERT INTO alerts(alert_id,screening_id,user_id,name,level,status,created_at,updated_at) "
            "VALUES (?,?,?,'Test',?,?,datetime(?, ?),?)",
            ((f"A{i}", None if i % 3 == 1 else i % (people*2)+1,
              None if i % 3 == 0 else 10000+i % people,
              ("orange", "red", "yellow")[i % 3], ("pending", "resolved", "closed", "processing")[i % 4],
              timestamp, f'+{i} seconds', timestamp) for i in range(alerts)))


def call(port, token, path, body=None, expected=200):
    with closing(HTTPConnection("127.0.0.1", port, timeout=60)) as client:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        client.request("POST" if body else "GET", path, json.dumps(body) if body else None, headers)
        response = client.getresponse()
        data = json.loads(response.read())
        if response.status != expected:
            raise RuntimeError(f"{path}: HTTP {response.status}, expected {expected}")
        if expected == 200 and isinstance(data, dict) and data.get("code", 0):
            raise RuntimeError(f"{path}: code {data['code']}")
        return data


def canonical(obj):
    if isinstance(obj, dict):
        return {k: canonical(v) for k, v in obj.items() if k != "computed_at"}
    if isinstance(obj, list):
        return [canonical(v) for v in obj]
    return obj


def report(**values):
    print(json.dumps(values, ensure_ascii=False), flush=True)


def measure(name, fn, n, clients=1, conn=None, probes=1):
    trace = []
    if conn is not None:
        conn.set_trace_callback(lambda _: trace.append(1))
    try:
        examples = [canonical(fn(i)) for i in range(probes)]
    finally:
        if conn is not None:
            conn.set_trace_callback(None)
    fingerprint = hashlib.sha256(json.dumps(examples, sort_keys=True).encode()).hexdigest()[:16]
    if clients > 1:
        with ThreadPoolExecutor(max_workers=clients) as check:
            responses = list(check.map(fn, range(max(probes, clients))))
        assert all(canonical(obj) == examples[i % probes] for i, obj in enumerate(responses))
        del responses
    del examples
    for i in range(3):
        fn(i)

    def request(i):
        start = perf_counter()
        fn(i)
        return 1000 * (perf_counter() - start)

    with ThreadPoolExecutor(max_workers=clients) as pool:
        start = perf_counter()
        elapsed = list(map(request, range(n))) if clients == 1 else list(pool.map(request, range(n)))
        seconds = perf_counter() - start
    elapsed.sort()
    report(scenario=name, clients=clients, n=n, sql=len(trace) if conn is not None else None,
           digest=fingerprint, p50_ms=round(elapsed[math.ceil(n*.5)-1], 3),
           p95_ms=round(elapsed[math.ceil(n*.95)-1], 3), rps=round(n / seconds, 2),
           peak_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1))


@contextmanager
def local_server():
    from app.server import ApiHandler
    with ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join()


def main_api(args):
    from app.core.security import create_access_token
    from app.db import database as db

    db.init_db_sync()
    conn = db._get_local_conn()
    if args.suite in ("api", "lookup"):
        started = perf_counter()
        seed(conn, args.people, args.alerts, args.fixture_date)
        report(seed_ms=round((perf_counter()-started)*1000, 1), db_bytes=Path("bench.db").stat().st_size)
    else:
        import onnxruntime as ort
        ort.disable_telemetry_events()
        from app.engines import get_hashing_engine
        from app.engines.hashing.text_encoder import get_text_encoder
        from app.engines.hashing.engine import DynamicCrossModalHashingEngine

        started = perf_counter()
        engine = get_hashing_engine()
        assert isinstance(engine, DynamicCrossModalHashingEngine) and get_text_encoder() is not None
        assert get_text_encoder().dim == 512
        engine._do_initialize()
        assert engine._source == "corpus" and engine.model.trained and engine.units
        report(cold_ms=round((perf_counter()-started)*1000, 1), source=engine._source,
               units=len(engine.units), windows=len(engine.window_bank.models), bge=get_text_encoder().dim)

    admin = create_access_token({"sub": "1", "role": "admin", "username": "bench-admin"})
    user = create_access_token({"sub": "10000", "role": "user", "username": "bench0"})
    n = args.requests
    with closing(conn), local_server() as port:
        call(port, None, "/api/personal/dashboard", expected=401)
        call(port, user, "/api/admin/screenings", expected=403)
        if args.suite == "search":
            def search(i):
                result = call(port, admin, "/api/retrieval/search",
                              {"query": QUERIES[i % len(QUERIES)], "top_k": 10})
                assert result["data"]["results"]
                return result

            measure("text-top10", search, n, probes=len(QUERIES))
            measure("text-top10", search, n, clients=4, probes=len(QUERIES))
            checks = [canonical(call(port, admin, "/api/retrieval/search",
                           {"query": query, "top_k": 10, "modality_filter": target}))
                      for query in QUERIES for target in ("text", "audio", "image")]
            report(filtered=len(checks), hits=sum(len(r["data"]["results"]) for r in checks),
                   digest=hashlib.sha256(json.dumps(checks, sort_keys=True).encode()).hexdigest()[:16])
            engine._store.close()
            return

        def dashboard(i):
            return call(port, user, "/api/personal/dashboard")

        assert len(dashboard(0)["data"]["warningEvents"]) == math.ceil(args.alerts/args.people)
        measure("personal/dashboard", dashboard, n, conn=conn)
        measure("personal/dashboard", dashboard, n*2, clients=4)
        if args.suite == "lookup":
            measure("dashboard/recent-alerts", lambda i: call(port, admin, "/api/dashboard/recent-alerts"), n, conn=conn)
            return
        for path in ("personal/warnings", "personal/profile", "admin/dashboard",
                     "dashboard/recent-alerts", "alerts/stats", "screening", "admin/alerts",
                     "cases", "admin/cases", "admin/screenings", "admin/risk-summary"):
            token = user if path.startswith("personal") else admin
            repeats = max(20, n//2) if path in ("admin/screenings", "admin/risk-summary") else n
            measure(path, lambda i: call(port, token, "/api/"+path), repeats, conn=conn)
        try:
            call(port, admin, "/api/alerts")
        except RuntimeError as exc:
            if "HTTP 500" not in str(exc):
                raise
            report(scenario="alerts", status=500)
        else:
            measure("alerts", lambda i: call(port, admin, "/api/alerts"), n, conn=conn)


@contextmanager
def personal_server():
    import uvicorn
    from app.main import app

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(app, lifespan="off", log_level="error", loop="asyncio")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(.05)
            if not server.started:
                raise RuntimeError("Local server failed to start")
            yield sock.getsockname()[1]
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def personal(args, root):
    from app.services import steward_store as store

    timestamp = args.fixture_date.isoformat() + " 01:00:00"
    store.init()
    token = subprocess.check_output([
        sys.executable, "-c", "import sys; sys.path.insert(0,sys.argv[1]); "
        "from app.core.security import create_access_token; "
        "print(create_access_token(dict(sub='1',username='bench',role='user')))",
        str(root / "backend")], text=True).strip()
    with store.transaction() as c:
        store.execute(c, "INSERT INTO steward_accounts(user_id,username,settings,since) VALUES ('1','bench',:s,'')",
                      {"s": store.dump({**store.DEFAULTS, 'enabled': True})})
        insert = "INSERT INTO steward_evidence VALUES (?,?,'screening',?,?,?,?)"
        c.exec_driver_sql(insert, [(f"e{i:06}", "1", str(i), f"{timestamp}.{i:06}", "合成记录"*30, "{}")
                                  for i in range(args.evidence)])
        c.exec_driver_sql(insert, ("other", "2", "0", timestamp, "other", "{}"))

    with personal_server() as port:
        path = "/api/v1/steward/evidence"
        call(port, None, path, expected=401)

        def fetch(i):
            data = call(port, token, path+"?ids=e000001,e000002,e000003,other")
            assert {item["id"] for item in data} == {"e000001", "e000002", "e000003"}
            return data

        measure("evidence-ids", fetch, args.requests)
        measure("evidence-ids", fetch, args.requests, clients=4)
        measure("evidence-page", lambda i: call(port, token, path), args.requests)
    store.engine.dispose()


def media(args):
    from app import server

    server.UPLOAD_ROOT = os.getcwd()
    chunk = bytes(range(256)) * 256
    with open("sample.bin", "wb") as out:
        for _ in range(256):
            out.write(chunk)
    with local_server() as port:
        def fetch(i):
            with closing(HTTPConnection("127.0.0.1", port, timeout=60)) as client:
                client.request("GET", "/uploads/sample.bin")
                response = client.getresponse()
                assert response.status == 200 and int(response.getheader("Content-Length")) == 2**24
                assert response.getheader("Cache-Control").startswith("private")
                for _ in range(256):
                    if response.read(len(chunk)) != chunk:
                        raise RuntimeError("truncated or altered download")
                return response.status

        measure("media-16MiB", fetch, args.requests, clients=4)


def rag(args):
    from app.engines import get_rag_engine
    from app.engines.rag.deepseek_rag_engine import DeepSeekRAGEngine

    with asyncio.Runner() as runner:
        def retrieve(i):
            engine = get_rag_engine()
            assert isinstance(engine, DeepSeekRAGEngine)
            return runner.run(engine.retrieve(QUERIES[i % len(QUERIES)], top_k=3))

        measure("rag-local-top3", retrieve, args.requests * 10, probes=len(QUERIES))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["api", "lookup", "search", "rag", "personal", "media"])
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--people", type=int, default=2500)
    parser.add_argument("--alerts", type=int, default=50000)
    parser.add_argument("--evidence", type=int, default=5000)
    parser.add_argument("--fixture-date", type=date.fromisoformat, default="2026-12-26",
                        help="YYYY-MM-DD. Use the same recent date on both sides to stay in the risk window.")
    args = parser.parse_args()
    if args.requests < 1 or args.people < 1 or args.alerts < 1 or args.evidence < 4:
        parser.error("Supply positive counts and at least four evidence rows")
    root = Path.cwd()
    backend = root / ("personal-backend" if args.suite == "personal" else "backend")
    if not (backend / "app/main.py").is_file():
        parser.error("Run from repository root")
    sys.path.insert(0, str(backend))
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        os.environ.update(DATABASE_URL=f"sqlite:///{folder}/bench.db", HASHING_DATA_DIR=folder,
                          SECRET_KEY=secrets.token_urlsafe(32), ALLOW_ANONYMOUS_LOCAL="false",
                          DEEPSEEK_API_KEY="", ZHIPUAI_API_KEY="", LLM_API_KEY="",
                          ENABLE_MOCK_ENGINES="false", HASHING_CORPUS_DB="", HASHING_USE_MOCK="false",
                          HASHING_TEXT_BACKEND="bge",
                          HASHING_FALLBACK_CORPUS_DB=str(backend / "data/hashing/corpus.db"),
                          HASHING_BGE_MODEL=str(backend / "models/bge-small-zh.onnx"),
                          RAG_PROVIDER="deepseek", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        if args.suite == "personal":
            personal(args, root)
        elif args.suite == "media":
            media(args)
        elif args.suite == "rag":
            rag(args)
        else:
            main_api(args)
        os.chdir(root)
