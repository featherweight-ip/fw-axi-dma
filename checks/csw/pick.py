"""Which version of `copy_channel` each channel of a copy system gets, chosen by a SystemVerilog `config` (for `system.py --pick`), in Verilator and in
the front end from which the C is made.

A version is a library with everything of a channel in it, from `copy_channel` down; the rest of the design is once in `work`. The config names
the library for all channels and for single ones, so the design source has no trace of the choice.

Verilator ignores rules that it does not know or can't apply, without a message. So a run must check the choice. Every file of a library
is a copy whose module says at the start which instance and library it is (`%m %l`); `wrong` compares that with what was asked for.
The front end reads the same libraries and rules (`compilation`), and `chosen` has the same lines from it.

`memory=object` chooses a version of the memories too: `model/object/ram.sv`, which keeps the bytes in the shared memory object (`model/mem_if.sv`), an
instance in the testbench. In Verilator only. `accel` needs it: the accelerator (`model/accel/copy_channel.sv`) moves the bytes there."""
import re
import tempfile
from pathlib import Path

import pyslang

VERSIONS = {"gform": "our engines, G-form", "pform": "our engines, P-form", "orig": "the original's engines (verilog-axi)",
            "accel": "an accelerator: a whole job is one step in the shared memory object"}
# Not of one channel. A part that is missing here gets into the libraries, and `wrong` reports it: it is outside the channels.
SHARED = {"rv_if", "ar_arb", "aw_arb", "burst_hold", "r_route", "ram", "rd_split", "wr_split", "copy_sys"}
OBJECT = Path(__file__).resolve().parents[2] / "model/object/ram.sv"
MEM_IF = OBJECT.parents[1] / "mem_if.sv"
ACCEL = sorted((Path(__file__).resolve().parents[2] / "model/accel").glob("*.sv"))
# Wrong rules, planted in the config: (pattern, new text). They apply where channel 0 has another version than the others.
WRONG = {
    "unknown-library": (r"(instance \S+ use )\w+", r"\1nolib"),
    "default-liblist": (r"(design \S+;)", r"\1 default liblist work gform;"),
    "one-level-deeper": (r"instance (\S+) use (\w+)\.copy_channel", r"instance \1.rd use \2.rd_engine"),
    "no-instance-rule": (r"instance .*?;", ""),
}
# With `memory=object`: a wrong rule, and bugs in that version, (file, pattern, new text). The testbench has claims on what each channel writes.
OBJECT_WRONG = {
    "no-memory-rule": ("pick.sv", r"cell ram use \S+;", ""),
    "object-base": ("object/ram.sv", r"32'\(BASE\) << MEM_AW", "32'(BASE / 2 * 2) << MEM_AW"),
    "object-strobes": ("object/ram.sv", r"w\.item\.strb\)", "w.item.strb | STRB'(2))"),
    "object-who": ("object/ram.sv", r"int'\(wr_ch\)", "int'(wr_ch ^ 1'b1)"),
    "object-outside": ("object/ram.sv", r"if \(!wr_none\)", "if (!wr_none || w.item.last)"),
}
# With an accelerator in some channel.
ACCEL_WRONG = {
    "no-memory-rule": OBJECT_WRONG["no-memory-rule"],
    "accel-align": ("accel/take_job.sv", r"j\.dst & ~LOW", "j.dst & ~(LOW >> 1)"),      # shows with an aligned configuration
    "accel-last-byte": ("accel/do_job.sv", r"(shared\.copy\(.*?)33'\(e\.len\)\)", r"\1 33'(e.len) - 33'(e.len[3:0] == 5))"),
    "accel-tag": ("accel/do_job.sv", r"d\.tag   = e\.tag;", "d.tag = e.tag & 8'h7f;"),
    "accel-early": ("accel/do_job.sv", r"(in\.get\(e\);)(?s:(.*?)(d\.tag   = .*?done\.put\(d\);))", r"\1 \3 \2"),      # the memory at the end is right
    "accel-source": ("accel/take_job.sv", r"(shared\.claim\(.*?)e\.src(.*?)SHARE", r"\1e.src\2EXCLUSIVE"),
}


class Choice(list):
    """The version of each channel, and that of the memories: "words" (`model/system/ram.sv`) or "object"."""
    memory = "words"

    def planted(self):
        """The wrong rules and bugs that show with this choice: {name: (file, pattern, new text)}."""
        one = len(self) > 1 and self[0] != self[1] and len(set(self[1:])) == 1       # channel 0 differs from the others
        out = {m: ("pick.sv", *e) for m, e in WRONG.items()} if one else {}
        if "accel" in self:         # the other wrong rules name parts that an accelerator does not have
            rule = {"no-instance-rule": ("pick.sv", *WRONG["no-instance-rule"])} if len(set(self)) > 1 else {}
            return {**rule, **ACCEL_WRONG}
        return {**out, **(OBJECT_WRONG if self.memory == "object" else {})}


def parse(text, channels):
    """`pform,0=orig`: the P-form in all channels but channel 0; `,memory=object`: that version of the memories. A `Choice`; ValueError if it can't be."""
    first, *rest = text.split(",")
    out = Choice([first] * channels)
    for r in rest:
        k, _, v = r.partition("=")
        if k == "memory":
            if v not in ("words", "object"):
                raise ValueError(f"{r}: the memories are words or object")
            out.memory = v
            continue
        if not k.isdigit() or int(k) >= channels:
            raise ValueError(f"{r}: the channels are 0 to {channels - 1}, as in pform,0=orig")
        out[int(k)] = v
    for v in out:
        if v not in VERSIONS:
            raise ValueError(f"{v!r} is not a version: {', '.join(VERSIONS)}")
    if "accel" in out and out.memory != "object":
        raise ValueError("accel moves the bytes in the shared memory object: add memory=object")
    return out


def config(versions, top="tb", system="tb.dut"):
    """The config for the top module ``top``, with the copy system at ``system``. Without `default liblist`: that would come before the library of the channel for what is inside the channel.
    In a mix the accelerator is never the version for all: a channel without its rule is then a detailed one, which has the parts that the testbench looks at, so `wrong` can report it."""
    common = max([v for v in versions if v != "accel"] or versions, key=versions.count)
    rules = [f"cell copy_channel use {common}.copy_channel;"]
    rules += [f"instance {system}.ch{k} use {v}.copy_channel;" for k, v in enumerate(versions) if v != common]
    if versions.memory == "object":
        rules.append("cell ram use object.ram;")
    return "\n    ".join(["config pick;", f"design work.{top};", "cell rv_if use work.rv_if;", *rules]) + "\nendconfig\n"


def is_shared(f):
    return f.stem in SHARED or f.stem.endswith("_pkg")


def copies(files, says=True, shared=False):
    """{version: files of a design with it} to {version: {file name: text}}, of the files of a channel. With ``says`` each module says who it is.
    ``shared``: also the files that are not of a channel."""
    out = {}
    for version, fs in files.items():
        out[version] = {}
        for f in fs:
            if shared or not is_shared(f):
                sign = 'initial $display("version %m %l");\n' if says else ""
                text, n = re.subn(r"^endmodule\b", sign + "endmodule", f.read_text(), flags=re.M)
                assert n == 1, f"{f}: {n} modules, not one"
                out[version][f.name] = f'`line 1 "{f}" 0\n{text}'
    return out


def arguments(d, shared, libs):
    """The files for Verilator, each library after its name. Packages first (one is in mem_if.sv), because the libraries use them, and `work` again as the last:
    otherwise Verilator does not find the config."""
    first = [f for f in shared if f.stem.endswith("_pkg") or f.stem == "mem_if"]
    args = ["-work", "work", *map(str, first)]
    for lib, texts in libs.items():
        args += ["-work", lib, *(str(d / lib / n) for n in texts)]
    return [*args, "-work", "work", *(str(f) for f in shared if f not in first), str(d / "tb.sv"), str(d / "pick.sv"), "--top", "pick"]


def compilation(files, versions, top, head, edit=None, memory=""):
    """The design read by the front end's parser through libraries, with the config as the top: (compilation, what must live as long as it, errors).
    ``files``: as for `copies`; ``head``: text before each file, as the defines; ``edit``: a planted bug, (file, pattern, new text), where the file is
    `pick.sv` or one of a library, as in `Choice.planted`. ``memory``: the instance `shared` of `mem_if`, for `memory=object`. The parts call it by that name,
    so it must be above them: the design is then `dut` in a module `tb`."""
    rules = config(versions) if memory else config(versions, top, top)
    texts = copies(files, says=False)
    if memory:
        texts["object"] = copies({"object": [OBJECT]}, says=False, shared=True)["object"]
    if edit:
        where, *change = edit
        lib, _, name = where.rpartition("/")
        text, n = re.subn(*change, texts[lib][name] if lib else rules, count=1, flags=re.S)
        assert n == 1, f"no place for {edit}"
        if lib:
            texts[lib][name] = text
        else:
            rules = text
    options = pyslang.ast.CompilationOptions()
    options.topModules = {"pick"}
    options.defaultTimeScale = pyslang.TimeScale.fromString("1ns/1ps")      # only the original's files have one, and slang wants all or none
    bag, sm = pyslang.Bag([options]), pyslang.SourceManager()
    loader = pyslang.driver.SourceLoader(sm)
    with tempfile.TemporaryDirectory() as d:        # a library can only be read from files
        work = {f.name: f'`line 1 "{f}" 0\n{f.read_text()}' for f in files[versions[0]] if is_shared(f)}
        if memory:
            work = {MEM_IF.name: f'`line 1 "{MEM_IF}" 0\n{MEM_IF.read_text()}', **work,
                    "tb.sv": f"module tb;\n  bit clk, rst;\n  {memory}\n  {top} dut (.clk(clk), .rst(rst));\nendmodule\n"}
        for lib, texts in {**texts, "work": work}.items():
            (Path(d) / lib).mkdir()
            for n, t in texts.items():
                (Path(d) / lib / n).write_text(head + t)
                if lib == "work":
                    loader.addFiles(f"{d}/{lib}/{n}")
                else:
                    loader.addLibraryFiles(lib, f"{d}/{lib}/{n}")
        (Path(d) / "pick.sv").write_text(rules)
        loader.addFiles(f"{d}/pick.sv")
        c = pyslang.ast.Compilation(bag)
        for t in loader.loadAndParseSources(bag):
            c.addSyntaxTree(t)
        errors = [d for d in c.getAllDiagnostics() if d.isError()]
    return c, (sm, loader), [str(e) for e in loader.errors] + ([pyslang.DiagnosticEngine.reportAll(sm, errors)] if errors else [])


def chosen(top):
    """The instances in the channels below ``top``, and the memories on the object, elaborated, in the words of the simulator, for `wrong`."""
    out = []

    def visit(m):
        if m.kind == pyslang.ast.SymbolKind.Instance and (m.definition.name not in SHARED or m.definition.sourceLibrary.name == "object"):
            path = m.hierarchicalPath[len(top.hierarchicalPath):]
            out.append(f"version tb.dut{path} {m.definition.sourceLibrary.name}.{m.definition.name}")

    for m in top.body:
        m.visit(visit)
    return out


def wrong(lines, versions, libs, who="the simulator", memories=()):
    """What the simulator (or the front end, ``who``) says about its instances (`version tb.dut.ch0.rd gform.rd_engine`) against ``versions``: (differences, the version of each channel).
    Each channel must have all modules of its library, and no other. ``memories``: the instances of `ram`, which with `memory=object` must be of that library."""
    found, bad = [set() for _ in versions], []
    objects = {f"tb.dut.{m}": "nothing" for m in memories} if versions.memory == "object" else {}
    for x in lines:
        _, inst, cell = x.split()
        m = re.match(r"tb\.dut\.ch(\d+)(\.|$)", inst)
        if m:
            found[int(m[1])].add(cell)
        elif inst in objects:
            objects[inst] = cell
        else:
            bad.append(f"{inst} is {cell}, but it is not in a channel")
    bad += [f"memory {m} should be object.ram, {who} has {cell}" for m, cell in objects.items() if cell != "object.ram"]
    seen = []
    for k, (v, cells) in enumerate(zip(versions, found)):
        names = sorted({c.split(".")[0] for c in cells})
        seen.append("+".join(names) or "nothing")
        want = {f"{v}.{n.split('.')[0]}" for n in libs[v]}
        if cells != want:
            diff = sorted(cells ^ want)
            bad.append(f"channel {k} should be {v}, {who} has {seen[-1]}: {', '.join(diff[:3])}{' ..' if len(diff) > 3 else ''}")
    return bad, seen
