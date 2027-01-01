"""Independent synthetic post-cost capital and temporal stress, not market returns."""

import csv
import io
import json
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP
from decimal import Decimal as D

import pytest

from evoquant.market import FIELDS, mechanism_fixtures, parse_market
from evoquant.market_basket import _post_cost_quantity, simulate


def synthetic(market, symbol, *, fee="0", sessions=100, stress=False):
    profile = replace(
        mechanism_fixtures(2)[market][0],
        instrument=symbol,
        fixed_fee=fee,
        buy_fee_bps="0",
        sell_fee_bps="0",
        effective_to="2028-12-31",
    )
    data = io.StringIO(newline="")
    writer = csv.DictWriter(data, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    day = date(2020, 1, 1)
    price = D(100)
    for i in range(sessions):
        if market != "CRYPTO_SPOT":
            while day.weekday() >= 5:
                day += timedelta(days=1)
        start = datetime.combine(day, datetime.min.time(), UTC)
        end = start + timedelta(hours=23 if market == "CRYPTO_SPOT" else 6)
        halt = stress and symbol.startswith("A") and i % 101 in (31, 32, 33, 34)
        if not halt:
            multiplier = D("1.004")
            if stress == "severe" and i % 101 in (30, 35):
                multiplier = D("0.75") if i % 101 == 30 else D("1.20")
            elif stress and i % 101 > 65:
                multiplier = D("0.997")
            price = (price * multiplier).quantize(D(".01"), rounding=ROUND_HALF_UP)
        writer.writerow(
            {
                "market": market,
                "instrument": symbol,
                "currency": profile.currency,
                "date": str(day),
                "open_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close_at": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "open": str(price),
                "close": str(price),
                "volume": "0" if halt else "1000000000000",
                "tradable": "0" if halt else "1",
                "buy_allowed": "0" if halt else "1",
                "sell_allowed": "0" if halt else "1",
                "band_state": "unbounded",
                "lower_price": "",
                "upper_price": "",
            }
        )
        day += timedelta(days=1)
    return parse_market(data.getvalue().encode(), profile)


def independent_open_replay(markets, result, initial):
    """Independent account replay of every fill; no helper used from the strict gate."""
    cash = D(initial)
    quantities = dict.fromkeys((m.profile.instrument for m in markets), D(0))
    frozen = []
    max_seen = D(0)
    buy_count = 0
    for i, (bar, audit, curve) in enumerate(
        zip(markets[0].snapshot.bars, result["capital_audit"], result["curve"], strict=True)
    ):
        assert audit["date"] == curve["date"] == str(bar.day)
        frozen = [(t, v) for t, v in frozen if t > i]
        today = [f for f in result["fills"] if f["date"] == str(bar.day)]
        by_symbol = {m.profile.instrument: m for m in markets}
        for fill in today:
            k = fill["symbol"]
            m = by_symbol[k]
            q, val, fee = (D(fill[f]) for f in ("quantity", "value", "fee"))
            assert q % m.execution.quantity_step == 0
            assert q / m.execution.quantity_step <= m.snapshot.bars[i - 1].volume // 100
            assert m.snapshot.bars[i].tradable
            if fill["side"] == "卖出":
                assert m.execution.sessions[i].sell_allowed
                quantities[k] -= q
                cash += val - fee
                if m.execution.cash_release_sessions:
                    frozen.append((i + m.execution.cash_release_sessions, val - fee))
            else:
                assert m.execution.sessions[i].buy_allowed
                quantities[k] += q
                cash -= val + fee
                marked = {k0: q0 * by_symbol[k0].snapshot.bars[i].open for k0, q0 in quantities.items()}
                exposed = sum(marked.values(), D(0))
                equity = cash + exposed
                unlocked = cash - sum((v for _, v in frozen), D(0))
                assert equity > 0
                assert exposed <= D(audit["gross_fraction"]) * equity
                assert max(marked.values()) <= D(audit["single_fraction"]) * equity
                assert unlocked >= D(audit["reserve_fraction"]) * equity
                assert sum(q0 > 0 for q0 in quantities.values()) <= 2
                max_seen = max(max_seen, max(marked.values()) / equity)
                buy_count += 1
            assert all(q0 >= 0 for q0 in quantities.values())
        close_equity = cash + sum(q * by_symbol[k].snapshot.bars[i].close for k, q in quantities.items())
        assert close_equity == D(curve["equity"]) and cash == D(curve["cash"])
        assert cash - sum((v for _, v in frozen), D(0)) == D(curve["available"])
        if audit["opening_violations"]:
            assert not any(f["side"] == "买入" for f in today), (
                "risk exceeding old holdings cannot be described as feasible"
            )
    return max_seen, buy_count


def test_actual_legacy_denominator_gap_and_strict_fix():
    markets = [synthetic("US_EQUITY", "Z-LOW"), synthetic("US_EQUITY", "A-HIGH", fee="500")]
    old = simulate(markets, "100000", 2, "growth", single_pct="40", reserve_pct="20")
    assert "capital_audit" not in old and old["schema"] == "evoquant.market-basket/1"
    first = next(f for f in old["fills"] if f["symbol"] == "A-HIGH" and f["side"] == "买入")
    day = next(i for i, b in enumerate(markets[0].snapshot.bars) if str(b.day) == first["date"])
    first_two = [f for f in old["fills"] if f["date"] == first["date"]]
    assert len(first_two) == 2 and first_two[0]["symbol"] == "Z-LOW"
    low_mark = D(first_two[0]["quantity"]) * markets[0].snapshot.bars[day].open
    marks = sum(D(f["quantity"]) * markets[0].snapshot.bars[day].open for f in first_two)
    cash = D(100000) - sum(D(f["value"]) + D(f["fee"]) for f in first_two)
    assert low_mark / (cash + marks) > D(".4")
    strict = simulate(markets, "100000", 2, "growth", single_pct="40", reserve_pct="20", capital_policy="post_cost")
    assert strict["schema"] == "evoquant.market-basket/2" and strict["execution_enabled"] is False
    maximum, buys = independent_open_replay(markets, strict, "100000")
    assert buys > 0 and maximum <= D(".4")
    assert sum(r["blocked_buys"] for r in strict["capital_audit"]) > 0


@pytest.mark.parametrize("market", ["CN_A", "HK_EQUITY", "US_EQUITY", "CRYPTO_SPOT"])
def test_multi_market_long_offline_stress_and_prefix(market):
    markets = [
        synthetic(market, "Z-LOW", sessions=720, stress="severe"),
        synthetic(market, "A-HIGH", fee="15", sessions=720, stress="severe"),
    ]
    result = simulate(markets, "1000000", 2, "adaptive", single_pct="40", reserve_pct="20", capital_policy="post_cost")
    _, buys = independent_open_replay(markets, result, "1000000")
    assert buys > 0 and len(result["curve"]) == 720
    assert any(row["opening_violations"] for row in result["capital_audit"])
    prefix = [replace(m, snapshot=replace(m.snapshot, bars=m.snapshot.bars[:360])) for m in markets]
    prior = simulate(prefix, "1000000", 2, "adaptive", single_pct="40", reserve_pct="20", capital_policy="post_cost")
    assert prior["curve"] == result["curve"][:360]
    assert prior["capital_audit"] == result["capital_audit"][:360]
    assert prior["fills"] == [f for f in result["fills"] if f["date"] <= prior["curve"][-1]["date"]]


@pytest.mark.parametrize("market", ["CN_A", "HK_EQUITY", "US_EQUITY", "CRYPTO_SPOT"])
def test_moderate_repeated_rebalances(market):
    markets = [
        synthetic(market, "Z-LOW", sessions=480, stress="moderate"),
        synthetic(market, "A-HIGH", fee="12", sessions=480, stress="moderate"),
    ]
    result = simulate(markets, "1000000", 2, "adaptive", single_pct="30", reserve_pct="30", capital_policy="post_cost")
    _, buys = independent_open_replay(markets, result, "1000000")
    assert buys > 4, (market, buys)
    assert len(result["curve"]) == 480


def test_binary_gate_matches_exhaustive_small_quantity():
    marks = {"a": D(399), "b": D(0)}
    cash, locked = D(601), D(100)
    for fixed in (D(0), D(1), D(20)):
        actual = _post_cost_quantity(
            100, cash, locked, marks, "b", D(2), D("2.01"), fixed, D(".003"), D(".2"), D(".8"), D(".4"), 2
        )
        feasible = [0]
        for n in range(1, 101):
            cost = D("2.01") * n
            c = cash - cost - (fixed + cost * D(".003")).quantize(D(".01"), rounding=ROUND_HALF_UP)
            exposure = marks["a"] + D(2) * n
            nav = c + exposure
            if c - locked >= nav * D(".2") and exposure <= nav * D(".8") and max(marks["a"], D(2) * n) <= nav * D(".4"):
                feasible.append(n)
        assert actual == max(feasible)


def test_reject_cross_currency_and_session_mismatch():
    a, b = synthetic("CN_A", "x"), synthetic("US_EQUITY", "y")
    with pytest.raises(ValueError, match="同市场"):
        simulate([a, b], "1000000", 2, "balanced", capital_policy="post_cost")
    b = synthetic("CN_A", "y")
    b = replace(b, sessions=b.sessions[:-1])
    with pytest.raises(ValueError, match="同市场"):
        simulate([a, b], "1000000", 2, "balanced", capital_policy="post_cost")


def test_actual_studio2_selection_default_compat(tmp_path):
    from evoquant.studio2 import Studio2

    rows = []
    for m in [synthetic("US_EQUITY", "Z-LOW"), synthetic("US_EQUITY", "A-HIGH", fee="500")]:
        name = m.profile.instrument
        rows.append({"profile": name + ".json", "csv": name + ".csv"})
        (tmp_path / (name + ".json")).write_text(json.dumps(asdict(m.profile)), encoding="utf-8")
        (tmp_path / (name + ".csv")).write_bytes(m.snapshot.raw)
    manifest = tmp_path / "basket.json"
    manifest.write_text(json.dumps(rows), encoding="utf-8")
    studio = Studio2(tmp_path / "work")
    token = studio._tools._register_selection("market-basket", "basket", manifest)["token"]
    old = studio.run_action("market-basket", {"basket": token})
    assert old["ok"], old
    assert old["result"]["data"]["schema"] == "evoquant.market-basket/1"
    selected = studio.run_action(
        "market-basket",
        {
            "basket": token,
            "capital_policy": "成本后严格",
            "initial": "100000",
            "max_names": "2",
            "profile": "进取",
            "single_pct": "40",
            "reserve_pct": "20",
        },
    )
    assert selected["ok"], selected
    report = selected["result"]["data"]
    assert report["schema"] == "evoquant.market-basket/2"
    assert report["capital_summary"]["blocked_buys"] > 0 and not report["execution_enabled"]
