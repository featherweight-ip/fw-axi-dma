// Bench of model/mem_if.sv (run by mem.py). Random calls against a model with one entry per byte and party, written without ranges; then a
// scene with modules at the `user` modport that hold claims over time.
module copier #(parameter int ID = 0, parameter int T0 = 0, parameter int T1 = 0,
                parameter bit [31:0] SRC = 0, parameter bit [31:0] DST = 0, parameter int LEN = 0) (mem_if.user mem);
    // As an accelerator does it: claim, wait, copy once, release.
    initial begin
        #(T0);
        mem.claim(ID, SRC, 33'(LEN), mem_pkg::SHARE);
        mem.claim(ID, DST, 33'(LEN), mem_pkg::EXCLUSIVE);
        #(T1 - T0);
        mem.copy(ID, DST, SRC, 33'(LEN));
        mem.release_(ID, SRC, 33'(LEN));
        mem.release_(ID, DST, 33'(LEN));
    end
endmodule

module tb_mem;
    localparam int AW = 7, B = 2**AW, P = 4, DW = 32, S = DW / 8;
    mem_if #(.AW(AW), .DW(DW), .PARTIES(P), .CLAIMS(24), .STOP(1'b0)) m (.clk(1'b0));
    mem_if #(.AW(12), .DW(64), .PARTIES(3), .STOP(1'b0)) s (.clk(1'b0));     // the scene

    int       sh [P][B];     // SHARE claims of a party on a byte
    int       ex [P][B];
    bit [7:0] ref_mem [B];
    typedef struct {int who; int base; int size; bit mode;} rec_t;
    rec_t     live [$];
    int       bad, n_ok, n_hit [7];

    function automatic int rnd(input int n);
        return int'($urandom % 32'(n));
    endfunction

    // With +trace=FILE every call on `m` goes there with what it found, for the same calls in C (cmem.py).
    int trace;
    function automatic void log(input string op, input int who, input int a, input int b, input int size, input bit [DW-1:0] data, input bit [S-1:0] strb);
        if (trace != 0) $fdisplay(trace, "%s %0d %0h %0h %0d %0h %0h %0d %0h %0h", op, who, a, b, size, data, strb, m.r_what, m.r_with, m.r_at);
    endfunction

    // Compare the report of the last call: what, which other parties, lowest byte.
    function automatic void expect_(input string call, input int what, input bit [P-1:0] with_, input int at);
        if (int'(m.r_what) != what || (what != 0 && (int'(m.r_at) != at || m.r_with != with_))) begin
            bad++;
            if (bad < 6) $display("BAD %s: reported %0d with %b at %0h, expected %0d with %b at %0h", call, m.r_what, m.r_with, m.r_at, what, with_, at);
        end
        if (what == 0) n_ok++; else n_hit[what]++;
    endfunction

    // Bytes [base, base+size) touched with `what`: 1 claim, 2 read, 3 write; excl: a claim that is EXCLUSIVE. Only bytes with lanes[i % S] count.
    function automatic void touch(input string call, input int what, input int who, input int base, input int size, input bit excl, input bit [S-1:0] lanes);
        bit [P-1:0] with_;
        int at;
        at = -1;
        with_ = '0;
        for (int a = base; a < base + size; a++)
            for (int p = 0; p < P; p++) begin
                bit hit;
                case (what)
                    1:       hit = p == who ? !excl && ex[p][a] > 0 : ex[p][a] > 0 || (excl && sh[p][a] > 0);
                    2:       hit = p != who && ex[p][a] > 0;
                    default: hit = lanes[(a - base) % S] && ((p != who && ex[p][a] > 0) || sh[p][a] > 0);
                endcase
                if (hit) begin
                    with_[p] = 1'b1;
                    if (at < 0) at = a;
                end
            end
        expect_(call, with_ == 0 ? 0 : what, with_, at);
    endfunction

    task automatic random_calls(input int n);
        for (int t = 0; t < n; t++) begin
            int who, base, size, op, at, k;
            bit mode;
            rec_t r;
            who  = rnd(P);
            size = rnd(4) == 0 ? rnd(B / 2) : rnd(9);
            base = rnd(B - size + 1);
            op   = rnd(16);
            if (op < 5 && live.size() < 12) begin
                mode = rnd(2) == 1;
                m.claim(who, 32'(base), 33'(size), mem_pkg::mode_t'(mode));
                log("claim", who, base, int'(mode), size, '0, '0);
                touch("claim", 1, who, base, size, mode, '1);
                for (int a = base; a < base + size; a++) if (mode) ex[who][a]++; else sh[who][a]++;
                live.push_back('{who, base, size, mode});
            end else if (op < 9 && live.size() > 0) begin
                k = rnd(live.size());
                r = live[k];
                // two equal ranges of one party with different modes: which one goes is not defined, so take care not to ask
                at = 0;
                foreach (live[i]) if (live[i].who == r.who && live[i].base == r.base && live[i].size == r.size && live[i].mode != r.mode) at = 1;
                if (at == 0) begin
                    m.release_(r.who, 32'(r.base), 33'(r.size));
                    log("release", r.who, r.base, 0, r.size, '0, '0);
                    expect_("release", 0, '0, 0);
                    for (int a = r.base; a < r.base + r.size; a++) if (r.mode) ex[r.who][a]--; else sh[r.who][a]--;
                    live.delete(k);
                end
            end else if (op == 9) begin
                at = size == 0 ? 0 : 5;
                foreach (live[i]) if (live[i].who == who && live[i].base == base && live[i].size == size) at = -1;
                if (at >= 0) begin
                    m.release_(who, 32'(base), 33'(size));
                    log("release", who, base, 0, size, '0, '0);
                    expect_("release of nothing", at, '0, base);
                end
            end else if (op < 12) begin
                base = base / S * S;
                if (base >= B) base = B - S;
                begin
                    bit [DW-1:0] v, e;
                    v = m.read(who, 32'(base));
                    log("read", who, base, 0, S, v, '0);
                    for (int i = 0; i < S; i++) e[8*i +: 8] = ref_mem[base + i];
                    if (v != e) begin bad++; $display("BAD read %0h: %h, expected %h", base, v, e); end
                end
                touch("read", 2, who, base, S, 1'b0, '1);
            end else if (op < 14) begin
                bit [DW-1:0] v;
                bit [S-1:0]  strb;
                v = $urandom;
                strb = S'($urandom);
                base = base / S * S;
                if (base >= B) base = B - S;
                m.write(who, 32'(base), v, strb);
                log("write", who, base, 0, S, v, strb);
                for (int i = 0; i < S; i++) if (strb[i]) ref_mem[base + i] = v[8*i +: 8];
                touch("write", 3, who, base, S, 1'b1, strb);
            end else if (live.size() > 1) begin
                // a copy between (parts of) two live claims, or a little too long
                int d, from, to, e;
                r    = live[rnd(live.size())];
                who  = r.who;
                from = r.base;
                size = r.size + (rnd(4) == 0 ? 1 : 0);
                k    = rnd(live.size());
                foreach (live[i]) if (live[(i + k) % live.size()].who == who && live[(i + k) % live.size()].mode) begin
                    to = live[(i + k) % live.size()].base;
                    d  = live[(i + k) % live.size()].size;
                    if (rnd(4) != 0 && d < size) size = d;
                end
                if (from + size <= B && to + size <= B && (from + size <= to || to + size <= from)) begin
                    m.copy(who, 32'(to), 32'(from), 33'(size));
                    log("copy", who, to, from, size, '0, '0);
                    e = -1;
                    for (int a = 0; a < size; a++)
                        if (sh[who][from + a] == 0 && ex[who][from + a] == 0 && (e < 0 || from + a < e)) e = from + a;
                    for (int a = 0; a < size; a++)
                        if (ex[who][to + a] == 0 && (e < 0 || to + a < e)) e = to + a;
                    expect_("copy", e < 0 ? 0 : 4, '0, e);
                    for (int a = 0; a < size; a++) ref_mem[to + a] = ref_mem[from + a];
                end
            end else begin
                size = 1 + rnd(20);
                base = B - rnd(size);
                m.claim(who, 32'(base), 33'(size), mem_pkg::SHARE);
                log("claim", who, base, 0, size, '0, '0);
                expect_("claim outside", 6, '0, base);
            end
        end
        for (int a = 0; a < B; a++) if (m.peek(32'(a)) != ref_mem[a]) begin bad++; $display("BAD byte %0h", a); end
        if (m.n_held != live_bytes()) begin bad++; $display("BAD %0d claims held, expected %0d", m.n_held, live_bytes()); end
    endtask

    function automatic int live_bytes();
        int n;
        n = 0;
        foreach (live[i]) if (live[i].size > 0) n++;
        return n;
    endfunction

    // The scene: two copies that share their source and overlap in time, their destinations side by side in one bus word; the processor (2) works.
    copier #(.ID(0), .T0(10), .T1(50), .SRC(32'h100), .DST(32'h203), .LEN(33))  c0 (.mem(s));
    copier #(.ID(1), .T0(20), .T1(80), .SRC(32'h110), .DST(32'h224), .LEN(100)) c1 (.mem(s));
    int at_reports;
    function automatic void scene(input string call, input int n, input int what, input bit [2:0] with_);
        if (s.n_reports - at_reports != n || (n > 0 && (int'(s.r_what) != what || s.r_with != with_))) begin
            bad++;
            $display("BAD scene, %s: %0d reports, last %0d with %b", call, s.n_reports - at_reports, s.r_what, s.r_with);
        end
        at_reports = s.n_reports;
    endfunction

    initial begin
        int seed, n;
        string file;
        bit [63:0] v;
        if (!$value$plusargs("seed=%d", seed)) seed = 1;
        if (!$value$plusargs("n=%d", n)) n = 20000;
        void'($urandom(seed));
        if ($value$plusargs("trace=%s", file)) trace = $fopen(file, "w");
        s.set_name(0, "channel 0");
        s.set_name(1, "channel 1");
        s.set_name(2, "the processor");
        for (int a = 0; a < 4096; a++) s.poke(32'(a), 8'(a * 7 + (a >> 8)));
        #30;                                    // both hold their claims
        scene("two copies", 0, 0, '0);
        v = s.read(2, 32'h110);                       scene("read of a shared source", 0, 0, '0);
        s.write(2, 32'h400, 64'h1, 8'h01);            scene("write elsewhere", 0, 0, '0);
        s.write(2, 32'h200, 64'h0, 8'h07);            scene("write beside the destination, same word", 0, 0, '0);
        s.write(2, 32'h118, s.read(2, 32'h118), '1);  scene("write into the source of both", 2, 3, 3'b011);
        v = s.read(2, 32'h220);                       scene("read of a word of both destinations", 2, 2, 3'b011);
        #30;                                    // the first is done
        v = s.read(2, 32'h208);                       scene("read after the first is done", 0, 0, '0);
        s.write(2, 32'h100, s.read(2, 32'h100), '1);  scene("write into the released source", 0, 0, '0);
        v = s.read(2, 32'h228);                       scene("read of the second destination", 1, 2, 3'b010);
        s.claim(2, 32'h287, 33'd1, mem_pkg::SHARE);          scene("claim of its last byte", 1, 1, 3'b010);
        s.claim(2, 32'h288, 33'd1, mem_pkg::EXCLUSIVE);      scene("claim of the byte after it", 0, 0, '0);
        #40;
        for (int i = 0; i < 33; i++)  if (s.peek(32'h203 + i) != 8'((32'h100 + i) * 7 + 1)) bad++;
        for (int i = 0; i < 100; i++) if (s.peek(32'h224 + i) != 8'((32'h110 + i) * 7 + 1)) bad++;
        if (s.n_held != 2) bad++;
        if (bad != 0) $display("BAD scene");
        $display("SCENE END");                  // mem.py looks at the text of the reports above

        for (int a = 0; a < B; a++) begin ref_mem[a] = 8'($urandom); m.poke(32'(a), ref_mem[a]); log("poke", 0, a, 0, 1, DW'(ref_mem[a]), '0); end
        random_calls(n);
        for (int a = 0; a < B; a++) log("peek", 0, a, 0, 1, DW'(m.peek(32'(a))), '0);
        if (trace != 0) $fclose(trace);
        $display("COUNTS ok %0d claim %0d read %0d write %0d unclaimed %0d not-held %0d outside %0d", n_ok, n_hit[1], n_hit[2], n_hit[3], n_hit[4],
                 n_hit[5], n_hit[6]);
        if (bad == 0) $display("PASS");
        else $display("FAIL");
        $finish;
    end
endmodule

// STOP = 1, as in a normal run: a conflict ends the simulation with an error.
module tb_stop;
    mem_if #(.AW(8)) m (.clk(1'b0));
    initial begin
        #5 m.claim(1, 32'h10, 33'd16, mem_pkg::EXCLUSIVE);
        #5 m.write(1, 32'h10, 32'h5, '1);
        $display("OWN WRITE FINE");
        void'(m.read(0, 32'h1c));
        #5 $display("WENT ON");
        $finish;
    end
endmodule
