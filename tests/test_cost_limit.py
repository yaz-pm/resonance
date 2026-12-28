"""The dollar limit on a run: enforced before each call, not just estimated."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from typer.testing import CliRunner

from resonance import config, pricing
from resonance.cli import app
from resonance.extract import CappedLLM, ModelReply

ASK = dict(model="claude-opus-5-5", system="s", user="u", max_tokens=32_000, effort="high", output_type=dict)


class Costly:
    """Every call uses its whole output limit, and a fallback model re-runs it: the worst case."""

    def __init__(self):
        self.count = 0

    def call(self, *, model, max_tokens, **_):
        self.count += 1
        return ModelReply("ok", 3_000, 2 * max_tokens, usage_by_model={model: [3_000, max_tokens], "claude-opus-5-5 ": [3_000, max_tokens]})


@pytest.mark.parametrize("workers", [1, 4])
def test_the_worst_case_never_passes_the_limit(workers):
    inner = Costly()
    llm = CappedLLM(inner, 3.00)
    with ThreadPoolExecutor(workers) as pool:
        replies = list(pool.map(lambda _: llm.call(**ASK), range(8)))
    assert 0 < llm.spent <= 3.00 and inner.count == 2
    assert all("could pass the $3.00 limit" in r.error for r in replies if r.result is None)


def test_calls_wait_for_room_instead_of_failing():
    class Cheap:
        def call(self, **_):
            return ModelReply("ok", 100, 100)
    llm = CappedLLM(Cheap(), 3.00)
    with ThreadPoolExecutor(4) as pool:
        assert all(r.result == "ok" for r in pool.map(lambda _: llm.call(**ASK), range(20)))


def test_a_call_that_dies_is_counted_at_its_most():
    class Dies:
        def call(self, **_):
            raise RuntimeError("boom")
    llm = CappedLLM(Dies(), 3.00)
    with pytest.raises(RuntimeError):
        llm.call(**ASK)
    assert llm.spent > pricing.model_cost("claude-opus-5-5", 0, 32_000)


def test_run_stops_at_max_cost_and_says_so(fake_api, tmp_path):
    (tmp_path / "about_me.md").write_text("I fixed a broken intake process.")
    args = ["run", "--linkedin", "https://www.linkedin.com/in/example-founder/", "--goal", "A call", "--yes"]
    result = CliRunner().invoke(app, [*args, "--max-cost", "1.00"])
    assert result.exit_code == 1 and "the next call could pass the $1.00 limit" in result.output
    run = next((tmp_path / "data/people/example-founder/runs").iterdir())
    record = json.loads((run / "run.json").read_text())
    assert record["total_cost_usd"] <= 1.00 and record["estimate_usd"]["at_most"] == 1.00


def test_default_limit():
    assert config.MAX_RUN_COST == 3.00
