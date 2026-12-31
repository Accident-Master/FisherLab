"""Chat Completions adapters. Only normalized public metadata is persistable."""

import os, re, json
from .. import glm_flash
from . import capability as cap
from urllib.parse import urlsplit
from ..deepseek_provider import (
    DeepSeekProvider,
    PRICING_CATALOG,
    OFFICIAL_DEEPSEEK_URL,
    _post_without_redirects,
    estimate_cost_micro_cny,
)
from .commands import FisherLabError, payload_digest

OFFICIAL = {
    "qwen": cap.URL,
    "deepseek": OFFICIAL_DEEPSEEK_URL,
    "openai": "https://api.openai.com/v1/chat/completions",
}


def check(ok, msg):
    if not ok:
        raise FisherLabError("INVALID_INPUT", msg)


def target(d):
    vendor = d.get("vendor", "deepseek")
    check(vendor in (*OFFICIAL, "compatible"), "暂仅支持 Chat Completions JSON 接口。")
    url = OFFICIAL.get(vendor) or str(d.get("endpoint", "")).strip().rstrip("/")
    check(
        re.fullmatch(r"[A-Za-z0-9:/._\[\]-]{1,300}", url),
        "请输入 HTTPS 地址，不含密钥、参数或片段。",
    )
    try:
        u = urlsplit(url)
        host = u.hostname
        port = u.port
    except ValueError:
        raise FisherLabError("INVALID_INPUT", "地址格式无效。") from None
    check(
        host
        and "sk-" not in url.lower()
        and ".." not in url
        and not u.netloc.endswith(":"),
        "请核对服务地址。",
    )
    check(
        u.scheme == "https"
        or (
            u.scheme == "http"
            and d.get("local") is True
            and host in ("127.0.0.1", "::1")
        ),
        "仅显式选择本机服务时可使用 HTTP 回环地址。",
    )
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    return vendor, url, u.netloc


def validate_config(d, prev, qa):
    fixed_glm = d.get("vendor") == glm_flash.PRESET
    if fixed_glm:
        check(
            d.get("model") == glm_flash.MODEL
            and d.get("endpoint") in (None, "", glm_flash.ENDPOINT)
            and not d.get("local"),
            "智谱免费预设仅限官方地址和 glm-4.7-flash。",
        )
        check(
            d.get("free_confirmed") is True,
            "请先核对并确认智谱官方免费目录；不会切换至付费模型。",
        )
        d = {**d, "vendor": "compatible", "endpoint": glm_flash.ENDPOINT}
    vendor, url, host = target(d)
    model = str(d.get("model", "")).strip()
    check(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,119}", model)
        and not model.startswith("sk-"),
        "请填写有效的模型 ID。",
    )
    same = vendor == prev.get("vendor", "deepseek") and url == prev.get(
        "endpoint", OFFICIAL["deepseek"]
    )
    key = d.get("key", "")
    check(isinstance(key, str), "凭证无效。")
    key = key.strip() or (prev.get("key") if same else None)
    env = (
        vendor == "deepseek"
        and not qa
        and not prev.get("disable_env")
        and os.getenv("DEEPSEEK_API_KEY")
    )
    check(
        (key and re.fullmatch(r"[!-~]{1,512}", key)) or (not key and env),
        "请为当前服务地址单独提供凭证。",
    )
    cash = d.get("budget", {}).get("max_cost_micro_cny")
    check(type(cash) == int and 0 <= cash <= 10**12, "请设置非负实验金额。")
    if vendor == "qwen":
        check(
            model in cap.BANDS
            and not d.get("local")
            and d.get("endpoint") in ("", None, cap.URL),
            "仅支持百炼北京官方千问预设。",
        )
        rate = cap.rates(model)
    elif fixed_glm:
        rate = glm_flash.rates()
    elif vendor == "deepseek":
        check(
            model in PRICING_CATALOG and "cached_input" in PRICING_CATALOG[model],
            "当前模型未核定价格。",
        )
        p = PRICING_CATALOG[model]
        rate = dict(
            currency="CNY",
            fx=1,
            price_in=p["input_cny_per_1m_est"],
            price_out=p["output_cny_per_1m_est"],
            cached=p["cached_input"],
            version=p["reviewed_at"],
        )
    else:
        currency = d.get("currency", "CNY")
        check(currency in ("USD", "CNY"), "请确认计价币种。")

        def number(k):
            try:
                x = float(d[k])
            except (ValueError, KeyError, TypeError):
                x = 0
            check(
                0 < x <= 100000,
                "单价或换算汇率未知，已在本机停止。请按服务商最新报价填写。",
            )
            return x

        rate = dict(
            currency=currency,
            fx=number("fx") if currency == "USD" else 1,
            price_in=number("price_in"),
            price_out=number("price_out"),
        )
        rate.update(
            cached=rate["price_in"], version="manual-" + payload_digest(rate)[:12]
        )
    return dict(
        vendor=vendor,
        model=model,
        host=host,
        endpoint=url,
        local=d.get("local") is True,
        key=key,
        disable_env=bool(prev.get("disable_env")) or vendor != "deepseek",
        rates=rate,
        context=(8192 if model == cap.CHAR else 1000000)
        if vendor == "qwen"
        else 131072
        if vendor == "deepseek" or fixed_glm
        else 32768,
        exception=d.get("exception") is True,
        interview_flash=d.get("interview_flash") is True
        and vendor == "qwen"
        and model == cap.CHAR,
        output=768,
        concurrency=1 if fixed_glm else (8 if vendor=="deepseek" and model=="deepseek-flash" else 2),
        **({"preset": glm_flash.PRESET} if fixed_glm else {}),
        budget=dict(max_cost_micro_cny=cash),
        **{k: d.get(k) is True for k in ("paid", "memory", "sources")},
    )


def validate_expert_config(d, prev_expert=None, sim_opts=None, qa=False):
    """Validate independent expert-report model config (defaults to deepseek-flash max, ¥1.00)."""
    prev_expert = prev_expert or {}
    sim_opts = sim_opts or {}
    vendor_raw = d.get("vendor") or prev_expert.get("vendor") or "deepseek"
    if vendor_raw == "compatible" and d.get("preset") == glm_flash.PRESET:
        vendor_raw = glm_flash.PRESET
    model_raw = str(d.get("model") or prev_expert.get("model") or (
        glm_flash.MODEL if vendor_raw == glm_flash.PRESET else "deepseek-flash"
    )).strip()
    endpoint_raw = d.get("endpoint")
    if endpoint_raw is None and prev_expert.get("vendor") == vendor_raw:
        endpoint_raw = prev_expert.get("endpoint")
    # Reuse key from prev_expert or sim_opts only when vendor + endpoint match.
    candidate_d = {**d, "vendor": vendor_raw, "model": model_raw}
    if endpoint_raw is not None:
        candidate_d["endpoint"] = endpoint_raw
    if "budget" not in candidate_d:
        cash_prev = (prev_expert.get("budget") or {}).get("max_cost_micro_cny")
        candidate_d["budget"] = dict(
            max_cost_micro_cny=1_000_000 if cash_prev is None else cash_prev
        )
    if candidate_d.get("key") is None:
        candidate_d["key"] = ""
    # Resolve target URL to decide whether sim_opts key matches safely.
    probe_vendor, probe_url, _ = target(
        {
            **candidate_d,
            "vendor": "compatible" if vendor_raw == glm_flash.PRESET else vendor_raw,
            "endpoint": glm_flash.ENDPOINT if vendor_raw == glm_flash.PRESET else endpoint_raw or "",
        }
    )
    prev_url = prev_expert.get("endpoint")
    sim_url = sim_opts.get("endpoint")
    same_prev = (
        prev_expert.get("vendor") == probe_vendor
        and prev_url == probe_url
        and bool(prev_expert.get("key"))
    )
    same_sim = (
        d.get("use_sim_key", True) is not False
        and sim_opts.get("vendor") == probe_vendor
        and sim_url == probe_url
        and bool(sim_opts.get("key"))
    )
    key_source = "none"
    explicit = str(candidate_d.get("key", "")).strip()
    fallback_prev = prev_expert
    if explicit:
        key_source = "explicit"
    elif same_prev:
        key_source = "expert_saved"
    elif same_sim:
        key_source = "sim_reused"
        fallback_prev = {
            **prev_expert,
            "vendor": sim_opts.get("vendor"),
            "endpoint": sim_opts.get("endpoint"),
            "key": sim_opts.get("key"),
        }
    elif (
        probe_vendor == "deepseek"
        and not qa
        and not prev_expert.get("disable_env")
        and os.getenv("DEEPSEEK_API_KEY")
    ):
        key_source = "env"
    if d.get("paid") is None:
        candidate_d["paid"] = prev_expert.get("paid", False)
    if d.get("free_confirmed") is None and vendor_raw == glm_flash.PRESET:
        candidate_d["free_confirmed"] = prev_expert.get("preset") == glm_flash.PRESET
    cfg = validate_config(candidate_d, fallback_prev, qa)
    # Enforce report thinking capability policy (blocks qwen-flash-character unless exception=True).
    class _PolicyProbe:
        vendor = cfg["vendor"]
        model = cfg["model"]
        fixed_glm = cfg.get("preset") == glm_flash.PRESET
        exception = cfg.get("exception", False)

    spec = cap.policy(_PolicyProbe(), "report")
    cfg.update(
        key_source=key_source,
        allow_argoism=d.get("allow_argoism", prev_expert.get("allow_argoism", True)) is not False,
        disable_env=bool(prev_expert.get("disable_env")) if not explicit else False,
        thinking_policy=spec.get("thinking_policy"),
        thinking_effort=spec.get("thinking_effort"),
    )
    return cfg


def public_expert_config(opts):
    if not opts:
        return dict(
            vendor="deepseek",
            host="api.deepseek.com",
            model="deepseek-flash",
            endpoint=OFFICIAL["deepseek"],
            paid=False,
            allow_argoism=True,
            exception=False,
            budget=dict(max_cost_micro_cny=1_000_000),
            key_source="none",
            configured=False,
            thinking_policy="on",
            thinking_effort="max",
        )
    out = {
        k: v
        for k, v in opts.items()
        if k not in ("key", "context", "output", "concurrency", "disable_env")
    }
    out["configured"] = bool(opts.get("key") or opts.get("key_source") == "env")
    return out


def identity(opts):
    return {k: opts.get(k) for k in ("vendor", "host", "model", "rates", "endpoint")}


def check_switch(c, exp, new, confirm=False):
    row = c.execute("select settings from lab_config where exp=?", (exp,)).fetchone()
    meta = json.loads(row[0]) if row else {}
    before = meta.get("provider")
    if before is None and meta.get("model"):
        before = dict(
            identity(new),
            vendor="deepseek",
            host="api.deepseek.com",
            model=meta["model"],
            endpoint=OFFICIAL["deepseek"],
        )
    if before and before != identity(new):
        check(False, "实验已冻结服务目标和价格，比较其他模型请复制新建。")
    if before is None or confirm:
        meta.update(provider=identity(new), model=new["model"])
        c.execute(
            "insert or replace into lab_config values(?,?)", (exp, json.dumps(meta))
        )


class Adapter(DeepSeekProvider):
    capabilities = dict(
        protocol="chat.completions",
        structured="json_object",
        token_stream=False,
        cancel="between_requests",
    )
    validate_config = staticmethod(validate_config)

    def __init__(self, opts, transport=None):
        vendor, url, host = target(opts)
        rates = opts["rates"]
        if vendor == "qwen":
            check(
                opts.get("endpoint") == cap.URL
                and opts["model"] in cap.BANDS
                and rates == cap.rates(opts["model"]),
                "百炼目标或版本变化，需重新确认。",
            )
        self.authorized_scope = {
            k: opts.get(k, False)
            for k in ("memory", "sources", "exception", "interview_flash")
        }
        self.exception = opts.get("exception", False)
        self.revoked = lambda: not opts.get("paid", False)
        official = vendor == "deepseek"
        fixed_glm = opts.get("preset") == glm_flash.PRESET
        if fixed_glm:
            check(
                vendor == "compatible"
                and url == glm_flash.ENDPOINT
                and opts.get("model") == glm_flash.MODEL
                and rates == glm_flash.rates(),
                "免费预设校验失败，未发送。",
            )
        check(official or opts.get("key"), "请提供此服务的凭证。")
        super().__init__(
            api_key=opts.get("key"),
            model=opts["model"],
            max_output_tokens=opts["output"],
            disable_thinking=official or fixed_glm,
            transport=transport,
            timeout_s=60,
            in_price_per_1m_cny=None if official else rates["price_in"] * rates["fx"],
            out_price_per_1m_cny=None if official else rates["price_out"] * rates["fx"],
        )
        self.vendor = vendor
        self.fixed_glm = fixed_glm
        self.endpoint = url
        self.context_limit = opts["context"]
        self.metadata = dict(
            vendor=vendor,
            host=host,
            price=rates,
            mode="injected" if transport else "live",
            **({"preset": glm_flash.PRESET, "endpoint": url} if fixed_glm else {}),
        )
        if not transport and not official:

            def send(dest, *args):
                if dest != url:
                    raise ValueError("target mismatch")
                return _post_without_redirects(dest, *args)

            self._transport = send

    def estimate_cost(self, size, out):
        if self.vendor == "qwen":
            return cap.micro(self.model, size, out)
        return estimate_cost_micro_cny(size, out, self.in_price, self.out_price)

    def _call_json(self, messages, *, max_output_tokens):
        from ..deepseek_provider import input_bound

        ctx = cap.CURRENT.get()
        if ctx is None:
            ctx = dict(kind="decision")
        kind = ctx["kind"]
        if self.vendor == "qwen" and kind == "decision" and not ctx.get("social"):
            pid, rnd = ctx.get("pid"), ctx.get("round")
            messages = [dict(m) for m in messages]
            content = messages[0]["content"]
            schema_tail = '"private_reflection":"30至100字"}'
            if schema_tail in content:
                content = content.replace(
                    schema_tail,
                    f'"private_reflection":"30至100字","person_id":{json.dumps(pid)},"round":{json.dumps(rnd)}}}',
                    1,
                )
            marker = "合法示例："
            if marker in content:
                head, ex_str = content.rsplit(marker, 1)
                try:
                    ex_obj, end_idx = json.JSONDecoder().raw_decode(ex_str.lstrip())
                    if isinstance(ex_obj, dict):
                        ex_obj["person_id"] = pid
                        ex_obj["round"] = rnd
                        tail = ex_str.lstrip()[end_idx:]
                        content = (
                            head + marker + json.dumps(ex_obj, ensure_ascii=False) + tail
                        )
                except ValueError:
                    pass
            messages[0]["content"] = (
                content
                + f' 额外必填：JSON 顶层必须原样包含 "person_id":{json.dumps(pid)} 和整数 "round":{json.dumps(rnd)}（不可省略、不可加引号、不可填邻居编号）。'
            )
            if len(messages) >= 2 and messages[1].get("role") == "user":
                try:
                    u_obj = json.loads(messages[1]["content"])
                    if isinstance(u_obj, dict):
                        u_obj["person_id"] = pid
                        u_obj["round"] = rnd
                        messages[1]["content"] = json.dumps(u_obj, ensure_ascii=False)
                        if self.model == cap.CHAR:
                            ctx["decision_temp"] = 0.4
                        if self.model == cap.FLASH and pid is not None and type(rnd) is int:
                            vis_ids = sorted(
                                {
                                    str(r.get("id", ""))
                                    for r in (u_obj.get("visible_receipts") or [])[:8]
                                    if r.get("id")
                                }
                            )
                            a_comm = list(u_obj.get("allowed_comm") or ["silent"])
                            a_svc = list(u_obj.get("allowed_service") or ["none"])
                            a_tgt = sorted(
                                {"", *[str(t) for t in (u_obj.get("allowed_targets") or ["institution"])]}
                            )
                            ev_schema = (
                                {
                                    "type": "array",
                                    "items": {"type": "string", "enum": vis_ids},
                                    "maxItems": 3,
                                }
                                if vis_ids
                                else {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "maxItems": 0,
                                }
                            )
                            ctx["decision_schema"] = {
                                "type": "json_schema",
                                "json_schema": {
                                    "name": "fl_decision",
                                    "strict": True,
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "communication": {"type": "string", "enum": a_comm},
                                            "text": {"type": "string"},
                                            "target_id": {"type": "string", "enum": a_tgt},
                                            "service_action": {"type": "string", "enum": a_svc},
                                            "evidence_ids": ev_schema,
                                            "reason_code": {"type": "string"},
                                            "private_reflection": {"type": "string"},
                                            "person_id": {"type": "string", "enum": [pid]},
                                            "round": {"type": "integer", "enum": [rnd]},
                                        },
                                        "required": [
                                            "communication",
                                            "text",
                                            "target_id",
                                            "service_action",
                                            "evidence_ids",
                                            "reason_code",
                                            "private_reflection",
                                            "person_id",
                                            "round",
                                        ],
                                        "additionalProperties": False,
                                    },
                                },
                            }
                except ValueError:
                    pass
        ctx.update(cap.preflight(self, kind, input_bound(messages), max_output_tokens))
        token = cap.CURRENT.set(ctx)
        try:
            parsed, meta = super()._call_json(
                messages, max_output_tokens=max_output_tokens
            )
            if parsed is not None and self.vendor == "qwen" and kind == "decision" and not ctx.get("social"):
                got_pid = (
                    parsed.pop("person_id", None) if isinstance(parsed, dict) else None
                )
                got_rnd = (
                    parsed.pop("round", None) if isinstance(parsed, dict) else None
                )
                if (
                    not isinstance(parsed, dict)
                    or got_pid != ctx.get("pid")
                    or type(got_rnd) is not int
                    or got_rnd != ctx.get("round")
                ):
                    ctx["repair_hint"] = (
                        f'顶层必须原样包含 "person_id":{json.dumps(ctx.get("pid"))} 和整数 "round":{json.dumps(ctx.get("round"))}（不可省略、不可加引号、不可填邻居编号）。'
                    )
                    meta.status, meta.reason, meta.detail = (
                        "fallback",
                        "invalid_output",
                        "居民或轮次不匹配。",
                    )
                    return None, meta
            return parsed, meta
        finally:
            cap.CURRENT.reset(token)

    def task(self, kind, fn, *a, **kw):
        if cap.CURRENT.get() is not None:
            return fn(*a, **kw)
        task = a[0] if a else {}
        tok = cap.CURRENT.set(
            dict(kind=kind, pid=task.get("person_id"), round=task.get("round"))
        )
        try:
            return fn(*a, **kw)
        finally:
            cap.CURRENT.reset(tok)

    def probe(self):
        return self.task(
            "probe",
            self.probe_connection,
        )

    def decide(self, *a, **kw):
        return self.task("decision", self.generate_fl_decision, *a, **kw)

    def interview(self, *a, **kw):
        return self.task("interview", self.generate_fl_interview, *a, **kw)

    def answer_survey(self, *a, **kw):
        return self.task("survey", self.generate_fl_survey, *a, **kw)
