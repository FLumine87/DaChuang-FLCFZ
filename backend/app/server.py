"""本地轻量 HTTP 服务器（标准库 ThreadingHTTPServer）。

用于本地开发/演示，替代原 FastAPI + uvicorn：
    python -m app.main
服务地址：http://localhost:8000（默认）
"""
import asyncio
import json
import mimetypes
import os
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

from app.router import dispatch

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type",
}

# 上传文件的静态目录（与 handlers/upload.py 的 UPLOAD_ROOT 一致）
UPLOAD_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "uploads")


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "MentalScreening/1.0"
    timeout = 60  # idle socket timeout, not an application/model deadline
    max_body = 60 * 1024 * 1024  # match the reverse proxy

    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    def _serve_upload(self, requested_path: str) -> bool:
        """GET /uploads/...：按文件返回（上传接口返回的 file_path 可直接打开）。

        只允许 UPLOAD_ROOT 之内的路径（normalize 后前缀校验，拒绝 ../ 穿越）。
        """
        rel = unquote(requested_path[len("/uploads/"):])
        target = os.path.realpath(os.path.join(UPLOAD_ROOT, rel))
        root = os.path.realpath(UPLOAD_ROOT)
        if not target.startswith(root + os.sep) or not os.path.isfile(target):
            return False
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        with open(target, "rb") as fh:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            size = os.fstat(fh.fileno()).st_size
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            self.wfile.flush()
            if size and hasattr(os, "sendfile") and hasattr(self.connection, "sendfile"):
                self.connection.sendfile(fh, count=size)
            elif size:
                shutil.copyfileobj(fh, self.wfile, length=1024 * 1024)
        return True

    def _handle(self):
        parsed = urlparse(self.path)
        # 静态上传文件：命中直接返回，不进入 API 路由
        if self.command == "GET" and parsed.path.startswith("/uploads/"):
            if self._serve_upload(parsed.path):
                return
        lengths = self.headers.get_all("Content-Length", [])
        value = lengths[0].strip() if lengths else "0"
        # HTTP/1.0 with buffered fixed-length bodies from the reverse proxy.
        if (len(lengths) > 1 or "Transfer-Encoding" in self.headers or
                not value.isascii() or not value.isdecimal()):
            return self._json(400, {"code": 400, "message": "请求长度无效", "data": None})
        value = value.lstrip("0") or "0"
        if len(value) > len(str(self.max_body)) or int(value) > self.max_body:
            return self._json(413, {"code": 413, "message": "请求内容过大", "data": None})
        length = int(value)
        body = self.rfile.read(length) if length else b""
        if len(body) != length:
            return self._json(400, {"code": 400, "message": "请求内容不完整", "data": None})
        headers = {k: v for k, v in self.headers.items()}

        try:
            status, payload = asyncio.run(
                dispatch(self.command, parsed.path, parsed.query, body, headers)
            )
        except Exception as e:  # 兜底
            status = 500
            payload = {"code": 500, "message": f"服务器内部错误: {e}", "data": None}

        self._json(status, payload)

    def _json(self, status, payload):
        resp_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle


def _warmup_search():
    """Use the same thread-safe initialization as the first real request."""
    from app.config import settings
    from app.engines import get_hashing_engine
    from app.engines.hashing.mock_engine import MockHashingEngine

    try:
        engine = get_hashing_engine()
        asyncio.run(engine.initialize())
        if isinstance(engine, MockHashingEngine):
            if not settings.HASHING_USE_MOCK:
                print("[warn] 真实检索引擎不可用，当前已降级为模拟检索。")
            return
        from app.engines.hashing.text_encoder import get_text_encoder
        if get_text_encoder() is None:
            print("[warn] 未找到 bge 文本模型，当前使用 TF 275 维特征，检索精度会低于设计值。")
            print("       python scripts/fetch_bge_model.py")
    except Exception as exc:
        print(f"[warn] 哈希引擎预热失败，首次检索将现场初始化: {type(exc).__name__}")


def run_server(host: str = "0.0.0.0", port: int = 8000) -> None:
    # 启动前初始化数据库（幂等，本地同步建表）
    from app.db.database import init_db_sync
    os.makedirs(UPLOAD_ROOT, exist_ok=True)
    init_db_sync()
    _warmup_search()

    httpd = ThreadingHTTPServer((host, port), ApiHandler)
    print(f"轻量后端已启动: http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")


if __name__ == "__main__":
    run_server()
