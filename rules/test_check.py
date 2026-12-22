"""The checker itself: that it accepts a good rule, and refuses for each reason it can refuse for.
Run: python -m pytest -q rules (in the project environment)."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check                    # noqa: E402
from match import fill, find    # noqa: E402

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


@pytest.mark.parametrize("claim, rc", [("same", 1), ("the command also waits for room on ar", 0)])
def test_new_wait_must_be_claimed(run, claim, rc):
    # the proof is stubbed: this is about the effect only
    got, out = run(GUARD, "if (($g) && ar.room) begin : issue_cmd", waits=claim, proof='Proof(PROVED, "stub")')
    assert got == rc and "CHANGED: a.issue_cmd" in out and "ar.room" in out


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
