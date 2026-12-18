"""DeepSeek's own model ids are in the table with the ratios of DeepSeek's price list
(https://api-docs.deepseek.com/quick_start/pricing, read 2026-12-17), so a dsh session on its
`deepseek-official` provider is priced by its model. Before, it was priced on the fallback curve
(cache hit 0.10x input, output 6x), five times DeepSeek Flash's cache-hit ratio of 0.02x, which
is most of an agent session's tokens."""
import pytest

from tokeneconomizer import pricing
from tokeneconomizer.plugin import accounting

# id, input on a cache miss, input on a cache hit, output: USD per 1M tokens at the peak rate.
# Off-peak hours halve every price, so the ratios are the same then.
PRICES = [
    ("deepseek-flash",               0.30, 0.006, 1.20),
    # Older names the API still accepts, billed at the Flash price.
    ("deepseek-v4-flash",            0.30, 0.006, 1.20),
    ("deepseek-v4-flash-vision-exp", 0.30, 0.006, 1.20),
    ("deepseek-v4-pro",              1.32, 0.044, 3.96),
]

USAGE = {"input_tokens": 800, "cache_read_input_tokens": 20000,
         "cache_creation_input_tokens": 0, "output_tokens": 300}


@pytest.mark.parametrize("model, miss, hit, out", PRICES)
def test_a_deepseek_models_weights_are_its_prices_over_its_cache_miss_price(model, miss, hit,
                                                                             out):
    w = pricing.weights_for({"model": model})
    assert w["input"] == 1.0
    assert w["cache_read"] == pytest.approx(hit / miss, rel=1e-2)
    assert w["output"] == pytest.approx(out / miss, rel=1e-3)
    # DeepSeek has no cache-write price: a prompt token is a hit or a miss, and a miss is
    # billed as fresh input.
    assert w["cache_write"] == 1.0


@pytest.mark.parametrize("model", [p[0] for p in PRICES] + ["deepseek-official/deepseek-flash"])
def test_a_session_on_deepseeks_own_ids_is_priced_by_the_model(model):
    eff, priced_by = accounting.effective(dict(USAGE, model=model))
    assert priced_by == "model"
    if model.endswith("deepseek-flash"):
        assert eff == pytest.approx(800 + 20000 * 0.02 + 300 * 4.0)


def test_a_deepseek_model_the_list_does_not_name_still_falls_back():
    # A router's own name for a DeepSeek model (dsh through opencode-go) is not DeepSeek's id;
    # its price is the router's, so it is not guessed from the family.
    with pytest.raises(ValueError):
        pricing.weights_for({"model": "opencode-go/deepseek-v4.1-flash"})
    assert accounting.effective(dict(USAGE, model="opencode-go/deepseek-v4.1-flash"))[1] == \
        "fallback"
