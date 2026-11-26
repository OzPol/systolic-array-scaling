"""Run the predeclared Vivado contrasts and keep unavailable results explicit."""
import csv
import re
import subprocess
import time

from research.run import write_csv
from scripts.collect_vivado import parse_reports
from scripts.sim import ROOT, run


def route_plan(plan, designs):
    scope = plan['vivado']
    center = (scope['reference_link_bits'], scope['reference_word_bits'], scope['reference_fifo_bits'])
    if scope['vary_link_packing_and_buffer_for'] != 'banked-early-max-lanes':
        raise ValueError('unsupported hardware selection')
    result = {}
    for d in designs:
        l = d.layout
        distance = sum(a != b for a, b in zip(center, (l.link_bits, l.word_bits, l.fifo_bits)))
        if distance == 0 or (distance == 1 and l.storage == 'banked' and l.release == 'early' and l.lanes == l.p):
            result[l.key] = l
    return list(result.values())


def route(dest, plan, designs, mode, executable):
    scope = plan['vivado']
    part, clock_ns = scope['part'], scope['clock_ns']
    selected = route_plan(plan, designs)
    if not selected:
        raise ValueError('hardware selection has no layouts')
    if mode == 'required' and not executable:
        raise ValueError('Vivado is required. Activate its installed environment before starting the batch.')
    enabled = mode != 'off' and executable
    version = run([executable, '-version']).strip().splitlines()[0] if enabled else ''
    missing = 'disabled' if mode == 'off' else 'vivado-unavailable'
    fields = ('synth_luts', 'synth_ffs', 'synth_dsps', 'synth_bram_tiles',
              'synth_wns_ns', 'synth_timing_met', 'impl_luts', 'impl_ffs', 'impl_dsps',
              'impl_bram_tiles', 'impl_uram', 'impl_wns_ns', 'impl_tns_ns',
              'impl_whs_ns', 'impl_ths_ns', 'impl_timing_met', 'unconstrained_internal_endpoints',
              'no_input_delay', 'no_output_delay')
    rows = []
    for i, l in enumerate(selected):
        row = dict(layout_key=l.key, **vars(l), status=missing, part=part, clock_ns=clock_ns,
                   tool=version, elapsed_seconds='', report_directory='', **dict.fromkeys(fields, ''))
        if enabled:
            out = dest/'vivado'/l.key/f'p{l.p}_n{l.n}'
            out.mkdir(parents=True)
            row['report_directory'] = out.relative_to(dest).as_posix()
            command = [executable, '-mode', 'batch', '-nojournal', '-nolog', '-source',
                       ROOT/'research/monte_carlo/route.tcl',
                       '-tclargs', out, part, clock_ns, *l.generics().values()]
            start = time.monotonic()
            print(f'Vivado layout {i+1}/{len(selected)}: {l.key}', flush=True)
            try:
                with (out/'console.txt').open('w') as log:
                    proc = subprocess.run(list(map(str, command)), cwd=ROOT,
                                          stdout=log, stderr=subprocess.STDOUT, check=False)
                if proc.returncode or 'STREAM_ROUTE_DONE' not in (out/'console.txt').read_text(errors='replace'):
                    raise RuntimeError('Vivado quit without a completed route')
                results = parse_reports(out)
                row.update({k: results[k] for k in fields if k in results})
                util = (out/'util_impl.rpt').read_text()
                uram = re.search(r'^\|\s*URAM\s+\|\s+(\d+)', util, re.M)
                row.update(status='routed', impl_uram=uram.group(1) if uram else '')
            except (OSError, ValueError, RuntimeError, AttributeError) as exc:
                row['status'] = 'failed'
                (out/'collection-error.txt').write_text(f'{exc}\n')
            row['elapsed_seconds'] = round(time.monotonic()-start, 3)
        rows.append(row)
        if enabled:
            write_csv(dest/'hardware.csv', rows)
    if not enabled:
        write_csv(dest/'hardware.csv', rows)
    routed = sum(r['status'] == 'routed' for r in rows)
    failed = sum(r['status'] == 'failed' for r in rows)
    status = f'{routed} routed, {failed} failed' if enabled else missing
    return dict(hardware=status, hardware_layouts_planned=len(rows),
                hardware_layouts_routed=routed, hardware_layouts_failed=failed, vivado=version)


def timed_metrics(dest, designs):
    """Join measured timing/resources to the corresponding stochastic summaries."""
    with (dest/'hardware.csv').open() as stream:
        measured = {r['layout_key']: r for r in csv.DictReader(stream)
                    if r['status'] == 'routed' and r['impl_timing_met'] == 'yes'
                    and r['unconstrained_internal_endpoints'] == '0'}
    with (dest/'summary.csv').open() as stream, (dest/'timed-metrics.csv').open('w', newline='') as out:
        keys = ('config_id', 'profile', 'p50_total_us', 'p95_total_us', 'p50_products_per_second',
                'p50_full_product_gmac_s', 'p50_gmac_s_per_dsp', 'p50_gmac_s_per_klut',
                'impl_dsp', 'impl_lut', 'impl_bram_tiles', 'clock_ns')
        writer = csv.DictWriter(out, keys, lineterminator='\n')
        writer.writeheader()
        for row in csv.DictReader(stream):
            d = designs[int(row['config_id'])]
            if d.layout.key not in measured:
                continue
            hw = measured[d.layout.key]
            clock = float(hw['clock_ns'])
            median, tail = (float(row[f'total_cycles_{pt}']) for pt in ('p50', 'p95'))
            gmac = d.layout.n**3/(median*clock)
            dsp = int(hw['impl_dsps'])
            lut = int(hw['impl_luts'])
            writer.writerow(dict(config_id=d.id, profile=row['profile'], p50_total_us=median*clock/1000,
                                 p95_total_us=tail*clock/1000, p50_products_per_second=1e9/(median*clock),
                                 p50_full_product_gmac_s=gmac, p50_gmac_s_per_dsp=gmac/dsp if dsp else '',
                                 p50_gmac_s_per_klut=1000*gmac/lut if lut else '',
                                 impl_dsp=dsp, impl_lut=lut, impl_bram_tiles=hw['impl_bram_tiles'],
                                 clock_ns=clock))
