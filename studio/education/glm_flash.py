"""Public catalog entry; never substitutes models or looks up keys."""
MODEL = "glm-4.7-flash"
HOST = "open.bigmodel.cn"
ENDPOINT = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
PRESET = "glm_flash"
CATALOG = "https://docs.bigmodel.cn/cn/guide/models/free/glm-4.7-flash"
VERSION = "bigmodel-free-glm-4.7-flash-reviewed-2026-12-30"

def rates():
    return dict(currency="CNY", fx=1, price_in=0, price_out=0, cached=0, version=VERSION, source=CATALOG)

def permits_zero(model, meta):
    return bool(isinstance(meta, dict) and model == MODEL and meta.get("preset") == PRESET
                and meta.get("vendor") == "compatible" and meta.get("host") == HOST
                and meta.get("endpoint") == ENDPOINT and meta.get("price") == rates())
