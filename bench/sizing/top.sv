// sizing only: N copy channels through axi_crossbar to M RAMs, self-driving descriptors
module top #(parameter N=4, M=2, DW=32, LEN=4096, GAP=0)(input clk, input rst, output logic [63:0] bytes_done);
 localparam SW=DW/8, IW=8, MIW=IW+$clog2(N), AW=32, SLOT=65536/(2*N);
 `define B(d,w,n) logic [n*(w)-1:0] d;
 `define CH(p,n,iw) \
  `B(p``awid,iw,n) `B(p``awaddr,AW,n) `B(p``awlen,8,n) `B(p``awsize,3,n) `B(p``awburst,2,n) `B(p``awvalid,1,n) `B(p``awready,1,n) \
  `B(p``wdata,DW,n) `B(p``wstrb,SW,n) `B(p``wlast,1,n) `B(p``wvalid,1,n) `B(p``wready,1,n) \
  `B(p``bid,iw,n) `B(p``bresp,2,n) `B(p``bvalid,1,n) `B(p``bready,1,n) \
  `B(p``arid,iw,n) `B(p``araddr,AW,n) `B(p``arlen,8,n) `B(p``arsize,3,n) `B(p``arburst,2,n) `B(p``arvalid,1,n) `B(p``arready,1,n) \
  `B(p``rid,iw,n) `B(p``rdata,DW,n) `B(p``rresp,2,n) `B(p``rlast,1,n) `B(p``rvalid,1,n) `B(p``rready,1,n)
 `CH(s_axi_,N,IW)
 `CH(m_axi_,M,MIW)
 logic [N-1:0] fin;
 always_ff @(posedge clk) if (rst) bytes_done<=0; else bytes_done <= bytes_done + LEN*$countones(fin);
 for (genvar i=0;i<N;i++) begin: ch
  logic rdv,rdr,wdv,wdr,tv,tr,tl,tu; logic [DW-1:0] td; logic [SW-1:0] tk; logic wsv; logic [31:0] gap; logic [1:0] st;
  assign fin[i]=wsv;
  always_ff @(posedge clk) if (rst) begin rdv<=0; wdv<=0; st<=0; gap<=i*7; end else begin
    if (rdv&&rdr) rdv<=0; if (wdv&&wdr) wdv<=0;
    if (st==0) begin if (gap==0) begin rdv<=1; wdv<=1; st<=1; end else gap<=gap-1; end
    else if (wsv) begin st<=0; gap<=GAP; end
  end
  axi_dma #(.AXI_DATA_WIDTH(DW),.AXI_ADDR_WIDTH(AW),.AXI_ID_WIDTH(IW)) dma(.clk,.rst,
   .s_axis_read_desc_addr(AW'((i%M)*65536+i*2*SLOT)),.s_axis_read_desc_len(20'(LEN)),.s_axis_read_desc_tag('0),.s_axis_read_desc_id('0),.s_axis_read_desc_dest('0),.s_axis_read_desc_user('0),
   .s_axis_read_desc_valid(rdv),.s_axis_read_desc_ready(rdr),
   .m_axis_read_desc_status_tag(),.m_axis_read_desc_status_error(),.m_axis_read_desc_status_valid(),
   .m_axis_read_data_tdata(td),.m_axis_read_data_tkeep(tk),.m_axis_read_data_tvalid(tv),.m_axis_read_data_tready(tr),.m_axis_read_data_tlast(tl),.m_axis_read_data_tuser(tu),.m_axis_read_data_tid(),.m_axis_read_data_tdest(),
   .s_axis_write_desc_addr(AW'(((i+1)%M)*65536+i*2*SLOT+SLOT)),.s_axis_write_desc_len(20'(LEN)),.s_axis_write_desc_tag('0),.s_axis_write_desc_valid(wdv),.s_axis_write_desc_ready(wdr),
   .m_axis_write_desc_status_len(),.m_axis_write_desc_status_tag(),.m_axis_write_desc_status_id(),.m_axis_write_desc_status_dest(),.m_axis_write_desc_status_user(),.m_axis_write_desc_status_error(),.m_axis_write_desc_status_valid(wsv),
   .s_axis_write_data_tdata(td),.s_axis_write_data_tkeep(tk),.s_axis_write_data_tvalid(tv),.s_axis_write_data_tready(tr),.s_axis_write_data_tlast(tl),.s_axis_write_data_tuser(tu),.s_axis_write_data_tid('0),.s_axis_write_data_tdest('0),
   .read_enable(1'b1),.write_enable(1'b1),.write_abort(1'b0),
   .m_axi_awlock(),.m_axi_awcache(),.m_axi_awprot(),.m_axi_arlock(),.m_axi_arcache(),.m_axi_arprot(),
   `define P(s,w) .m_axi_``s(s_axi_``s[i*(w)+:(w)])
   `P(awid,IW),`P(awaddr,AW),`P(awlen,8),`P(awsize,3),`P(awburst,2),`P(awvalid,1),`P(awready,1),`P(wdata,DW),`P(wstrb,SW),`P(wlast,1),`P(wvalid,1),`P(wready,1),`P(bid,IW),`P(bresp,2),`P(bvalid,1),`P(bready,1),
   `P(arid,IW),`P(araddr,AW),`P(arlen,8),`P(arsize,3),`P(arburst,2),`P(arvalid,1),`P(arready,1),`P(rid,IW),`P(rdata,DW),`P(rresp,2),`P(rlast,1),`P(rvalid,1),`P(rready,1));
 end
 axi_crossbar #(.S_COUNT(N),.M_COUNT(M),.DATA_WIDTH(DW),.S_ID_WIDTH(IW),.M_ADDR_WIDTH({M{32'd16}})) xbar(.*,
  .s_axi_awlock('0),.s_axi_awcache('0),.s_axi_awprot('0),.s_axi_awqos('0),.s_axi_awuser('0),.s_axi_wuser('0),
  .s_axi_arlock('0),.s_axi_arcache('0),.s_axi_arprot('0),.s_axi_arqos('0),.s_axi_aruser('0),.s_axi_buser(),.s_axi_ruser(),
  .m_axi_awlock(),.m_axi_awcache(),.m_axi_awprot(),.m_axi_arlock(),.m_axi_arcache(),.m_axi_arprot(),
  .m_axi_awqos(),.m_axi_awregion(),.m_axi_awuser(),.m_axi_wuser(),.m_axi_arqos(),.m_axi_arregion(),.m_axi_aruser(),.m_axi_buser('0),.m_axi_ruser('0));
 for (genvar i=0;i<M;i++) begin: r
  axi_ram #(.DATA_WIDTH(DW),.ADDR_WIDTH(16),.ID_WIDTH(MIW)) ram(.clk,.rst,.s_axi_awlock('0),.s_axi_awcache('0),.s_axi_awprot('0),.s_axi_arlock('0),.s_axi_arcache('0),.s_axi_arprot('0),
   .s_axi_awaddr(m_axi_awaddr[i*AW+:16]),.s_axi_araddr(m_axi_araddr[i*AW+:16]),
   `define Q(s,w) .s_axi_``s(m_axi_``s[i*(w)+:(w)])
   `Q(awid,MIW),`Q(awlen,8),`Q(awsize,3),`Q(awburst,2),`Q(awvalid,1),`Q(awready,1),`Q(wdata,DW),`Q(wstrb,SW),`Q(wlast,1),`Q(wvalid,1),`Q(wready,1),`Q(bid,MIW),`Q(bresp,2),`Q(bvalid,1),`Q(bready,1),
   `Q(arid,MIW),`Q(arlen,8),`Q(arsize,3),`Q(arburst,2),`Q(arvalid,1),`Q(arready,1),`Q(rid,MIW),`Q(rdata,DW),`Q(rresp,2),`Q(rlast,1),`Q(rvalid,1),`Q(rready,1));
 end
endmodule
