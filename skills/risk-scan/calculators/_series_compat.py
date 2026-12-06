"""Pure-stdlib pd.Series fallback so risk-scan calculators run with or without pandas."""

from __future__ import annotations

from collections import OrderedDict
import math
from typing import Any, Iterable

try:
    import pandas as _pd
except ImportError:  # pragma: no cover - tested in sandbox/blocked-pandas subprocess
    _pd = None

HAS_PANDAS = _pd is not None
_NAN = float("nan")


def isna(val: Any) -> bool:
    """Scalar/NA check compatible with both pandas and pure-stdlib StdSeries."""
    if _pd is not None and not isinstance(val, (StdSeries, StdIndex)):
        return _pd.isna(val)
    if val is None:
        return True
    if isinstance(val, float):
        return math.isnan(val)
    return False


def _to_float(val: Any) -> float:
    if val is None:
        return _NAN
    try:
        return float(val)
    except (TypeError, ValueError):
        return _NAN


class StdIndex(tuple):
    """Lightweight index tuple supporting `.union()` and `.sort_values()`."""

    def union(self, other: Iterable[Any]) -> "StdIndex":
        seen: list[Any] = list(dict.fromkeys(self))
        known = set(seen)
        for item in other:
            if item not in known:
                known.add(item)
                seen.append(item)
        return StdIndex(seen)

    def sort_values(self) -> "StdIndex":
        try:
            return StdIndex(sorted(self))
        except TypeError:
            return StdIndex(sorted(self, key=lambda x: str(x)))


class _BoolMask(list):
    def all(self) -> bool:
        return all(self)

    def any(self) -> bool:
        return any(self)


class _LocIndexer:
    def __init__(self, series: "StdSeries") -> None:
        self._s = series

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (list, tuple, StdIndex)):
            return StdSeries(
                OrderedDict((k, self._s._data.get(k, _NAN)) for k in key),
                dtype=float,
            )
        return self._s._data[key]


class _IlocIndexer:
    def __init__(self, series: "StdSeries") -> None:
        self._vals = list(series._data.values())

    def __getitem__(self, idx: int) -> float:
        return self._vals[idx]


class StdSeries:
    """Minimal pandas.Series work-alike over OrderedDict for pure-stdlib execution."""

    def __init__(self, data: Any = None, index: Any = None, dtype: Any = float) -> None:
        self._data: OrderedDict[Any, float] = OrderedDict()
        if isinstance(data, StdSeries):
            for k, v in data._data.items():
                self._data[k] = _to_float(v)
        elif isinstance(data, dict):
            for k, v in data.items():
                self._data[k] = _to_float(v)
        elif data is not None:
            vals = list(data)
            keys = list(index) if index is not None else list(range(len(vals)))
            for k, v in zip(keys, vals):
                self._data[k] = _to_float(v)
        elif index is not None:
            for k in index:
                self._data[k] = _NAN

    @property
    def index(self) -> StdIndex:
        return StdIndex(self._data.keys())

    @property
    def empty(self) -> bool:
        return len(self._data) == 0

    @property
    def loc(self) -> _LocIndexer:
        return _LocIndexer(self)

    @property
    def iloc(self) -> _IlocIndexer:
        return _IlocIndexer(self)

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self):
        return iter(self._data.values())

    def items(self):
        return self._data.items()

    def get(self, key: Any, default: Any = None) -> Any:
        return self._data.get(key, default)

    def __getitem__(self, key: Any) -> float:
        return self._data[key]

    def __setitem__(self, key: Any, value: Any) -> None:
        self._data[key] = _to_float(value)

    def astype(self, _dtype: Any) -> "StdSeries":
        return StdSeries(OrderedDict((k, _to_float(v)) for k, v in self._data.items()))

    def dropna(self) -> "StdSeries":
        return StdSeries(
            OrderedDict((k, v) for k, v in self._data.items() if not isna(v))
        )

    def isna(self) -> _BoolMask:
        return _BoolMask(isna(v) for v in self._data.values())

    def replace(self, to_replace: Any, value: Any) -> "StdSeries":
        rep = _to_float(value)
        out: OrderedDict[Any, float] = OrderedDict()
        for k, v in self._data.items():
            if not isna(v) and v == to_replace:
                out[k] = rep
            else:
                out[k] = v
        return StdSeries(out)

    def reindex(self, new_index: Iterable[Any]) -> "StdSeries":
        return StdSeries(OrderedDict((k, self._data.get(k, _NAN)) for k in new_index))

    def diff(self) -> "StdSeries":
        out: OrderedDict[Any, float] = OrderedDict()
        prev: Any = None
        first = True
        for k, v in self._data.items():
            if first or isna(v) or isna(prev):
                out[k] = _NAN
            else:
                out[k] = float(v) - float(prev)
            prev = v
            first = False
        return StdSeries(out)

    def mean(self) -> float:
        vals = [float(v) for v in self._data.values() if not isna(v)]
        if not vals:
            return _NAN
        return sum(vals) / len(vals)

    def std(self) -> float:
        vals = [float(v) for v in self._data.values() if not isna(v)]
        if len(vals) < 2:
            return _NAN
        m = sum(vals) / len(vals)
        var = sum((x - m) ** 2 for x in vals) / (len(vals) - 1)
        return math.sqrt(var)

    def _aligned_keys(self, other: "StdSeries") -> list[Any]:
        seen = list(self._data.keys())
        known = set(seen)
        for k in other._data.keys():
            if k not in known:
                known.add(k)
                seen.append(k)
        return seen

    def add(self, other: Any, fill_value: float | None = None) -> "StdSeries":
        if not isinstance(other, StdSeries):
            val = _to_float(other)
            return StdSeries(
                OrderedDict(
                    (k, (_NAN if isna(v) or isna(val) else v + val))
                    for k, v in self._data.items()
                )
            )
        out: OrderedDict[Any, float] = OrderedDict()
        for k in self._aligned_keys(other):
            lv = self._data.get(k, _NAN)
            rv = other._data.get(k, _NAN)
            l_na, r_na = isna(lv), isna(rv)
            if not l_na and not r_na:
                out[k] = lv + rv
            elif fill_value is not None and not (l_na and r_na):
                out[k] = (fill_value if l_na else lv) + (fill_value if r_na else rv)
            else:
                out[k] = _NAN
        return StdSeries(out)

    def __add__(self, other: Any) -> "StdSeries":
        return self.add(other)

    def __sub__(self, other: Any) -> "StdSeries":
        if not isinstance(other, StdSeries):
            val = _to_float(other)
            return StdSeries(
                OrderedDict(
                    (k, (_NAN if isna(v) or isna(val) else v - val))
                    for k, v in self._data.items()
                )
            )
        out: OrderedDict[Any, float] = OrderedDict()
        for k in self._aligned_keys(other):
            lv = self._data.get(k, _NAN)
            rv = other._data.get(k, _NAN)
            out[k] = _NAN if (isna(lv) or isna(rv)) else lv - rv
        return StdSeries(out)

    def __truediv__(self, other: Any) -> "StdSeries":
        if not isinstance(other, StdSeries):
            val = _to_float(other)
            return StdSeries(
                OrderedDict(
                    (k, (_NAN if isna(v) or isna(val) or val == 0.0 else v / val))
                    for k, v in self._data.items()
                )
            )
        out: OrderedDict[Any, float] = OrderedDict()
        for k in self._aligned_keys(other):
            lv = self._data.get(k, _NAN)
            rv = other._data.get(k, _NAN)
            if isna(lv) or isna(rv) or rv == 0.0:
                out[k] = _NAN
            else:
                out[k] = lv / rv
        return StdSeries(out)


def make_series(data: Any = None, index: Any = None, dtype: Any = float) -> Any:
    """Return a real `pd.Series` when pandas is installed, else a pure-stdlib `StdSeries`."""
    if _pd is not None:
        return _pd.Series(data, index=index, dtype=dtype)
    return StdSeries(data, index=index, dtype=dtype)
