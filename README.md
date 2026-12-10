# Multi-factor stress test — 股票 + 股指期货 / stock + index futures

English first, 中文在后。英文精简版可单独看 [README_en.md](README_en.md)。

一个单文件、零依赖的测算工具：把 A 股现货 + IH/IF/IC/IM 空头的组合，在 **spot**、**borrow**、
**spot + borrow** 三类冲击下重新估值，并把每个超过损失阈值的场景标出来。

`portfolio_stress.py` · Python 3.6+ · 仅标准库 · 39 项测试 · 1,689 个情景

---

## Part 1 — English

### 1. Overview

Linear factor model, no instrument-level re-pricing:

| P&L source | Formula | Driver |
|---|---|---|
| Delta P&L | `Delta_bucket × spot move` | price shock per bucket |
| Borrow P&L | `borrow × borrow move × 10,000` | annualised borrow-rate shock (absolute bp) |
| Total | Delta + Borrow | — |

```
borrow       = -notional_leg / 10,000 × dte_leg / 365      (USD, per leg)
Delta_bucket = stock_bucket + sum(futures legs mapped to the bucket)  (IH→SSE50, IF→CSI300, IC→CSI500, IM→CSI1000)
Net delta bias = stock inventory + sum(index futures notional)
```

A contract given per tenor contributes **one leg per tenor**, so a calendar spread adds borrow
exposure on every leg while its deltas net inside the bucket.

`SMALL` is cash-only (no futures map to it), so a small-cap dislocation is pure delta.
Entry points: `CONFIG`, `build_portfolio()`, `build_spot_scenarios()`, `build_borrow_scenarios()`,
`run_stress()`, `write_reports()`.

### 2. Usage

```powershell
cd D:\quant\portfolio_stress
python portfolio_stress.py --out outputs\demo     # 1,689 scenarios + 3 files
python portfolio_stress.py --no-files             # console only
python portfolio_stress.py --help                 # every field as a flag
```

All inputs live in the `CONFIG` dict at the top of `portfolio_stress.py` (search for
`# EDIT HERE`). Edit that block and run the script — no separate config file, nothing to keep in
sync. It is plain Python, so comments and `_` digit separators are legal:

```python
CONFIG = {
    "valuation_date": "2026-12-09",
    "expiries": {"M1": "2026-12-18", "M2": "2027-01-15",
                 "Q1": "2027-03-19", "Q2": "2027-06-18"},
    "stock_inventory": 100_000_000,
    "futures_notional_by_tenor": {          # one entry per contract and tenor
        "IH": {"M1": -20_000_000},
        "IF": {"M1": -5_000_000, "M2": -15_000_000,
               "Q1": -15_000_000, "Q2": -15_000_000},
    },
    "allocation": {"SSE50": 0.30, "CSI300": 0.30, "CSI500": 0.20, "CSI1000": 0.10},
    "stress_threshold_pct": 5,
}
```

| Key | Meaning | Default |
|---|---|---|
| `valuation_date` | 测算日 | `2026-12-09` |
| `expiries` | M1/M2/Q1/Q2, must increase | 2026-12-18 … 2027-06-18 |
| `stock_inventory` | target stock inventory, USD | 100,000,000 |
| `futures_notional` | one total per contract, negative = short | −20m / −50m / −20m / −10m |
| `futures_notional_by_tenor` | notional per contract **and** tenor, e.g. `{"IF": {"M1": -5e6, "Q2": -15e6}}`; use instead of `futures_notional` | — |
| `allocation` | four weights; SMALL = 1 − sum; omit ⇒ 20% each | 30/30/20/10 |
| `tenor_by_index` | curve per contract (total-per-contract form only) | IH→M1, IF→M2, IC→Q1, IM→Q2 |
| `stress_threshold_usd` | loss threshold (or `stress_threshold_pct`) | 5 m (5% of stock) |

Give the futures book in **one** of the two forms: with the per-tenor matrix each open position is
its own borrow leg (own dte, tenor bucket, borrow), while the bucket delta is the sum of its legs.
If `CONFIG` carries both, the totals must equal the tenor sums.

One-off overrides without touching `CONFIG`: `--futures-by-tenor "IF.M1=-5000000"`,
`--threshold-pct 4`, `--borrow-set core`.

Tests: `python -m unittest discover -s tests -v` → 39 OK.

### 3. Scenarios

Spot (9), same move on all buckets except the last three:

| Scenario | SSE50 | CSI300 | CSI500 | CSI1000 | SMALL |
|---|---:|---:|---:|---:|---:|
| Rally small / large / severe | +5 / +10 / +30% | +5 / +10 / +30% | +5 / +10 / +30% | +5 / +10 / +30% | +5 / +10 / +30% |
| Selloff small / large / severe | −5 / −10 / −30% | same | same | same | same |
| Small-cap dislocation | −2% | −5% | −10% | −15% | −25% |
| Stimulus rally | +5% | +10% | +10% | +15% | +20% |
| Stock crisis | −20% | −25% | −30% | −35% | −40% |

Borrow = A × B × C: parallel up/down ±5/10/15% on IH/IF/IC/IM; term shapes (flatten 1.5/1.3/1.2/1.0,
steepen 1.0/1.2/1.3/1.5, butterfly 1.0/1.5/1.5/1.0, concave butterfly 1.5/1.0/1.0/1.5, front-end
2.0/1.5/1.0/1.0, back-end 1.0/1.0/1.5/2.0 on M1/M2/Q1/Q2); index bias (large 1.5/1.3/1.0/1.0,
small 1.0/1.0/1.3/1.5, divergence 1.0/1.0/−1.0/−1.0). `full` = 168 scenarios, `core` = 6.

Tenor bucket: `<15` 2W · `15–44` 1M · `45–74` 2M · `75–104` 3M · `105–194` 6M · `≥195` 9M.
Combined: 9 × 168 = 1,512 (grid) ⇒ **1,689** in total.

### 4. Reading the results

| Worst of | Scenario | Total P&L |
|---|---|---:|
| Spot | `SPOT-SMALL-CAP-DISLOCATION` | −1,700,000 |
| Borrow | `BOR-A-DOWN-SEVERE-BACK-SMALL` | −4,791,781 |
| Combined / overall | `SPOT-SMALL-CAP-DISLOCATION__BOR-A-DOWN-SEVERE-BACK-SMALL` | −6,491,781 (6.5% of stock, **BREACH**) |

13 of 1,689 scenarios lose more than USD 5,000,000. `worst_overall` = single worst scenario;
`worst_by_family` = worst spot-only / borrow-only / combined; `breaches` = every scenario above the
threshold (worst 20 listed); `loss_pct_of_stock` = loss vs stock inventory. Every result decomposes
into delta by bucket and borrow by contract/tenor.

### 5. Outputs

| File | Demo size | Content |
|---|---:|---|
| `scenario_results.csv` | 500 KB, 1,689 × 19 | every scenario: ids, tags, 5 spot moves, 4 borrow moves, P&L, loss, breach |
| `summary.json` | 6 KB | settings, portfolio (deltas, legs, `futures_by_tenor` in the per-tenor form), counts, worst_by_family, worst_overall, breaches |
| `report.md` | 8 KB | portfolio, futures-by-tenor matrix (per-tenor form), curve, legs, spot table, worst 20 borrow / combined, breach list |

Sample: `samples/stress_report_20261209_105910.md`.

### 6. Design decisions

Absolute (not relative) borrow shocks because there is no borrow-level input; delta netted per
bucket (five factors, explainable); borrow scaled by dte/365 with no discounting so the formula
reconciles by hand; threshold defaults to 5% of stock; the futures book can be given as one total
per contract or per tenor — the per-tenor matrix is preferred, because only it puts each rolled
position on its real expiry and makes the borrow shocks distinguishable; history replay is a
deliberate `NotImplementedError` placeholder; stdlib only, Python 3.6+; all files UTF-8 **without BOM**.

---

## Part 2 — 中文

### 1. 这是什么

把组合抽象成**线性因子模型**，不对个股重新定价，只算三个 P&L：

| P&L 来源 | 公式 | 驱动 |
|---|---|---|
| Delta P&L | `Delta_bucket × spot move` | 各桶价格冲击 |
| Borrow P&L | `borrow × borrow move × 10,000` | 借券费率冲击（绝对 bp） |
| 合计 | Delta + Borrow | — |

```
borrow       = -该腿期货名义 / 10,000 × (到期日 - 测算日) / 365        （USD，逐腿计算）
Delta_bucket = 该桶股票库存 + 映射到该桶的各条期货腿之和（IH→SSE50，IF→CSI300，IC→CSI500，IM→CSI1000）
Target net delta bias = 股票库存 + 四个期货名义之和
```

按期限录入的合约会拆成**每个期限一条腿**：日历价差在桶内 delta 相抵，但每条腿仍各自承担
自己的 dte / tenor bucket / borrow，所以 basis 风险不会被抵消掉。

Small Caps 只有现货、没有对应期货，所以小盘杀跌全靠 delta 体现。主要入口：`CONFIG`、
`build_portfolio()`、`build_spot_scenarios()`、`build_borrow_scenarios()`、`run_stress()`、
`write_reports()`。

### 2. 怎么用

```powershell
cd D:\quant\portfolio_stress
python portfolio_stress.py --out outputs\demo     # 跑 1,689 个情景并写三份报告
python portfolio_stress.py --no-files             # 只打印控制台
python portfolio_stress.py --help                 # CONFIG 里每个字段都对应一个命令行参数
```

所有输入都在 `portfolio_stress.py` 顶部的 `CONFIG` 字典里（搜索 `# EDIT HERE`）。改这个字典、
直接运行即可——没有额外的配置文件要维护。它本身就是 Python 代码，所以注释和 `_` 千分位分隔符都能用：

```python
CONFIG = {
    "valuation_date": "2026-12-09",
    "expiries": {"M1": "2026-12-18", "M2": "2027-01-15",
                 "Q1": "2027-03-19", "Q2": "2027-06-18"},
    "stock_inventory": 100_000_000,
    "futures_notional_by_tenor": {          # 每个品种、每个期限一个名义
        "IH": {"M1": -20_000_000},
        "IF": {"M1": -5_000_000, "M2": -15_000_000,
               "Q1": -15_000_000, "Q2": -15_000_000},
    },
    "allocation": {"SSE50": 0.30, "CSI300": 0.30, "CSI500": 0.20, "CSI1000": 0.10},
    "stress_threshold_pct": 5,
}
```

| 字段 | 含义 | 默认 |
|---|---|---|
| `valuation_date` | 测算日 | `2026-12-09` |
| `expiries` | M1/M2/Q1/Q2 四个到期日，必须递增 | 2026-12-18 … 2027-06-18 |
| `stock_inventory` | 目标股票库存 USD | 100,000,000 |
| `futures_notional` | 每个品种一个总名义，负数 = 空头 | −20m / −50m / −20m / −10m |
| `futures_notional_by_tenor` | 按**品种 + 期限**给名义，如 `{"IF": {"M1": -5e6, "Q2": -15e6}}`；与 `futures_notional` 二选一 | — |
| `allocation` | 四个权重，SMALL = 1 − 之和；不写则五个桶各 20% | 30/30/20/10 |
| `tenor_by_index` | 每个品种挂哪条曲线（仅"每品种一个总名义"时用） | IH→M1，IF→M2，IC→Q1，IM→Q2 |
| `stress_threshold_usd` | 损失阈值（也可写 `stress_threshold_pct`） | 5m（股票的 5%） |

期货头寸**二选一**录入：按期限矩阵录入时，每个持仓都是独立的一条 borrow 腿（各自的 dte、
tenor bucket、borrow），桶内 delta 取各腿之和；如果两种都写，总额必须等于各期限之和，否则直接报错。

不改 `CONFIG`、临时改一两个数：`--futures-by-tenor "IF.M1=-5000000"`、`--threshold-pct 4`、
`--borrow-set core` 等。

测试：`python -m unittest discover -s tests -v`，39 项全绿。

### 3. 情景定义

**Spot（9 个）** —— 前六个对所有桶同比例，后三个按桶单独给：

| 情景 | SSE50 | CSI300 | CSI500 | CSI1000 | Small Cap |
|---|---:|---:|---:|---:|---:|
| Rally 小 / 大 / 严重 | +5% / +10% / +30% | +5% / +10% / +30% | +5% / +10% / +30% | +5% / +10% / +30% | +5% / +10% / +30% |
| Selloff 小 / 大 / 严重 | −5% / −10% / −30% | 同上 | 同上 | 同上 | 同上 |
| 小盘杀跌 | −2% | −5% | −10% | −15% | −25% |
| 刺激上涨 | +5% | +10% | +10% | +15% | +20% |
| 股市危机 | −20% | −25% | −30% | −35% | −40% |

**Borrow（A × B × C）**：

| 模块 | 变体 | 作用方式 |
|---|---|---|
| A 平行 | 上/下 × 小/大/严重 = ±5% / ±10% / ±15% | IH/IF/IC/IM 同时同幅 |
| B 期限结构 | 变平、变陡、蝶式、凹蝶式、前端、后端 | 在 A 的基础上给 M1/M2/Q1/Q2 乘 1.5/1.3/1.2/1.0、1.0/1.2/1.3/1.5、1.0/1.5/1.5/1.0、1.5/1.0/1.0/1.5、2.0/1.5/1.0/1.0、1.0/1.0/1.5/2.0 |
| C 品种偏差 | 大盘放大、小盘放大、大小盘分化 | 在基础冲击上给 IH/IF/IC/IM 乘 1.5/1.3/1.0/1.0、1.0/1.0/1.3/1.5、1.0/1.0/−1.0/−1.0 |

三类可组合：`--borrow-set full`（默认）= 6 × 7 × 4 = **168** 个借券情景，`core` = 只跑 6 个平行。

Tenor bucket（到期日 − 测算日，天）：`<15` 2W · `15–44` 1M · `45–74` 2M · `75–104` 3M ·
`105–194` 6M · `≥195` 9M。

**Combined**：`--combined grid`（默认）= 9 × 168 = **1,512**；`core` = 9 × 6 = 54；`none` 关闭。
默认口径合计 9 + 168 + 1,512 = **1,689** 个情景。

### 4. 结果怎么读

内置示例（股票 1 亿、期货 −1 亿、阈值 5m、净 delta 0）：

| 最差 | 情景 | 合计 P&L |
|---|---|---:|
| 纯 Spot | `SPOT-SMALL-CAP-DISLOCATION` | −1,700,000 |
| 纯 Borrow | `BOR-A-DOWN-SEVERE-BACK-SMALL` | −4,791,781 |
| 组合 / 总体最差 | `SPOT-SMALL-CAP-DISLOCATION__BOR-A-DOWN-SEVERE-BACK-SMALL` | −6,491,781（股票的 6.5%，**BREACH**） |

1,689 个情景里有 13 个亏损超过 500 万美元。四个关键指标：

- **`worst_overall`**：单个最痛的情景，`loss = max(0, −total_pnl)`；
- **`worst_by_family`**：纯 spot / 纯 borrow / 组合各自最差 —— 纯 spot 回答"股票崩盘单独亏多少"，
  纯 borrow 回答"只有融资成本动会怎样"，组合才回答"两件事一起发生"；
- **`breaches`**：所有 `loss > 阈值` 的情景，`breach_count` 是数量，列表给最差 20 个（含分解）；
- **`loss_pct_of_stock`**：亏损占股票库存的比例，可直接和风险预算对比。

每个结果还带 `delta_pnl_by_bucket`、`borrow_pnl_by_contract`、`borrow_pnl_by_tenor`，
能看出是**哪条腿**在亏（分解之和 = 合计，测试里有断言）。

### 5. 输出文件

`--out DIR`（或默认 `outputs/stress_<时间戳>/`）写三个文件，均为 UTF-8 **无 BOM**：

| 文件 | 示例大小 | 内容 |
|---|---:|---|
| `scenario_results.csv` | 约 500 KB，1,689 行 × 19 列 | 每个情景：id、family、标签、5 个 spot 冲击、4 个 borrow 冲击、delta/borrow/合计 P&L、loss、loss%、是否 breach —— 可直接在 Excel 里透视 |
| `summary.json` | 6 KB | `settings`、`portfolio`（delta、各条 leg；按期限录入时含 `futures_by_tenor`）、`counts`、`worst_by_family`、`worst_overall`、`breaches`（最差 20） |
| `report.md` | 8 KB | 可直接阅读的报告：组合、期货分期限矩阵（按期限录入时）、到期曲线、借券腿、spot 表、最差 20 个 borrow、最差 20 个组合、突破清单 |

现成样例：`samples/stress_report_20261209_105910.md`。

### 6. 关键设计决策

- **Borrow 冲击按绝对 bp 处理，不做相对变化。** 因为输入里没有借券费率水平，"+5% borrow"
  只能理解为年化费率上移 500bp，所以 `borrow P&L = 名义 × dte/365 × move`；若要相对冲击，
  得先加一个 borrow level 输入。
- **Delta 按桶净额，不按合约拆分。** 现货和期货在五个桶内相抵，得到五个因子的 spot 敏感度，
  汇报时好解释；桶内再细分只会增加噪音。
- **借券 leg 只按 dte/365 缩放，不做贴现。** `borrow = −名义/10,000 × dte/365` 是题目口径，
  手算能对上，避免折扣因子带来的口径争议。
- **阈值默认股票的 5%。** 没给风险预算时也能直接跑出"是否突破"的结论；
  可用 `stress_threshold_pct` / `--threshold-pct` 覆盖。
- **History replay 是明确的占位。** `run_history_replay()` 抛 `NotImplementedError`：历史窗口、
  现货序列、借券曲线到四个合约的映射都还没定，定了以后接同一个 `Scenario` / `ScenarioResult`
  管线即可，报告代码不用改。
- **期货头寸支持两种录入方式。** 只给"每个品种一个总名义"（`futures_notional` + `tenor_by_index`）
  足以描述简单对冲；但真实组合会跨期限展期，只知道总额就会把整个头寸压在同一个到期日上，
  所有 borrow 情景都会被算错。因此按期限的矩阵是推荐口径；两种都写时会交叉校验总额。
- **单文件、只用标准库、支持 Python 3.6，不依赖 `dataclasses`。** 3.6 没有 `dataclasses` 包，
  所以值对象（input / leg / scenario / result）全部继承文件里一个约 60 行的 `Record` 基类：
  字段声明式、可冻结、支持位置或关键字传参，`==` / `repr` / `hash` 与 `@dataclass(frozen=True)` 行为一致。
  除了标准库（argparse、copy、csv、json、datetime、pathlib、typing）不 import 任何东西。
- **所有文件 UTF-8 无 BOM。** BOM 就是开头三个字节 `EF BB BF`；如果 `.py` 文件开头带上它，
  Python 3.6 会报 `SyntaxError: invalid character`（编辑器里通常显示成奇怪的字符）。
  PowerShell 5.1 的 `Set-Content -Encoding UTF8` 会自动加 BOM，改用
  `[System.IO.File]::WriteAllText($p, $t, (New-Object System.Text.UTF8Encoding($false)))`，
  或 `python -c "import io;p='f.py';d=io.open(p,encoding='utf-8-sig').read();io.open(p,'w',encoding='utf-8',newline='\n').write(d)"`。
