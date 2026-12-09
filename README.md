# Multi-factor stress test: spot / borrow / spot+borrow

一个单文件、零依赖（只用标准库）的投资组合压力测试脚本，覆盖 A 股现货 + 股指期货对冲组合。

**所有输入参数都写在 `portfolio_stress.py` 顶部的 `CONFIG` 块里，不需要任何外部 JSON 文件。**

- `portfolio_stress.py` —— 全部逻辑（参数块、组合建模、情景库、P&L 归因、报告输出、CLI）
- `tests/test_portfolio_stress.py` —— 28 个验收测试（区间边界、公式、分解恒等式、情景总数、报告写入、内嵌配置可跑）
- `outputs/<run>/` —— 每次运行产出的 `scenario_results.csv` / `summary.json` / `report.md`（不进 git）
- `samples/stress_report_20261209_105910.md` —— 内置 CONFIG 的样例 `report.md`，不跑代码也能看输出长什么样

## 快速开始

```powershell
cd D:\quant\portfolio_stress

# 先改文件顶部的 CONFIG 块，然后：
python portfolio_stress.py --out outputs\demo      # 跑 1,689 个情景并写三份报告
python portfolio_stress.py                          # 同样跑全量，落到 outputs\stress_<时间戳>\
python portfolio_stress.py --no-files               # 只打印控制台，不写文件

# 临时改一两个字段、不动代码
python portfolio_stress.py --valuation-date 2026-12-10 `
  --futures "IH=-25000000,IF=-45000000,IC=-20000000,IM=-10000000" `
  --threshold-pct 4 --borrow-set core --out outputs\tweak

python -m unittest discover -s tests -v
```

## 改参数：只改文件顶部 `CONFIG`

```python
CONFIG: dict[str, Any] = {
    "valuation_date": "2026-12-09",          # 也可以写 date(2026, 12, 9)
    "expiries": {
        "M1": "2026-12-18",   # 9 天   -> 2W
        "M2": "2027-01-15",   # 37 天  -> 1M
        "Q1": "2027-03-19",   # 100 天 -> 3M
        "Q2": "2027-06-18",   # 191 天 -> 6M
    },
    "stock_inventory": 100_000_000,
    "futures_notional": {"IH": -20_000_000, "IF": -50_000_000,
                         "IC": -20_000_000, "IM": -10_000_000},
    "allocation": {"SSE50": 0.30, "CSI300": 0.30, "CSI500": 0.20, "CSI1000": 0.10},
    "stress_threshold_usd": 5_000_000,
}
```

紧跟其后的 `BORROW_SET` / `COMBINED` 控制情景范围（`full`/`core`、`grid`/`core`/`none`）。

字段说明见下表；`tenor_by_index` 默认不写即可（`IH→M1, IF→M2, IC→Q1, IM→Q2`）。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `valuation_date` | `"YYYY-MM-DD"` 或 `date` | ✅ | 测算日 |
| `expiries` | `{M1,M2,Q1,Q2: 日期}` | ✅ | 四个到期日，必须 `M1 <= M2 <= Q1 <= Q2` 且都晚于测算日 |
| `stock_inventory` | float | ✅ | 目标股票库存（USD），必须 > 0 |
| `futures_notional` | `{IH,IF,IC,IM: float}` | | 股指期货名义金额（USD），负数为空头对冲；缺省为 0 |
| `allocation` | `{SSE50,CSI300,CSI500,CSI1000,SMALL: float}` | | 股票库存分配比例 |
| `tenor_by_index` | `{IH,IF,IC,IM: M1..Q2}` | | 每个品种挂在哪条到期曲线上，缺省 `IH→M1, IF→M2, IC→Q1, IM→Q2` |
| `stress_threshold_usd` | float | | 损失阈值（USD），缺省 = 5% × 股票库存 |
| `stress_threshold_pct` | float | | 以股票库存百分比给阈值（如 `5` 表示 5%），与上一字段二选一 |

分配比例的规则：

1. 不写 `allocation` → 五个桶各 20%（Small Caps 也拿 20%）——"默认平均分布"的字面实现；
2. 只写四个指数权重 → `Small Caps = 100% - 四者之和`；
3. 五个都写 → 必须合计 1.0，否则报错。

四者之和 > 100% 或任一权重为负都会抛出 `StressInputError`，不会静默修正。

## 公式与口径（重要）

```
stock_b      = stock_inventory × allocation_b
delta_b      = stock_b + futures_notional_b          # 空头期货为负 delta
net_delta    = Σ delta_b                             # = target net delta bias

dte_t        = expiry_t - valuation_date             # 自然日
borrow_i     = -notional_i / 10,000 × dte_i / 365
borrow_move_i = parallel × term_multiplier(tenor_i) × index_multiplier(contract_i)

delta_pnl    = Σ delta_b × spot_move_b
borrow_pnl   = Σ borrow_i × borrow_move_i × 10,000
total_pnl    = delta_pnl + borrow_pnl
```

**`borrow` 的口径**：按你给的公式，`borrow = -notional/10,000 × dte/365` 在数值上等于
**1bp 利率变动对应的 P&L**（DV01），因为 `notional × 1bp × dte/365 = notional/10,000 × dte/365`。
所以 `borrow move` 是**年化借券费率的绝对变化**（小数），`×10,000` 把它换算成 bp：

```
borrow_pnl = DV01 × (move × 10,000 bp) = notional × dte/365 × move
```

举例：`notional = -20,000,000`（空头）、`dte = 9`、`borrow move = +5%`：

```
borrow      = 20,000,000/10,000 × 9/365 = 49.3151
borrow_pnl  = 49.3151 × 0.05 × 10,000 = +24,658 USD
等价手算     = 20,000,000 × 5% × 9/365 = +24,658 USD
```

即 `+5%` 读作 **+500bp 的费率跳升**。这是很重的冲击，但和 A 股借券费率的量级（年化 1%~10%）配合起来仍可用；如果要改成"相对基础费率的百分比变动"，见文末"扩展"。

符号约定：

- 期货名义为负 = 空头；空头 `borrow > 0`，**费率上升赚钱**；
- `delta` 保留头寸符号，空头期货 delta 为负，**上涨亏钱**；
- 组合净 delta = 0 时，平行 `Rally` / `Selloff` 的 delta P&L 恰为 0（demo 即如此），
  但结构性情景（小盘杀跌、刺激上涨、股灾）仍会亏钱——这正是该项压力测试要看的东西。

## 情景库

**Spot（9 个，`build_spot_scenarios`）**

| ID | 冲击 |
|---|---|
| `SPOT-RALLY-SMALL/LARGE/SEVERE` | 全部桶 +5% / +10% / +30% |
| `SPOT-SELLOFF-SMALL/LARGE/SEVERE` | 全部桶 -5% / -10% / -30% |
| `SPOT-SMALL-CAP-DISLOCATION` | -2% / -5% / -10% / -15% / -25% |
| `SPOT-STIMULUS-RALLY` | +5% / +10% / +10% / +15% / +20% |
| `SPOT-STOCK-CRISIS` | -20% / -25% / -30% / -35% / -40% |

**Borrow（168 个 = A × B × C）**

- **A 平行**（6）：`UP/DOWN × small/large/severe` = ±5% / ±10% / ±15%
- **B 期限结构**（6，乘在平行冲击上）：

  | 形状 | M1 | M2 | Q1 | Q2 |
  |---|---:|---:|---:|---:|
  | Flattener | 1.5× | 1.3× | 1.2× | 1.0× |
  | Steepener | 1.0× | 1.2× | 1.3× | 1.5× |
  | Butterfly | 1.0× | 1.5× | 1.5× | 1.0× |
  | Concave butterfly | 1.5× | 1.0× | 1.0× | 1.5× |
  | Front-end shock | 2.0× | 1.5× | 1.0× | 1.0× |
  | Back-end shock | 1.0× | 1.0× | 1.5× | 2.0× |

- **C 指数偏置**（3，乘在平行冲击上）：

  | 偏置 | IH | IF | IC | IM |
  |---|---:|---:|---:|---:|
  | Large-cap amplification | 1.5× | 1.3× | 1.0× | 1.0× |
  | Small-cap amplification | 1.0× | 1.0× | 1.3× | 1.5× |
  | Large-small divergence | 1.0× | 1.0× | -1.0× | -1.0× |

  三类可任意组合：`A + B`、`A + C`、`A + B + C`。

**Combined**：9 个 spot × 168 个 borrow = 1,512 个 spot+borrow 情景。

总数：9 + 168 + 1,512 = **1,689**。`--borrow-set core` 只跑 6 个平行冲击（总数 69），
`--combined core` 让组合情景只用 6 个平行冲击，`--combined none` 关闭组合情景。

## 输出

- 控制台：组合与 delta 表、到期曲线、borrow leg 表、9 个 spot 情景全表、borrow/combined 最差 12 个、突破阈值的汇总
- `scenario_results.csv`：全部情景 × 全部字段（每个桶的 spot、每个品种的 borrow move、delta/borrow/total P&L、loss、是否突破）
- `summary.json`：组合快照、各 family 最差情景、阈值设置、突破前 20 名
- `report.md`：便于贴进日报的 Markdown 表格版

`samples/stress_report_20261209_105910.md` 是内置 CONFIG 跑出来的样例 `report.md`（8 KB / 105 行），
不需要装 Python 就能看到报告长什么样；`scenario_results.csv` 有 500 KB，没有进库。

## 内置 CONFIG 的结果（stock 100m / futures -100m / 阈值 5m）

净 delta 恰为 0，所以平行涨跌不产生 P&L：

| 情景 | delta P&L | 说明 |
|---|---:|---|
| Small-cap dislocation | -1,700,000 | SSE50 +10m×-2%、CSI300 -20m×-5%、SMALL +10m×-25% |
| Stock crisis | -1,000,000 | 小盘 -40% 的亏损被 CSI300 空头的 -25% 抵消大半 |
| Stimulus rally | +500,000 | 小盘 +20% 跑赢被低配的指数空头 |
| Rally/Selloff ×6 | 0 | 净 delta = 0 |

Borrow 最差为 `BOR-A-DOWN-SEVERE-BACK-SMALL`：-4,791,781 USD（费率 -15%，后端 1.5×/2×、IC/IM 再 1.3×/1.5×）。

1,689 个情景中 13 个突破 5m 阈值，最差为
`SPOT-SMALL-CAP-DISLOCATION__BOR-A-DOWN-SEVERE-BACK-SMALL`：-6,491,781（-6.5% of stock）。

## 扩展

1. **加借券费率水平**：现在模型只含 DV01，不含"当前费率"。若要 `borrow_pnl = notional × level × dte/365 × move`
   （move 变成相对费率的百分比），只需在 `build_portfolio` 里加一个 `borrow_level` 字段，并在
   `evaluate` 中把 `leg.borrow * move * 10,000` 换成 `leg.notional * level[leg.contract] * leg.dte_days/365 * move`，
   同时把 `BORROW_PARALLEL` 里的绝对冲击改成相对倍数。改动不超过 20 行，接口不用动。
2. **Historical replay**：`run_history_replay()` 是唯一的占位函数（`NotImplementedError`），因为窗口、现货序列、
   借券曲线到四个合约的映射都还没定。补上后走同一个 `Scenario` / `ScenarioResult` 管线即可，报告代码不用改。
3. **加新情景**：往 `SPOT_SHAPES` 或 `build_borrow_scenarios` 里加一条，计数与报告会自动跟上。

## 测试覆盖

`python -m unittest discover -s tests -v` —— 28 项全绿，覆盖：

- tenor bucket 六个半开区间边界（14/15、44/45、74/75、104/105、194/195）
- 分配比例三种规则 + 超配/负值报错
- `borrow` 公式、`dte`、默认 tenor 映射（IH→M1…IM→Q2）
- 到期日必须递增且晚于测算日、未知品种报错
- 情景计数（9 / 6 / 168 / 69 / 1,689）与 scenario_id 唯一性
- delta P&L、borrow P&L、B/C 乘数、分解恒等式（分桶之和 = 合计）、阈值突破标记
- 三份报告能落盘且 JSON 内容自洽
- 文件顶部 `CONFIG` 可直接构建组合、`main(["--no-files"])` 返回 0（内嵌配置跑得通）
