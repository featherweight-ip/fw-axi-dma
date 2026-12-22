// Ready/valid channel library for both forms of the model (G-form and P-form).
//
// A transfer happens on a rising edge with valid && ready && !rst. Each side of the channel is either
// pins (a top-level port or a pin-level primitive: PUT_TASK / GET_TASK = 0) or a buffer of BUF items held
// here, used by the module on that side through one of two APIs:
//
//   G-form (always_ff, no timing)            P-form (one `always` process)
//   producer: room, load(d)                  put(d)   blocks while the buffer is full
//   consumer: has, item, pop()               get(d)   blocks while the buffer is empty
//
//  - G-form: an action fires in the module's always_ff when its guard holds; `o.load(d)` needs `o.room`,
//    `i.item` is valid while `i.has`, `i.pop()` releases it. Load and pop are nonblocking (seen next cycle),
//    and each may be called at most once per cycle per channel. `i.item` is defined only while `i.has`
//    (define RV_IF_POISON makes it garbage otherwise; the checkers build with it). `ready` is low while
//    the consumer buffer is full, so with BUF = 1 an input is locked out until the module pops it (the spec's lock-out rule).
//  - valid and ready are buffer state, so valid never depends on ready and there is no combinational path
//    through a module: both handshake rules hold by construction.
//  - P-form: BUF = 0 (direct handshake, put/get wait for their own edge) is
//    P-form only; the G API needs BUF >= 1.
// Counters are $clog2(BUF)+1 bits (wrap-safe for BUF a power of two). Each side resets its counter to the
// other side's, so a buffer is empty after reset whatever the initial state (formal needs no init).
`ifndef RV_IF_SV
`define RV_IF_SV
`ifndef RV_BUF
`define RV_BUF 1
`endif
interface rv_if #(type T = logic, int unsigned BUF = `RV_BUF, bit PUT_TASK = 1, bit GET_TASK = 1)
        (input logic clk, input logic rst);
    localparam int unsigned D = BUF > 0 ? BUF : 1;
    localparam int unsigned CW = $clog2(D) + 1;
    typedef bit [CW-1:0] cnt_t;
    initial if (D & (D - 1)) $fatal(1, "rv_if: BUF must be 0 or a power of two");
    bit valid;
    bit ready;
    T   data;
    wire xfer = valid && ready && !rst;   // as at the last edge, when read by a task

    // put side
    bit    p_valid;                 // BUF = 0
    T      p_data;
    T      pmem [D];                // BUF > 0
    cnt_t  pwr_b, pwr_q, prd_q;     // pushed (task view, pin view), taken
    // get side
    bit    c_ready;                 // BUF = 0
    T      cmem [D];                // BUF > 0
    cnt_t  cwr_q, crd_b, crd_q;     // taken at the pins, popped (task view, pin view)

    // G API (BUF > 0)
    wire  room = cnt_t'(pwr_q - prd_q) < D;
    wire  has  = cwr_q != crd_q;
    T     item;
`ifdef RV_IF_POISON
    // item is only defined while has: reading it after pop (or before an item arrives) sees garbage
    // (random in simulation, unconstrained in formal), so a spec cannot lean on stale buffer contents.
`ifdef FORMAL
    T poison;   // left undriven: the formal script makes it a free input (setundef -undriven -anyseq)
`else
    T poison;
    always @(posedge clk) poison <= T'({8{$urandom}});
`endif
    assign item = has ? cmem[crd_q % D] : poison;
`else
    assign item = cmem[crd_q % D];
`endif
    function automatic void load(input T d);
        pmem[pwr_q % D] <= d;
        pwr_q <= pwr_q + cnt_t'(1);
    endfunction
    function automatic void pop();
        crd_q <= crd_q + cnt_t'(1);
    endfunction

    if (PUT_TASK) begin : g_put
        if (BUF == 0) begin : g_direct
            assign valid = p_valid;
            assign data  = p_data;
        end else begin : g_buf
            assign valid = pwr_q != prd_q;
            assign data  = pmem[prd_q % D];
            always_ff @(posedge clk)
                if (rst) prd_q <= pwr_q;
                else if (xfer) prd_q <= prd_q + cnt_t'(1);
        end
    end
    if (GET_TASK) begin : g_get
        if (BUF == 0) begin : g_direct
            assign ready = c_ready;
        end else begin : g_buf
            assign ready = cnt_t'(cwr_q - crd_q) < D;
            always_ff @(posedge clk)
                if (rst) cwr_q <= crd_q;
                else if (xfer) begin
                    cmem[cwr_q % D] <= data;
                    cwr_q <= cwr_q + cnt_t'(1);
                end
        end
    end

    task automatic put(input T d);
        while (rst) @(posedge clk);
        if (BUF == 0) begin
            p_data  <= d;
            p_valid <= 1'b1;
            do @(posedge clk); while (!xfer);
            p_valid <= 1'b0;
        end else begin
            // room counts the item taken on the edge just passed
            while (cnt_t'(pwr_b - prd_q - cnt_t'(xfer)) >= D) @(posedge clk);
            pmem[pwr_b % D] <= d;     // nonblocking: the slot may be the one sampled on this edge
            pwr_b = pwr_b + cnt_t'(1);
            pwr_q <= pwr_b;
        end
    endtask

    task automatic get(output T d);
        while (rst) @(posedge clk);
        if (BUF == 0) begin
            c_ready <= 1'b1;
            do @(posedge clk); while (!xfer);
            d = data;
            c_ready <= 1'b0;
        end else begin
            // items so far: those in cmem, plus the one on the edge just passed
            while (crd_b == cwr_q + cnt_t'(xfer)) @(posedge clk);
            if (crd_b == cwr_q) d = data;     // taken on this edge, not in cmem yet
            else d = cmem[crd_b % D];
            crd_b = crd_b + cnt_t'(1);
            crd_q <= crd_b;
        end
    endtask

    modport prod (output valid, output data, input ready, import put, input room, import load);
    modport cons (input valid, input data, output ready, import get, input has, input item, import pop);
    modport mon  (input valid, input data, input ready, input xfer);   // passive

`ifndef RV_IF_NO_ASSERT
    // protocol: once valid, it stays up with the same data until taken
    a_hold: assert property (@(posedge clk) disable iff (rst) valid && !ready |=> valid && $stable(data));
`endif
endinterface

// Depth-1 slot on pins (the class rd_cmd_chan / wr_sts_chan): takes when empty or when giving in the
// same cycle. Pin-level library primitive; its rv_if sides are pins (GET_TASK = 0 on i, PUT_TASK = 0 on o).
module rv_slot #(type T = logic) (input logic clk, input logic rst, rv_if.cons i, rv_if.prod o);
    bit full;
    T   q;
    assign i.ready = !full || o.ready;
    assign o.valid = full;
    assign o.data  = q;
    always_ff @(posedge clk) begin
        if (rst) full <= 1'b0;
        else begin
            if (i.valid && i.ready) begin q <= i.data; full <= 1'b1; end
            else if (o.ready) full <= 1'b0;
        end
    end
endmodule
`endif
