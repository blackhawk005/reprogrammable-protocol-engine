/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Reprogrammable protocol engine: one programmable engine that runs UART, SPI or
 * I2C as a loaded program. docs/capabilities.md (what it promises), docs/isa.md
 * (instruction set), docs/interfaces.md (host SPI).
 *
 * Pins:
 *   ui_in[0]  host SCLK      uo_out[0]  host MISO
 *   ui_in[1]  host MOSI      uo_out[1]  RUNNING
 *   ui_in[2]  host CS_N      uo_out[2]  FLAG
 *                            uo_out[3]  RX_READY
 *                            uo_out[4]  ERROR (RX_OVF | CMD_ERR | ILLEGAL)
 *   uio[7:0]  engine pins P0-P7, each with its own output enable
 */

`default_nettype none

// The template fixes the file name (project.v); only this check is waived.
/* verilator lint_off DECLFILENAME */
module tt_um_sds_protocol_engine (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // ---------------------------------------------------------------- wires
  wire        start, halt_req, soft_rst, clr_err;
  wire        pm_we;
  wire [4:0]  pm_addr, pc;
  wire [15:0] pm_wdata, pm_rdata;
  wire        prog_valid;
  wire [15:0] div;
  wire [2:0]  side_pin, jmp_pin;
  wire        in_right, out_right;
  wire [7:0]  od_mask;
  wire        tx_push, tx_pop, tx_empty, tx_full;
  wire [7:0]  tx_wdata, tx_rdata;
  wire [3:0]  tx_count;
  wire        rx_push, rx_pop, rx_empty, rx_full;
  wire [7:0]  rx_wdata, rx_rdata;
  wire [3:0]  rx_count;
  wire [7:0]  x, y, isr, osr, out_r, oe_r;
  wire        flag, rx_ovf, running, cmd_err, miso;
  wire [2:0]  eng_state;

  // ---------------------------------------------------------------- engine pin sync
  // 2-flop synchronizer: an instruction committing at edge E sees the pad at E-2.
  reg [7:0] pin_s1, pin_s2;
  always @(posedge clk) begin
    if (!rst_n || soft_rst) begin
      pin_s1 <= 8'd0;
      pin_s2 <= 8'd0;
    end else begin
      pin_s1 <= uio_in;
      pin_s2 <= pin_s1;
    end
  end

  // ---------------------------------------------------------------- blocks
  host_if u_host (
      .clk(clk), .rst_n(rst_n),
      .sclk_pad(ui_in[0]), .mosi_pad(ui_in[1]), .csn_pad(ui_in[2]), .miso(miso),
      .eng_state(eng_state), .running(running), .prog_valid(prog_valid), .flag(flag),
      .rx_ovf(rx_ovf), .pc(pc), .x(x), .y(y), .isr(isr), .osr(osr), .out_r(out_r), .oe_r(oe_r),
      .pm_we(pm_we), .pm_addr(pm_addr), .pm_wdata(pm_wdata), .pm_rdata(pm_rdata),
      .div(div), .side_pin(side_pin), .jmp_pin(jmp_pin), .in_right(in_right),
      .out_right(out_right), .od_mask(od_mask),
      .start(start), .halt_req(halt_req), .soft_rst(soft_rst), .clr_err(clr_err),
      .tx_push(tx_push), .tx_wdata(tx_wdata), .tx_full(tx_full), .tx_count(tx_count),
      .rx_pop(rx_pop), .rx_rdata(rx_rdata), .rx_empty(rx_empty), .rx_count(rx_count),
      .cmd_err(cmd_err)
  );

  prog_mem u_mem (
      .clk(clk), .rst_n(rst_n),
      .we(pm_we), .waddr(pm_addr), .wdata(pm_wdata),
      .raddr(running ? pc : pm_addr), .rdata(pm_rdata),
      .prog_valid(prog_valid)
  );

  fifo u_txf (
      .clk(clk), .clr(!rst_n || soft_rst),
      .push(tx_push), .wdata(tx_wdata), .pop(tx_pop), .rdata(tx_rdata),
      .empty(tx_empty), .full(tx_full), .count(tx_count)
  );

  fifo u_rxf (
      .clk(clk), .clr(!rst_n || soft_rst),
      .push(rx_push), .wdata(rx_wdata), .pop(rx_pop), .rdata(rx_rdata),
      .empty(rx_empty), .full(rx_full), .count(rx_count)
  );

  engine u_eng (
      .clk(clk), .rst_n(rst_n), .soft_rst(soft_rst),
      .start(start), .halt_req(halt_req), .clr_err(clr_err),
      .instr(pm_rdata), .pc(pc),
      .div(div), .side_pin(side_pin), .jmp_pin(jmp_pin), .in_right(in_right), .out_right(out_right),
      .pins(pin_s2),
      .tx_empty(tx_empty), .tx_data(tx_rdata), .tx_pop(tx_pop),
      .rx_full(rx_full), .rx_push(rx_push), .rx_data(rx_wdata),
      .x(x), .y(y), .isr(isr), .osr(osr), .out_r(out_r), .oe_r(oe_r),
      .flag(flag), .rx_ovf(rx_ovf), .state(eng_state), .running(running)
  );

  // ---------------------------------------------------------------- pads
  // Open-drain pins (OD_MASK = 1): writing 1 releases the wire, writing 0 pulls low.
  assign uio_oe  = (oe_r & ~od_mask) | (oe_r & ~out_r & od_mask);
  assign uio_out = out_r & ~od_mask;

  assign uo_out = {3'b000, rx_ovf | cmd_err | (eng_state == 3'd3), ~rx_empty, flag, running, miso};

  wire _unused = &{ena, ui_in[7:3], 1'b0};

`ifdef FORMAL
  // Safety properties checked with yosys-smtbmc (formal/run.sh). Not synthesized.
  reg f_init = 1'b1;
  reg f_past = 1'b0;
  reg f_reset_seen = 1'b0;                       // state is meaningful only after a reset
  always @(posedge clk) begin
    f_init <= 1'b0;
    f_past <= 1'b1;
    if (!rst_n) f_reset_seen <= 1'b1;
  end
  always @(*) if (f_init) assume (!rst_n);       // bounded runs start in reset

  always @(*) if (f_reset_seen) begin
    assert (eng_state <= 3'd4);
    // no execution from never-written program memory
    assert (!running || prog_valid);
    // program memory is only written while the engine is halted
    assert (!pm_we || !running);
  end
  always @(posedge clk) begin
    // every engine pin is released in the cycle after reset
    if (f_past && !$past(rst_n)) assert (uio_oe == 8'd0 && !running);
  end
  // vacuity checks (shallow): a command byte is received and decoded
  always @(*) begin
    cover (f_reset_seen && clr_err);            // CLEAR_ERR byte arrived over SPI
  end
`endif

endmodule
/* verilator lint_on DECLFILENAME */
