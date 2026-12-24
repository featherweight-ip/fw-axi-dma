// The time of copies in model/mem_if.sv (run by mem.py). Up to three jobs at once, each in a module that does what an accelerator does, against
// the clocks worked out by hand from the rules in mem_if.sv. Here: 10 clocks of latency, words of 4 bytes, turns of 1024 bytes = 256 clocks,
// 4 RAMs of 64 KB. All clocks count from the start of the scene.
module runner #(parameter int ID = 0) (
    input logic      clk,
    input int        t,        // the clock in the scene
    input logic      on,       // this scene has a job for us
    input int        t0,       // that starts in this clock
    input bit [31:0] dst, src,
    input int        len,
    output int       t_end,    // when it was over
    mem_if.user      mem
);
    initial forever begin
        @(posedge clk);
        if (on && t == t0) begin
            mem.claim(ID, src, 33'(len), mem_pkg::SHARE);
            mem.claim(ID, dst, 33'(len), mem_pkg::EXCLUSIVE);
            mem.busy(ID, dst, src, 33'(len));
            t_end = t;
            mem.copy(ID, dst, src, 33'(len));
            mem.release_(ID, src, 33'(len));
            mem.release_(ID, dst, 33'(len));
        end
    end
endmodule

module tb_busy;
    localparam int J = 3;
    typedef struct {int t0; bit [31:0] dst; bit [31:0] src; int len; int t_end;} job_t;
    localparam job_t NONE = '{-1, 0, 0, 0, 0};

    logic clk;
    initial begin
        clk = 1'b0;
        forever #5 clk = !clk;
    end
    int   t;
    always_ff @(posedge clk) t <= t_clear ? 0 : t + 1;
    logic t_clear = 1'b1;

    mem_if #(.AW(18), .DW(32), .PARTIES(J), .STOP(1'b0), .PORT_AW(16), .LATENCY(10), .SLICE(1024)) o (.clk(clk));

    job_t jobs [J];
    int   t_end [J];
    for (genvar i = 0; i < J; i++) begin : g
        runner #(.ID(i)) u (.clk, .t, .on(!t_clear && jobs[i].t0 >= 0), .t0(jobs[i].t0), .dst(jobs[i].dst), .src(jobs[i].src), .len(jobs[i].len),
                            .t_end(t_end[i]), .mem(o));
    end

    int bad, n_scenes;
    task automatic scene(input string what, input job_t a, input job_t b, input job_t c);
        @(negedge clk);
        for (int i = 0; i < 2**18; i++) o.poke(32'(i), 8'(i * 7 + (i >> 8) * 3 + n_scenes));
        jobs = '{a, b, c};
        t_clear = 1'b0;
        repeat (3000) @(negedge clk);
        t_clear = 1'b1;
        foreach (jobs[i]) if (jobs[i].t0 >= 0) begin
            if (t_end[i] != jobs[i].t_end) begin
                bad++;
                $display("BAD %s: job %0d is over at %0d, expected %0d", what, i, t_end[i], jobs[i].t_end);
            end
            for (int k = 0; k < jobs[i].len; k++) begin
                int s;
                s = int'(jobs[i].src) + k;
                if (o.peek(jobs[i].dst + k) != 8'(s * 7 + (s >> 8) * 3 + n_scenes)) bad++;
            end
        end
        if (o.n_reports != 0 || o.n_held != 0) begin bad++; $display("BAD %s: %0d reports, %0d claims left", what, o.n_reports, o.n_held); end
        n_scenes++;
    endtask

    initial begin
        int from;
        //                            start dst       src     bytes  over
        scene("alone",             '{0, 32'h10000, 32'h00000, 4096, 1034}, NONE, NONE);      // 10 + 1024 words
        scene("alone, later",      '{7, 32'h10000, 32'h00000, 4, 18}, NONE, NONE);           // 7 + 10 + 1
        scene("no bytes",          '{0, 32'h10000, 32'h00000, 0, 10}, NONE, NONE);
        scene("source unaligned",  '{0, 32'h10000, 32'h00103, 32, 19}, NONE, NONE);          // reads 9 words, writes 8
        scene("target unaligned",  '{0, 32'h10003, 32'h00100, 32, 19}, NONE, NONE);          // reads 8, writes 9
        scene("two slices, unaligned", '{0, 32'h10000, 32'h00001, 2048, 523}, NONE, NONE);   // 257 words, then 256: the shared word counts once
        // Turns of 256: A 10..266, B 266..522, A 522..778, B 778..1034.
        scene("one read port",     '{0, 32'h10000, 32'h00000, 2048, 778}, '{1, 32'h20000, 32'h08000, 2048, 1034}, NONE);
        scene("one write port",    '{0, 32'h00000, 32'h10000, 2048, 778}, '{1, 32'h08000, 32'h20000, 2048, 1034}, NONE);
        // B asks at 110, gets 266..282; A goes on at 282 for 768 more.
        scene("short behind long", '{0, 32'h10000, 32'h00000, 4096, 1050}, '{100, 32'h20000, 32'h08000, 64, 282}, NONE);
        scene("four ports",        '{0, 32'h10000, 32'h00000, 2048, 522}, '{1, 32'h30000, 32'h20000, 2048, 523}, NONE);
        scene("there and back",    '{0, 32'h10000, 32'h00000, 2048, 522}, '{1, 32'h08000, 32'h18000, 2048, 523}, NONE);
        scene("in one RAM",        '{0, 32'h08000, 32'h00000, 2048, 522}, NONE, NONE);
        // A: 512 bytes in one RAM, 10..138, then waits for B (11..267) in the next one: 267..395.
        scene("source crosses",    '{0, 32'h20000, 32'h0fe00, 1024, 395}, '{1, 32'h30000, 32'h18000, 1024, 267}, NONE);
        scene("target crosses",    '{0, 32'h0fe00, 32'h20000, 1024, 395}, '{1, 32'h18000, 32'h30000, 1024, 267}, NONE);
        // B reads RAM 2 at 11..267 though its write must wait for A until 266; so C reads RAM 2 from 267.
        scene("write waits",       '{0, 32'h10000, 32'h00000, 1024, 266}, '{1, 32'h18000, 32'h20000, 1024, 522}, '{2, 32'h30000, 32'h28000, 1024, 523});
        // B reads at 266 behind A, so it writes to RAM 2 at 266..522, and C after it.
        scene("read waits",        '{0, 32'h10000, 32'h00000, 1024, 266}, '{1, 32'h20000, 32'h08000, 1024, 522}, '{2, 32'h28000, 32'h30000, 1024, 778});
        // Three on one port: A 10, B 266, C 522, A 778, B 1034, C 1290 .. 1546.
        scene("three in turn",     '{0, 32'h10000, 32'h00000, 2048, 1034}, '{1, 32'h20000, 32'h04000, 2048, 1290}, '{2, 32'h30000, 32'h08000, 2048, 1546});

        @(posedge clk);
        from = int'($time);
        o.busy(0, 32'h3fff0, 32'h00000, 33'd17);     // one byte too many: reported, takes no time
        if (int'($time) != from || o.n_reports != 1 || o.r_what != o.OUTSIDE) begin bad++; $display("BAD outside"); end
        $display("%0d scenes", n_scenes);
        if (bad == 0) $display("PASS");
        else $display("FAIL");
        $finish;
    end
endmodule
