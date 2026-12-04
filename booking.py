"""LINE restaurant booking: persistent SQLite plus live deque, heaps, and hash indexes."""
import heapq
import json
import os
import re
import sqlite3
import threading
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

DB = Path(os.environ.get("BOOKING_DB", Path(__file__).with_name("restaurant.db")))
TZ = ZoneInfo("Asia/Taipei")
TABLES = {**{f"A{i:02}": 2 for i in range(1, 7)}, **{f"B{i:02}": 4 for i in range(1, 7)}}
SLOTS = [f"{m//60:02}:{m%60:02}" for start,end in ((690,780),(1020,1110)) for m in range(start,end+1,30)]
DURATION = 90
lock = threading.RLock()
by_id, by_phone, by_wait = {}, defaultdict(set), {}
queues = defaultdict(deque)
reminders, expiries = [], []

def minutes(s):
    h, m = map(int, s.split(":"))
    return 60*h+m

def clock(m):
    return f"{m//60:02}:{m%60:02}"

def phone_key(s):
    s = re.sub(r"\D", "", s or "")
    return s if len(s) == 10 and s.startswith("09") else None

@contextmanager
def connection():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def now(c=None):
    if c is None:
        with connection() as x:
            return now(x)
    r = c.execute("SELECT value FROM settings WHERE key='time'").fetchone()
    return datetime.fromisoformat(r[0]) if r else datetime.now(TZ)

def today():
    return now().date().isoformat()

def init_db():
    with lock, connection() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS reservations(
          id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,day TEXT,start INTEGER,end INTEGER,
          party INTEGER,tables TEXT,name TEXT,phone TEXT);
          CREATE TABLE IF NOT EXISTS waits(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,
          name TEXT,phone TEXT,day TEXT,start INTEGER,party INTEGER,kind INTEGER,status TEXT);
          CREATE TABLE IF NOT EXISTS holds(id INTEGER PRIMARY KEY AUTOINCREMENT,wait_id INTEGER,
          table_id TEXT,day TEXT,start INTEGER,expires TEXT,status TEXT);
          CREATE TABLE IF NOT EXISTS tasks(reservation_id INTEGER PRIMARY KEY,due TEXT,status TEXT);
          CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id TEXT,message TEXT,kind TEXT,created TEXT,status TEXT);
          CREATE TABLE IF NOT EXISTS sessions(user_id TEXT PRIMARY KEY,step TEXT,data TEXT);
          CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,response TEXT);
          CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);""")
        cols = {r[1] for r in c.execute("PRAGMA table_info(reservations)")}
        for field in ("name", "phone"):
            if field not in cols:
                c.execute(f"ALTER TABLE reservations ADD COLUMN {field} TEXT")
        rebuild(c)

def rebuild(c):
    by_id.clear(); by_phone.clear(); by_wait.clear(); queues.clear()
    reminders.clear(); expiries.clear()
    for x in c.execute("SELECT * FROM reservations"):
        r = dict(x); by_id[r["id"]] = r
        if r["phone"]: by_phone[r["phone"]].add(r["id"])
    for x in c.execute("SELECT * FROM waits WHERE status IN ('waiting','held') ORDER BY id"):
        w = dict(x); by_wait[w["id"]] = w
        if w["status"] == "waiting":
            queues[w["day"],w["start"],w["kind"]].append(w["id"])
    for x in c.execute("SELECT * FROM tasks WHERE status='pending'"):
        heapq.heappush(reminders, (x["due"],x["reservation_id"]))
    for x in c.execute("SELECT * FROM holds WHERE status='active'"):
        heapq.heappush(expiries, (x["expires"],x["id"]))

def notice(c, user, text, kind):
    c.execute("INSERT INTO notifications(user_id,message,kind,created,status) VALUES(?,?,?,?,?)",
              (user,text,kind,now(c).isoformat(),"pending" if user else "dashboard"))

def occupied(c, day, start):
    busy = {t for r in c.execute("SELECT tables FROM reservations WHERE day=? AND start<? AND end>?",
                                 (day,start+90,start)) for t in json.loads(r[0])}
    busy.update(r[0] for r in c.execute(
        "SELECT table_id FROM holds WHERE day=? AND start<? AND start+90>? AND status='active'",
        (day,start+90,start)))
    return busy

def allocate(c, day, start, party):
    kind = 2 if party <= 2 else 4
    busy = occupied(c,day,start)
    return next(([t] for t,cap in TABLES.items() if cap == kind and t not in busy), [])

def valid(c, day, start):
    return (clock(start) in SLOTS and
            datetime.fromisoformat(f"{day}T{clock(start)}").replace(tzinfo=TZ)>now(c))

def book(c,user,name,phone,day,start,party,table=None):
    ts = [table] if table else allocate(c,day,start,party)
    if not ts: return None
    rid = c.execute("INSERT INTO reservations(user_id,day,start,end,party,tables,name,phone) VALUES(?,?,?,?,?,?,?,?)",
                    (user,day,start,start+90,party,json.dumps(ts),name,phone)).lastrowid
    by_id[rid] = dict(c.execute("SELECT * FROM reservations WHERE id=?",(rid,)).fetchone())
    if phone: by_phone[phone].add(rid)
    due = (datetime.fromisoformat(f"{day}T{clock(start)}").replace(tzinfo=TZ)-timedelta(hours=1)).isoformat()
    c.execute("INSERT INTO tasks VALUES(?,?,'pending')",(rid,due))
    heapq.heappush(reminders,(due,rid))
    return rid

def wait(c,user,name,phone,day,start,party):
    kind = 2 if party<=2 else 4
    wid = c.execute("INSERT INTO waits(user_id,name,phone,day,start,party,kind,status) VALUES(?,?,?,?,?,?,?,'waiting')",
                    (user,name,phone,day,start,party,kind)).lastrowid
    by_wait[wid] = dict(c.execute("SELECT * FROM waits WHERE id=?",(wid,)).fetchone())
    q = queues[day,start,kind]; q.append(wid)
    return wid,len(q)

def offer(c,day,start,table):
    candidates=[]
    for (d,s,k),q in queues.items():
        if d==day and k==TABLES[table] and abs(s-start)<90 and table not in occupied(c,d,s):
            while q and (q[0] not in by_wait or by_wait[q[0]]["status"]!="waiting"):
                q.popleft()
            if q: candidates.append(q[0])
    for wid in sorted(candidates):
        w=by_wait[wid]; q=queues[w["day"],w["start"],w["kind"]]
        if table in occupied(c,w["day"],w["start"]): continue
        q.popleft()
        expiry = (now(c)+timedelta(minutes=10)).isoformat()
        hid = c.execute("INSERT INTO holds(wait_id,table_id,day,start,expires,status) VALUES(?,?,?,?,?,'active')",
                        (wid,table,day,w["start"],expiry)).lastrowid
        c.execute("UPDATE waits SET status='held' WHERE id=?",(wid,)); w["status"]="held"
        heapq.heappush(expiries,(expiry,hid))
        notice(c,w["user_id"],f"W{wid:04} 保留 {table} 至 {expiry}；請輸入 確認 W{wid:04} 或 放棄 W{wid:04}","hold")
        return wid
    return None

def release(c,h,reason):
    c.execute("UPDATE holds SET status='released' WHERE id=?",(h["id"],))
    wid = h["wait_id"]; w = by_wait.get(wid)
    if w:
        c.execute("UPDATE waits SET status='expired' WHERE id=?",(wid,)); w["status"]="expired"
        notice(c,w["user_id"],f"W{wid:04} {reason}","hold")
    offer(c,h["day"],h["start"],h["table_id"])

def tick(c=None):
    if c is None:
        with lock, connection() as x: return tick(x)
    t = now(c).isoformat()
    while expiries and expiries[0][0]<=t:
        _,hid=heapq.heappop(expiries)
        h=c.execute("SELECT * FROM holds WHERE id=? AND status='active'",(hid,)).fetchone()
        if h: release(c,h,"保留逾時")
    while reminders and reminders[0][0]<=t:
        _,rid=heapq.heappop(reminders)
        task=c.execute("SELECT * FROM tasks WHERE reservation_id=? AND status='pending'",(rid,)).fetchone()
        if task:
            r=by_id.get(rid)
            if r: notice(c,r["user_id"],f"用餐提醒 R{rid:04} {r['day']} {clock(r['start'])}","reminder")
            c.execute("UPDATE tasks SET status='sent' WHERE reservation_id=?",(rid,))

def set_time(value):
    with lock, connection() as c:
        if value:
            dt=datetime.fromisoformat(value).replace(tzinfo=TZ)
            c.execute("INSERT OR REPLACE INTO settings VALUES('time',?)",(dt.isoformat(),))
        else: c.execute("DELETE FROM settings WHERE key='time'")
        tick(c)
        return now(c)

def cancel_booking(c,rid,user=None):
    r=by_id.get(rid)
    if not r or (user is not None and r["user_id"]!=user): return "查無訂位編號。"
    c.execute("DELETE FROM reservations WHERE id=?",(rid,))
    c.execute("UPDATE tasks SET status='cancelled' WHERE reservation_id=?",(rid,))
    by_id.pop(rid)
    if r["phone"]: by_phone[r["phone"]].discard(rid)
    for table in json.loads(r["tables"]): offer(c,r["day"],r["start"],table)
    return f"已取消訂位 R{rid:04}。"

def cancel_wait(c,wid,user=None):
    w=by_wait.get(wid)
    if not w or (user is not None and w["user_id"]!=user): return "查無候補編號。"
    if w["status"]=="held":
        h=c.execute("SELECT * FROM holds WHERE wait_id=? AND status='active'",(wid,)).fetchone()
        if h: release(c,h,"已放棄保留")
    else:
        q=queues[w["day"],w["start"],w["kind"]]
        try: q.remove(wid)
        except ValueError: pass
        c.execute("UPDATE waits SET status='cancelled' WHERE id=?",(wid,)); w["status"]="cancelled"
    return f"已取消候補 W{wid:04}。"

def confirm_hold(c,wid,user):
    w=by_wait.get(wid)
    if not w or w["user_id"]!=user or w["status"]!="held": return "查無可確認保留。"
    h=c.execute("SELECT * FROM holds WHERE wait_id=? AND status='active'",(wid,)).fetchone()
    if not h or h["expires"]<=now(c).isoformat():
        tick(c); return "候補保留已逾時。"
    c.execute("UPDATE holds SET status='confirmed' WHERE id=?",(h["id"],))
    rid=book(c,user,w["name"],w["phone"],w["day"],w["start"],w["party"],h["table_id"])
    c.execute("UPDATE waits SET status='confirmed' WHERE id=?",(wid,)); w["status"]="confirmed"
    return f"候補確認成功：R{rid:04}。"

def state(c,user,step,data):
    c.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?)",(user,step,json.dumps(data,ensure_ascii=False)))

def finish(c,user,d):
    if not valid(c,d["day"],d["start"]): return "時段已過或不符合營業時間。"
    rid=book(c,user,d["name"],d["phone"],d["day"],d["start"],d["party"])
    if rid:
        state(c,user,"idle",{})
        return f"訂位成功：R{rid:04}｜{d['day']} {clock(d['start'])}｜{d['party']} 人。"
    state(c,user,"full",d)
    return "客滿，輸入「候補」加入候補，或輸入「取消」。"

def request_booking(c,user,d):
    if not valid(c,d["day"],d["start"]): return "不符合營業時間或時段已過。"
    duplicate=[by_id[rid] for rid in by_phone.get(d["phone"],()) if by_id[rid]["day"]==d["day"] and abs(by_id[rid]["start"]-d["start"])<90]
    waiting=[w for w in by_wait.values() if w["phone"]==d["phone"] and w["day"]==d["day"] and abs(w["start"]-d["start"])<90 and w["status"] in ("waiting","held")]
    if duplicate or waiting:
        state(c,user,"duplicate",d)
        detail="、".join(f"R{r['id']:04} {clock(r['start'])} {r['party']} 人" for r in duplicate)
        detail+="、".join(f"W{w['id']:04} 候補" for w in waiting)
        return f"重複訂位／候補：{detail}。輸入「確認」繼續或「取消」。"
    return finish(c,user,d)

def handle(c,user,text):
    tick(c); text=text.strip().replace("：",":")
    if text.startswith("設定時間 ") or text=="恢復真實時間":
        if not os.getenv("ADMIN_LINE_USER_ID") or user!=os.getenv("ADMIN_LINE_USER_ID"): return "只有管理員可設定時間。"
        try:
            if text=="恢復真實時間": c.execute("DELETE FROM settings WHERE key='time'")
            else:
                dt=datetime.fromisoformat(text[5:]).replace(tzinfo=TZ)
                c.execute("INSERT OR REPLACE INTO settings VALUES('time',?)",(dt.isoformat(),))
            tick(c)
            return f"系統時間：{now(c)}"
        except ValueError: return "格式：設定時間 2026-12-24 11:00"
    if text=="使用說明":
        return "訂位 2026-12-24 18:00 2 測試01 0900-000-001\n查詢 R0001／查詢 0900-000-001／查詢 W0001\n取消 R0001／取消 W0001"
    m=re.fullmatch(r"(查詢|取消|確認|放棄)\s*([RW])(\d+)",text)
    if m:
        verb,typ,num=m[1],m[2],int(m[3])
        if typ=="R":
            if verb=="取消": return cancel_booking(c,num,user)
            r=by_id.get(num)
            return f"R{num:04}｜{r['day']} {clock(r['start'])}｜{r['party']} 人" if r and verb=="查詢" else "查無訂位編號。"
        w=by_wait.get(num)
        if verb=="確認": return confirm_hold(c,num,user)
        if verb in ("取消","放棄"): return cancel_wait(c,num,user)
        if not w: return "查無候補編號。"
        q=queues[w["day"],w["start"],w["kind"]]
        rank=list(q).index(num)+1 if num in q else "保留中"
        return f"W{num:04}｜{w['status']}｜順位 {rank}"
    m=re.fullmatch(r"查詢\s*(09[\d\s-]+)",text)
    if m:
        ids=sorted(by_phone.get(phone_key(m[1]),()))
        return "\n".join(f"R{i:04} {by_id[i]['day']} {clock(by_id[i]['start'])}" for i in ids) or "此電話查無訂位。"
    row=c.execute("SELECT * FROM sessions WHERE user_id=?",(user,)).fetchone()
    step,d=(row["step"],json.loads(row["data"])) if row else ("idle",{})
    m=re.fullmatch(r"訂位\s+(\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})\s+(\d+)\s+(\S+)\s+(\S+)",text)
    if m:
        day,slot,party,name,phone=m.groups()
        try: date.fromisoformat(day); start=minutes(slot)
        except ValueError: return "日期或時間格式錯誤。"
        phone=phone_key(phone)
        if not phone or not 1<=int(party)<=4: return "電話或人數格式錯誤（1～4 人）。"
        return request_booking(c,user,dict(day=day,start=start,party=int(party),name=name,phone=phone))
    if text in ("取消","取消操作"):
        state(c,user,"idle",{}); return "已取消本次操作。"
    if step=="duplicate" and text=="確認":
        state(c,user,"idle",{}); return finish(c,user,d)
    if step=="full" and text=="候補":
        wid,rank=wait(c,user,**d); state(c,user,"idle",{})
        return f"候補成功：W{wid:04}，順位 {rank}。"
    if text=="訂位":
        state(c,user,"day",{}); return "請輸入日期 YYYY-MM-DD。"
    if step=="day":
        try: d["day"]=date.fromisoformat(text).isoformat()
        except ValueError: return "日期格式錯誤。"
        state(c,user,"time",d); return "請輸入時間，例如 18:00。"
    if step=="time":
        try: d["start"]=minutes(text)
        except ValueError: return "時間格式錯誤。"
        if not valid(c,d["day"],d["start"]): return "不符合營業時間或時段已過。"
        state(c,user,"party",d); return "請輸入 1～4 位人數。"
    if step=="party":
        if not text.isdigit() or not 1<=int(text)<=4: return "請輸入 1～4 位人數。"
        d["party"]=int(text); state(c,user,"name",d); return "請輸入姓名。"
    if step=="name":
        d["name"]=text; state(c,user,"phone",d); return "請輸入手機號碼。"
    if step=="phone":
        d["phone"]=phone_key(text)
        return request_booking(c,user,d) if d["phone"] else "電話格式錯誤。"
    return "輸入「使用說明」查看指令。"

def process_message(user,text,event_id=None):
    with lock, connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if event_id:
            old=c.execute("SELECT response FROM events WHERE id=?",(event_id,)).fetchone()
            if old: return old[0]
        answer=handle(c,user,text)
        if event_id: c.execute("INSERT INTO events VALUES(?,?)",(event_id,answer))
        return answer

def dashboard_data(day,slot):
    with lock, connection() as c:
        tick(c)
        rows=[dict(r) for r in c.execute("SELECT * FROM reservations WHERE day=? ORDER BY start,id",(day,))]
        waits=[dict(r) for r in c.execute("SELECT * FROM waits WHERE day=? AND status IN ('waiting','held') ORDER BY id",(day,))]
        holds=[dict(r) for r in c.execute("SELECT h.*,w.name FROM holds h JOIN waits w ON h.wait_id=w.id WHERE h.day=? AND h.status='active'",(day,))]
        notices=[dict(r) for r in c.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 100")]
        busy=occupied(c,day,minutes(slot))
        slots=[dict(time=s,a=sum(x.startswith("A") for x in occupied(c,day,minutes(s))),
                    b=sum(x.startswith("B") for x in occupied(c,day,minutes(s)))) for s in SLOTS]
        return rows,waits,holds,notices,busy,slots

def clear_data():
    with lock, connection() as c:
        for table in ("reservations","waits","holds","tasks","notifications","sessions","events"):
            c.execute(f"DELETE FROM {table}")
        rebuild(c)
