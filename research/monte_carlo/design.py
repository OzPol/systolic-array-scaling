"""Expand the experiment plan and generate paired, absolute-clock traffic."""
from dataclasses import dataclass
import hashlib
from itertools import product
import json
from math import gcd
from pathlib import Path
import random

import numpy as np

from analysis.study import GRID_SIZES, MATRIX_SIZES
from research.run import CHANNELS, channel_for

PLAN = Path(__file__).with_name('plan.json')
METRICS = tuple(line.removeprefix('METRIC(').removesuffix(')')
                for line in PLAN.with_name('metrics.def').read_text().splitlines())
INDEX = {name: i for i, name in enumerate(METRICS)}


@dataclass(frozen=True)
class Layout:
    p: int
    n: int
    storage: str
    lanes: int
    release: str
    link_bits: int
    word_bits: int
    fifo_bits: int

    @property
    def key(self):
        return (f'p{self.p}_n{self.n}_{self.storage}_l{self.lanes}_{self.release}'
                f'_w{self.link_bits}_s{self.word_bits}_q{self.fifo_bits}')

    def native(self):
        return [int(self.storage == 'banked'), self.lanes, int(self.release == 'early'),
                self.link_bits, self.word_bits, self.fifo_bits]

    def generics(self):
        return {
            'P': self.p, 'N': self.n, 'LANES': self.lanes, 'WORD_BITS': self.word_bits,
            'LINK_BITS': self.link_bits, 'FIFO_BITS': self.fifo_bits,
            'BANKED_RESULTS': str(self.storage == 'banked').lower(),
            'EARLY_DRAIN': str(self.release == 'early').lower(),
        }


@dataclass(frozen=True)
class Design:
    id: int
    budget: int
    allocation: str
    layout: Layout

    @property
    def key(self):
        return f'{self.layout.key}_b{self.budget}_{self.allocation}'

    @property
    def credit_a(self):
        return channel_for(self.allocation, self.budget).a

    def row(self):
        return dict(config_id=self.id, key=self.key, **vars(self.layout),
                    input_budget_words=self.budget, allocation=self.allocation,
                    credit_a_words=self.credit_a if self.credit_a else '',
                    credit_b_words=self.budget-self.credit_a if self.credit_a else '')


def expand(plan):
    axes = {
        'grids': set(GRID_SIZES), 'orders': set(MATRIX_SIZES),
        'input_words_per_cycle': {4, 8, 16}, 'input_allocations': set(CHANNELS),
        'storage': {'register', 'banked'}, 'lanes': {1, 2, 4, 8},
        'release': {'wait-all', 'early'}, 'link_bits': {64, 128, 256},
        'word_bits': {36, 64}, 'fifo_bits': {512, 1024},
    }
    for name, supported in axes.items():
        values = plan[name]
        if not values or len(values) != len(set(values)) or set(values) - supported:
            raise ValueError(f'invalid values for plan axis {name}')
    if plan['schema'] != 1:
        raise ValueError('unsupported plan schema')
    designs = []
    for p, n, b, channel in product(*(plan[k] for k in tuple(axes)[:4])):
        for storage, lanes, release, link, word, capacity in product(*(plan[k] for k in tuple(axes)[4:])):
            if p % lanes:
                continue
            if capacity < lanes*word + link - gcd(lanes*word, link):
                raise ValueError('FIFO cannot feed the selected link and lane width')
            layout = Layout(p, n, storage, lanes, release, link, word, capacity)
            designs.append(Design(len(designs), b, channel, layout))
    if not designs:
        raise ValueError('no legal configurations')
    return designs


def draw_ready(process, probability, mean_off, horizon, seed):
    if probability == 1:
        return np.ones(horizon, dtype=np.uint8)
    rng = random.Random(seed)
    if process == 'iid':
        return np.fromiter((rng.random() < probability for _ in range(horizon)),
                           dtype=np.uint8, count=horizon)
    # Starting in stationarity keeps each trial's first clock unbiased.
    off_to_on = 1 / mean_off
    on_to_off = (1-probability)*off_to_on/probability
    if not 0 < off_to_on <= 1 or not 0 < on_to_off <= 1:
        raise ValueError('incompatible burst length and ready probability')
    stream = np.empty(horizon, dtype=np.uint8)
    state = rng.random() < probability
    for i in range(horizon):
        stream[i] = state
        if rng.random() < (on_to_off if state else off_to_on):
            state = not state
    return stream


def longest_low(stream):
    padded = np.r_[1, stream, 1]
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    return int((changes[1::2] - changes[::2]).max(initial=0))


def traces_for(plan):
    profiles = plan['traffic']
    names = [p['name'] for p in profiles]
    if names.count('ready') != 1 or len(names) != len(set(names)):
        raise ValueError('declare one ready control and unique traffic profiles')
    horizon, rounds, size = (plan[k] for k in ('trace_cycles', 'rounds', 'trials_per_round'))
    if horizon <= 0 or horizon % 8 or min(rounds, size) <= 0 or not 0 <= plan['seed'] < 2**64:
        raise ValueError('trace length must be byte-aligned and rounds, trials and seed must be valid')
    matrix, metadata = [], []
    for profile in profiles:
        name, process = profile['name'], profile['process']
        probs = (profile['input_ready'], profile['sink_ready'])
        if name == 'ready':
            if process != 'constant' or probs != (1, 1):
                raise ValueError('ready control requires two always-ready streams')
            trials = [(0, 0)]
        else:
            if process not in ('iid', 'markov') or min(probs) <= 0 or max(probs) > 1 or min(probs) == 1:
                raise ValueError(f'invalid traffic profile {name}')
            trials = product(range(1, rounds+1), range(size))
        for round_no, replicate in trials:
            seed = plan['seed'] + (round_no-1)*size + replicate if round_no else 0
            streams = []
            for endpoint, probability in zip(('input', 'sink'), probs):
                salt = f'{process}:{seed}:{endpoint}'.encode()
                endpoint_seed = int.from_bytes(hashlib.sha256(salt).digest()[:8], 'big')
                streams.append(draw_ready(process, probability, plan['mean_off_cycles'], horizon, endpoint_seed))
            values = np.array(streams, dtype=np.uint8)
            sha = hashlib.sha256(np.packbits(values, axis=1).tobytes()).hexdigest()
            metadata.append({
                'trace_id': len(metadata), 'profile': name, 'round': round_no, 'replicate': replicate,
                'seed': seed, 'trace_sha256': sha, 'input_ready_target': probs[0], 'sink_ready_target': probs[1],
                'input_ready_fraction': float(values[0].mean()), 'sink_ready_fraction': float(values[1].mean()),
                'input_longest_off': longest_low(values[0]), 'sink_longest_off': longest_low(values[1]),
            })
            matrix.append(values)
    return np.ascontiguousarray(matrix), metadata


def definition_hash(plan):
    factors = {k: v for k, v in plan.items() if k not in ('seed', 'rounds', 'trials_per_round')}
    return hashlib.sha256(json.dumps(factors, sort_keys=True).encode()).hexdigest()
