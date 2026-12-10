"""Acceptance tests for portfolio_stress.py.

Run with:  python -m unittest discover -s tests -v
"""

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import portfolio_stress as ps  # noqa: E402


def demo_input(**overrides):
    data = {
        "valuation_date": "2026-12-09",
        "expiries": {
            "M1": "2026-12-18",
            "M2": "2027-01-15",
            "Q1": "2027-03-19",
            "Q2": "2027-06-18",
        },
        "stock_inventory": 100_000_000,
        "futures_notional": {
            "IH": -20_000_000,
            "IF": -50_000_000,
            "IC": -20_000_000,
            "IM": -10_000_000,
        },
        "allocation": {"SSE50": 0.30, "CSI300": 0.30, "CSI500": 0.20, "CSI1000": 0.10},
        "stress_threshold_usd": 5_000_000,
    }
    data.update(overrides)
    return ps.PortfolioInput.from_dict(data)


class TenorBucketTests(unittest.TestCase):
    def test_boundaries(self):
        cases = {
            0: "2W",
            14: "2W",
            15: "1M",
            44: "1M",
            45: "2M",
            74: "2M",
            75: "3M",
            104: "3M",
            105: "6M",
            194: "6M",
            195: "9M",
            400: "9M",
        }
        for dte, expected in cases.items():
            self.assertEqual(ps.tenor_bucket(dte), expected, f"dte={dte}")


class AllocationTests(unittest.TestCase):
    def test_none_is_equal_weight(self):
        weights = ps.resolve_allocation(None)
        for bucket in ps.INDEX_BUCKETS:
            self.assertAlmostEqual(weights[bucket], 0.20)

    def test_small_cap_takes_residual(self):
        weights = ps.resolve_allocation(
            {"SSE50": 0.30, "CSI300": 0.30, "CSI500": 0.20, "CSI1000": 0.10}
        )
        self.assertAlmostEqual(weights["SMALL"], 0.10)
        self.assertAlmostEqual(sum(weights.values()), 1.0)

    def test_explicit_small_cap_must_sum_to_one(self):
        with self.assertRaises(ps.StressInputError):
            ps.resolve_allocation(
                {"SSE50": 0.3, "CSI300": 0.3, "CSI500": 0.2, "CSI1000": 0.1, "SMALL": 0.2}
            )

    def test_over_allocated_rejected(self):
        with self.assertRaises(ps.StressInputError):
            ps.resolve_allocation(
                {"SSE50": 0.5, "CSI300": 0.4, "CSI500": 0.2, "CSI1000": 0.1}
            )


class PortfolioTests(unittest.TestCase):
    def test_demo_portfolio(self):
        portfolio = ps.build_portfolio(demo_input())
        self.assertAlmostEqual(portfolio.stock_by_bucket["SSE50"], 30_000_000)
        self.assertAlmostEqual(portfolio.stock_by_bucket["SMALL"], 10_000_000)
        self.assertAlmostEqual(portfolio.delta_by_bucket["SSE50"], 10_000_000)
        self.assertAlmostEqual(portfolio.delta_by_bucket["CSI300"], -20_000_000)
        self.assertAlmostEqual(portfolio.delta_by_bucket["CSI500"], 0.0)
        self.assertAlmostEqual(portfolio.delta_by_bucket["CSI1000"], 0.0)
        self.assertAlmostEqual(portfolio.delta_by_bucket["SMALL"], 10_000_000)
        self.assertAlmostEqual(portfolio.net_delta, 0.0)
        self.assertAlmostEqual(portfolio.threshold_usd, 5_000_000)

    def test_borrow_formula(self):
        # borrow = -notional / 10000 * dte / 365, with dte = 9 for M1.
        portfolio = ps.build_portfolio(demo_input())
        ih = portfolio.legs[0]
        self.assertEqual(ih.contract, "IH")
        self.assertEqual(ih.dte_days, 9)
        self.assertEqual(ih.tenor_bucket, "2W")
        self.assertAlmostEqual(ih.borrow, 20_000_000 / 10_000 * 9 / 365)
        self.assertAlmostEqual(portfolio.total_borrow, 1_627.39726027, places=6)

    def test_tenor_override(self):
        portfolio = ps.build_portfolio(
            demo_input(tenor_by_index={"IH": "Q2", "IF": "Q2", "IC": "Q2", "IM": "Q2"})
        )
        self.assertEqual({leg.tenor for leg in portfolio.legs}, {"Q2"})
        self.assertEqual({leg.dte_days for leg in portfolio.legs}, {191})

    def test_expiries_must_be_ordered(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(
                demo_input(
                    expiries={
                        "M1": "2027-01-15",
                        "M2": "2026-12-18",
                        "Q1": "2027-03-19",
                        "Q2": "2027-06-18",
                    }
                )
            )

    def test_expiry_must_be_after_valuation(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(
                demo_input(
                    expiries={
                        "M1": "2026-12-09",
                        "M2": "2027-01-15",
                        "Q1": "2027-03-19",
                        "Q2": "2027-06-18",
                    }
                )
            )

    def test_unknown_contract_rejected(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(demo_input(futures_notional={"IZ": 1_000_000}))


class ScenarioCountTests(unittest.TestCase):
    def test_spot_count(self):
        self.assertEqual(len(ps.build_spot_scenarios()), 9)

    def test_borrow_counts(self):
        self.assertEqual(len(ps.build_borrow_scenarios("core")), 6)
        self.assertEqual(len(ps.build_borrow_scenarios("full")), 6 * 7 * 4)

    def test_total_counts(self):
        self.assertEqual(len(ps.run_stress(demo_input(), combined="none").results), 177)
        self.assertEqual(len(ps.run_stress(demo_input(), borrow_set="core").results), 69)
        self.assertEqual(len(ps.run_stress(demo_input()).results), 9 + 168 + 9 * 168)

    def test_scenario_ids_unique(self):
        run = ps.run_stress(demo_input())
        ids = [scenario.scenario_id for scenario in run.scenarios]
        self.assertEqual(len(ids), len(set(ids)))


class PnlTests(unittest.TestCase):
    def setUp(self):
        self.portfolio = ps.build_portfolio(demo_input())

    def scenario(self, **kwargs):
        defaults = {"scenario_id": "T", "family": "test", "label": "test"}
        defaults.update(kwargs)
        return ps.Scenario(**defaults)

    def test_flat_scenario_is_zero(self):
        result = ps.evaluate(self.portfolio, self.scenario())
        self.assertAlmostEqual(result.total_pnl, 0.0)
        self.assertFalse(result.breach)

    def test_parallel_rally(self):
        # Net delta is 0, so a uniform rally produces no delta P&L.
        result = ps.evaluate(
            self.portfolio,
            self.scenario(spot_moves={bucket: 0.10 for bucket in ps.INDEX_BUCKETS}),
        )
        self.assertAlmostEqual(result.delta_pnl, 0.0, places=6)

    def test_severe_rally_on_net_long_book(self):
        portfolio = ps.build_portfolio(
            demo_input(futures_notional={"IH": -10_000_000})
        )
        result = ps.evaluate(
            portfolio,
            self.scenario(spot_moves={bucket: 0.30 for bucket in ps.INDEX_BUCKETS}),
        )
        # net delta = 100m - 10m = 90m; 30% of that is 27m.
        self.assertAlmostEqual(result.delta_pnl, 27_000_000, places=4)
        self.assertAlmostEqual(result.total_pnl, 27_000_000, places=4)
        self.assertFalse(result.breach)

    def test_borrow_parallel_up_pnl(self):
        result = ps.evaluate(
            self.portfolio,
            self.scenario(borrow_shock=ps.BorrowShock(parallel=0.05)),
        )
        # PnL = sum(notional * dte/365 * 5%) over the four legs.
        expected = sum(
            -leg.notional / 10_000 * leg.dte_days / 365 * 0.05 * 10_000
            for leg in self.portfolio.legs
        )
        self.assertAlmostEqual(result.borrow_pnl, expected, places=4)
        self.assertGreater(result.borrow_pnl, 0)
        # Delta must not move on a pure borrow shock.
        self.assertAlmostEqual(result.delta_pnl, 0.0)

    def test_term_shape_multipliers(self):
        # Flattener on a +5% parallel: M1 7.5%, M2 6.5%, Q1 6.0%, Q2 5.0%.
        shock = ps.BorrowShock(parallel=0.05, term_shape="FLAT")
        for tenor, expected in (("M1", 0.075), ("M2", 0.065), ("Q1", 0.06), ("Q2", 0.05)):
            self.assertAlmostEqual(shock.move_for("IH", tenor), expected)

    def test_index_bias_multipliers(self):
        large = ps.BorrowShock(parallel=0.10, index_bias="LARGE")
        self.assertAlmostEqual(large.move_for("IH", "M1"), 0.15)
        self.assertAlmostEqual(large.move_for("IF", "M1"), 0.13)
        self.assertAlmostEqual(large.move_for("IC", "M1"), 0.10)
        small = ps.BorrowShock(parallel=0.10, index_bias="SMALL")
        self.assertAlmostEqual(small.move_for("IC", "M1"), 0.13)
        self.assertAlmostEqual(small.move_for("IM", "M1"), 0.15)
        divergence = ps.BorrowShock(parallel=0.10, index_bias="DIV")
        self.assertAlmostEqual(divergence.move_for("IH", "M1"), 0.10)
        self.assertAlmostEqual(divergence.move_for("IC", "M1"), -0.10)
        self.assertAlmostEqual(divergence.move_for("IM", "M1"), -0.10)

    def test_decomposition_adds_up(self):
        run = ps.run_stress(demo_input(), borrow_set="core")
        for result in run.family("combined"):
            self.assertAlmostEqual(
                sum(result.borrow_pnl_by_contract.values()), result.borrow_pnl, places=6
            )
            self.assertAlmostEqual(
                sum(result.delta_pnl_by_bucket.values()), result.delta_pnl, places=6
            )
            self.assertAlmostEqual(
                result.delta_pnl + result.borrow_pnl, result.total_pnl, places=6
            )

    def test_breach_flag(self):
        portfolio = ps.build_portfolio(demo_input(futures_notional={}))
        result = ps.evaluate(
            portfolio,
            self.scenario(spot_moves={bucket: -0.10 for bucket in ps.INDEX_BUCKETS}),
        )
        self.assertAlmostEqual(result.delta_pnl, -10_000_000)
        self.assertTrue(result.breach)
        self.assertAlmostEqual(result.loss, 10_000_000)


class ReportTests(unittest.TestCase):
    def test_reports_written(self):
        import json
        import shutil

        run = ps.run_stress(demo_input(), borrow_set="core", combined="core")
        directory = Path(__file__).resolve().parent / "_report_tmp"
        self.addCleanup(shutil.rmtree, directory, True)
        ps.write_reports(run, directory)
        for name in ("scenario_results.csv", "summary.json", "report.md"):
            path = directory / name
            self.assertTrue(path.exists(), name)
            self.assertGreater(path.stat().st_size, 0, name)

        payload = json.loads((directory / "summary.json").read_text("utf-8"))
        self.assertEqual(payload["counts"]["total"], 69)
        self.assertIn(
            payload["worst_overall"]["family"], {"spot", "borrow", "combined"}
        )
        self.assertLessEqual(payload["worst_overall"]["total_pnl"], 0.0)
        self.assertEqual(payload["portfolio"]["stock_inventory"], 100_000_000)


class EmbeddedConfigTests(unittest.TestCase):
    def test_config_is_valid(self):
        portfolio = ps.build_portfolio(ps.PortfolioInput.from_dict(ps.CONFIG))
        self.assertEqual(portfolio.stock_inventory, 100_000_000)
        self.assertEqual(len(portfolio.legs), 4)
        self.assertAlmostEqual(portfolio.net_delta, 0.0, places=6)

    def test_cli_runs_from_embedded_config(self):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = ps.main(["--no-files"])
        self.assertEqual(code, 0)
        self.assertIn("MULTI-FACTOR STRESS TEST", buffer.getvalue())
        self.assertIn("Scenarios: 1,689", buffer.getvalue())

    def test_missing_required_field_rejected(self):
        with self.assertRaises(ps.StressInputError):
            ps.PortfolioInput.from_dict({"stock_inventory": 1.0})

    def test_cli_overrides_config(self):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = ps.main(
                ["--no-files", "--borrow-set", "core", "--combined", "none",
                 "--stock", "50000000", "--threshold-pct", "2"]
            )
        self.assertEqual(code, 0)
        text = buffer.getvalue()
        self.assertIn("Stock inventory USD 50,000,000", text)
        self.assertIn("Stress threshold USD 1,000,000", text)
        self.assertIn("Scenarios: 15", text)


class FuturesByTenorTests(unittest.TestCase):
    """A book quoted per contract and tenor instead of one total per contract."""

    MATRIX = {
        "IH": {"M1": -20_000_000},
        "IF": {
            "M1": -5_000_000,
            "M2": -15_000_000,
            "Q1": -15_000_000,
            "Q2": -15_000_000,
        },
        "IC": {"Q1": -20_000_000},
        "IM": {"Q2": -10_000_000},
    }

    def matrix_input(self, matrix=None, totals=None, **overrides):
        return demo_input(
            futures_notional={} if totals is None else totals,
            futures_notional_by_tenor=self.MATRIX if matrix is None else matrix,
            **overrides,
        )

    def test_one_leg_per_position(self):
        portfolio = ps.build_portfolio(self.matrix_input())
        self.assertEqual(len(portfolio.legs), 7)
        if_legs = [leg for leg in portfolio.legs if leg.contract == "IF"]
        self.assertEqual([leg.tenor for leg in if_legs], ["M1", "M2", "Q1", "Q2"])
        self.assertEqual([leg.dte_days for leg in if_legs], [9, 37, 100, 191])
        self.assertEqual(
            [leg.tenor_bucket for leg in if_legs], ["2W", "1M", "3M", "6M"]
        )

    def test_borrow_uses_each_leg_tenor(self):
        portfolio = ps.build_portfolio(self.matrix_input())
        by_key = {(leg.contract, leg.tenor): leg for leg in portfolio.legs}
        self.assertAlmostEqual(
            by_key[("IF", "M1")].borrow, 5_000_000 / 10_000 * 9 / 365
        )
        self.assertAlmostEqual(
            by_key[("IF", "Q2")].borrow, 15_000_000 / 10_000 * 191 / 365
        )
        self.assertAlmostEqual(portfolio.total_borrow, 2_480.82191780, places=6)

    def test_delta_is_the_sum_of_the_legs(self):
        portfolio = ps.build_portfolio(self.matrix_input())
        self.assertAlmostEqual(portfolio.futures_notional["IF"], -50_000_000)
        self.assertAlmostEqual(portfolio.delta_by_bucket["CSI300"], -20_000_000)
        self.assertAlmostEqual(portfolio.net_delta, 0.0)

    def test_netting_a_tenor_keeps_the_borrow(self):
        portfolio = ps.build_portfolio(
            self.matrix_input({"IF": {"M1": -10_000_000, "M2": 10_000_000}})
        )
        self.assertEqual(len(portfolio.legs), 2)
        self.assertAlmostEqual(portfolio.delta_by_bucket["CSI300"], 30_000_000)
        self.assertAlmostEqual(portfolio.futures_notional["IF"], 0.0)
        self.assertAlmostEqual(portfolio.total_borrow, 24.65753425 - 101.36986301, places=6)

    def test_totals_must_agree_with_the_tenor_sum(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(
                self.matrix_input(totals={"IF": -40_000_000})
            )

    def test_tenor_by_index_rejected_with_a_matrix(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(
                self.matrix_input(tenor_by_index={"IF": "Q2"})
            )

    def test_unknown_tenor_rejected(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(self.matrix_input({"IF": {"M3": -1_000_000}}))

    def test_unknown_contract_rejected(self):
        with self.assertRaises(ps.StressInputError):
            ps.build_portfolio(self.matrix_input({"IZ": {"M1": -1_000_000}}))

    def test_flat_positions_are_skipped(self):
        portfolio = ps.build_portfolio(
            self.matrix_input({"IF": {"M1": 0, "M2": -50_000_000}})
        )
        self.assertEqual([leg.tenor for leg in portfolio.legs], ["M2"])
        self.assertAlmostEqual(portfolio.futures_notional["IH"], 0.0)

    def test_curve_marks_only_held_tenors(self):
        portfolio = ps.build_portfolio(
            self.matrix_input({"IF": {"Q2": -50_000_000}})
        )
        held = [row["tenor"] for row in portfolio.curve() if row["held"]]
        self.assertEqual(held, ["Q2"])


class ParameterFileTests(unittest.TestCase):
    def setUp(self):
        import json
        import shutil
        import uuid

        self._json = json
        self._dir = Path(__file__).resolve().parent / "_params_tmp"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._name = uuid.uuid4().hex
        self.addCleanup(shutil.rmtree, self._dir, True)

    def write_params(self, payload):
        path = self._dir / ("params_%s.json" % self._name)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(
                payload if isinstance(payload, str) else self._json.dumps(payload)
            )
        return path

    def test_shipped_parameter_file(self):
        params = ps.load_config(Path(__file__).resolve().parents[1] / "params.json")
        portfolio = ps.build_portfolio(
            ps.PortfolioInput.from_dict(ps.merge_config(ps.CONFIG, params))
        )
        self.assertEqual(len(portfolio.legs), 7)
        self.assertAlmostEqual(portfolio.net_delta, 0.0)
        self.assertAlmostEqual(portfolio.futures_notional["IF"], -50_000_000)

    def test_matrix_replaces_the_default_totals(self):
        merged = ps.merge_config(
            ps.CONFIG, {"futures_notional_by_tenor": {"IF": {"M1": -1_000_000}}}
        )
        self.assertNotIn("futures_notional", merged)
        self.assertIn("futures_notional_by_tenor", merged)

    def test_totals_replace_the_default_matrix(self):
        base = dict(ps.CONFIG)
        base["futures_notional_by_tenor"] = {"IF": {"M1": -1_000_000}}
        merged = ps.merge_config(base, {"futures_notional": {"IF": -2_000_000}})
        self.assertNotIn("futures_notional_by_tenor", merged)

    def test_unknown_key_rejected(self):
        path = self.write_params({"stok_inventory": 1})
        with self.assertRaises(ps.StressInputError):
            ps.load_config(path)

    def test_invalid_json_rejected(self):
        path = self.write_params('{"stock_inventory": ')
        with self.assertRaises(ps.StressInputError):
            ps.load_config(path)

    def test_missing_file_rejected(self):
        with self.assertRaises(ps.StressInputError):
            ps.load_config(self._dir / "nope.json")

    def test_partial_file_keeps_config_defaults(self):
        path = self.write_params({"stock_inventory": 50_000_000})
        params = ps.load_config(path)
        portfolio = ps.build_portfolio(
            ps.PortfolioInput.from_dict(ps.merge_config(ps.CONFIG, params))
        )
        self.assertEqual(portfolio.stock_inventory, 50_000_000)
        self.assertAlmostEqual(portfolio.total_futures_notional, -100_000_000)
        self.assertAlmostEqual(portfolio.threshold_usd, 5_000_000)

    def test_cli_runs_from_parameter_file(self):
        import contextlib
        import io

        path = self.write_params(
            {
                "valuation_date": "2026-12-09",
                "expiries": {
                    "M1": "2026-12-18",
                    "M2": "2027-01-15",
                    "Q1": "2027-03-19",
                    "Q2": "2027-06-18",
                },
                "stock_inventory": 100_000_000,
                "futures_notional_by_tenor": {"IF": {"M1": -50_000_000}},
                "stress_threshold_pct": 5,
            }
        )
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = ps.main(
                ["--config", str(path), "--no-files", "--borrow-set", "core",
                 "--combined", "none"]
            )
        self.assertEqual(code, 0)
        text = buffer.getvalue()
        self.assertIn("Scenarios: 15", text)
        self.assertIn("Futures notional by contract and tenor", text)
        self.assertIn("-50,000,000", text)

    def test_cli_reports_a_broken_parameter_file(self):
        import contextlib
        import io

        path = self.write_params({"nope": 1})
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = ps.main(["--config", str(path), "--no-files"])
        self.assertEqual(code, 2)
        self.assertIn("unknown key", stderr.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
