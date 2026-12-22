// Read engine, address side, G-form on the library rv_if. Same function as model/pform/rd_addr.sv.
// The "before" of the overlap rule: the command is loaded first, then the ARs start.
module rd_addr #(parameter bit UNAL = 1'b0) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,   // rd_desc_t
    rv_if.prod  cmd,    // rd_cmd_t
    rv_if.prod  ar      // rd_ar_t
);
    import rd_eng_top_types_pkg::*;
    localparam int DW = $bits(rd_r_t) - 2;
    localparam int AW = $bits(rd_ar_t) - 8;
    localparam int LEN_W = 20;
    localparam int STRB = DW / 8;
    localparam int BS = $clog2(STRB);
    localparam int OW = BS;
    localparam int CCW = LEN_W - BS + 1;
    localparam int MAXB = 16 << BS;
    localparam bit [LEN_W-1:0] OFF_MASK = UNAL ? LEN_W'(STRB - 1) : '0;
    localparam bit [AW-1:0] ADDR_MASK = UNAL ? '1 : ({AW{1'b1}} << BS);

    function automatic bit [LEN_W-1:0] burst_of(bit [AW-1:0] a, bit [LEN_W-1:0] left);
        bit [LEN_W-1:0] off, to_4k, b;
        off = LEN_W'(a) & OFF_MASK;
        to_4k = LEN_W'(13'h1000 - {1'b0, a[11:0]});
        b = LEN_W'(MAXB) - off;
        if (left < b) b = left;
        if (to_4k < b) b = to_4k;
        return b;
    endfunction

    rd_desc_t d;
    assign d = desc.item;
    wire [LEN_W-1:0] d_off = LEN_W'(d.addr) & OFF_MASK;
    wire [OW-1:0]    c_off = OW'(LEN_W'(STRB) - d_off) & OW'(OFF_MASK);

    bit             cmd_done;  // why: S  this descriptor's command is loaded
    bit             run;       // why: S  this descriptor's ARs started
    bit [AW-1:0]    addr;      // why: S  next AR
    bit [LEN_W-1:0] left;      // why: S  bytes not yet in an AR

    always_ff @(posedge clk)
        if (rst) begin
            cmd_done <= 1'b0; run <= 1'b0;
        end else begin
            if (desc.has && !cmd_done && cmd.room) begin : issue_cmd
                cmd.load('{offset: c_off, bubble: c_off != 0, last_cycle_offset: d.len[OW-1:0],
                           in_cycles: CCW'((d.len + d_off - 1) >> BS), out_cycles: CCW'((d.len - 1) >> BS),
                           tag: d.tag, id: d.id, dest: d.dest, user: d.user});
                cmd_done <= 1'b1;
            end
            if (desc.has && !run && cmd_done) begin : start
                addr <= d.addr & ADDR_MASK;
                left <= d.len;
                run  <= 1'b1;
            end
            if (run && left != 0 && ar.room) begin : issue_ar
                bit [LEN_W-1:0] b;
                b = burst_of(addr, left);
                ar.load('{addr: addr, len: 8'((b + (LEN_W'(addr) & OFF_MASK) - 1) >> BS)});
                addr <= addr + AW'(b);
                left <= left - b;
            end
            if (run && left == 0 && cmd_done) begin : finish
                run <= 1'b0;
                cmd_done <= 1'b0;
                desc.pop();
            end
        end
endmodule
