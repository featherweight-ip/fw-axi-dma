"""The map parameter of an elaborated map module, fields taken by name from its type."""


def param(ast, inst, name):
    """(type, value) of a parameter of an elaborated instance."""
    p = next(m for m in inst.body if m.kind == ast.SymbolKind.Parameter and m.name == name)
    return p.type, p.value


def regions(ast, inst):
    """The map of an instance as [(kind, base, size, port)], fields taken by name from the type."""
    t, v = param(ast, inst, "MAP")
    t = t.canonicalType
    et = t.elementType.canonicalType
    fields = [(f.name, f.type.canonicalType, getattr(f, "bitOffset", 0)) for f in et if f.kind == ast.SymbolKind.Field]
    out = []
    if t.isIntegral:                                    # packed array: one number; [N-1:0] has element 0 lowest, [0:N-1] highest
        n, w, bits = t.range.width, et.bitWidth, int(v.value)
        elems = [(bits >> (i * w)) & ((1 << w) - 1) for i in range(n)]
        if t.range.left < t.range.right:
            elems.reverse()
    else:
        elems = list(v.value)
    for e in elems:
        r = {}
        for i, (n, ft, off) in enumerate(fields):
            if et.isIntegral:
                e_int = e if isinstance(e, int) else int(getattr(e, "value", e))
                x = (e_int >> off) & ((1 << ft.bitWidth) - 1)
            else:
                f = getattr(e, "value", e)[i]
                x = int(getattr(f, "value", f))
            if ft.kind == ast.SymbolKind.EnumType:
                x = next(m.name for m in ft if m.kind == ast.SymbolKind.EnumValue and int(m.value.value) == x)
            r[n] = x
        out.append((r["kind"], r["base"], r["size"], r["port"]))
    return out
