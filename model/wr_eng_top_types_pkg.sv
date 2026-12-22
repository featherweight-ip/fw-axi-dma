// Channel item types of the write engine. `DW and `AW are the bus widths (the bench's macros).
`ifndef DW
`define DW 32
`endif
`ifndef AW
`define AW 16
`endif
package wr_eng_top_types_pkg;

  localparam int BS  = $clog2(`DW / 8);   // byte offset within a beat

  typedef struct packed {
    bit [`AW-1:0] addr;
    bit [7:0] len;
  } wr_aw_t;

  typedef struct packed {
    bit [`DW-1:0] data;
    bit [`DW/8-1:0] keep;
    bit last;
    bit [7:0] id;
    bit [7:0] dest;
    bit user;
  } wr_axis_t;

  typedef struct packed {
    bit [`AW-1:0] addr;
    bit [19:0] len;
    bit [7:0] tag;
  } wr_desc_t;

  typedef struct packed {
    bit [19:0] len;
    bit [7:0] tag;
    bit [7:0] id;
    bit [7:0] dest;
    bit user;
    bit last;
  } wr_ent_t;

  typedef struct packed {
    bit [`DW-1:0] data;
    bit [`DW/8-1:0] strb;
    bit last;
  } wr_w_t;

  typedef struct packed {
    bit [1:0] resp;
  } wr_b_t;

  typedef struct packed {
    bit [19:0] len;
    bit [7:0] tag;
    bit [7:0] id;
    bit [7:0] dest;
    bit user;
    bit [3:0] error;
  } wr_sts_t;

endpackage : wr_eng_top_types_pkg
