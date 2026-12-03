"""`ccs stat prices update` and the price cache it writes, the checks a price file must pass, the width of the price
table, and scripts/check_prices.py. Nothing here uses the network: a fake opener stands in for urlopen and a pasted
page for the official pricing page. Every test has a cache folder of its own (conftest), so none reads or writes a
real one."""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import subprocess
import sys
import urllib.error
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

import ccs.stat
from ccs.stat import commands
from ccs.stat.cli import main
from ccs.stat.commands import prices as prices_command
from ccs.stat.pricing import PriceTable
from ccs.stat.pricing.pricing import CACHE_NAME, LITELLM_URL, cache_path
from ccs.stat.render.console import make_console

MTOK = 1_000_000
BUNDLED = PriceTable.bundled()  # the shipped table alone, whatever cache this machine has
# a day after the shipped table was made: a cache of that day is newer than the table, as a real update would be
FETCHED = (date.fromisoformat(BUNDLED.as_of) + timedelta(days=3)).isoformat()


def litellm_row(input_, output, write_5m, write_1h, read, *, provider="anthropic", window=1_000_000, us=True, **more):
    """A row of LiteLLM's price list: USD per token, as LiteLLM writes it."""
    row = {
        "litellm_provider": provider,
        "mode": "chat",
        "max_input_tokens": window,
        "input_cost_per_token": input_ / MTOK,
        "output_cost_per_token": output / MTOK,
        "cache_creation_input_token_cost": write_5m / MTOK,
        "cache_creation_input_token_cost_above_1hr": write_1h / MTOK,
        "cache_read_input_token_cost": read / MTOK,
    }
    if us:
        row["provider_specific_entry"] = {"us": 1.1}
    return {**row, **more}


def without_field(field: str) -> dict:
    return {key: value for key, value in litellm_row(6, 30, 7.5, 12, 0.6).items() if key != field}


def feed() -> dict:
    """What LiteLLM serves, cut down: a new model with a dated alias, a bundled model whose price fell, a bundled model
    that did not change, and rows that are not first-party Claude."""
    return {
        "sample_spec": {"litellm_provider": "one of https://docs.litellm.ai/docs/providers", "mode": "one of chat"},
        "claude-opus-9-9": litellm_row(6, 30, 7.5, 12, 0.6),
        "claude-opus-9-9-20270101": litellm_row(6, 30, 7.5, 12, 0.6),
        "claude-opus-5-5": litellm_row(3, 15, 3.75, 6, 0.15),
        "claude-haiku-4-5": litellm_row(1, 5, 1.25, 2, 0.1, window=200_000, us=False),
        "anthropic.claude-opus-9-9-v1:0": litellm_row(60, 300, 75, 120, 6, provider="bedrock"),
        "gpt-9": {"litellm_provider": "openai", "input_cost_per_token": 1e-06, "output_cost_per_token": 2e-06},
    }


class FakeOpener:
    """Stands in for urlopen: gives `body` for any request and remembers what it was asked."""

    def __init__(self, body: bytes | Exception):
        self.body = body
        self.calls: list[tuple[str, float | None]] = []

    def __call__(self, request, timeout=None):
        self.calls.append((request.full_url, timeout))
        if isinstance(self.body, Exception):
            raise self.body
        return io.BytesIO(self.body)


def serving(data) -> FakeOpener:
    return FakeOpener(json.dumps(data).encode())


@pytest.fixture(autouse=True)
def only_the_prices_command(monkeypatch):
    """The CLI runs with the prices command alone, so another command that is being written cannot break these tests."""
    monkeypatch.setattr(commands, "discover", lambda: [prices_command])


@pytest.fixture
def at_fetch_day(monkeypatch):
    monkeypatch.setenv("CCSTAT_NOW", f"{FETCHED}T10:00:00+00:00")


@pytest.fixture
def network(monkeypatch):
    """network(opener) makes `ccs stat prices update` use the fake opener."""

    def install(opener: FakeOpener) -> FakeOpener:
        monkeypatch.setattr(prices_command, "_urlopen", opener)
        return opener

    return install


def cache_file() -> Path:
    return cache_path()


def run_update(capsys, *argv: str) -> tuple[int, str, str]:
    code = main(["prices", "update", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ---------------------------------------------------------------------------------------------------------------------
# the update


def test_update_merges_and_validates(at_fetch_day, network, capsys):
    opener = network(serving(feed()))
    code, out, err = run_update(capsys)
    assert (code, err) == (0, "")
    assert opener.calls == [(LITELLM_URL, 30)]

    # only first-party rows were kept, a dated alias counts once, and the cache says on which day it was fetched
    saved = json.loads(cache_file().read_text(encoding="utf-8"))
    assert saved["as_of"] == FETCHED
    assert [m["id"] for m in saved["models"]] == ["claude-opus-9-9", "claude-opus-5-5", "claude-haiku-4-5"]

    # the table now has the new model priced at LiteLLM's rates, with what LiteLLM gave: the 1M window, the US geo
    merged = PriceTable.load()
    new = merged.lookup("claude-opus-9-9")
    assert new is not None
    assert (new.display, new.family, new.context_window, new.geo_multiplier) == ("Opus 9.9", "opus", 1_000_000, True)
    assert merged.cost("claude-opus-9-9", input=MTOK, output=MTOK, cache_write_5m=MTOK, cache_write_1h=MTOK,
                       cache_read=MTOK) == pytest.approx(6 + 30 + 7.5 + 12 + 0.6)

    # a bundled model takes LiteLLM's new rates and keeps what LiteLLM does not say: fast rates, display, family
    opus = merged.lookup("claude-opus-5-5")
    assert opus is not None
    assert (opus.rates.input, opus.rates.output, opus.rates.cache_read) == (3, 15, 0.15)
    bundled_opus = BUNDLED.lookup("claude-opus-5-5")
    assert bundled_opus is not None
    assert opus.fast == bundled_opus.fast and opus.display == "Opus 5.5" and opus.family == "opus"

    # no model went away, none appeared twice, and the screen says what changed
    assert {m.id for m in BUNDLED.models()} <= {m.id for m in merged.models()}
    assert len(merged.models()) == len(BUNDLED.models()) + 1
    assert merged.as_of == FETCHED
    assert "added: claude-opus-9-9" in out and "changed: claude-opus-5-5" in out
    assert str(cache_file()) in out


@pytest.mark.parametrize(
    ("row", "complaint"),
    [
        (litellm_row(6, 30, 7.5, 12, 6), "cache read"),  # reads must cost less than input
        (litellm_row(6, 30, 7.5, 12, 7), "cache read"),
        (litellm_row(0, 30, 7.5, 12, 0.6), "input"),  # a rate of zero
        (litellm_row(6, -30, 7.5, 12, 0.6), "output"),
        (litellm_row(6, 30, 7.5, 12, 0.6, input_cost_per_token="six"), "input"),  # not a number
        (litellm_row(6, 30, 7.5, 12, 0.6, input_cost_per_token=True), "input"),
        (litellm_row(6, 30, 7.5, 12, 0.6, input_cost_per_token=float("nan")), "input"),
        (without_field("cache_read_input_token_cost"), "cache read"),
        (without_field("cache_creation_input_token_cost"), "5-minute cache write"),
        (without_field("cache_creation_input_token_cost_above_1hr"), "1-hour cache write"),
    ],
)
def test_update_refuses_a_row_that_fails_the_checks(row, complaint, at_fetch_day, network, capsys):
    network(serving({**feed(), "claude-opus-9-9": row}))
    code, out, err = run_update(capsys)
    assert code == 1
    assert out == ""
    assert err.startswith("ccs stat: ") and "claude-opus-9-9" in err and complaint in err
    assert "Traceback" not in err
    assert not cache_file().exists()  # nothing half-written


def test_from_litellm_raises_value_error_on_bad_data():
    for bad in ({"claude-x": litellm_row(2, 10, 2.5, 4, 2)}, {"claude-x": {"litellm_provider": "anthropic"}}):
        with pytest.raises(ValueError, match="claude-x"):
            PriceTable.from_litellm(bad, FETCHED)
    with pytest.raises(ValueError, match="JSON object"):
        PriceTable.from_litellm([], FETCHED)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="first-party"):
        PriceTable.from_litellm({"gpt-9": {"litellm_provider": "openai"}}, FETCHED)


@pytest.mark.parametrize("body", [b"not json at all", b"[1, 2]", b"\xff\xfe"])
def test_update_says_when_the_answer_is_not_a_price_list(body, at_fetch_day, network, capsys):
    network(FakeOpener(body))
    code, out, err = run_update(capsys)
    assert code == 1 and out == ""
    assert err.startswith("ccs stat: ") and LITELLM_URL in err and "Traceback" not in err
    assert not cache_file().exists()


@pytest.mark.parametrize(
    "failure",
    [urllib.error.URLError("Name or service not known"), TimeoutError("timed out"),
     urllib.error.HTTPError(LITELLM_URL, 503, "Service Unavailable", {}, None), ConnectionResetError("reset")],  # type: ignore[arg-type]
)
def test_update_says_when_the_download_fails_and_keeps_the_old_cache(failure, at_fetch_day, network, capsys):
    cache_file().parent.mkdir(parents=True)
    cache_file().write_text("kept as it was", encoding="utf-8")
    network(FakeOpener(failure))
    code, out, err = run_update(capsys)
    assert code == 1 and out == ""
    assert err.startswith("ccs stat: could not download ") and LITELLM_URL in err and "Traceback" not in err
    assert cache_file().read_text(encoding="utf-8") == "kept as it was"


def test_update_refuses_an_answer_that_is_too_big(at_fetch_day, network, capsys, monkeypatch):
    monkeypatch.setattr(prices_command, "MAX_DOWNLOAD", 100)
    network(FakeOpener(b" " * 200))
    code, _, err = run_update(capsys)
    assert code == 1 and "too big" in err
    assert not cache_file().exists()


def test_offline_env_blocks_network(network, capsys, monkeypatch):
    opener = network(serving(feed()))
    for value in ("1", "true", "yes"):
        monkeypatch.setenv("CCSTAT_OFFLINE", value)
        code, out, err = run_update(capsys)
        assert code == 1 and out == ""
        assert err == (f"ccs stat: CCSTAT_OFFLINE={value} is set, so ccs stat does not use the network; "
                       "unset it to update the prices\n")
    assert opener.calls == []
    assert not cache_file().exists()


@pytest.mark.parametrize("value", ["", "0", "false", "no"])
def test_offline_env_that_says_no_does_not_block_the_update(value, at_fetch_day, network, capsys, monkeypatch):
    monkeypatch.setenv("CCSTAT_OFFLINE", value)
    opener = network(serving(feed()))
    assert run_update(capsys)[0] == 0
    assert len(opener.calls) == 1


def test_update_prints_json_with_what_changed(at_fetch_day, network, capsys):
    network(serving(feed()))
    code, out, _ = run_update(capsys, "--json")
    assert code == 0
    data = json.loads(out)
    assert data["fetched"] == FETCHED
    assert data["cache"] == str(cache_file())
    assert data["added"] == ["claude-opus-9-9"]
    assert data["changed"] == ["claude-opus-5-5"]
    assert data["unchanged"] == 1  # claude-haiku-4-5


def test_update_that_changes_nothing_says_so(at_fetch_day, network, capsys):
    unchanged = {"claude-haiku-4-5": feed()["claude-haiku-4-5"]}
    network(serving(unchanged))
    code, out, _ = run_update(capsys)
    assert code == 0
    assert "already up to date" in out


def test_update_writes_its_cache_in_the_cache_folder_only(at_fetch_day, network, capsys, tmp_path):
    network(serving(feed()))
    assert run_update(capsys)[0] == 0
    assert cache_file() == tmp_path / "cache" / "ccstat" / CACHE_NAME
    assert sorted(p.name for p in cache_file().parent.iterdir()) == [CACHE_NAME]  # no temporary file left
    assert not (tmp_path / "claude").exists()  # Claude Code's folder is never written


def test_a_second_update_replaces_the_first(at_fetch_day, network, capsys):
    network(serving(feed()))
    assert run_update(capsys)[0] == 0
    network(serving({"claude-opus-9-9": litellm_row(7, 35, 8.75, 14, 0.7)}))
    assert run_update(capsys)[0] == 0
    saved = json.loads(cache_file().read_text(encoding="utf-8"))
    assert [m["id"] for m in saved["models"]] == ["claude-opus-9-9"]
    new = PriceTable.load().lookup("claude-opus-9-9")
    assert new is not None and new.rates.input == 7
    opus = PriceTable.load().lookup("claude-opus-5-5")
    assert opus == BUNDLED.lookup("claude-opus-5-5")  # no longer in the cache: back to the bundled rates


def test_update_follows_the_command_arguments():
    parser = argparse.ArgumentParser()
    prices_command.add_arguments(parser)
    assert parser.parse_args([]).action is None
    assert parser.parse_args(["update"]).action == "update"
    with pytest.raises(SystemExit):
        parser.parse_args(["frobnicate"])


@pytest.mark.parametrize("module", ["ccs.stat.pricing", "ccs.stat.commands.prices"])
def test_importing_the_pricing_code_does_not_load_the_network_code(module):
    """`ccs stat --help` imports every command, and the status line loads the price table: neither pays for urllib."""
    src = str(Path(ccs.stat.__file__).resolve().parents[2])
    code = f"import sys, {module}; sys.exit(1 if 'urllib.request' in sys.modules else 0)"
    result = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": src}, capture_output=True,
                            text=True)
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------------------------------------------------------------
# reading the price list: ids, names, tiers


def test_from_litellm_reads_the_rates_per_million_tokens_without_float_noise():
    table = PriceTable.from_litellm({"claude-sonnet-9": litellm_row(3, 15, 3.75, 6, 0.3)}, FETCHED)
    model = table.lookup("claude-sonnet-9")
    assert model is not None
    assert model.rates.cache_write_5m == 3.75 and model.rates.cache_read == 0.3 and model.rates.input == 3


def test_from_litellm_prefers_the_undated_key_and_leaves_out_latest_aliases():
    data = {
        "claude-opus-9-9-20270101": litellm_row(7, 35, 8.75, 14, 0.7),  # first, but dated
        "claude-opus-9-9": litellm_row(6, 30, 7.5, 12, 0.6),
        "claude-opus-latest": litellm_row(6, 30, 7.5, 12, 0.6),
    }
    table = PriceTable.from_litellm(data, FETCHED)
    assert [m.id for m in table.models()] == ["claude-opus-9-9"]
    assert table.models()[0].rates.input == 6


@pytest.mark.parametrize(
    ("model_id", "display", "family"),
    [
        ("claude-opus-5-6", "Opus 5.6", "opus"),
        ("claude-sonnet-6", "Sonnet 6", "sonnet"),
        ("claude-haiku-5-6", "Haiku 5.6", "haiku"),
        ("claude-mythos-preview", "Mythos Preview", "mythos"),
        ("claude-fable-5-3", "Fable 5.3", "fable"),
        ("claude-3-5-sonnet", "Sonnet 3.5", "legacy"),
        ("claude-nova-6", "Nova 6", "other"),
    ],
)
def test_from_litellm_names_a_new_model_from_its_id(model_id, display, family):
    table = PriceTable.from_litellm({model_id: litellm_row(2, 10, 2.5, 4, 0.2)}, FETCHED)
    model = table.lookup(model_id)
    assert model is not None
    assert (model.display, model.family) == (display, family)


def test_from_litellm_gives_a_window_of_200k_when_the_row_has_none():
    row = litellm_row(2, 10, 2.5, 4, 0.2)
    del row["max_input_tokens"]
    model = PriceTable.from_litellm({"claude-opus-9": row}, FETCHED).models()[0]
    assert model.context_window == 200_000
    assert PriceTable.from_litellm({"claude-opus-9": litellm_row(2, 10, 2.5, 4, 0.2, us=False)},
                                   FETCHED).models()[0].geo_multiplier is False


def tier_fields(threshold_k: int, *, one_hour: bool = True) -> dict:
    n = f"above_{threshold_k}k_tokens"
    fields = {
        f"input_cost_per_token_{n}": 0.5 / MTOK,
        f"output_cost_per_token_{n}": 2.5 / MTOK,
        f"cache_creation_input_token_cost_{n}": 0.625 / MTOK,
        f"cache_read_input_token_cost_{n}": 0.05 / MTOK,
    }
    if one_hour:
        fields[f"cache_creation_input_token_cost_above_1hr_{n}"] = 1 / MTOK
    return fields


def test_from_litellm_reads_a_long_prompt_tier():
    row = litellm_row(0.1, 0.5, 0.125, 0.2, 0.01, **tier_fields(100))
    model = PriceTable.from_litellm({"claude-haiku-9": row}, FETCHED).models()[0]
    assert model.long_prompt is not None
    threshold, rates = model.long_prompt
    assert threshold == 100_000
    assert (rates.input, rates.output, rates.cache_write_5m, rates.cache_write_1h, rates.cache_read) == (
        0.5, 2.5, 0.625, 1, 0.05)


@pytest.mark.parametrize("fields", [tier_fields(200, one_hour=False),
                                    {"input_cost_per_token_above_200k_tokens": 1e-05}])
def test_from_litellm_leaves_out_a_tier_it_cannot_read_instead_of_failing(fields):
    row = litellm_row(3, 15, 3.75, 6, 0.3, **fields)
    model = PriceTable.from_litellm({"claude-sonnet-9": row}, FETCHED).models()[0]
    assert model.long_prompt is None


def test_a_tier_missing_from_litellm_leaves_the_bundled_tier():
    bundled = BUNDLED.lookup("claude-sonnet-4-5")
    assert bundled is not None and bundled.long_prompt is not None  # the tier is in the table, not in LiteLLM
    update = PriceTable.from_litellm({"claude-sonnet-4-5": litellm_row(2, 10, 2.5, 4, 0.2, us=False)}, FETCHED)
    merged = BUNDLED.merged(update)
    after = merged.lookup("claude-sonnet-4-5")
    assert after is not None and after.rates.input == 2 and after.long_prompt == bundled.long_prompt


# ---------------------------------------------------------------------------------------------------------------------
# loading with the cache


def write_cache(update: PriceTable) -> Path:
    path = cache_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(update.to_dict()), encoding="utf-8")
    return path


def test_without_a_cache_the_table_is_the_bundled_one_and_nothing_is_said(capsys):
    assert not cache_file().exists()
    table = PriceTable.load()
    assert table.models() == BUNDLED.models() and table.as_of == BUNDLED.as_of
    assert capsys.readouterr().err == ""


def test_the_cache_adds_new_models_and_updates_the_bundled_ones_when_it_is_newer():
    write_cache(PriceTable.from_litellm(feed(), FETCHED))
    table = PriceTable.load()
    assert table.lookup("claude-opus-9-9") is not None
    updated = table.lookup("claude-opus-5-5")
    assert updated is not None and updated.rates.input == 3
    assert table.as_of == FETCHED
    assert table.sources[: len(BUNDLED.sources)] == BUNDLED.sources
    assert any("LiteLLM" in source and FETCHED in source for source in table.sources[len(BUNDLED.sources):])


def test_a_cache_as_old_as_the_bundled_table_only_adds_models():
    """The bundled table was checked against the official page; a cache not newer than it must not undo that."""
    write_cache(PriceTable.from_litellm(feed(), BUNDLED.as_of))
    table = PriceTable.load()
    assert table.lookup("claude-opus-9-9") is not None  # new ids always come in
    assert table.lookup("claude-opus-5-5") == BUNDLED.lookup("claude-opus-5-5")
    assert table.as_of == BUNDLED.as_of


def test_a_cache_with_nothing_new_leaves_the_table_as_it_is():
    older = (date.fromisoformat(BUNDLED.as_of) - timedelta(days=30)).isoformat()
    write_cache(PriceTable.from_litellm({"claude-opus-5-5": litellm_row(3, 15, 3.75, 6, 0.15)}, older))
    table = PriceTable.load()
    assert table.models() == BUNDLED.models()
    assert table.sources == BUNDLED.sources and table.as_of == BUNDLED.as_of


def test_the_cache_keeps_the_modifiers_of_the_bundled_table():
    write_cache(PriceTable.from_litellm(feed(), FETCHED))
    table = PriceTable.load()
    assert (table.geo_us, table.web_search_per_request) == (BUNDLED.geo_us, BUNDLED.web_search_per_request)


def test_an_explicit_price_file_is_read_alone_without_the_cache(tmp_path):
    write_cache(PriceTable.from_litellm(feed(), FETCHED))
    custom = tmp_path / "prices.json"
    custom.write_text(json.dumps(BUNDLED.to_dict()), encoding="utf-8")
    assert PriceTable.load(custom).models() == BUNDLED.models()


def test_load_takes_another_cache_file(tmp_path):
    other = tmp_path / "elsewhere.json"
    other.write_text(json.dumps(PriceTable.from_litellm(feed(), FETCHED).to_dict()), encoding="utf-8")
    assert PriceTable.load(cache=other).lookup("claude-opus-9-9") is not None
    assert PriceTable.load().lookup("claude-opus-9-9") is None  # the default cache file does not exist


def good_cache_text() -> str:
    return json.dumps(PriceTable.from_litellm(feed(), FETCHED).to_dict())


def broken(text_or_data) -> str:
    return text_or_data if isinstance(text_or_data, str) else json.dumps(text_or_data)


def with_model(**changes) -> dict:
    data = json.loads(good_cache_text())
    data["models"][0].update(changes)
    return data


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "",
        "[]",
        '"a string"',
        json.dumps({"schema_version": 99, "as_of": FETCHED, "models": []}),
        json.dumps({"schema_version": 1, "models": []}),  # no date
        json.dumps({"schema_version": 1, "as_of": "yesterday", "models": []}),
        json.dumps({"schema_version": 1, "as_of": FETCHED, "models": "all of them"}),
        json.dumps({"schema_version": 1, "as_of": FETCHED, "models": [7]}),
        broken(with_model(rates=[6, 30, 7.5, 12, 6])),  # reads not cheaper than input
        broken(with_model(rates=[6, 30, 7.5, 12])),
        broken(with_model(rates=[0, 30, 7.5, 12, 0.6])),
        broken(with_model(context_window=0)),
        broken({**json.loads(good_cache_text()), "models": json.loads(good_cache_text())["models"] * 2}),  # duplicates
    ],
)
def test_bad_cache_file_is_ignored_with_warning(text, capsys):
    path = cache_file()
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    table = PriceTable.load()
    assert table.models() == BUNDLED.models() and table.as_of == BUNDLED.as_of
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1  # one warning, not one per problem
    assert err.startswith("ccs stat: ignoring the price cache ") and str(path) in err
    assert err.endswith("; using the bundled prices\n")
    assert "Traceback" not in err


def test_an_unreadable_cache_file_is_ignored_with_a_warning_too(capsys):
    path = cache_file()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00")  # not UTF-8
    assert PriceTable.load().models() == BUNDLED.models()
    assert capsys.readouterr().err.startswith("ccs stat: ignoring the price cache ")

    path.unlink()
    path.mkdir()  # a folder where the file should be: reading it fails with an OS error
    assert PriceTable.load().models() == BUNDLED.models()
    assert capsys.readouterr().err.startswith("ccs stat: ignoring the price cache ")


def test_the_prices_command_still_works_with_a_bad_cache(capsys):
    path = cache_file()
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert main(["prices", "--json", "--color", "never"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["as_of"] == BUNDLED.as_of  # stdout stays clean JSON
    assert captured.err.startswith("ccs stat: ignoring the price cache ")


def test_prices_shows_the_updated_table_after_an_update(at_fetch_day, network, capsys):
    network(serving(feed()))
    assert run_update(capsys)[0] == 0
    assert main(["prices", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["as_of"] == FETCHED
    assert "claude-opus-9-9" in {m["id"] for m in data["models"]}
    assert any("LiteLLM" in source for source in data["sources"])


# ---------------------------------------------------------------------------------------------------------------------
# what a price file must pass (the deferred checks of the price table)


def entry(model_id="claude-test-1", **changes) -> dict:
    return {"id": model_id, "display": "Test 1", "family": "opus", "context_window": 200000,
            "rates": [1, 2, 1.25, 2, 0.1], **changes}


def table_of(*entries: dict, **top) -> dict:
    return {"schema_version": 1, "as_of": "2030-01-01", "models": list(entries), **top}


def test_a_price_file_with_the_same_model_twice_is_refused():
    with pytest.raises(ValueError, match="claude-test-1.*twice|twice.*claude-test-1"):
        PriceTable.from_dict(table_of(entry(), entry()))


def test_a_table_built_in_code_with_the_same_model_twice_is_refused():
    model = BUNDLED.models()[0]
    with pytest.raises(ValueError, match=model.id):
        PriceTable("2030-01-01", [model, replace(model, display="Again")])


@pytest.mark.parametrize(
    ("changes", "complaint"),
    [
        ({"rates": [1, 2, 1.25, 2, 1]}, "cache read"),  # a read as dear as the input
        ({"rates": [1, 2, 1.25, 2, 3]}, "cache read"),
        ({"rates": [0, 2, 1.25, 2, 0.1]}, "positive"),
        ({"rates": [1, -2, 1.25, 2, 0.1]}, "positive"),
        ({"rates": [1, 2, 1.25, 2, "cheap"]}, "numbers"),
        ({"rates": [1, 2, 1.25, 2, True]}, "numbers"),
        ({"rates": [1, 2, 1.25, 2, float("inf")]}, "positive"),
        ({"rates": "1 2 3"}, "5 numbers"),
        ({"fast": [2, 4, 2.5, 4, 2]}, "cache read"),  # the fast tier is checked too
        ({"long_prompt": [100000, [2, 4, 2.5, 4, 0]]}, "positive"),
        ({"long_prompt": [0, [2, 4, 2.5, 4, 0.2]]}, "threshold"),
        ({"long_prompt": [100000]}, "long_prompt"),
        ({"context_window": 0}, "context_window"),
        ({"context_window": "big"}, "context_window"),
        ({"fast_until": "next week"}, "fast_until"),
        ({"id": ""}, "id"),
        ({"family": ""}, "family"),
    ],
)
def test_a_price_file_that_fails_the_checks_is_refused_with_the_model_named(changes, complaint, tmp_path):
    custom = tmp_path / "prices.json"
    custom.write_text(json.dumps(table_of(entry(**changes))), encoding="utf-8")
    with pytest.raises(ValueError) as error:
        PriceTable.load(custom)
    assert complaint in str(error.value)
    if changes.get("id") != "":
        assert "claude-test-1" in str(error.value)


@pytest.mark.parametrize("missing", ["id", "display", "family", "context_window", "rates"])
def test_a_model_without_a_required_field_is_refused_in_words_not_with_a_key_error(missing):
    raw = entry()
    del raw[missing]
    with pytest.raises(ValueError, match=missing):
        PriceTable.from_dict(table_of(raw))


@pytest.mark.parametrize("data", [[], "x", None, {"schema_version": 1, "models": []}])
def test_a_price_file_that_is_not_a_table_is_refused_in_words(data):
    with pytest.raises(ValueError):
        PriceTable.from_dict(data)  # type: ignore[arg-type]


def test_the_bundled_table_passes_every_check_and_round_trips_through_a_dict():
    assert PriceTable.from_dict(BUNDLED.to_dict()).models() == BUNDLED.models()
    again = PriceTable.from_dict(BUNDLED.to_dict())
    assert (again.as_of, again.sources, again.geo_us, again.web_search_per_request) == (
        BUNDLED.as_of, BUNDLED.sources, BUNDLED.geo_us, BUNDLED.web_search_per_request)


# ---------------------------------------------------------------------------------------------------------------------
# the width of the price table is measured, not guessed


def render(table: PriceTable, width: int) -> str:
    console = make_console(color="never", width=width, file=io.StringIO(), record=True)
    console.print(prices_command.render_prices(table, width))
    return console.export_text()


def header(text: str) -> str:
    return next(line for line in text.splitlines() if "Model" in line)


def wide_table() -> PriceTable:
    long_name = "Claude Experimental Reasoning Model 12.5 Preview"
    return PriceTable.from_dict(table_of(
        entry("claude-experimental-12-5", display=long_name, context_window=1_000_000, fast=[2, 4, 2.5, 4, 0.2],
              fast_until="2030-02-01", long_prompt=[100000, [2, 4, 2.5, 4, 0.2]]),
        as_of="2030-01-01",
    ))


@pytest.mark.parametrize("width", [94, 100, 111, 119, 130, 164, 200])  # 94: what the table needs without the extras
def test_the_price_table_with_a_long_model_name_still_fits_its_terminal(width):
    text = render(wide_table(), width)
    assert max(len(line) for line in text.splitlines()) <= width
    assert "…" not in text
    assert "Claude Experimental Reasoning Model 12.5 Preview" in text


def test_a_long_model_name_drops_the_optional_columns_sooner():
    """The shipped table needs 111 columns for all of them; this one, with a name 34 characters longer, needs 164."""
    table = wide_table()
    assert "Notes" in header(render(table, 164))
    assert "Notes" not in header(render(table, 163)) and "Fast" in header(render(table, 163))
    assert "Fast" in header(render(table, 119))
    assert "Fast" not in header(render(table, 118)) and "Window" in header(render(table, 118))
    assert "Window" in header(render(table, 103))
    assert "Window" not in header(render(table, 102)) and "Read" in header(render(table, 102))


def test_the_columns_that_fit_are_the_ones_the_measure_says():
    """Each optional column appears at exactly the width at which the table with it is as wide as the terminal."""
    from rich.console import Console
    from rich.measure import Measurement

    shown = {"Window": False, "Fast": False, "Notes": False}
    for width in range(60, 125):
        text = render(BUNDLED, width)
        assert max(len(line) for line in text.splitlines()) <= width, width
        now = {name: name in header(text) for name in shown}
        assert not any(shown[name] and not now[name] for name in shown), width  # none goes away as the width grows
        shown = now
    console = Console(file=io.StringIO())
    full = prices_command.render_prices(BUNDLED, None)
    widest = Measurement.get(console, console.options.update_width(10_000), full).maximum
    assert all(name in header(render(BUNDLED, widest)) for name in shown)
    assert "Notes" not in header(render(BUNDLED, widest - 1))


# ---------------------------------------------------------------------------------------------------------------------
# scripts/check_prices.py: the bundled table against the official pricing page

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_prices.py"

def price_row(name: str, *cells: str) -> str:
    return "| " + " | ".join([name, *cells]) + " |"


NOTE = "([retired, except on Bedrock (bedrock-runtime)](https://platform.claude.com/docs/en/deprecations))"
PAGE = "\n".join([
    "---",
    "title: Pricing",
    "url: https://platform.claude.com/docs/en/about-claude/pricing",
    "---",
    "",
    "## Model pricing",
    "",
    "The following table shows pricing for all Claude models:",
    "",
    "| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |",
    "| :---- | :---- | :---- | :---- | :---- | :---- |",
    price_row("Claude Fable 5.2", "$8 / MTok", "$10 / MTok", "$16 / MTok", "$0.20 / MTok<sup>1</sup>", "$40 / MTok"),
    price_row("Claude Mythos 5.2 ([limited availability](https://support.claude.com/en/articles/14604842))",
              "$8 / MTok", "$10 / MTok", "$16 / MTok", "$0.20 / MTok<sup>1</sup>", "$40 / MTok"),
    price_row("Claude Opus 5.5", "$4 / MTok", "$5 / MTok", "$8 / MTok", "$0.20 / MTok<sup>2</sup>", "$20 / MTok"),
    price_row(f"Claude Opus 4.1 {NOTE}", "$15 / MTok", "$18.75 / MTok", "$30 / MTok", "$1.50 / MTok", "$75 / MTok"),
    price_row("Claude Haiku 5.5 (for prompts up to 100,000 tokens)",
              "$0.10 / MTok", "$0.125 / MTok", "$0.20 / MTok", "$0.01 / MTok", "$0.50 / MTok"),
    price_row("Claude Haiku 5.5 (for prompts over 100,000 tokens)",
              "$0.50 / MTok", "$0.625 / MTok", "$1 / MTok", "$0.05 / MTok", "$2.50 / MTok"),
    "",
    "*<sup>1 Cache hits on Claude Fable 5.2 are priced at 0.025x the base input price.</sup>*",
    "",
    "### Fast mode pricing",
    "",
    "| Model | Input | Output |",
    "| ----- | ----- | ----- |",
    "| Claude Fable 5.2 | $16 USD / MTok | $80 USD / MTok |",
    "| Claude Opus 5.5 | $8 USD / MTok | $40 USD / MTok |",
    "",
    "### Batch processing",
    "",
    "| Model | Batch input | Batch output |",
    "| :---- | :---- | :---- |",
    "| Claude Fable 5.2 | $4 / MTok | $20 / MTok |",
    "",
])


@pytest.fixture(scope="module")
def check_prices():
    spec = importlib.util.spec_from_file_location("check_prices", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_check_prices_finds_no_difference_when_the_page_agrees(check_prices):
    checked, problems = check_prices.compare(BUNDLED, PAGE)
    assert problems == []
    assert checked == 8  # six model rows, the Haiku tier among them, and two fast rows


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("| Claude Opus 5.5 | $4 / MTok |", "| Claude Opus 5.5 | $4.5 / MTok |", "claude-opus-5-5: input"),
        ("$0.20 / MTok<sup>2</sup> | $20 / MTok |", "$0.25 / MTok<sup>2</sup> | $20 / MTok |",
         "claude-opus-5-5: cache read"),
        ("| $0.05 / MTok | $2.50 / MTok", "| $0.05 / MTok | $3 / MTok", "claude-haiku-5-5: output"),
        ("$16 USD / MTok | $80 USD", "$16 USD / MTok | $90 USD", "claude-fable-5-2: fast output"),
    ],
)
def test_check_prices_names_each_rate_that_differs(check_prices, old, new, expected):
    assert old in PAGE
    _, problems = check_prices.compare(BUNDLED, PAGE.replace(old, new))
    assert len(problems) == 1 and expected in problems[0]
    assert "page" in problems[0] and "prices.json" in problems[0]


def test_check_prices_reports_a_model_the_page_has_and_the_table_lacks(check_prices):
    new = price_row("Claude Opus 6", "$1 / MTok", "$1.25 / MTok", "$2 / MTok", "$0.10 / MTok", "$5 / MTok")
    page = PAGE.replace("| Claude Opus 4.1 ", f"{new}\n| Claude Opus 4.1 ")
    _, problems = check_prices.compare(BUNDLED, page)
    assert problems == ["Claude Opus 6 is on the page and not in prices.json"]


def test_check_prices_ignores_a_model_only_the_table_has(check_prices):
    page = "\n".join(line for line in PAGE.splitlines() if "Opus 4.1" not in line)
    assert check_prices.compare(BUNDLED, page)[1] == []


def table_without(model_id: str, **removed) -> PriceTable:
    """The shipped table with `removed` fields (long_prompt, fast...) taken from one model."""
    data = BUNDLED.to_dict()
    data["models"] = [{**m, **removed} if m["id"] == model_id else m for m in data["models"]]
    return PriceTable.from_dict(data)


def test_check_prices_reports_a_tier_or_fast_rates_the_table_lacks(check_prices):
    _, problems = check_prices.compare(table_without("claude-haiku-5-5", long_prompt=None), PAGE)
    assert problems == ["claude-haiku-5-5: the page has a rate for prompts over 100,000 tokens, prices.json has none"]
    _, problems = check_prices.compare(table_without("claude-opus-5-5", fast=None, fast_until=None), PAGE)
    assert problems == ["claude-opus-5-5: the page has fast rates, prices.json has none"]


@pytest.mark.parametrize("page", ["", "# Pricing\n\nnothing here\n", "## Model pricing\n\nno table\n",
                                  "## Model pricing\n\n| Model | Price |\n| --- | --- |\n| Claude Opus 5.5 | $4 |\n"])
def test_check_prices_says_when_the_page_has_changed_shape(check_prices, page):
    with pytest.raises(ValueError):
        check_prices.compare(BUNDLED, page)


def test_check_prices_main_reads_a_saved_page_and_sets_the_exit_code(check_prices, tmp_path, capsys):
    saved = tmp_path / "pricing.md"
    saved.write_text(PAGE, encoding="utf-8")
    assert check_prices.main(["--page", str(saved)]) == 0
    assert "match" in capsys.readouterr().out

    saved.write_text(PAGE.replace("$40 / MTok", "$41 / MTok", 1), encoding="utf-8")
    assert check_prices.main(["--page", str(saved)]) == 1
    assert "claude-fable-5-2: output" in capsys.readouterr().out

    saved.write_text("nothing", encoding="utf-8")
    assert check_prices.main(["--page", str(saved)]) == 2
    assert "check_prices:" in capsys.readouterr().err

    assert check_prices.main(["--page", str(tmp_path / "missing.md")]) == 2


def test_check_prices_downloads_the_markdown_of_the_page_when_given_no_file(check_prices, capsys, monkeypatch):
    opener = FakeOpener(PAGE.encode())
    monkeypatch.setattr(check_prices, "_urlopen", opener)
    assert check_prices.main([]) == 0
    assert opener.calls == [("https://platform.claude.com/docs/en/about-claude/pricing.md", 30)]
    monkeypatch.setattr(check_prices, "_urlopen", FakeOpener(urllib.error.URLError("no route")))
    assert check_prices.main([]) == 2
    assert "check_prices:" in capsys.readouterr().err


def test_check_prices_compares_the_bundled_table_not_a_cache(check_prices, capsys, tmp_path):
    write_cache(PriceTable.from_litellm({"claude-opus-5-5": litellm_row(3, 15, 3.75, 6, 0.15)}, FETCHED))
    saved = tmp_path / "pricing.md"
    saved.write_text(PAGE, encoding="utf-8")
    assert check_prices.main(["--page", str(saved)]) == 0


# ---------------------------------------------------------------------------------------------------------------------
# a price cache on the developer's machine never reaches the tests, the demo or the scripts

ROOT = Path(__file__).resolve().parents[2]


def poisoned_cache() -> None:
    """A cache like the one `ccs stat prices update` leaves, newer than the shipped table, with a model the table lacks
    and a rate that differs from the shipped one."""
    update = PriceTable.from_litellm({
        "claude-opus-9-9": litellm_row(6, 30, 7.5, 12, 0.6),
        "claude-opus-5-5": litellm_row(100, 500, 125, 200, 10),
    }, FETCHED)
    write_cache(update)
    assert PriceTable.load().lookup("claude-opus-9-9") is not None  # the cache is in use unless something says no


def load_script(monkeypatch, name: str, relative: str):
    """A fresh copy of a file outside the package, as it is when imported now, with the cache of this test."""
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("cache", ["new-model", "broken"])
def test_a_test_module_that_loads_prices_when_imported_never_sees_the_developers_price_cache(tmp_path, cache):
    """Test modules build their PriceTable at import, before any fixture runs: conftest must point the cache at an
    empty folder by then. This runs a pytest of its own, with the copy of tests/stat/conftest.py and a developer's
    cache."""
    project = tmp_path / "project"
    project.mkdir()
    conftest = (ROOT / "tests" / "stat" / "conftest.py").read_text(encoding="utf-8")
    (project / "conftest.py").write_text(conftest, encoding="utf-8")
    (project / "test_import_time.py").write_text(
        "from ccs.stat.pricing import PriceTable\n"
        "PRICES = PriceTable.load()\n\n\n"
        "def test_the_table_is_the_shipped_one():\n"
        "    assert PRICES.lookup('claude-opus-9-9') is None\n"
        "    assert PRICES.models() == PriceTable.bundled().models()\n", encoding="utf-8")
    developers_cache = tmp_path / "developers-cache"
    (developers_cache / "ccstat").mkdir(parents=True)
    update = PriceTable.from_litellm({"claude-opus-9-9": litellm_row(6, 30, 7.5, 12, 0.6)}, FETCHED)
    (developers_cache / "ccstat" / CACHE_NAME).write_text(
        json.dumps(update.to_dict()) if cache == "new-model" else "{not json", encoding="utf-8")
    src = str(Path(ccs.stat.__file__).resolve().parents[2])

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-s", "--rootdir", str(project), str(project)],
        cwd=project, capture_output=True, text=True,
        env={**os.environ, "XDG_CACHE_HOME": str(developers_cache), "PYTHONPATH": src})

    assert result.returncode == 0, result.stdout + result.stderr
    assert "ignoring the price cache" not in result.stdout + result.stderr  # not even a warning during collection


def test_the_demo_prices_its_cost_state_with_the_shipped_table_whatever_cache_this_machine_has(monkeypatch):
    poisoned_cache()

    demo = load_script(monkeypatch, "make_demo_under_test", "demo/stat/make_demo.py")

    assert demo.PRICES.models() == BUNDLED.models()
    assert demo.PRICES.lookup("claude-opus-5-5") == BUNDLED.lookup("claude-opus-5-5")


def test_check_cost_state_prices_with_the_shipped_table_whatever_cache_this_machine_has(monkeypatch, tmp_path, capsys):
    from ccs.stat import paths
    from ccs.stat.ingest.store import Store
    from ccs.stat.ingest.sync import sync

    demo = load_script(monkeypatch, "make_demo_under_test", "demo/stat/make_demo.py")
    script = load_script(monkeypatch, "check_cost_state_under_test", "scripts/check_cost_state.py")
    root = demo.make_demo(tmp_path / "claude", days=10, today=date(2026, 12, 2), priced_cost_state=True)
    store = Store.open(paths.archive_path(paths.config_dir(), Path(os.environ["CCSTAT_DATA_DIR"])))
    sync(store, root)
    store.close()

    script.main()
    without_cache = capsys.readouterr().out
    poisoned_cache()
    script.main()
    with_cache = capsys.readouterr().out

    assert "transcripts explain" in without_cache
    assert with_cache == without_cache
