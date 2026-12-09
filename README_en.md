# Multi-factor stress test — stock + index futures (English)

A single-file, dependency-free tool that re-prices a China equity book (cash + IH/IF/IC/IM shorts)
under **spot**, **borrow** and **spot + borrow** shocks, and flags every scenario that breaches a
loss threshold.

`portfolio_stress.py` · Python 3.6+ · standard library only · 28 tests · 1,689 scenarios

## 1. What this is

The book is modelled as a **linear factor model** — no re-pricing of individual names:

| P&L source | Formula | Driver |
|---|---|---|
| Delta | `Delta_bucket × spot move` | price shock per bucket |
| Borrow | `borrow × borrow move × 10,000` | annualised borrow-rate shock (absolute bp) |
| Total | Delta + Borrow | — |

with

```
borrow      = -notional / 10,000 × dte / 365        (scaled borrow, USD)
Delta_bucket = stock_bucket + mapped futures notional (IH→SSE50, IF→CSI300, IC→CSI500, IM→CSI1000)
Net delta bias = stock inventory + sum(index futures notional)
```

`SMALL` (Small Caps) has cash only — no futures map to it, so a small-cap dislocation shows up
purely through delta.

Main entry points: `CONFIG` (inputs), `build_portfolio()`, `build_spot_scenarios()`,
`build_borrow_scenarios()`, `run_stress()`, `write_reports()`.

## 2. How to run

```powershell
cd D:\quant\portfolio_stress
python portfolio_stress.py --out outputs\demo     # 1,689 scenarios + 3 report files
python portfolio_stress.py                        # same, into outputs\stress_<timestamp>\
python portfolio_stress.py --no-files             # console only
python portfolio_stress.py --help                 # every CONFIG field as a flag
```

Only the `CONFIG` block at the top of the file has to be edited for a normal run; flags are for
one-off overrides:

```powershell
python portfolio_stress.py --valuation-date 2026-12-10 `
  --futures "IH=-25000000,IF=-45000000,IC=-20000000,IM=-10000000" `
  --threshold-pct 4 --borrow-set core --out outputs\weak
```

| `CONFIG` key | Meaning | Default |
|---|---|---|
| `valuation_date` | 测算日 | `2026-12-09` |
| `expiries` | four expiries M1/M2/Q1/Q2, must be increasing | 2026-12-18 … 2027-06-18 |
| `stock_inventory` | target stock inventory, USD | 100,000,000 |
| `futures_notional` | IH/IF/IC/IM, negative = short | −20m / −50m / −20m / −10m |
| `allocation` | SSE50/CSI300/CSI500/CSI1000 weights; SMALL = 1 − sum; omit ⇒ 20% each | 30/30/20/10 |
| `tenor_by_index` | which curve each contract sits on | IH→M1, IF→M2, IC→Q1, IM→Q2 |
| `stress_threshold_usd` | loss threshold (or `stress_threshold_pct`) | 5 m (5% of stock) |

Run the tests with `python -m unittest discover -s tests -v` (28 tests, all green).

## 3. Scenarios

### Spot (9)

| Scenario | SSE50 | CSI300 | CSI500 | CSI1000 | SMALL |
|---|---:|---:|---:|---:|---:|
| Rally small / large / severe | +5% | +5% | +5% | +5% | +5% |
| | +10% | +10% | +10% | +10% | +10% |
| | +30% | +30% | +30% | +30% | +30% |
| Selloff small / large / severe | −5% | −5% | −5% | −5% | −5% |
| | −10% | −10% | −10% | −10% | −10% |
| | −30% | −30% | −30% | −30% | −30% |
| Small-cap dislocation | −2% | −5% | −10% | −15% | −25% |
| Stimulus rally | +5% | +10% | +10% | +15% | +20% |
| Stock crisis | −20% | −25% | −30% | −35% | −40% |

### Borrow (A × B × C)

| Block | Variants | Effect |
|---|---|---|
| A. Parallel | up/down × small/large/severe = ±5/10/15% | same move on IH/IF/IC/IM |
| B. Term structure | flatten, steepen, butterfly, concave butterfly, front-end, back-end | multipliers on M1/M2/Q1/Q2 = 1.5/1.3/1.2/1.0 · 1.0/1.2/1.3/1.5 · 1.0/1.5/1.5/1.0 · 1.5/1.0/1.0/1.5 · 2.0/1.5/1.0/1.0 · 1.0/1.0/1.5/2.0 |
| C. Index bias | large-cap, small-cap, large−small divergence | multipliers on IH/IF/IC/IM = 1.5/1.3/1.0/1.0 · 1.0/1.0/1.3/1.5 · 1.0/1.0/−1.0/−1.0 |

A/B/C compose: `--borrow-set full` = 6 × 7 × 4 = **168** borrow scenarios (flat included),
`--borrow-set core` = the 6 parallel ones only.

Tenor bucket by days-to-expiry: `<15` 2W, `15–44` 1M, `45–74` 2M, `75–104` 3M, `105–194` 6M, `≥195` 9M.

### Combined

`--combined grid` (default) = 9 spot × 168 borrow = **1,512**; `core` = 9 × 6 = 54; `none` = off.
Total for the default settings: 9 + 168 + 1,512 = **1,689**.

## 4. How to read the results

Demo book (stock 100m, futures −100m, threshold 5m, net delta 0):

| Worst of | Scenario | Total P&L | Loss |
|---|---|---:|---:|
| Spot | `SPOT-SMALL-CAP-DISLOCATION` | −1,700,000 | 1.7m |
| Borrow | `BOR-A-DOWN-SEVERE-BACK-SMALL` | −4,791,781 | 4.8m |
| Combined | `SPOT-SMALL-CAP-DISLOCATION__BOR-A-DOWN-SEVERE-BACK-SMALL` | −6,491,781 | 6.5m |
| Overall | same combined scenario | −6,491,781 | **BREACH** (6.5% of stock) |

13 of 1,689 scenarios lose more than USD 5,000,000.

The four numbers that matter:

- **`worst_overall`** — single most painful scenario; `loss = max(0, −total_pnl)`.
- **`worst_by_family`** — worst spot-only, worst borrow-only, worst combined. Spot-only answers
  "what does a pure equity crash cost me", borrow-only "what if funding only moves".
- **`breaches`** — every scenario with `loss > stress_threshold`; `breach_count` says how many, the
  list holds the worst 20 with full decomposition.
- **`loss_pct_of_stock`** — loss as % of stock inventory; compare it to your risk budget directly.

Each result also decomposes into `delta_pnl_by_bucket`, `borrow_pnl_by_contract`,
`borrow_pnl_by_tenor`, so you can see *which leg* hurts (the sums are asserted to equal the total).

## 5. Output files

`--out DIR` (or `outputs/stress_<timestamp>/`) writes three files, all UTF-8 without BOM:

| File | Size (demo) | Content |
|---|---:|---|
| `scenario_results.csv` | ~500 KB, 1,689 rows × 19 cols | every scenario: ids, tags, 5 spot moves, 4 borrow moves, delta/borrow/total P&L, loss, loss %, breach flag — pivot in Excel |
| `summary.json` | 6 KB | `valuation_date`, `settings`, `portfolio` (deltas, legs), `counts`, `worst_by_family`, `worst_overall`, `breaches` (worst 20) |
| `report.md` | 8 KB | ready-to-read report: portfolio, expiry curve, borrow legs, spot table, worst 20 borrow, worst 20 combined, breach list |

A pre-generated sample lives in `samples/stress_report_20261209_105910.md`.

## 6. Design decisions

- **Borrow shocks are absolute rate moves, not relative.** With no borrow *level* input, "borrow +5%"
  can only mean +500 bp annualised, so `borrow P&L = notional × dte/365 × move`. Add a borrow-level
  input first if you want relative shocks.
- **Delta is per bucket, not per contract.** Cash and futures are netted inside each of the five
  buckets, so the result is a five-factor spot sensitivity that is easy to explain to risk.
- **Borrow legs are scaled by day count, not discounted.** `borrow = −notional/10,000 × dte/365`
  is the specification's definition; no discounting, so numbers reconcile with the formula by hand.
- **Threshold defaults to 5% of stock inventory**, so the exercise is meaningful without an explicit
  risk appetite number; `stress_threshold_pct` / `--threshold-pct` overrides it.
- **History replay is deliberately unimplemented** (`run_history_replay` raises `NotImplementedError`):
  window, spot series and borrow-curve mapping are still open. It plugs into the same
  `Scenario`/`ScenarioResult` pipeline once defined.
- **Standard library only, Python 3.6+, and no `dataclasses` dependency.** Value objects (input,
  leg, scenario, result) inherit a ~60-line `Record` base class defined in the module: declarative
  fields, frozen, positional-or-keyword init, with `==` / `repr` / `hash` behaving like
  `@dataclass(frozen=True)`. Imports are argparse, copy, csv, json, sys, datetime, pathlib, typing.
- **Files are UTF-8 without BOM.** A BOM is the three bytes `EF BB BF`; if they appear at the top of
  a `.py` file Python 3.6 fails with `SyntaxError: invalid character` (it shows up as odd characters
  in the editor). PowerShell 5.1 `Set-Content -Encoding UTF8` adds one — rewrite with
  `[System.IO.File]::WriteAllText($p, $t, (New-Object System.Text.UTF8Encoding($false)))`, or
  `python -c "import io;p='f.py';d=io.open(p,encoding='utf-8-sig').read();io.open(p,'w',encoding='utf-8',newline='\n').write(d)"`.
