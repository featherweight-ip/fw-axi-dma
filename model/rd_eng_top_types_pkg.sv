// Channel item types of the read engine. `DW and `AW are the bus widths (the bench's macros).
`ifndef DW
`define DW 32
`endif
`ifndef AW
`define AW 16
`endif
package rd_eng_top_types_pkg;

  localparam int BS  = $clog2(`DW / 8);   // byte offset within a beat
  localparam int CCW = 20 - BS + 1;       // beat count of a 20-bit byte length

  typedef struct packed {
    bit [`AW-1:0] addr;
    bit [7:0] len;
  } rd_ar_t;

  typedef struct packed {
    bit [BS-1:0] offset;
    bit [BS-1:0] last_cycle_offset;
    bit [CCW-1:0] in_cycles;
    bit [CCW-1:0] out_cycles;
    bit bubble;
    bit [7:0] tag;
    bit [7:0] id;
    bit [7:0] dest;
    bit user;
  } rd_cmd_t;

  typedef struct packed {
    bit [`AW-1:0] addr;
    bit [19:0] len;
    bit [7:0] tag;
    bit [7:0] id;
    bit [7:0] dest;
    bit user;
  } rd_desc_t;

  typedef struct packed {
    bit [`DW-1:0] data;
    bit [`DW/8-1:0] keep;
    bit last;
    bit [7:0] id;
    bit [7:0] dest;
    bit user;
  } rd_axis_t;

  typedef struct packed {
    bit [`DW-1:0] data;
    bit [1:0] resp;
  } rd_r_t;

  typedef struct packed {
    bit [7:0] tag;
    bit [3:0] error;
  } rd_sts_t;

endpackage : rd_eng_top_types_pkg
