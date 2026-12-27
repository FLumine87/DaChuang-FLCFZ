"""Run against a local Vite server with disposable business and personal databases."""

import os, sys, tempfile, subprocess, threading, time, secrets, socket
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from contextlib import ExitStack

root = Path(__file__).resolve().parents[1]
from urllib.parse import urlsplit

if urlsplit(os.environ.get("TEST_APP_URL", "")).hostname not in ("localhost", "127.0.0.1"):
    raise SystemExit("Set TEST_APP_URL to a local Vite server.")
for key in ("CARE_VAPID_PUBLIC_KEY", "CARE_VAPID_PRIVATE_KEY", "CARE_VAPID_SUBJECT"):
    os.environ.pop(key, None)
os.environ["STEWARD_CARE"] = "on"


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


with ExitStack() as stack:
    tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    os.environ.update(
        SECRET_KEY=secrets.token_hex(),
        STEWARD_SYNC_SECRET=secrets.token_hex(),
        ENABLE_MOCK_ENGINES="true",
        DATABASE_URL="sqlite:///" + str(tmp / "main.db"),
        AGENT_ALLOW_EXTERNAL_LLM="false",
        PERSONAL_ARCHIVE_SUMMARY_ENABLED="false",
    )
    sys.path.insert(0, str(root / "backend"))
    from app.db import database as db
    from app.server import ThreadingHTTPServer, ApiHandler
    from app.core.security import create_access_token
    from app.config import settings

    assert str(tmp) in settings.DATABASE_URL
    db.init_db_sync()
    uid = db.execute(
        "INSERT INTO users(username,name,password_hash,role) VALUES ('care_test','Test','x','user')"
    )
    token = create_access_token(dict(sub=str(uid), username="care_test", role="user"))
    stack.callback(db._local_conn.close)
    # The browser proxy can open a burst of simultaneous loopback connections.
    class TestServer(ThreadingHTTPServer):
        request_queue_size = 64

    server = TestServer(("127.0.0.1", 0), ApiHandler)
    ApiHandler.log_message = lambda *args: None
    stack.callback(server.server_close)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stack.callback(server.shutdown)
    port = free()
    os.environ.update(
        CARE_MAIN="http://127.0.0.1:" + str(server.server_port),
        CARE_PERSONAL="http://127.0.0.1:" + str(port),
        CARE_TEST_TOKEN=token,
    )
    os.environ.update(
        STEWARD_AGENT_URL=os.environ["CARE_PERSONAL"], STEWARD_BACKEND_URL=os.environ["CARE_MAIN"]
    )
    service = subprocess.Popen(
        [
            str(
                root
                / (
                    "personal-backend/venv/Scripts/python.exe"
                    if os.name == "nt"
                    else "personal-backend/venv/bin/python"
                )
            ),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "error",
        ],
        cwd=tmp,
        env=dict(
            os.environ,
            DATABASE_URL="sqlite:///" + str(tmp / "personal.db"),
            PYTHONPATH=str(root / "personal-backend"),
            NEO4J_URI="bolt://127.0.0.1:1",
        ),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    stack.callback(service.wait)
    stack.callback(service.terminate)
    for _ in range(100):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.2)
    req = Request(
        os.environ["CARE_PERSONAL"] + "/api/v1/steward/settings",
        data=b'{"enabled":true,"chat":true,"feedback":true,"history":false}',
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method="PUT",
    )
    assert build_opener(ProxyHandler({})).open(req).status == 200
    code = subprocess.run(["node", "scripts/verify-care.cjs"], cwd=root / "frontend", timeout=110).returncode
    sys.exit(code)
