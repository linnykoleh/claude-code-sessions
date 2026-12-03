"""Tests of the price table, the cost of a request and the `ccs stat prices` command."""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest

import ccs.stat
from ccs.stat import commands
from ccs.stat.commands import prices as prices_command
from ccs.stat.context import AppContext
from ccs.stat.pricing import ModelPrice, PriceTable, Rates
from ccs.stat.render.console import make_console

MTOK = 1_000_000


@pytest.fixture(scope="module")
def table() -> PriceTable:
    return PriceTable.load()


def cost(table: PriceTable, model: str, **tokens: int | str | None) -> float | None:
    """The cost of one request; tokens not named are zero."""
    kinds = {"input": 0, "output": 0, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0}
    extra = {key: tokens.pop(key) for key in ("speed", "geo", "web_search") if key in tokens}
    kinds.update(tokens)
    return table.cost(model, **kinds, **extra)


def test_opus_5_5_cost_matches_claude_code_formula(table):
    total = table.cost(
        "claude-opus-5-5",
        input=MTOK, output=MTOK, cache_write_5m=MTOK, cache_write_1h=MTOK, cache_read=MTOK,
    )
    assert total == pytest.approx(4 + 20 + 5 + 8 + 0.20)
    assert total == pytest.approx(37.2)


def test_cache_reads_use_model_specific_multiplier(table):
    reads = {
        "claude-opus-5-5": 0.20,
        "claude-fable-5-2": 0.20,
        "claude-fable-5": 1.0,
        "claude-opus-4-8": 0.50,
    }
    for model, per_mtok in reads.items():
        assert cost(table, model, cache_read=MTOK) == pytest.approx(per_mtok), model


def test_haiku_5_5_long_prompt_tier_applies_above_100k_prompt_tokens(table):
    at_limit = cost(table, "claude-haiku-5-5", input=100_000, output=MTOK)
    above = cost(table, "claude-haiku-5-5", input=100_001, output=MTOK)
    assert at_limit == pytest.approx(0.10 * 0.1 + 0.50)
    assert above == pytest.approx(0.50 * 0.100001 + 2.50)


def test_long_prompt_counts_cache_reads_and_writes_as_prompt(table):
    small = cost(table, "claude-haiku-5-5", input=10_000, cache_read=60_000, cache_write_5m=30_000)
    big = cost(table, "claude-haiku-5-5", input=10_000, cache_read=60_000, cache_write_5m=30_001)
    assert small == pytest.approx((10_000 * 0.10 + 60_000 * 0.01 + 30_000 * 0.125) / MTOK)
    assert big == pytest.approx((10_000 * 0.50 + 60_000 * 0.05 + 30_001 * 0.625) / MTOK)


def test_sonnet_4_5_switches_to_higher_rates_above_200k_prompt_tokens(table):
    assert cost(table, "claude-sonnet-4-5", input=200_000) == pytest.approx(0.6)
    assert cost(table, "claude-sonnet-4-5", input=200_001) == pytest.approx(200_001 * 6 / MTOK)


def test_fast_mode_uses_fast_rates_including_historical_opus_4_8(table):
    assert cost(table, "claude-opus-5-5", input=MTOK, output=MTOK, speed="fast") == pytest.approx(8 + 40)
    assert cost(table, "claude-fable-5-2", cache_read=MTOK, speed="fast") == pytest.approx(0.40)
    assert cost(table, "claude-opus-5", output=MTOK, speed="fast") == pytest.approx(50)
    # Opus 4.8 fast ended on 2026-11-30, but older transcripts still carry it.
    opus_4_8 = table.lookup("claude-opus-4-8")
    assert opus_4_8.fast_until == "2026-11-30"
    assert cost(table, "claude-opus-4-8", input=MTOK, output=MTOK, speed="fast") == pytest.approx(10 + 50)
    assert cost(table, "claude-opus-4-7", input=MTOK, output=MTOK, speed="fast") == pytest.approx(30 + 150)
    assert cost(table, "claude-opus-4-7", input=MTOK, output=MTOK, speed="standard") == pytest.approx(5 + 25)


def test_fast_speed_on_a_model_without_fast_rates_costs_the_standard_rates(table):
    assert cost(table, "claude-sonnet-5-5", output=MTOK, speed="fast") == pytest.approx(10)


def test_fast_suffix_in_the_model_id_means_fast_mode(table):
    assert table.normalize("claude-opus-5-5-fast") == "claude-opus-5-5"
    assert cost(table, "claude-opus-5-5-fast", output=MTOK) == pytest.approx(40)


def test_is_fast_reads_the_speed_or_the_suffix_and_rates_for_gives_the_rates_cost_charges(table):
    assert [table.is_fast("claude-opus-5-5-fast"), table.is_fast("claude-opus-5-5", "fast"),
            table.is_fast("claude-quartz-9-fast", "standard")] == [True, True, True]  # priced or not
    assert [table.is_fast("claude-opus-5-5"), table.is_fast("claude-opus-5-5", "standard")] == [False, False]
    opus, haiku, sonnet = (table.lookup(f"claude-{name}") for name in ("opus-5-5", "haiku-5-5", "sonnet-5-5"))
    assert table.rates_for("claude-opus-5-5-fast") == table.rates_for("claude-opus-5-5", speed="fast") == opus.fast
    assert table.rates_for("claude-opus-5-5", speed="standard", prompt_tokens=900_000) == opus.rates
    assert table.rates_for("claude-haiku-5-5", prompt_tokens=100_000) == haiku.rates
    assert table.rates_for("claude-haiku-5-5", prompt_tokens=100_001) == haiku.long_prompt[1]
    assert table.rates_for("claude-sonnet-5-5", speed="fast") == sonnet.rates  # no fast rates of its own
    assert table.rates_for("claude-quartz-9") is None and table.rates_for("<synthetic>") is None
    # Fast rates are flat across the window: a model with both tiers pays them above the long-prompt threshold too.
    both = ModelPrice("claude-test-1", "Test 1", "opus", 1_000_000, Rates(4, 20, 5, 8, 0.2),
                      (200_000, Rates(8, 30, 10, 16, 0.4)), Rates(8, 40, 10, 16, 0.2), None, False)
    tiered = PriceTable("2030-01-01", [both])
    assert tiered.rates_for("claude-test-1-fast", prompt_tokens=300_000) == both.fast
    assert tiered.rates_for("claude-test-1", prompt_tokens=300_000) == both.long_prompt[1]
    assert cost(tiered, "claude-test-1-fast", input=300_000, output=MTOK) == pytest.approx(0.3 * 8 + 40)
    assert cost(tiered, "claude-test-1", input=300_000, output=MTOK) == pytest.approx(0.3 * 8 + 30)


def test_us_inference_geo_adds_ten_percent_on_new_models_only(table):
    assert cost(table, "claude-opus-5-5", output=MTOK, geo="us") == pytest.approx(22.0)
    assert cost(table, "claude-opus-4-6", output=MTOK, geo="us") == pytest.approx(27.5)
    assert cost(table, "claude-opus-4-5", output=MTOK, geo="us") == pytest.approx(25.0)
    assert cost(table, "claude-sonnet-4-5", output=MTOK, geo="us") == pytest.approx(15.0)
    assert cost(table, "claude-opus-5-5", output=MTOK, geo="global") == pytest.approx(20.0)
    assert cost(table, "claude-opus-5-5", output=MTOK, geo=None) == pytest.approx(20.0)


def test_web_search_costs_a_cent_per_request(table):
    assert cost(table, "claude-opus-5-5", web_search=3) == pytest.approx(0.03)
    # The surcharge is added after the US multiplier, not multiplied by it.
    assert cost(table, "claude-opus-5-5", output=MTOK, geo="us", web_search=100) == pytest.approx(22.0 + 1.0)


@pytest.mark.parametrize(
    "model_id",
    [
        "claude-opus-4-5-20251101",
        "claude-opus-4-5",
        "Claude-Opus-4-5",
        "claude-opus-4-5[1m]",
        "claude-opus-4-5[2m]",
        "us.anthropic.claude-opus-4-5-20251101-v1:0",
        "anthropic.claude-opus-4-5-20251101-v1:0",
        "global.anthropic.claude-opus-4-5-20251101-v1:0",
        "claude-opus-4-5@20251101",
        "anthropic/claude-opus-4-5",
    ],
)
def test_model_ids_are_normalized(table, model_id):
    assert table.normalize(model_id) == "claude-opus-4-5"
    assert table.lookup(model_id).id == "claude-opus-4-5"


def test_model_ids_from_other_providers_and_variants_are_normalized(table):
    assert table.normalize("claude-opus-5-5[1m]") == "claude-opus-5-5"
    assert table.normalize("anthropic/claude-sonnet-4-6") == "claude-sonnet-4-6"
    assert table.lookup("claude-sonnet-4-5-20250929").display == "Sonnet 4.5"
    assert table.lookup("claude-3-5-haiku-20241022").family == "legacy"


def test_unknown_model_returns_none(table):
    assert cost(table, "claude-quartz-9", input=MTOK) is None
    assert cost(table, "opus", input=MTOK) is None
    assert cost(table, "", input=MTOK) is None
    assert table.lookup("claude-quartz-9") is None
    assert table.family("claude-quartz-9") == "other"
    assert table.context_window("claude-quartz-9") is None


def test_synthetic_model_costs_zero(table):
    assert cost(table, "<synthetic>") == 0.0
    assert cost(table, "<synthetic>", input=MTOK, output=MTOK, web_search=5) == 0.0


def test_families_and_context_windows_follow_the_table(table):
    families = {
        "claude-opus-5-5": "opus",
        "claude-sonnet-4-6": "sonnet",
        "claude-haiku-5-5": "haiku",
        "claude-fable-5-2": "fable",
        "claude-mythos-5-2": "mythos",
        "claude-mythos-preview": "mythos",
        "claude-3-opus-20240229": "legacy",
    }
    for model, family in families.items():
        assert table.family(model) == family, model
    assert table.context_window("claude-opus-5-5") == 1_000_000
    assert table.context_window("claude-opus-4-5") == 200_000
    assert table.context_window("claude-3-haiku") == 200_000


def test_mythos_preview_is_priced_like_fable_5(table):
    fable, preview = table.lookup("claude-fable-5"), table.lookup("claude-mythos-preview")
    assert preview.rates == fable.rates


def test_table_has_the_date_and_every_model_once(table):
    assert table.as_of == "2026-12-02"
    ids = [model.id for model in table.models()]
    assert len(ids) == len(set(ids))
    for needed in ("claude-opus-5-5", "claude-fable-5-2", "claude-opus-4-8", "claude-sonnet-5-5",
                   "claude-fable-5-1", "claude-haiku-5-5", "claude-3-haiku"):
        assert needed in ids


def test_every_rate_list_in_the_bundled_file_has_five_numbers():
    raw = json.loads(files("ccs.stat.pricing").joinpath("prices.json").read_text(encoding="utf-8"))
    assert raw["models"]
    for entry in raw["models"]:
        lists = [entry["rates"], entry.get("fast"), entry["long_prompt"][1] if "long_prompt" in entry else None]
        for rates in (r for r in lists if r is not None):
            assert len(rates) == 5, entry["id"]


def test_a_rate_list_of_the_wrong_length_is_refused():
    entry = {"id": "claude-test-1", "display": "Test 1", "family": "opus", "context_window": 200000,
             "rates": [1, 2, 1.25, 2]}
    with pytest.raises(ValueError, match="5 numbers"):
        PriceTable.from_dict({"schema_version": 1, "as_of": "2030-01-01", "models": [entry]})


def test_every_model_has_positive_rates_and_read_below_input(table):
    assert table.models()
    for model in table.models():
        tiers = [model.rates, model.fast, model.long_prompt[1] if model.long_prompt else None]
        for rates in (r for r in tiers if r is not None):
            values = [rates.input, rates.output, rates.cache_write_5m, rates.cache_write_1h, rates.cache_read]
            assert all(value > 0 for value in values), model.id
            assert rates.cache_read < rates.input, model.id
        assert model.context_window in (200_000, 1_000_000), model.id
        assert model.family in {"opus", "sonnet", "haiku", "fable", "mythos", "legacy"}, model.id
        assert (model.fast_until is None) or model.fast is not None, model.id


def test_cache_write_rates_are_consistent_with_the_input_rate(table):
    for model in table.models():
        assert model.rates.cache_write_5m == pytest.approx(model.rates.input * 1.25, rel=0.05), model.id
        assert model.rates.cache_write_1h == pytest.approx(model.rates.input * 2, rel=0.01), model.id


def test_new_models_have_the_geo_multiplier_and_old_ones_do_not(table):
    with_geo = {m.id for m in table.models() if m.geo_multiplier}
    assert {"claude-opus-4-6", "claude-opus-4-8", "claude-opus-5-5", "claude-sonnet-4-6", "claude-sonnet-5-5",
            "claude-haiku-5-5", "claude-fable-5-2", "claude-mythos-preview"} <= with_geo
    assert not {"claude-opus-4-5", "claude-opus-4-1", "claude-sonnet-4-5", "claude-haiku-4-5",
                "claude-3-opus"} & with_geo


def test_price_table_loads_from_a_file(tmp_path):
    custom = tmp_path / "prices.json"
    custom.write_text(json.dumps({
        "schema_version": 1,
        "as_of": "2030-01-01",
        "sources": ["test"],
        "modifiers": {"geo_us": 1.5, "web_search_per_request": 0.02},
        "models": [{"id": "claude-test-1", "display": "Test 1", "family": "opus", "context_window": 200000,
                    "rates": [1, 2, 1.25, 2, 0.1], "geo_multiplier": True}],
    }))
    loaded = PriceTable.load(custom)
    assert loaded.as_of == "2030-01-01"
    assert [m.id for m in loaded.models()] == ["claude-test-1"]
    assert loaded.cost("claude-test-1", input=MTOK, output=0, cache_write_5m=0, cache_write_1h=0, cache_read=0,
                       geo="us", web_search=1) == pytest.approx(1.5 + 0.02)


def test_unsupported_schema_version_is_refused(tmp_path):
    custom = tmp_path / "prices.json"
    custom.write_text(json.dumps({"schema_version": 99, "as_of": "2030-01-01", "models": []}))
    with pytest.raises(ValueError, match="schema"):
        PriceTable.load(custom)


def test_prices_command_lists_models_and_date(table):
    console = make_console(color="never", width=120, file=io.StringIO(), record=True)
    console.print(prices_command.render_prices(table))
    text = console.export_text()
    for display in ("Opus 5.5", "Fable 5.2", "Sonnet 5.5", "Haiku 5.5", "Opus 4.8", "Mythos Preview"):
        assert display in text, display
    assert "as of 2026-12-02" in text
    assert "18.75" in text  # a rate with a fraction is not rounded
    assert "0.125" in text
    assert "1M" in text and "200K" in text
    assert "2026-11-30" in text  # when the Opus 4.8 fast rates ended


@pytest.mark.parametrize("width", [60, 68, 69, 84, 85, 110, 111, 120, 200])
def test_prices_table_never_cuts_a_number_short_on_a_narrow_terminal(table, width):
    console = make_console(color="never", width=width, file=io.StringIO(), record=True)
    console.print(prices_command.render_prices(table, width))
    text = console.export_text()
    assert "…" not in text
    assert max(len(line) for line in text.splitlines()) <= width
    for shown in ("Mythos Preview", "0.125", "18.75", "as of 2026-12-02"):
        assert shown in text, shown


def test_prices_table_shows_fewer_columns_on_a_narrow_terminal(table):
    def columns(width: int) -> str:
        console = make_console(color="never", width=width, file=io.StringIO(), record=True)
        console.print(prices_command.render_prices(table, width))
        return next(line for line in console.export_text().splitlines() if "Model" in line)

    assert "Notes" in columns(120) and "Fast" in columns(120) and "Window" in columns(120)
    assert "Notes" not in columns(90) and "Fast" in columns(90)
    assert "Fast" not in columns(75) and "Window" in columns(75)
    assert "Window" not in columns(60) and "Read" in columns(60)


def test_prices_command_prints_the_table_on_the_context_console(table, capsys):
    args = argparse.Namespace(json=False, color="never", width=120)
    ctx = AppContext.from_args(args)
    assert prices_command.run(ctx, args) == 0
    out = capsys.readouterr().out
    assert "Opus 5.5" in out
    assert "as of 2026-12-02" in out
    assert "\x1b" not in out


def test_prices_caption_does_not_name_the_models_that_have_the_geo_multiplier():
    custom = PriceTable.from_dict({
        "schema_version": 1,
        "as_of": "2030-01-01",
        "modifiers": {"geo_us": 1.5, "web_search_per_request": 0.02},
        "models": [{"id": "claude-test-1", "display": "Test 1", "family": "opus", "context_window": 200000,
                    "rates": [1, 2, 1.25, 2, 0.1], "geo_multiplier": True}],
    })
    console = make_console(color="never", width=120, file=io.StringIO(), record=True)
    console.print(prices_command.render_prices(custom))
    text = " ".join(console.export_text().split())  # the caption wraps under a narrow table
    assert "US inference geo x1.5 where flagged" in text
    assert "4.6" not in text


def test_prices_command_json_has_every_model_and_the_modifiers(table, capsys):
    ctx = AppContext.from_args(argparse.Namespace(json=True))
    assert prices_command.run(ctx, argparse.Namespace(json=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["as_of"] == "2026-12-02"
    assert data["modifiers"] == {"geo_us": 1.1, "web_search_per_request": 0.01}
    by_id = {m["id"]: m for m in data["models"]}
    assert set(by_id) == {m.id for m in table.models()}
    opus = by_id["claude-opus-5-5"]
    assert opus["rates"] == {"input": 4, "output": 20, "cache_write_5m": 5, "cache_write_1h": 8, "cache_read": 0.2}
    assert opus["fast"]["output"] == 40
    assert by_id["claude-haiku-5-5"]["long_prompt"]["above"] == 100_000
    assert by_id["claude-opus-4-8"]["fast_until"] == "2026-11-30"


def test_prices_command_follows_the_command_contract():
    for attribute in commands.REQUIRED:
        assert hasattr(prices_command, attribute), attribute
    assert prices_command.NAME == "prices"
    assert prices_command.NEEDS_DATA is False
    parser = argparse.ArgumentParser()
    prices_command.add_arguments(parser)


@pytest.mark.parametrize("module", ["ccs.stat.pricing", "ccs.stat.commands.prices"])
def test_importing_the_pricing_code_does_not_load_rich(module):
    src = str(Path(ccs.stat.__file__).resolve().parents[2])
    code = f"import sys, {module}; sys.exit(1 if 'rich' in sys.modules else 0)"
    env = {**os.environ, "PYTHONPATH": src}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
