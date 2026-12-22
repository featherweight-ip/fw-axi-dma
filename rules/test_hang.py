"""Every rewrite is judged with the hang check on the whole engine, made from the rewritten text."""
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "bench")]
import check                    # noqa: E402
import run as bench             # noqa: E402
from mutate import mutate       # noqa: E402
from test_check import AR, GUARD, run    # noqa: E402,F401

GFORM = HERE.parent / "model/gform"
STUB = 'Proof(PROVED, "stub")'      # these tests are about the hang check only


def engine(folder, file, mutant):
    """The engine of `file` in a folder of its own, with one planted bug, or none. Returns the folder."""
    folder.mkdir()
    for f in GFORM.glob(file[:3] + "*.sv"):
        (folder / f.name).write_text(f.read_text())
    if mutant:
        (folder / file).write_text(mutate(mutant, (GFORM / file).read_text()))
    return folder


def buffer(capsys, file, chan, *args):
    rc = check.main([str(HERE / "buffer"), str(file), "--at", chan, *args])
    return rc, capsys.readouterr().out


def test_claimed_wait_that_can_hang_is_refused(run):    # noqa: F811
    rc, out = run(GUARD, "if (($g) && ar.room) begin : issue_cmd", waits="also waits for room on ar", proof=STUB)
    assert rc == 1 and "hang        POSSIBLE in rd_eng_top after the rewrite; the original has none" in out
    assert "AR item" in out and out.rstrip().endswith("REFUSED     the rewritten engine can hang")


def test_claimed_wait_that_cannot_hang_is_accepted(run):    # noqa: F811
    rc, out = run(AR, "if (($g) && cmd.room) begin : issue_ar", waits="also waits for room on cmd", proof=STUB)
    assert rc == 0 and "CHANGED: a.issue_ar" in out and "hang        none" in out


def test_buffer_that_an_engine_needs_can_be_added_but_not_taken_out(tmp_path, capsys):
    """A W beat that waits for room on AW needs two entries there (g-mut-buf1 and g-mut-buf2 of the hang check)."""
    d = engine(tmp_path / "e", "wr_eng.sv", "mut")
    top, deep = d / "wr_eng_top.sv", tmp_path / "deep.sv"
    rc, out = buffer(capsys, top, "aw", "--set", "BUF=2", "-o", str(deep))
    assert rc == 0 and "hang        none" in out
    top.write_text(deep.read_text())
    rc, out = buffer(capsys, top, "aw", "--set", "BUF=1")
    assert rc == 1 and "proof       proved" in out and "the original has none" in out
    assert out.rstrip().endswith("REFUSED     the rewritten engine can hang")


def test_the_bench_agrees_with_the_refusal(tmp_path):
    """The two engines of the test above, simulated: only the refused one hangs, and only with a subordinate that takes no
    AW before it sees W data. It then stops at the first write. Two builds the first time (about 20 s), then reused."""
    d = engine(tmp_path / "e", "wr_eng.sv", "mut")
    top, trace = d / "wr_eng_top.sv", {}
    plain = top.read_text()
    for buf in (2, 1):
        new = re.sub(r"(rv_if #\([^;]*?)\)(\s+aw\s)", rf"\1, .BUF({buf}))\2", plain)
        assert new.count(f".BUF({buf})") == 1
        top.write_text(new)
        sim = bench.build("gform", "dw32", swap=[d / "wr_eng.sv", top])
        for mode in (bench.NORMAL, "+awaitw"):
            ok, _, text, trc = bench.sim(sim, 1, mode)
            trace[buf, mode] = trc.read_text().splitlines()
            assert text.strip() == "ok" if (buf, mode) != (1, "+awaitw") else text == "HANG rd_status=100 wr_status=0"
    good, hung = trace[2, "+awaitw"], trace[1, "+awaitw"]
    assert trace[1, "normal"] == trace[2, "normal"] == good
    bench.sim(sim, 1, "+awaitw", limit=200000)      # half the time, the same trace: stuck, not slow
    assert trc.read_text().splitlines() == hung
    assert hung == [x for x in good if x.startswith("AR ")]     # all the reads, and not one AW or W beat


def test_hang_in_a_file_beside_it_is_seen(tmp_path, capsys):
    d = engine(tmp_path / "e", "rd_addr.sv", "rd-pace")
    rc, out = buffer(capsys, d / "rd_eng_top.sv", "cmd_a", "--set", "BUF=2")
    assert rc == 1 and "the original has a wait cycle too" in out


WRITE = HERE / "overlap/example/wr_eng.sv"


def test_overlap_of_the_write_engine_is_accepted(tmp_path, capsys):
    new = tmp_path / "new.sv"
    rc = check.main([str(HERE / "overlap"), str(WRITE), "--at", "beat", "-o", str(new)])
    out = capsys.readouterr().out
    assert rc == 0 and "proof       proved" in out and "hang        none" in out
    assert "every plan() has at least one w item" in out        # counted by an action, as W may now go before AW
    guard = lambda t: next(x for x in t.splitlines() if "begin : beat" in x)
    assert "aw_done" in guard(WRITE.read_text()) and "aw_done" not in guard(new.read_text())


@pytest.fixture
def overlapped(tmp_path):
    """The overlapped write engine with a W beat that also waits for room on AW, and `buf` entries there."""
    def go(buf):
        d = engine(tmp_path / f"e{buf}", "wr_eng.sv", None)
        f, top = d / "wr_eng.sv", d / "wr_eng_top.sv"
        new = WRITE.read_text().replace("&& aw_done) begin : beat", "&& aw.room) begin : beat")
        assert new != WRITE.read_text()
        f.write_text(new)
        text, n = re.subn(r"(rv_if #\([^;]*?)\)(\s+aw\s)", rf"\1, .BUF({buf}))\2", top.read_text())
        assert n == 1
        top.write_text(text)
        return f, top
    return go


@pytest.mark.parametrize("buf", [1, 2])
def test_planted_wait_in_the_overlapped_write_engine(overlapped, buf):
    """One entry can hang, two cannot; the bench says the same."""
    f, top = overlapped(buf)
    design = check.Design(f, {"RV_BUF": 1})
    cycle, _ = design.hang(design.contract()[2])
    assert any("needs room (buffer 1) on AW" in x for x in cycle) if buf == 1 else cycle == []
    sim = bench.build("gform", "dw32", swap=[f, top])
    assert bench.sim(sim, 1, bench.NORMAL, limit=200000)[2].strip() == "ok"
    text = bench.sim(sim, 1, "+awaitw", limit=200000)[2]
    assert text.startswith("HANG") if buf == 1 else text.strip() == "ok"


def test_no_verdict_is_a_refusal(run, monkeypatch):    # noqa: F811
    def no(*_):
        raise check.Unsupported("cannot tell")
    monkeypatch.setattr(check.hang, "graph", no)
    rc, out = run("$r <= $a + $b;", "$r <= $b + $a;")
    assert rc == 1 and "hang        UNDECIDED: cannot tell" in out and "ACCEPTED" not in out


@pytest.mark.parametrize("case, file, mutant", [("rd", "rd_addr.sv", None), ("g-buf1", "wr_eng.sv", None),
                                                ("rd-mut-last", "rd_addr.sv", "rd-last")])
def test_same_verdict_and_cycle_as_the_hang_check(tmp_path, capsys, case, file, mutant):
    d = GFORM if mutant is None else engine(tmp_path / "e", file, mutant)
    design = check.Design(d / file, {"RV_BUF": 1})
    cycle, _ = design.hang(design.contract()[2])
    capsys.readouterr()
    assert check.hang.run(case)
    out = capsys.readouterr().out
    want = re.search(r"POSSIBLE HANG", out) is not None
    assert bool(cycle) == want and all(w in " ".join(out.split()) for w in cycle)
