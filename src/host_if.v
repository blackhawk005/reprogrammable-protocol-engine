/*
 * Host SPI target (docs/interfaces.md), mode 0, MSB first.
 *
 * SCLK is not a clock here: SCLK, MOSI and CS_N pass through 2-flop synchronizers
 * and their edges are detected in the system clock domain. Every register the host
 * writes therefore lives in one clock domain.
 *
 * MISO: on CS_N falling the STATUS byte is loaded; on each SCLK falling edge the
 * shift register moves one bit, or, at a byte boundary, loads the byte prepared one
 * clock after the previous byte completed.
 */

`default_nettype none

module host_if (
    input  wire        clk,
    input  wire        rst_n,
    // pads
    input  wire        sclk_pad,
    input  wire        mosi_pad,
    input  wire        csn_pad,
    output wire        miso,
    // engine status
    input  wire [2:0]  eng_state,
    input  wire        running,
    input  wire        prog_valid,
    input  wire        flag,
    input  wire        rx_ovf,
    input  wire [4:0]  pc,
    input  wire [7:0]  x,
    input  wire [7:0]  y,
    input  wire [7:0]  isr,
    input  wire [7:0]  osr,
    input  wire [7:0]  out_r,
    input  wire [7:0]  oe_r,
    // program memory
    output wire        pm_we,
    output reg  [4:0]  pm_addr,
    output wire [15:0] pm_wdata,
    input  wire [15:0] pm_rdata,
    // configuration (kept across SOFT_RESET)
    output reg  [15:0] div,
    output reg  [2:0]  side_pin,
    output reg  [2:0]  jmp_pin,
    output reg         in_right,
    output reg         out_right,
    output reg  [7:0]  od_mask,
    // control pulses
    output wire        start,
    output wire        halt_req,
    output wire        soft_rst,
    output wire        clr_err,
    // FIFOs
    output wire        tx_push,
    output wire [7:0]  tx_wdata,
    input  wire        tx_full,
    input  wire [3:0]  tx_count,
    output wire        rx_pop,
    input  wire [7:0]  rx_rdata,
    input  wire        rx_empty,
    input  wire [3:0]  rx_count,
    output reg         cmd_err
);

  localparam [7:0] C_STATUS = 8'h00, C_WPROG = 8'h01, C_WCFG = 8'h02, C_START = 8'h03,
                   C_HALT = 8'h04, C_SRST = 8'h05, C_CLR = 8'h06, C_RPROG = 8'h07,
                   C_DEBUG = 8'h08, C_TXW = 8'h10, C_RXR = 8'h20, C_IGNORE = 8'hFF;
  localparam [2:0] S_PROG = 3'd2, S_ILLEGAL = 3'd3;

  // ---------------------------------------------------------------- pad sync
  reg [2:0] sclk_s, csn_s;
  reg [1:0] mosi_s;
  always @(posedge clk) begin
    if (!rst_n) begin
      sclk_s <= 3'b000;
      csn_s  <= 3'b111;
      mosi_s <= 2'b00;
    end else begin
      sclk_s <= {sclk_s[1:0], sclk_pad};
      csn_s  <= {csn_s[1:0], csn_pad};
      mosi_s <= {mosi_s[0], mosi_pad};
    end
  end
  wire sel      = ~csn_s[1];
  wire cs_fall  = ~csn_s[1] & csn_s[2];
  wire sck_rise = sel & sclk_s[1] & ~sclk_s[2];
  wire sck_fall = sel & ~sclk_s[1] & sclk_s[2];
  wire mosi_bit = mosi_s[1];

  // ---------------------------------------------------------------- framing
  reg [2:0] bitcnt;
  reg [6:0] rx_sh;
  reg [3:0] bidx;          // index of the byte in progress (0 = command), saturates
  reg [7:0] cmd;
  reg       hl;            // WRITE_PROG / READ_PROG: 0 = next byte is hi, 1 = lo
  reg [7:0] hi_byte;
  reg       prep;          // one clock after a byte completed: prepare the next MISO byte
  reg [7:0] nxt;
  reg       nxt_fifo, cur_fifo;
  reg [7:0] miso_sh;

  wire       byte_done = sck_rise & (bitcnt == 3'd7);
  wire [7:0] rx_byte   = {rx_sh, mosi_bit};
  wire       is_cmd    = (bidx == 4'd0);
  wire       halted    = ~running;

  // command-byte legality
  wire cmd_known = (rx_byte == C_STATUS) | (rx_byte == C_WPROG) | (rx_byte == C_WCFG) |
                   (rx_byte == C_START) | (rx_byte == C_HALT) | (rx_byte == C_SRST) |
                   (rx_byte == C_CLR) | (rx_byte == C_RPROG) | (rx_byte == C_DEBUG) |
                   (rx_byte == C_TXW) | (rx_byte == C_RXR);
  wire cmd_needs_halt = (rx_byte == C_WPROG) | (rx_byte == C_WCFG) | (rx_byte == C_RPROG);
  wire cmd_ok = cmd_known & ~(cmd_needs_halt & ~halted) &
                ~((rx_byte == C_START) & ~(halted & prog_valid));

  wire cmd_now = byte_done & is_cmd;
  wire arg_now = byte_done & ~is_cmd;

  assign start    = cmd_now & (rx_byte == C_START) & cmd_ok;
  assign halt_req = cmd_now & (rx_byte == C_HALT);
  assign soft_rst = cmd_now & (rx_byte == C_SRST);
  assign clr_err  = cmd_now & (rx_byte == C_CLR);

  assign tx_push  = arg_now & (cmd == C_TXW) & ~tx_full;
  assign tx_wdata = rx_byte;

  assign pm_we    = arg_now & (cmd == C_WPROG) & (bidx != 4'd1) & hl;
  assign pm_wdata = {hi_byte, rx_byte};

  // RX_READ pops a byte only once the host has clocked it out: at the first rising
  // edge of the byte that carried it.
  assign rx_pop   = sck_rise & (bitcnt == 3'd0) & cur_fifo;

  wire [7:0] status_byte = {running, prog_valid, flag, rx_ovf, cmd_err,
                            eng_state == S_ILLEGAL, eng_state == S_PROG, ~rx_empty};
  wire [7:0] fifo_byte   = {4'd8 - tx_count, rx_count};

  assign miso = miso_sh[7];

  always @(posedge clk) begin
    if (!rst_n) begin
      bitcnt <= 3'd0; rx_sh <= 7'd0; bidx <= 4'd0; cmd <= C_IGNORE; hl <= 1'b0;
      hi_byte <= 8'd0; prep <= 1'b0; nxt <= 8'd0; nxt_fifo <= 1'b0; cur_fifo <= 1'b0;
      miso_sh <= 8'd0; pm_addr <= 5'd0; cmd_err <= 1'b0;
      div <= 16'd1; side_pin <= 3'd0; jmp_pin <= 3'd0; in_right <= 1'b1; out_right <= 1'b1;
      od_mask <= 8'd0;
    end else begin
      prep <= byte_done;

      if (!sel) begin
        bitcnt <= 3'd0;
        bidx <= 4'd0;
        cur_fifo <= 1'b0;
        miso_sh <= 8'd0;
      end else begin
        if (cs_fall) begin
          miso_sh <= status_byte;
          cur_fifo <= 1'b0;
        end
        if (sck_rise) begin
          bitcnt <= bitcnt + 3'd1;
          rx_sh <= {rx_sh[5:0], mosi_bit};
          if (bitcnt == 3'd0) cur_fifo <= 1'b0;
        end
        if (sck_fall) begin
          if (bitcnt == 3'd0) begin
            miso_sh <= nxt;
            cur_fifo <= nxt_fifo;
          end else begin
            miso_sh <= {miso_sh[6:0], 1'b0};
          end
        end
      end

      // ---- byte processing
      if (cmd_now) begin
        bidx <= 4'd1;
        cmd <= cmd_ok ? rx_byte : C_IGNORE;
        hl <= 1'b0;
        if (!cmd_ok) cmd_err <= 1'b1;
      end else if (arg_now) begin
        if (bidx != 4'd15) bidx <= bidx + 4'd1;
        case (cmd)
          C_WPROG, C_RPROG: begin
            if (bidx == 4'd1) begin
              pm_addr <= rx_byte[4:0];
              hl <= 1'b0;
            end else begin
              if (!hl) hi_byte <= rx_byte;
              else pm_addr <= pm_addr + 5'd1;
              hl <= ~hl;
            end
          end
          C_WCFG: begin
            case (bidx)
              4'd1: div[15:8] <= rx_byte;
              4'd2: div[7:0] <= rx_byte;
              4'd3: begin
                side_pin <= rx_byte[7:5];
                jmp_pin <= rx_byte[4:2];
                in_right <= rx_byte[1];
                out_right <= rx_byte[0];
              end
              4'd4: od_mask <= rx_byte;
              default: ;
            endcase
          end
          C_TXW: if (tx_full) cmd_err <= 1'b1;
          default: ;
        endcase
      end

      // ---- prepare the next MISO byte (state above has settled by now)
      if (prep) begin
        nxt_fifo <= 1'b0;
        nxt <= 8'd0;
        case (cmd)
          C_STATUS: if (bidx == 4'd1) nxt <= fifo_byte;
          C_RPROG:  if (bidx >= 4'd2) nxt <= hl ? pm_rdata[7:0] : pm_rdata[15:8];
          C_DEBUG: begin
            case (bidx)
              4'd1: nxt <= {5'd0, eng_state};
              4'd2: nxt <= {3'd0, pc};
              4'd3: nxt <= x;
              4'd4: nxt <= y;
              4'd5: nxt <= isr;
              4'd6: nxt <= osr;
              4'd7: nxt <= out_r;
              4'd8: nxt <= oe_r;
              default: nxt <= 8'd0;
            endcase
          end
          C_RXR: if (!rx_empty) begin
            nxt <= rx_rdata;
            nxt_fifo <= 1'b1;
          end
          default: ;
        endcase
      end

      // ---- sticky error clear / soft reset (after any set above)
      if (clr_err | soft_rst) cmd_err <= 1'b0;
    end
  end

`ifdef FORMAL
  // A frame that may touch program memory or configuration can only exist while the
  // engine is halted: START needs a new command byte, which replaces cmd.
  reg f_reset_seen = 1'b0;
  always @(posedge clk) if (!rst_n) f_reset_seen <= 1'b1;
  always @(*) if (f_reset_seen) begin
    if (cmd == C_WPROG || cmd == C_WCFG || cmd == C_RPROG) assert (!running);
    assert (bidx <= 4'd15);
  end
`endif

endmodule
