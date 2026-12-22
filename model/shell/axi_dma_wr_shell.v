// axi_dma_wr with the original's pins around our write engine (wr_eng_top, either form), so that
// verilog-axi's axi_dma.v takes it unchanged. Adds what the engine leaves out: enable gates the
// descriptor handshake; constant sidebands (id 0, size, INCR, cache 3, prot 2);
// status ready tied to 1 (the original's status is a pulse). abort and bid are unused.
// Build with macros DW and AW equal to the parameters here.
// Module header (parameters, ports and their comments) from verilog-axi,
// Copyright (c) 2018 Alex Forencich, MIT license: see THIRD_PARTY.md.
module axi_dma_wr #
(
    // Width of AXI data bus in bits
    parameter AXI_DATA_WIDTH = 32,
    // Width of AXI address bus in bits
    parameter AXI_ADDR_WIDTH = 16,
    // Width of AXI wstrb (width of data bus in words)
    parameter AXI_STRB_WIDTH = (AXI_DATA_WIDTH/8),
    // Width of AXI ID signal
    parameter AXI_ID_WIDTH = 8,
    // Maximum AXI burst length to generate
    parameter AXI_MAX_BURST_LEN = 16,
    // Width of AXI stream interfaces in bits
    parameter AXIS_DATA_WIDTH = AXI_DATA_WIDTH,
    // Use AXI stream tkeep signal
    parameter AXIS_KEEP_ENABLE = (AXIS_DATA_WIDTH>8),
    // AXI stream tkeep signal width (words per cycle)
    parameter AXIS_KEEP_WIDTH = (AXIS_DATA_WIDTH/8),
    // Use AXI stream tlast signal
    parameter AXIS_LAST_ENABLE = 1,
    // Propagate AXI stream tid signal
    parameter AXIS_ID_ENABLE = 0,
    // AXI stream tid signal width
    parameter AXIS_ID_WIDTH = 8,
    // Propagate AXI stream tdest signal
    parameter AXIS_DEST_ENABLE = 0,
    // AXI stream tdest signal width
    parameter AXIS_DEST_WIDTH = 8,
    // Propagate AXI stream tuser signal
    parameter AXIS_USER_ENABLE = 1,
    // AXI stream tuser signal width
    parameter AXIS_USER_WIDTH = 1,
    // Width of length field
    parameter LEN_WIDTH = 20,
    // Width of tag field
    parameter TAG_WIDTH = 8,
    // Enable support for scatter/gather DMA
    // (multiple descriptors per AXI stream frame)
    parameter ENABLE_SG = 0,
    // Enable support for unaligned transfers
    parameter ENABLE_UNALIGNED = 0
)
(
    input  wire                       clk,
    input  wire                       rst,

    /*
     * AXI write descriptor input
     */
    input  wire [AXI_ADDR_WIDTH-1:0]  s_axis_write_desc_addr,
    input  wire [LEN_WIDTH-1:0]       s_axis_write_desc_len,
    input  wire [TAG_WIDTH-1:0]       s_axis_write_desc_tag,
    input  wire                       s_axis_write_desc_valid,
    output wire                       s_axis_write_desc_ready,

    /*
     * AXI write descriptor status output
     */
    output wire [LEN_WIDTH-1:0]       m_axis_write_desc_status_len,
    output wire [TAG_WIDTH-1:0]       m_axis_write_desc_status_tag,
    output wire [AXIS_ID_WIDTH-1:0]   m_axis_write_desc_status_id,
    output wire [AXIS_DEST_WIDTH-1:0] m_axis_write_desc_status_dest,
    output wire [AXIS_USER_WIDTH-1:0] m_axis_write_desc_status_user,
    output wire [3:0]                 m_axis_write_desc_status_error,
    output wire                       m_axis_write_desc_status_valid,

    /*
     * AXI stream write data input
     */
    input  wire [AXIS_DATA_WIDTH-1:0] s_axis_write_data_tdata,
    input  wire [AXIS_KEEP_WIDTH-1:0] s_axis_write_data_tkeep,
    input  wire                       s_axis_write_data_tvalid,
    output wire                       s_axis_write_data_tready,
    input  wire                       s_axis_write_data_tlast,
    input  wire [AXIS_ID_WIDTH-1:0]   s_axis_write_data_tid,
    input  wire [AXIS_DEST_WIDTH-1:0] s_axis_write_data_tdest,
    input  wire [AXIS_USER_WIDTH-1:0] s_axis_write_data_tuser,

    /*
     * AXI master interface
     */
    output wire [AXI_ID_WIDTH-1:0]    m_axi_awid,
    output wire [AXI_ADDR_WIDTH-1:0]  m_axi_awaddr,
    output wire [7:0]                 m_axi_awlen,
    output wire [2:0]                 m_axi_awsize,
    output wire [1:0]                 m_axi_awburst,
    output wire                       m_axi_awlock,
    output wire [3:0]                 m_axi_awcache,
    output wire [2:0]                 m_axi_awprot,
    output wire                       m_axi_awvalid,
    input  wire                       m_axi_awready,
    output wire [AXI_DATA_WIDTH-1:0]  m_axi_wdata,
    output wire [AXI_STRB_WIDTH-1:0]  m_axi_wstrb,
    output wire                       m_axi_wlast,
    output wire                       m_axi_wvalid,
    input  wire                       m_axi_wready,
    input  wire [AXI_ID_WIDTH-1:0]    m_axi_bid,
    input  wire [1:0]                 m_axi_bresp,
    input  wire                       m_axi_bvalid,
    output wire                       m_axi_bready,

    /*
     * Configuration
     */
    input  wire                       enable,
    input  wire                       abort
);

localparam AXI_BURST_SIZE = $clog2(AXI_STRB_WIDTH);

wr_eng_top_types_pkg::wr_desc_t desc;
wr_eng_top_types_pkg::wr_aw_t   aw;
wr_eng_top_types_pkg::wr_axis_t axis;
wr_eng_top_types_pkg::wr_w_t    w;
wr_eng_top_types_pkg::wr_b_t    b;
wr_eng_top_types_pkg::wr_sts_t  sts;
wire desc_ready;

always_comb begin
    desc = '0;
    desc.addr = s_axis_write_desc_addr;
    desc.len = s_axis_write_desc_len;
    desc.tag = s_axis_write_desc_tag;
    axis = '0;
    axis.data = s_axis_write_data_tdata;
    axis.keep = AXIS_KEEP_ENABLE ? s_axis_write_data_tkeep : {AXIS_KEEP_WIDTH{1'b1}};
    axis.last = AXIS_LAST_ENABLE ? s_axis_write_data_tlast : 1'b0;
    axis.id = s_axis_write_data_tid;
    axis.dest = s_axis_write_data_tdest;
    axis.user = s_axis_write_data_tuser;
    b.resp = m_axi_bresp;
end

assign s_axis_write_desc_ready = desc_ready && enable;
assign m_axis_write_desc_status_len = sts.len;
assign m_axis_write_desc_status_tag = sts.tag;
assign m_axis_write_desc_status_id = sts.id;
assign m_axis_write_desc_status_dest = sts.dest;
assign m_axis_write_desc_status_user = sts.user;
assign m_axis_write_desc_status_error = sts.error;
assign m_axi_awid = {AXI_ID_WIDTH{1'b0}};
assign m_axi_awaddr = aw.addr;
assign m_axi_awlen = aw.len;
assign m_axi_awsize = AXI_BURST_SIZE[2:0];
assign m_axi_awburst = 2'b01;
assign m_axi_awlock = 1'b0;
assign m_axi_awcache = 4'b0011;
assign m_axi_awprot = 3'b010;
assign m_axi_wdata = w.data;
assign m_axi_wstrb = w.strb;
assign m_axi_wlast = w.last;

wr_eng_top u_eng (
    .clk(clk), .rst(rst),
    .e_desc_valid(s_axis_write_desc_valid && enable), .e_desc_ready(desc_ready), .e_desc_data(desc),
    .e_aw_valid(m_axi_awvalid), .e_aw_ready(m_axi_awready), .e_aw_data(aw),
    .e_axis_valid(s_axis_write_data_tvalid), .e_axis_ready(s_axis_write_data_tready), .e_axis_data(axis),
    .e_w_valid(m_axi_wvalid), .e_w_ready(m_axi_wready), .e_w_data(w),
    .s_b_valid(m_axi_bvalid), .s_b_ready(m_axi_bready), .s_b_data(b),
    .s_sts_valid(m_axis_write_desc_status_valid), .s_sts_ready(1'b1), .s_sts_data(sts)
);

endmodule
