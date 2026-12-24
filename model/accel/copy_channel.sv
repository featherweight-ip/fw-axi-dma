// An accelerator in the place of model/system/copy_channel.sv: same parameters and ports, but a whole job is one step. The bytes move at once
// in the shared memory object (model/mem_if.sv), after the time that such a copy takes there; the AXI channels carry nothing. A library of its own;
// a `config` chooses it with `cell` or `instance .. use accel.copy_channel` (checks/csw/pick.py). For Verilator only.
// The object is the instance `shared` in a module above, as for model/object/ram.sv; the memories must be on it too (`memory=object`).
// It claims source and destination from the start of a job until just before `done`, so whoever touches them in between is reported.
// Not for jobs that fail in the detailed channel (an end outside the memory): the object reports them and the run stops, so `error` is always 0.
// The same goes for a source and a destination that overlap. Run such jobs with the detailed channel.
module copy_channel
    import rd_eng_top_types_pkg::*;
    import wr_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0
) (
    input logic clk,
    input logic rst,
    rv_if.cons  job,    // copy_job_t
    rv_if.prod  done,   // copy_done_t
    rv_if.prod  ar,     // these five: unused
    rv_if.cons  r,
    rv_if.prod  aw,
    rv_if.prod  w,
    rv_if.cons  b
);
    import sys_types_pkg::*;
    localparam int STRB = ($bits(wr_w_t) - 1) / 9;          // bytes of a bus word: data + strb + last
    localparam bit [31:0] LOW = UNAL ? 32'd0 : 32'(STRB - 1);   // address bits that the aligned engines do not look at

    int who;    // our number in the object
    initial who = shared.enter($sformatf("%m"));

    always begin
        copy_job_t  j;
        copy_done_t d;
        bit [31:0]  src, dst;

        job.get(j);
        src = j.src & ~LOW;
        dst = j.dst & ~LOW;
        if (j.len != 0) begin
            shared.claim(who, src, 33'(j.len), mem_pkg::SHARE);
            shared.claim(who, dst, 33'(j.len), mem_pkg::EXCLUSIVE);
            shared.busy(who, dst, src, 33'(j.len));
            shared.copy(who, dst, src, 33'(j.len));
            shared.release_(who, src, 33'(j.len));
            shared.release_(who, dst, 33'(j.len));
        end
        d.tag   = j.tag;
        d.error = 4'd0;
        done.put(d);
    end
endmodule
