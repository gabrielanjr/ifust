#!/usr/bin/env python3
"""Multi-factor stress test for a China index-futures hedged equity book.

The model is deliberately linear and transparent.  Every notional is in USD
and every move is a decimal fraction (``0.05`` means 5%).

Factor model
------------
For each index bucket ``b`` in SSE50 / CSI300 / CSI500 / CSI1000 / SMALL::

    stock_b  = stock_inventory * allocation_b
    delta_b  = stock_b + futures_notional_b
    target_net_delta_bias = sum_b delta_b

For each futures leg ``i`` (IH / IF / IC / IM) held at tenor ``t`` in
M1 / M2 / Q1 / Q2::

    dte_i        = expiry_t - valuation_date            # calendar days
    tenor_bucket = 2W / 1M / 2M / 3M / 6M / 9M
    borrow_i     = -notional_i / 10_000 * dte_i / 365

P&L of one scenario::

    delta_pnl  = sum_b delta_b * spot_move_b
    borrow_pnl = sum_i borrow_i * borrow_move_i * 10_000
    total_pnl  = delta_pnl + borrow_pnl

``borrow_move_i`` is an **absolute** change of the annualised borrow rate in
decimal form (``0.05`` = +500 bp), shaped by tenor and index overlays.  With
the formulas above a +5% borrow shock produces
``notional * dte/365 * 5%`` of P&L; see README.md, section "Design decisions".

Sign convention
---------------
* A negative futures notional is a short futures position (the usual hedge).
* A short futures position has positive ``borrow`` and gains when borrow rises.
* ``delta`` keeps the raw sign of the position, so a short future has negative
  delta and loses in a rally.

Command line
------------
Every portfolio input lives in the ``CONFIG`` block at the top of this file
(search for "EDIT HERE").  There is no config file to maintain.

    python portfolio_stress.py                      # run CONFIG, console only
    python portfolio_stress.py --out outputs/run    # also write CSV/JSON/MD
    python portfolio_stress.py --help               # per-field overrides
"""

import argparse
import copy
import csv
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

_MISSING = object()


class Record(object):
    """Immutable value object: the only feature this module needs from ``dataclasses``.

    Subclasses declare ``_fields`` as ``((name, default), ...)``.  A callable
    default is used as a factory, so ``dict`` gives a fresh ``{}`` per instance.
    Instances take positional or keyword arguments, reject unknown and duplicate
    ones, are comparable, printable and hashable exactly like
    ``@dataclass(frozen=True)`` -- with no import of the ``dataclasses``
    package, which Python 3.6 does not ship.
    """

    _fields: Tuple[Tuple[str, Any], ...] = ()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        names = [name for name, _default in self._fields]
        if len(args) > len(names):
            raise TypeError(
                "%s() takes at most %d positional argument(s), %d given"
                % (type(self).__name__, len(names), len(args))
            )
        values = dict(zip(names, args))
        for name in names:
            if name in kwargs:
                if name in values:
                    raise TypeError(
                        "%s() got multiple values for argument %r"
                        % (type(self).__name__, name)
                    )
                values[name] = kwargs.pop(name)
        if kwargs:
            raise TypeError(
                "%s() got unexpected keyword argument(s): %s"
                % (type(self).__name__, ", ".join(sorted(kwargs)))
            )
        for name, default in self._fields:
            if name not in values:
                if default is _MISSING:
                    raise TypeError(
                        "%s() missing required argument: %r"
                        % (type(self).__name__, name)
                    )
                values[name] = default() if callable(default) else default
        for name in names:
            object.__setattr__(self, name, values[name])

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("%r object is immutable" % type(self).__name__)

    def __delattr__(self, name: str) -> None:
        raise AttributeError("%r object is immutable" % type(self).__name__)

    def _record_values(self) -> Tuple[Any, ...]:
        return tuple(getattr(self, name) for name, _default in self._fields)

    def __repr__(self) -> str:
        body = ", ".join(
            "%s=%r" % (name, getattr(self, name)) for name, _default in self._fields
        )
        return "%s(%s)" % (type(self).__name__, body)

    def __eq__(self, other: Any) -> Any:
        if other.__class__ is not self.__class__:
            return NotImplemented
        return self._record_values() == other._record_values()

    def __ne__(self, other: Any) -> Any:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        return hash((type(self).__name__,) + self._record_values())

# ===========================================================================
#  EDIT HERE  /  all inputs live here, no external json needed
# ===========================================================================
#  Only ``CONFIG`` has to be edited for a normal run.  Values accept a
#  "YYYY-MM-DD" string or a ``date(...)`` object.
CONFIG: Dict[str, Any] = {
#  valuation date
    "valuation_date": "2026-12-09",
#  four expiries, must satisfy M1 <= M2 <= Q1 <= Q2
    "expiries": {
        "M1": "2026-12-18",  # 9 days  -> 2W bucket
        "M2": "2027-01-15",  # 37 days -> 1M bucket
        "Q1": "2027-03-19",  # 100 days -> 3M bucket
        "Q2": "2027-06-18",  # 191 days -> 6M bucket
    },
#  target stock inventory, USD
    "stock_inventory": 100_000_000,
#  futures notional, USD; negative = short
    "futures_notional": {
        "IH": -20_000_000,
        "IF": -50_000_000,
        "IC": -20_000_000,
        "IM": -10_000_000,
    },
#  Optional, precise form: notional per contract AND tenor (USD, negative =
#  short).  Use this INSTEAD of "futures_notional" when one contract sits on
#  several expiries: borrow is then computed per leg and the delta of that
#  bucket is the sum of its legs.  A JSON parameter file (--config) is the
#  easiest way to supply it, see params.json.
    # "futures_notional_by_tenor": {
    #     "IF": {"M1": -5_000_000, "M2": -15_000_000,
    #            "Q1": -15_000_000, "Q2": -15_000_000},
    #     "IH": {"M1": -20_000_000},
    # },
#  stock allocation.  Small Caps may be omitted and then
    # takes 1 - sum(four weights).  Omit "allocation" entirely for equal 20%
    # weights across all five buckets.
    "allocation": {
        "SSE50": 0.30,
        "CSI300": 0.30,
        "CSI500": 0.20,
        "CSI1000": 0.10,
    },
#  which curve each contract sits on / optional, default IH->M1, IF->M2, IC->Q1, IM->Q2
    # "tenor_by_index": {"IH": "M1", "IF": "M2", "IC": "Q1", "IM": "Q2"},
#  stress threshold in USD; defaults to 5% of stock inventory.
    # Use "stress_threshold_pct": 5 instead if you prefer a percentage.
    "stress_threshold_usd": 5_000_000,
}

# Scenario scope (command-line flags override these):
#   BORROW_SET: "full" = A x B x C = 168 borrow scenarios, "core" = 6 parallel
#   COMBINED:   "grid" = 9 spot x all borrow, "core" = 9 x 6, "none" = off
BORROW_SET = "full"
COMBINED = "grid"
# ===========================================================================

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

INDEX_BUCKETS: Tuple[str, ...] = ("SSE50", "CSI300", "CSI500", "CSI1000", "SMALL")
STOCK_BUCKETS: Tuple[str, ...] = INDEX_BUCKETS[:4]
SMALL_CAP = "SMALL"

FUTURES_CONTRACTS: Tuple[str, ...] = ("IH", "IF", "IC", "IM")
CONTRACT_TO_BUCKET: Dict[str, str] = {
    "IH": "SSE50",
    "IF": "CSI300",
    "IC": "CSI500",
    "IM": "CSI1000",
}

TENORS: Tuple[str, ...] = ("M1", "M2", "Q1", "Q2")
TENOR_BUCKETS: Tuple[str, ...] = ("2W", "1M", "2M", "3M", "6M", "9M")

BORROW_PNL_SCALE = 10_000.0
DEFAULT_THRESHOLD_PCT = 0.05  # 5% of stock inventory when no threshold is given

# Parallel borrow shocks: (direction, size label, absolute rate move).
BORROW_PARALLEL: Tuple[Tuple[str, str, float], ...] = (
    ("UP", "small", 0.05),
    ("UP", "large", 0.10),
    ("UP", "severe", 0.15),
    ("DOWN", "small", -0.05),
    ("DOWN", "large", -0.10),
    ("DOWN", "severe", -0.15),
)

# Term-structure multipliers by tenor: code -> (label, {tenor: multiplier}).
TERM_SHAPES: Dict[str, Tuple[str, Dict[str, float]]] = {
    "FLAT": ("Flattener", {"M1": 1.5, "M2": 1.3, "Q1": 1.2, "Q2": 1.0}),
    "STEEP": ("Steepener", {"M1": 1.0, "M2": 1.2, "Q1": 1.3, "Q2": 1.5}),
    "BFLY": ("Butterfly", {"M1": 1.0, "M2": 1.5, "Q1": 1.5, "Q2": 1.0}),
    "CBF": ("Concave butterfly", {"M1": 1.5, "M2": 1.0, "Q1": 1.0, "Q2": 1.5}),
    "FRONT": ("Front-end shock", {"M1": 2.0, "M2": 1.5, "Q1": 1.0, "Q2": 1.0}),
    "BACK": ("Back-end shock", {"M1": 1.0, "M2": 1.0, "Q1": 1.5, "Q2": 2.0}),
}

# Index-bias multipliers by contract: code -> (label, {contract: multiplier}).
INDEX_BIAS: Dict[str, Tuple[str, Dict[str, float]]] = {
    "LARGE": ("Large-cap amplification", {"IH": 1.5, "IF": 1.3, "IC": 1.0, "IM": 1.0}),
    "SMALL": ("Small-cap amplification", {"IH": 1.0, "IF": 1.0, "IC": 1.3, "IM": 1.5}),
    "DIV": ("Large-small divergence", {"IH": 1.0, "IF": 1.0, "IC": -1.0, "IM": -1.0}),
}

# Fixed spot shapes that are not simple parallel moves.
SPOT_SHAPES: Tuple[Tuple[str, str, Dict[str, float]], ...] = (
    (
        "SPOT-SMALL-CAP-DISLOCATION",
        "Small-cap dislocation (SSE50 -2%, CSI300 -5%, CSI500 -10%, "
        "CSI1000 -15%, SMALL -25%)",
        {"SSE50": -0.02, "CSI300": -0.05, "CSI500": -0.10, "CSI1000": -0.15, "SMALL": -0.25},
    ),
    (
        "SPOT-STIMULUS-RALLY",
        "Stimulus rally (SSE50 +5%, CSI300 +10%, CSI500 +10%, "
        "CSI1000 +15%, SMALL +20%)",
        {"SSE50": 0.05, "CSI300": 0.10, "CSI500": 0.10, "CSI1000": 0.15, "SMALL": 0.20},
    ),
    (
        "SPOT-STOCK-CRISIS",
        "Stock crisis (SSE50 -20%, CSI300 -25%, CSI500 -30%, "
        "CSI1000 -35%, SMALL -40%)",
        {"SSE50": -0.20, "CSI300": -0.25, "CSI500": -0.30, "CSI1000": -0.35, "SMALL": -0.40},
    ),
)


class StressInputError(ValueError):
    """Raised when portfolio or scenario inputs are inconsistent."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _parse_iso_date(text: str) -> date:
    """Parse ``YYYY-MM-DD`` (plus two tolerant variants) on Python 3.6."""
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError("not an ISO date: {!r}".format(text))


def as_date(value: Union[date, datetime, str], name: str = "date") -> date:
    """Coerce a date / datetime / ISO string to ``date``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return _parse_iso_date(value.strip())
        except ValueError as exc:
            raise StressInputError(
                f"{name}: expected YYYY-MM-DD, got {value!r}"
            ) from exc
    raise StressInputError(f"{name}: expected a date or YYYY-MM-DD string, got {value!r}")


def tenor_bucket(dte_days: int) -> str:
    """Map calendar days to the tenor bucket used by the desk.

    Half-open intervals keep every day in exactly one bucket::

        <15 -> 2W, [15, 45) -> 1M, [45, 75) -> 2M,
        [75, 105) -> 3M, [105, 195) -> 6M, >=195 -> 9M
    """
    if dte_days < 15:
        return "2W"
    if dte_days < 45:
        return "1M"
    if dte_days < 75:
        return "2M"
    if dte_days < 105:
        return "3M"
    if dte_days < 195:
        return "6M"
    return "9M"


def resolve_allocation(
    allocation: Optional[Mapping[str, float]],
) -> Dict[str, float]:
    """Return a full five-bucket allocation that sums to 1.

    Rules (matching the specification):

    * no allocation at all -> equal 20% weights, including Small Caps;
    * only the four index weights are given -> Small Caps takes the residual
      ``1 - sum(four weights)``;
    * ``SMALL`` may also be given explicitly, but then the five weights must
      already sum to 1.
    """
    if not allocation:
        return {bucket: 1.0 / len(INDEX_BUCKETS) for bucket in INDEX_BUCKETS}

    unknown = {str(key).upper() for key in allocation} - set(INDEX_BUCKETS)
    if unknown:
        raise StressInputError(
            f"unknown allocation bucket(s): {sorted(unknown)}; "
            f"expected {list(INDEX_BUCKETS)}"
        )

    weights = {
        bucket: float(allocation.get(bucket, 0.0))
        for bucket in STOCK_BUCKETS
    }
    for bucket, weight in weights.items():
        if weight < -1e-9 or weight > 1.0 + 1e-9:
            raise StressInputError(
                f"allocation for {bucket} must be between 0 and 1, got {weight}"
            )

    four_sum = sum(weights.values())
    if four_sum > 1.0 + 1e-9:
        raise StressInputError(
            f"SSE50+CSI300+CSI500+CSI1000 weights sum to {four_sum:.6f} > 1.0; "
            "Small Caps would be negative"
        )

    if SMALL_CAP in allocation:
        small = float(allocation[SMALL_CAP])
        if abs(four_sum + small - 1.0) > 1e-6:
            raise StressInputError(
                f"allocation sums to {four_sum + small:.6f}, expected 1.0 "
                "(or omit SMALL and let it take the residual)"
            )
    else:
        small = 1.0 - four_sum

    if small < -1e-9:
        raise StressInputError(f"Small Caps allocation is negative: {small}")

    result = {**weights, SMALL_CAP: max(small, 0.0)}
    total = sum(result.values())
    if abs(total - 1.0) > 1e-6:
        raise StressInputError(f"allocation sums to {total:.6f}, expected 1.0")
    # Re-normalise away floating point dust so the report adds up exactly.
    return {bucket: value / total for bucket, value in result.items()}


# ---------------------------------------------------------------------------
# Parameter file (JSON)
# ---------------------------------------------------------------------------

# Sections merged key by key instead of being replaced wholesale, so a
# parameter file only has to name the entries it changes.
_SECTION_KEYS: Tuple[str, ...] = (
    "expiries",
    "futures_notional",
    "futures_notional_by_tenor",
    "allocation",
    "tenor_by_index",
)


def load_config(path: Union[str, Path]) -> Dict[str, Any]:
    """Read a JSON parameter file, rejecting unknown top-level keys."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except IOError as exc:
        raise StressInputError(f"cannot read parameter file {path}: {exc}")

    try:
        data = json.loads(text)
    except ValueError as exc:
        raise StressInputError(f"{path} is not valid JSON: {exc}")

    if not isinstance(data, dict):
        raise StressInputError(
            f"{path} must hold a JSON object, got {type(data).__name__}"
        )

    known = set(CONFIG) | set(_SECTION_KEYS) | {"stress_threshold_pct"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise StressInputError(
            f"unknown key(s) in {path}: {unknown}; "
            f"expected a subset of {sorted(known)}"
        )
    return data


def _merge_section(base: Any, override: Any) -> Any:
    if isinstance(base, dict) and isinstance(override, dict):
        merged = copy.deepcopy(base)
        merged.update(copy.deepcopy(override))
        return merged
    return copy.deepcopy(override)


def merge_config(
    base: Mapping[str, Any], override: Mapping[str, Any]
) -> Dict[str, Any]:
    """Deep-merge a parameter file over the in-file ``CONFIG`` defaults.

    ``futures_notional`` and ``futures_notional_by_tenor`` are alternatives: a
    file that supplies one drops the default of the other so the two forms
    never collide by accident.  A file that supplies both is cross-checked by
    :func:`build_portfolio`.
    """
    merged = copy.deepcopy(dict(base))
    provided = set(override)

    for key, value in override.items():
        if key == "futures_notional_by_tenor" and "futures_notional" not in provided:
            merged.pop("futures_notional", None)
        elif key == "futures_notional" and "futures_notional_by_tenor" not in provided:
            merged.pop("futures_notional_by_tenor", None)

        if key in _SECTION_KEYS:
            merged[key] = _merge_section(merged.get(key, {}), value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------


class PortfolioInput(Record):
    """Raw user input for one stress run.

    ``valuation_date`` / ``expiries`` accept ``date`` or ``"YYYY-MM-DD"``;
    ``futures_notional`` / ``futures_notional_by_tenor`` default to ``{}``;
    ``stress_threshold_usd`` defaults to 5% of ``stock_inventory`` inside
    :func:`build_portfolio`.

    Use either ``futures_notional`` (one total per contract, placed on the
    tenor from ``tenor_by_index``) or ``futures_notional_by_tenor`` (one
    notional per contract *and* tenor, e.g.
    ``{"IF": {"M1": -5e6, "M2": -15e6, "Q1": -15e6, "Q2": -15e6}}``).  When
    both are given the totals must equal the tenor sums.
    """

    _fields = (
        ("valuation_date", _MISSING),
        ("expiries", _MISSING),
        ("stock_inventory", _MISSING),
        ("futures_notional", dict),
        ("allocation", None),
        ("tenor_by_index", None),
        ("stress_threshold_usd", None),
        ("futures_notional_by_tenor", dict),
    )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PortfolioInput":
        for required in ("valuation_date", "expiries", "stock_inventory"):
            if required not in data:
                raise StressInputError(f"missing required field {required!r}")

        threshold = data.get("stress_threshold_usd")
        if threshold is None and data.get("stress_threshold_pct") is not None:
            pct = float(data["stress_threshold_pct"])
            threshold = pct / 100.0 * float(data["stock_inventory"])

        return cls(
            valuation_date=data["valuation_date"],
            expiries=data["expiries"],
            stock_inventory=data["stock_inventory"],
            futures_notional=data.get("futures_notional") or {},
            allocation=data.get("allocation"),
            tenor_by_index=data.get("tenor_by_index"),
            stress_threshold_usd=threshold,
            futures_notional_by_tenor=data.get("futures_notional_by_tenor") or {},
        )


class BorrowLeg(Record):
    """One futures position plus its scaled borrow exposure."""

    _fields = (
        ("contract", _MISSING),
        ("bucket", _MISSING),
        ("tenor", _MISSING),
        ("expiry", _MISSING),
        ("dte_days", _MISSING),
        ("tenor_bucket", _MISSING),
        ("notional", _MISSING),
        ("borrow", _MISSING),
    )


class Portfolio(Record):
    """Fully derived, validated portfolio."""

    _fields = (
        ("valuation_date", _MISSING),
        ("expiries", _MISSING),
        ("stock_inventory", _MISSING),
        ("stock_by_bucket", _MISSING),
        ("futures_notional", _MISSING),
        ("tenor_by_index", _MISSING),
        ("delta_by_bucket", _MISSING),
        ("legs", _MISSING),
        ("net_delta", _MISSING),
        ("net_delta_pct", _MISSING),
        ("threshold_usd", _MISSING),
        ("futures_by_tenor", dict),
    )

    @property
    def total_borrow(self) -> float:
        return sum(leg.borrow for leg in self.legs)

    @property
    def total_futures_notional(self) -> float:
        return sum(self.futures_notional.values())

    def curve(self) -> List[Dict[str, Any]]:
        """The four expiry nodes, held or not."""
        rows = []
        for tenor in TENORS:
            expiry = self.expiries[tenor]
            dte = (expiry - self.valuation_date).days
            rows.append(
                {
                    "tenor": tenor,
                    "expiry": expiry,
                    "dte_days": dte,
                    "tenor_bucket": tenor_bucket(dte),
                    "held": any(
                        leg.notional for leg in self.legs if leg.tenor == tenor
                    ),
                }
            )
        return rows


def _normalise_notional_matrix(
    raw: Mapping[str, Any], name: str = "futures_notional_by_tenor"
) -> Dict[str, Dict[str, float]]:
    """Validate ``{contract: {tenor: notional}}`` into upper-case keys/floats."""
    if not isinstance(raw, dict):
        raise StressInputError(
            f"{name} must map contract -> {{tenor: notional}}, "
            f"got {type(raw).__name__}"
        )

    matrix: Dict[str, Dict[str, float]] = {}
    for key, row in raw.items():
        contract = str(key).upper()
        if contract not in FUTURES_CONTRACTS:
            raise StressInputError(
                f"unknown futures contract {contract!r} in {name}; "
                f"expected {list(FUTURES_CONTRACTS)}"
            )
        if not isinstance(row, dict):
            raise StressInputError(
                f"{name}[{contract}] must map tenor -> notional, "
                f"got {type(row).__name__}"
            )
        legs: Dict[str, float] = {}
        for tenor_key, value in row.items():
            tenor = str(tenor_key).upper()
            if tenor not in TENORS:
                raise StressInputError(
                    f"{name}[{contract}] has unknown tenor {tenor!r}; "
                    f"expected {list(TENORS)}"
                )
            try:
                legs[tenor] = float(value)
            except (TypeError, ValueError):
                raise StressInputError(
                    f"{name}[{contract}][{tenor}] is not a number: {value!r}"
                )
        matrix[contract] = legs
    return matrix


def _make_leg(
    contract: str,
    tenor: str,
    notional: float,
    expiries: Dict[str, date],
    valuation_date: date,
) -> BorrowLeg:
    expiry = expiries[tenor]
    dte = (expiry - valuation_date).days
    return BorrowLeg(
        contract=contract,
        bucket=CONTRACT_TO_BUCKET[contract],
        tenor=tenor,
        expiry=expiry,
        dte_days=dte,
        tenor_bucket=tenor_bucket(dte),
        notional=notional,
        borrow=-notional / BORROW_PNL_SCALE * dte / 365.0,
    )


def build_portfolio(user: PortfolioInput) -> Portfolio:
    """Validate the input and derive deltas and borrow legs."""
    valuation_date = as_date(user.valuation_date, "valuation_date")
    stock_inventory = float(user.stock_inventory)
    if stock_inventory <= 0:
        raise StressInputError(
            f"stock_inventory must be positive, got {stock_inventory}"
        )

    expiries: Dict[str, date] = {}
    raw_expiries = {str(key).upper(): value for key, value in user.expiries.items()}
    for tenor in TENORS:
        if tenor not in raw_expiries:
            raise StressInputError(
                f"expiries is missing {tenor}; expected all of {list(TENORS)}"
            )
        expiry = as_date(raw_expiries[tenor], f"expiries[{tenor}]")
        if expiry <= valuation_date:
            raise StressInputError(
                f"{tenor} expiry {expiry} is on or before valuation date "
                f"{valuation_date}"
            )
        expiries[tenor] = expiry

    ordered = [expiries[tenor] for tenor in TENORS]
    if any(earlier > later for earlier, later in zip(ordered, ordered[1:])):
        raise StressInputError(
            "expiries must be non-decreasing in the order M1 <= M2 <= Q1 <= Q2, "
            f"got {[str(item) for item in ordered]}"
        )

    raw_notional = {
        str(key).upper(): float(value)
        for key, value in (user.futures_notional or {}).items()
    }
    unknown = set(raw_notional) - set(FUTURES_CONTRACTS)
    if unknown:
        raise StressInputError(
            f"unknown futures contract(s): {sorted(unknown)}; "
            f"expected {list(FUTURES_CONTRACTS)}"
        )

    # Default curve mapping: IH->M1, IF->M2, IC->Q1, IM->Q2, i.e. the four
    # contracts sit on the four supplied expiries in order.  Override with
    # ``tenor_by_index`` when the book rolls contracts at different tenors.
    default_tenor = dict(zip(FUTURES_CONTRACTS, TENORS))

    matrix = _normalise_notional_matrix(user.futures_notional_by_tenor or {})
    if matrix and user.tenor_by_index:
        raise StressInputError(
            "tenor_by_index is only used with futures_notional; with "
            "futures_notional_by_tenor each position carries its own tenor"
        )
    for contract, row in matrix.items():
        total = sum(row.values())
        if contract in raw_notional and abs(raw_notional[contract] - total) > 0.01:
            raise StressInputError(
                f"futures_notional[{contract}] = {raw_notional[contract]:,.2f} but "
                f"its tenors sum to {total:,.2f}; give one form of the book or "
                "make them agree"
            )

    if matrix:
        futures_notional = {
            contract: sum(matrix.get(contract, {}).values())
            for contract in FUTURES_CONTRACTS
        }
        futures_by_tenor = {
            contract: {
                tenor: matrix.get(contract, {}).get(tenor, 0.0) for tenor in TENORS
            }
            for contract in FUTURES_CONTRACTS
        }
        tenor_by_index = {}
        for contract in FUTURES_CONTRACTS:
            live = [tenor for tenor in TENORS if futures_by_tenor[contract][tenor]]
            tenor_by_index[contract] = live[0] if live else default_tenor[contract]

        # One leg per non-flat position: a contract spread over two tenors
        # keeps both legs, so the bucket delta is their sum while each leg
        # carries its own dte and borrow.
        legs = []
        for contract in FUTURES_CONTRACTS:
            for tenor in TENORS:
                notional = futures_by_tenor[contract][tenor]
                if notional:
                    legs.append(
                        _make_leg(contract, tenor, notional, expiries, valuation_date)
                    )
    else:
        futures_by_tenor = {}
        futures_notional = {
            contract: raw_notional.get(contract, 0.0) for contract in FUTURES_CONTRACTS
        }

        raw_tenor = {
            str(key).upper(): str(value).upper()
            for key, value in (user.tenor_by_index or {}).items()
        }
        unknown = set(raw_tenor) - set(FUTURES_CONTRACTS)
        if unknown:
            raise StressInputError(
                f"unknown contract(s) in tenor_by_index: {sorted(unknown)}"
            )
        tenor_by_index = {
            contract: raw_tenor.get(contract, default_tenor[contract])
            for contract in FUTURES_CONTRACTS
        }
        for contract, tenor in tenor_by_index.items():
            if tenor not in TENORS:
                raise StressInputError(
                    f"tenor_by_index[{contract}] must be one of {list(TENORS)}, "
                    f"got {tenor!r}"
                )

        legs = [
            _make_leg(
                contract,
                tenor_by_index[contract],
                futures_notional[contract],
                expiries,
                valuation_date,
            )
            for contract in FUTURES_CONTRACTS
        ]

    weights = resolve_allocation(user.allocation)
    stock_by_bucket = {
        bucket: stock_inventory * weights[bucket] for bucket in INDEX_BUCKETS
    }

    delta_by_bucket = dict(stock_by_bucket)
    for leg in legs:
        delta_by_bucket[leg.bucket] += leg.notional

    if user.stress_threshold_usd is None:
        threshold = DEFAULT_THRESHOLD_PCT * stock_inventory
    else:
        threshold = float(user.stress_threshold_usd)
        if threshold <= 0:
            raise StressInputError(
                f"stress_threshold_usd must be positive, got {threshold}"
            )

    net_delta = sum(delta_by_bucket.values())
    return Portfolio(
        valuation_date=valuation_date,
        expiries=expiries,
        stock_inventory=stock_inventory,
        stock_by_bucket=stock_by_bucket,
        futures_notional=futures_notional,
        tenor_by_index=tenor_by_index,
        delta_by_bucket=delta_by_bucket,
        legs=tuple(legs),
        net_delta=net_delta,
        net_delta_pct=net_delta / stock_inventory,
        threshold_usd=threshold,
        futures_by_tenor=futures_by_tenor,
    )


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


class BorrowShock(Record):
    """A borrow shock defined as parallel move x term shape x index bias."""

    _fields = (
        ("parallel", _MISSING),
        ("term_shape", None),
        ("index_bias", None),
    )

    def move_for(self, contract: str, tenor: str) -> float:
        move = self.parallel
        if self.term_shape is not None:
            move *= TERM_SHAPES[self.term_shape][1][tenor]
        if self.index_bias is not None:
            move *= INDEX_BIAS[self.index_bias][1][contract]
        return move

    def describe(self) -> str:
        parts: List[str] = []
        if self.term_shape is not None:
            parts.append(TERM_SHAPES[self.term_shape][0])
        if self.index_bias is not None:
            parts.append(INDEX_BIAS[self.index_bias][0])
        return " | ".join(parts)


class Scenario(Record):
    """One stress scenario: a spot move vector and/or a borrow shock."""

    _fields = (
        ("scenario_id", _MISSING),
        ("family", _MISSING),
        ("label", _MISSING),
        ("spot_moves", dict),
        ("borrow_shock", None),
        ("tags", ()),
    )


class ScenarioResult(Record):
    """P&L decomposition of one scenario."""

    _fields = (
        ("scenario", _MISSING),
        ("delta_pnl", _MISSING),
        ("borrow_pnl", _MISSING),
        ("total_pnl", _MISSING),
        ("loss", _MISSING),
        ("loss_pct_of_stock", _MISSING),
        ("breach", _MISSING),
        ("delta_pnl_by_bucket", _MISSING),
        ("borrow_pnl_by_contract", _MISSING),
        ("borrow_pnl_by_bucket", _MISSING),
        ("borrow_pnl_by_tenor", _MISSING),
        ("borrow_move_by_contract", _MISSING),
    )


def build_spot_scenarios() -> List[Scenario]:
    """The nine hypothetical spot scenarios from the specification."""
    scenarios: List[Scenario] = []

    for direction, sign in (("Rally", 1.0), ("Selloff", -1.0)):
        for size, pct in (("small", 0.05), ("large", 0.10), ("severe", 0.30)):
            move = sign * pct
            scenarios.append(
                Scenario(
                    scenario_id=f"SPOT-{direction.upper()}-{size.upper()}",
                    family="spot",
                    label=f"{direction} ({size}, {move:+.0%}) applied to all buckets",
                    spot_moves={bucket: move for bucket in INDEX_BUCKETS},
                    tags=("spot", direction.lower(), size),
                )
            )

    for scenario_id, label, moves in SPOT_SHAPES:
        scenarios.append(
            Scenario(
                scenario_id=scenario_id,
                family="spot",
                label=label,
                spot_moves=dict(moves),
                tags=("spot", "shape"),
            )
        )

    return scenarios


def _borrow_scenario(
    direction: str,
    size: str,
    parallel: float,
    term_shape: Optional[str],
    index_bias: Optional[str],
) -> Scenario:
    scenario_id = f"BOR-A-{direction}-{size.upper()}"
    if term_shape is not None:
        scenario_id += f"-{term_shape}"
    if index_bias is not None:
        scenario_id += f"-{index_bias}"

    parts = [f"Parallel {direction.lower()} ({size}, {parallel:+.1%} of rate)"]
    shock = BorrowShock(parallel=parallel, term_shape=term_shape, index_bias=index_bias)
    description = shock.describe()
    if description:
        parts.append(description)
    tags: Tuple[str, ...] = ("A",)
    if term_shape is not None:
        tags += ("B", term_shape.lower())
    if index_bias is not None:
        tags += ("C", index_bias.lower())

    return Scenario(
        scenario_id=scenario_id,
        family="borrow",
        label=" | ".join(parts),
        borrow_shock=shock,
        tags=tags,
    )


def build_borrow_scenarios(mode: str = "full") -> List[Scenario]:
    """Build borrow scenarios.

    ``core`` = six parallel shocks only (A).
    ``full`` = A x (none/B shape) x (none/C bias), 6 * 7 * 4 = 168 scenarios.
    """
    if mode not in {"core", "full"}:
        raise StressInputError(f"borrow_set must be 'core' or 'full', got {mode!r}")

    scenarios: List[Scenario] = []
    for direction, size, parallel in BORROW_PARALLEL:
        scenarios.append(_borrow_scenario(direction, size, parallel, None, None))

    if mode == "core":
        return scenarios

    for direction, size, parallel in BORROW_PARALLEL:
        for term_shape in TERM_SHAPES:
            scenarios.append(
                _borrow_scenario(direction, size, parallel, term_shape, None)
            )
        for index_bias in INDEX_BIAS:
            scenarios.append(
                _borrow_scenario(direction, size, parallel, None, index_bias)
            )

    for direction, size, parallel in BORROW_PARALLEL:
        for term_shape in TERM_SHAPES:
            for index_bias in INDEX_BIAS:
                scenarios.append(
                    _borrow_scenario(
                        direction, size, parallel, term_shape, index_bias
                    )
                )

    return scenarios


def combine_scenarios(spot: Scenario, borrow: Scenario) -> Scenario:
    """Merge a spot scenario and a borrow scenario into one combined scenario."""
    return Scenario(
        scenario_id=f"{spot.scenario_id}__{borrow.scenario_id}",
        family="combined",
        label=f"{spot.label}  +  {borrow.label}",
        spot_moves=dict(spot.spot_moves),
        borrow_shock=borrow.borrow_shock,
        tags=spot.tags + borrow.tags,
    )


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def evaluate(portfolio: Portfolio, scenario: Scenario) -> ScenarioResult:
    """Apply one scenario to the portfolio and decompose the P&L."""
    delta_pnl_by_bucket: Dict[str, float] = {}
    for bucket in INDEX_BUCKETS:
        move = float(scenario.spot_moves.get(bucket, 0.0))
        delta_pnl_by_bucket[bucket] = portfolio.delta_by_bucket[bucket] * move

    borrow_pnl_by_contract: Dict[str, float] = {}
    borrow_pnl_by_bucket: Dict[str, float] = {bucket: 0.0 for bucket in INDEX_BUCKETS}
    borrow_pnl_by_tenor: Dict[str, float] = {tenor: 0.0 for tenor in TENORS}
    borrow_move_by_contract: Dict[str, float] = {}

    for leg in portfolio.legs:
        if scenario.borrow_shock is None:
            move = 0.0
        else:
            move = scenario.borrow_shock.move_for(leg.contract, leg.tenor)
        pnl = leg.borrow * move * BORROW_PNL_SCALE
        borrow_pnl_by_contract[leg.contract] = pnl
        borrow_pnl_by_bucket[leg.bucket] += pnl
        borrow_pnl_by_tenor[leg.tenor] += pnl
        borrow_move_by_contract[leg.contract] = move

    delta_pnl = sum(delta_pnl_by_bucket.values())
    borrow_pnl = sum(borrow_pnl_by_contract.values())
    total_pnl = delta_pnl + borrow_pnl
    loss = max(0.0, -total_pnl)

    return ScenarioResult(
        scenario=scenario,
        delta_pnl=delta_pnl,
        borrow_pnl=borrow_pnl,
        total_pnl=total_pnl,
        loss=loss,
        loss_pct_of_stock=loss / portfolio.stock_inventory,
        breach=loss > portfolio.threshold_usd,
        delta_pnl_by_bucket=delta_pnl_by_bucket,
        borrow_pnl_by_contract=borrow_pnl_by_contract,
        borrow_pnl_by_bucket=borrow_pnl_by_bucket,
        borrow_pnl_by_tenor=borrow_pnl_by_tenor,
        borrow_move_by_contract=borrow_move_by_contract,
    )


class StressRun(Record):
    """A complete stress run: portfolio, scenarios and sorted results."""

    _fields = (
        ("portfolio", _MISSING),
        ("scenarios", _MISSING),
        ("results", _MISSING),
        ("borrow_set", _MISSING),
        ("combined_mode", _MISSING),
    )

    @property
    def worst(self) -> ScenarioResult:
        return self.results[0]

    @property
    def breaches(self) -> Tuple[ScenarioResult, ...]:
        return tuple(result for result in self.results if result.breach)

    def family(self, name: str) -> Tuple[ScenarioResult, ...]:
        return tuple(
            result for result in self.results if result.scenario.family == name
        )


def run_stress(
    user: PortfolioInput,
    *,
    borrow_set: str = "full",
    combined: str = "grid",
) -> StressRun:
    """Build the portfolio, generate scenarios and evaluate all of them.

    ``combined``: ``grid`` pairs every spot scenario with every borrow
    scenario, ``core`` pairs with the six parallel shocks only, ``none``
    disables combined scenarios.
    """
    if combined not in {"grid", "core", "none"}:
        raise StressInputError(
            f"combined must be 'grid', 'core' or 'none', got {combined!r}"
        )

    portfolio = build_portfolio(user)
    spot_scenarios = build_spot_scenarios()
    borrow_scenarios = build_borrow_scenarios(borrow_set)

    scenarios: List[Scenario] = [*spot_scenarios, *borrow_scenarios]
    if combined != "none":
        if combined == "grid":
            borrow_pool = borrow_scenarios
        else:
            borrow_pool = [
                scenario for scenario in borrow_scenarios if scenario.tags == ("A",)
            ]
        for spot in spot_scenarios:
            for borrow in borrow_pool:
                scenarios.append(combine_scenarios(spot, borrow))

    results = tuple(
        sorted(
            (evaluate(portfolio, scenario) for scenario in scenarios),
            key=lambda result: result.total_pnl,
        )
    )
    return StressRun(
        portfolio=portfolio,
        scenarios=tuple(scenarios),
        results=results,
        borrow_set=borrow_set,
        combined_mode=combined,
    )


# ---------------------------------------------------------------------------
# Formatting and reports
# ---------------------------------------------------------------------------


def _snap(value: float, epsilon: float) -> float:
    """Kill -0.0 and floating-point dust so reports never print '-0'."""
    return 0.0 if abs(value) < epsilon else value


def fmt_money(value: float) -> str:
    return f"{_snap(value, 0.5):,.0f}"


def fmt_signed_money(value: float) -> str:
    return f"{_snap(value, 0.5):+,.0f}"


def fmt_pct(value: float, digits: int = 1) -> str:
    # 5% is 0.05 as a fraction, so the dust threshold sits two digits lower.
    return f"{_snap(value, 0.5 * 10 ** -(digits + 2)):+.{digits}%}"


def _table(
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    aligns: Optional[Sequence[str]] = None,
) -> List[str]:
    body = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    aligns = list(aligns) if aligns else ["l"] * len(headers)
    widths: List[int] = []
    for index, header in enumerate(headers):
        width = len(str(header))
        for row in body:
            width = max(width, len(row[index]))
        widths.append(width)

    def cell(text: str, width: int, align: str) -> str:
        return text.rjust(width) if align == "r" else text.ljust(width)

    lines = ["  ".join(cell(str(h), widths[i], "l") for i, h in enumerate(headers))]
    lines.append("  ".join("-" * width for width in widths))
    for row in body:
        lines.append(
            "  ".join(cell(row[i], widths[i], aligns[i]) for i in range(len(headers)))
        )
    return lines


def _result_row(result: ScenarioResult) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "scenario_id": result.scenario.scenario_id,
        "family": result.scenario.family,
        "label": result.scenario.label,
        "tags": "|".join(result.scenario.tags),
    }
    for bucket in INDEX_BUCKETS:
        row[f"spot_{bucket}"] = result.scenario.spot_moves.get(bucket, 0.0)
    for contract in FUTURES_CONTRACTS:
        row[f"borrow_{contract}"] = result.borrow_move_by_contract.get(contract, 0.0)
    row.update(
        {
            "delta_pnl": result.delta_pnl,
            "borrow_pnl": result.borrow_pnl,
            "total_pnl": result.total_pnl,
            "loss": result.loss,
            "loss_pct_of_stock": result.loss_pct_of_stock,
            "breach": int(result.breach),
        }
    )
    return row


def portfolio_rows(portfolio: Portfolio) -> List[List[object]]:
    rows: List[List[object]] = []
    for bucket in INDEX_BUCKETS:
        stock = portfolio.stock_by_bucket[bucket]
        futures = sum(
            portfolio.futures_notional[contract]
            for contract, mapped in CONTRACT_TO_BUCKET.items()
            if mapped == bucket
        )
        delta = portfolio.delta_by_bucket[bucket]
        rows.append(
            [
                bucket,
                fmt_money(stock),
                fmt_signed_money(futures),
                fmt_signed_money(delta),
                fmt_pct(delta / portfolio.stock_inventory),
            ]
        )
    rows.append(
        [
            "TOTAL",
            fmt_money(portfolio.stock_inventory),
            fmt_signed_money(portfolio.total_futures_notional),
            fmt_signed_money(portfolio.net_delta),
            fmt_pct(portfolio.net_delta_pct),
        ]
    )
    return rows


def portfolio_tenor_rows(portfolio: Portfolio) -> List[List[object]]:
    """Futures notional per contract and tenor; empty when the book is given
    as one total per contract."""
    rows: List[List[object]] = []
    for contract in FUTURES_CONTRACTS:
        row = portfolio.futures_by_tenor.get(contract, {})
        cells = [contract]
        cells.extend(fmt_signed_money(row.get(tenor, 0.0)) for tenor in TENORS)
        cells.append(fmt_signed_money(portfolio.futures_notional[contract]))
        rows.append(cells)
    return rows


def print_console(run: StressRun, top: int = 12) -> None:
    portfolio = run.portfolio
    print("\n" + "=" * 100)
    print("MULTI-FACTOR STRESS TEST  |  spot / borrow / spot+borrow")
    print("=" * 100)
    print(
        f"Valuation date {portfolio.valuation_date}   "
        f"Stock inventory USD {fmt_money(portfolio.stock_inventory)}   "
        f"Stress threshold USD {fmt_money(portfolio.threshold_usd)} "
        f"({portfolio.threshold_usd / portfolio.stock_inventory:.1%} of stock)"
    )
    print(
        f"Scenarios: {len(run.results):,}  "
        f"(spot 9, borrow {len(run.family('borrow'))}, "
        f"combined {len(run.family('combined'))})"
    )

    print("\n-- Portfolio and delta -------------------------------------------------------------")
    print(
        "\n".join(
            _table(
                ["bucket", "stock USD", "futures USD", "delta USD", "delta %"],
                portfolio_rows(portfolio),
                ["l", "r", "r", "r", "r"],
            )
        )
    )
    print(
        f"\nTarget net delta bias: USD {fmt_signed_money(portfolio.net_delta)} "
        f"({fmt_pct(portfolio.net_delta_pct)} of stock inventory)"
    )
    print(f"Total scaled borrow: {portfolio.total_borrow:,.2f}")

    if portfolio.futures_by_tenor:
        print("\n-- Futures notional by contract and tenor ------------------------------------------")
        print(
            "\n".join(
                _table(
                    ["contract"] + list(TENORS) + ["total"],
                    portfolio_tenor_rows(portfolio),
                    ["l"] + ["r"] * (len(TENORS) + 1),
                )
            )
        )

    print("\n-- Expiry curve --------------------------------------------------------------------")
    print(
        "\n".join(
            _table(
                ["tenor", "expiry", "dte", "bucket", "held"],
                [
                    [
                        row["tenor"],
                        row["expiry"],
                        row["dte_days"],
                        row["tenor_bucket"],
                        "yes" if row["held"] else "-",
                    ]
                    for row in portfolio.curve()
                ],
                ["l", "l", "r", "l", "l"],
            )
        )
    )

    print("\n-- Borrow legs ---------------------------------------------------------------------")
    print(
        "\n".join(
            _table(
                ["contract", "tenor", "bucket", "notional USD", "dte", "borrow"],
                [
                    [
                        leg.contract,
                        leg.tenor,
                        leg.tenor_bucket,
                        fmt_signed_money(leg.notional),
                        leg.dte_days,
                        f"{leg.borrow:,.2f}",
                    ]
                    for leg in portfolio.legs
                ],
                ["l", "l", "l", "r", "r", "r"],
            )
        )
    )

    print("\n-- Spot scenarios (all 9) ----------------------------------------------------------")
    print(
        "\n".join(
            _table(
                ["id", "spot shock", "delta P&L", "total P&L", "loss", "breach"],
                [
                    [
                        result.scenario.scenario_id,
                        result.scenario.label,
                        fmt_signed_money(result.delta_pnl),
                        fmt_signed_money(result.total_pnl),
                        fmt_money(result.loss),
                        "BREACH" if result.breach else "-",
                    ]
                    for result in run.family("spot")
                ],
                ["l", "l", "r", "r", "r", "l"],
            )
        )
    )

    for family, title in (
        ("borrow", "Borrow scenarios (worst %d)"),
        ("combined", "Combined spot+borrow scenarios (worst %d)"),
    ):
        rows = run.family(family)[:top]
        if not rows:
            continue
        print(f"\n-- {title % top} " + "-" * max(0, 80 - len(title % top)))
        print(
            "\n".join(
                _table(
                    ["id", "delta P&L", "borrow P&L", "total P&L", "loss", "breach"],
                    [
                        [
                            result.scenario.scenario_id,
                            fmt_signed_money(result.delta_pnl),
                            fmt_signed_money(result.borrow_pnl),
                            fmt_signed_money(result.total_pnl),
                            fmt_money(result.loss),
                            "BREACH" if result.breach else "-",
                        ]
                        for result in rows
                    ],
                    ["l", "r", "r", "r", "r", "l"],
                )
            )
        )

    breaches = run.breaches
    print("\n-- Breach summary ------------------------------------------------------------------")
    if breaches:
        print(
            f"{len(breaches):,} of {len(run.results):,} scenarios lose more than "
            f"USD {fmt_money(portfolio.threshold_usd)}."
        )
        worst = breaches[0]
        print(
            f"Worst breach: {worst.scenario.scenario_id} "
            f"loss USD {fmt_money(worst.loss)} "
            f"({worst.loss_pct_of_stock:.1%} of stock)"
        )
    else:
        print(
            f"No scenario loses more than USD {fmt_money(portfolio.threshold_usd)}."
        )
    print()


def write_csv(run: StressRun, path: Path) -> None:
    rows = [_result_row(result) for result in run.results]
    fieldnames = list(rows[0].keys()) if rows else []
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: (f"{value:.10g}" if isinstance(value, float) else value)
                    for key, value in row.items()
                }
            )


def _summary_payload(run: StressRun) -> Dict[str, Any]:
    portfolio = run.portfolio

    def result_payload(result: ScenarioResult) -> Dict[str, Any]:
        return {
            "scenario_id": result.scenario.scenario_id,
            "family": result.scenario.family,
            "label": result.scenario.label,
            "delta_pnl": round(result.delta_pnl, 2),
            "borrow_pnl": round(result.borrow_pnl, 2),
            "total_pnl": round(result.total_pnl, 2),
            "loss": round(result.loss, 2),
            "loss_pct_of_stock": round(result.loss_pct_of_stock, 6),
            "breach": result.breach,
        }

    worst_by_family = {}
    for family in ("spot", "borrow", "combined"):
        rows = run.family(family)
        if rows:
            worst_by_family[family] = result_payload(rows[0])

    portfolio_payload: Dict[str, Any] = {
        "stock_inventory": portfolio.stock_inventory,
        "futures_notional": portfolio.futures_notional,
        "stock_by_bucket": portfolio.stock_by_bucket,
        "delta_by_bucket": portfolio.delta_by_bucket,
        "net_delta": portfolio.net_delta,
        "net_delta_pct": portfolio.net_delta_pct,
        "total_borrow": portfolio.total_borrow,
        "tenor_by_index": portfolio.tenor_by_index,
        "legs": [
            {
                "contract": leg.contract,
                "tenor": leg.tenor,
                "expiry": str(leg.expiry),
                "dte_days": leg.dte_days,
                "tenor_bucket": leg.tenor_bucket,
                "notional": leg.notional,
                "borrow": leg.borrow,
            }
            for leg in portfolio.legs
        ],
    }
    if portfolio.futures_by_tenor:
        portfolio_payload["futures_by_tenor"] = portfolio.futures_by_tenor

    return {
        "valuation_date": str(portfolio.valuation_date),
        "settings": {
            "borrow_set": run.borrow_set,
            "combined": run.combined_mode,
            "stress_threshold_usd": round(portfolio.threshold_usd, 2),
        },
        "portfolio": portfolio_payload,
        "counts": {
            "total": len(run.results),
            "spot": len(run.family("spot")),
            "borrow": len(run.family("borrow")),
            "combined": len(run.family("combined")),
            "breaches": len(run.breaches),
        },
        "worst_by_family": worst_by_family,
        "worst_overall": result_payload(run.worst),
        "breaches": [result_payload(result) for result in run.breaches[:20]],
    }


def write_json(run: StressRun, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_summary_payload(run), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def write_markdown(run: StressRun, path: Path) -> None:
    portfolio = run.portfolio
    lines: List[str] = []
    lines.append("# Multi-factor stress report")
    lines.append("")
    lines.append(
        f"- Valuation date: **{portfolio.valuation_date}**\n"
        f"- Stock inventory: **USD {fmt_money(portfolio.stock_inventory)}**\n"
        f"- Stress threshold: **USD {fmt_money(portfolio.threshold_usd)}** "
        f"({portfolio.threshold_usd / portfolio.stock_inventory:.1%} of stock)\n"
        f"- Scenarios: **{len(run.results):,}** "
        f"(spot {len(run.family('spot'))}, borrow {len(run.family('borrow'))}, "
        f"combined {len(run.family('combined'))})"
    )
    lines.append("")
    lines.append("## Portfolio")
    lines.append("")
    lines.append("| bucket | stock USD | futures USD | delta USD | delta % |")
    lines.append("|---|---:|---:|---:|---:|")
    for row in portfolio_rows(portfolio):
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    lines.append("")
    lines.append(
        f"Target net delta bias: **USD {fmt_signed_money(portfolio.net_delta)}** "
        f"({fmt_pct(portfolio.net_delta_pct)} of stock inventory).  \n"
        f"Total scaled borrow: **{portfolio.total_borrow:,.2f}**."
    )

    if portfolio.futures_by_tenor:
        lines.append("")
        lines.append("## Futures notional by tenor")
        lines.append("")
        lines.append(
            "| contract | " + " | ".join(TENORS) + " | total |"
        )
        lines.append("|---|" + "---:|" * (len(TENORS) + 1))
        for row in portfolio_tenor_rows(portfolio):
            lines.append("| " + " | ".join(str(cell) for cell in row) + " |")

    lines.append("")
    lines.append("## Expiry curve")
    lines.append("")
    lines.append("| tenor | expiry | dte | bucket | held |")
    lines.append("|---|---|---:|---|---|")
    for row in portfolio.curve():
        lines.append(
            f"| {row['tenor']} | {row['expiry']} | {row['dte_days']} | "
            f"{row['tenor_bucket']} | {'yes' if row['held'] else '-'} |"
        )

    lines.append("")
    lines.append("## Borrow legs")
    lines.append("")
    lines.append("| contract | tenor | bucket | notional USD | dte | borrow |")
    lines.append("|---|---|---|---:|---:|---:|")
    for leg in portfolio.legs:
        lines.append(
            f"| {leg.contract} | {leg.tenor} | {leg.tenor_bucket} | "
            f"{fmt_signed_money(leg.notional)} | {leg.dte_days} | "
            f"{leg.borrow:,.2f} |"
        )

    def scenario_table(results: Sequence[ScenarioResult]) -> List[str]:
        table = [
            "| scenario | delta P&L | borrow P&L | total P&L | loss | breach |",
            "|---|---:|---:|---:|---:|---|",
        ]
        for result in results:
            table.append(
                f"| `{result.scenario.scenario_id}` | "
                f"{fmt_signed_money(result.delta_pnl)} | "
                f"{fmt_signed_money(result.borrow_pnl)} | "
                f"{fmt_signed_money(result.total_pnl)} | "
                f"{fmt_money(result.loss)} | "
                f"{'**BREACH**' if result.breach else '-'} |"
            )
        return table

    lines.append("")
    lines.append("## Spot scenarios")
    lines.append("")
    lines.extend(scenario_table(run.family("spot")))

    lines.append("")
    lines.append("## Borrow scenarios (worst 20)")
    lines.append("")
    lines.extend(scenario_table(run.family("borrow")[:20]))

    lines.append("")
    lines.append("## Combined spot + borrow scenarios (worst 20)")
    lines.append("")
    lines.extend(scenario_table(run.family("combined")[:20]))

    lines.append("")
    lines.append("## Breaches")
    lines.append("")
    if run.breaches:
        lines.append(
            f"{len(run.breaches):,} scenario(s) lose more than "
            f"USD {fmt_money(portfolio.threshold_usd)}; the worst 20 are listed."
        )
        lines.append("")
        lines.extend(scenario_table(run.breaches[:20]))
    else:
        lines.append(
            f"No scenario loses more than USD {fmt_money(portfolio.threshold_usd)}."
        )

    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_reports(run: StressRun, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    write_csv(run, directory / "scenario_results.csv")
    write_json(run, directory / "summary.json")
    write_markdown(run, directory / "report.md")


# ---------------------------------------------------------------------------
# History replay placeholder
# ---------------------------------------------------------------------------


class HistoryReplayRequest(Record):
    """Inputs a history replay will need once it is implemented."""

    _fields = (
        ("start_date", _MISSING),
        ("end_date", _MISSING),
        ("spot_returns", _MISSING),
        ("borrow_changes", _MISSING),
        ("note", ""),
    )


def run_history_replay(portfolio: Portfolio, request: HistoryReplayRequest) -> None:
    """Placeholder for historical replay.

    The specification for the historical window (which dates, which spot
    series, how the borrow curve is mapped to today's four contracts) is not
    fixed yet, so this function deliberately refuses to guess.  It is the only
    unimplemented part of the module.
    """
    raise NotImplementedError(
        "History replay is not implemented yet. "
        "Supply start/end dates, per-bucket spot returns and borrow-curve "
        "changes, then map them onto the same Scenario/ScenarioResult pipeline "
        "used by run_stress()."
    )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _parse_pairs(text: str) -> Dict[str, str]:
    pairs: Dict[str, str] = {}
    for chunk in text.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        separator = "=" if "=" in chunk else ":" if ":" in chunk else None
        if separator is None:
            raise StressInputError(
                f"cannot parse {chunk!r}; expected KEY=VALUE pairs separated by commas"
            )
        key, value = chunk.split(separator, 1)
        pairs[key.strip().upper()] = value.strip()
    return pairs


def _parse_notional_matrix(text: str) -> Dict[str, Dict[str, float]]:
    """Parse ``IF.M1=-10000000,IF.M2=-20000000`` into a tenor matrix."""
    matrix: Dict[str, Dict[str, float]] = {}
    for key, value in _parse_pairs(text).items():
        separator = "." if "." in key else "/" if "/" in key else None
        if separator is None:
            raise StressInputError(
                f"cannot parse {key!r}; expected CONTRACT.TENOR=VALUE, "
                "e.g. IF.M1=-10000000"
            )
        contract, tenor = key.split(separator, 1)
        try:
            matrix.setdefault(contract, {})[tenor] = float(value)
        except ValueError:
            raise StressInputError(f"{key}={value} is not a number")
    return matrix


def _build_input(args: argparse.Namespace) -> PortfolioInput:
    """Start from the in-file ``CONFIG`` (or ``--config`` file) and apply
    command-line overrides."""
    params = load_config(args.config) if args.config else {}
    data: Dict[str, Any] = merge_config(CONFIG, params)

    if args.valuation_date:
        data["valuation_date"] = args.valuation_date
    if args.expiries:
        data["expiries"] = {
            key: value for key, value in _parse_pairs(args.expiries).items()
        }
    if args.stock is not None:
        data["stock_inventory"] = args.stock
    if args.futures:
        data["futures_notional"] = {
            key: float(value) for key, value in _parse_pairs(args.futures).items()
        }
        data.pop("futures_notional_by_tenor", None)
    if args.futures_by_tenor:
        data["futures_notional_by_tenor"] = _parse_notional_matrix(
            args.futures_by_tenor
        )
        data.pop("futures_notional", None)
    if args.allocation:
        data["allocation"] = {
            key: float(value) for key, value in _parse_pairs(args.allocation).items()
        }
    if args.tenor_by_index:
        data["tenor_by_index"] = {
            key: value.upper() for key, value in _parse_pairs(args.tenor_by_index).items()
        }
    if args.threshold_usd is not None:
        data["stress_threshold_usd"] = args.threshold_usd
        data.pop("stress_threshold_pct", None)
    if args.threshold_pct is not None:
        data["stress_threshold_pct"] = args.threshold_pct
        data.pop("stress_threshold_usd", None)

    return PortfolioInput.from_dict(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Multi-factor spot/borrow stress test for a China index-futures "
            "book. Runs the in-file CONFIG by default."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--config",
        metavar="FILE",
        help=(
            "JSON parameter file merged over CONFIG, e.g. --config params.json "
            "(entries you omit keep their CONFIG default)"
        ),
    )
    parser.add_argument("--valuation-date", help="YYYY-MM-DD")
    parser.add_argument(
        "--expiries",
        help='e.g. "M1=2026-12-18,M2=2027-01-15,Q1=2027-03-19,Q2=2027-06-18"',
    )
    parser.add_argument("--stock", type=float, help="target stock inventory in USD")
    parser.add_argument(
        "--futures",
        help='e.g. "IH=-20000000,IF=-50000000,IC=-20000000,IM=-10000000"',
    )
    parser.add_argument(
        "--futures-by-tenor",
        metavar="LIST",
        help=(
            "per-tenor notionals instead of --futures, e.g. "
            '"IF.M1=-5000000,IF.M2=-15000000,IF.Q1=-15000000,IF.Q2=-15000000"'
        ),
    )
    parser.add_argument(
        "--allocation",
        help='e.g. "SSE50=0.30,CSI300=0.30,CSI500=0.20,CSI1000=0.10"',
    )
    parser.add_argument(
        "--tenor-by-index",
        help='optional per-index tenor, e.g. "IH=M1,IF=M1,IC=Q1,IM=Q2"',
    )
    parser.add_argument("--threshold-usd", type=float, help="loss threshold in USD")
    parser.add_argument(
        "--threshold-pct", type=float, help="loss threshold as %% of stock inventory"
    )
    parser.add_argument(
        "--borrow-set", choices=("core", "full"), default=BORROW_SET,
        help="core = 6 parallel shocks; full = A x B x C combinations",
    )
    parser.add_argument(
        "--combined", choices=("grid", "core", "none"), default=COMBINED,
        help="spot x borrow combination mode",
    )
    parser.add_argument(
        "--out", help="output directory (default: outputs/stress_<timestamp>)"
    )
    parser.add_argument("--no-files", action="store_true", help="console output only")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        user = _build_input(args)
        run = run_stress(user, borrow_set=args.borrow_set, combined=args.combined)
    except StressInputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print_console(run)
    if not args.no_files:
        directory = (
            Path(args.out)
            if args.out
            else Path("outputs") / f"stress_{datetime.now():%Y%m%d_%H%M%S}"
        )
        write_reports(run, directory)
        print(f"Wrote {directory / 'scenario_results.csv'}")
        print(f"Wrote {directory / 'summary.json'}")
        print(f"Wrote {directory / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
