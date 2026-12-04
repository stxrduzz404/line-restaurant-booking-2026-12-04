import os
from datetime import date
from flask import Flask, render_template, request, redirect, url_for, abort
from dotenv import load_dotenv
import booking

load_dotenv()
app=Flask(__name__)
booking.init_db()

def admin():
    token=os.getenv("DASHBOARD_ADMIN_TOKEN","")
    if not token or request.form.get("admin_token")!=token:
        abort(403)

@app.get("/")
def index():
    day=request.args.get("date",booking.today())
    slot=request.args.get("slot","18:00")
    try: day=date.fromisoformat(day).isoformat()
    except ValueError: day=booking.today()
    if slot not in booking.SLOTS: slot="18:00"
    rows,waits,holds,notices,busy,slots=booking.dashboard_data(day,slot)
    with booking.connection() as c:
        simulated=c.execute("SELECT 1 FROM settings WHERE key='time'").fetchone() is not None
    return render_template("dashboard.html",day=day,slot=slot,rows=rows,waits=waits,
        holds=holds,notices=notices,busy=busy,slots=slots,choices=booking.SLOTS,
        tables=booking.TABLES,current=booking.now(),simulated=simulated)

@app.post("/admin")
def action():
    admin()
    op=request.form.get("op")
    if op=="time":
        booking.set_time(request.form["value"])
    elif op=="real":
        booking.set_time(None)
    elif op=="book":
        d=dict(day=request.form["day"],start=booking.minutes(request.form["time"]),
               party=int(request.form["party"]),name=request.form["name"],
               phone=booking.phone_key(request.form["phone"]))
        if not d["phone"]: abort(400)
        with booking.lock, booking.connection() as c:
            booking.request_booking(c,"",d)
    elif op=="cancel_booking":
        with booking.lock, booking.connection() as c:
            booking.cancel_booking(c,int(request.form["id"]))
    elif op=="cancel_wait":
        with booking.lock, booking.connection() as c:
            booking.cancel_wait(c,int(request.form["id"]))
    elif op=="clear" and request.form.get("confirm")=="清空測試資料":
        booking.clear_data()
    return redirect(url_for("index",date=request.form.get("day",booking.today())))

if __name__=="__main__":
    app.run(host="127.0.0.1",port=5001,debug=False)
