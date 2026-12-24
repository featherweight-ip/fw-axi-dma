"""Which version of `copy_channel` each channel of a copy system gets, chosen by a SystemVerilog `config` (for `system.py --pick`).

A version is a library with everything of a channel in it, from `copy_channel` down; the rest of the design is once in `work`. The config names
the library for all channels and for single ones, so the design source has no trace of the choice.

Verilator ignores rules that it does not know or can't apply, without a message. So a run must check the choice. Every file of a library
is a copy whose module says at the start which instance and library it is (`%m %l`); `wrong` compares that with what was asked for."""
import re

VERSIONS = {"gform": "our engines, G-form", "pform": "our engines, P-form", "orig": "the original's engines (verilog-axi)"}
# Not of one channel. A part that is missing here gets into the libraries, and `wrong` reports it: it is outside the channels.
SHARED = {"rv_if", "ar_arb", "aw_arb", "burst_hold", "r_route", "ram", "rd_split", "wr_split", "copy_sys"}
# Wrong rules, planted in the config: (pattern, new text). They apply where channel 0 has another version than the others.
WRONG = {
    "unknown-library": (r"(instance \S+ use )\w+", r"\1nolib"),
    "default-liblist": (r"(design work\.tb;)", r"\1 default liblist work gform;"),
    "one-level-deeper": (r"instance (\S+) use (\w+)\.copy_channel", r"instance \1.rd use \2.rd_engine"),
    "no-instance-rule": (r"instance .*?;", ""),
}


def parse(text, channels):
    """`pform,0=orig`: the P-form in all channels but channel 0. The version for each channel; ValueError if it can't be."""
    first, *rest = text.split(",")
    out = [first] * channels
    for r in rest:
        k, _, v = r.partition("=")
        if not k.isdigit() or int(k) >= channels:
            raise ValueError(f"{r}: the channels are 0 to {channels - 1}, as in pform,0=orig")
        out[int(k)] = v
    for v in out:
        if v not in VERSIONS:
            raise ValueError(f"{v!r} is not a version: {', '.join(VERSIONS)}")
    return out


def config(versions):
    """The config, without `default liblist`: it would come before the library of the channel for what is inside the channel."""
    common = max(versions, key=versions.count)
    rules = [f"cell copy_channel use {common}.copy_channel;"]
    rules += [f"instance tb.dut.ch{k} use {v}.copy_channel;" for k, v in enumerate(versions) if v != common]
    return "\n    ".join(["config pick;", "design work.tb;", "cell rv_if use work.rv_if;", *rules]) + "\nendconfig\n"


def is_shared(f):
    return f.stem in SHARED or f.stem.endswith("_pkg")


def copies(files):
    """{version: files of a design with it} to {version: {file name: text}}, of the files of a channel. Each module says who it is."""
    out = {}
    for version, fs in files.items():
        out[version] = {}
        for f in fs:
            if not is_shared(f):
                text, n = re.subn(r"^endmodule\b", 'initial $display("version %m %l");\nendmodule', f.read_text(), flags=re.M)
                assert n == 1, f"{f}: {n} modules, not one"
                out[version][f.name] = f'`line 1 "{f}" 0\n{text}'
    return out


def arguments(d, shared, libs):
    """The files for Verilator, each library after its name. Packages first, because the libraries use them, and `work` again as the last:
    otherwise Verilator does not find the config."""
    args = ["-work", "work", *(str(f) for f in shared if f.stem.endswith("_pkg"))]
    for lib, texts in libs.items():
        args += ["-work", lib, *(str(d / lib / n) for n in texts)]
    return [*args, "-work", "work", *(str(f) for f in shared if not f.stem.endswith("_pkg")), str(d / "tb.sv"), str(d / "pick.sv"), "--top", "pick"]


def wrong(lines, versions, libs):
    """What the simulator says about its instances (`version tb.dut.ch0.rd gform.rd_engine`) against ``versions``: (differences, the version of each channel).
    Each channel must have all modules of its library, and no other."""
    found, bad = [set() for _ in versions], []
    for x in lines:
        _, inst, cell = x.split()
        m = re.match(r"tb\.dut\.ch(\d+)(\.|$)", inst)
        if m:
            found[int(m[1])].add(cell)
        else:
            bad.append(f"{inst} is {cell}, but it is not in a channel")
    seen = []
    for k, (v, cells) in enumerate(zip(versions, found)):
        names = sorted({c.split(".")[0] for c in cells})
        seen.append("+".join(names) or "nothing")
        want = {f"{v}.{n.split('.')[0]}" for n in libs[v]}
        if cells != want:
            diff = sorted(cells ^ want)
            bad.append(f"channel {k} should be {v}, the simulator has {seen[-1]}: {', '.join(diff[:3])}{' ..' if len(diff) > 3 else ''}")
    return bad, seen
