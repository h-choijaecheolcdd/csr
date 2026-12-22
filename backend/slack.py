import http.client
import json
import os
import re
from urllib.parse import urlsplit

from .common import audit, exists, page, require
from .store import BASE_URL, epoch


GATE_LABELS = {
    'CS_APPROVAL':'문의 처리 승인',
    'DEV_APPROVAL':'개발 승인',
    'DATA_APPROVAL':'데이터 처리 승인',
    'UAT':'현업 검수 승인',
    'DEPLOYMENT':'배포 승인',
}
ACTIONS = {'REQUESTED':'결재 요청', 'APPROVE':'승인 완료', 'REJECT':'반려'}
RETRY_DELAYS = (60,300,1800,1800,1800)


def webhook_target():
    value = os.getenv('SLACK_WEBHOOK_URL','').strip()
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (url.scheme=='https' and url.netloc in ('hooks.slack.com','hooks.slack-gov.com') and
            not url.query and not url.fragment and
            re.fullmatch(r'/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+',url.path)):
        return url.netloc,url.path
    return None


def payload(job):
    action = ACTIONS[job['kind']]
    private = job['private'] or job['classification']!='INTERNAL' or job['risk'] in ('HIGH','CRITICAL')
    if private:
        title = f'HUSTATION CSR · {action}'
        link = f'{BASE_URL}/approvals' if job['kind']=='REQUESTED' else f'{BASE_URL}/notifications'
    else:
        title = f'HUSTATION CSR · {action} · {GATE_LABELS[job["gate"]]} · {job["request_no"]}'
        link = f'{BASE_URL}/requests/{job["request_id"]}'
    parts = [{'type':'section','text':{'type':'plain_text','text':title}},
             {'type':'actions','elements':[{'type':'button','text':{'type':'plain_text','text':'CSR에서 확인'},'url':link}]}]
    return {'text':title,'blocks':parts,'unfurl_links':False,'unfurl_media':False}


def post_message(target, message):
    host, path = target
    client = http.client.HTTPSConnection(host,timeout=10)
    try:
        client.request('POST',path,body=json.dumps(message,ensure_ascii=False).encode('utf-8'),
                       headers={'Content-Type':'application/json; charset=utf-8'})
        response = client.getresponse()
        retry = response.getheader('Retry-After','')
        delay = min(int(retry),86400) if re.fullmatch(r'[0-9]{1,10}',retry) else 0
        if response.status==200 and response.read(16).strip()==b'ok':
            return None,False,0
        return f'HTTP_{response.status}',response.status==429 or 500<=response.status<600,delay
    except (OSError,http.client.HTTPException):
        return 'NETWORK_ERROR',True,0
    finally:
        client.close()


def process_slack(db):
    if not os.getenv('SLACK_WEBHOOK_URL','').strip():
        return
    target = webhook_target()
    now = epoch()
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""UPDATE slack_outbox SET status='PENDING' WHERE status='SENDING' AND next_attempt<=?""",(now,))
        job = db.execute("""SELECT o.*,r.request_no,r.classification,r.risk,t.closed_at FROM slack_outbox o
            JOIN requests r ON r.id=o.request_id LEFT JOIN approval_tasks t ON t.id=o.task_id
            WHERE o.status='PENDING' AND o.next_attempt<=?
            ORDER BY o.next_attempt,o.rowid LIMIT 1""",(now,)).fetchone()
        if not job:
            return
        if job['kind']=='REQUESTED' and job['closed_at']:
            db.execute("UPDATE slack_outbox SET status='CANCELLED' WHERE id=?",(job['id'],))
            return
        lease = now+300
        db.execute("UPDATE slack_outbox SET status='SENDING',next_attempt=? WHERE id=?",(lease,job['id']))

    attempts = job['attempts']+1
    error,retry,delay = post_message(target,payload(job)) if target else ('INVALID_WEBHOOK',False,0)
    status = 'SENT' if not error else 'PENDING' if retry and attempts<len(RETRY_DELAYS) else 'FAILED'
    next_attempt = epoch()+max(RETRY_DELAYS[min(attempts-1,len(RETRY_DELAYS)-1)],delay) if status=='PENDING' else epoch()
    db.execute("""UPDATE slack_outbox SET status=?,attempts=?,next_attempt=?,last_error=?
               WHERE id=? AND status='SENDING' AND next_attempt=?""",(status,attempts,next_attempt,error,job['id'],lease))


def admin_delivery(ctx,path):
    ctx.require_role('ADMIN')
    db = ctx.db
    if not path and ctx.method=='GET':
        rows = db.execute('SELECT id,kind,status,attempts,created_at,last_error FROM slack_outbox ORDER BY rowid DESC')
        return page(ctx,[dict(row) for row in rows]) | {'configured':bool(webhook_target())}
    if len(path)==2 and path[1]=='retry' and ctx.method=='POST':
        job = exists(db.execute('SELECT status FROM slack_outbox WHERE id=?',(path[0],)).fetchone())
        require(job['status']=='FAILED','실패한 발송만 재시도할 수 있습니다.',409)
        require(webhook_target(),'Slack 웹훅 설정을 확인하세요.',409)
        db.execute("UPDATE slack_outbox SET status='PENDING',attempts=0,next_attempt=?,last_error=NULL WHERE id=?",(epoch(),path[0]))
        audit(ctx,'SLACK_RETRY',path[0])
        return {}
    require(False,'경로를 찾을 수 없습니다.',404)
