"""Cell area per register group of a compared engine (recipe fast 6): its flops, and the logic that feeds only that group.
Run compare.py first.

  python checks/ppa/cones.py 32 wr_lower_safe wr_a2gr      DW, then folders of rundir/ppa/compare/a32d<DW>"""
import re,sys
from collections import defaultdict
lib=open('packages/openroad-pdk-sky130/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib').read()
A={m[1]:float(m[2]) for m in re.finditer(r'cell \("?(\w+)"?\) \{.*?\n\s+area : ([\d.]+);',lib,re.S)}
OUT={'X','Y','Q','Q_N','HI','LO','COUT','SUM'}
norm=lambda s:re.sub(r'\s+','',s).lstrip('\\')
grp=lambda q:re.sub(r'_cz\d+$','',re.sub(r'(\[\d+\])+$','',q)).replace('_0000_','(unnamed)')
for n in sys.argv[2:]:
    t=open(f'rundir/ppa/compare/a32d{sys.argv[1]}/{n}/3.v').read()
    drv,cells,ends={},[],defaultdict(set)
    for m in re.finditer(r'^  (sky130_fd_sc_hd__\w+) (\\?\S+) \((.*?)\);',t,re.M|re.S):
        pins={p:norm(v) for p,v in re.findall(r'\.(\w+)\((.*?)\)\s*(?:,|$)',m[3].strip(),re.S)}
        i=len(cells); ff='__df' in m[1] or '__edf' in m[1]
        cells.append((A[m[1]],ff,[v for p,v in pins.items() if p not in OUT and p!='CLK'],[v for p,v in pins.items() if p in OUT]))
        for v in cells[-1][3]: drv[v]=i
    ali={norm(a):norm(b) for a,b in re.findall(r'^  assign (.*?) = (.*?);',t,re.M)}
    def src(v):
        while v not in drv and v in ali: v=ali[v]
        return drv.get(v)
    outs=set()
    for r,names in re.findall(r'^  output (\[\d+:\d+\] )?(\S+);',t,re.M):
        names=names.lstrip('\\'); outs|={f'{names}[{i}]' for i in range(int(r[1:].split(':')[0])+1)} if r else {names}
    reach=defaultdict(set)
    def walk(v,g):
        st=[v]
        while st:
            i=src(st.pop())
            if i is None or cells[i][1] or g in reach[i]: continue
            reach[i].add(g); st+=cells[i][2]
    for a,ff,ins,o in cells:
        if ff:
            for v in ins: walk(v,grp(o[0]))
    for v in outs: walk(v,'pin '+grp(v))
    g=defaultdict(lambda:[0,0.,0.]); shared=dead=0.
    for i,(a,ff,ins,o) in enumerate(cells):
        if ff: g[grp(o[0])][0]+=1; g[grp(o[0])][1]+=a
        elif len(reach[i])==1: g[next(iter(reach[i]))][2]+=a
        elif reach[i]: shared+=a
        else: dead+=a
    print(f'== {n}: {sum(c[0] for c in cells):.0f} um2, logic shared by groups {shared:.0f}, unreached {dead:.0f}')
    for k,(c,f,l) in sorted(g.items(),key=lambda x:-x[1][1]-x[1][2]):
        if f+l>90: print(f'   {k:26}{c:4} flops {f:6.0f}  own logic {l:6.0f}  sum {f+l:6.0f}')
