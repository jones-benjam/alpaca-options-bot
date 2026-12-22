"""Profit taking, checked again: Run 2's live trades replayed on 5-minute prices, and a
paired month-by-month test of each exit rule against today's rules. Read-only."""
from pathlib import Path
import sys, json, statistics as st, datetime as dt, collections
from zoneinfo import ZoneInfo
R = str(Path(__file__).resolve().parents[2])
sys.path[:0]=[R,R+"/research/profit_taking"]
from alpaca import Alpaca, DATA
import exits as E
api=Alpaca(); ET=ZoneInfo("America/New_York")
def bars(s,start,tf="5Min"):
    out,t=[],None
    while True:
        p=api._req("GET",f"{DATA}/v1beta1/options/bars",{"symbols":s,"timeframe":tf,"start":start,"limit":10000,"page_token":t})
        out+=(p.get("bars") or {}).get(s,[]); t=p.get("next_page_token")
        if not t: return out
print("LIVE TRADES replayed on 5-minute closes (last trade prices, not quotes)")
T=[("COIN270115P00110000",11.50,"2026-12-02T14:50:00Z",1,"+6% sold"),("NFLX270115P00061000",3.25,"2026-12-02T14:50:00Z",4,"-56% sold"),
("MSTR270115P00090000",13.30,"2026-12-02T14:50:00Z",1,"+140% open"),("AAPL270115C00355000",9.55,"2026-12-02T15:45:00Z",1,"-52% sold"),
("IWM270115C00280000",5.35,"2026-12-02T14:50:00Z",1,"-50% sold"),("IWM270122C00271000",7.16,"2026-12-08T17:40:00Z",1,"-51% sold")]
tot={"cur":0,"new":0}
for s,p0,start,q,act in T:
    b=bars(s,start); res={}
    for nm,rule in (("cur",E.RULES["CURRENT (today)"]),("new",E.RULES["TRAIL25 from +30%"])):
        pk=p0; r=None
        for x in b:
            c=x["c"]; pk=max(pk,c)
            if c<=p0*.5 or rule(p0,pk,c):
                r=(dt.datetime.fromisoformat(x["t"].replace("Z","+00:00")).astimezone(ET).strftime("%b %d %H:%M"),c,pk); break
        res[nm]=r or ("still open",b[-1]["c"],pk); tot[nm]+=(res[nm][1]-p0)*100*q
    print(f"{s[:4]:5} paid {p0:5.2f} actual {act:12}", *[f"| {k}: {v[0]} @ {v[1]:.2f} ({v[1]/p0-1:+.0%}, best {v[2]/p0-1:+.0%})" for k,v in res.items()])
print("total $",{k:round(v) for k,v in tot.items()})
paths=[p for p in json.loads(E.PATHS.read_text()) if len(p["closes"])>=5]
def paired(ps,a,b):
    by=collections.defaultdict(list)
    for p in ps: by[p["expiry"]].append(E.run(p["closes"],a)[0]-E.run(p["closes"],b)[0])
    m=[sum(v)/len(v) for v in by.values()]; se=st.stdev(m)/len(m)**.5
    return f"{st.mean(m):+.1%} +-{se:.1%} (t {st.mean(m)/se:+.1f}, better in {sum(x>0 for x in m)}/{len(m)} months)"
cur=E.RULES["CURRENT (today)"]
print("\nPAIRED by expiry month: rule minus CURRENT")
for lab,ps in (("momentum side",[p for p in paths if p["mom_agrees"]]),("both sides",paths)):
    for n in ("TRAIL25 from +30%","TP75: sell all at +75%","HOLD (stop and time only)","TP50: sell all at +50%"):
        print(f" {lab:14} {n:28} all {paired(ps,E.RULES[n],cur)} | test {paired([p for p in ps if p['expiry']>E.SPLIT],E.RULES[n],cur)}")
print("\nSTOP LEVEL (current profit rules), momentum side: avg / sd / worst-quartile")
for sl in (.35,.50,.65,1.0):
    E.STOP=sl
    for h,k in (("train",lambda p:p["expiry"]<=E.SPLIT),("test",lambda p:p["expiry"]>E.SPLIT)):
        r=[E.run(p["closes"],cur)[0] for p in paths if p["mom_agrees"] and k(p)]
        print(f"  stop -{sl:.0%} {h:5} avg {st.mean(r):+.0%} sd {st.stdev(r):.2f} median {st.median(r):+.0%}")
