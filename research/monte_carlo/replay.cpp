// Replay the same exogenous, product-relative service traces for every variant.
#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>

namespace {
enum Metric {
#define METRIC(name) name,
#include "metrics.def"
#undef METRIC
    metric_count
};

using Counts = std::array<std::int32_t, metric_count>;

struct Compute {
    Counts counts{};
    std::vector<int> releases;
};

Compute compute(int p, int n, int budget, int budget_a,
                const std::uint8_t* input, int horizon) {
    Compute result;
    auto& m = result.counts;
    const int tiles_per_row = n / p;
    const int steps = n + 2*p - 2;
    int cycle = 0;
    for (int tr = 0; tr < tiles_per_row; ++tr) {
        for (int tc = 0; tc < tiles_per_row; ++tc) {
            for (int t = 0; t < steps; ++t) {
                const int words = std::max(0, std::min(t, p-1) - std::max(0, t-n+1) + 1);
                int a = words;
                int b = words;
                do {
                    if (cycle >= horizon) return {};
                    if (input[cycle]) {
                        ++m[input_ready_compute_cycles];
                        m[input_slots] += budget;
                        const int grant_a = std::min(a, budget_a ? budget_a : budget);
                        const int grant_b = std::min(b, budget - (budget_a ? budget_a : grant_a));
                        a -= grant_a;
                        b -= grant_b;
                        m[a_words] += grant_a;
                        m[b_words] += grant_b;
                        if (a || b) ++m[input_budget_holds];
                    } else if (a || b) {
                        ++m[input_service_holds];
                    }
                    m[wait_a_cycles] += a > 0;
                    m[wait_b_cycles] += b > 0;
                    ++cycle;
                } while (a || b);
                ++m[advance_cycles];
            }
            if (cycle >= horizon) return {};
            m[input_ready_compute_cycles] += input[cycle] != 0;
            ++cycle;
            ++m[capture_cycles];
        }
        result.releases.push_back(cycle);
    }
    m[compute_cycles] = cycle;
    m[useful_macs] = n*n*n;
    return result;
}

struct Layout {
    int banked;
    int lanes;
    int early;
    int link;
    int word;
    int fifo;
};

Counts replay(int p, int n, const Layout& l, const Compute& core,
              const std::uint8_t* ready, int horizon) {
    Counts m = core.counts;
    const int width = l.lanes*l.word;
    const int capacity = l.fifo;
    const int words = n*n;
    const int block = p*n;
    const int finish = m[compute_cycles];
    m[first_release_cycle] = l.early ? core.releases.front() : finish;
    m[wire_word_padding_bits] = words*(l.word-36);

    int released = 0;
    int next_release = 0;
    int read_index = 0;
    int queue = 0;
    bool loaded = false;
    for (int t = 1; t <= horizon; ++t) {
        if (l.early) {
            if (released < words && t > core.releases[next_release]) {
                released += block;
                ++next_release;
            }
        } else if (t > finish) {
            released = words;
        }

        const bool link_valid = queue >= l.link || (read_index == words && queue > 0);
        const bool sink_ready = ready[t-1] != 0;
        const int send = link_valid && sink_ready ? std::min(l.link, queue) : 0;
        const bool final_beat = send && read_index == words && send == queue;
        const bool active = read_index < released;
        const bool lane_valid = active && (!l.banked || loaded);
        const bool lane_ready = read_index < words && queue - send + width <= capacity;
        const bool accepted = lane_valid && lane_ready;
        const bool end_of_row = accepted && (read_index + l.lanes) % p == 0;
        const bool fetch = l.banked && active &&
            (!loaded || (end_of_row && read_index + l.lanes < released));

        m[queue_peak_bits] = std::max(m[queue_peak_bits], queue);
        m[queue_bit_cycles] += queue;
        m[bank_reads] += fetch;
        m[bank_prime_cycles] += active && !lane_valid;
        m[lane_blocked_cycles] += lane_valid && !lane_ready;
        m[link_backpressure_cycles] += link_valid && !sink_ready;
        m[link_ready_idle_cycles] += sink_ready && !link_valid;
        m[link_ready_idle_after_release_cycles] += sink_ready && !link_valid && t > m[first_release_cycle];
        m[output_ready_cycles] += sink_ready;
        m[overlap_valid_cycles] += link_valid && t <= finish;
        if (send) {
            if (m[link_beats] == 0) m[first_output_cycle] = t;
            ++m[link_beats];
            m[overlap_beats] += t <= finish;
            m[wire_payload_bits] += send;
            m[wire_padding_bits] += l.link - send;
        }
        if (accepted) {
            ++m[accepted_groups];
            read_index += l.lanes;
        }
        if (fetch) {
            loaded = true;
        } else if (!active || end_of_row) {
            loaded = false;
        }
        queue += (accepted ? width : 0) - send;
        if (final_beat) {
            m[result_words] = read_index;
            m[total_cycles] = t;
            m[tail_cycles] = t - finish;
            return m;
        }
    }
    return {};
}
}

extern "C" int output_columns() {
    return metric_count;
}

extern "C" int replay_group(
    int p, int n, int budget, int credit_a, int layouts, const std::int32_t* design,
    int trials, int horizon, const std::uint8_t* traces, std::int32_t* results) {
    std::vector<Compute> core;
    core.reserve(trials);
    for (int trial = 0; trial < trials; ++trial) {
        const auto* clocks = traces + trial*2*horizon;
        core.push_back(compute(p, n, budget, credit_a, clocks, horizon));
        if (core.back().releases.empty()) return trial + 1;
    }
    for (int v = 0; v < layouts; ++v) {
        const auto* d = design + 6*v;
        const Layout layout{d[0], d[1], d[2], d[3], d[4], d[5]};
        for (int trial = 0; trial < trials; ++trial) {
            const auto* clocks = traces + (trial*2+1)*horizon;
            const auto counts = replay(p, n, layout, core[trial], clocks, horizon);
            if (!counts[total_cycles]) return -(v*trials + trial + 1);
            std::copy(counts.begin(), counts.end(), results + (v*trials + trial)*metric_count);
        }
    }
    return 0;
}
