import re,sys,struct,bisect
d=open('F:/mario3d/extracted/sm3dl-eur/code.bin','rb').read(); B=0x100000
funcs=[int(x,16) for x in open('F:/mario3d/re/funcs.txt')]
lines={}
for l in open('F:/mario3d/re/disasm.txt'):
    a,_,t=l.partition(': '); lines[int(a,16)]=t.rstrip()
def w(a): return struct.unpack_from('<I',d,a-B)[0]
def f(a): return struct.unpack_from('<f',d,a-B)[0]
def cs(a):
    o=a-B
    if 0<=o<len(d):
        e=d.find(b'\0',o); s=d[o:e]
        if 2<len(s)<60 and all(32<=c<127 for c in s): return s.decode()
for arg in sys.argv[1:]:
    s=int(arg,16); i=bisect.bisect_right(funcs,s); e=funcs[i] if i<len(funcs) else s+0x400
    print('==== f_%08x'%s)
    for a in range(s,e,4):
        t=lines.get(a)
        if t is None: continue
        note=''
        m=re.search(r'\[0x([0-9a-f]+)\]',t)
        if m:
            p=int(m[1],16); v=w(p)
            note=' ; =0x%x'%v + (' (%g f)'%f(p) if t.startswith('vldr') else '') + ((' "%s"'%cs(v)) if cs(v) else '')
        m=re.match(r'add r\d+, pc, #(\d+)',t)
        if m and cs(a+8+int(m[1])): note=' ; "%s"'%cs(a+8+int(m[1]))
        print('%08x: %s%s'%(a,t,note))
