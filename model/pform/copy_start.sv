// Copy control, first half, P-form. Same function as model/gform/copy_start.sv: a descriptor to each engine and an entry to
// `copy_done`; for a job of length 0 the entry only.
module copy_start (
    input logic clk,
    input logic rst,
    rv_if.cons  job,    // copy_job_t
    rv_if.prod  rd,     // rd_desc_t
    rv_if.prod  wr,     // wr_desc_t
    rv_if.prod  ent     // copy_ent_t
);
    import rd_eng_top_types_pkg::*;
    import wr_eng_top_types_pkg::*;
    import sys_types_pkg::*;

    always begin
        copy_job_t j;
        rd_desc_t  r;
        wr_desc_t  w;
        copy_ent_t e;

        job.get(j);
        e.tag  = j.tag;
        e.none = j.len == 0;
        ent.put(e);
        if (j.len != 0) begin
            r.addr = j.src;
            r.len  = j.len;
            r.tag  = j.tag;
            r.id   = 8'd0;
            r.dest = 8'd0;
            r.user = 1'b0;
            rd.put(r);
            w.addr = j.dst;
            w.len  = j.len;
            w.tag  = j.tag;
            wr.put(w);
        end
    end
endmodule
