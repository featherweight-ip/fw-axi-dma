// Items between the copy channels and the memories: those of the engines (model/{rd,wr}_eng_top_types_pkg.sv) with the number of the
// channel they belong to, which is the AXI ID. The engines do not see it: the arbiter adds it and the router takes it away.
package sys_types_pkg;
  import rd_eng_top_types_pkg::rd_ar_t, rd_eng_top_types_pkg::rd_r_t;
  import wr_eng_top_types_pkg::wr_aw_t, wr_eng_top_types_pkg::wr_b_t;

  localparam int CHW = 3;   // up to 8 channels

  typedef struct packed {
    bit [CHW-1:0] ch;
    rd_ar_t ar;
  } sys_ar_t;

  typedef struct packed {
    bit [CHW-1:0] ch;
    rd_r_t r;
  } sys_r_t;

  typedef struct packed {
    bit [CHW-1:0] ch;
    wr_aw_t aw;
  } sys_aw_t;

  typedef struct packed {
    bit [CHW-1:0] ch;
    wr_b_t r;             // named as in sys_r_t: r_route takes both
  } sys_b_t;

  // A copy job, its end, and what `copy_start` tells `copy_done` about it.
  typedef struct packed {
    bit [$bits(rd_ar_t)-9:0] src;   // an address, as rd_ar_t.addr
    bit [$bits(rd_ar_t)-9:0] dst;
    bit [19:0] len;                 // bytes; 0: nothing to do
    bit [7:0]  tag;
  } copy_job_t;

  typedef struct packed {
    bit [7:0] tag;
    bit [3:0] error;                // 0, or that of the read engine (4, 5), or that of the write engine (6, 7)
  } copy_done_t;

  typedef struct packed {
    bit [7:0] tag;
    bit       none;                 // length 0: the engines have not been asked
  } copy_ent_t;


  // Only in the accelerator (model/accel): a job on its way through the parts, with its number in the memory object and the clock in which it is over.
  typedef struct packed {
    bit [7:0]  who;
    bit [31:0] src;
    bit [31:0] dst;
    bit [19:0] len;
    bit [7:0]  tag;
    bit [63:0] over;
  } copy_step_t;
endpackage : sys_types_pkg
