// A memory of 2**AW bytes as one object that knows who is using which bytes. Copy channels, accelerators, detailed memories and the
// software side share it: each names itself with a number `who` (0 .. PARTIES-1). Only `busy` takes time.
//
//   claim(who, base, size, mode)    these bytes are mine until I release them. `mode` is mem_pkg::SHARE: I read them, others may too; or
//                                   mem_pkg::EXCLUSIVE: nobody else may touch them.
//   release_(who, base, size)       gives back a claim, named by the same base and size (`release` is a keyword)
//   copy(who, dst, src, size)       moves the bytes at once. `who` must have claimed all of src, and all of dst EXCLUSIVE.
//   read(who, addr), write(who, addr, data, strb)    one bus word of DW bits at a multiple of its size. No claim is needed, but it must respect
//                                   those there are: a read hits the EXCLUSIVE claims of others, a write all claims of others and its own SHARE.
//   busy(who, dst, src, size)       waits as long as such a copy takes; it moves nothing. Call it at a clock edge.
//   enter(name)                     gives a number to a party that has none of its own, from PARTIES-1 down; `name` is for the messages
//   peek(addr), poke(addr, v)       one byte without any check: to load a memory and to look at it
//
// The rule is on byte ranges: two buffers may share a page or a bus word. Two claims of different parties that overlap are a conflict unless both are
// SHARE. The claims of one party are its jobs in order: all reads in order, all writes in order, but a read does not wait for an earlier write. So only a
// SHARE claim on bytes that the party already holds EXCLUSIVE is a conflict: a job that reads what the job before it has yet to write. Claim the
// destination of a job first and then its source, and a copy onto itself is found too.
//
// A conflict never waits, since hardware would not: it is reported with both parties and their ranges, one line for each claim that is hit, and
// ends the simulation. With STOP = 0 it goes on; the call has its effect, and `n_reports`, `r_*` tell a testbench what was found.
//
// Order: all calls act immediately (blocking), so two processes that touch the same bytes in the same clock are in no defined order. Parties that
// claim first and hand over by a channel ("done") never do that; who reads and writes in one process gets its own order.
//
// Time of a copy: its read takes WORD clocks for each bus word; its write begins LEAD words later (a write burst waits for all its data) and
// takes as long; LATENCY clocks after that the copy is over. Each 2**PORT_AW bytes are one RAM, with a read port and a write port that work at
// the same time. A port has a clock of its own, "free from": a job that finds it taken comes after. So that a long job does not hold up a
// short one, a job takes a port for at most SLICE bytes and then asks again, when its read is over and its write not more than LEAD words
// behind: jobs that compete take turns. Two jobs that ask in the same clock are served in no defined order.
// `busy` waits until the copy is over. `move` comes back as soon as the next job of the same party may ask, and says when this one is over
// (wait with `until_`): so the jobs of one party overlap as in a detailed channel. ROOM is how many may be under way in each party; for the
// accelerators to respect, nothing here looks at it.
// `read` and `write` take no time here: a detailed RAM has clocks of its own. For it to share a port with the copies, it calls `turn` for each
// burst: the port is then taken for so many words, and the burst may start in the clock that `turn` gives: after the slices of copies that came
// before it. It never waits for another burst, so without copies a RAM has the same clocks as without `turn`. One burst at a time may wait.
// The defaults are fitted to model/system/copy_channel.sv with RV_BUF = 1 (checks/csw/timing.py).
//
// The `verilator` comments keep the functions out of line and the loops as loops: otherwise each call becomes thousands of lines of C++.
`ifndef MEM_IF_SV
`define MEM_IF_SV
package mem_pkg;
    typedef enum bit {SHARE, EXCLUSIVE} mode_t;
endpackage

interface mem_if
    import mem_pkg::*;
#(
    parameter int AW      = 18,
    parameter int DW      = 32,
    parameter int PARTIES = 16,
    parameter int CLAIMS  = 64,    // that can be held at once, by all parties together
    parameter bit STOP    = 1'b1,
    parameter int PORT_AW = 16,    // one RAM is 2**PORT_AW bytes
    parameter int LATENCY = 26,    // clocks from the last word written until a copy is over
    parameter int WORD    = 2,     // clocks of a bus word at a port
    parameter int LEAD    = 16,    // words that a copy reads before it writes
    parameter int ROOM    = 2,     // jobs of one party under way at once
    parameter int SLICE   = 16 * DW / 8   // bytes for which a copy may keep a port: a burst
) (
    input logic clk                // only for `busy`, `move`, `until_`
);
    localparam int STRB  = DW / 8;
    localparam int PORTS = AW > PORT_AW ? 2**(AW - PORT_AW) : 1;
    typedef bit [31:0] addr_t;
    typedef bit [32:0] end_t;      // first address after a range: may be 2**32
    typedef enum bit [2:0] {OK, CLAIM, READ, WRITE, UNCLAIMED, NOT_HELD, OUTSIDE} what_t;
    typedef struct packed {
        bit    used;
        int    who;
        addr_t base;
        end_t  stop;
        mode_t mode;
    } claim_t;

    bit [7:0] mem [2**AW];
    claim_t   held [CLAIMS];
    int       n_held;
    string    names [PARTIES];

    // `now` counts the clock edges. It is assigned nonblocking: at an edge everyone reads the number of that edge.
    typedef bit [63:0] clocks_t;
    clocks_t now;
    clocks_t rd_free [PORTS];      // first clock in which the port has nothing to do yet
    clocks_t wr_free [PORTS];
    clocks_t rd_copy [PORTS];      // the same for copies only: a detailed burst waits for these
    clocks_t wr_copy [PORTS];
    always_ff @(posedge clk) now <= now + 1;

    // what the last call found
    int               n_reports;   // all calls so far
    what_t            r_what;      // OK: nothing
    bit [PARTIES-1:0] r_with;      // the other parties
    addr_t            r_at;        // lowest byte in question

    function automatic string name(input int who);
        /*verilator no_inline_task*/
        if (who < 0 || who >= PARTIES) return $sformatf("unknown party %0d", who);
        return names[who] == "" ? $sformatf("party %0d", who) : names[who];
    endfunction

    function automatic void set_name(input int who, input string text);
        names[who] = text;
    endfunction

    int n_entered;
    function automatic int enter(input string text);
        /*verilator no_inline_task*/
        n_entered = n_entered + 1;
        if (n_entered > PARTIES) $fatal(1, "mem_if: more than PARTIES = %0d parties", PARTIES);
        names[PARTIES - n_entered] = text;
        return PARTIES - n_entered;
    endfunction

    function automatic string range(input addr_t base, input end_t stop);
        return $sformatf("%h..%h", base, addr_t'(stop - 1));
    endfunction

    function automatic string verb(input what_t what);
        if (what == CLAIM) return " claims ";
        if (what == READ) return " reads ";
        return " writes ";
    endfunction

    function automatic string mode_name(input mode_t mode);
        if (mode == SHARE) return " shared";
        return " exclusive";
    endfunction

    function automatic void report(input what_t what, input addr_t at, input string text);
        /*verilator no_inline_task*/
        if (r_what == OK || at < r_at) r_at = at;
        r_what = what;
        n_reports = n_reports + 1;
        $display("%0t %m: CONFLICT: %s", $time, text);
    endfunction

    // After the last line about one call.
    function automatic void stop_();
        if (STOP) $fatal(1, "mem_if: the memory is used in a way that hardware would not survive");
    endfunction

    function automatic void start();
        r_what = OK;
        r_with = '0;
        r_at   = '0;
    endfunction

    function automatic bit inside_mem(input int who, input addr_t base, input end_t size);
        /*verilator no_inline_task*/
        if (end_t'(base) + size <= (end_t'(1) << AW)) return 1'b1;
        report(OUTSIDE, base, {name(who), " uses ", range(base, end_t'(base) + size), ", which is not all in the memory"});
        stop_();
        return 1'b0;
    endfunction

    // Report every claim that `who` hits by doing `what` with these bytes.
    function automatic void check(input what_t what, input int who, input addr_t base, input end_t size, input mode_t mode);
        /*verilator no_inline_task*/
        end_t stop;
        stop = end_t'(base) + size;
        if (n_held == 0 || size == 0) return;
        /*verilator unroll_disable*/
        for (int i = 0; i < CLAIMS; i++)
            if (held[i].used && end_t'(base) < held[i].stop && end_t'(held[i].base) < stop
                && (mode == EXCLUSIVE || held[i].mode == EXCLUSIVE)
                && (held[i].who != who || (what == CLAIM && mode == SHARE) || (what == WRITE && held[i].mode == SHARE))) begin
                r_with[held[i].who] = 1'b1;
                report(what, base > held[i].base ? base : held[i].base,
                       {name(who), verb(what), range(base, stop), what == CLAIM ? mode_name(mode) : string'(""), ", but ", name(held[i].who), " holds ",
                        range(held[i].base, held[i].stop), mode_name(held[i].mode)});
            end
        if (r_what != OK) stop_();
    endfunction

    function automatic void claim(input int who, input addr_t base, input end_t size, input mode_t mode);
        /*verilator no_inline_task*/
        bit done;
        start();
        if (who < 0 || who >= PARTIES) $fatal(1, "mem_if: claim by %s, PARTIES is %0d", name(who), PARTIES);
        if (size == 0 || !inside_mem(who, base, size)) return;
        check(CLAIM, who, base, size, mode);
        done = 1'b0;
        /*verilator unroll_disable*/
        for (int i = 0; i < CLAIMS && !done; i++)
            if (!held[i].used) begin
                held[i] = '{used: 1'b1, who: who, base: base, stop: end_t'(base) + size, mode: mode};
                n_held = n_held + 1;
                done = 1'b1;
            end
        if (!done) $fatal(1, "mem_if: more than CLAIMS = %0d claims at once", CLAIMS);
    endfunction

    function automatic void release_(input int who, input addr_t base, input end_t size);
        /*verilator no_inline_task*/
        start();
        if (size == 0) return;
        /*verilator unroll_disable*/
        for (int i = 0; i < CLAIMS; i++)
            if (held[i].used && held[i].who == who && held[i].base == base && held[i].stop == end_t'(base) + size) begin
                held[i].used = 1'b0;
                n_held = n_held - 1;
                return;
            end
        report(NOT_HELD, base, {name(who), " releases ", range(base, end_t'(base) + size), ", which it has not claimed"});
        stop_();
    endfunction

    // Every byte must be in a claim of `who`, one or several.
    function automatic void covered(input int who, input addr_t base, input end_t size, input mode_t mode);
        /*verilator no_inline_task*/
        end_t at, stop;
        bit   found;
        string dir;
        if (mode == SHARE) dir = " copies from ";
        else dir = " copies to ";
        at   = end_t'(base);
        stop = end_t'(base) + size;
        while (at < stop) begin
            found = 1'b0;
            /*verilator unroll_disable*/
            for (int i = 0; i < CLAIMS && !found; i++)
                if (held[i].used && held[i].who == who && (mode == SHARE || held[i].mode == EXCLUSIVE)
                    && end_t'(held[i].base) <= at && at < held[i].stop) begin
                    at = held[i].stop;
                    found = 1'b1;
                end
            if (!found) begin
                report(UNCLAIMED, addr_t'(at), {name(who), dir, range(base, stop), ", but has not claimed byte ", $sformatf("%h", addr_t'(at)),
                                                mode == SHARE ? string'("") : mode_name(mode)});
                stop_();
                return;
            end
        end
    endfunction

    function automatic void copy(input int who, input addr_t dst, input addr_t src, input end_t size);
        /*verilator no_inline_task*/
        bit ok_s, ok_d;
        start();
        ok_s = inside_mem(who, src, size);
        ok_d = inside_mem(who, dst, size);
        if (!ok_s || !ok_d) return;
        covered(who, src, size, SHARE);
        covered(who, dst, size, EXCLUSIVE);
        /*verilator unroll_disable*/
        for (int i = 0; i < int'(size); i++) mem[AW'(dst + i)] = mem[AW'(src + i)];
    endfunction

    function automatic int port(input addr_t addr);
        return int'(end_t'(addr) >> PORT_AW);
    endfunction

    function automatic clocks_t later(input clocks_t a, input clocks_t b);
        return a > b ? a : b;
    endfunction

    // Bus words of the bytes [done, done + n) of a range at `base` that its first `done` bytes have not touched yet.
    function automatic clocks_t words(input addr_t base, input end_t done, input end_t n);
        end_t first, last;
        first = (end_t'(base) + done + end_t'(STRB - 1)) / end_t'(STRB);
        if (done == 0) first = end_t'(base) / end_t'(STRB);
        last  = (end_t'(base) + done + n - 1) / end_t'(STRB);
        return clocks_t'(last + 1 - first);
    endfunction

    // The size of the next slice: it stays in one RAM on both sides.
    function automatic end_t slice(input addr_t dst, input addr_t src, input end_t left);
        end_t n, room;
        n    = left < end_t'(SLICE) ? left : end_t'(SLICE);
        room = (end_t'(1) << PORT_AW) - (end_t'(src) & ((end_t'(1) << PORT_AW) - 1));
        if (room < n) n = room;
        room = (end_t'(1) << PORT_AW) - (end_t'(dst) & ((end_t'(1) << PORT_AW) - 1));
        if (room < n) n = room;
        return n;
    endfunction

    // Clocks from the start of a read of so many words to the start of its write.
    function automatic clocks_t lead(input clocks_t rd_words);
        return clocks_t'(WORD) * (rd_words > clocks_t'(LEAD) ? clocks_t'(LEAD) : rd_words);
    endfunction

    // Take the two ports for a slice, from the clock `from` on or when they are free; gives the clock in which it is over.
    function automatic clocks_t take(input clocks_t from, input int rd, input int wr, input clocks_t rd_words, input clocks_t wr_words);
        clocks_t rd_at, wr_at;
        rd_at = later(from, rd_free[rd]);
        wr_at = later(rd_at + lead(rd_words), wr_free[wr]);
        rd_free[rd] = rd_at + rd_words * clocks_t'(WORD);
        wr_free[wr] = wr_at + wr_words * clocks_t'(WORD);
        rd_copy[rd] = rd_free[rd];
        wr_copy[wr] = wr_free[wr];
        return later(rd_free[rd], wr_free[wr]);
    endfunction

    // A burst of a detailed RAM at `addr` takes its read or write port; gives the clock in which it may start: `now` if no copy has the port.
    function automatic clocks_t turn(input bit is_write, input addr_t addr, input int beats);
        clocks_t at;
        int      ram;
        ram = port(addr);
        at = later(now, is_write ? wr_copy[ram] : rd_copy[ram]);
        if (is_write) wr_free[ram] = at + clocks_t'(beats * WORD);
        else          rd_free[ram] = at + clocks_t'(beats * WORD);
        return at;
    endfunction

    task automatic until_(input clocks_t t);
        while (now < t) @(posedge clk);
    endtask

    task automatic move(input int who, input addr_t dst, input addr_t src, input end_t size, output clocks_t over);
        end_t    done, n;
        clocks_t reads, end_;
        int      rd;
        bit      ok_s, ok_d;
        start();
        over = now;
        ok_s = inside_mem(who, src, size);
        ok_d = inside_mem(who, dst, size);
        if (ok_s && ok_d) begin
            done = '0;
            end_ = now;
            while (done < size) begin
                n     = slice(addr_t'(dst + done), addr_t'(src + done), size - done);
                rd    = port(addr_t'(src + done));
                reads = words(src, done, n);
                end_  = take(now, rd, port(addr_t'(dst + done)), reads, words(dst, done, n));
                done  = done + n;
                until_(later(rd_free[rd] + clocks_t'(LEAD * WORD), end_) - clocks_t'(LEAD * WORD));
            end
            over = end_ + clocks_t'(LATENCY);
        end
    endtask

    task automatic busy(input int who, input addr_t dst, input addr_t src, input end_t size);
        clocks_t over;
        move(who, dst, src, size, over);
        until_(over);
    endtask

    function automatic bit [DW-1:0] read(input int who, input addr_t addr);
        /*verilator no_inline_task*/
        bit [DW-1:0] v;
        start();
        v = '0;
        if (inside_mem(who, addr, end_t'(STRB))) begin
            check(READ, who, addr, end_t'(STRB), SHARE);
            for (int i = 0; i < STRB; i++) v[8*i +: 8] = mem[AW'(addr + i)];
        end
        return v;
    endfunction

    function automatic void write(input int who, input addr_t addr, input bit [DW-1:0] data, input bit [STRB-1:0] strb);
        /*verilator no_inline_task*/
        int first;
        start();
        if (!inside_mem(who, addr, end_t'(STRB))) return;
        first = 0;
        for (int i = 0; i < STRB; i++) begin   // only the bytes that are stored count: check each stretch of them
            if (!strb[i]) first = i + 1;
            else begin
                mem[AW'(addr + i)] = data[8*i +: 8];
                if (i == STRB - 1 || !strb[i+1]) check(WRITE, who, addr + first, end_t'(i + 1 - first), EXCLUSIVE);
            end
        end
    endfunction

    function automatic bit [7:0] peek(input addr_t addr);
        return mem[AW'(addr)];
    endfunction
    function automatic void poke(input addr_t addr, input bit [7:0] v);
        mem[AW'(addr)] = v;
    endfunction

    modport user (import enter, import claim, import release_, import copy, import busy, import move, import until_, import read, import write);
endinterface
`endif
