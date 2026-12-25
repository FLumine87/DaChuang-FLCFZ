from urllib.parse import urlsplit


def request_options(base_url: str, model: str) -> dict:
    """Use the gateway's native switch. Do not send proprietary fields to unknown endpoints."""
    host = urlsplit(base_url).hostname or ""
    if host in {"api.deepseek.com", "api.longcat.chat", "zhenze-huhehaote.cmecloud.cn",
                "open.bigmodel.cn", "api.z.ai"} or host.endswith(".xf-yun.com"):
        return {"thinking": {"type": "disabled"}}
    if host.startswith(("dashscope.", "dashscope-")) and host.endswith(".aliyuncs.com"):
        return {"enable_thinking": False}
    if host == "api.openai.com" and model.startswith(("gpt-5.1", "gpt-5.2", "gpt-5.4", "gpt-5.5")) and "pro" not in model:
        return {"reasoning_effort": "none"}
    return {}
