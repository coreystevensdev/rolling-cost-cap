import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import rolling_cost_cap
from rolling_cost_cap import CostCap, Decision


def utc(year, month, day=1):
    return datetime(year, month, day, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class TestConstructorValidation:
    def test_multiplier_below_one_rejected(self):
        with pytest.raises(ValueError, match="multiplier"):
            CostCap(multiplier=0.9)

    def test_window_below_one_rejected(self):
        with pytest.raises(ValueError, match="window"):
            CostCap(window=0)

    def test_min_samples_above_window_rejected(self):
        with pytest.raises(ValueError, match="min_samples"):
            CostCap(window=10, min_samples=11)

    def test_zero_ceiling_rejected(self):
        with pytest.raises(ValueError, match="absolute_ceiling"):
            CostCap(absolute_ceiling=0)

    def test_negative_budget_rejected(self):
        with pytest.raises(ValueError, match="monthly_budget"):
            CostCap(monthly_budget=-5)


class TestCostValidation:
    def test_negative_cost_raises(self):
        with pytest.raises(ValueError):
            CostCap().evaluate(-0.01)

    def test_nan_raises(self):
        with pytest.raises(ValueError):
            CostCap().evaluate(float("nan"))

    def test_infinity_raises(self):
        with pytest.raises(ValueError):
            CostCap().evaluate(float("inf"))

    def test_bool_raises_type_error(self):
        with pytest.raises(TypeError):
            CostCap().evaluate(True)

    def test_string_raises_type_error(self):
        with pytest.raises(TypeError):
            CostCap().evaluate("0.02")

    def test_decimal_is_accepted(self):
        cap = CostCap(monthly_budget=25.0)
        decision = cap.evaluate(Decimal("0.02"))
        assert decision.allowed
        assert decision.observed == 0.02

    def test_decimal_spend_stays_float(self):
        # the accumulator is a float, so a Decimal that got past the gate
        # without being converted would raise on the second call, not the first
        cap = CostCap(monthly_budget=25.0)
        cap.evaluate(Decimal("1.5"))
        cap.evaluate(Decimal("2.5"))
        assert isinstance(cap.monthly_spend, float)
        assert cap.monthly_spend == 4.0

    def test_decimal_accepted_by_check_and_record(self):
        cap = CostCap(monthly_budget=5.0)
        cap.record(Decimal("1.5"))
        assert cap.monthly_spend == 1.5
        assert cap.check(Decimal("0.5")).allowed

    def test_decimal_nan_raises_value_error(self):
        # Decimal("NaN") < 0 raises InvalidOperation, so this also pins the
        # order of the two checks in _validate
        with pytest.raises(ValueError):
            CostCap().evaluate(Decimal("NaN"))

    def test_decimal_infinity_raises(self):
        with pytest.raises(ValueError):
            CostCap().evaluate(Decimal("Infinity"))

    def test_decimal_negative_raises(self):
        with pytest.raises(ValueError):
            CostCap().evaluate(Decimal("-1"))


class TestAbsoluteCeiling:
    def test_trips_above_ceiling(self):
        cap = CostCap(absolute_ceiling=1.0)
        decision = cap.evaluate(1.5)
        assert not decision.allowed
        assert decision.trip == "absolute-ceiling"
        assert decision.cap == 1.0

    def test_allows_at_ceiling(self):
        cap = CostCap(absolute_ceiling=1.0)
        assert cap.evaluate(1.0).allowed

    def test_no_ceiling_never_trips_on_first_call(self):
        assert CostCap().evaluate(500.0).allowed


class TestRollingMedian:
    def test_dormant_below_min_samples(self):
        cap = CostCap(min_samples=5)
        for _ in range(4):
            cap.evaluate(0.02)
        assert cap.evaluate(10.0).allowed

    def test_trips_after_warmup(self):
        cap = CostCap(multiplier=3.0, min_samples=5)
        for _ in range(5):
            cap.evaluate(0.02)
        decision = cap.evaluate(0.10)
        assert not decision.allowed
        assert decision.trip == "rolling-median"
        assert decision.median == pytest.approx(0.02)
        assert decision.cap == pytest.approx(0.06)

    def test_allows_within_multiplier(self):
        cap = CostCap(multiplier=3.0, min_samples=5)
        for _ in range(5):
            cap.evaluate(0.02)
        assert cap.evaluate(0.05).allowed

    def test_zero_median_stays_dormant(self):
        cap = CostCap(min_samples=1)
        for _ in range(5):
            cap.evaluate(0.0)
        assert cap.evaluate(0.5).allowed

    def test_spike_judged_against_prior_history(self):
        cap = CostCap(multiplier=3.0, min_samples=5)
        for _ in range(10):
            cap.evaluate(0.02)
        assert not cap.evaluate(0.10).allowed
        # the spike entered the window but ten 0.02s still dominate the median
        assert not cap.evaluate(0.10).allowed

    def test_window_eviction_forgets_old_costs(self):
        cap = CostCap(window=5, min_samples=5, multiplier=3.0)
        for _ in range(5):
            cap.evaluate(1.0)
        for _ in range(5):
            cap.evaluate(0.01)
        # window now holds only 0.01s, so 1.0 is an anomaly again
        assert not cap.evaluate(1.0).allowed

    def test_median_averages_middle_pair_on_even_window(self):
        cap = CostCap(min_samples=1)
        for cost in (0.01, 0.02, 0.03, 0.04):
            cap.evaluate(cost)
        assert cap.median == pytest.approx(0.025)

    def test_median_averages_middle_pair_on_two_sample_window(self):
        cap = CostCap(min_samples=1)
        cap.evaluate(0.01)
        cap.evaluate(0.05)
        assert cap.median == pytest.approx(0.03)


class TestMonthlyBudget:
    def test_trips_when_cost_would_exceed_budget(self):
        cap = CostCap(monthly_budget=1.0)
        cap.evaluate(0.6)
        decision = cap.evaluate(0.5)
        assert not decision.allowed
        assert decision.trip == "monthly-budget"
        assert decision.monthly_spend == pytest.approx(0.6)

    def test_spend_recorded_even_when_tripped(self):
        cap = CostCap(monthly_budget=1.0)
        cap.evaluate(0.6)
        cap.evaluate(0.5)
        assert cap.monthly_spend == pytest.approx(1.1)

    def test_resets_on_month_rollover(self):
        clock = FakeClock(utc(2026, 7))
        cap = CostCap(monthly_budget=1.0, clock=clock)
        cap.evaluate(0.9)
        assert not cap.check(0.2).allowed
        clock.now = utc(2026, 8)
        assert cap.check(0.2).allowed
        assert cap.monthly_spend == 0.0

    def test_rolling_window_survives_month_rollover(self):
        clock = FakeClock(utc(2026, 7))
        cap = CostCap(multiplier=3.0, min_samples=5, clock=clock)
        for _ in range(5):
            cap.evaluate(0.02)
        clock.now = utc(2026, 8)
        assert not cap.evaluate(0.10).allowed


class TestCheckVersusEvaluate:
    def test_check_does_not_record(self):
        cap = CostCap()
        cap.check(0.5)
        assert cap.monthly_spend == 0.0
        assert cap.median is None

    def test_record_without_decision(self):
        cap = CostCap()
        cap.record(0.5)
        assert cap.monthly_spend == pytest.approx(0.5)
        assert cap.median == pytest.approx(0.5)

    def test_reset_clears_all_state(self):
        cap = CostCap()
        cap.evaluate(0.5)
        cap.reset()
        assert cap.monthly_spend == 0.0
        assert cap.median is None


class TestThreadSafety:
    def test_concurrent_evaluate_counts_all_spend(self):
        cap = CostCap()
        per_thread, threads = 200, 8

        def worker():
            for _ in range(per_thread):
                cap.evaluate(0.01)

        pool = [threading.Thread(target=worker) for _ in range(threads)]
        for t in pool:
            t.start()
        for t in pool:
            t.join()
        assert cap.monthly_spend == pytest.approx(per_thread * threads * 0.01)


class TestConstructorBoundaries:
    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"multiplier": 0.9}, "multiplier must be >= 1.0"),
            ({"window": 0}, "window must be >= 1"),
            ({"window": 10, "min_samples": 11}, "min_samples must be between 1 and window"),
            ({"absolute_ceiling": 0}, "absolute_ceiling must be positive"),
            ({"monthly_budget": 0}, "monthly_budget must be positive"),
        ],
    )
    def test_rejection_names_the_rule(self, kwargs, message):
        with pytest.raises(ValueError) as raised:
            CostCap(**kwargs)
        assert str(raised.value) == message

    def test_multiplier_of_one_is_accepted(self):
        CostCap(multiplier=1.0)
        CostCap(multiplier=1.5)

    def test_window_of_one_is_accepted(self):
        CostCap(window=1, min_samples=1)


class TestDefaults:
    def test_default_multiplier_is_three(self):
        cap = CostCap()
        for _ in range(5):
            cap.record(1.0)
        assert cap.check(3.0).allowed
        assert cap.check(3.5).trip == "rolling-median"

    def test_default_min_samples_is_five(self):
        cap = CostCap()
        for _ in range(4):
            cap.record(1.0)
        assert cap.check(100.0).allowed
        cap.record(1.0)
        assert cap.check(100.0).trip == "rolling-median"

    def test_default_window_holds_fifty(self):
        cap = CostCap()
        for _ in range(26):
            cap.record(10.0)
        for _ in range(25):
            cap.record(1.0)
        assert cap.median == 5.5


class TestCostErrorMessages:
    def test_wrong_type_names_the_type(self):
        with pytest.raises(TypeError) as raised:
            CostCap().check("0.5")
        assert str(raised.value) == "cost must be a number, got str"

    def test_negative_cost_echoes_the_value(self):
        with pytest.raises(ValueError) as raised:
            CostCap().check(-1)
        assert str(raised.value) == "cost must be a non-negative finite number, got -1"


class TestDecisionFields:
    def test_absolute_ceiling_decision_carries_every_field(self):
        cap = CostCap(absolute_ceiling=1.0)
        cap.record(0.25)
        assert cap.check(2.0) == Decision(False, "absolute-ceiling", 2.0, 1.0, 0.25, 0.25)

    def test_monthly_budget_decision_carries_every_field(self):
        cap = CostCap(monthly_budget=1.0)
        cap.record(0.5)
        assert cap.check(0.75) == Decision(False, "monthly-budget", 0.75, 1.0, 0.5, 0.5)

    def test_cost_landing_exactly_on_budget_is_allowed(self):
        cap = CostCap(monthly_budget=1.0)
        cap.record(0.5)
        assert cap.check(0.5).allowed

    def test_rolling_median_trip_carries_every_field(self):
        cap = CostCap(multiplier=2.0, min_samples=1)
        cap.record(1.0)
        assert cap.check(4.0) == Decision(False, "rolling-median", 4.0, 2.0, 1.0, 1.0)

    def test_allowed_decision_inside_the_cap_carries_every_field(self):
        cap = CostCap(multiplier=2.0, min_samples=1)
        cap.record(1.0)
        assert cap.check(1.5) == Decision(True, None, 1.5, 2.0, 1.0, 1.0)

    def test_cost_landing_exactly_on_median_cap_is_allowed(self):
        cap = CostCap(multiplier=2.0, min_samples=1)
        cap.record(1.0)
        assert cap.check(2.0).allowed

    def test_allowed_decision_during_warmup_carries_every_field(self):
        cap = CostCap()
        cap.record(0.5)
        assert cap.check(0.75) == Decision(True, None, 0.75, None, 0.5, 0.5)


class TestMonthBoundary:
    def test_spend_accumulates_within_the_new_month(self):
        clock = FakeClock(utc(2026, 7))
        cap = CostCap(clock=clock)
        cap.record(0.4)
        clock.now = utc(2026, 8)
        cap.record(0.4)
        cap.record(0.4)
        assert cap.monthly_spend == pytest.approx(0.8)

    def test_same_month_a_century_later_rolls(self):
        clock = FakeClock(utc(2026, 3))
        cap = CostCap(clock=clock)
        cap.record(1.0)
        clock.now = utc(2126, 3)
        assert cap.monthly_spend == 0.0

    def test_clock_is_read_at_construction_and_at_reset(self):
        reads = []

        def clock():
            reads.append(1)
            return utc(2026, 7)

        cap = CostCap(clock=clock)
        assert len(reads) == 1
        cap.reset()
        assert len(reads) == 2

    def test_default_clock_rolls_on_utc_not_local_time(self, monkeypatch):
        class EastOfUtc:
            instant = datetime(2026, 1, 31, 20, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz=None):
                if tz is None:
                    return (cls.instant + timedelta(hours=14)).replace(tzinfo=None)
                return cls.instant.astimezone(tz)

        monkeypatch.setattr(rolling_cost_cap, "datetime", EastOfUtc)
        cap = CostCap()
        cap.record(1.0)
        # local time (UTC+14) is already February at construction, so only a UTC key rolls
        EastOfUtc.instant = datetime(2026, 2, 1, 0, 30, tzinfo=timezone.utc)
        assert cap.monthly_spend == 0.0
