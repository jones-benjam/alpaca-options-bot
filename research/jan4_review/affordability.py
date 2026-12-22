"""What one contract and one debit spread cost on each of Midas's 16 names today, against
the full ($1,500) and halved ($750) bet. Read-only."""
from pathlib import Path
import sys, datetime as dt
from zoneinfo import ZoneInfo
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import bot, config as C
b=bot.Bot(dry=True); now=dt.datetime.now(ZoneInfo("America/New_York")); b.to_close=300
view,_=b.market_view(now); t=now.date(); n=[0]*4
print("SINGLE vs SPREAD (mid prices now)")
for s in C.UNIVERSE:
    v=view[s]; k="call" if v["mom"]>0 else "put"
    ch=b.api.option_chain(s,type=k,expiration_date_gte=(t+dt.timedelta(30)).isoformat(),expiration_date_lte=(t+dt.timedelta(60)).isoformat(),strike_price_gte=f"{v['px']*.7:.2f}",strike_price_lte=f"{v['px']*1.3:.2f}")
    by={}
    for sym,sn in ch.items():
        q=bot.read_quote(sn,None); o=bot.parse_occ(sym); d=(sn.get("greeks") or {}).get("delta")
        if q and o and d is not None and q[0]>0: by.setdefault(o[1],[]).append((abs(d),q[2],o[3]))
    if not by: print(s,"none"); continue
    e=min(by,key=lambda x:abs((x-t).days-45)); L=min(by[e],key=lambda x:abs(x[0]-.5)); H=min(by[e],key=lambda x:abs(x[0]-.25))
    deb=(L[1]-H[1])*100; one=L[1]*100; g=lambda d:d*100*v["px"]*abs(v["beta"])/1000
    n[0]+=one<=1500; n[1]+=one<=750; n[2]+=deb<=1500; n[3]+=deb<=750
    print(f"{s:5} {k:4} single ${one:5.0f} gross {g(L[0]):4.0f}% | spread {L[2]:g}/{H[2]:g} ${deb:5.0f} gross {g(L[0]-H[0]):4.0f}%")
print("affordable: single full/half",n[0],n[1],"spread full/half",n[2],n[3],"of",len(C.UNIVERSE))
