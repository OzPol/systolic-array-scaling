"""Cycle accounting for dense GEMM at a modeled operand and result interface."""
from dataclasses import dataclass


def ceil_div(value, divisor):
    return (value + divisor - 1) // divisor


def live(step, lanes, length):
    """Number of skewed lane intervals [lane, lane + length) covering step."""
    return max(0, min(step, lanes - 1) - max(0, step - length + 1) + 1)


@dataclass(frozen=True)
class Channel:
    total: int
    a: int = 0  # Zero selects one shared, A-first pool.

    def __post_init__(self):
        if self.total <= 0 or not 0 <= self.a < self.total:
            raise ValueError('expected positive shared credit or positive A and B credits')

    def waits(self, a_words, b_words):
        """Hold clocks and per-operand pending clocks for one enabled step."""
        if self.a:
            a = max(0, ceil_div(a_words, self.a) - 1)
            b = max(0, ceil_div(b_words, self.total - self.a) - 1)
            return max(a, b), a, b
        hold = max(0, ceil_div(a_words + b_words, self.total) - 1)
        a = max(0, ceil_div(a_words, self.total) - 1)
        return hold, a, hold if b_words else 0


@dataclass(frozen=True)
class Schedule:
    steps: int = 0
    input_stall: int = 0
    wait_a: int = 0
    wait_b: int = 0
    capture: int = 0
    preload: int = 0
    partial_stall: int = 0
    a_words: int = 0
    b_words: int = 0
    partial_words: int = 0

    @property
    def compute(self):
        return self.steps + self.input_stall + self.capture + self.preload + self.partial_stall


def tile_sizes(length, p):
    full, fringe = divmod(length, p)
    return [(size, count) for size, count in ((p, full), (fringe, 1)) if size and count]


def output_stationary(m, k, n, p, channel, *, overlap=False):
    """Fringe-aware OS. Overlap assumes tagged contexts and independent capture."""
    if min(m, k, n, p) <= 0:
        raise ValueError('GEMM dimensions and grid size must be positive')
    if overlap:
        if m % p or n % p or k < 2*p - 1:
            raise ValueError('overlap model requires full tiles and K >= 2P-1')
        tiles = (m // p)*(n // p)
        steps = tiles*k + 2*p - 2
        demand_counts = [(demand, 2) for demand in range(1, p)] + [(p, tiles*k - p + 1)]
        stalls = wait_a = wait_b = 0
        for demand, count in demand_counts:
            hold, a, b = channel.waits(demand, demand)
            stalls += hold*count
            wait_a += a*count
            wait_b += b*count
        return Schedule(steps, stalls, wait_a, wait_b, capture=1,
                        a_words=p*k*tiles, b_words=p*k*tiles)

    steps = stalls = wait_a = wait_b = capture = a_words = b_words = 0
    for rows, row_count in tile_sizes(m, p):
        for cols, col_count in tile_sizes(n, p):
            count = row_count*col_count
            tile_steps = k + rows + cols - 2
            for step in range(tile_steps):
                hold, a, b = channel.waits(live(step, rows, k), live(step, cols, k))
                stalls += hold*count
                wait_a += a*count
                wait_b += b*count
            steps += tile_steps*count
            capture += count
            a_words += rows*k*count
            b_words += cols*k*count
    return Schedule(steps, stalls, wait_a, wait_b, capture, a_words=a_words, b_words=b_words)


def stationary_operand(m, k, n, p, channel, dataflow, partial_ports):
    """WS/IS analytical schedules with sequential preload and explicit psum traffic.

    WS maps reduction and output columns spatially, and streams output rows.
    IS applies the transpose of that mapping. A partial-store port serves one
    accumulator word transfer per clock. Input and partial-store service overlap.
    """
    if min(m, k, n, p, partial_ports) <= 0 or dataflow not in ('ws', 'is'):
        raise ValueError('expected positive GEMM dimensions, grid and ports, and ws or is')
    ws = dataflow == 'ws'
    streamed, fixed = (m, n) if ws else (n, m)
    preload_credit = (channel.total - channel.a if ws else channel.a) if channel.a else channel.total
    steps = stalls = wait_a = wait_b = preload = partial_stall = 0
    resident_words = stream_words = partial_words = 0
    blocks = ceil_div(k, p)
    # First and final reduction blocks touch one psum each. Middle blocks touch two.
    if blocks == 1:
        reduction = [(k, 0, 1)]
    else:
        reduction = [(p, 1, 1), (k - (blocks - 1)*p, 1, 1)]
        if blocks > 2:
            reduction.append((p, 2, blocks - 2))
    for cols, col_count in tile_sizes(fixed, p):
        for depth, touches, depth_count in reduction:
            count = col_count*depth_count
            block_steps = streamed + depth + cols - 2
            steps += block_steps*count
            preload += ceil_div(depth*cols, preload_credit)*count
            resident_words += depth*cols*count
            stream_words += streamed*depth*count
            partial_words += touches*streamed*cols*count
            for step in range(block_steps):
                inputs = live(step, depth, streamed)
                psums = touches*live(step - depth + 1, cols, streamed)
                hold, a, b = channel.waits(inputs if ws else 0, 0 if ws else inputs)
                psum_hold = max(0, ceil_div(psums, partial_ports) - 1)
                stalls += hold*count
                partial_stall += max(0, psum_hold - hold)*count
                wait_a += a*count
                wait_b += b*count
    a_words, b_words = (stream_words, resident_words) if ws else (resident_words, stream_words)
    return Schedule(steps, stalls, wait_a, wait_b, preload=preload,
                    partial_stall=partial_stall, a_words=a_words, b_words=b_words,
                    partial_words=partial_words)


def rtl_counters(n, p, channel, readout, sink_period):
    lanes = p if readout == 'bank-p' else 1
    beats = n*n // lanes
    prime = int(readout != 'register')
    blocked = (beats - 1) // (sink_period - 1) if sink_period else 0
    work = output_stationary(n, n, n, p, channel)
    return dict(compute=work.compute, total=work.compute + prime + beats + blocked,
                stall=work.input_stall, adv=work.steps, cap=work.capture, macs=n**3,
                wait_a=work.wait_a, wait_b=work.wait_b, prime=prime, blocked=blocked)
