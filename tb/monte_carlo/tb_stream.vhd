library ieee, std;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.std_logic_textio.all;
use std.textio.all;
use std.env.all;
use work.sys_pkg.all;

entity tb_stream is
  generic (
    P, N, LANES, WORD_BITS, LINK_BITS, FIFO_BITS, TRACE_CYCLES : positive;
    BANKED_RESULTS, EARLY_DRAIN : boolean;
    VEC_FILE, TRACE_FILE, RESULT_FILE : string
  );
end entity;

architecture sim of tb_stream is
  type products_t is array (0 to 7, 0 to N*N-1) of acc_t;
  type words_t is array (0 to 7, 0 to N*N-1) of word_t;
  signal clk : std_logic := '0';
  signal rst : std_logic := '1';
  signal start : std_logic := '0';
  signal budget, budget_a : unsigned(4 downto 0) := (others => '0');
  signal input_service, link_ready : std_logic := '0';
  signal step_t : unsigned(5 downto 0);
  signal tile_row, tile_col : unsigned(3 downto 0);
  signal a_need, b_need : std_logic_vector(0 to P-1);
  signal a_data, b_data : word_array_t(0 to P-1);
  signal stage_got, input_accepted : std_logic_vector(0 to 2*P-1);
  signal waits : std_logic_vector(0 to 1);
  signal link_valid, link_last : std_logic;
  signal link_data : std_logic_vector(LINK_BITS-1 downto 0);
  signal link_payload : natural range 0 to LINK_BITS;
  signal release_limit : natural range 0 to N*N;
  signal capture_event, advance_event, bank_read_event : std_logic;
  signal mac_fire : std_logic_vector(0 to P*P-1);
  signal reader_active, lane_valid, lane_ready : std_logic;
  signal occupied : natural range 0 to FIFO_BITS;
  signal cnt_compute : unsigned(31 downto 0);
  signal a_matrix, b_matrix : word_array_t(0 to N*N-1) := (others => (others => '0'));

  function ones(bits : std_logic_vector) return natural is
    variable count : natural := 0;
  begin
    for i in bits'range loop
      if bits(i) = '1' then count := count + 1; end if;
    end loop;
    return count;
  end function;
begin
  clk <= not clk after 5 ns;

  dut : entity work.systolic_stream_top
    generic map (P, N, LANES, WORD_BITS, LINK_BITS, FIFO_BITS, BANKED_RESULTS, EARLY_DRAIN)
    port map (
      clk => clk, rst => rst, start => start, budget => budget, budget_a => budget_a,
      input_service => input_service, step_t => step_t, tile_row => tile_row, tile_col => tile_col,
      a_need => a_need, b_need => b_need, a_data => a_data, b_data => b_data,
      stage_got => stage_got, input_accepted => input_accepted, input_wait => waits,
      link_ready => link_ready, link_valid => link_valid, link_last => link_last,
      link_data => link_data, link_payload => link_payload, release_limit => release_limit,
      capture_event => capture_event, advance_event => advance_event, bank_read_event => bank_read_event,
      mac_fire => mac_fire, reader_active => reader_active, lane_valid => lane_valid,
      lane_ready => lane_ready, occupied_bits => occupied, cnt_compute => cnt_compute);

  drive : process (all)
    variable k : integer;
  begin
    for i in 0 to P-1 loop
      a_data(i) <= to_signed(23130, DATA_W);
      b_data(i) <= to_signed(-21846, DATA_W);
      k := to_integer(step_t) - i;
      if a_need(i) = '1' and stage_got(i) = '0' and k >= 0 and k < N then
        a_data(i) <= a_matrix((to_integer(tile_row)*P+i)*N+k);
      end if;
      if b_need(i) = '1' and stage_got(P+i) = '0' and k >= 0 and k < N then
        b_data(i) <= b_matrix(k*N+to_integer(tile_col)*P+i);
      end if;
    end loop;
  end process;

  experiment : process
    file vectors : text open read_mode is VEC_FILE;
    file traces : text open read_mode is TRACE_FILE;
    file observations : text open write_mode is RESULT_FILE;
    variable line_in, line_out : line;
    variable a, b : words_t;
    variable c : products_t;
    variable w16 : std_logic_vector(DATA_W-1 downto 0);
    variable w36 : std_logic_vector(ACC_W-1 downto 0);
    variable source, sink : std_logic_vector(TRACE_CYCLES-1 downto 0);
    variable expected : std_logic_vector(N*N*WORD_BITS-1 downto 0);
    variable beat, held_data : std_logic_vector(LINK_BITS-1 downto 0);
    variable held_bits : natural;
    variable held, finished, computing, input_waiting : boolean;
    variable held_last : std_logic;
    variable id, scenario, vector_id, total_budget, a_budget, cases : integer;
    variable cycle, comp, advances, captures, budget_holds, service_holds : natural;
    variable wa, wb, a_words, b_words, slots, macs, first_release, first_output : natural;
    variable groups, reads, primes, lane_wait, beats, link_wait, link_idle, eligible_idle : natural;
    variable overlap_beats, overlap_valid, peak, bit_cycles, payload, padding : natural;
    variable output_service_clocks, input_service_clocks, expected_bits, trials : natural := 0;

    procedure field(variable l : inout line; value : natural) is
    begin
      write(l, character'(','));
      write(l, value);
    end procedure;
  begin
    readline(vectors, line_in);
    read(line_in, cases);
    assert cases = 8 report "expected the eight canonical vector cases" severity failure;
    for j in 0 to cases-1 loop
      for i in 0 to N*N-1 loop
        readline(vectors, line_in); hread(line_in, w16); a(j,i) := signed(w16);
      end loop;
      for i in 0 to N*N-1 loop
        readline(vectors, line_in); hread(line_in, w16); b(j,i) := signed(w16);
      end loop;
      for i in 0 to N*N-1 loop
        readline(vectors, line_in); hread(line_in, w36); c(j,i) := signed(w36);
      end loop;
    end loop;
    for i in 1 to 4 loop wait until falling_edge(clk); end loop;
    rst <= '0';

    while not endfile(traces) loop
      readline(traces, line_in);
      read(line_in, id); read(line_in, scenario); read(line_in, total_budget);
      read(line_in, a_budget); read(line_in, vector_id);
      hread(line_in, source); hread(line_in, sink);
      budget <= to_unsigned(total_budget, 5);
      budget_a <= to_unsigned(a_budget, 5);
      for i in 0 to N*N-1 loop
        a_matrix(i) <= a(vector_id,i);
        b_matrix(i) <= b(vector_id,i);
        expected((i+1)*WORD_BITS-1 downto i*WORD_BITS) :=
          std_logic_vector(resize(c(vector_id,i), WORD_BITS));
      end loop;

      cycle := 0; comp := 0; advances := 0; captures := 0;
      budget_holds := 0; service_holds := 0; wa := 0; wb := 0;
      a_words := 0; b_words := 0; slots := 0; macs := 0;
      first_release := 0; first_output := 0; groups := 0; reads := 0; primes := 0;
      lane_wait := 0; beats := 0; link_wait := 0; link_idle := 0; eligible_idle := 0;
      overlap_beats := 0; overlap_valid := 0; peak := 0; bit_cycles := 0;
      payload := 0; padding := 0; output_service_clocks := 0; input_service_clocks := 0;
      held := false;
      finished := false;
      start <= '1';
      wait until falling_edge(clk);
      start <= '0';

      for t in 1 to TRACE_CYCLES loop
        input_service <= source(t-1);
        link_ready <= sink(t-1);
        wait until rising_edge(clk);
        cycle := t;
        input_waiting := waits(0) = '1' or waits(1) = '1';
        computing := advance_event = '1' or capture_event = '1' or input_waiting;
        if computing then
          comp := comp + 1;
          if input_service = '1' then
            input_service_clocks := input_service_clocks + 1;
            if capture_event = '0' then slots := slots + total_budget; end if;
          end if;
          if input_waiting then
            if input_service = '1' then budget_holds := budget_holds + 1;
            else service_holds := service_holds + 1;
            end if;
          end if;
        end if;
        advances := advances + boolean'pos(advance_event = '1');
        captures := captures + boolean'pos(capture_event = '1');
        wa := wa + boolean'pos(waits(0) = '1');
        wb := wb + boolean'pos(waits(1) = '1');
        a_words := a_words + ones(input_accepted(0 to P-1));
        b_words := b_words + ones(input_accepted(P to 2*P-1));
        macs := macs + ones(mac_fire);
        if release_limit > 0 and first_release = 0 then first_release := t-1; end if;
        peak := maximum(peak, occupied);
        bit_cycles := bit_cycles + occupied;
        reads := reads + boolean'pos(bank_read_event = '1');
        primes := primes + boolean'pos(reader_active = '1' and lane_valid = '0');
        groups := groups + boolean'pos(lane_valid = '1' and lane_ready = '1');
        lane_wait := lane_wait + boolean'pos(lane_valid = '1' and lane_ready = '0');
        output_service_clocks := output_service_clocks + boolean'pos(link_ready = '1');
        link_idle := link_idle + boolean'pos(link_ready = '1' and link_valid = '0');
        eligible_idle := eligible_idle +
          boolean'pos(link_ready = '1' and link_valid = '0' and release_limit > 0);
        overlap_valid := overlap_valid + boolean'pos(computing and link_valid = '1');

        if held then
          assert link_valid = '1' and link_data = held_data and
            link_last = held_last and link_payload = held_bits
            report "packed output changed under backpressure" severity failure;
        end if;
        held := link_valid = '1' and link_ready = '0';
        if held then
          held_data := link_data; held_last := link_last; held_bits := link_payload;
          link_wait := link_wait + 1;
        end if;
        if link_valid = '1' and link_ready = '1' then
          if beats = 0 then first_output := t; end if;
          beats := beats + 1;
          overlap_beats := overlap_beats + boolean'pos(computing);
          expected_bits := minimum(LINK_BITS, expected'length-payload);
          assert expected_bits > 0 and link_payload = expected_bits
            report "incorrect link payload size" severity failure;
          beat := (others => '0');
          beat(expected_bits-1 downto 0) := expected(payload+expected_bits-1 downto payload);
          assert link_data = beat report "packed matrix data or padding mismatch" severity failure;
          payload := payload + expected_bits;
          padding := padding + LINK_BITS-expected_bits;
          assert (link_last = '1') = (payload = expected'length)
            report "last beat marker misplaced" severity failure;
          finished := link_last = '1';
        end if;
        wait until falling_edge(clk);
        exit when finished;
      end loop;

      assert finished report "trace ended before the last result beat" severity failure;
      assert groups*LANES = N*N and macs = N*N*N and comp = to_integer(cnt_compute)
        report "work, compute time, or result count mismatch" severity failure;
      write(line_out, id); field(line_out, scenario); field(line_out, vector_id);
      field(line_out, cycle); field(line_out, comp); field(line_out, advances);
      field(line_out, captures); field(line_out, budget_holds); field(line_out, service_holds);
      field(line_out, wa); field(line_out, wb); field(line_out, a_words);
      field(line_out, b_words); field(line_out, slots); field(line_out, macs);
      field(line_out, first_release); field(line_out, first_output); field(line_out, cycle-comp);
      field(line_out, groups); field(line_out, groups*LANES); field(line_out, reads);
      field(line_out, primes); field(line_out, lane_wait); field(line_out, beats);
      field(line_out, link_wait); field(line_out, link_idle); field(line_out, eligible_idle);
      field(line_out, overlap_beats); field(line_out, overlap_valid);
      field(line_out, peak); field(line_out, bit_cycles); field(line_out, payload);
      field(line_out, padding); field(line_out, N*N*(WORD_BITS-ACC_W));
      field(line_out, output_service_clocks); field(line_out, input_service_clocks);
      writeline(observations, line_out);
      trials := trials + 1;
    end loop;
    assert trials > 0 report "no RTL trials were supplied" severity failure;
    report "TB STREAM PASS trials=" & integer'image(trials) severity note;
    finish;
  end process;
end architecture;
