/*
 * Program memory: 32 x 16-bit, flip-flops, one write port (host loader) and one
 * asynchronous read port (engine PC). See docs/isa.md §1 and docs/interfaces.md.
 *
 * The storage is deliberately NOT reset (docs/capabilities.md §6): contents are
 * undefined after power-up and the host must load a program. Only the 1-bit
 * prog_valid flag is reset, so the engine can refuse to start from never-written
 * memory without paying for a reset on 512 flops.
 *
 * Writes are only accepted while the engine is halted; the controller enforces that
 * by gating `we` (a write while running is refused there and reported as CMD_ERR).
 */

`default_nettype none

module prog_mem (
    input  wire        clk,
    input  wire        rst_n,
    // host write port (loader)
    input  wire        we,
    input  wire [4:0]  waddr,
    input  wire [15:0] wdata,
    // engine read port
    input  wire [4:0]  raddr,
    output wire [15:0] rdata,
    output reg         prog_valid
);

  reg [15:0] mem [0:31];

  always @(posedge clk) begin
    if (we) mem[waddr] <= wdata;
  end

  always @(posedge clk) begin
    if (!rst_n) prog_valid <= 1'b0;
    else if (we) prog_valid <= 1'b1;
  end

  assign rdata = mem[raddr];

endmodule
