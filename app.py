import os, hmac, hashlib, base64, json, threading, time
from flask import Flask, request, abort
from dotenv import load_dotenv
import requests
import booking
from booking import init_db, process_message

load_dotenv()
app=Flask(__name__)
app.config['MAX_CONTENT_LENGTH']=1024*1024
SECRET=os.getenv('LINE_CHANNEL_SECRET','').strip()
TOKEN=os.getenv('LINE_CHANNEL_ACCESS_TOKEN','').strip()
init_db()

def flush_notifications():
    """Push only asynchronous notices; reply messages stay on Reply API."""
    with booking.lock, booking.connection() as c:
        booking.tick(c)
        rows=c.execute("SELECT * FROM notifications WHERE status='pending' ORDER BY id LIMIT 30").fetchall()
        for n in rows:
            if os.getenv("TEST_NOTIFICATIONS")=="1":
                status="test"
            elif not TOKEN:
                continue
            else:
                try:
                    r=requests.post("https://api.line.me/v2/bot/message/push",
                        headers={"Authorization":"Bearer "+TOKEN},
                        json={"to":n["user_id"],"messages":[{"type":"text","text":n["message"]}]},timeout=10)
                    if not r.ok: continue
                    status="sent"
                except requests.RequestException:
                    continue
            c.execute("UPDATE notifications SET status=? WHERE id=?",(status,n["id"]))

def notification_worker():
    while True:
        try: flush_notifications()
        except Exception: app.logger.exception("notification worker failed")
        time.sleep(10)

@app.get('/')
def health(): return 'LINE restaurant webhook is running.'

@app.post('/callback')
def callback():
    if not SECRET or not TOKEN: return 'LINE credentials missing',503
    raw=request.get_data()
    expected=base64.b64encode(hmac.new(SECRET.encode(),raw,hashlib.sha256).digest()).decode()
    if not hmac.compare_digest(expected,request.headers.get('X-Line-Signature','')): abort(400)
    try: payload=json.loads(raw)
    except ValueError: abort(400)
    for event in payload.get('events',[]):
        source=event.get('source',{}); user=source.get('userId')
        if not user or source.get('type')!='user' or not event.get('replyToken'): continue
        if event.get('type')=='follow': response='歡迎光臨！輸入「訂位」即可開始。'
        elif event.get('type')=='message' and event.get('message',{}).get('type')=='text':
            response=process_message(user,event['message']['text'],event.get('webhookEventId') or event['message'].get('id'))
        else: continue
        try:
            r=requests.post('https://api.line.me/v2/bot/message/reply',headers={'Authorization':'Bearer '+TOKEN},json={'replyToken':event['replyToken'],'messages':[{'type':'text','text':response}]},timeout=10)
            if not r.ok:
                app.logger.warning('LINE reply failed: HTTP %s %s',r.status_code,r.text[:300])
        except requests.RequestException:
            app.logger.exception('LINE reply connection failed')
    return 'OK'

if __name__=='__main__':
    if not SECRET or not TOKEN: raise SystemExit('請先複製 .env.example 為 .env，並填入 LINE 憑證。')
    threading.Thread(target=notification_worker,daemon=True).start()
    app.run(host='127.0.0.1',port=5000,debug=False)
