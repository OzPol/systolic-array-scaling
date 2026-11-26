"""One command for repeated sweeps, RTL checks, statistics, plots, and optional Vivado."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import time

import numpy as np

from research.run import write_csv
from scripts.run_utils import ROOT, new_run
from scripts.sim import run

from . import backend, hardware
from .design import METRICS, PLAN, definition_hash, expand, traces_for
from .report import analyze

SCHEMA = 1


def hash_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2) + '\n')
    temp.replace(path)


def source_hashes(designs):
    paths = [*backend.STREAM_RTL, backend.BENCH, 'analysis/model.py', 'analysis/study.py',
             'docs/configurations.csv', 'research/model.py', 'research/run.py',
             'scripts/sim.py', 'scripts/collect_vivado.py']
    paths += [f'tb/vectors/vec_n{n:02d}.txt' for n in sorted({d.layout.n for d in designs})]
    paths += [str(p.relative_to(ROOT)) for p in PLAN.parent.iterdir()
              if p.suffix in ('.py', '.cpp', '.def', '.tcl')]
    return {p: hash_file(ROOT/p) for p in sorted(set(paths))}


def save_inputs(dest, plan, designs, metadata, traces):
    write_json(dest/'plan.json', plan)
    write_csv(dest/'configs.csv', [d.row() for d in designs])
    write_csv(dest/'traces.csv', metadata)
    np.savez_compressed(dest/'traffic.npz', bits=np.packbits(traces, axis=2),
                        trace_ids=np.arange(len(metadata)), endpoints=['input', 'sink'],
                        clocks=traces.shape[-1])


def save_observations(dest, counts):
    np.savez_compressed(dest/'observations.npz', values=counts,
                        config_ids=np.arange(counts.shape[0]), trace_ids=np.arange(counts.shape[1]),
                        metric_names=METRICS)


def finalize(dest, status):
    published = sorted(p for p in dest.iterdir()
                       if p.is_file() and p.name not in ('provenance.json', 'replay.so'))
    published += sorted((dest/'plots').glob('*.png'))
    status['outputs_sha256'] = {p.relative_to(dest).as_posix(): hash_file(p) for p in published}
    status['completed'] = not status.get('hardware_layouts_failed')
    write_json(dest/'provenance.json', status)


def sweep(args):
    import matplotlib

    plan = json.loads(args.plan.read_text())
    for field in ('seed', 'rounds', 'trials_per_round'):
        val = getattr(args, field)
        if val is not None:
            plan[field] = val
    if args.workers is not None and args.workers < 1:
        raise ValueError('workers must be positive')
    workers = args.workers or min(os.cpu_count() or 1, plan['rtl_validation']['max_workers'])
    compiler = shutil.which(os.environ.get('CXX', 'c++'))
    if not compiler:
        raise ValueError('a C++17 compiler is required')
    if args.sim == 'ghdl' and not shutil.which(os.environ.get('GHDL', 'ghdl')):
        raise ValueError('GHDL is required for the numerical RTL cross-check')
    if args.sim == 'questa' and not all(shutil.which(x) for x in ('vlib', 'vcom', 'vsim', 'vmap')):
        raise ValueError('Questa requires vlib, vcom, vsim and vmap')
    vivado = shutil.which(os.environ.get('VIVADO', 'vivado')) if args.hardware != 'off' else None
    if args.hardware == 'required' and not vivado:
        raise ValueError('Vivado is required. Activate its installed environment before starting the batch.')

    designs = expand(plan)
    traces, metadata = traces_for(plan)
    dest = new_run(args.output_parent, prefix='monte_carlo')
    paths = source_hashes(designs)
    status = dict(schema=SCHEMA, completed=False, kind='run', definition_sha256=definition_hash(plan),
                  source_commit=run(['git', 'rev-parse', 'HEAD']).strip(),
                  source_dirty=bool(run(['git', 'status', '--porcelain', '--', *paths]).strip()),
                  source_sha256=paths, python=sys.version.split()[0], platform=platform.platform(),
                  numpy=np.__version__, matplotlib=matplotlib.__version__,
                  compiler=run([compiler, '--version']).splitlines()[0],
                  model_configurations=len(designs), traffic_traces=len(metadata),
                  model_trials=len(designs)*len(metadata), hardware=args.hardware)
    write_json(dest/'provenance.json', status)
    print(f'Run: {dest}', flush=True)
    print(f'{len(designs):,} configurations × {len(metadata):,} traces', flush=True)
    started = time.monotonic()
    try:
        save_inputs(dest, plan, designs, metadata, traces)
        phase = time.monotonic()
        counts = backend.simulate(compiler, dest, designs, traces, metadata, workers)
        status['model_seconds'] = round(time.monotonic()-phase, 3)
        save_observations(dest, counts)
        print('Model trials complete. Comparing timing and result data against full RTL.', flush=True)
        phase = time.monotonic()
        simulator, layouts, trials = backend.verify_rtl(
            args.sim, dest, designs, traces, metadata, plan['rtl_validation']['random_traces_per_layout'],
            workers, counts)
        status.update(rtl_simulator=simulator, rtl_layouts=layouts, rtl_trials=trials,
                      rtl_maximum_counter_error=0, rtl_seconds=round(time.monotonic()-phase, 3))
        print(f'RTL PASS: {trials:,} trials, {layouts:,} layouts, all counters match', flush=True)
        status.update(hardware.route(dest, plan, designs, args.hardware, vivado))
        print('Aggregating statistics and matched contrasts, rendering figures.', flush=True)
        analyze(dest, plan, designs, metadata, counts, status)
        hardware.timed_metrics(dest, designs)
        status['elapsed_seconds'] = round(time.monotonic()-started, 3)
        finalize(dest, status)
        print(f'Results: {dest/"report.md"}', flush=True)
        if not status['completed']:
            print('Some Vivado layouts failed. See hardware.csv and its report directories.', file=sys.stderr)
            return 1
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        status['error'] = str(exc)
        write_json(dest/'provenance.json', status)
        raise
    return 0


def load_run(dest):
    required = ('plan.json', 'traces.csv', 'traffic.npz', 'observations.npz', 'configs.csv')
    status = json.loads((dest/'provenance.json').read_text())
    if status['schema'] != SCHEMA or not status['completed']:
        raise ValueError(f'incompatible or incomplete batch: {dest}')
    for name in required:
        if hash_file(dest/name) != status['outputs_sha256'][name]:
            raise ValueError(f'checksum mismatch: {dest/name}')
    plan = json.loads((dest/'plan.json').read_text())
    if definition_hash(plan) != status['definition_sha256']:
        raise ValueError(f'plan fingerprint mismatch: {dest}')
    with (dest/'traces.csv').open(newline='') as stream:
        meta = list(csv.DictReader(stream))
    with np.load(dest/'observations.npz') as array, np.load(dest/'traffic.npz') as traffic:
        if tuple(array['metric_names']) != METRICS or tuple(traffic['endpoints']) != ('input', 'sink'):
            raise ValueError(f'incompatible observation schema: {dest}')
        obs, bits = array['values'], traffic['bits']
    if (obs.shape != (len(expand(plan)), len(meta), len(METRICS))
            or bits.shape != (len(meta), 2, plan['trace_cycles']//8)
            or [int(r['trace_id']) for r in meta] != list(range(len(meta)))):
        raise ValueError(f'observation dimensions disagree with the plan: {dest}')
    return status, plan, meta, obs, bits


def combine(args):
    source = [p.resolve() for p in args.runs]
    if len(set(source)) != len(source):
        raise ValueError('give each source directory once')
    base, plan, _, _, _ = load_run(source[0])
    selected, arrays, traces, metadata = {}, [], [], []
    for batch in source:
        status, _, records, observed, packed = load_run(batch)
        if status['definition_sha256'] != base['definition_sha256'] or status['source_sha256'] != base['source_sha256']:
            raise ValueError(f'cannot pool different configurations or source revisions: {batch}')
        keep = []
        for index, item in enumerate(records):
            key = item['profile'], item['seed']
            if key in selected:
                previous, position, sha = selected[key]
                if sha != item['trace_sha256'] or not np.array_equal(
                        arrays[previous][:, position, :], observed[:, index, :]):
                    raise ValueError(f'inconsistent repeated trace {key} at {batch}')
                continue
            selected[key] = (len(arrays), len(keep), item['trace_sha256'])
            record = dict(item, trace_id=len(metadata), source_run=item.get('source_run') or batch.name)
            metadata.append(record)
            keep.append(index)
        arrays.append(observed[:, keep, :])
        traces.append(packed[keep])
    dest = new_run(args.output_parent, prefix='monte_carlo_pool')
    designs = expand(plan)
    counts = np.concatenate(arrays, axis=1)
    traffic = np.unpackbits(np.concatenate(traces, axis=0), axis=2)
    status = dict(schema=SCHEMA, completed=False, kind='pool', definition_sha256=definition_hash(plan),
                  source_commit=base['source_commit'], source_sha256=base['source_sha256'],
                  sources=[str(p) for p in source], model_configurations=len(designs),
                  traffic_traces=len(metadata), model_trials=len(designs)*len(metadata),
                  hardware='see source runs')
    write_json(dest/'provenance.json', status)
    save_inputs(dest, plan, designs, metadata, traffic)
    save_observations(dest, counts)
    analyze(dest, plan, designs, metadata, counts, status)
    finalize(dest, status)
    print(f'Pooled {len(metadata):,} unique traces: {dest/"report.md"}')
    return 0


def export_csv(args):
    _, _, meta, observed, _ = load_run(args.run.resolve())
    ids = args.config_id or range(observed.shape[0])
    if any(i < 0 or i >= observed.shape[0] for i in ids):
        raise ValueError('invalid config ID')
    with args.output.open('x', newline='') as stream:
        out = csv.writer(stream, lineterminator='\n')
        out.writerow(('config_id', 'trace_id', 'profile', 'seed', *METRICS))
        for cid in ids:
            out.writerows((cid, i, row['profile'], row['seed'], *observed[cid, i])
                          for i, row in enumerate(meta))
    print(args.output)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    batch = modes.add_parser('run', help='execute all configured trials and generate results')
    batch.add_argument('--plan', type=Path, default=PLAN)
    batch.add_argument('--sim', choices=('ghdl', 'questa'), default='ghdl')
    batch.add_argument('--hardware', choices=('auto', 'required', 'off'), default='auto')
    batch.add_argument('--seed', type=int)
    batch.add_argument('--rounds', type=int)
    batch.add_argument('--trials-per-round', type=int)
    batch.add_argument('--workers', type=int)
    batch.add_argument('--output-parent', type=Path)
    batch.set_defaults(action=sweep)
    pool = modes.add_parser('combine', help='pool unique seeds from compatible completed runs')
    pool.add_argument('runs', nargs='+', type=Path)
    pool.add_argument('--output-parent', type=Path)
    pool.set_defaults(action=combine)
    export = modes.add_parser('export', help='export observations to tidy CSV')
    export.add_argument('run', type=Path)
    export.add_argument('output', type=Path)
    export.add_argument('--config-id', type=int, action='append')
    export.set_defaults(action=export_csv)
    args = parser.parse_args()
    try:
        return args.action(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
