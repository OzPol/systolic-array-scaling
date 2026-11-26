"""Generate the research manuscript's tables and figure from a completed sweep."""
import argparse
import csv
import json
from pathlib import Path

from research.run import digest


def read_rows(dataset, meta, name):
    path = dataset / name
    if digest(path.read_bytes()) != meta['outputs_sha256'][name]:
        raise ValueError(f'checksum mismatch: {path}')
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def tex_table(path, columns, headings, rows):
    with path.open('w') as stream:
        print(r'\begin{tabular}{' + columns + r'}\toprule', file=stream)
        print(' & '.join(headings) + r'\\ \midrule', file=stream)
        for row in rows:
            print(' & '.join(map(str, row)) + r'\\', file=stream)
        print(r'\bottomrule\end{tabular}', file=stream)


def make_plot(output, result):
    import matplotlib
    matplotlib.use('Agg')
    matplotlib.rcParams['pdf.fonttype'] = 42
    import matplotlib.pyplot as plt

    budgets = (4, 8, 16)
    modes = ('register', 'bank-serial', 'bank-p')
    fig, ax = plt.subplots(figsize=(4.15, 2.35), layout='constrained')
    width = .24
    for j, mode in enumerate(modes):
        data = [result(8, b, mode) for b in budgets]
        x = [i + (j-1)*width for i in range(len(budgets))]
        cycles = [0]*len(x)
        for key, color, label in [
            ('active', '#385d80', 'Advance and capture'),
            ('stall', '#dfa44a', 'Input hold'),
            ('readout', '#b6c9db', 'Readout'),
        ]:
            vals = [row[key] for row in data]
            ax.bar(x, vals, width=width*.94, bottom=cycles, color=color,
                   edgecolor='#1c2732', linewidth=.4, label=label if j == 0 else None)
            cycles = [a+b for a, b in zip(cycles, vals)]
        ax.bar_label(ax.containers[-1], labels=cycles, fontsize=7, padding=2)
    ax.set_xticks(range(len(budgets)), [str(b) for b in budgets])
    ax.set_xlabel('Shared input words/clock', fontsize=9)
    ax.set_ylabel('Clocks per product', fontsize=9)
    ax.set_ylim(0, 655)
    ax.tick_params(labelsize=8)
    ax.yaxis.grid(True, color='#d2d8de', linewidth=.5)
    ax.set_axisbelow(True)
    ax.spines[['top', 'right']].set_visible(False)
    ax.legend(loc='upper right', ncols=3, fontsize=7, frameon=False,
              handlelength=1, handletextpad=.45, columnspacing=1)
    fig.savefig(output, metadata={'CreationDate': None, 'ModDate': None})
    plt.close(fig)


def report(dataset):
    meta = json.loads((dataset / 'provenance.json').read_text())
    if not meta['completed'] or meta['source_dirty'] or meta.get('maximum_cycle_error') != 0:
        raise ValueError('the manuscript requires a clean, complete, validated RTL sweep')
    measurements = read_rows(dataset, meta, 'summary.csv')
    model = read_rows(dataset, meta, 'models.csv')
    observations = read_rows(dataset, meta, 'observations.csv')
    if len(measurements) != 234 or len(observations) != 1872:
        raise ValueError('the manuscript uses the full committed experiment profile')
    fields = ('compute', 'total', 'stall', 'wait_a', 'wait_b', 'blocked')
    selected = {}
    for row in measurements:
        if int(row['n']) != 16:
            continue
        key = (int(row['p']), int(row['b']), row['readout'], row['channel'], int(row['sink_period']))
        values = {field: int(row[field]) for field in fields}
        values['active'] = values['compute'] - values['stall']
        values['readout'] = values['total'] - values['compute']
        selected[key] = values

    def measured(p, b, readout='register', channel='shared', period=0):
        return selected[p, b, readout, channel, period]

    modes = ('register', 'bank-serial', 'bank-p')
    tex_table(dataset / 'readout-table.tex', 'r rrr rrr',
              (r'$P$', r'\multicolumn{3}{c}{\(C_t\), \(B=4\)}',
               r'\multicolumn{3}{c}{\(C_t\), \(B=16\)}\\'
               r' & Reg. & Bank 1 & Bank \(P\) & Reg. & Bank 1 & Bank \(P\)'),
              [(p, *(measured(p, b, mode)['total'] for b in (4, 16) for mode in modes))
               for p in (2, 4, 8)])
    channels = ('shared', 'balanced', 'a-quarter', 'b-quarter')
    labels = ('Shared', r'$B/2:B/2$', r'$B/4:3B/4$', r'$3B/4:B/4$')
    tex_table(dataset / 'channel-table.tex', 'l rrr rrr',
              ('Policy', r'\multicolumn{3}{c}{\(B=4\)}', r'\multicolumn{3}{c}{\(B=16\)}\\'
               r' & \(C_c\) & \(W_A\) & \(W_B\) & \(C_c\) & \(W_A\) & \(W_B\)'),
              [(label, *(measured(8, b, channel=channel)[field]
                          for b in (4, 16) for field in ('compute', 'wait_a', 'wait_b')))
               for label, channel in zip(labels, channels)])

    predictions = {(r['name'], r['budget'], r['dataflow']): int(r['compute'])
                   for r in model if r['channel'] == 'shared'}
    model_modes = ('os', 'os-overlap-ideal', 'ws', 'is')
    model_cases = [('square-16', 4, 'Square, 4'), ('square-16', 16, 'Square, 16'),
                   ('decode-projection', 4, 'Decode, 4'), ('decode-projection', 16, 'Decode, 16'),
                   ('prefill-projection', 4, 'Prefill, 4'), ('prefill-projection', 16, 'Prefill, 16')]
    tex_table(dataset / 'model-table.tex', 'l rrrr',
              (r'Workload, \(B\)', 'OS', 'OS overlap', 'WS', 'IS'),
              [(label, *(f'{predictions[name, str(b), flow]:,}'
                          if (name, str(b), flow) in predictions else r'\textemdash'
                          for flow in model_modes)) for name, b, label in model_cases])
    ref = measured(8, 16)
    parallel = measured(8, 16, 'bank-p')
    values = dict(
        ResearchCases=f"{meta['cases_passed']:,}", ResearchConfigurations=meta['configurations'],
        ParallelTotal=parallel['total'], RegisterTotal=ref['total'], ResearchCompute=ref['compute'],
        ParallelBlocked=measured(8, 16, 'bank-p', period=4)['total'],
        ParallelReduction=f"{100*(ref['total']-parallel['total'])/ref['total']:.1f}",
        ParallelScaling=f"{measured(2, 16, 'bank-p')['total']/parallel['total']:.3f}",
        BaselineScaling=f"{measured(2, 16)['total']/ref['total']:.3f}",
    )
    (dataset / 'research-numbers.tex').write_text(''.join(
        rf'\newcommand{{\{name}}}{{{value}}}' + '\n' for name, value in values.items()
    ))
    make_plot(dataset / 'research-latency.pdf', measured)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    args = parser.parse_args()
    report(args.dataset)
