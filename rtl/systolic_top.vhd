-- Original serial output-stationary interface used by the archived study.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.sys_pkg.all;

entity systolic_top is
  generic (
    P     : positive := 2;
    N     : positive := 8;
    INSTR : boolean  := true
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
    -- serial readout
    out_valid  : out std_logic;
    out_idx    : out unsigned(8 downto 0);
    out_data   : out acc_t;
    done       : out std_logic;
    -- instrumentation
    cnt_compute, cnt_total, cnt_stall, cnt_adv, cnt_cap : out unsigned(31 downto 0);
    mac_fire   : out std_logic_vector(0 to P*P-1)
  );
end entity systolic_top;

architecture rtl of systolic_top is
begin
  core : entity work.systolic_core
    generic map (P => P, N => N, INSTR => INSTR)
    port map (
      clk => clk, rst => rst, start => start, budget => budget,
      step_t => step_t, tile_row => tile_row, tile_col => tile_col,
      a_need => a_need, b_need => b_need, stage_got => stage_got,
      a_data => a_data, b_data => b_data,
      out_valid => out_valid, out_idx => out_idx, out_data => out_data, done => done,
      cnt_compute => cnt_compute, cnt_total => cnt_total, cnt_stall => cnt_stall,
      cnt_adv => cnt_adv, cnt_cap => cnt_cap, mac_fire => mac_fire,
      input_wait => open, out_group => open, readout_active => open);
end architecture rtl;
