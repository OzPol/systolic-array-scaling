library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.sys_pkg.all;

entity output_packer is
  generic (LANES, WORD_BITS, LINK_BITS, FIFO_BITS : positive);
  port (
    clk, clear : in std_logic;
    lane_valid, lane_last : in std_logic;
    lane_ready : out std_logic;
    lane_data : in acc_array_t(0 to LANES-1);
    link_ready : in std_logic;
    link_valid, link_last : out std_logic;
    link_data : out std_logic_vector(LINK_BITS-1 downto 0);
    link_payload : out natural range 0 to LINK_BITS;
    occupied_bits : out natural range 0 to FIFO_BITS
  );
end entity;

architecture rtl of output_packer is
  constant GROUP_BITS : positive := LANES*WORD_BITS;
  constant CAPACITY : positive := FIFO_BITS;
  signal buffer_q : unsigned(CAPACITY-1 downto 0) := (others => '0');
  signal used : natural range 0 to CAPACITY := 0;
  signal end_seen : std_logic := '0';
  signal taken, remaining : natural range 0 to CAPACITY;
  signal receive_ready : std_logic;
  signal group_data : unsigned(GROUP_BITS-1 downto 0);

  function gcd(a, b : positive) return positive is
  begin
    if a mod b = 0 then
      return b;
    end if;
    return gcd(b, a mod b);
  end function;
begin
  assert FIFO_BITS >= GROUP_BITS + LINK_BITS - gcd(GROUP_BITS, LINK_BITS)
    report "FIFO cannot absorb an input group behind a partial link beat" severity failure;
  assert WORD_BITS >= ACC_W report "packer cannot truncate accumulators" severity failure;
  pack_lanes : for i in 0 to LANES-1 generate
    group_data((i+1)*WORD_BITS-1 downto i*WORD_BITS) <= unsigned(resize(lane_data(i), WORD_BITS));
  end generate;

  process (all)
    variable beat_bits, pending_bits, consumed : natural;
    variable can_send : boolean;
  begin
    beat_bits := minimum(used, LINK_BITS);
    can_send := used >= LINK_BITS or (end_seen = '1' and used > 0);
    consumed := 0;
    if can_send and link_ready = '1' then
      consumed := beat_bits;
    end if;
    pending_bits := used - consumed;
    taken <= consumed;
    remaining <= pending_bits;
    receive_ready <= '1' when end_seen = '0' and pending_bits <= CAPACITY-GROUP_BITS else '0';
    link_valid <= '1' when can_send else '0';
    link_last <= '1' when can_send and end_seen = '1' and used <= LINK_BITS else '0';
    link_payload <= beat_bits when can_send else 0;
  end process;

  lane_ready <= receive_ready;
  -- The unused high bits stay zero after every append and removal.
  link_data <= std_logic_vector(buffer_q(LINK_BITS-1 downto 0));
  occupied_bits <= used;

  process (clk)
    variable next_bits : unsigned(CAPACITY-1 downto 0);
  begin
    if rising_edge(clk) then
      if clear = '1' then
        buffer_q <= (others => '0');
        used <= 0;
        end_seen <= '0';
      else
        next_bits := buffer_q;
        if taken /= 0 then
          next_bits := shift_right(next_bits, LINK_BITS);
        end if;
        if lane_valid = '1' and receive_ready = '1' then
          next_bits := next_bits or shift_left(resize(group_data, CAPACITY), remaining);
          used <= remaining + GROUP_BITS;
          end_seen <= lane_last;
        else
          used <= remaining;
        end if;
        buffer_q <= next_bits;
      end if;
    end if;
  end process;
end architecture;
