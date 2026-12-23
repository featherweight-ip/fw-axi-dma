// What a copy channel may and must do on its five AXI channels, for the check of the shared parts (share.py). Stands in for
// model/system/copy_channel.sv: same name, same ports, no data and no addresses inside a memory.
// A copy is a stream of beats, cut into read bursts and into write bursts in any way. "May" is a free choice in each clock. "Must" is the
// least that the real engines promise; every reason that they have to wait is allowed here (see README, "Shared parts"):
//   - AW may go out before any of its data is there, and before the data is even asked for;
//   - anything but taking a B may wait while a burst that was written in full has no B yet (status and entry buffers are full);
//   - an AR may wait while data of earlier ones is not taken yet (the command buffer is full);
//   - there is room for one beat for sure; the second one is a "may".
module copy_channel #(parameter bit UNAL = 1'b0) (
    input logic clk,
    input logic rst,
    rv_if.cons  job,
    rv_if.prod  done,
    rv_if.prod  ar,
    rv_if.cons  r,
    rv_if.prod  aw,
    rv_if.prod  w,
    rv_if.cons  b
);
    import rd_eng_top_types_pkg::rd_ar_t;
    import wr_eng_top_types_pkg::*;
    localparam int CW = `SHARE_COUNT;           // width of the counters: at most 2**CW - 1 beats under way
    localparam int LW = $clog2(`SHARE_BURST);
    typedef bit [CW-1:0] cnt_t;
    typedef bit [CW:0]   wide_t;
    localparam int MAX = 2**CW - 1;

    // free in each clock: left without a driver, share.py makes inputs of them
    logic          may_ar, may_r, may_aw, may_w, may_b;
    logic [LW-1:0] ar_len, aw_len;             // beats - 1
    logic [1:0]    ar_mem, aw_mem;             // any memory; more than there are: an address in none

    cnt_t       ahead;         // beats asked for with an AR and not yet promised by an AW ..
    cnt_t       behind;        // .. or the other way round; one of them is 0
    cnt_t       reading;       // beats asked for that did not come yet
    bit [1:0]   have;          // beats that came and are not written yet
    bit         open;          // the beats of a burst are due
    bit [LW-1:0] left;         // how many after the next one
    cnt_t       waiting;       // bursts written in full that have no B yet

    wire quiet   = waiting == 0;
    wire go_ar   = ar.room && wide_t'(ahead) + wide_t'(ar_len) + 1 <= MAX && wide_t'(reading) + wide_t'(ar_len) + 1 <= MAX;
    wire go_r    = r.has && have != 2;
    wire go_aw   = !open && aw.room && wide_t'(behind) + wide_t'(aw_len) + 1 <= MAX;
    wire go_w    = open && w.room && have != 0 && waiting != cnt_t'(MAX);
    wire go_b    = b.has;

    (* keep *) wire must = (ar.room && quiet && behind != 0 && reading == 0 && have == 0)
                        || (go_r && quiet && have == 0)
                        || (!open && aw.room && quiet && ahead != 0)
                        || (go_w && quiet)
                        || go_b;
    (* keep *) wire busy = ahead != 0 || behind != 0 || reading != 0 || have != 0 || open || waiting != 0;
    // counts that can't be, if the parts between do their work: also checked
    (* keep *) wire wrong = (go_r && reading == 0) || (go_b && waiting == 0);

    wire do_ar = go_ar && may_ar;
    wire do_r  = go_r && may_r;
    wire do_aw = go_aw && may_aw;
    wire do_w  = go_w && may_w;
    wire do_b  = go_b && may_b;

    int net;                   // ahead - behind, after this clock
    always_comb begin
        net = int'(ahead) - int'(behind);
        if (do_ar) net = net + int'(ar_len) + 1;
        if (do_aw) net = net - int'(aw_len) - 1;
    end

    always_ff @(posedge clk)
        if (rst) begin
            ahead <= '0; behind <= '0; reading <= '0; have <= '0; open <= '0; left <= '0; waiting <= '0;
        end else begin
            ahead   <= net > 0 ? cnt_t'(net) : '0;
            behind  <= net < 0 ? cnt_t'(-net) : '0;
            reading <= reading + (do_ar ? cnt_t'(ar_len) + cnt_t'(1) : '0) - cnt_t'(do_r);
            have    <= have + 2'(do_r) - 2'(do_w);
            waiting <= waiting + cnt_t'(do_w && left == 0) - cnt_t'(do_b);
            if (do_ar) ar.load(rd_ar_t'({`AW'(ar_mem) << 16, 8'(ar_len)}));
            if (do_aw) begin
                aw.load(wr_aw_t'({`AW'(aw_mem) << 16, 8'(aw_len)}));
                open <= 1'b1;
                left <= aw_len;
            end
            if (do_w) begin
                w.load('{data: '0, strb: '0, last: left == 0});
                left <= left - LW'(1);
                if (left == 0) open <= 1'b0;
            end
            if (do_r) r.pop();
            if (do_b) b.pop();
        end
    // `job` and `done` are not used
endmodule
