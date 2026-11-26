"""Execute the full cycle model and compare surveyed points with numerical RTL."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from itertools import groupby
import os
from pathlib import Path
import shutil

import numpy as np

from research.model import output_stationary
from research.run import channel_for, write_csv
from scripts.sim import ROOT, SOURCES, run

from .design import INDEX, METRICS

SOURCE_DIR = Path(__file__).parent
STREAM_RTL = [*SOURCES[:-1], 'rtl/output_packer.vhd', 'rtl/systolic_stream_top.vhd']
BENCH = 'tb/monte_carlo/tb_stream.vhd'


def native_replay(compiler, dest):
    lib_path = dest / 'replay.so'
    run([compiler, '-std=c++17', '-O3', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
         SOURCE_DIR / 'replay.cpp', '-o', lib_path], dest / 'compile-native.txt')
    dll = ct.CDLL(str(lib_path))
    if dll.output_columns() != len(METRICS):
        raise ValueError('replay metric definition disagrees with Python schema')
    c_int = ct.c_int
    out = np.ctypeslib.ndpointer(dtype=np.int32, flags='C_CONTIGUOUS')
    clock = np.ctypeslib.ndpointer(dtype=np.uint8, flags='C_CONTIGUOUS')
    dll.replay_group.argtypes = [c_int]*5 + [out, c_int, c_int, clock, out]
    dll.replay_group.restype = c_int
    return dll


def simulate(compiler, dest, designs, traces, metadata, workers):
    dll = native_replay(compiler, dest)
    groups = [list(g) for _, g in groupby(
        designs, key=lambda d: (d.layout.p, d.layout.n, d.budget, d.allocation))]
    counts = np.empty((len(designs), len(traces), len(METRICS)), dtype=np.int32)
    ntraces, _, horizon = traces.shape
    ready = next(r['trace_id'] for r in metadata if r['profile'] == 'ready')

    def measure(group):
        base = group[0]
        p, n = base.layout.p, base.layout.n
        rows = counts[base.id:base.id+len(group)]
        configs = np.array([d.layout.native() for d in group], dtype=np.int32)
        error = dll.replay_group(p, n, base.budget, base.credit_a, len(configs), configs,
                                 ntraces, horizon, traces, rows)
        if error > 0:
            raise ValueError(f'input trace ended at {base.key}, trace {error-1}')
        if error < 0:
            design_i, trial = divmod(-error-1, ntraces)
            raise ValueError(f'output trace ended at {group[design_i].key}, trace {trial}')
        model = output_stationary(n, n, n, p, channel_for(base.allocation, base.budget))
        expected = dict(compute_cycles=model.compute, input_budget_holds=model.input_stall,
                        wait_a_cycles=model.wait_a, wait_b_cycles=model.wait_b,
                        a_words=model.a_words, b_words=model.b_words)
        for name, val in expected.items():
            if not np.all(rows[:, ready, INDEX[name]] == val):
                raise ValueError(f'control trace mismatches analytic {name} at {base.key}')

    with ThreadPoolExecutor(max_workers=workers) as executor:
        for _ in executor.map(measure, groups):
            pass

    m = lambda name: counts[:, :, INDEX[name]]
    word_counts = np.array([d.layout.n**2 for d in designs])[:, None]
    link = np.array([d.layout.link_bits for d in designs])[:, None]
    payload = np.array([d.layout.n**2*d.layout.word_bits for d in designs])[:, None]
    checks = {
        'compute partition': m('compute_cycles') == (m('advance_cycles') + m('capture_cycles')
                                                     + m('input_budget_holds') + m('input_service_holds')),
        'result words': m('result_words') == word_counts,
        'wire bits': m('wire_payload_bits') == payload,
        'beat count': m('link_beats') == (payload+link-1)//link,
        'output service': m('output_ready_cycles') == m('link_ready_idle_cycles') + m('link_beats'),
        'output start': (m('first_output_cycle') > m('first_release_cycle')) &
                        (m('first_output_cycle') <= m('total_cycles')),
    }
    failures = [name for name, ok in checks.items() if not np.all(ok)]
    if failures:
        raise ValueError(f'full sweep conservation checks failed: {failures}')
    return counts


def prepare_simulator(sim, dest):
    work = dest / 'rtl-work'
    work.mkdir()
    sources = [ROOT / p for p in [*STREAM_RTL, BENCH]]
    if sim == 'ghdl':
        exe = shutil.which(os.environ.get('GHDL', 'ghdl'))
        if not exe:
            raise ValueError('ghdl is required for RTL validation')
        exe = str(Path(exe).resolve())
        version = run([exe, '--version']).splitlines()[0]
        compile_log = dest / 'compile-rtl.txt'
        run([exe, '-a', '--std=08', f'--workdir={work}', *sources], compile_log, work)
        return version, [exe, '-r', '--std=08', f'--workdir={work}', 'tb_stream'], ['--assert-level=error'], work
    executables = {p: shutil.which(p) for p in ('vlib', 'vcom', 'vsim')}
    if not all(executables.values()):
        raise ValueError('vlib, vcom and vsim are required for Questa validation')
    version = run([executables['vsim'], '-version']).strip()
    run([executables['vlib'], 'work'], cwd=work)
    run([executables['vcom'], '-2008', *sources], dest / 'compile-rtl.txt', work)
    return version, [executables['vsim'], '-c', '-quiet', 'tb_stream'], [
        '-do', 'onerror {quit -code 1}; onbreak {quit -code 1}; run -all; quit -code 0',
    ], work


def verify_rtl(sim, dest, designs, traces, metadata, sample, workers, counts):
    version, command, suffix, work = prepare_simulator(sim, dest)
    logs = dest / 'rtl'
    logs.mkdir()
    by_layout = defaultdict(list)
    for d in designs:
        by_layout[d.layout].append(d)
    random_ids = [r['trace_id'] for r in metadata if r['profile'] != 'ready']
    ready_id = next(r['trace_id'] for r in metadata if r['profile'] == 'ready')
    if sample < 0 or sample > len(random_ids):
        raise ValueError('RTL sample size exceeds available stochastic traces')
    if sample and not random_ids:
        raise ValueError('RTL stochastic validation requires a stochastic profile')
    # hread reads the highest vector index first. Clock one remains bit zero.
    hexes = [[np.packbits(trace[port, ::-1]).tobytes().hex().upper() for port in (0, 1)] for trace in traces]

    def verify(item):
        i, (layout, group) = item
        ids = [ready_id] + [random_ids[(i*17+j*31) % len(random_ids)] for j in range(sample)]
        job = logs / layout.key
        job.mkdir()
        inputs, outputs, logfile = (job / f for f in ('trials.hex', 'counters.csv', 'console.txt'))
        vector = ROOT / f'tb/vectors/vec_n{layout.n:02d}.txt'
        requested = []
        with inputs.open('w') as lines:
            for j, trace_id in enumerate(ids):
                d = group[(i+5*j) % len(group)]
                case = (i+j) % 8
                requested.append((d.id, trace_id, case))
                print(d.id, trace_id, d.budget, d.credit_a, case, *hexes[trace_id], file=lines)
        gen = dict(**layout.generics(), TRACE_CYCLES=traces.shape[-1],
                   VEC_FILE=vector, TRACE_FILE=inputs, RESULT_FILE=outputs)
        # Each invocation gets its own transcript/work directory. GHDL mcode
        # reads the common compiled library and Questa uses a local mapping.
        cwd = job
        if sim == 'questa':
            run(['vmap', '-c'], cwd=job)
            run(['vmap', 'work', work/'work'], cwd=job)
        log = run([*command, *(f'-g{k}={v}' for k, v in gen.items()), *suffix], logfile, cwd)
        if f'TB STREAM PASS trials={len(ids)}' not in log or '** Error:' in log or '** Fatal:' in log:
            raise ValueError(f'missing clean pass marker in {logfile}')
        result = []
        rows = [[int(x) for x in line.split(',')] for line in outputs.read_text().splitlines()]
        if [tuple(row[:3]) for row in rows] != requested:
            raise ValueError(f'RTL coverage mismatch for {layout.key}')
        for d_id, trace_id, case, *observed in rows:
            wanted = counts[d_id, trace_id]
            if len(observed) != len(METRICS):
                raise ValueError(f'wrong number of RTL fields in {outputs}')
            differences = {k: (v, int(ref)) for k, v, ref in zip(METRICS, observed, wanted) if v != ref}
            if differences:
                raise ValueError(f'{layout.key}, trace {trace_id}: observed/model {differences}')
            result.append(dict(config_id=d_id, trace_id=trace_id, vector_case=case,
                               **dict(zip(METRICS, observed)), numerical_check='pass', parity='pass'))
        inputs.unlink()
        return result

    checked = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for rows in executor.map(verify, enumerate(by_layout.items())):
            checked.extend(rows)
    write_csv(dest/'rtl-validation.csv', checked)
    return version, len(by_layout), len(checked)
