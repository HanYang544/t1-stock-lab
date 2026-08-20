"""Dependency-free visual reports for backtest artifacts."""

from decimal import Decimal
from html import escape
import math
from pathlib import Path
from typing import Any, List, Mapping, Sequence, Tuple


def _percent(value: float) -> str:
    return "{:+.1f}%".format(value * 100.0)


def _series(
    daily_nav: Sequence[Mapping[str, Any]],
    benchmark_nav: Sequence[Mapping[str, Any]],
    initial_asset: Decimal,
) -> Tuple[List[str], List[float], List[float]]:
    if not daily_nav or len(daily_nav) != len(benchmark_nav):
        raise ValueError("daily_nav and benchmark_nav must be non-empty and aligned")
    dates: List[str] = []
    strategy: List[float] = []
    benchmark: List[float] = []
    for nav_row, benchmark_row in zip(daily_nav, benchmark_nav):
        nav_date = str(nav_row["position_date"])
        benchmark_date = str(benchmark_row["position_date"])
        if nav_date != benchmark_date:
            raise ValueError(
                "strategy and benchmark dates differ: {} != {}".format(
                    nav_date, benchmark_date
                )
            )
        dates.append(nav_date)
        strategy.append(float(Decimal(str(nav_row["total_asset"])) / initial_asset - 1))
        benchmark.append(
            float(Decimal(str(benchmark_row["benchmark_nav"])) / initial_asset - 1)
        )
    return dates, strategy, benchmark


def cumulative_returns_svg(
    daily_nav: Sequence[Mapping[str, Any]],
    benchmark_nav: Sequence[Mapping[str, Any]],
    initial_asset: Decimal,
    strategy_label: str = "策略",
    benchmark_label: str = "中证500",
) -> str:
    """Render a clear, standalone SVG cumulative-return comparison."""
    dates, strategy, benchmark = _series(daily_nav, benchmark_nav, initial_asset)
    width, height = 1200, 660
    left, right, top, bottom = 96, 168, 88, 78
    plot_width = width - left - right
    plot_height = height - top - bottom
    all_values = strategy + benchmark + [0.0]
    minimum, maximum = min(all_values), max(all_values)
    padding = max(0.02, (maximum - minimum) * 0.10)
    raw_step = (maximum - minimum + padding * 2) / 6
    tick_step = next(
        (candidate for candidate in (0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1.0)
         if candidate >= raw_step),
        2.0,
    )
    y_min = math.floor((minimum - padding) / tick_step) * tick_step
    y_max = math.ceil((maximum + padding) / tick_step) * tick_step

    def x(index: int) -> float:
        if len(dates) == 1:
            return float(left)
        return left + plot_width * index / (len(dates) - 1)

    def y(value: float) -> float:
        return top + plot_height * (y_max - value) / (y_max - y_min)

    def points(values: Sequence[float]) -> str:
        return " ".join(
            "{:.2f},{:.2f}".format(x(index), y(value))
            for index, value in enumerate(values)
        )

    y_ticks = [
        y_min + tick_step * index
        for index in range(round((y_max - y_min) / tick_step) + 1)
    ]
    x_indices = sorted(
        {round((len(dates) - 1) * index / 5) for index in range(6)}
    )
    strategy_name = escape(strategy_label)
    benchmark_name = escape(benchmark_label)
    start_date, end_date = escape(dates[0]), escape(dates[-1])
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="660" '
        'viewBox="0 0 1200 660" role="img" aria-labelledby="title description">',
        '<title id="title">累计收益曲线</title>',
        '<desc id="description">{} 与 {} 从 {} 至 {} 的累计收益对比。</desc>'.format(
            strategy_name, benchmark_name, start_date, end_date
        ),
        '<rect width="1200" height="660" fill="#ffffff"/>',
        '<style>'
        'text{font-family:system-ui,-apple-system,"Segoe UI","Noto Sans CJK SC",sans-serif;'
        'fill:#111827}.title{font-size:28px;font-weight:600}.subtitle{font-size:15px;'
        'fill:#4b5563}.axis{font-size:13px;fill:#4b5563}.grid{stroke:#e5e7eb;stroke-width:1}'
        '.frame{fill:none;stroke:#9ca3af;stroke-width:1}.zero{stroke:#6b7280;stroke-width:1.5;'
        'stroke-dasharray:7 6}.strategy{fill:none;stroke:#2563eb;stroke-width:3;'
        'stroke-linejoin:round;stroke-linecap:round}.benchmark{fill:none;stroke:#f97316;'
        'stroke-width:3;stroke-linejoin:round;stroke-linecap:round}.label{font-size:14px;'
        'font-weight:600}.strategy-label{fill:#2563eb}.benchmark-label{fill:#f97316}'
        '.legend{font-size:14px}</style>',
        '<text class="title" x="96" y="42">累计收益曲线</text>',
        '<text class="subtitle" x="96" y="68">{} 至 {} · 初始资产归一为 0%</text>'.format(
            start_date, end_date
        ),
    ]
    for tick in y_ticks:
        tick_y = y(tick)
        parts.append(
            '<line class="grid" x1="{}" x2="{}" y1="{:.2f}" y2="{:.2f}"/>'.format(
                left, left + plot_width, tick_y, tick_y
            )
        )
        parts.append(
            '<text class="axis" x="{}" y="{:.2f}" text-anchor="end" '
            'dominant-baseline="middle">{}</text>'.format(
                left - 12, tick_y, _percent(tick)
            )
        )
    for index in x_indices:
        tick_x = x(index)
        parts.append(
            '<line class="grid" x1="{:.2f}" x2="{:.2f}" y1="{}" y2="{}"/>'.format(
                tick_x, tick_x, top, top + plot_height
            )
        )
        parts.append(
            '<text class="axis" x="{:.2f}" y="{}" text-anchor="middle">{}</text>'.format(
                tick_x, top + plot_height + 30, escape(dates[index][:7])
            )
        )
    parts.extend(
        [
            '<rect class="frame" x="{}" y="{}" width="{}" height="{}"/>'.format(
                left, top, plot_width, plot_height
            ),
            '<line class="zero" x1="{}" x2="{}" y1="{:.2f}" y2="{:.2f}"/>'.format(
                left, left + plot_width, y(0.0), y(0.0)
            ),
            '<polyline class="strategy" points="{}"/>'.format(points(strategy)),
            '<polyline class="benchmark" points="{}"/>'.format(points(benchmark)),
            '<circle cx="{:.2f}" cy="{:.2f}" r="5" fill="#2563eb"/>'.format(
                x(len(dates) - 1), y(strategy[-1])
            ),
            '<circle cx="{:.2f}" cy="{:.2f}" r="5" fill="#f97316"/>'.format(
                x(len(dates) - 1), y(benchmark[-1])
            ),
            '<text class="label strategy-label" x="{}" y="{:.2f}" '
            'dominant-baseline="middle">{} {}</text>'.format(
                left + plot_width + 14,
                y(strategy[-1]),
                strategy_name,
                _percent(strategy[-1]),
            ),
            '<text class="label benchmark-label" x="{}" y="{:.2f}" '
            'dominant-baseline="middle">{} {}</text>'.format(
                left + plot_width + 14,
                y(benchmark[-1]),
                benchmark_name,
                _percent(benchmark[-1]),
            ),
            '<line x1="96" x2="126" y1="626" y2="626" stroke="#2563eb" '
            'stroke-width="3"/><text class="legend" x="136" y="631">{}</text>'.format(
                strategy_name
            ),
            '<line x1="226" x2="256" y1="626" y2="626" stroke="#f97316" '
            'stroke-width="3"/><text class="legend" x="266" y="631">{}</text>'.format(
                benchmark_name
            ),
            '</svg>',
        ]
    )
    return "\n".join(parts) + "\n"


def write_cumulative_returns_svg(
    path: Path,
    daily_nav: Sequence[Mapping[str, Any]],
    benchmark_nav: Sequence[Mapping[str, Any]],
    initial_asset: Decimal,
    strategy_label: str = "策略",
    benchmark_label: str = "中证500",
) -> None:
    path.write_text(
        cumulative_returns_svg(
            daily_nav,
            benchmark_nav,
            initial_asset,
            strategy_label,
            benchmark_label,
        ),
        encoding="utf-8",
    )
