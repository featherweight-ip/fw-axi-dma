// Third part of the accelerator (copy_channel.sv): copies the bytes when the job's time is over, gives up the claims, and says `done`.
module do_job (
    input logic clk,
    input logic rst,
    rv_if.cons  in,     // copy_step_t
    rv_if.prod  done,   // copy_done_t
    rv_if.prod  free    // bit: a job is finished
);
    import sys_types_pkg::*;

    always begin
        copy_step_t e;
        copy_done_t d;

        in.get(e);
        if (e.len != 0) begin
            shared.until_(e.over);
            shared.copy(32'(e.who), e.dst, e.src, 33'(e.len));
            shared.release_(32'(e.who), e.src, 33'(e.len));
            shared.release_(32'(e.who), e.dst, 33'(e.len));
        end
        d.tag   = e.tag;
        d.error = 4'd0;
        done.put(d);
        free.put(1'b1);
        shared.until_(shared.now + 64'd2);      // whoever sees `done` finds the bytes of this job, not yet those of the next one
    end
endmodule
