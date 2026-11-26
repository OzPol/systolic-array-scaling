"""Run the paired RTL sweep and the analytical GEMM schedules."""
import argparse
from dataclasses import asdict, dataclass
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from analysis.model import predict as baseline
from analysis.study import CORE
from research.model import Channel, ceil_div, output_stationary, rtl_counters, stationary_operand
from scripts.run_utils import ROOT, new_run
from scripts.sim import HEADER, SOURCES, run

CONFIG = ROOT / 'research/experiment.json'
READOUTS = ('register', 'bank-serial', 'bank-p')
CHANNELS = ('shared', 'balanced', 'a-quarter', 'b-quarter')
FIELDS = ('compute', 'total', 'stall', 'adv', 'cap', 'macs', 'wait_a', 'wait_b', 'prime', 'blocked')
CASE_FIELDS = tuple(HEADER.strip().split(',')) + FIELDS[-4:]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def channel_for(name, budget):
    a = {'shared': 0, 'balanced': budget // 2,
         'a-quarter': budget // 4, 'b-quarter': budget - budget // 4}[name]
    if name != 'shared' and a == 0:
        raise ValueError(f'{name} requires more input credit')
    return Channel(budget, a)


@dataclass(frozen=True)
class Configuration:
    p: int
    n: int
    b: int
    readout: str
    channel: str
    sink_period: int = 0

    @property
    def name(self):
        return f'p{self.p}_n{self.n}_b{self.b}_{self.readout}_{self.channel}_sink{self.sink_period}'

    @property
    def lanes(self):
        return self.p if self.readout == 'bank-p' else 1


def configurations(manifest, args):
    spec = manifest['rtl']
    readouts, channels = spec['readouts'], spec['channels']
    if (not readouts or not channels or set(readouts) - set(READOUTS)
            or set(channels) - set(CHANNELS) or len(set(readouts)) != len(readouts)
            or len(set(channels)) != len(channels)):
        raise ValueError('select unique supported readout and channel modes')
    extra = spec['backpressure']
    if extra['readout'] not in READOUTS[1:] or extra['channel'] not in CHANNELS or extra['period'] < 2:
        raise ValueError('backpressure requires a banked readout and a period of at least two')
    found = []
    for n, p, b in sorted(CORE):
        if args.quick and (n, p, b) not in {(16, 8, 4), (16, 8, 16)}:
            continue
        if any(value is not None and value != item
               for value, item in ((args.n, n), (args.p, p), (args.b, b))):
            continue
        found.extend(Configuration(p, n, b, r, c) for r in readouts for c in channels)
        found.append(Configuration(p, n, b, extra['readout'], extra['channel'], extra['period']))
    if not found:
        raise ValueError('the selection contains no RTL configurations')
    return found


def write_csv(path, rows):
    if not rows:
        raise ValueError(f'no data for {path}')
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def simulator(name, work, logs):
    sources = [ROOT / p for p in SOURCES]
    if name == 'ghdl':
        exe = shutil.which(os.environ.get('GHDL', 'ghdl'))
        if not exe:
            raise ValueError('ghdl is not on PATH')
        version = run([exe, '--version']).splitlines()[0]
        run([exe, '-a', '--std=08', *sources], logs / 'compile.txt', work)
        run([exe, '-e', '--std=08', 'tb_systolic'], cwd=work)
        return version, [exe, '-r', '--std=08', 'tb_systolic'], ['--assert-level=error']
    for exe in ('vlib', 'vcom', 'vsim'):
        if not shutil.which(exe):
            raise ValueError(f'{exe} is not on PATH')
    version = run(['vsim', '-version']).strip()
    run(['vlib', 'work'], cwd=work)
    run(['vcom', '-2008', *sources], logs / 'compile.txt', work)
    return version, ['vsim', '-c', '-quiet', 'tb_systolic'], [
        '-do', 'onerror {quit -code 1}; onbreak {quit -code 1}; run -all; quit -code 0',
    ]


def measure(config, version, command, suffix, work, logs, source_hash):
    vector = ROOT / f'tb/vectors/vec_n{config.n:02d}.txt'
    vector_hash = digest(vector.read_bytes())
    config_hash = digest(canonical(dict(configuration=asdict(config), source=source_hash,
                                        vectors=vector_hash, simulator=version)))
    channel = channel_for(config.channel, config.b)
    raw = logs / f'{config.name}.csv'
    raw.write_text(','.join(CASE_FIELDS) + '\n')
    generics = dict(P=config.p, N=config.n, B=config.b, BANKED=str(config.readout != 'register').lower(),
                    LANES=config.lanes, B_A=channel.a, SINK_PERIOD=config.sink_period,
                    TELEMETRY='true', VEC_FILE=vector, RESULT_FILE=raw)
    output = run([*command, *(f'-g{k}={v}' for k, v in generics.items()), *suffix],
                 logs / f'{config.name}.txt', work)
    marker = f'TB PASS P={config.p} N={config.n} B={config.b} cases=8'
    if marker not in output or 'TB FAIL' in output or '** Error:' in output or '** Fatal:' in output:
        raise ValueError(f'{config.name}: missing clean PASS marker')
    expected = rtl_counters(config.n, config.p, channel, config.readout, config.sink_period)
    if config.channel == 'shared' and config.readout == 'register':
        original = baseline(config.n, config.p, config.b)
        if (expected['compute'], expected['total']) != (original.compute_cycles, original.total_cycles):
            raise ValueError(f'{config.name}: baseline cycle models disagree')
    with raw.open(newline='') as stream:
        rows = [{key: int(value) for key, value in row.items()} for row in csv.DictReader(stream)]
    if len(rows) != 8 or {row['case'] for row in rows} != set(range(8)):
        raise ValueError(f'{config.name}: incomplete or duplicate vector cases')
    for row in rows:
        if (row['P'], row['N'], row['B'], row['pass']) != (config.p, config.n, config.b, 1):
            raise ValueError(f'{config.name}: unexpected configuration or failed case')
        differences = {key: row[key] - expected[key] for key in FIELDS if row[key] != expected[key]}
        if differences:
            raise ValueError(f'{config.name} case {row["case"]}: observed minus predicted {differences}')
    identifier = dict(config=config.name, **asdict(config))
    summary = dict(**identifier, credits_a=channel.a, credits_b=config.b - channel.a if channel.a else 0,
                   lanes=config.lanes, cases=len(rows), **{key: rows[0][key] for key in FIELDS},
                   max_cycle_error=0, configuration_sha256=config_hash)
    cases = [dict(config=config.name, **row) for row in rows]
    return summary, cases


def model_rows(manifest):
    profile = manifest['model']
    p = profile['grid']
    rows = []
    for entry in profile['workloads']:
        m, k, n = (entry[key] for key in ('m', 'k', 'n'))
        if min(m, k, n, p, profile['partial_sum_ports'], profile['readout_lanes']) <= 0:
            raise ValueError(f'invalid analytical workload: {entry}')
        for budget in profile['budgets']:
            for name in manifest['rtl']['channels']:
                channel = channel_for(name, budget)
                schedules = {'os': output_stationary(m, k, n, p, channel)}
                if m % p == n % p == 0 and k >= 2*p - 1:
                    schedules['os-overlap-ideal'] = output_stationary(m, k, n, p, channel, overlap=True)
                for flow in ('ws', 'is'):
                    schedules[flow] = stationary_operand(m, k, n, p, channel, flow,
                                                         profile['partial_sum_ports'])
                for flow, schedule in schedules.items():
                    macs = m*k*n
                    readout = 1 + ceil_div(m*n, profile['readout_lanes'])
                    rows.append(dict(**entry, p=p, budget=budget, channel=name, dataflow=flow,
                                     **asdict(schedule), compute=schedule.compute, readout=readout,
                                     total=schedule.compute + readout, useful_macs=macs,
                                     utilization=f'{macs / (p*p*schedule.compute):.8f}'))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sim', choices=('ghdl', 'questa'), default='ghdl')
    parser.add_argument('--manifest', type=Path, default=CONFIG)
    parser.add_argument('--output-parent', type=Path)
    parser.add_argument('--quick', action='store_true', help='P=8, N=16 at the lowest and highest budgets')
    parser.add_argument('--model-only', action='store_true', help='skip simulator and produce modeled schedules')
    for flag, choices in (('p', (2, 4, 8)), ('n', (8, 16)), ('b', (4, 8, 16))):
        parser.add_argument(f'--{flag}', type=int, choices=choices)
    args = parser.parse_args()
    if args.model_only and (args.quick or any(v is not None for v in (args.p, args.n, args.b))):
        parser.error('RTL selections require simulation')
    snapshot = args.manifest.read_bytes()
    manifest = json.loads(snapshot)
    configs = [] if args.model_only else configurations(manifest, args)
    dest = new_run(args.output_parent, prefix='research')
    print(f'Research run: {dest}', flush=True)
    (dest / 'experiment.json').write_bytes(snapshot)
    write_csv(dest / 'models.csv', model_rows(manifest))
    sources = sorted(set(SOURCES + ['analysis/model.py', 'analysis/study.py', 'scripts/sim.py',
                                    'scripts/run_utils.py', 'research/model.py', 'research/run.py']
                         + [f'tb/vectors/vec_n{config.n:02d}.txt' for config in configs]))
    hashes = {path: digest((ROOT / path).read_bytes()) for path in sources}
    provenance = dict(source_commit=run(['git', 'rev-parse', 'HEAD']).strip(),
                      source_dirty=bool(run(['git', 'status', '--porcelain', '--', *sources]).strip()),
                      source_sha256=hashes, manifest_sha256=digest(snapshot),
                      python=sys.version.split()[0], completed=False)
    meta = dest / 'provenance.json'
    meta.write_text(json.dumps(provenance, indent=2) + '\n')
    if configs:
        work, logs = dest / 'work', dest / 'logs'
        work.mkdir()
        logs.mkdir()
        version, command, suffix = simulator(args.sim, work, logs)
        summaries, cases = [], []
        source_hash = digest(canonical(hashes))
        for config in configs:
            summary, rows = measure(config, version, command, suffix, work, logs, source_hash)
            summaries.append(summary)
            cases.extend(rows)
        write_csv(dest / 'summary.csv', summaries)
        write_csv(dest / 'observations.csv', cases)
        provenance.update(simulator=version, configurations=len(summaries), cases_passed=len(cases),
                          maximum_cycle_error=0)
        print(f'PASS: {len(cases)} cases across {len(summaries)} RTL configurations')
    provenance['outputs_sha256'] = {p.name: digest(p.read_bytes()) for p in sorted(dest.glob('*.csv'))}
    provenance['completed'] = True
    meta.write_text(json.dumps(provenance, indent=2) + '\n')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        sys.exit(1)
