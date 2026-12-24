// First part of the accelerator (copy_channel.sv): takes a job, claims its bytes at once, and passes it on when fewer than shared.ROOM jobs are under way.
module take_job #(
    parameter int STRB = 1      // addresses are rounded down to this many bytes: the aligned engines do not look at the low bits
) (
    input logic     clk,
    input logic     rst,
    input bit [7:0] who,
    rv_if.cons      job,    // copy_job_t
    rv_if.cons      free,   // bit: a job is finished
    rv_if.prod      out     // copy_step_t
);
    import sys_types_pkg::*;
    localparam bit [31:0] LOW = 32'(STRB - 1);

    bit [7:0] used;     // places given out for the first time; after that each job waits for one that comes back

    always begin
        copy_job_t  j;
        copy_step_t e;
        bit         f;

        job.get(j);
        e.who  = who;
        e.src  = j.src & ~LOW;
        e.dst  = j.dst & ~LOW;
        e.len  = j.len;
        e.tag  = j.tag;
        e.over = 64'd0;
        if (e.len != 0) begin               // the destination first: so a source that overlaps it, or that of an earlier job, is reported
            shared.claim(32'(e.who), e.dst, 33'(e.len), mem_pkg::EXCLUSIVE);
            shared.claim(32'(e.who), e.src, 33'(e.len), mem_pkg::SHARE);
        end
        if (32'(used) < shared.ROOM) used = used + 8'd1;
        else free.get(f);
        out.put(e);
    end
endmodule
