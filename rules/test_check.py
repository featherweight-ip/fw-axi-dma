"""The checker itself: that it accepts a good rule, and refuses for each reason it can refuse for.
Run: python -m pytest -q rules (in the project environment)."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check                    # noqa: E402
from match import fill, find, lex    # noqa: E402

RD, WR = (HERE.parent / "model/gform" / f for f in ("rd_addr.sv", "wr_eng.sv"))
RULE = """
from check import *
TITLE, PARAMS = "test", {{}}
EFFECT = {{"waits": "{waits}", "buffers": "same"}}
def conditions(s):
    yield Cond("the condition", {ok}, declared={declared})
def prove(s):
    return {proof}
"""
SWAP = ("$r <= $a + $b;", "$r <= $b + $a;")
COMB = 'prove_comb(s, "r", ["a", "b"])'
GUARD = "if ($g:any) begin : issue_cmd"
AR = "if ($g:any) begin : issue_ar"


@pytest.fixture
def run(tmp_path, capsys):
    def go(before, after, file=RD, ok=True, declared=False, waits="same", proof=COMB, args=()):
        for n, t in (("before.sv", before), ("after.sv", after),
                     ("rule.py", RULE.format(ok=ok, declared=declared, waits=waits, proof=proof))):
            (tmp_path / n).write_text(t)
        rc = check.main([str(tmp_path), str(file), *args])
        return rc, capsys.readouterr().out
    return go


def test_accepts_and_writes(run, tmp_path):
    rc, out = run(*SWAP, args=["-o", str(tmp_path / "new.sv")])
    assert rc == 0 and "ACCEPTED" in out and "proof       proved" in out
    old, new = RD.read_text(), (tmp_path / "new.sv").read_text()
    assert new == old.replace("addr <= addr + AW'(b);", "addr <= AW'(b) + addr;") != old


def test_no_match(run):
    assert run("$r <= $a * $b;", "$r <= $b * $a;")[0] == 2


@pytest.mark.parametrize("ok, word", [(False, "fails"), (None, "undecided")])
def test_condition_refuses(run, ok, word):
    rc, out = run(*SWAP, ok=ok)
    assert rc == 1 and f"REFUSED     condition {word}: the condition" in out


def test_declared_condition_is_printed_as_assumed(run):
    assert "the condition (declared, not checked)" in run(*SWAP, declared=True)[1]


def test_wrong_rewrite_gets_a_counterexample(run):
    rc, out = run("$r <= $a + $b;", "$r <= $a - $b;")
    assert rc == 1 and "proof failed" in out and "counterexample: $a = 0x" in out


def test_impossible_assumption_proves_nothing(run):
    rc, out = run("$r <= $a + $b;", "$r <= $a - $b;", proof='prove_comb(s, "r", ["a", "b"], assume="$a != $a")')
    assert rc == 1 and "proof unknown" in out


def test_bounded_is_not_proved(run):
    rc, out = run(*SWAP, proof='Proof(BOUNDED, "20 cycles")')
    assert rc == 1 and "REFUSED     proof bounded" in out


@pytest.mark.parametrize("claim, rc", [("same", 1), ("the ARs also wait for room on cmd", 0)])
def test_new_wait_must_be_claimed(run, claim, rc):
    # the proof is stubbed: this is about the effect only
    got, out = run(AR, "if (($g) && cmd.room) begin : issue_ar", waits=claim, proof='Proof(PROVED, "stub")')
    assert got == rc and "CHANGED: a.issue_ar" in out and "cmd.room" in out


@pytest.fixture
def carry(tmp_path, capsys):
    """carry_select on an engine module, after replacing some of its text."""
    def go(file, *args, edit=()):
        if edit:
            for f in file.parent.glob(file.name[:3] + "*.sv"):
                (tmp_path / f.name).write_text(f.read_text())
            text = file.read_text()
            for old, new in edit:
                assert text.count(old) == 1
                text = text.replace(old, new)
            (tmp_path / file.name).write_text(text)
            file = tmp_path / file.name
        rc = check.main([str(HERE / "carry_select"), str(file), *args])
        return rc, capsys.readouterr().out
    return go


@pytest.mark.parametrize("file", [RD, WR], ids=["read", "write"])
@pytest.mark.parametrize("aw", [32, 64])
@pytest.mark.parametrize("dw", [32, 64])
@pytest.mark.parametrize("unal", [(), ("-D", "UNAL=1")], ids=["aligned", "unaligned"])
def test_carry_select_accepted(carry, file, aw, dw, unal):
    rc, out = carry(file, "-D", f"AW={aw}", "-D", f"DW={dw}", *unal)
    assert rc == 0 and "holds: $b < 2^13" in out and "proved, yosys sat, from any state" in out and "ACCEPTED" in out


@pytest.mark.parametrize("file", [RD, WR], ids=["read", "write"])
def test_operand_too_large_gets_a_counterexample(carry, file):
    # a burst is up to 16 beats of 4 bytes, so 64 needs K = 7
    rc, out = carry(file, "-D", "AW=32", "-D", "DW=32", "--set", "K=6", "S=3")
    assert rc == 1 and "counterexample: $b = 0x40, from addr = 0x" in out and "left = 0x" in out
    assert "REFUSED     condition fails: $b < 2^6" in out
    assert carry(file, "-D", "AW=32", "-D", "DW=32", "--set", "K=7", "S=3")[0] == 0


def test_bound_comes_from_the_source(carry):
    # without the two limits in burst_of, a burst is as long as the transfer
    rc, out = carry(RD, "-D", "AW=32", edit=[("if (left < b) b = left;", "b = left;"), ("if (to_4k < b) b = to_4k;", "")])
    assert rc == 1 and "REFUSED     condition fails: $b < 2^13" in out


def test_bound_can_come_from_the_guard(carry):
    edit = [("b = burst_of(addr, left);", "b = left;")]
    assert carry(RD, "-D", "AW=32", edit=edit)[0] == 1
    # refused all the same: this guard makes the engine hang, and the extraction sees it
    rc, out = carry(RD, "-D", "AW=32", edit=[*edit, ("run && left != 0 &&", "run && left != 0 && left < 100 &&")])
    assert rc == 1 and "holds: $b < 2^13" in out and "REFUSED     the effect on waits" in out


@pytest.mark.parametrize("guard", ["run && !run &&", "run && left < 5 && left > 6 &&"], ids=["constant", "solver"])
def test_bound_where_nothing_arrives_proves_nothing(carry, guard):
    rc, out = carry(RD, "-D", "AW=32", edit=[("run && left != 0 &&", guard)])
    assert rc == 1 and "the match is never reached" in out and "condition undecided: $b < 2^13" in out


def test_operand_that_is_wider_in_place_is_refused(carry):
    # 13 bits of sum here, but W'((...)) in after.sv would keep only 12
    rc, out = carry(RD, "-D", "AW=32", edit=[("addr + AW'(b);", "addr + (addr[11:0] + b[11:0]);")])
    assert rc == 1 and "12 bits by itself, 32 bits here" in out


BEFORE = HERE / "overlap/example/rd_addr.sv"


@pytest.fixture
def overlap(tmp_path, capsys):
    """The overlap rule on the before form, after replacing some of its text."""
    def go(*args, edit=(), at="start"):
        text = BEFORE.read_text()
        for old, new in edit:
            assert text.count(old) == 1
            text = text.replace(old, new)
        (tmp_path / BEFORE.name).write_text(text)
        rc = check.main([str(HERE / "overlap"), str(tmp_path / BEFORE.name), "--at", at, *args])
        return rc, capsys.readouterr().out
    return go


@pytest.mark.parametrize("args", [("AW=16",), ("AW=32", "UNAL=1"), ("AW=64", "DW=64")], ids=" ".join)
def test_overlap_accepted_and_gives_the_g_form(overlap, tmp_path, args):
    new = tmp_path / "new.sv"
    rc, out = overlap(*(x for a in args for x in ("-D", a)), "-o", str(new))
    assert rc == 0 and "proved" in out and "from any pair of related states" in out and "ACCEPTED" in out
    code = lambda t: [x.text for x in lex(t)]
    assert code(new.read_text()) == code(RD.read_text())


UNSAFE = {      # edit, the reason in words, what the proof says without it
    "finish": ([("left == 0 && cmd_done", "left == 0")],
               "finish clears cmd_done, but its guard does not have cmd_done", "counterexample"),
    "payload": ([("tag: d.tag", "tag: addr[7:0]")], "start writes addr, which issue_cmd uses", "items on cmd"),
    "guard": ([("!cmd_done && cmd.room", "!cmd_done && !run && cmd.room")], "start writes run, which issue_cmd uses",
              "what is owed can still be done"),
    "flag": ([("run  <= 1'b1;", "run  <= 1'b1; cmd_done <= 1'b0;")],
             "start clears cmd_done, but its guard does not have cmd_done", "items on cmd"),
    "writes": ([("cmd_done <= 1'b1;", "cmd_done <= 1'b1; left <= '0;")], "issue_cmd also writes left", "counterexample"),
    "room": ([("!cmd_done && cmd.room", "!cmd_done")], "issue_cmd loads cmd without testing cmd.room", "loaded without room"),
    "later room": ([("left != 0 && ar.room", "left != 0")], "issue_ar loads ar without testing ar.room",
                   "items on ar"),     # it also runs in the clock meant for issue_cmd alone
}


@pytest.mark.parametrize("edit, why, broken", UNSAFE.values(), ids=UNSAFE)
def test_unsafe_overlap_gets_a_reason_and_a_counterexample(overlap, tmp_path, edit, why, broken):
    from stream import prove_overlap
    rc, out = overlap(edit=edit)
    assert rc == 1 and why in out and "proof  " not in out
    d = check.Design(tmp_path / BEFORE.name, {})        # the proof refuses it too, without the conditions
    p = prove_overlap(d, d.text, d.text.replace("!run && cmd_done", "!run"), "cmd_done")
    assert p.status == check.FAILED and broken in p.detail


def test_conditions_do_not_refuse_what_cannot_go_wrong(overlap):
    rc, out = overlap(edit=[("left != 0 && ar.room", "left != 0 && (left == 0 || ar.room)")])   # room tested when it matters
    assert rc == 0 and "ACCEPTED" in out
    rc, out = overlap(edit=[("!cmd_done && cmd.room", "!cmd_done && !run && cmd.room"), ("tag: d.tag", "tag: addr[7:0]")])
    assert rc == 1 and "start writes addr, which" in out and "issue_ar writes" not in out        # it needs run: never together


def test_finish_may_not_stop_waiting(overlap):
    rc, out = overlap(at="finish")
    assert rc == 1 and "finish clears cmd_done, but its guard does not have cmd_done" in out


def test_overlap_that_changes_an_item_gets_a_counterexample():
    from stream import prove_overlap
    d, new = check.Design(BEFORE, {"RV_BUF": 1}), RD.read_text()
    assert prove_overlap(d, d.text, new, "cmd_done").status == check.PROVED
    p = prove_overlap(d, d.text, new.replace("bubble: c_off != 0", "bubble: c_off == 0"), "cmd_done")
    assert p.status == check.FAILED and "items on cmd: the first differs" in p.detail


def test_free_stays_free():
    """A wire nobody drives is any value, in each copy by itself: sat must not read it as a constant."""
    from stream import prove_overlap
    d, new = check.Design(BEFORE, {"RV_BUF": 1}), RD.read_text()
    def x(t):
        assert t.count("bubble: c_off != 0") == 1 and t.count(");\n    import ") == 1
        return t.replace("bubble: c_off != 0", "bubble: undriven").replace(");\n    import ", ");\n    logic undriven;\n    import ")
    p = prove_overlap(d, x(d.text), x(new), "cmd_done")
    assert p.status == check.FAILED and "items on cmd: the first differs" in p.detail


def write_side(edit=()):
    """The proof on the write engine, split by hand; the edits go in both forms."""
    from stream import prove_overlap
    d = check.Design(HERE / "overlap/example/wr_eng.sv", {"RV_BUF": 1})
    text = d.text
    for old, new in edit:
        assert text.count(old) == 1
        text = text.replace(old, new)
    assert text.count("&& aw_done) begin : beat") == 1
    return prove_overlap(d, text, text.replace("&& aw_done) begin : beat", ") begin : beat"), "aw_done")


def test_overlap_of_the_write_engine_finds_its_own_facts(monkeypatch):
    p = write_side()
    assert p.status == check.PROVED and "(run || !bon)" in p.detail and "(!run || desc.has)" in p.detail
    assert "(!run)" not in p.detail and "!desc.has" not in p.detail     # false: run does get set, and items arrive
    monkeypatch.setattr("stream.facts", lambda *a: [])
    assert write_side().status == check.FAILED      # it does need them


WRITE_UNSAFE = {      # edit of both forms, what the proof says
    "two pops in a clock": ([("axis.pop();\n                    in_left", "axis.pop(); if (x.last) axis.pop();\n                    in_left")], "axis: used twice in one clock"),
    "local read before written": ([("r = need_in ? x.data : rd;", "r = need_in ? x.data : r;")], "items on w"),
    "next burst too early": ([("if (run && !bon && left", "if (run && (!bon || w_done) && left")], "counterexample"),
    "next does not wait": ([("w_done && aw_done) begin : next", "w_done) begin : next")], "counterexample"),
    "payload moves": ([("a_addr, len: a_len", "a_addr, len: out_left")], "items on aw"),
}


@pytest.mark.parametrize("edit, broken", WRITE_UNSAFE.values(), ids=WRITE_UNSAFE)
def test_unsafe_overlap_of_the_write_engine_gets_a_counterexample(edit, broken):
    p = write_side(edit)
    assert p.status == check.FAILED and broken in p.detail


def test_overlap_that_never_happens_proves_nothing(overlap):
    rc, out = overlap(edit=[("desc.has && !run", "desc.has && !desc.has"), ("run && left != 0 &&", "run && !run &&")])
    assert rc == 1 and "this never happens" in out


def test_never_writes_into_the_reference(run):
    with pytest.raises(SystemExit):
        run(*SWAP, args=["-o", str(RD.parent / "new.sv")])


def test_matcher():
    one = lambda text: [m.bind for m in find("$r <= $a + $b;", "begin " + text + " end")]
    assert one("x <= y[3:0] + W'(f(z) * 2);") == [{"r": "x", "a": "y[3:0]", "b": "W'(f(z) * 2)"}]
    assert one("x <= c ? p + q : r;") == one("x <= p * q + r;") == one("x <= p + q + r;") == []
    assert one("x = y <= p + q;") == []                                 # a comparison
    assert one("x <= /* + */ p // + r;\n + q;") == [{"r": "x", "a": "p", "b": "q"}]
    assert len(find("$r <= $r + $b;", "x <= x + 1; x <= y + 1;")) == 1  # the same name, the same text
    assert find("$r <= $a;", "if (g) begin : go x <= y; end")[0].action == "go"
    assert fill("$new.t = $a;", {"a": "p"}, avoid="t") == "t_ = p;"
