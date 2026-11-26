-- One synchronous bank per local tile row. A write captures a packed row in each
-- bank. A read fetches one packed row, which supplies one or more output beats.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.sys_pkg.all;

entity result_banks is
  generic (P, N, LANES : positive);
  port (
    clk, rst, capture : in std_logic;
    tile_row, tile_col : in unsigned(3 downto 0);
    tile : in acc_2d_t(0 to P-1, 0 to P-1);
    readout : in std_logic;
    idx : in unsigned(8 downto 0);
    ready : in std_logic;
    valid : out std_logic;
    data : out acc_array_t(0 to LANES-1);
    read_limit : in natural range 0 to N*N := N*N;
    read_event : out std_logic
  );
end entity;

architecture rtl of result_banks is
  constant NT : positive := N / P;
  subtype row_t is std_logic_vector(P*ACC_W-1 downto 0);
  type rows_t is array (0 to P-1) of row_t;
  signal packed : rows_t;
  signal selected_row : row_t;
  signal unpacked : acc_array_t(0 to P-1);
  signal column_group : natural range 0 to P/LANES-1;
  signal write_addr, read_addr : natural range 0 to NT*NT-1 := 0;
  signal read_bank, active_bank : natural range 0 to P-1 := 0;
  signal fetch, filled, end_of_row : std_logic := '0';
begin
  write_addr <= to_integer(tile_row)*NT + to_integer(tile_col);
  valid <= readout and filled;
  read_event <= fetch;
  end_of_row <= '1' when filled = '1' and ready = '1' and
    (to_integer(idx) + LANES) mod P = 0 else '0';

  process (all)
    variable next_slot : natural;
  begin
    next_slot := to_integer(idx);
    fetch <= '0';
    if readout = '1' then
      if filled = '0' then
        fetch <= '1';
      elsif end_of_row = '1' and next_slot + LANES < read_limit then
        next_slot := next_slot + LANES;
        fetch <= '1';
      end if;
    end if;
    read_addr <= (next_slot / N / P)*NT + (next_slot mod N)/P;
    read_bank <= (next_slot/N) mod P;
  end process;

  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' or readout = '0' then
        filled <= '0';
      elsif fetch = '1' then
        filled <= '1';
        active_bank <= read_bank;
      elsif end_of_row = '1' then
        filled <= '0';
      end if;
    end if;
  end process;

  bank_rows : for r in 0 to P-1 generate
    type memory_t is array (0 to NT*NT-1) of row_t;
    signal memory : memory_t;
    signal capture_row : row_t;
    attribute ram_style : string;
    attribute ram_style of memory : signal is "block";
  begin
    pack_cols : for c in 0 to P-1 generate
      capture_row((c+1)*ACC_W-1 downto c*ACC_W) <= std_logic_vector(tile(r, c));
    end generate;
    process (clk)
    begin
      if rising_edge(clk) then
        if capture = '1' and rst = '0' then
          memory(write_addr) <= capture_row;
        end if;
        if fetch = '1' and read_bank = r then
          packed(r) <= memory(read_addr);
        end if;
      end if;
    end process;
  end generate;

  selected_row <= packed(active_bank);
  column_group <= (to_integer(idx) mod P) / LANES;
  unpack_cols : for c in 0 to P-1 generate
    unpacked(c) <= signed(selected_row((c+1)*ACC_W-1 downto c*ACC_W));
  end generate;
  emit_lanes : for lane in 0 to LANES-1 generate
    data(lane) <= unpacked(column_group*LANES + lane) when valid = '1' else (others => '0');
  end generate;
end architecture;
