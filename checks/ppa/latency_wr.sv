// Cycles of the write engine alone, as latency.sv does for the read engine. Every AW, W beat and status is taken at once, the
// response comes 10 cycles after the last beat of a burst (and not before its AW), stream data is always there.
module tb;
    import wr_eng_top_types_pkg::*;
    logic clk = 0, rst = 1;
    always #5 clk = ~clk;
    logic aw_v, desc_v = 0, desc_r, ax_v, ax_r, w_v, b_v, b_r, sts_v;
    wr_aw_t aw; wr_desc_t desc = '0; wr_axis_t ax; wr_w_t w; wr_b_t b = '0; wr_sts_t sts;
    wr_eng_top dut (.clk, .rst, .e_aw_valid(aw_v), .e_aw_ready(1'b1), .e_aw_data(aw), .e_desc_valid(desc_v), .e_desc_ready(desc_r),
        .e_desc_data(desc), .e_axis_valid(ax_v), .e_axis_ready(ax_r), .e_axis_data(ax), .e_w_valid(w_v), .e_w_ready(1'b1),
        .e_w_data(w), .s_b_valid(b_v), .s_b_ready(b_r), .s_b_data(b), .s_sts_valid(sts_v), .s_sts_ready(1'b1), .s_sts_data(sts));

    int cyc = 0, t_desc = -1, t_aw = -1, n_sts = 0, n_desc = 0, n_ax = 0, n_aw = 0, n_wl = 0, n_b = 0, beats = 1, frames = 0, n_err = 0;
    int due[$];
    assign ax_v = frames != 0;
    always_comb begin ax = '0; ax.keep = '1; ax.last = n_ax == beats - 1; end
    always @(posedge clk) begin
        cyc <= cyc + 1;
        if (!rst) begin
            if (desc_v && t_desc < 0) t_desc <= cyc;     // offered, not taken: some engines take it when they are done
            if (desc_v && desc_r) n_desc <= n_desc + 1;
            if (aw_v) begin n_aw <= n_aw + 1; if (t_aw < 0) t_aw <= cyc; end
            if (ax_v && ax_r) begin n_ax <= ax.last ? 0 : n_ax + 1; if (ax.last) frames <= frames - 1; end
            if (w_v && w.last) begin n_wl <= n_wl + 1; due.push_back(cyc + 10); end
            if (sts_v) begin n_sts <= n_sts + 1; if (sts.error != 0 || sts.len != desc.len) n_err <= n_err + 1; end
            if (b_v && b_r) n_b <= n_b + 1;
            b_v <= b_v && !b_r;
            if ((!b_v || b_r) && due.size() != 0 && due[0] <= cyc + 1 && n_aw > n_b + int'(b_v)) begin b_v <= 1; void'(due.pop_front()); end
        end else b_v <= 0;
    end

    task automatic go(input string what, input int n, input int bytes);
        repeat (50) @(posedge clk);
        n_desc = 0; n_sts = 0; t_aw = -1; t_desc = -1; beats = bytes / (`DW / 8); frames = n;
        desc.len <= 20'(bytes); desc_v <= 1;
        do @(posedge clk); while (!(desc_r && n_desc == n - 1));
        desc_v <= 0;
        for (int i = 0; n_sts != n; i++) begin
            if (i > 200000) $fatal(1, "no status");
            @(posedge clk);
        end
        if (n_err != 0 || n_aw != n_wl) $fatal(1, "wrong status or bursts");
        if (n == 1) $display("LAT %s %0dB to AW %0d", what, bytes, t_aw - t_desc);
        $display("LAT %s %0dB to end %0d", what, bytes, cyc - t_desc);
    endtask
    initial begin
        repeat (5) @(posedge clk);
        rst <= 0;
        go("one", 1, 64); go("one", 1, 4096); go("run", 100, 16); go("run", 100, 64); go("run", 100, 1024);
        $finish;
    end
endmodule
