// Read engine, data side, G-form on the library rv_if. Same function as model/pform/rd_data.sv.
// The command is held in cmd until its last AXIS beat is loaded (lock-out).
module rd_data #(parameter bit UNAL = 1'b0) (
    input logic clk,
    input logic rst,
    rv_if.cons  cmd,    // rd_cmd_t
    rv_if.cons  r,      // rd_r_t
    rv_if.prod  axis,   // rd_axis_t
    rv_if.prod  sts     // rd_sts_t
);
    import rd_eng_top_types_pkg::*;
    localparam int DW = $bits(rd_r_t) - 2;
    localparam int LEN_W = 20;
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int OW = BS;
    localparam int CCW = LEN_W - BS + 1;
    localparam bit [OW-1:0] OFF_MASK = UNAL ? OW'(STRB - 1) : '0;

    rd_cmd_t c;
    assign c = cmd.item;
    wire [OW:0] sh  = (OW+1)'(STRB) - (OW+1)'(c.offset & OFF_MASK);
    wire [OW:0] ksh = ((OW+1)'(STRB) - (OW+1)'(c.last_cycle_offset)) & (OW+1)'(STRB - 1);

    bit            run;       // why: S  command started (its loop state is set)
    bit            bub;       // why: S  the bubble beat is still to take
    bit [CCW-1:0]  in_left;   // why: S  R beats
    bit            in_act;    // why: S  R beats still to take
    bit [CCW-1:0]  out_left;  // why: S  AXIS beats after the next one
    bit [1:0]      rresp;     // why: F  error sticky over the command
    bit [DW-1:0]   rd, save;  // why: F  unaligned merge carries the previous beat

    always_ff @(posedge clk)
        if (rst) run <= 1'b0;
        else begin
            if (cmd.has && !run) begin : start
                bub      <= UNAL && c.bubble;
                in_left  <= c.in_cycles;
                in_act   <= 1'b1;
                out_left <= c.out_cycles;
                rresp    <= 2'b00;
                run      <= 1'b1;
            end
            if (run && bub && r.has) begin : bubble
                if (r.item.resp[1]) rresp <= r.item.resp;
                save <= r.item.data; rd <= r.item.data;
                in_act <= in_left != 0; in_left <= in_left - 1;
                bub <= 1'b0;
                r.pop();
            end
            if (run && !bub && axis.room && (out_left != 0 || sts.room) && (!in_act || r.has)) begin : beat
                bit [DW-1:0] dd;
                bit [1:0]    rr;
                bit          last;
                dd = in_act ? r.item.data : rd;
                rr = in_act && r.item.resp[1] ? r.item.resp : rresp;
                last = out_left == 0;
                if (in_act) begin
                    r.pop();
                    in_act <= in_left != 0; in_left <= in_left - 1;
                end
                axis.load('{data: DW'({dd, save} >> {sh, 3'b000}), keep: {STRB{1'b1}} >> (last ? ksh : '0),
                            last: last, id: c.id, dest: c.dest, user: c.user});
                rd <= dd; save <= dd; rresp <= rr;
                if (last) begin
                    sts.load('{tag: c.tag, error: {1'b0, rr[1], 1'b0, rr[1] & rr[0]}});
                    run <= 1'b0;
                    cmd.pop();
                end else out_left <= out_left - 1;
            end
        end
endmodule
