"""在 App 里拉起主后端（只监听 127.0.0.1）。

运行目录由 Android 传入，数据库和上传文件写入应用的私有存储。

为什么不用 uvicorn：
    **主后端根本不是 FastAPI**。它是 app/server.py 里基于标准库
    ThreadingHTTPServer 的轻量实现，入口就是 run_server(host, port)。
    我第一版按 FastAPI 写了 uvicorn 入口，是错的 —— 一并纠正。

只绑 127.0.0.1：
    不对外暴露。前端（WebView）与它同在一台设备上，走环回即可；
    绑 0.0.0.0 反而会让手机在局域网里多开一个口子。
"""

import os
import threading
import traceback

_STARTED = False
_LOCK = threading.Lock()
_LAST_ERROR = ""


def _prepare(storage_dir: str) -> None:
    """为后端的相对数据库路径设置可写的工作目录。"""
    runtime_dir = os.path.join(storage_dir, "embedded-backend")
    os.makedirs(runtime_dir, exist_ok=True)
    os.chdir(runtime_dir)


def start(port: int, storage_dir: str) -> str:
    """在当前线程启动服务（阻塞，供后台线程调用）。"""
    global _LAST_ERROR
    try:
        _prepare(storage_dir)
        from app.server import run_server

        run_server(host="127.0.0.1", port=int(port))
        return "stopped"
    except Exception:
        _LAST_ERROR = traceback.format_exc()
        return "error: " + _LAST_ERROR[-400:]


def start_background(port: int, storage_dir: str) -> str:
    """后台线程启动，不阻塞 App 启动。重复调用只启一次。"""
    global _STARTED
    with _LOCK:
        if _STARTED:
            return "already running"
        _STARTED = True
    threading.Thread(target=start, args=(port, storage_dir), daemon=True).start()
    return "starting on 127.0.0.1:%d" % port


def last_error() -> str:
    return _LAST_ERROR


def smoke(storage_dir: str) -> str:
    """冒烟测试：不启服务，只确认依赖与后端能 import、能建库。"""
    _prepare(storage_dir)
    msgs = []
    for name in ("numpy", "PIL", "sqlalchemy"):
        try:
            __import__(name)
            msgs.append(name + " ok")
        except Exception as e:
            msgs.append(name + " FAIL " + type(e).__name__ + ":" + str(e)[:50])
    try:
        from app.server import run_server  # noqa: F401
        msgs.append("server ok")
    except Exception as e:
        msgs.append("server FAIL " + type(e).__name__ + ":" + str(e)[:90])
    try:
        from app.db.database import init_db_sync
        init_db_sync()
        msgs.append("db ok")
    except Exception as e:
        msgs.append("db FAIL " + type(e).__name__ + ":" + str(e)[:90])
    return " | ".join(msgs)
