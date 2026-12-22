"""The buffer rule: a deeper or shallower channel is proved a queue; a broken one gets a counterexample from a reset."""
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check                    # noqa: E402
from match import find          # noqa: E402

TOP = {s: HERE.parent / f"model/gform/{s}_eng_top.sv" for s in ("rd", "wr")}


def go(capsys, file, chan, *args):
    rc = check.main([str(HERE / "buffer"), str(file), "--at", chan, *args])
    return rc, capsys.readouterr().out


@pytest.mark.parametrize("side, chan, change", [
    ("rd", "cmd_a", "2 items -> 4 items"), ("rd", "r", "1 items -> 2 items"), ("rd", "ar", "1 items -> 2 items"),
    ("wr", "ent_e", "2 items -> 4 items"), ("wr", "desc", "1 items -> 2 items")])
def test_deeper_is_accepted_and_says_by_how_much(capsys, side, chan, change):
    rc, out = go(capsys, TOP[side], chan)
    assert rc == 0 and "ACCEPTED" in out and "proof       proved" in out
    assert f"buffers     CHANGED: {chan}: {change} " in out and "waits       unchanged" in out


def test_there_and_back(capsys, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    new, back = a / "rd_eng_top.sv", b / "rd_eng_top.sv"
    assert go(capsys, TOP["rd"], "cmd_d", "--set", "BUF=2", "-o", str(new))[0] == 0
    assert "rv_if #(.T(rd_cmd_t), .BUF(2)) cmd_d (clk, rst);" in new.read_text()
    rc, out = go(capsys, new, "cmd_d", "--set", "BUF=1", "-o", str(back))
    assert rc == 0 and "CHANGED: cmd_d: 4 items -> 2 items " in out
    assert "rv_if #(.T(rd_cmd_t), .BUF(1)) cmd_d (clk, rst);" in back.read_text()


@pytest.mark.parametrize("buf, why", [(1, "FAILS: the size changes"), (0, "FAILS: BUF is a power"), (3, "FAILS: BUF is a power")])
def test_size_that_cannot_be(capsys, buf, why):
    rc, out = go(capsys, TOP["rd"], "cmd_a", "--set", f"BUF={buf}")
    assert rc == 1 and why in out and "proof  " not in out


# in rv_if.sv: the edit, the first size that breaks, what is seen outside
BROKEN = {
    "drops": ("else if (xfer) prd_q", "else if (valid) prd_q", 1, "taken in when the channel is full"),
    "repeats": ("else if (xfer) prd_q", "else if (xfer && !data[0]) prd_q", 1, "free space is not offered"),
    "swaps": ("cmem[crd_q % D];\n`endif", "cmem[(crd_q + 1) % D];\n`endif", 2, "not the oldest"),
    "overfills": ("assign ready = cnt_t'(cwr_q - crd_q) < D;", "assign ready = 1'b1;", 1, "taken in when the channel is full"),
    "wastes": ("assign ready = cnt_t'(cwr_q - crd_q) < D;", "assign ready = cwr_q == crd_q;", 2, "free space is not offered"),
}


@pytest.mark.parametrize("old, new, buf, why", BROKEN.values(), ids=BROKEN)
def test_broken_buffer_gets_a_counterexample(tmp_path, old, new, buf, why):
    rule, d = check.load_rule(HERE / "buffer"), check.Design(TOP["rd"], {"RV_BUF": 1})
    lib = tmp_path / "rv_if.sv"
    text = d.files[0].read_text()
    assert text.count(old) == 1
    lib.write_text(text.replace(old, new))
    d.files[0] = lib
    m = next(m for m in find(rule.before, d.text) if m.bind["chan"] == "cmd_a")
    said = []
    assert check.check(rule, d, m, dict(rule.PARAMS), said.append) is None
    proof = next(x for x in said if x.startswith("   proof"))
    assert "proof       failed" in proof and f"[BUF {buf}: counterexample: " in proof and why in proof
    assert re.search(r"From the start: reset, .*in 0x", proof)
