"""Distribution tables, exact matched contrasts, and evaluation plots."""
from collections import defaultdict
from dataclasses import replace
from itertools import combinations
import csv
import gzip
import math

import numpy as np

from .design import INDEX, METRICS

STAT_NAMES = ('n', 'mean', 'sd', 'min', 'p05', 'p25', 'p50', 'p75', 'p95', 'max')
DERIVED = (
    'compute_macs_per_cycle', 'total_macs_per_cycle', 'compute_pe_utilization',
    'total_pe_utilization', 'input_slot_utilization', 'input_hold_fraction',
    'input_service_fraction', 'output_ready_fraction', 'output_ready_utilization',
    'useful_wire_efficiency', 'average_queue_bits', 'overlap_beat_fraction',
)
EFFECT_METRICS = ('total_cycles', 'compute_cycles', 'first_output_cycle', 'tail_cycles',
                  'lane_blocked_cycles', 'link_backpressure_cycles', 'queue_peak_bits')
SUMMARY_METRICS = ('total_cycles', 'compute_cycles', 'tail_cycles', 'first_output_cycle',
                   'input_budget_holds', 'input_service_holds', 'link_backpressure_cycles',
                   'lane_blocked_cycles', 'queue_peak_bits', 'overlap_beats',
                   'compute_pe_utilization', 'total_macs_per_cycle')


def distribution(values):
    """Summaries across trials (axis 1). A fixed control has one observation."""
    n = values.shape[1]
    avg, sd = values.mean(axis=1), values.std(axis=1, ddof=int(n > 1))
    pct = np.quantile(values, [0, .05, .25, .50, .75, .95, 1], axis=1, method='linear')
    return np.stack((np.full_like(avg, n), avg, sd, *pct), axis=-1)


def derive(raw, designs):
    def m(name):
        return raw[..., INDEX[name]]

    total, comp = m('total_cycles'), m('compute_cycles')
    mac, wire_beats = m('useful_macs'), m('link_beats')
    pe = np.array([d.layout.p**2 for d in designs])[:, None]
    link = np.array([d.layout.link_bits for d in designs])[:, None]
    columns = (
        mac/comp, mac/total, mac/(pe*comp), mac/(pe*total),
        (m('a_words')+m('b_words'))/m('input_slots'),
        (m('input_budget_holds')+m('input_service_holds'))/comp,
        m('input_ready_compute_cycles')/comp, m('output_ready_cycles')/total,
        wire_beats/m('output_ready_cycles'),
        36*m('result_words')/(link*wire_beats), m('queue_bit_cycles')/total,
        m('overlap_beats')/wire_beats,
    )
    return np.concatenate((raw, np.stack(columns, axis=-1)), axis=-1)


def contrasts(designs, plan):
    find = {(d.layout, d.budget, d.allocation): d.id for d in designs}
    rows = []

    def add(name, base, candidate, wide_base=None, wide_candidate=None):
        if candidate is not None:
            rows.append(dict(contrast_id=len(rows), factor=name, control_config_id=base,
                             variant_config_id=candidate, second_control_config_id=wide_base,
                             second_variant_config_id=wide_candidate))

    for d in designs:
        base, layout, b, a = d.id, d.layout, d.budget, d.allocation
        for attr, levels, factor in (
            ('storage', ['register', 'banked'], 'storage'), ('release', ['wait-all', 'early'], 'early-drain'),
            ('lanes', sorted(plan['lanes']), 'lanes'), ('link_bits', sorted(plan['link_bits']), 'link-width'),
            ('word_bits', sorted(plan['word_bits'], reverse=True), 'dense-packing'),
            ('fifo_bits', sorted(plan['fifo_bits']), 'buffer-depth'), ('p', sorted(plan['grids']), 'grid-size'),
        ):
            i = levels.index(getattr(layout, attr))
            if i+1 >= len(levels):
                continue
            target = replace(layout, **{attr: levels[i+1]})
            other = find.get((target, b, a))
            add(factor, base, other)
            if attr == 'lanes' and layout.release == 'wait-all' and other is not None:
                narrow_early = find.get((replace(layout, release='early'), b, a))
                wide_early = find.get((replace(target, release='early'), b, a))
                if narrow_early is not None and wide_early is not None:
                    add('lanes-by-early-drain', base, narrow_early, other, wide_early)
        budgets = sorted(plan['input_words_per_cycle'])
        i = budgets.index(b)
        if i+1 < len(budgets):
            add('input-budget', base, find.get((layout, budgets[i+1], a)))
        if a == 'shared':
            for allocation in plan['input_allocations']:
                if allocation != a:
                    add(f'allocation-to-{allocation}', base, find.get((layout, b, allocation)))
    return rows


def short(x):
    return f'{x:.5g}'


def analyze(dest, plan, designs, metadata, counts, evidence):
    profiles = defaultdict(list)
    for row in metadata:
        profiles[row['profile']].append(int(row['trace_id']))
    dims = np.array([d.id for d in designs])
    stats = np.empty((len(profiles), len(designs), len(METRICS)+len(DERIVED),
                      len(STAT_NAMES)), dtype=np.float32)
    metrics = METRICS + DERIVED
    subset = [metrics.index(key) for key in SUMMARY_METRICS]
    comparisons = contrasts(designs, plan)
    contrast_fields = ('contrast_id', 'factor', 'control_config_id', 'variant_config_id',
                       'second_control_config_id', 'second_variant_config_id')
    with (dest/'contrasts.csv').open('w', newline='') as stream:
        table = csv.DictWriter(stream, contrast_fields, lineterminator='\n')
        table.writeheader()
        table.writerows(comparisons)
    ctrl = np.array([r['control_config_id'] for r in comparisons], dtype=int)
    test = np.array([r['variant_config_id'] for r in comparisons], dtype=int)
    interactions = np.array([i for i, r in enumerate(comparisons)
                             if r['second_control_config_id'] is not None], dtype=int)
    ctrl2 = np.array([comparisons[i]['second_control_config_id'] for i in interactions], dtype=int)
    test2 = np.array([comparisons[i]['second_variant_config_id'] for i in interactions], dtype=int)
    effect_indices = [INDEX[k] for k in EFFECT_METRICS]
    effect_names = (*STAT_NAMES, 'mean_se', 'fraction_positive', 'fraction_zero', 'fraction_negative')
    effect_stats = np.empty((len(profiles), len(comparisons), len(EFFECT_METRICS),
                             len(effect_names)), dtype=np.float32)

    with (dest/'summary.csv').open('w', newline='') as brief, gzip.open(
            dest/'paired-effects.csv.gz', 'wt', newline='', compresslevel=3) as effects:
        summary = csv.writer(brief, lineterminator='\n')
        paired = csv.writer(effects, lineterminator='\n')
        summary.writerow(('config_id', 'profile', 'n', *(f'{metric}_{stat}'
                          for metric in SUMMARY_METRICS for stat in ('p25', 'p50', 'p75', 'p95'))))
        keep = ('mean', 'sd', 'p05', 'p25', 'p50', 'p75', 'p95', 'mean_se',
                'fraction_positive', 'fraction_zero', 'fraction_negative')
        keep_indices = [effect_names.index(k) for k in keep]
        paired.writerow(('contrast_id', 'profile', 'n', *(f'{metric}_{stat}'
                         for metric in EFFECT_METRICS[:4] for stat in keep)))
        for k, (profile, tids) in enumerate(profiles.items()):
            observed = counts[:, tids, :]
            stat = distribution(derive(observed, designs))
            stats[k] = stat
            abbreviated = stat[:, subset, :][..., [5, 6, 7, 8]].reshape(len(designs), -1)
            summary.writerows((c, profile, len(tids), *map(short, row))
                              for c, row in zip(dims, abbreviated))

            measured = observed[:, :, effect_indices]
            # Bound peak memory regardless of the number of paired cases.
            for start in range(0, len(ctrl), 4096):
                end = min(start+4096, len(ctrl))
                chunk = slice(start, end)
                delta = measured[ctrl[chunk]] - measured[test[chunk]]
                which = (interactions >= start) & (interactions < end)
                delta[interactions[which]-start] *= -1
                delta[interactions[which]-start] += measured[ctrl2[which]] - measured[test2[which]]
                stat = distribution(delta)
                merged = np.concatenate((stat, stat[..., 2:3]/math.sqrt(len(tids)),
                                         (delta > 0).mean(axis=1)[..., None],
                                         (delta == 0).mean(axis=1)[..., None],
                                         (delta < 0).mean(axis=1)[..., None]), axis=-1)
                effect_stats[k, chunk] = merged
                brief_effects = merged[:, :4, keep_indices].reshape(end-start, -1)
                paired.writerows((i, profile, len(tids), *map(short, row))
                                 for i, row in zip(range(start, end), brief_effects))
    np.savez_compressed(dest/'statistics.npz', values=stats, config_ids=dims,
                        profile_names=list(profiles), metric_names=metrics, stat_names=STAT_NAMES)
    np.savez_compressed(dest/'paired-effects.npz', values=effect_stats,
                        contrast_ids=np.arange(len(comparisons)), profile_names=list(profiles),
                        metric_names=EFFECT_METRICS, stat_names=effect_names)
    write_rounds(dest, metadata, counts)
    compare_traffic(dest, metadata, counts)
    selected = plot(dest, designs, profiles, counts)
    report(dest, designs, metadata, counts, evidence, selected, len(comparisons))


def write_rounds(dest, metadata, counts):
    groups = defaultdict(list)
    for row in metadata:
        groups[row['profile'], row['round'], row.get('source_run', '')].append(int(row['trace_id']))
    keys = ('total_cycles', 'compute_cycles', 'tail_cycles', 'first_output_cycle')
    ids = [INDEX[key] for key in keys]
    with gzip.open(dest/'round-summary.csv.gz', 'wt', newline='', compresslevel=3) as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(('config_id', 'profile', 'round', 'source_run', 'n',
                         *(f'{m}_{q}' for m in keys for q in ('p25', 'p50', 'p75', 'p95'))))
        for group, trace_ids in groups.items():
            values = counts[:, trace_ids, :][:, :, ids]
            pct = np.quantile(values, [.25, .5, .75, .95], axis=1).transpose(1, 2, 0)
            writer.writerows((i, *group, len(trace_ids), *map(short, x.ravel())) for i, x in enumerate(pct))


def compare_traffic(dest, metadata, counts):
    profiles = defaultdict(dict)
    for row in metadata:
        profiles[row['profile']][str(row['seed'])] = int(row['trace_id'])
    fields = ('total_cycles', 'compute_cycles', 'tail_cycles')
    data = counts[:, :, [INDEX[k] for k in fields]]
    with gzip.open(dest/'traffic-effects.csv.gz', 'wt', newline='', compresslevel=3) as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(('config_id', 'reference_profile', 'variant_profile', 'n',
                         *(f'{m}_{q}' for m in fields for q in ('mean', 'p25', 'p50', 'p75', 'p95'))))
        for ref, test in combinations(profiles, 2):
            if ref == 'ready' or test == 'ready':
                # Reuse the deterministic reference for each stochastic observation.
                pairs = (profiles[ref].values(), profiles[test].values())
            else:
                seeds = sorted(profiles[ref].keys() & profiles[test].keys(), key=int)
                if not seeds:
                    continue
                pairs = ((profiles[ref][seed] for seed in seeds), (profiles[test][seed] for seed in seeds))
            left, right = map(list, pairs)
            delta = data[:, right] - data[:, left]
            means = delta.mean(axis=1)[..., None]
            pct = np.quantile(delta, [.25, .5, .75, .95], axis=1).transpose(1, 2, 0)
            res = np.concatenate((means, pct), axis=-1)
            writer.writerows((i, ref, test, delta.shape[1], *map(short, x.ravel())) for i, x in enumerate(res))


def plot(dest, designs, profiles, counts):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    folder = dest/'plots'
    folder.mkdir(exist_ok=True)
    by_geom = defaultdict(list)
    for d in designs:
        l = d.layout
        if (d.allocation, d.budget, l.storage, l.link_bits, l.word_bits, l.fifo_bits) == (
                'shared', 16, 'banked', 128, 36, 512):
            by_geom[l.n, l.p].append(d)
    if not by_geom:
        return []
    profile = 'burst-both75' if 'burst-both75' in profiles else next(iter(profiles))
    tids = profiles[profile]
    geometries = sorted(by_geom)
    ncols = min(3, len(geometries))
    colors = {'wait-all': '#244b76', 'early': '#b65425'}
    fig, axes = plt.subplots((len(geometries)+ncols-1)//ncols, ncols, squeeze=False,
                             figsize=(4.4*ncols, 3.1*((len(geometries)+ncols-1)//ncols)),
                             layout='constrained')
    for ax, (n, p) in zip(axes.flat, geometries):
        group = by_geom[n,p]
        levels = sorted({d.layout.lanes for d in group})[-2:]
        for d in group:
            l = d.layout
            if l.lanes not in levels:
                continue
            values = np.sort(counts[d.id, tids, INDEX['total_cycles']])
            ax.step(values, np.arange(1, len(values)+1)/len(values), where='post',
                    label=f'{l.lanes} lane{"s" if l.lanes > 1 else ""}, {l.release}',
                    color=colors[l.release], linestyle='-' if l.lanes == levels[-1] else '--')
        ax.set(title=f'Grid {p} × {p}, order {n}', xlabel='Product completion (clocks)',
               ylabel='Cumulative fraction')
        ax.legend(fontsize=7)
        ax.grid(alpha=.25)
    for ax in list(axes.flat)[len(geometries):]:
        ax.set_visible(False)
    fig.suptitle(f'Completion time under {profile} traffic · shared B=16 · 128-bit link')
    fig.savefig(folder/'latency-distributions.png', dpi=155)
    plt.close(fig)

    effects = []
    for (n, p), group in sorted(by_geom.items()):
        choice = {d.layout.release: d for d in group if d.layout.lanes == p}
        if set(choice) != {'wait-all', 'early'}:
            continue
        for name, trace_ids in profiles.items():
            vals = counts[choice['wait-all'].id, trace_ids, INDEX['total_cycles']] - counts[
                choice['early'].id, trace_ids, INDEX['total_cycles']]
            effects.append((n, p, name, vals))
    if effects:
        fig, axes = plt.subplots((len(geometries)+ncols-1)//ncols, ncols, squeeze=False,
                                 figsize=(4.8*ncols, 3.65*((len(geometries)+ncols-1)//ncols)),
                                 layout='constrained')
        for ax, (n, p) in zip(axes.flat, geometries):
            values = [(name, val) for nn, pp, name, val in effects if (nn, pp) == (n, p)]
            if not values:
                continue
            labels, vals = zip(*values)
            ax.boxplot(vals, tick_labels=labels, orientation='horizontal', showfliers=True,
                       medianprops={'color':'#b65425', 'linewidth':1.7})
            ax.axvline(0, color='#546476', linewidth=.8)
            ax.set(title=f'Grid {p} × {p}, order {n}', xlabel='Paired clocks saved by early release')
            ax.grid(axis='x', alpha=.22)
            if all(np.all(v == 0) for v in vals):
                ax.set_xlim(-1, 1)
                ax.set_xticks([-1, 0, 1])
        for ax in list(axes.flat)[len(geometries):]:
            ax.set_visible(False)
        fig.suptitle('Early drain at full internal lane width · shared B=16 · 128-bit link')
        fig.savefig(folder/'paired-early-drain.png', dpi=155)
        plt.close(fig)
    return by_geom.get((16, 8), [])


def report(dest, designs, metadata, counts, evidence, selected, pair_count):
    by_profile = defaultdict(list)
    for r in metadata:
        by_profile[r['profile']].append(int(r['trace_id']))
    ctrl = by_profile['ready'][0]
    profiles = [(key, tids) for key, tids in by_profile.items() if key != 'ready']
    lines = [
        '# Systolic GEMM Monte Carlo ablation',
        '',
        f'**{len(designs):,} configurations × {len(metadata):,} traffic traces '
        f'= {len(designs)*len(metadata):,} cycle-model trials.**',
        '',
        f'RTL checks {evidence.get("rtl_trials", 0):,} trials across '
        f'{evidence.get("rtl_layouts", 0):,} structural configurations. '
        f'Routed implementation status **{evidence.get("hardware", "unavailable")}**.',
        '',
        'Traffic is synthetic. The trials use product-relative input and sink availability. '
        'Every design sees the same two sequences for each trace ID.',
        '',
        '## Experiment files',
        '',
        '| File | Contents |', '|---|---|',
        '| [configs.csv](configs.csv) | Factor settings, nominal credits, buffer capacities |',
        '| [traces.csv](traces.csv) | Seeds, rounds, readiness, burst lengths, trace hashes |',
        '| observations.npz | Every configuration-by-trace observation |',
        '| statistics.npz | Mean, standard deviation, extrema, and quantiles for every metric |',
        '| [summary.csv](summary.csv) | Compact per-configuration, per-profile latency and bottleneck statistics |',
        '| [contrasts.csv](contrasts.csv) and paired-effects.csv.gz | Matched comparisons and their distributions |',
        '| round-summary.csv.gz | Separate per-round latency distributions and medians |',
        '| traffic-effects.csv.gz | Model latency differences paired by seed across traffic profiles |',
        *(['| rtl-validation.csv | Exact numerical RTL checks and model-counter parity |']
          if (dest/'rtl-validation.csv').exists() else []),
        *(['| hardware.csv | Routed resource and timing evidence or explicit availability status |',
           '| timed-metrics.csv | Conditional latency, throughput and area efficiency for timing-closed routes |']
          if (dest/'hardware.csv').exists() else []),
        '',
        f'The report evaluates {pair_count:,} matched contrasts per traffic profile. '
        'Positive clock savings favor the candidate. For lane-by-release interactions, a positive '
        'value means the early-release benefit increases at the larger lane width.',
        'Empirical p95 is descriptive at the default sample size.',
    ]
    if selected:
        variants = { (d.layout.lanes, d.layout.release): d.id for d in selected }
        if all((l, r) in variants for l in (4, 8) for r in ('wait-all', 'early')):
            ix = INDEX['total_cycles']
            lines += ['', '## Fixed 128-bit link at P=8, N=16, B=16', '',
                      '| Traffic | Wait all, 4 lanes | Wait all, 8 lanes | Early, 4 lanes | Early, 8 lanes |',
                      '|---|---:|---:|---:|---:|']
            for name, ids in [('ready', [ctrl]), *profiles]:
                values = [np.median(counts[variants[l, r], ids, ix])
                          for r in ('wait-all', 'early') for l in (4, 8)]
                lines.append('| ' + ' | '.join([name, *(short(x) for x in values)]) + ' |')
            lines += ['', 'Values are median modeled product latency in clocks. '
                       'The ready control has one deterministic observation.']
    if (dest/'plots/latency-distributions.png').exists():
        lines += ['', '## Figures', '', '![Modeled latency distributions](plots/latency-distributions.png)']
    if (dest/'plots/paired-early-drain.png').exists():
        lines += ['', '![Paired early-drain effects](plots/paired-early-drain.png)']
    (dest/'report.md').write_text('\n'.join(lines)+'\n')
