/*
 * Protocol engine core: executes ISA v1 (docs/isa.md). This is a direct translation
 * of the ISS step function (model/iss.py, Engine._step/_execute); the cocotb tests
 * run both in lockstep and compare the architectural state on every clock edge.
 *
 * pins: engine inputs after the 2-flop synchronizer (instruction sees pad at E-2).
 * Program memory is read asynchronously at `pc`.
 */

`default_nettype none

module engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        soft_rst,
    // host control (single-cycle pulses; the host interface checks legality)
    input  wire        start,
    input  wire        halt_req,
    input  wire        clr_err,
    // program memory
    input  wire [15:0] instr,
    output reg  [4:0]  pc,
    // configuration
    input  wire [15:0] div,
    input  wire [2:0]  side_pin,
    input  wire [2:0]  jmp_pin,
    input  wire        in_right,
    input  wire        out_right,
    // synchronized engine pins
    input  wire [7:0]  pins,
    // TX FIFO (host -> engine)
    input  wire        tx_empty,
    input  wire [7:0]  tx_data,
    output wire        tx_pop,
    // RX FIFO (engine -> host)
    input  wire        rx_full,
    output wire        rx_push,
    output wire [7:0]  rx_data,
    // architectural state
    output reg  [7:0]  x,
    output reg  [7:0]  y,
    output reg  [7:0]  isr,
    output reg  [7:0]  osr,
    output reg  [7:0]  out_r,
    output reg  [7:0]  oe_r,
    output reg         flag,
    output reg         rx_ovf,
    output reg  [2:0]  state,
    output wire        running
);

  // state / halt cause, as READ_DEBUG reports it
  localparam [2:0] S_RESET = 3'd0, S_HOST = 3'd1, S_PROG = 3'd2, S_ILLEGAL = 3'd3, S_RUN = 3'd4;

  reg [15:0] divcnt;
  reg [2:0]  dly;
  reg        stalled;

  assign running = (state == S_RUN);

  wire        tick   = (divcnt == 16'd0);
  wire [15:0] div_m1 = (div == 16'd0) ? 16'd0 : div - 16'd1;
  wire [15:0] divcnt_next = tick ? div_m1 : divcnt - 16'd1;

  // ---------------------------------------------------------------- decode
  wire [2:0] op     = instr[15:13];
  wire [1:0] side   = instr[12:11];
  wire [2:0] dfield = instr[10:8];
  wire [7:0] opd    = instr[7:0];

  wire [2:0] base   = opd[5:3];
  wire [3:0] count  = (opd[2:0] == 3'd0) ? 4'd8 : {1'b0, opd[2:0]};
  wire [7:0] cmask  = (count == 4'd8) ? 8'hFF : ((8'd1 << count) - 8'd1);
  wire [3:0] count_c = 4'd8 - count;   // 0..7

  // rotate within 8 bits (n = 0..7); shifting an 8-bit value by 8 gives 0
  function [7:0] rotl8(input [7:0] v, input [2:0] n);
    rotl8 = (v << n) | (v >> (4'd8 - {1'b0, n}));
  endfunction

  function [7:0] rotr8(input [7:0] v, input [2:0] n);
    rotr8 = (v >> n) | (v << (4'd8 - {1'b0, n}));
  endfunction

  function [7:0] rev8(input [7:0] v);
    integer i;
    begin
      for (i = 0; i < 8; i = i + 1) rev8[i] = v[7-i];
    end
  endfunction

  // ---------------------------------------------------------------- execute
  reg       ok, is_halt, is_illegal, do_pop, do_push;
  reg [4:0] npc;
  reg [7:0] x_n, y_n, isr_n, osr_n, out_n, oe_n;
  reg       flag_n, ovf_n;

  reg [7:0] data, src, spread, smask;
  reg       take;

  always @(*) begin
    ok = 1'b1;
    is_halt = 1'b0;
    is_illegal = 1'b0;
    do_pop = 1'b0;
    do_push = 1'b0;
    npc = pc + 5'd1;
    x_n = x; y_n = y; isr_n = isr; osr_n = osr; out_n = out_r; oe_n = oe_r;
    flag_n = flag; ovf_n = rx_ovf;
    data = 8'd0; src = 8'd0; spread = 8'd0; smask = 8'd0; take = 1'b0;

    case (op)
      3'b000: begin  // JMP
        case (opd[7:5])
          3'b000: take = 1'b1;
          3'b001: take = (x == 8'd0);
          3'b010: begin take = (x != 8'd0); x_n = x - 8'd1; end
          3'b011: take = (y == 8'd0);
          3'b100: begin take = (y != 8'd0); y_n = y - 8'd1; end
          3'b101: take = (x != y);
          3'b110: take = pins[jmp_pin];
          default: take = ~pins[jmp_pin];
        endcase
        if (take) npc = opd[4:0];
      end

      3'b001: ok = (pins[opd[2:0]] == opd[7]);  // WAIT

      3'b010: begin  // IN
        case (opd[7:6])
          2'b00: data = rotr8(pins, base) & cmask;
          2'b01: data = x & cmask;
          2'b10: data = y & cmask;
          default: data = 8'd0;
        endcase
        if (in_right) isr_n = (data << count_c) | (isr >> count);
        else          isr_n = (isr << count) | data;
      end

      3'b011: begin  // OUT
        if (out_right) begin
          data  = osr & cmask;
          osr_n = osr >> count;
        end else begin
          data  = osr >> count_c;
          osr_n = osr << count;
        end
        spread = rotl8(data, base);
        smask  = rotl8(cmask, base);
        case (opd[7:6])
          2'b00: out_n = (out_r & ~smask) | (spread & smask);
          2'b01: oe_n  = (oe_r & ~smask) | (spread & smask);
          2'b10: x_n = data;
          default: y_n = data;
        endcase
      end

      3'b100: begin  // PUSH / PULL
        if (opd[7]) begin
          ok = ~tx_empty;
          osr_n = tx_data;
          do_pop = ~tx_empty;
        end else if (rx_full) begin
          ok = ~opd[6];             // blocking push stalls
          if (!opd[6]) begin ovf_n = 1'b1; isr_n = 8'd0; end
        end else begin
          do_push = 1'b1;
          isr_n = 8'd0;
        end
      end

      3'b101: begin  // MOV
        if (opd[7:6] == 2'b11 || opd[2:1] == 2'b11 || opd[4:3] == 2'b11) begin
          is_illegal = 1'b1;
        end else begin
          case (opd[2:0])
            3'd0: src = x;
            3'd1: src = y;
            3'd2: src = isr;
            3'd3: src = osr;
            3'd4: src = pins;
            default: src = 8'd0;
          endcase
          if (opd[4:3] == 2'b01) src = ~src;
          else if (opd[4:3] == 2'b10) src = rev8(src);
          case (opd[7:5])
            3'd0: x_n = src;
            3'd1: y_n = src;
            3'd2: isr_n = src;
            3'd3: osr_n = src;
            3'd4: out_n = src;
            default: oe_n = src;
          endcase
        end
      end

      3'b110: begin  // SET
        case (opd[7:6])
          2'b00: x_n = {2'b00, opd[5:0]};
          2'b01: y_n = {2'b00, opd[5:0]};
          2'b10: out_n[opd[5:3]] = opd[0];
          default: oe_n[opd[5:3]] = opd[0];
        endcase
      end

      default: begin  // SYS
        case (opd)
          8'h00: ;
          8'h01: is_halt = 1'b1;
          8'h02: flag_n = 1'b0;
          8'h03: flag_n = 1'b1;
          default: is_illegal = 1'b1;
        endcase
      end
    endcase
  end

  // An instruction is attempted on a tick, or on every clock while stalled.
  wire attempt = running & ~start & ~halt_req & ~soft_rst & (dly == 3'd0) & (tick | stalled)
                 & ~is_halt & ~is_illegal;

  assign tx_pop  = attempt & do_pop;
  assign rx_push = attempt & do_push;
  assign rx_data = isr;

  // side-set: on every attempt, after (and over) the instruction's own pin write
  wire [7:0] out_pre  = ok ? out_n : out_r;
  wire [7:0] out_side = side[1] ? ((out_pre & ~(8'd1 << side_pin)) | ({7'd0, side[0]} << side_pin))
                                : out_pre;

  // ---------------------------------------------------------------- state
  always @(posedge clk) begin
    if (!rst_n || soft_rst) begin
      pc <= 5'd0;
      x <= 8'd0; y <= 8'd0; isr <= 8'd0; osr <= 8'd0;
      out_r <= 8'd0; oe_r <= 8'd0;
      flag <= 1'b0; rx_ovf <= 1'b0;
      state <= S_RESET;
      divcnt <= 16'd0; dly <= 3'd0; stalled <= 1'b0;
    end else begin
      if (start) begin
        pc <= 5'd0;
        divcnt <= 16'd0; dly <= 3'd0; stalled <= 1'b0;
        state <= S_RUN;
      end else if (halt_req) begin
        if (running) state <= S_HOST;
      end else if (running) begin
        if (dly != 3'd0) begin
          if (tick) dly <= dly - 3'd1;
          divcnt <= divcnt_next;
        end else if (tick || stalled) begin
          if (is_halt) begin
            state <= S_PROG;
          end else if (is_illegal) begin
            state <= S_ILLEGAL;
          end else begin
            out_r <= out_side;
            if (ok) begin
              pc <= npc;
              x <= x_n; y <= y_n; isr <= isr_n; osr <= osr_n;
              oe_r <= oe_n; flag <= flag_n; rx_ovf <= ovf_n;
              dly <= dfield;
              stalled <= 1'b0;
              divcnt <= div_m1;
            end else begin
              stalled <= 1'b1;
              divcnt <= divcnt_next;
            end
          end
        end else begin
          divcnt <= divcnt - 16'd1;
        end
      end
      // CLEAR_ERR wins over a same-cycle set (the ISS applies it after the edge)
      if (clr_err) begin
        rx_ovf <= 1'b0;
        if (state == S_ILLEGAL) state <= S_HOST;
      end
    end
  end

endmodule
