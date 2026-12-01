import struct,sys,os
def yaz0(b):
    assert b[:4]==b'Yaz0'; n=struct.unpack('>I',b[4:8])[0]; o=bytearray(); i=16
    while len(o)<n:
        f=b[i]; i+=1
        for k in range(8):
            if len(o)>=n: break
            if f&0x80: o.append(b[i]); i+=1
            else:
                x=(b[i]<<8)|b[i+1]; i+=2; dist=(x&0xfff)+1; c=x>>12
                if c==0: c=b[i]+0x12; i+=1
                else: c+=2
                for _ in range(c): o.append(o[-dist])
            f<<=1
    return bytes(o)
def sarc(b):
    assert b[:4]==b'SARC'
    bom=b[6:8]; e='<' if bom==b'\xff\xfe' else '>'
    dstart=struct.unpack(e+'I',b[0xc:0x10])[0]
    sfat=0x14; cnt=struct.unpack(e+'H',b[sfat+6:sfat+8])[0]
    nodes=sfat+12; sfnt=nodes+16*cnt; names=sfnt+8; out=[]
    for k in range(cnt):
        h,attr,s,en=struct.unpack(e+'IIII',b[nodes+16*k:nodes+16*k+16])
        name=''
        if attr&0x01000000:
            no=names+(attr&0xffff)*4; name=b[no:b.index(b'\0',no)].decode()
        out.append((name,b[dstart+s:dstart+en]))
    return out
if __name__=='__main__':
    src,dst=sys.argv[1],sys.argv[2]; b=open(src,'rb').read()
    if b[:4]==b'Yaz0': b=yaz0(b)
    for n,data in sarc(b):
        p=os.path.join(dst,n); os.makedirs(os.path.dirname(p) or dst,exist_ok=True); open(p,'wb').write(data); print(len(data),n)

def narc(b):
    o=0x10; out=[]
    assert b[o:o+4]==b'BTAF'; fsz=struct.unpack('<I',b[o+4:o+8])[0]; cnt=struct.unpack('<H',b[o+8:o+10])[0]
    fat=[struct.unpack('<II',b[o+12+8*k:o+20+8*k]) for k in range(cnt)]
    n=o+fsz; assert b[n:n+4]==b'BTNF'; nsz=struct.unpack('<I',b[n+4:n+8])[0]; fnt=n+8
    g=n+nsz; assert b[g:g+4]==b'GMIF'; img=g+8
    names={}
    def walk(did,path):
        e=fnt+8*(did&0xfff); sub,first,_=struct.unpack('<IHH',b[e:e+8]); p=fnt+sub; fid=first
        while True:
            l=b[p]; p+=1
            if l==0: break
            nm=b[p:p+(l&0x7f)].decode(); p+=l&0x7f
            if l&0x80:
                d=struct.unpack('<H',b[p:p+2])[0]; p+=2; walk(d,path+nm+'/')
            else: names[fid]=path+nm; fid+=1
    walk(0xf000,'')
    return [(names.get(k,'file%d'%k),b[img+s:img+e]) for k,(s,e) in enumerate(fat)]
def unpack(b):
    if b[:4]==b'Yaz0': b=yaz0(b)
    return sarc(b) if b[:4]==b'SARC' else narc(b)
