// An accelerator in the place of model/system/copy_channel.sv: same parameters and ports, but a whole job is one step. The bytes move at once
// in the shared memory object (model/mem_if.sv), after the time that such a copy takes there; the AXI channels carry nothing. A library of its own;
// a `config` chooses it with `cell` or `instance .. use accel.copy_channel` (checks/csw/pick.py). For Verilator only, so far.
// The object is the instance `shared` in a module above, as for model/object/ram.sv; the memories must be on it too (`memory=object`).
// It claims source and destination from the clock in which it takes the job until just before `done`, so whoever touches them in between is
// reported. It takes a job while up to shared.ROOM others are under way; one that still waits in the channel `job` is not claimed yet.
// A job whose source an earlier job of the same channel has yet to write is reported too: the detailed channel would read it too early.
// Not for jobs that fail in the detailed channel (an end outside the memory): the object reports them and the run stops, so `error` is always 0.
// The same goes for a source and a destination that overlap. Run such jobs with the detailed channel.
//
// Three parts in a row, so that the jobs overlap as in the detailed channel; each is one process that only uses channels and the object. `free`
// gives a place back for each finished job.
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

    rv_if #(.T(copy_step_t)) claimed (clk, rst);
    rv_if #(.T(copy_step_t)) timed   (clk, rst);
    rv_if #(.T(bit))         free    (clk, rst);

    bit [7:0] who;      // our number in the object
    initial who = 8'(shared.enter($sformatf("%m")));
    initial if (shared.ROOM > 2 * free.D) $fatal(1, "%m: `free` has no room for %0d jobs under way", shared.ROOM);

    take_job #(.STRB(UNAL ? 1 : STRB)) take  (.clk(clk), .rst(rst), .who(who), .job(job), .free(free), .out(claimed));
    time_job                           count (.clk(clk), .rst(rst), .in(claimed), .out(timed));
    do_job                             work_ (.clk(clk), .rst(rst), .in(timed), .done(done), .free(free));
endmodule
