"""How jumpy is the 12-1 month signal, does averaging its end points calm it, and how do
bets re-entered right after a stop compare with normal ones? Also the risk read's history. Read-only."""
from pathlib import Path
import sys, json, math, statistics as st, collections, datetime as dt
R = str(Path(__file__).resolve().parents[2])
sys.path[:0]=[R,R+"/research/profit_taking"]
import config as C, exits as E
from alpaca import Alpaca
from measure_option_cost import stock_bars
api=Alpaca(); adj=stock_bars(api,"2019-06-01","all")
S=sorted(adj["SPY"]); N=C.UNIVERSE
P={s:[adj.get(s,{}).get(d) for d in S] for s in N}
def pt(s,i): 
    a,b=P[s][i-251],P[s][i-20]; return b/a-1 if a and b else None
def sm(s,i,w=5):
    A=[P[s][i-251+k] for k in range(-(w//2),w//2+1)]; B=[P[s][i-20-k] for k in range(0,w)]
    return (sum(B)/w)/(sum(A)/w)-1 if all(A) and all(B) else None
def rank(x):
    o=sorted(range(len(x)),key=lambda k:x[k]); r=[0]*len(x)
    for p,k in enumerate(o): r[k]=p
    return r
def ic(a,b):
    a,b=rank(a),rank(b); m=(len(a)-1)/2; return sum((x-m)*(y-m) for x,y in zip(a,b))/sum((x-m)**2 for x in a)
st0=260
print("data",S[0],S[-1])
for nm,f in (("point-to-point (live)",pt),("5-day averaged ends",lambda s,i:sm(s,i,5)),("11-day averaged ends",lambda s,i:sm(s,i,11))):
    fl=ob=0
    for s in N:
        pv=None
        for i in range(st0,len(S)):
            v=f(s,i)
            if v is None: continue
            ob+=1
            if pv is not None and (v>0)!=(pv>0): fl+=1
            pv=v
    ics=[];hit=[]
    for i in range(st0,len(S)-16,16):
        r=[(f(s,i),P[s][i+16]/P[s][i]-1) for s in N if f(s,i) is not None and P[s][i+16] and P[s][i]]
        if len(r)>=8:
            ics.append(ic([a for a,_ in r],[b for _,b in r])); hit+=[st.mean((1 if a>0 else -1)*b for a,b in r)]
    q=lambda x:f"{st.mean(x):+.3f} (t {st.mean(x)/(st.stdev(x)/len(x)**.5):+.1f})"
    print(f"{nm:24} sign flips per name-year {fl/ob*252:4.1f} | rank IC {q(ics)} | signed next-16-session return {q(hit)} n={len(ics)}")
al=[st.mean(P[s][i+16]/P[s][i]-1 for s in N if P[s][i] and P[s][i+16]) for i in range(st0,len(S)-16,16)]
print(f"{'always long (baseline)':24} next-16-session return {st.mean(al):+.3f} (t {st.mean(al)/(st.stdev(al)/len(al)**.5):+.1f})")
# re-entry after a stop: the stock's next 16 sessions in the bet's direction, after a -50% stop vs at a normal entry
idx={d:i for i,d in enumerate(S)}
paths=[p for p in json.loads(E.PATHS.read_text()) if len(p["closes"])>=5 and p["mom_agrees"]]
nor,aft=collections.defaultdict(list),collections.defaultdict(list)
for p in paths:
    sg=1 if p["kind"]=="call" else -1
    fw=lambda d:(sg*(P[p["symbol"]][idx[d]+16]/P[p["symbol"]][idx[d]]-1)) if d in idx and idx[d]+16<len(S) else None
    v=fw(p["entry"]); 
    if v is not None: nor[p["expiry"]].append(v)
    for d,c in zip(p["days"][1:],p["closes"][1:]):
        if c<=.5*p["closes"][0]:
            v=fw(d)
            if v is not None: aft[p["expiry"]].append(v)
            break
def cl(b):
    m=[st.mean(v) for v in b.values()]; return f"{st.mean(m):+.2%} (t {st.mean(m)/(st.stdev(m)/len(m)**.5):+.1f}), right {sum(x>0 for v in b.values() for x in v)/sum(map(len,b.values())):.0%}, n={sum(map(len,b.values()))}"
print("\nnormal entry, next 16 sessions in bet's direction:",cl(nor)); print("re-entry right after a stop:                      ",cl(aft))
# risk read history in Run 2
sp=P["SPY"]
import risk
print("\nrisk read since Dec 2:",[(S[i][5:],risk.risk_read(sp[max(0,i-300):i])[0]) for i in range(idx["2026-12-02"],len(S))]+[("next",risk.risk_read(sp[-300:])[0])])
h=[risk.risk_read(sp[i-300:i])[0] for i in range(301,len(S))]; print("halved on",f"{sum(x<1 for x in h)/len(h):.0%}","of days since",S[301])
raw=stock_bars(api,"2026-12-01","raw")["SPY"]; print("SPY Dec1->last raw",f"{raw[max(raw)]/raw['2026-12-01']-1:+.2%}","total return",f"{adj['SPY'][max(raw)]/adj['SPY']['2026-12-01']-1:+.2%}",max(raw))
