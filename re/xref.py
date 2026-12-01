import re,sys,bisect,struct
d=open('F:/mario3d/extracted/sm3dl-eur/code.bin'.replace('/f/','F:/'),'rb').read()
B=0x100000
funcs=[int(x,16) for x in open('funcs.txt')]
def fn(a): return funcs[bisect.bisect_right(funcs,a)-1]
def cstr(a):
    o=a-B
    if not(0<=o<len(d)): return None
    e=d.find(b'\0',o)
    s=d[o:e]
    if 3<=len(s)<80 and all(32<=c<127 for c in s): return s.decode()
refs=[]
for line in open('disasm.txt'):
    m=re.match(r'([0-9a-f]{8}): add (r\d+), pc, #(\d+)$',line.strip())
    if m:
        a=int(m[1],16); t=a+8+int(m[3])
        s=cstr(t)
        if s: refs.append((a,s))
    m=re.match(r'([0-9a-f]{8}): ldr (r\d+), \[0x([0-9a-f]+)\]$',line.strip())
    if m:
        a=int(m[1],16); p=int(m[3],16)-B
        if 0<=p<len(d)-4:
            t=struct.unpack_from('<I',d,p)[0]; s=cstr(t)
            if s: refs.append((a,s))
import pickle; pickle.dump(refs,open('refs.pkl','wb'))
pat=re.compile(sys.argv[1])
for a,s in refs:
    if pat.search(s): print(hex(a),'f_%08x'%fn(a),s)
