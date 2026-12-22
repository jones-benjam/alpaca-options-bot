"""The watchdog: notices when Run 2 needs a person, and says so in a GitHub issue.

GitHub's "Watchdog" job is asked to run this every 15 minutes, but GitHub starts only a
few of a busy schedule's runs, so it also runs after every Daily journal. Expect an
alert within hours, not minutes. It checks, from outside:
  - Midas answers on Fly and its data is fresh (updated in the last 15 minutes)
  - the Mac mini (Dionysus) has checked in within 90 minutes
  - no drawdown brake or kill switch has fired
A problem must show on two checks 10 minutes apart before it counts, so a
restart or a slow page never raises an alarm. Then it opens one issue labelled
"watchdog" and assigns it to the repo owner (GitHub notifies an assignee, but not an
owner who does not watch the repo), updates it only when the problems
change, and closes it when everything is back to normal.

    python3 watchdog.py check     # print the problems now (no GitHub needed)
    python3 watchdog.py run       # the job: check, recheck, update the issue
    python3 watchdog.py drill     # open and close a test issue, to prove the alert reaches you
    python3 watchdog.py selftest

Reads only public pages; needs GITHUB_TOKEN and GITHUB_REPOSITORY for the issue.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.request

BASE = os.environ.get("LIVE_URL", "https://msbc5220-optbot.fly.dev").rstrip("/")
STALE_MIN = 15        # Midas's snapshot older than this: it has stopped
QUIET_MIN = 90        # no check-in from the Mac mini for this long
RECHECK_SECONDS = 600
LABEL = "watchdog"


def get_json(url, timeout=20):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


def problems(state, inbox, now):
    """What needs a person, as short sentences. Empty when all is well."""
    out = []
    if not state:
        return ["Midas's dashboard on Fly did not answer (the bot may be down or restarting)."]
    try:
        age = (now - dt.datetime.fromisoformat(state["as_of"])).total_seconds() / 60
    except (KeyError, ValueError, TypeError):
        age = None
    if age is None or age > STALE_MIN:
        out.append(f"Midas's data is {'of unknown age' if age is None else f'{age:.0f} minutes old'}: "
                   "its main loop may have stopped.")
    risk = state.get("risk") or {}
    if risk.get("brake"):
        out.append(f"Drawdown brake: {risk.get('brake_text') or 'level ' + str(risk['brake'])} "
                   f"(down {risk.get('drawdown_pct', '?')}% from the high).")
    lines = " ".join(state.get("log") or [])
    if "KILL" in lines.upper() and "kill switch" in lines.lower():
        out.append("Midas's log mentions the kill switch.")
    d = (inbox or {}) if isinstance(inbox, dict) else {}
    seen = d.get("last_seen")
    if not seen and d.get("waiting"):
        pass                     # Midas restarted moments ago; his next check-in is at most 30 minutes away
    elif not seen:
        out.append("No check-in from the Mac mini (Dionysus) since Midas last restarted.")
    else:
        try:
            quiet = (now - dt.datetime.fromisoformat(seen)).total_seconds() / 60
        except ValueError:
            quiet = None
        if quiet is None or quiet > QUIET_MIN:
            out.append(f"The Mac mini (Dionysus) has been quiet for {quiet / 60:.1f} hours: "
                       "it may be off, asleep or failing." if quiet else "The Mac mini's last check-in is unreadable.")
    return out


def check_now():
    now = dt.datetime.now(dt.timezone.utc)
    return problems(get_json(BASE + "/api/state"), get_json(BASE + "/api/dionysus"), now)


# ---- the GitHub issue -------------------------------------------------------
def gh(method, path, body=None):
    url = "https://api.github.com/repos/" + os.environ["GITHUB_REPOSITORY"] + path
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
                                          "Accept": "application/vnd.github+json",
                                          "User-Agent": "optbot-watchdog"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


def owner():
    """Who to assign an alert to: the account that owns the repository."""
    return [os.environ.get("GITHUB_REPOSITORY", "").split("/")[0]] if os.environ.get("GITHUB_REPOSITORY") else []


def report(found, api=gh, now=None):
    """Open, update or close the one watchdog issue. Returns what it did."""
    now = now or dt.datetime.now(dt.timezone.utc)
    stamp = now.strftime("%Y-%m-%d %H:%M UTC")
    open_ = api("GET", f"/issues?state=open&labels={LABEL}&per_page=5")
    issue = open_[0] if open_ else None
    body = ("The watchdog found something that needs a person:\n\n" + "\n".join(f"- {p}" for p in found)
            + f"\n\nFirst seen {stamp}. This issue updates when the problems change and closes "
            "itself when everything is back to normal.\n\nLinks: [dashboard](https://msbc5220-optbot.fly.dev) · "
            "[Dionysus](https://msbc5220-optbot.fly.dev/dionysus) · [check-in](https://msbc5220-optbot.fly.dev/api/dionysus)")
    if found and not issue:
        api("POST", "/issues", {"title": "Watchdog: " + found[0][:90], "body": body, "labels": [LABEL],
                                "assignees": owner()})
        return "opened"
    if found and issue:
        listed = [line[2:] for line in (issue.get("body") or "").splitlines() if line.startswith("- ")]
        if listed == found:
            return "unchanged"
        api("PATCH", f"/issues/{issue['number']}", {"body": body.replace("First seen", "Updated")})
        api("POST", f"/issues/{issue['number']}/comments",
            {"body": f"{stamp}: now\n\n" + "\n".join(f"- {p}" for p in found)})
        return "updated"
    if issue:
        api("POST", f"/issues/{issue['number']}/comments", {"body": f"{stamp}: all clear, closing."})
        api("PATCH", f"/issues/{issue['number']}", {"state": "closed"})
        return "closed"
    return "all clear"


def kind(problem):
    """What a problem is about, without its changing numbers ("quiet for 163.2 hours"
    and "quiet for 163.4 hours" are the same problem)."""
    return re.sub(r"[\d.,]+", "#", problem.split(":")[0])


def confirmed(first, again):
    """Problems seen on both checks, worded as on the second."""
    seen = {kind(p) for p in first}
    return [p for p in again if kind(p) in seen]


def run():
    first = check_now()
    if first:
        print("Possible problems, checking again in 10 minutes:\n- " + "\n- ".join(first))
        time.sleep(RECHECK_SECONDS)
        found = confirmed(first, check_now())
    else:
        found = []
    print(("Problems:\n- " + "\n- ".join(found)) if found else "All clear.")
    print("Issue:", report(found))


def drill(api=gh, now=None):
    """Open a clearly labelled test issue and close it, so a person can confirm that
    GitHub's email arrives. No alert had ever been opened when this was added. It carries
    no watchdog label, so it can never be mistaken for, or close, a real alert."""
    stamp = (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    issue = api("POST", "/issues", {"title": "Watchdog drill: this is only a test",
                                    "body": f"Sent {stamp} to check that alerts reach you. Nothing is wrong.",
                                    "assignees": owner()})
    api("PATCH", f"/issues/{issue['number']}", {"state": "closed"})
    return issue["number"]


def selftest():
    now = dt.datetime(2026, 12, 2, 16, 0, tzinfo=dt.timezone.utc)
    fresh = {"as_of": "2026-12-02T15:58:00+00:00", "risk": {"brake": 0}, "log": []}
    beat = {"last_seen": "2026-12-02T15:31:00+00:00"}
    assert problems(fresh, beat, now) == [], "all well"
    assert "did not answer" in problems(None, beat, now)[0]
    assert "40 minutes old" in problems(dict(fresh, as_of="2026-12-02T15:20:00+00:00"), beat, now)[0]
    assert "brake" in problems(dict(fresh, risk={"brake": 2, "brake_text": "no new bets", "drawdown_pct": -15.2}),
                               beat, now)[0].lower()
    assert "quiet for 2.0 hours" in problems(fresh, {"last_seen": "2026-12-02T14:00:00+00:00"}, now)[0]
    assert "since Midas last restarted" in problems(fresh, {"last_seen": None}, now)[0]
    assert problems(fresh, {"last_seen": None, "waiting": True}, now) == [], \
        "right after a restart, no check-in yet is not a problem"

    q1 = problems(fresh, {"last_seen": "2026-11-25T05:31:04+00:00"}, now)
    q2 = problems(fresh, {"last_seen": "2026-11-25T05:31:04+00:00"}, now + dt.timedelta(minutes=10))
    assert q1 != q2 and confirmed(q1, q2) == q2, "a problem whose numbers changed in 10 minutes is still confirmed"
    assert confirmed(q1, []) == [] and confirmed([], q2) == [], "a problem must show on both checks"

    calls, issues = [], []
    was = os.environ.get("GITHUB_REPOSITORY")
    os.environ["GITHUB_REPOSITORY"] = "someone/some-repo"

    def api(method, path, body=None):
        calls.append((method, path))
        if method == "GET":
            return [i for i in issues if i["state"] == "open"]
        if method == "POST" and path == "/issues":
            issues.append({"number": 7, "state": "open", **body})
        elif method == "PATCH":
            issues[0].update(body)
        return {}

    one = ["Midas's data is 40 minutes old: its main loop may have stopped."]
    assert report([], api, now) == "all clear" and not issues
    assert report(one, api, now) == "opened" and issues[0]["labels"] == [LABEL]
    assert issues[0]["assignees"] == ["someone"], "assigned to the owner, or GitHub tells nobody"
    assert report(one, api, now) == "unchanged", "no email every 30 minutes for the same problem"
    two = one + ["Drawdown brake: no new bets (down -15.2% from the high)."]
    assert report(two, api, now) == "updated"
    assert report([], api, now) == "closed" and issues[0]["state"] == "closed"
    issues.clear()

    def api2(method, path, body=None):
        calls.append((method, path))
        return {"number": 9}
    calls.clear()
    assert drill(api2, now) == 9 and calls == [("POST", "/issues"), ("PATCH", "/issues/9")], "the drill opens, then closes"
    os.environ.pop("GITHUB_REPOSITORY")
    if was:
        os.environ["GITHUB_REPOSITORY"] = was
    print("WATCHDOG SELFTEST PASSED: problems found, one issue opened, quiet when unchanged, closed on recovery")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "check":
        found = check_now()
        print(("Problems:\n- " + "\n- ".join(found)) if found else "All clear.")
    elif cmd == "run":
        run()
    elif cmd == "drill":
        print(f"Opened and closed test issue number {drill()}.")
    elif cmd == "selftest":
        selftest()
    else:
        print(__doc__)
