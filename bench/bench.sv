// axi_dma bench: the kit's AXI4 pin checker on
// m_axi, plus data checks. Descriptors are drawn up front from +seed, so what
// is transferred does not depend on the DUT's timing: a quarter short
// (1..64 bytes), the rest 1..`LMAX, random addresses, word-aligned unless
// -DUNAL (which also sets ENABLE_UNALIGNED). Write frame byte k of descriptor
// d is wdat(d,k); memory reads return pat(byte address). Checks: every read
// stream byte is pat(desc addr + k) and frames have the descriptor's length;
// every strobed write byte lands at desc addr + k with wdat(d,k), in order.
// +trace=<file> writes all AR then all AW (addr len), then W bytes (addr data),
// for diffing a changed RTL against ref. +seed=N +pv=% +pr=%; +plant hides
// RLAST from the checker, +dplant corrupts one read byte. Macros: DW, AW, IW, NTXN, LMAX.
// Coverage modes (off by default; with all off the same randoms are drawn as before):
// +zlen=P  P% of descriptors have len 0;  +etl=P / +ltl=P  P% of write frames end early
// (1..len-1 bytes) / late (len+1..len+64 bytes; the DMA writes min(frame, len) bytes);
// +rerr=P / +berr=P  P% of R beats / B responses are SLVERR or DECERR;
// +strace  appends status lines (all RS tag err, then all WS tag len err, each in arrival order) to the trace
// +rout=N  read subordinate holds ARREADY while N bursts are outstanding (legal AXI; N=1 exposes masters that need several ARs taken
// before they accept R data);  +limit=N  give up after N cycles
// +awaitw  write subordinate holds AWREADY until it sees WVALID or holds W data (legal AXI; exposes masters that wait for AWREADY before WVALID)
// and checks the write status len against min(frame, len).
`ifndef CHK_COUNT_ONLY
`define CHK_COUNT_ONLY 1
`endif
`ifndef DW
`define DW 32
`endif
`ifndef AW
`define AW 16
`endif
`ifndef IW
`define IW 8
`endif
`ifndef NTXN
`define NTXN 100
`endif
`ifndef MAXOUT
`define MAXOUT 4
`endif
`ifndef LMAX
`define LMAX 4096
`endif
module tb;
    import fw_proto_axi4_defs_pkg::*;
    localparam int DW = `DW, AW = `AW, IW = `IW, N = `NTXN, B = DW/8;
`ifdef UNAL
    localparam bit UNAL = 1;
`else
    localparam bit UNAL = 0;
`endif
    localparam int MAXOUT = `MAXOUT;  // descriptors in flight per direction

    logic clk = 0, rst = 1;
    bit plant = 0;
    bit dplant = 0;
    initial plant = $test$plusargs("plant");
    initial dplant = $test$plusargs("dplant");
    always #5 clk = ~clk;
    int unsigned cyc = 0;
    always @(posedge clk) cyc <= cyc + 1;

    // ---------------- DUT ports (names as axi_dma's, for .*)
    logic [IW-1:0] m_axi_awid; logic [AW-1:0] m_axi_awaddr; logic [7:0] m_axi_awlen;
    logic [2:0] m_axi_awsize; logic [1:0] m_axi_awburst; logic m_axi_awlock;
    logic [3:0] m_axi_awcache; logic [2:0] m_axi_awprot; logic m_axi_awvalid, m_axi_awready;
    logic [DW-1:0] m_axi_wdata; logic [B-1:0] m_axi_wstrb; logic m_axi_wlast, m_axi_wvalid, m_axi_wready;
    logic [IW-1:0] m_axi_bid; logic [1:0] m_axi_bresp; logic m_axi_bvalid, m_axi_bready;
    logic [IW-1:0] m_axi_arid; logic [AW-1:0] m_axi_araddr; logic [7:0] m_axi_arlen;
    logic [2:0] m_axi_arsize; logic [1:0] m_axi_arburst; logic m_axi_arlock;
    logic [3:0] m_axi_arcache; logic [2:0] m_axi_arprot; logic m_axi_arvalid, m_axi_arready;
    logic [IW-1:0] m_axi_rid; logic [DW-1:0] m_axi_rdata; logic [1:0] m_axi_rresp;
    logic m_axi_rlast, m_axi_rvalid, m_axi_rready;

    logic [AW-1:0] s_axis_read_desc_addr; logic [19:0] s_axis_read_desc_len; logic [7:0] s_axis_read_desc_tag;
    logic [7:0] s_axis_read_desc_id, s_axis_read_desc_dest; logic s_axis_read_desc_user;
    logic s_axis_read_desc_valid, s_axis_read_desc_ready;
    logic [7:0] m_axis_read_desc_status_tag; logic [3:0] m_axis_read_desc_status_error;
    logic m_axis_read_desc_status_valid;
    logic [DW-1:0] m_axis_read_data_tdata; logic [B-1:0] m_axis_read_data_tkeep;
    logic m_axis_read_data_tvalid, m_axis_read_data_tready, m_axis_read_data_tlast;
    logic [7:0] m_axis_read_data_tid, m_axis_read_data_tdest; logic m_axis_read_data_tuser;
    logic [AW-1:0] s_axis_write_desc_addr; logic [19:0] s_axis_write_desc_len; logic [7:0] s_axis_write_desc_tag;
    logic s_axis_write_desc_valid, s_axis_write_desc_ready;
    logic [19:0] m_axis_write_desc_status_len; logic [7:0] m_axis_write_desc_status_tag;
    logic [7:0] m_axis_write_desc_status_id, m_axis_write_desc_status_dest;
    logic m_axis_write_desc_status_user; logic [3:0] m_axis_write_desc_status_error;
    logic m_axis_write_desc_status_valid;
    logic [DW-1:0] s_axis_write_data_tdata; logic [B-1:0] s_axis_write_data_tkeep;
    logic s_axis_write_data_tvalid, s_axis_write_data_tready, s_axis_write_data_tlast;
    logic [7:0] s_axis_write_data_tid, s_axis_write_data_tdest; logic s_axis_write_data_tuser;
    logic read_enable = 1, write_enable = 1, write_abort = 0;

`ifdef NETLIST
    axi_dma dut (.*);  // flat gate netlist: parameters fixed at synthesis (DW32 aligned)
`else
    axi_dma #(.AXI_DATA_WIDTH(DW), .AXI_ADDR_WIDTH(AW), .AXI_ID_WIDTH(IW),
              .ENABLE_UNALIGNED(UNAL)) dut (.*);
`endif
`ifdef VCD
    // +vcd=<file>: dump dut's own nets (depth 1) from reset release (build with -DVCD --trace)
    initial begin
        string vf;
        if ($value$plusargs("vcd=%s", vf)) begin
            @(negedge rst); $dumpfile(vf); $dumpvars(1, dut);
        end
    end
`endif

    // ---------------- checker (both sides' rules)
    axi4_checker #(.P('{ADDR_W: AW, DATA_W: DW, ID_W: IW, AWUSER_W: 0, WUSER_W: 0,
                        BUSER_W: 0, ARUSER_W: 0, RUSER_W: 0, HAS_QOS: 0, HAS_REGION: 0}),
                   .MAX_OUT(64), .COUNT_ONLY(`CHK_COUNT_ONLY)) u_chk_m (
        .aclk(clk), .aresetn(!rst),
        .awvalid(m_axi_awvalid), .awready(m_axi_awready), .awid(m_axi_awid),
        .awaddr(m_axi_awaddr), .awlen(m_axi_awlen), .awsize(m_axi_awsize),
        .awburst(m_axi_awburst), .awlock(m_axi_awlock), .awcache(m_axi_awcache),
        .awprot(m_axi_awprot), .awqos(4'b0), .awregion(4'b0), .awuser(1'b0),
        .wvalid(m_axi_wvalid), .wready(m_axi_wready), .wdata(m_axi_wdata),
        .wstrb(m_axi_wstrb), .wlast(m_axi_wlast), .wuser(1'b0),
        .bvalid(m_axi_bvalid), .bready(m_axi_bready), .bid(m_axi_bid),
        .bresp(m_axi_bresp), .buser(1'b0),
        .arvalid(m_axi_arvalid), .arready(m_axi_arready), .arid(m_axi_arid),
        .araddr(m_axi_araddr), .arlen(m_axi_arlen), .arsize(m_axi_arsize),
        .arburst(m_axi_arburst), .arlock(m_axi_arlock), .arcache(m_axi_arcache),
        .arprot(m_axi_arprot), .arqos(4'b0), .arregion(4'b0), .aruser(1'b0),
        .rvalid(m_axi_rvalid), .rready(m_axi_rready), .rid(m_axi_rid),
        .rdata(m_axi_rdata), .rresp(m_axi_rresp), .rlast(m_axi_rlast && !plant), .ruser(1'b0));

    int unsigned last_m;
    always @(posedge clk) begin
        int unsigned em;
        em = u_chk_m.n_err_m + u_chk_m.n_err_s;
        if (em != last_m) $display("[%0d] m_axi checker: mgr %0d sub %0d", cyc, u_chk_m.n_err_m, u_chk_m.n_err_s);
        last_m = em;
    end

    function automatic bit pr(int p); return $urandom_range(0, 99) < p; endfunction
    int P_V = 70, P_R = 70;  // valid / ready probability, %
    int P_ZL = 0, P_ETL = 0, P_LTL = 0, P_RERR = 0, P_BERR = 0;  // coverage modes, %
    bit strace = 0;
    int P_ROUT = 0;    // +rout: read bursts the subordinate accepts before finishing one (0: no limit)
    bit awaitw = 0;    // +awaitw: write subordinate holds AWREADY until it sees WVALID or holds W data
    function automatic logic [AW-1:0] raddr();
        logic [AW-1:0] a; a = AW'($urandom);
        return UNAL ? a : a & ~AW'(B - 1);
    endfunction

    // ---------------- descriptors (drawn at start), data patterns
    logic [AW-1:0] rd_a[N], wr_a[N]; int rd_l[N], wr_l[N];
    int wr_f[N], wr_x[N];  // write frame length sent, bytes the DMA should write (min(frame, len))
    int n_x4k;  // descriptors crossing a 4 KB boundary
    function automatic int rlen();
        if (P_ZL > 0 && pr(P_ZL)) return 0;
        return pr(25) ? $urandom_range(1, 64) : $urandom_range(1, `LMAX);
    endfunction
    function automatic logic [7:0] pat(logic [AW-1:0] x);
        logic [31:0] y; y = 32'(x); return y[7:0] ^ y[15:8] ^ y[23:16] ^ y[31:24] ^ 8'h5a;
    endfunction
    function automatic logic [7:0] wdat(int d, int k);
        return 8'(d * 101) ^ 8'(k) ^ 8'(k >> 8) ^ 8'(k >> 16);
    endfunction

    // ---------------- descriptor driver and streams
    int rd_gen, wr_gen, n_rs, n_ws, n_rf, n_err;  // issued, statuses, read frames, status errors
    int n_derr;  // data check errors
    // +gap=G (sparse load): issue a descriptor only when none of its direction is in flight and G cycles have
    // passed since the last one completed. +idle=C: issue nothing, stop C cycles after reset (P_GAP = -1).
    int P_GAP = 0, rd_idle = 0, wr_idle = 0;
    int wd_q[$];  // write frames to send (descriptor index)
    assign s_axis_read_desc_id = '0, s_axis_read_desc_dest = '0, s_axis_read_desc_user = 1'b0;
    assign s_axis_write_data_tid = '0, s_axis_write_data_tdest = '0, s_axis_write_data_tuser = 1'b0;
    always @(posedge clk) begin
        rd_idle = rd_gen == n_rs ? rd_idle + 1 : 0;
        if (rst) begin s_axis_read_desc_valid <= 0; rd_gen = 0; end
        else if (!s_axis_read_desc_valid || s_axis_read_desc_ready) begin
            if (rd_gen < N && rd_gen - n_rs < MAXOUT && (P_GAP == 0 || P_GAP > 0 && rd_idle > P_GAP) && pr(P_V)) begin
                s_axis_read_desc_valid <= 1; s_axis_read_desc_addr <= rd_a[rd_gen];
                s_axis_read_desc_len <= 20'(rd_l[rd_gen]); s_axis_read_desc_tag <= 8'(rd_gen);
                rd_gen++;
            end else s_axis_read_desc_valid <= 0;
        end
    end
    always @(posedge clk) begin
        wr_idle = wr_gen == n_ws ? wr_idle + 1 : 0;
        if (rst) begin s_axis_write_desc_valid <= 0; wr_gen = 0; end
        else if (!s_axis_write_desc_valid || s_axis_write_desc_ready) begin
            if (wr_gen < N && wr_gen - n_ws < MAXOUT && (P_GAP == 0 || P_GAP > 0 && wr_idle > P_GAP) && pr(P_V)) begin
                s_axis_write_desc_valid <= 1; s_axis_write_desc_addr <= wr_a[wr_gen];
                s_axis_write_desc_len <= 20'(wr_l[wr_gen]); s_axis_write_desc_tag <= 8'(wr_gen);
                wd_q.push_back(wr_gen); wr_gen++;
            end else s_axis_write_desc_valid <= 0;
        end
    end
    int wrem, wd, wk; bit wact;  // bytes left / descriptor / bytes sent in the frame being sent
    always @(posedge clk) begin
        if (rst) begin s_axis_write_data_tvalid <= 0; wact = 0; end
        else if (!s_axis_write_data_tvalid || s_axis_write_data_tready) begin
            if ((wact || wd_q.size() > 0) && pr(P_V)) begin
                if (!wact) begin wd = wd_q.pop_front(); wrem = wr_f[wd]; wk = 0; wact = 1; end
                for (int j = 0; j < B; j++) s_axis_write_data_tdata[j*8 +: 8] <= wdat(wd, wk + j);
                s_axis_write_data_tvalid <= 1;
                s_axis_write_data_tkeep <= wrem >= B ? '1 : B'((1 << wrem) - 1);
                s_axis_write_data_tlast <= wrem <= B;
                if (wrem <= B) wact = 0; else begin wrem -= B; wk += B; end
            end else s_axis_write_data_tvalid <= 0;
        end
    end
    // read stream check: frame n carries pat(rd_a[n] + k), k = 0..rd_l[n]-1
    int rk;
    string tsr[$], ts[$];  // read / write status trace lines (+strace)
    int seed = 1, n_rb = 0, n_bb = 0;  // R beats / B responses sent so far
    // response n of a kind: OKAY, or SLVERR/DECERR with probability p%, from a hash of (seed, kind, n)
    // rather than $urandom, so it does not depend on the DUT's timing
    function automatic logic [1:0] resp(int p, int kind, int n);
        logic [31:0] h;
        if (p == 0) return 2'b00;
        h = 32'(n) * 32'h9e3779b1 ^ 32'(seed) * 32'h85ebca6b ^ 32'(kind) * 32'hc2b2ae35;
        h = h ^ (h >> 15); h = h * 32'h2c1b3c6d; h = h ^ (h >> 12);
        if (h % 100 >= 32'(p)) return 2'b00;
        return h[20] ? 2'b10 : 2'b11;
    endfunction
    always @(posedge clk) begin
        m_axis_read_data_tready <= !rst && pr(P_R);
        if (rst) rk = 0;
        else begin
            if (m_axis_read_data_tvalid && m_axis_read_data_tready) begin
                for (int j = 0; j < B; j++) if (m_axis_read_data_tkeep[j]) begin
                    if (n_rf >= N || rk >= rd_l[n_rf] || m_axis_read_data_tdata[j*8 +: 8] != pat(rd_a[n_rf] + AW'(rk))) begin
                        if (n_derr < 10) $display("[%0d] read data error frame %0d byte %0d", cyc, n_rf, rk);
                        n_derr++;
                    end
                    rk++;
                end
                if (m_axis_read_data_tlast) begin
                    if (n_rf < N && rk != rd_l[n_rf]) begin
                        $display("[%0d] read frame %0d length %0d, want %0d", cyc, n_rf, rk, rd_l[n_rf]); n_derr++;
                    end
                    rk = 0; n_rf++;
                end
            end
            if (m_axis_read_desc_status_valid) begin
                n_rs++; if (m_axis_read_desc_status_error != 0) n_err++;
                if (strace) tsr.push_back($sformatf("RS %0d %0d", m_axis_read_desc_status_tag, m_axis_read_desc_status_error));
            end
            if (m_axis_write_desc_status_valid) begin
                n_ws++; if (m_axis_write_desc_status_error != 0) n_err++;
                if (strace) begin
                    ts.push_back($sformatf("WS %0d %0d %0d", m_axis_write_desc_status_tag,
                                           m_axis_write_desc_status_len, m_axis_write_desc_status_error));
                    if (int'(m_axis_write_desc_status_len) != wr_x[m_axis_write_desc_status_tag % N]) begin
                        $display("[%0d] write status tag %0d len %0d, want %0d", cyc, m_axis_write_desc_status_tag,
                                 m_axis_write_desc_status_len, wr_x[m_axis_write_desc_status_tag % N]);
                        n_derr++;
                    end
                end
            end
        end
    end

    // ---------------- in-order memory subordinate on m_axi (as l6_bench.sv)
    typedef struct { logic [IW-1:0] id; logic [AW-1:0] addr; logic [7:0] len; } req_t;
    req_t saw_q[$], sar_q[$];
    req_t tr_ar[$], tr_aw[$];  // every AR / AW, for the trace
    logic [DW-1:0] swd_q[$]; logic [B-1:0] sws_q[$];
    int s_wlast;
    int wcd, wck;  // write check: descriptor, bytes seen of it
    string tw[$];  // W byte trace lines
    always @(posedge clk) begin
        m_axi_awready <= !rst && pr(P_R) && saw_q.size() < 32  // stay under the checker's MAX_OUT
                         && (!awaitw || m_axi_wvalid || swd_q.size() > 0);  // +awaitw: AWREADY waits for W (AXI allows it)
        m_axi_wready <= !rst && pr(P_R);
        m_axi_arready <= !rst && pr(P_R) && sar_q.size() < 32
            && (P_ROUT == 0 || sar_q.size() + int'(ract) + int'(m_axi_rvalid && m_axi_rlast)
                               + int'(m_axi_arvalid && m_axi_arready) < P_ROUT);
        if (rst) s_wlast = 0;
        else begin
            if (m_axi_awvalid && m_axi_awready) begin
                saw_q.push_back('{m_axi_awid, m_axi_awaddr, m_axi_awlen});
                tr_aw.push_back('{m_axi_awid, m_axi_awaddr, m_axi_awlen});
            end
            if (m_axi_arvalid && m_axi_arready) begin
                sar_q.push_back('{m_axi_arid, m_axi_araddr, m_axi_arlen});
                tr_ar.push_back('{m_axi_arid, m_axi_araddr, m_axi_arlen});
            end
            if (m_axi_wvalid && m_axi_wready) begin
                swd_q.push_back(m_axi_wdata); sws_q.push_back(m_axi_wstrb);
                if (m_axi_wlast) s_wlast++;
            end
        end
    end
    // write check: strobed bytes, in burst order, are descriptor wcd's bytes 0.. at wr_a[wcd] + k
    function automatic void wbyte(logic [AW-1:0] x, logic [7:0] v);
        tw.push_back($sformatf("W %h %h", x, v));
        while (wcd < N && wck == wr_x[wcd]) begin wcd++; wck = 0; end
        if (wcd >= N || x != wr_a[wcd] + AW'(wck) || v != wdat(wcd, wck)) begin
            if (n_derr < 10) $display("[%0d] write data error desc %0d byte %0d addr %h", cyc, wcd, wck, x);
            n_derr++;
        end
        wck++;
    endfunction
    always @(posedge clk) begin
        if (rst) begin m_axi_bvalid <= 0; wcd = 0; wck = 0; end
        else if (!m_axi_bvalid || m_axi_bready) begin
            if (saw_q.size() > 0 && s_wlast > 0 && pr(P_V)) begin
                req_t a; a = saw_q.pop_front();
                for (int i = 0; i <= int'(a.len); i++) begin
                    logic [DW-1:0] d; logic [B-1:0] s; logic [AW-1:0] wa;
                    d = swd_q.pop_front(); s = sws_q.pop_front();
                    wa = (a.addr & ~AW'(B - 1)) + AW'(i * B);
                    for (int j = 0; j < B; j++) if (s[j]) wbyte(wa + AW'(j), d[j*8 +: 8]);
                end
                s_wlast--;
                m_axi_bvalid <= 1; m_axi_bid <= a.id; m_axi_bresp <= resp(P_BERR, 1, n_bb); n_bb++;
            end else m_axi_bvalid <= 0;
        end
    end
    int rbeat; bit ract; req_t rq;
    always @(posedge clk) begin
        if (rst) begin m_axi_rvalid <= 0; ract = 0; end
        else if (!m_axi_rvalid || m_axi_rready) begin
            if ((ract || sar_q.size() > 0) && pr(P_V)) begin
                logic [AW-1:0] a;
                if (!ract) begin rq = sar_q.pop_front(); rbeat = 0; ract = 1; end
                a = (rq.addr & ~AW'(B - 1)) + AW'(rbeat * B);
                m_axi_rvalid <= 1; m_axi_rid <= rq.id; m_axi_rresp <= resp(P_RERR, 0, n_rb); n_rb++;
                for (int j = 0; j < B; j++) m_axi_rdata[j*8 +: 8] <= pat(a + AW'(j));
                if (dplant && cyc >= 5000) begin m_axi_rdata[7:0] <= ~pat(a); dplant = 0; end  // +dplant: one bad read byte
                m_axi_rlast <= (rbeat == int'(rq.len));
                if (rbeat == int'(rq.len)) ract = 0; else rbeat++;
            end else m_axi_rvalid <= 0;
        end
    end

    // ---------------- run
    initial begin
        int sseed = -1, limit = 4000000, fd, wb, idle_c;
        string tf;
        void'($value$plusargs("seed=%d", seed));
        void'($value$plusargs("pv=%d", P_V));
        void'($value$plusargs("pr=%d", P_R));
        void'($value$plusargs("zlen=%d", P_ZL));
        void'($value$plusargs("etl=%d", P_ETL));
        void'($value$plusargs("ltl=%d", P_LTL));
        void'($value$plusargs("rerr=%d", P_RERR));
        void'($value$plusargs("berr=%d", P_BERR));
        strace = $test$plusargs("strace");
        awaitw = $test$plusargs("awaitw");
        void'($value$plusargs("rout=%d", P_ROUT));
        void'($value$plusargs("limit=%d", limit));
        void'($value$plusargs("gap=%d", P_GAP));
        if ($value$plusargs("idle=%d", idle_c)) P_GAP = -1;
        void'($urandom(seed));
        for (int i = 0; i < N; i++) begin
            rd_a[i] = raddr(); rd_l[i] = rlen(); wr_a[i] = raddr(); wr_l[i] = rlen();
            wr_f[i] = wr_l[i];
            if (P_ETL > 0 && wr_l[i] > 1 && pr(P_ETL)) wr_f[i] = $urandom_range(1, wr_l[i] - 1);
            else if (P_LTL > 0 && pr(P_LTL)) wr_f[i] = wr_l[i] + $urandom_range(1, 64);
            wr_x[i] = wr_f[i] < wr_l[i] ? wr_f[i] : wr_l[i];
            if (int'(rd_a[i] % 4096) + rd_l[i] > 4096) n_x4k++;
            if (int'(wr_a[i] % 4096) + wr_l[i] > 4096) n_x4k++;
        end
        // +sseed=N: stall seed, independent of the descriptors drawn from +seed
        if ($value$plusargs("sseed=%d", sseed)) void'($urandom(sseed));
        repeat (5) @(posedge clk);
        rst <= 0;
        if (P_GAP < 0) begin
            repeat (idle_c) @(posedge clk);
            $display("B1 idle cycles=%0d", cyc); $finish;
        end
        while (!(n_rs == N && n_ws == N) && cyc < limit) @(posedge clk);
        // +drainrf: also wait for every read frame's tlast (a design may send the read status before its data leaves
        // an output FIFO; at low +pr that can take more than the 50 cycles below)
        if ($test$plusargs("drainrf")) while (n_rf != N && cyc < limit) @(posedge clk);
        repeat (50) @(posedge clk);
        wb = 0; for (int i = 0; i < N; i++) wb += wr_x[i];
        if (n_rf != N) begin $display("read frames %0d, want %0d", n_rf, N); n_derr++; end
        if (tw.size() != wb) begin $display("write bytes %0d, want %0d", tw.size(), wb); n_derr++; end
        if ($value$plusargs("trace=%s", tf)) begin
            fd = $fopen(tf, "w");
            foreach (tr_ar[i]) $fdisplay(fd, "AR %h %0d", tr_ar[i].addr, tr_ar[i].len);
            foreach (tr_aw[i]) $fdisplay(fd, "AW %h %0d", tr_aw[i].addr, tr_aw[i].len);
            foreach (tw[i]) $fdisplay(fd, "%s", tw[i]);
            foreach (tsr[i]) $fdisplay(fd, "%s", tsr[i]);
            foreach (ts[i]) $fdisplay(fd, "%s", ts[i]);
            $fclose(fd);
        end
        $display("B1 axi_dma dw=%0d unal=%0d seed=%0d pv=%0d pr=%0d cycles=%0d rd_status=%0d rd_frames=%0d wr_status=%0d status_err=%0d ar=%0d aw=%0d x4k=%0d",
                 DW, UNAL, seed, P_V, P_R, cyc, n_rs, n_rf, n_ws, n_err, tr_ar.size(), tr_aw.size(), n_x4k);
        $display("B1 errors: m_axi mgr %0d sub %0d data %0d", u_chk_m.n_err_m, u_chk_m.n_err_s, n_derr);
        if (n_rs != N || n_ws != N) $display("B1 HANG: not all descriptors completed");
        $finish;
    end
endmodule
