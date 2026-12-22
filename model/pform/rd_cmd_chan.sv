// Read command channel rd_addr.cmd -> rd_data.cmd: a depth-1 slot, as the
// class rd_cmd_chan (rd_eng_pkg.sv).
module rd_cmd_chan (input logic clk, input logic rst, rv_if.cons i, rv_if.prod o);
    rv_slot #(rd_eng_top_types_pkg::rd_cmd_t) u_slot (.clk(clk), .rst(rst), .i(i), .o(o));
endmodule
