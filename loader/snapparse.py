"""Snapshot (.nksn) chunk 0x4f reader. Strict: every byte must be accounted for, else it raises."""
import struct
class Bad(ValueError): pass
class R:
    def __init__(s,b,p=0): s.b=b; s.p=p
    def take(s,n):
        if s.p+n>len(s.b): raise Bad("past end at %d"%s.p)
        x=s.b[s.p:s.p+n]; s.p+=n; return x
    def u8(s): return s.take(1)[0]
    def u16(s): return struct.unpack("<H",s.take(2))[0]
    def u32(s): return struct.unpack("<I",s.take(4))[0]
def slot(r):
    f=r.u8()
    if f==0: return None
    if f!=1: raise Bad("slot flag %d at %d"%(f,r.p-1))
    i=r.u16(); n=r.u32(); return i,r.take(n)
def rack(r):
    "0x3a body: 8 effect slots"
    a=r.p; z=r.u8(); v=r.u16()
    if z or not 0x10<=v<=0x13: raise Bad("rack v%#x at %d"%(v,a))
    n=r.u32() if v>=0x13 else 8
    if n>64: raise Bad("rack n")
    s=[slot(r) for _ in range(n)]
    return r.b[a:r.p],s,v
def mods(r,n):
    "0x3b (16 slots) / 0x3c (32?) body"
    a=r.p; z=r.u8(); v=r.u16()
    if z or not 0x10<=v<=0x13: raise Bad("mods v%#x at %d"%(v,a))
    if v>=0x13: n=r.u32()
    s=[slot(r) for _ in range(n)]
    return r.b[a:r.p],s,v
def struct_obj(r):
    a=r.p
    if r.u8()!=1: raise Bad("not a structured object at %d"%a)
    r.u16(); r.take(r.u32()); r.take(r.u32()); r.take(r.u32()); return r.b[a:r.p]
def group(r):
    a=r.p; z=r.u8(); v=r.u16()
    if z or not 1<=v<=4: raise Bad("group v%d at %d"%(v,a))
    vol,pan,tune=struct.unpack("<fff",r.take(12)); flags=r.take(12)
    rk,_,rv=rack(r)
    for n in range(26,200):  # playback block: its end is where both modulator lists parse
        t=R(r.b,r.p+n)
        try: m,_,_=mods(t,16); e,_,_=mods(t,32); break
        except (Bad,struct.error): pass
    else: raise Bad("no modulators after rack at %d"%r.p)
    post=r.take(n); r.p=t.p
    tail=r.take(9 if v>=4 else 1)
    return dict(v=v,vol=vol,pan=pan,tune=tune,flags=flags,rack=rk,rv=rv,post=post,mods=m,ext=e,tail=tail)
def strings(r):
    n=r.u32()
    if n>200000: raise Bad("string count %d at %d"%(n,r.p))
    a=r.p; out=[]
    for _ in range(n):
        out.append(r.take(r.u32()))
    return out
def snapshot(f):
    r=R(f)
    if r.u8(): raise Bad("lead")
    v=r.u16(); pre=r.u32() if v>=3 else 0
    if r.u16()!=0x33: raise Bad("no group chunk")
    g=R(r.take(r.u32())); groups=[group(g) for _ in range(g.u32())]
    if g.p!=len(g.b): raise Bad("groups leave %d of %d bytes"%(len(g.b)-g.p,len(g.b)))
    r1=rack(r)[0]; r2=rack(r)[0]; buses=[struct_obj(r) for _ in range(16)]
    main=rack(r)[0] if v>=3 else None
    a=r.p; scripts=[]
    for _ in range(5):
        q=r.p; strings(r); scripts.append(f[q:r.p])
    if v==2: main=rack(r)[0]
    if r.p!=len(f): raise Bad("%d bytes left over"%(len(f)-r.p))
    return dict(v=v,pre=pre,groups=groups,insert=r1,send=r2,buses=buses,main=main,scripts=scripts)

def script_split(b):
    """0x06 chunk -> (everything before the saved values, saved values, rest). Layout: u8 0, u16 version, u32 n source,
    3 bytes, u32 n digest, u32 n name, u32 -1, saved values (or -1 / empty for an unused slot)"""
    r=R(b); r.take(3); n=r.u32()
    if n==0xffffffff: return None
    for lead in (3,2,1,0,4,5,6,7,8):
        t=R(b,r.p)
        try:
            t.take(n); t.take(lead)
            d=t.u32()
            if d not in (0,16,0xffffffff): continue
            if d==16: t.take(d)
            m=t.u32()
            if m>400 and m!=0xffffffff: continue
            if m!=0xffffffff: t.take(m)
            if t.take(4)!=b"\xff"*4: continue
            q=t.p; strings(t)
            if len(b)-t.p<=16: return b[:q],b[q:t.p],b[t.p:],lead
        except (Bad,struct.error): pass
    return False
