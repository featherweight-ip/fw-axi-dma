// Items between the copy channels and the memories: those of the engines (model/rd_eng_top_types_pkg.sv) with the number of the
// channel they belong to, which is the AXI ID. The engines do not see it: the arbiter adds it and the router takes it away.
package sys_types_pkg;
  import rd_eng_top_types_pkg::*;

  localparam int CHW = 3;   // up to 8 channels

  typedef struct packed {
    bit [CHW-1:0] ch;
    rd_ar_t ar;
  } sys_ar_t;

  typedef struct packed {
    bit [CHW-1:0] ch;
    rd_r_t r;
  } sys_r_t;

endpackage : sys_types_pkg
