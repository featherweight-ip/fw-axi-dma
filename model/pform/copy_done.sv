// Copy control, second half, P-form. Same function as model/gform/copy_done.sv: one `done` for each job, in the order of the jobs,
// with the read engine's error first.
module copy_done (
    input logic clk,
    input logic rst,
    rv_if.cons  ent,    // copy_ent_t
    rv_if.cons  rd,     // rd_sts_t
    rv_if.cons  wr,     // wr_sts_t
    rv_if.prod  done    // copy_done_t
);
    import rd_eng_top_types_pkg::*;
    import wr_eng_top_types_pkg::*;
    import sys_types_pkg::*;

    always begin
        copy_ent_t  e;
        rd_sts_t    r;
        wr_sts_t    w;
        copy_done_t d;

        ent.get(e);
        d.tag   = e.tag;
        d.error = 4'd0;
        if (!e.none) begin
            rd.get(r);
            wr.get(w);
            d.error = r.error != 0 ? r.error : w.error;
        end
        done.put(d);
    end
endmodule
