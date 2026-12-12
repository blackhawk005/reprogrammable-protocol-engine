/*
 * 8 x 8-bit synchronous FIFO. A push is ignored when full and a pop when empty,
 * judged on the state before the clock edge, so a push and a pop on the same edge
 * both happen. Storage is not reset; pointers and count are.
 */

`default_nettype none

module fifo (
    input  wire       clk,
    input  wire       clr,      // synchronous: rst_n low or host SOFT_RESET
    input  wire       push,
    input  wire [7:0] wdata,
    input  wire       pop,
    output wire [7:0] rdata,    // head, valid when !empty
    output wire       empty,
    output wire       full,
    output reg  [3:0] count
);

  reg [7:0] mem [0:7];
  reg [2:0] wp, rp;

  wire do_push = push & ~full;
  wire do_pop  = pop & ~empty;

  assign empty = (count == 4'd0);
  assign full  = (count == 4'd8);
  assign rdata = mem[rp];

  always @(posedge clk) begin
    if (do_push) mem[wp] <= wdata;
    if (clr) begin
      wp <= 3'd0;
      rp <= 3'd0;
      count <= 4'd0;
    end else begin
      if (do_push) wp <= wp + 3'd1;
      if (do_pop) rp <= rp + 3'd1;
      count <= count + {3'b0, do_push} - {3'b0, do_pop};
    end
  end

`ifdef FORMAL_FIFO
  // Standalone proof against a reference queue (formal/run.sh). q[0] is the head.
  reg f_init = 1'b1;
  always @(posedge clk) f_init <= 1'b0;
  always @(*) if (f_init) assume (clr);

  reg [7:0] q [0:7];
  reg [3:0] n;
  integer k;
  always @(posedge clk) begin
    if (clr) begin
      n <= 4'd0;
    end else begin
      if (do_pop) for (k = 0; k < 7; k = k + 1) q[k] <= q[k + 1];
      if (do_push) q[do_pop ? n - 4'd1 : n] <= wdata;
      n <= n + {3'b0, do_push} - {3'b0, do_pop};
    end
  end

  always @(*) begin
    if (!f_init) begin
      assert (count <= 4'd8);
      assert (count == n);
      assert (count[2:0] == wp - rp);         // inductive strengthening
      if (!empty) assert (rdata == q[0]);
    end
    cover (!f_init && full && push && pop);    // simultaneous at the boundary
    cover (!f_init && count == 4'd8);
  end

  // every stored entry equals the reference entry (inductive strengthening)
  genvar gi;
  generate
    for (gi = 0; gi < 8; gi = gi + 1) begin : g_inv
      always @(*) if (!f_init && gi < n) assert (mem[rp + gi[2:0]] == q[gi]);
    end
  endgenerate
`endif

endmodule
