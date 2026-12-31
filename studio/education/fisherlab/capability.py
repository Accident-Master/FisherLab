"""Pinned task policy. All accounting uses whole-request bands, in CNY."""

from contextvars import ContextVar
from decimal import Decimal, ROUND_CEILING
import hashlib, json, re
from .commands import FisherLabError

CHAR = "qwen-flash-character"
FLASH = "qwen3.7-flash"
URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
VERSION = "bailian-beijing-20261230"
BANDS = {
    CHAR: [[8000, "0.25", "1.50"]],
    FLASH: [
        [32000, "0.20", "0.80"],
        [256000, "0.60", "2.40"],
        [1000000, "1.20", "4.80"],
    ],
}
CURRENT = ContextVar("call", default=None)


def rates(model):
    bands = BANDS[model]
    return dict(
        currency="CNY",
        fx=1,
        price_in=float(bands[-1][1]),
        price_out=float(bands[-1][2]),
        cached=float(bands[-1][1]),
        version=VERSION,
        bands=bands,
        source="https://help.aliyun.com/zh/model-studio/model-pricing",
    )


def cost(model, i, o):
    for maximum, a, b in BANDS[model]:
        if 0 <= i <= maximum and o >= 0:
            return (Decimal(a) * i + Decimal(b) * o) / 1000000
    raise FisherLabError("INVALID_INPUT", "超出型号输入上限。")


def micro(model, i, o):
    return int((cost(model, i, o) * 1000000).to_integral_value(rounding=ROUND_CEILING))


def output_limit(p, kind):
    if kind == "report":
        if p.vendor == "qwen" and p.model == FLASH:
            return 65536
        if p.vendor == "deepseek" or getattr(p, "fixed_glm", False):
            return 32768
        if p.vendor == "qwen" and p.model == CHAR:
            return 4096
        return min(max(p.max_output_tokens, 4096), max(4096, p.context_limit - 4096))
    if kind == "interview":
        return 3072
    return min(p.max_output_tokens, 768 if kind == "survey" else 512)


def policy(p, kind):
    fixed_glm = getattr(p, "fixed_glm", False)
    cap = (
        "BOTH"
        if p.vendor == "deepseek"
        or (p.vendor == "qwen" and p.model == FLASH)
        or fixed_glm
        else "ALWAYS_OFF"
        if p.vendor == "qwen"
        else "UNKNOWN"
    )
    max_thinking = kind == "report"
    on = kind in ("interview", "report")
    exception = (p.exception or kind == "probe") and (
        cap == "UNKNOWN" or on and cap == "ALWAYS_OFF"
    )
    if not exception and (cap == "UNKNOWN" or on and cap != "BOTH"):
        raise FisherLabError(
            "INVALID_INPUT",
            "此模型无法核实所需思考模式，请选支持的模型或在设置中明确允许例外。未发送。",
        )
    params = {}
    if cap == "BOTH":
        if p.vendor == "deepseek" or fixed_glm:
            params["thinking"] = {"type": "enabled" if on else "disabled"}
            if max_thinking and p.vendor == "deepseek":
                params["reasoning_effort"] = "max"
        else:
            params["enable_thinking"] = on
            if on:
                params["thinking_budget"] = 131072 if max_thinking else 1024
    if cap != "ALWAYS_OFF":
        params["response_format"] = {"type": "json_object"}
    return dict(
        confirmation="requested_unconfirmed"
        if cap == "BOTH"
        else "catalog"
        if cap == "ALWAYS_OFF"
        else "unknown",
        reasoning_tokens=None,
        task_type=kind,
        capability=cap,
        policy_version="task-2",
        thinking_policy="on" if on else "off",
        thinking_effort=("max" if max_thinking else "standard")
        if (on and cap == "BOTH")
        else None,
        exception=exception,
        reasoning_requested=on if cap == "BOTH" else None,
        reasoning_effective="off" if cap == "ALWAYS_OFF" else "unknown",
        parameters=params,
    )


def preflight(p, kind, i, o):
    spec = policy(p, kind)
    maximum = (
        8000
        if p.vendor == "qwen" and p.model == CHAR
        else (
            934464
            if kind == "report"
            else 983616
            if kind == "interview"
            else 991808
        )
        if p.vendor == "qwen"
        else p.context_limit
    )
    if (
        i > maximum
        or i + o > p.context_limit
        or (p.vendor == "qwen" and o > (4096 if p.model == CHAR else 131072))
    ):
        raise FisherLabError(
            "INVALID_INPUT",
            f"输入上界 {i}，需另留 {o} 输出，超出 {p.model} 限制，未发送。",
        )
    return spec


def capture(raw):
    ctx = CURRENT.get()
    if ctx is None:
        return
    ctx["response_hash"] = hashlib.sha256(raw).hexdigest()
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            return
        for k in ("request_id", "id"):
            v = body.get(k)
            if (
                isinstance(v, str)
                and re.fullmatch("[A-Za-z0-9_.:-]{1,128}", v)
                and not v.startswith("sk-")
            ):
                ctx["request_id"] = v
                break
        details = (body.get("usage") or {}).get("completion_tokens_details") or {}
        n = details.get("reasoning_tokens")
        if type(n) == int and n >= 0:
            ctx["reasoning_tokens"] = n
            if n > 0:
                ctx.update(reasoning_effective="on", confirmation="usage")
    except (AttributeError, ValueError, RecursionError):
        pass
