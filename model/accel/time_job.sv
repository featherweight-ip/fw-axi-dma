// Second part of the accelerator (copy_channel.sv): the object counts the time of the job's reads; `over` says when its last write is done.
module time_job (
    input logic clk,
    input logic rst,
    rv_if.cons  in,     // copy_step_t
    rv_if.prod  out     // copy_step_t
);
    import sys_types_pkg::*;

    always begin
        copy_step_t e;
        bit [63:0]  t;

        in.get(e);
        if (e.len != 0) begin
            shared.move(32'(e.who), e.dst, e.src, 33'(e.len), t);
            e.over = t;
        end
        out.put(e);
    end
endmodule
