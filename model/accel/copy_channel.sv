// An accelerator in the place of model/system/copy_channel.sv: same parameters and ports, but a whole job is one step. The bytes move at once
// in the shared memory object (model/mem_if.sv), after the time that such a copy takes there; the AXI channels carry nothing. A library of its own;
// a `config` chooses it with `cell` or `instance .. use accel.copy_channel` (checks/csw/pick.py). For Verilator only.
// The object is the instance `shared` in a module above, as for model/object/ram.sv; the memories must be on it too (`memory=object`).
// It claims source and destination from the clock in which it takes the job until just before `done`, so whoever touches them in between is
// reported. It takes a job while up to shared.ROOM others are under way; one that still waits in the channel `job` is not claimed yet.
// A job whose source an earlier job of the same channel has yet to write is reported too: the detailed channel would read it too early.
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

    // Three processes, so that the jobs overlap as in the detailed channel: the first one takes a job and claims its bytes, the second one lets the
    // object count the time of its reads, the third one does the job when its time is over. At most shared.ROOM jobs are under way, and one waits.
    localparam int MOST = 16;
    typedef struct packed {
        copy_job_t j;
        bit [31:0] src, dst;
    } ent_t;
    ent_t      ents [MOST];
    bit [63:0] over [MOST];             // when a job is over
    int        taken, timed, finished;  // jobs so far: taken from `job`, `over` known, `done` put
    initial if (shared.ROOM > MOST) $fatal(1, "%m: not for more than %0d jobs at once", MOST);

    always begin : take_jobs
        ent_t      e;
        static int i;                   // like `taken`, but without the delay of a nonblocking assignment

        job.get(e.j);
        e.src = e.j.src & ~LOW;
        e.dst = e.j.dst & ~LOW;
        if (e.j.len != 0) begin             // the destination first: so a source that overlaps it, or that of an earlier job, is reported
            shared.claim(who, e.dst, 33'(e.j.len), mem_pkg::EXCLUSIVE);
            shared.claim(who, e.src, 33'(e.j.len), mem_pkg::SHARE);
        end
        while (i - finished >= shared.ROOM) @(posedge clk);
        ents[i % MOST] <= e;
        i = i + 1;
        taken <= i;
    end

    always begin : time_jobs
        ent_t      e;
        bit [63:0] t;
        static int i;

        while (taken == i) @(posedge clk);
        e = ents[i % MOST];
        t = shared.now;
        if (e.j.len != 0) shared.move(who, e.dst, e.src, 33'(e.j.len), t);
        over[i % MOST] <= t;
        i = i + 1;
        timed <= i;
    end

    always begin : do_jobs
        ent_t       e;
        copy_done_t d;
        static int  i;

        while (taken == i) @(posedge clk);
        e = ents[i % MOST];
        if (e.j.len != 0) begin
            while (timed == i) @(posedge clk);
            shared.until_(over[i % MOST]);
            shared.copy(who, e.dst, e.src, 33'(e.j.len));
            shared.release_(who, e.src, 33'(e.j.len));
            shared.release_(who, e.dst, 33'(e.j.len));
        end
        d.tag   = e.j.tag;
        d.error = 4'd0;
        done.put(d);
        i = i + 1;
        finished <= i;
        repeat (2) @(posedge clk);      // whoever sees `done` finds the bytes of this job, not yet those of the next one
    end
endmodule
