// The original read engine (verilog-axi, axi_dma_rd.v, unchanged) in the place of ours: the ports of `system/rd_engine.sv`, whose
// name it has, so the list of files chooses. Only adapts: a channel's buffer gives the core its valid and data or its ready.
// The core's status has no ready. So a descriptor goes in only while there is a place for its status (`due`), and none gets lost.
// Not for descriptors of length 0, with which the core never ends; `copy_start` sends none.
module rd_engine
    import rd_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0,
    parameter int LOG2 = 3              // 2**LOG2 descriptors under way
) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,
    rv_if.prod  ar,
    rv_if.cons  r,
    rv_if.prod  axis,
    rv_if.prod  sts
);
    typedef bit [LOG2:0] cnt_t;         // one bit more than an index: full and empty differ

    localparam int SIZE = 2**LOG2;

    rd_ar_t   c_ar;
    rd_axis_t c_axis;
    rd_sts_t  c_sts;
    logic     desc_valid, desc_ready, ar_valid, r_ready, axis_valid, sts_valid;

    rd_sts_t ends [SIZE];
    cnt_t    due;       // why: S  descriptors that went in
    cnt_t    put;       // why: S  statuses that came
    cnt_t    got;       // why: S  statuses that left

    assign desc_valid = desc.has && cnt_t'(due - got) != cnt_t'(SIZE);

    axi_dma_rd #(.AXI_DATA_WIDTH(`DW), .AXI_ADDR_WIDTH(`AW), .AXIS_ID_ENABLE(1), .AXIS_DEST_ENABLE(1), .ENABLE_UNALIGNED(UNAL)) core (
        .clk(clk), .rst(rst), .enable(1'b1),
        .s_axis_read_desc_addr(desc.item.addr), .s_axis_read_desc_len(desc.item.len), .s_axis_read_desc_tag(desc.item.tag),
        .s_axis_read_desc_id(desc.item.id), .s_axis_read_desc_dest(desc.item.dest), .s_axis_read_desc_user(desc.item.user),
        .s_axis_read_desc_valid(desc_valid), .s_axis_read_desc_ready(desc_ready),
        .m_axis_read_desc_status_tag(c_sts.tag), .m_axis_read_desc_status_error(c_sts.error), .m_axis_read_desc_status_valid(sts_valid),
        .m_axis_read_data_tdata(c_axis.data), .m_axis_read_data_tkeep(c_axis.keep), .m_axis_read_data_tlast(c_axis.last),
        .m_axis_read_data_tid(c_axis.id), .m_axis_read_data_tdest(c_axis.dest), .m_axis_read_data_tuser(c_axis.user),
        .m_axis_read_data_tvalid(axis_valid), .m_axis_read_data_tready(axis.room),
        .m_axi_arid(), .m_axi_araddr(c_ar.addr), .m_axi_arlen(c_ar.len), .m_axi_arsize(), .m_axi_arburst(),
        .m_axi_arlock(), .m_axi_arcache(), .m_axi_arprot(), .m_axi_arvalid(ar_valid), .m_axi_arready(ar.room),
        .m_axi_rid(8'd0), .m_axi_rdata(r.item.data), .m_axi_rresp(r.item.resp),
        .m_axi_rlast(1'b0),             // the core does not read it
        .m_axi_rvalid(r.has), .m_axi_rready(r_ready));

    always_ff @(posedge clk)
        if (rst) begin
            due <= '0;
            put <= '0;
            got <= '0;
        end else begin
            if (desc_valid && desc_ready) begin
                desc.pop();
                due <= due + cnt_t'(1);
            end
            if (ar_valid && ar.room) ar.load(c_ar);
            if (r.has && r_ready) r.pop();
            if (axis_valid && axis.room) axis.load(c_axis);
            if (sts_valid) begin
                ends[put[LOG2-1:0]] <= c_sts;
                put <= put + cnt_t'(1);
            end
            if (put != got && sts.room) begin
                sts.load(ends[got[LOG2-1:0]]);
                got <= got + cnt_t'(1);
            end
        end

    a_not_empty: assert property (@(posedge clk) disable iff (rst) desc_valid |-> desc.item.len != 0);
endmodule
