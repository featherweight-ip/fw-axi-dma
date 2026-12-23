// Relations between the registers of the shared parts that hold in every clock: `share.py --prove` puts this text at the end of copy_sys and
// proves all of them together with "no stop". They only help the proof: a wrong one makes it fail, and can't hide a stop.
// Every count is of what is under way: `beats` of read requests, `lasts` of write bursts (by their last beat).
// A link (rv_if with one entry at each end) holds up to two items: P at the sender, C at the receiver.
`define PV(l) (l.pwr_q != l.prd_q)
`define CV(l) (l.cwr_q != l.crd_q)
`define P(l) l.pmem[0]
`define C(l) l.cmem[0]
`define COUNT(l) (n_t'(`PV(l)) + n_t'(`CV(l)))
`define LASTS(l) (n_t'(`PV(l) && `P(l).last) + n_t'(`CV(l) && `C(l).last))
`define OF(l, k) (n_t'(`PV(l) && `P(l).ch == CHW'(k)) + n_t'(`CV(l) && `C(l).ch == CHW'(k)))
`define KNOWN(l) ((!`PV(l) || `P(l).ch < N) && (!`CV(l) || `C(l).ch < N))

typedef logic [11:0] n_t;
localparam int BURST = `SHARE_BURST;
localparam int HOLD = 2**`SHARE_HOLD;       // beats in burst_hold
typedef logic [`SHARE_HOLD:0] hold_t;       // the counters of burst_hold, rd_split, wr_split
typedef logic [`SHARE_RD:0] rd_cnt_t;
typedef logic [`SHARE_WR:0] wr_cnt_t;
`ifdef MEM4
localparam int M = 4;
`elsif MEM2
localparam int M = 2;
`else
localparam int M = 1;
`endif
function automatic n_t beats(input logic v, input logic [7:0] len);
    return v ? n_t'(len) + n_t'(1) : '0;
endfunction

n_t rd_in [M][N];      // beats of channel k that memory m still has to bring, from its arbiter to its router
n_t aw_in [M][N];      // bursts of channel k whose AW is in front of the arbiter of memory m
n_t w_in [M][N];       // last beats there
n_t b_in [M][N];       // bursts of channel k from behind the arbiter to the answer
logic holds [M][N];    // the arbiter lets the beats of k through
(* keep *) logic [M-1:0] rel_mem;
(* keep *) logic [M*N-1:0] rel_len;
(* keep *) logic [N-1:0] rel_ch;      // share.py reads these three

// one memory: the links in front of it (arrays over the channels), its own links, its RAM and its write arbiter
`define REL_MEMORY(m, AR, R, AW, W, B, MAR, MR, MAW, MW, MB, RAM, ARB) \
    for (genvar k = 0; k < N; k++) begin : rel_m``m \
        assign rd_in[m][k] = beats(`PV(AR[k]), `P(AR[k]).len) + beats(`CV(AR[k]), `C(AR[k]).len) \
            + beats(`PV(MAR) && `P(MAR).ch == k, `P(MAR).ar.len) + beats(`CV(MAR) && `C(MAR).ch == k, `C(MAR).ar.len) \
            + beats(RAM.rd_run && RAM.rd_ch == k, RAM.rd_left) + `OF(MR, k) + `COUNT(R[k]); \
        assign aw_in[m][k] = `COUNT(AW[k]); \
        assign w_in[m][k] = `LASTS(W[k]); \
        assign b_in[m][k] = `OF(MAW, k) + n_t'(RAM.wr_run && RAM.wr_ch == k) + `OF(MB, k) + `COUNT(B[k]); \
        assign holds[m][k] = ARB.run && ARB.last == k; \
        assign rel_len[m*N+k] = (!`PV(AR[k]) || `P(AR[k]).len < BURST) && (!`CV(AR[k]) || `C(AR[k]).len < BURST); \
    end \
    assign rel_mem[m] = `KNOWN(MAR) && `KNOWN(MR) && `KNOWN(MAW) && `KNOWN(MB) && ARB.last < N \
        && (!`PV(MAR) || `P(MAR).ar.len < BURST) && (!`CV(MAR) || `C(MAR).ar.len < BURST) \
        && (!RAM.rd_run || RAM.rd_ch < N && RAM.rd_left < BURST) && (!RAM.wr_run || RAM.wr_ch < N) \
        /* every AW behind the arbiter has its last beat there too, but for the one whose beats are due: the newest */ \
        && `COUNT(MAW) + n_t'(RAM.wr_run) == `LASTS(MW) + n_t'(ARB.run) \
        && (!ARB.run || (`PV(MAW) ? `P(MAW).ch == ARB.last : `CV(MAW) ? `C(MAW).ch == ARB.last : RAM.wr_run && RAM.wr_ch == ARB.last));

`ifdef COPY_SYS_MEMS
`define REL_MEMORY_N(m) `REL_MEMORY(m, ar``m, r``m, aw``m, w``m, b``m, mem``m``_ar, mem``m``_r, mem``m``_aw, mem``m``_w, mem``m``_b, mem``m, wr_arb``m)
`REL_MEMORY_N(0)
`REL_MEMORY_N(1)
`ifdef MEM4
`REL_MEMORY_N(2)
`REL_MEMORY_N(3)
`endif
`else
`REL_MEMORY(0, ar, r, req_aw, req_w, b, mem_ar, mem_r, mem_aw, mem_w, mem_b, mem, wr_arb)
`endif

// The beats of channel k from its link to the end of burst_hold, oldest first: no run without a last beat is as long as a burst,
// and beats at the end without one belong to the open burst. Then burst_hold can't be full of half bursts.
function automatic n_t ones(input logic [HOLD-1:0] v);
    n_t n;
    n = '0;
    for (int i = 0; i < HOLD; i++) n = n + n_t'(v[i]);
    return n;
endfunction
function automatic logic runs(input logic [HOLD+1:0] v, input logic [HOLD+1:0] last, input logic open, input n_t left);
    n_t   t;
    logic ok;
    t  = '0;
    ok = 1'b1;
    for (int i = 0; i < HOLD + 2; i++)
        if (v[i]) begin
            t = last[i] ? '0 : t + n_t'(1);
            if (t >= BURST) ok = 1'b0;
        end
    return ok && (open ? t + left + n_t'(1) <= BURST : t == 0);
endfunction

`ifdef COPY_SYS_MEMS
    `define REL_SPLIT(k) \
        logic [M-1:0] idle``k, idle_w``k; \
        for (genvar m = 0; m < M; m++) begin : rel_s``k \
            assign idle``k[m] = split[k].rd.at == m || rd_in[m][k] == 0; \
            assign idle_w``k[m] = split[k].wr.at == m || aw_in[m][k] == 0 && w_in[m][k] == 0 && b_in[m][k] == 0 && !holds[m][k]; \
        end \
        wire rd_cnt_t rd_way``k = split[k].rd.sent - split[k].rd.got; \
        wire wr_cnt_t wr_way``k = split[k].wr.sent - split[k].wr.got; \
        wire wr_cnt_t wr_due``k = split[k].wr.sent - split[k].wr.ended; \
        wire wr_cnt_t wr_end``k = split[k].wr.ended - split[k].wr.got; \
        wire [1:0] rd_at``k = split[k].rd.at; \
        wire [1:0] wr_at``k = split[k].wr.at; \
        wire rel_split``k = &idle``k && &idle_w``k && rd_at``k < M && wr_at``k < M \
            && (!`PV(ar[k]) || `P(ar[k]).len < BURST) && (!`CV(ar[k]) || `C(ar[k]).len < BURST) \
            && n_t'(rd_way``k) == rd_in[rd_at``k][k] \
            && n_t'(ch``k.reading) == beats(`PV(ar[k]), `P(ar[k]).len) + beats(`CV(ar[k]), `C(ar[k]).len) + n_t'(rd_way``k) + `COUNT(r[k]) \
            && wr_way``k <= 2**`SHARE_WR && n_t'(wr_way``k) == n_t'(wr_due``k) + n_t'(wr_end``k) \
            && n_t'(wr_way``k) == aw_in[wr_at``k][k] + b_in[wr_at``k][k] \
            && n_t'(wr_due``k) + w_in[wr_at``k][k] == aw_in[wr_at``k][k] + n_t'(holds[wr_at``k][k]) \
            && n_t'(ch``k.waiting) == before``k + n_t'(wr_end``k) + `COUNT(b[k]) \
            && hold_t'(hold``k.aw_sent - hold``k.w_sent) == hold_t'(`COUNT(req_aw[k]) + n_t'(wr_due``k) - `LASTS(req_w[k]));
`else
    `define REL_SPLIT(k) \
        wire rel_split``k = n_t'(ch``k.reading) == rd_in[0][k] \
            && n_t'(ch``k.waiting) + n_t'(holds[0][k]) == before``k + b_in[0][k] \
            && hold_t'(hold``k.aw_sent - hold``k.w_sent) == hold_t'(aw_in[0][k] + n_t'(holds[0][k]) - w_in[0][k]);
`endif

`define REL_CHANNEL(k) \
    wire hold_t held``k = hold``k.put - hold``k.got; \
    wire hold_t full``k = hold``k.whole - hold``k.w_sent; \
    wire hold_t to_go``k = hold``k.whole - hold``k.aw_sent; \
    logic [HOLD+1:0] v``k, l``k; \
    for (genvar i = 0; i < HOLD; i++) begin : rel_h``k \
        wire [`SHARE_HOLD-1:0] at = hold``k.got[`SHARE_HOLD-1:0] + (`SHARE_HOLD)'(i); \
        assign v``k[i] = i < held``k; \
        assign l``k[i] = hold``k.beats[at].last; \
    end \
    assign v``k[HOLD] = `CV(w[k]); \
    assign l``k[HOLD] = `C(w[k]).last; \
    assign v``k[HOLD+1] = `PV(w[k]); \
    assign l``k[HOLD+1] = `P(w[k]).last; \
    /* bursts written in full by the channel whose last beat did not leave the link behind burst_hold */ \
    wire n_t before``k = `LASTS(w[k]) + n_t'(full``k) + `LASTS(req_w[k]); \
    `REL_SPLIT(k) \
    assign rel_ch[k] = rel_split``k && held``k <= HOLD \
        && n_t'(full``k) == ones(v``k[HOLD-1:0] & l``k[HOLD-1:0]) \
        && n_t'(to_go``k) + `LASTS(w[k]) + n_t'(ch``k.open) == `COUNT(aw[k]) \
        && runs(v``k, l``k, ch``k.open, n_t'(ch``k.left)) \
        && (ch``k.ahead == 0 || ch``k.behind == 0) && ch``k.have <= 2 \
        && n_t'(ch``k.reading) + n_t'(ch``k.have) + n_t'(ch``k.behind) == n_t'(ch``k.ahead) + (ch``k.open ? n_t'(ch``k.left) + n_t'(1) : '0);
`REL_CHANNEL(0)
`ifdef COPY_SYS_2
`REL_CHANNEL(1)
`endif
`ifdef COPY_SYS_4
`REL_CHANNEL(2)
`REL_CHANNEL(3)
`endif
`ifdef CH8
`REL_CHANNEL(4)
`REL_CHANNEL(5)
`REL_CHANNEL(6)
`REL_CHANNEL(7)
`endif
