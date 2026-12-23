// The original write engine (verilog-axi, axi_dma_wr.v, unchanged) in the place of ours: the ports of `system/wr_engine.sv`, whose
// name it has, so the list of files chooses. As `orig/rd_engine.sv`, also in how it keeps the statuses.
// The core takes a frame that has as many bytes as its descriptor, which is what a read engine with the same length gives. It ignores
// `keep` inside a frame. Not for descriptors of length 0, with which the core never ends; `copy_start` sends none.
module wr_engine
    import wr_eng_top_types_pkg::*;
#(
    parameter bit UNAL = 1'b0,
    parameter int LOG2 = 3              // 2**LOG2 descriptors under way
) (
    input logic clk,
    input logic rst,
    rv_if.cons  desc,
    rv_if.cons  axis,
    rv_if.prod  aw,
    rv_if.prod  w,
    rv_if.cons  b,
    rv_if.prod  sts
);
    typedef bit [LOG2:0] cnt_t;         // one bit more than an index: full and empty differ

    localparam int SIZE = 2**LOG2;

    wr_aw_t  c_aw;
    wr_w_t   c_w;
    wr_sts_t c_sts;
    logic    desc_valid, desc_ready, axis_ready, aw_valid, w_valid, b_ready, sts_valid;

    wr_sts_t ends [SIZE];
    cnt_t    due;       // why: S  descriptors that went in
    cnt_t    put;       // why: S  statuses that came
    cnt_t    got;       // why: S  statuses that left

    assign desc_valid = desc.has && cnt_t'(due - got) != cnt_t'(SIZE);

    axi_dma_wr #(.AXI_DATA_WIDTH(`DW), .AXI_ADDR_WIDTH(`AW), .AXIS_ID_ENABLE(1), .AXIS_DEST_ENABLE(1), .ENABLE_UNALIGNED(UNAL)) core (
        .clk(clk), .rst(rst), .enable(1'b1), .abort(1'b0),
        .s_axis_write_desc_addr(desc.item.addr), .s_axis_write_desc_len(desc.item.len), .s_axis_write_desc_tag(desc.item.tag),
        .s_axis_write_desc_valid(desc_valid), .s_axis_write_desc_ready(desc_ready),
        .m_axis_write_desc_status_len(c_sts.len), .m_axis_write_desc_status_tag(c_sts.tag), .m_axis_write_desc_status_id(c_sts.id),
        .m_axis_write_desc_status_dest(c_sts.dest), .m_axis_write_desc_status_user(c_sts.user),
        .m_axis_write_desc_status_error(c_sts.error), .m_axis_write_desc_status_valid(sts_valid),
        .s_axis_write_data_tdata(axis.item.data), .s_axis_write_data_tkeep(axis.item.keep), .s_axis_write_data_tlast(axis.item.last),
        .s_axis_write_data_tid(axis.item.id), .s_axis_write_data_tdest(axis.item.dest), .s_axis_write_data_tuser(axis.item.user),
        .s_axis_write_data_tvalid(axis.has), .s_axis_write_data_tready(axis_ready),
        .m_axi_awid(), .m_axi_awaddr(c_aw.addr), .m_axi_awlen(c_aw.len), .m_axi_awsize(), .m_axi_awburst(),
        .m_axi_awlock(), .m_axi_awcache(), .m_axi_awprot(), .m_axi_awvalid(aw_valid), .m_axi_awready(aw.room),
        .m_axi_wdata(c_w.data), .m_axi_wstrb(c_w.strb), .m_axi_wlast(c_w.last), .m_axi_wvalid(w_valid), .m_axi_wready(w.room),
        .m_axi_bid(8'd0), .m_axi_bresp(b.item.resp), .m_axi_bvalid(b.has), .m_axi_bready(b_ready));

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
            if (axis.has && axis_ready) axis.pop();
            if (aw_valid && aw.room) aw.load(c_aw);
            if (w_valid && w.room) w.load(c_w);
            if (b.has && b_ready) b.pop();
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
