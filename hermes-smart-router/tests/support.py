import importlib.util
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]


def load_package():
    if "hermes_smart_router" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "hermes_smart_router", PACKAGE_DIR / "__init__.py", submodule_search_locations=[str(PACKAGE_DIR)])
        module = importlib.util.module_from_spec(spec)
        sys.modules["hermes_smart_router"] = module
        spec.loader.exec_module(module)
    return sys.modules["hermes_smart_router"]


load_package()

LUNA, SOL, ASTRA = "gpt-6-luna", "gpt-6.2-sol", "gpt-6.3-astra"
TERRA = "gpt-6.1-terra"
# (cache read, cache write, output) USD per 1M tokens, mirroring official rates below 272K.
RATES = {
    LUNA: (0.01, 0.125, 0.50),
    TERRA: (0.05, 1.25, 5.00),
    SOL: (0.10, 2.50, 10.00),
    ASTRA: (0.40, 10.00, 40.00),
}
CTX = {
    LUNA: 272_000,
    TERRA: 500_000,
    SOL: 500_000,
    ASTRA: 272_000,
    LUNA + "-900k": 900_000,
    SOL + "-900k": 900_000,
    ASTRA + "-900k": 900_000,
}


def fake_price(model, prompt, cached, output):
    base = model.removesuffix("-900k")
    if base not in RATES:
        return None
    read, write, out = RATES[base]
    cached = min(cached, prompt)
    return (cached * read + (prompt - cached) * write + output * out) / 1e6


def fake_context_window(model):
    return CTX.get(model, 272_000)


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def fake_classify(history, message, session_id):
    text = message if isinstance(message, str) else ""
    if text.startswith(("Refactor", "Run a security")):
        return "heavy", 0.9
    if text.startswith(("Explain", "Check the portal")):
        return "standard", 0.15
    return "light", 0.0
