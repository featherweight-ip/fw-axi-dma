// Cycles of the read engine alone. Memory accepts every AR and gives its first beat 10 cycles later, then a beat a cycle;
// the stream and status are always taken. "one" descriptors start on an idle engine; "run" is 100 descriptors in a row.
module tb;
    import rd_eng_top_types_pkg::*;
    logic clk = 0, rst = 1;
    always #5 clk = ~clk;
    logic ar_v, desc_v = 0, desc_r, ax_v, r_v, r_r, sts_v;
    rd_ar_t ar; rd_desc_t desc = '0; rd_axis_t ax; rd_r_t r = '0; rd_sts_t sts;
    rd_eng_top dut (.clk, .rst, .a_ar_valid(ar_v), .a_ar_ready(1'b1), .a_ar_data(ar), .a_desc_valid(desc_v), .a_desc_ready(desc_r),
        .a_desc_data(desc), .d_axis_valid(ax_v), .d_axis_ready(1'b1), .d_axis_data(ax), .d_r_valid(r_v), .d_r_ready(r_r),
        .d_r_data(r), .d_sts_valid(sts_v), .d_sts_ready(1'b1), .d_sts_data(sts));

    int cyc = 0, t_desc = -1, t_ar = -1, n_sts = 0, n_desc = 0, left = 0;
    int due[$], len[$];
    assign r_v = left != 0;
    always @(posedge clk) begin
        cyc <= cyc + 1;
        if (!rst) begin
            if (desc_v && t_desc < 0) t_desc <= cyc;     // offered, not taken: some engines take it when they are done
            if (desc_v && desc_r) n_desc <= n_desc + 1;
            if (ar_v) begin due.push_back(cyc + 10); len.push_back(int'(ar.len) + 1); if (t_ar < 0) t_ar <= cyc; end
            if (sts_v) n_sts <= n_sts + 1;
            if (left != 0 ? (left == 1 && r_r) : 1) begin
                if (due.size() != 0 && due[0] <= cyc) begin left <= len.pop_front(); void'(due.pop_front()); end
                else left <= 0;
            end else if (r_r) left <= left - 1;
        end
    end

    task automatic go(input string what, input int n, input int bytes);
        repeat (50) @(posedge clk);
        n_desc = 0; n_sts = 0; t_ar = -1; t_desc = -1;
        desc.len <= 20'(bytes); desc_v <= 1;
        do @(posedge clk); while (!(desc_r && n_desc == n - 1));
        desc_v <= 0;
        for (int i = 0; n_sts != n; i++) begin
            if (i > 200000) $fatal(1, "no status");
            @(posedge clk);
        end
        if (n == 1) $display("LAT %s %0dB to AR %0d", what, bytes, t_ar - t_desc);
        $display("LAT %s %0dB to end %0d", what, bytes, cyc - t_desc);
    endtask
    initial begin
        repeat (5) @(posedge clk);
        rst <= 0;
        go("one", 1, 64); go("one", 1, 4096); go("run", 100, 16); go("run", 100, 64); go("run", 100, 1024);
        $finish;
    end
endmodule
