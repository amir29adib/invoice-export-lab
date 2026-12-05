"""Plot medians of repeated Locust trials and show each individual trial."""
import argparse
import json
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter

MODES = (("direct", 0), ("queued", 1), ("queued", 2))
LABELS = ["Direct", "Queue\n1 worker", "Queue\n2 workers"]
COLORS = ["#3564A8", "#008578", "#7C59AF"]


def group_runs(runs):
    groups = {mode: {} for mode in MODES}
    baseline = None
    for run in runs:
        config = run["config"]
        mode = (config["mode"], config["workers"])
        common = {key: value for key, value in config.items() if key not in {"mode", "workers"}}
        if baseline is None:
            baseline = common
        if mode not in groups or common != baseline or run["trial"] in groups[mode]:
            raise ValueError("Runs must use identical load settings and unique trial IDs per mode")
        groups[mode][run["trial"]] = run
    trials = set(groups[MODES[0]])
    if not trials or any(set(group) != trials for group in groups.values()):
        raise ValueError("Each trial ID must contain all three modes")
    return [[groups[mode][trial] for trial in sorted(trials)] for mode in MODES], baseline


def plot_panel(axis, groups, metric, title, *, scale=1, unit="ms", log_scale=False):
    values = [[metric(run) for run in group] for group in groups]
    converted = [[value / scale for value in group if value is not None] for group in values]
    axis.set_title(title, loc="left", fontweight="bold", color="#142237", pad=13)
    axis.set_xticks(range(len(LABELS)), LABELS, fontsize=9)
    axis.set_xlim(-0.49, len(LABELS) - 0.51)
    axis.set_ylabel(unit, color="#475569")
    axis.set_axisbelow(True)
    axis.grid(axis="y", color="#E1E7EF")
    axis.spines[["top", "right", "left"]].set_visible(False)
    axis.spines["bottom"].set_color("#CED6E2")
    axis.tick_params(length=0, pad=6, colors="#37465A")
    measured = [value for group in converted for value in group]
    upper = max(measured, default=0)
    use_log = log_scale and measured and min(measured) > 0
    if use_log:
        axis.set_yscale("log")
        axis.set_ylim(min(measured) / 2, upper * 4)
    else:
        axis.set_ylim(0, max(1, upper * 1.28))
    axis.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}" if unit == "ms" else "{x:,.1f}"))
    for index, (group, color) in enumerate(zip(converted, COLORS)):
        if not group:
            axis.text(index, upper * 0.06, "N/A", ha="center", color="#64748B")
            continue
        value = median(group)
        if use_log:
            axis.scatter(index, value, marker="D", s=85, color=color, zorder=4)
        else:
            axis.bar(index, value, width=0.56, color=color, alpha=0.76, zorder=2)
        offsets = [0] if len(group) == 1 else [
            -0.15 + 0.30 * point / (len(group) - 1) for point in range(len(group))
        ]
        axis.scatter([index + offset for offset in offsets], group, color="#142237", s=24, zorder=5,
                     edgecolors="white", linewidths=0.6)
        axis.text(index, max(group) * 1.35 if use_log else max(group) + upper * 0.055,
                  f"{value:,.1f}" if unit == "s" else f"{value:,.0f}",
                  ha="center", va="bottom", color="#142237", fontweight="bold", fontsize=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = json.loads(args.measurements.read_text(encoding="utf-8"))
    groups, config = group_runs(data["runs"])

    fig, axes = plt.subplots(1, 3, figsize=(13.2, 4.65), facecolor="#F6F8FC")
    fig.subplots_adjust(left=0.07, right=0.975, top=0.72, bottom=0.19, wspace=0.38)
    fig.text(0.055, 0.925, "Invoice export performance", fontsize=22, fontweight="bold", color="#142237")
    dataset = data["dataset"]
    fig.text(0.055, 0.85,
             f"{dataset['totalInvoices']:,} synthetic invoices  ·  "
             f"{config['listsPerSecond']} list requests/s  ·  {config['exportsPerSecond']} exports/s  ·  "
             f"{config['seconds']} s per run  ·  {len(groups[0])} trials per mode",
             fontsize=10.5, color="#475569")
    plot_panel(axes[0], groups, lambda run: run["timings"]["list"]["p95Ms"],
               "Invoice list p95", log_scale=True)
    plot_panel(axes[1], groups, lambda run: run["timings"]["delivery"]["p95Ms"],
               "XLSX delivery p95", scale=1000, unit="s")
    plot_panel(axes[2], groups,
               lambda run: run["worker"]["drainAfterWaveMs"] if run["worker"] else None,
               "Queue drain after load", scale=1000, unit="s")
    fig.text(0.055, 0.055,
             "Diamonds and bars show trial medians. Dots show individual trials. The list axis is logarithmic. "
             "List and delivery percentiles use successful operations.",
             fontsize=9, color="#475569")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=145, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    main()
