-- Shared output-stationary controller with selectable input credits and result storage.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.sys_pkg.all;

entity systolic_core is
  generic (
    P     : positive := 2;
    N     : positive := 8;
    INSTR : boolean  := true;
    BANKED_RESULTS : boolean := false;
    LANES : positive := 1;
    SPLIT_INPUT : boolean := false;
    RUNTIME_SPLIT : boolean := false;
    EARLY_DRAIN : boolean := false;
    REGISTER_READY_VALID : boolean := false
  );
  port (
    clk, rst, start : in  std_logic;
    budget          : in  unsigned(4 downto 0);   -- combined A/B words per clock (>= 1)
    -- operand interface
    step_t     : out unsigned(5 downto 0);
    tile_row   : out unsigned(3 downto 0);
    tile_col   : out unsigned(3 downto 0);
    a_need     : out std_logic_vector(0 to P-1);
    b_need     : out std_logic_vector(0 to P-1);
    stage_got  : out std_logic_vector(0 to 2*P-1);
    a_data     : in  word_array_t(0 to P-1);
    b_data     : in  word_array_t(0 to P-1);
    -- Result interface, indexed in row-major words
    out_valid  : out std_logic;
    out_idx    : out unsigned(8 downto 0);
    out_data   : out acc_t;
    done       : out std_logic;
    -- instrumentation
    cnt_compute, cnt_total, cnt_stall, cnt_adv, cnt_cap : out unsigned(31 downto 0);
    mac_fire   : out std_logic_vector(0 to P*P-1);
    budget_a   : in unsigned(4 downto 0) := (others => '0');
    input_wait : out std_logic_vector(0 to 1);
    out_ready  : in std_logic := '1';
    out_group  : out acc_array_t(0 to LANES-1);
    readout_active : out std_logic;
    input_service : in std_logic := '1';
    input_accepted : out std_logic_vector(0 to 2*P-1);
    release_limit : out natural range 0 to N*N;
    capture_event, advance_event, bank_read_event : out std_logic
  );
end entity systolic_core;

architecture rtl of systolic_core is
  -- The PxP grid can only compute a PxP piece (tile) of the NxN result at a time,
  -- so the full multiply is done as NT x NT tiles, one after another.
  constant NT      : positive := N / P;          -- tiles per row/column of the result
  constant T_STEPS : positive := N + 2*P - 2;    -- boundary steps per tile (N to stream the data + 2P-2 to fill/drain the grid)

  -- Controller state machine:
  --   IDLE -> RUN (stream one tile through the grid) -> CAPTURE (save tile, clear grid)
  --        -> back to RUN for the next tile ... -> READOUT (send results out) -> DONE
  type state_t is (S_IDLE, S_RUN, S_CAPTURE, S_READOUT, S_DONE);
  signal state : state_t := S_IDLE;

  signal t      : unsigned(5 downto 0) := (others => '0');  -- current boundary step within the tile
  signal tr, tc : unsigned(3 downto 0) := (others => '0');  -- current tile row / tile column
  signal rd_idx : unsigned(8 downto 0) := (others => '0');  -- which result word is being read out

  signal readout, valid_i, accept_i, bank_read : std_logic;
  signal released, readable_words : natural range 0 to N*N := 0;
  signal grants : std_logic_vector(0 to 2*P-1);

  signal need_a_i, need_b_i : std_logic_vector(0 to P-1);  -- internal copies of a_need / b_need
  signal run, clr           : std_logic;                   -- state decoded into single-bit controls
  signal complete, stall    : std_logic;                   -- from the stager: step ready / waiting
  signal got                : std_logic_vector(0 to 2*P-1);
  signal a_grid, b_grid     : word_array_t(0 to P-1);      -- operands going from stager into the grid
  signal acc                : acc_2d_t(0 to P-1, 0 to P-1);  -- accumulators coming out of the grid
  signal fire               : bit_2d_t(0 to P-1, 0 to P-1);  -- MAC flags coming out of the grid

  -- Performance counters (only used when INSTR = true)
  signal c_compute, c_total, c_stall, c_adv, c_cap : unsigned(31 downto 0) := (others => '0');
begin
  -- Checked at elaboration (before simulation/synthesis): reject bad parameter choices.
  assert N mod P = 0 report "N must be divisible by P" severity failure;
  assert N <= 16 report "this RTL supports matrix orders up to 16" severity failure;

  assert P mod LANES = 0 and (LANES = 1 or BANKED_RESULTS or REGISTER_READY_VALID)
    report "result width must divide P; the legacy register interface is serial" severity failure;

  -- Decode the state machine into control signals.
  run <= '1' when state = S_RUN     else '0';  -- streaming operands
  clr <= '1' when state = S_CAPTURE else '0';  -- clear the grid after saving the tile

  -- Boundary word i of A (row i) is needed on step t when 0 <= t-i < N; same for B.
  gen_need : for i in 0 to P-1 generate
    need_a_i(i) <= '1' when run = '1' and to_integer(t) >= i and to_integer(t) < N + i else '0';
    need_b_i(i) <= '1' when run = '1' and to_integer(t) >= i and to_integer(t) < N + i else '0';
  end generate;

  -- Input stager: accepts operands (limited by budget) and says when the grid may advance.
  u_stager : entity work.input_stager
    generic map (P => P, SPLIT_INPUT => SPLIT_INPUT, RUNTIME_SPLIT => RUNTIME_SPLIT)
    port map (
      clk => clk, rst => rst, run => run, budget => budget,
      need_a => need_a_i, need_b => need_b_i,
      a_data => a_data, b_data => b_data,
      a_out => a_grid, b_out => b_grid,
      complete => complete, stall => stall, got => got,
      budget_a => budget_a, waiting => input_wait, service => input_service, accepted => grants);

  -- The PE grid. It advances only when the stager says the step is complete (en => complete).
  -- The "need" bits double as the valid bits: data is real exactly when it was needed.
  u_grid : entity work.systolic_array
    generic map (P => P)
    port map (
      clk => clk, rst => rst, clr => clr, en => complete,
      a_in => a_grid, a_v => need_a_i,
      b_in => b_grid, b_v => need_b_i,
      acc => acc, fire => fire);

  -- Tile controller / result capture / readout
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state  <= S_IDLE;
        t      <= (others => '0');
        tr     <= (others => '0');
        tc     <= (others => '0');
        rd_idx <= (others => '0');
        released <= 0;
      else
        if accept_i = '1' and to_integer(rd_idx) < N*N - LANES then
          rd_idx <= rd_idx + LANES;
        end if;
        case state is
          -- Wait for start; then begin at tile (0,0), step 0.
          when S_IDLE | S_DONE =>
            if start = '1' then
              state  <= S_RUN;
              t      <= (others => '0');
              tr     <= (others => '0');
              tc     <= (others => '0');
              rd_idx <= (others => '0');
              released <= 0;
            end if;

          -- Step through the tile. Only move to the next step when the stager is complete
          -- (otherwise stall). After the last step, go save the tile.
          when S_RUN =>
            if complete = '1' then
              if to_integer(t) = T_STEPS - 1 then
                state <= S_CAPTURE;
              else
                t <= t + 1;
              end if;
            end if;

          -- Copy this tile's accumulators into the right spot in the result matrix
          -- (clr is high this cycle, so the grid zeroes itself for the next tile).
          -- Then move to the next tile (left to right, then down), or readout if that was the last.
          when S_CAPTURE =>
            t <= (others => '0');
            if to_integer(tc) = NT - 1 then
              tc <= (others => '0');
              if EARLY_DRAIN or to_integer(tr) = NT - 1 then
                released <= (to_integer(tr) + 1)*P*N;
              end if;
              if to_integer(tr) = NT - 1 then
                tr    <= (others => '0');
                state <= S_READOUT;
              else
                tr    <= tr + 1;
                state <= S_RUN;
              end if;
            else
              tc    <= tc + 1;
              state <= S_RUN;
            end if;

          when S_READOUT =>
            if accept_i = '1' and to_integer(rd_idx) = N*N - LANES then
              state <= S_DONE;
            end if;
        end case;
      end if;
    end if;
  end process;

  readable_words <= released when EARLY_DRAIN else N*N;
  readout <= '1' when state = S_READOUT or
    (EARLY_DRAIN and (state = S_RUN or state = S_CAPTURE) and to_integer(rd_idx) < released) else '0';

  serial_registers : if not BANKED_RESULTS generate
    type result_t is array (0 to N*N-1) of acc_t;
    signal result : result_t;
  begin
    process (clk)
    begin
      if rising_edge(clk) then
        if rst = '0' and state = S_CAPTURE then
          for r in 0 to P-1 loop
            for c in 0 to P-1 loop
              result((to_integer(tr)*P + r)*N + to_integer(tc)*P + c) <= acc(r, c);
            end loop;
          end loop;
        end if;
      end if;
    end process;
    valid_i  <= readout;
    accept_i <= readout and out_ready when REGISTER_READY_VALID else readout;
    bank_read <= '0';
    lanes_out : for lane in 0 to LANES-1 generate
      out_group(lane) <= result(to_integer(rd_idx) + lane) when readout = '1' else (others => '0');
    end generate;
  end generate;

  banks : if BANKED_RESULTS generate
    result_store : entity work.result_banks
      generic map (P => P, N => N, LANES => LANES)
      port map (
        clk => clk, rst => rst, capture => clr, tile_row => tr, tile_col => tc,
        tile => acc, readout => readout, idx => rd_idx, ready => out_ready,
        valid => valid_i, data => out_group, read_limit => readable_words, read_event => bank_read);
    accept_i <= valid_i and out_ready;
  end generate;

  out_valid      <= valid_i;
  out_idx        <= rd_idx;
  out_data       <= out_group(0);
  readout_active <= readout;
  done           <= '1' when state = S_DONE else '0';

  step_t   <= t;
  tile_row <= tr;
  tile_col <= tc;
  input_accepted <= grants when INSTR else (others => '0');
  release_limit  <= released when INSTR else 0;
  capture_event  <= clr when INSTR else '0';
  advance_event  <= complete when INSTR else '0';
  bank_read_event <= bank_read when INSTR else '0';

  a_need   <= need_a_i;
  b_need   <= need_b_i;

  -- Instrumentation (generate-if: this hardware only exists when INSTR = true).
  gen_instr : if INSTR generate
    stage_got <= got;
    gen_fire_r : for r in 0 to P-1 generate
      gen_fire_c : for c in 0 to P-1 generate
        mac_fire(r*P + c) <= fire(r, c);
      end generate;
    end generate;

    process (clk)
    begin
      if rising_edge(clk) then
        if rst = '1' or ((state = S_IDLE or state = S_DONE) and start = '1') then
          c_compute <= (others => '0');
          c_total   <= (others => '0');
          c_stall   <= (others => '0');
          c_adv     <= (others => '0');
          c_cap     <= (others => '0');
        else
          -- c_compute: cycles in RUN + CAPTURE.  c_total: those plus READOUT.
          -- c_adv: cycles the grid advanced.  c_stall: cycles waiting on the stager.  c_cap: CAPTURE cycles.
          if state = S_RUN or state = S_CAPTURE then c_compute <= c_compute + 1; end if;
          if state = S_RUN or state = S_CAPTURE or state = S_READOUT then
            c_total <= c_total + 1;
          end if;
          if state = S_RUN and complete = '1' then c_adv <= c_adv + 1; end if;
          if stall = '1' then c_stall <= c_stall + 1; end if;
          if state = S_CAPTURE then c_cap <= c_cap + 1; end if;
        end if;
      end if;
    end process;
  end generate;

  -- With INSTR = false, tie debug outputs to 0 so synthesis removes the counters.
  gen_no_instr : if not INSTR generate
    stage_got <= (others => '0');
    mac_fire  <= (others => '0');
  end generate;

  cnt_compute <= c_compute;
  cnt_total   <= c_total;
  cnt_stall   <= c_stall;
  cnt_adv     <= c_adv;
  cnt_cap     <= c_cap;
end architecture rtl;
