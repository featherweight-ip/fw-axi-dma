"""The mutants, shared by hang.py and bench/run.py."""
ACT = "if (desc.has && !cmd_done && cmd.room)"
EDITS = {
    # write engine: a W beat also waits for room on AW
    "mut": [("if (bon && w.room &&", "if (bon && aw.room && w.room &&")],
    # read engine: the command is sent after the last AR
    "rd-last": [(ACT, "if (run && left == 0 && !cmd_done && cmd.room)")],
    # read engine: the command also waits for room on AR
    "rd-room": [(ACT, "if (desc.has && !cmd_done && cmd.room && ar.room)")],
    # read engine: the command waits until the AR side has had room three times ("let the ARs get ahead")
    "rd-pace": [(ACT, """if (run && !p1 && ar.room) begin : pace1
                p1 <= 1'b1;
            end
            if (p1 && !p2 && ar.room) begin : pace2
                p2 <= 1'b1;
            end
            if (p2 && !cmd_done && cmd.room && ar.room)"""),
                ("    bit             run; ", "    bit             p1, p2;\n    bit             run; "),
                ("cmd_done <= 1'b0; run <= 1'b0;", "cmd_done <= 1'b0; run <= 1'b0; p1 <= 1'b0; p2 <= 1'b0;"),
                ("                cmd_done <= 1'b0;\n", "                cmd_done <= 1'b0; p1 <= 1'b0; p2 <= 1'b0;\n")],
}


def mutate(name, text):
    for a, b in EDITS[name]:
        if text.count(a) != 1:
            raise SystemExit(f"{name}: {a!r} occurs {text.count(a)} times")
        text = text.replace(a, b)
    return text
