library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.sys_pkg.all;

entity systolic_stream_top is
  generic (
    P, N, LANES, WORD_BITS, LINK_BITS, FIFO_BITS : positive;
    BANKED_RESULTS, EARLY_DRAIN : boolean;
    INSTR : boolean := true
  );
  port (
    clk, rst, start : in std_logic;
    budget, budget_a : in unsigned(4 downto 0);
    input_service : in std_logic;
    step_t : out unsigned(5 downto 0);
    tile_row, tile_col : out unsigned(3 downto 0);
    a_need, b_need : out std_logic_vector(0 to P-1);
    a_data, b_data : in word_array_t(0 to P-1);
    stage_got, input_accepted : out std_logic_vector(0 to 2*P-1);
    input_wait : out std_logic_vector(0 to 1);
    link_ready : in std_logic;
    link_valid, link_last : out std_logic;
    link_data : out std_logic_vector(LINK_BITS-1 downto 0);
    link_payload : out natural range 0 to LINK_BITS;
    release_limit : out natural range 0 to N*N;
    capture_event, advance_event, bank_read_event : out std_logic;
    mac_fire : out std_logic_vector(0 to P*P-1);
    reader_active, lane_valid, lane_ready : out std_logic;
    occupied_bits : out natural range 0 to FIFO_BITS;
    cnt_compute : out unsigned(31 downto 0)
  );
end entity;

architecture rtl of systolic_stream_top is
  signal lane_data : acc_array_t(0 to LANES-1);
  signal lane_index : unsigned(8 downto 0);
  signal lane_last : std_logic;
  signal occupancy : natural range 0 to FIFO_BITS;
begin
  lane_last <= '1' when to_integer(lane_index) = N*N-LANES else '0';
  occupied_bits <= occupancy when INSTR else 0;

  core : entity work.systolic_core
    generic map (P => P, N => N, INSTR => INSTR, BANKED_RESULTS => BANKED_RESULTS,
                 LANES => LANES, RUNTIME_SPLIT => true, EARLY_DRAIN => EARLY_DRAIN,
                 REGISTER_READY_VALID => true)
    port map (
      clk => clk, rst => rst, start => start, budget => budget, budget_a => budget_a,
      input_service => input_service, step_t => step_t, tile_row => tile_row, tile_col => tile_col,
      a_need => a_need, b_need => b_need, stage_got => stage_got, a_data => a_data, b_data => b_data,
      input_accepted => input_accepted, input_wait => input_wait,
      out_valid => lane_valid, out_ready => lane_ready, out_group => lane_data, out_idx => lane_index,
      out_data => open, done => open, cnt_compute => cnt_compute, cnt_total => open,
      cnt_stall => open, cnt_adv => open, cnt_cap => open, mac_fire => mac_fire,
      readout_active => reader_active, release_limit => release_limit, capture_event => capture_event,
      advance_event => advance_event, bank_read_event => bank_read_event);

  packer : entity work.output_packer
    generic map (LANES, WORD_BITS, LINK_BITS, FIFO_BITS)
    port map (
      clk => clk, clear => rst or start,
      lane_valid => lane_valid, lane_last => lane_last, lane_ready => lane_ready, lane_data => lane_data,
      link_ready => link_ready, link_valid => link_valid, link_last => link_last,
      link_data => link_data, link_payload => link_payload, occupied_bits => occupancy);
end architecture;
