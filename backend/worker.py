import logging
import os
import sqlite3
import smtplib
import ssl
import time
from email.message import EmailMessage

from .requests import sync_approval_tasks
from .slack import process_slack
from .store import connect, epoch, issue_token, new_id, utc


def send(address, link, purpose):
    message = EmailMessage()
    message['From'] = os.environ['SMTP_FROM']
    message['To'] = address
    message['Subject'] = 'HUSTATION CSR 계정 안내'
    action = '계정 활성화' if purpose=='activate' else '비밀번호 재설정'
    message.set_content(f'{action} 링크입니다.\n\n{link}\n')
    host = os.environ['SMTP_HOST']
    port = int(os.getenv('SMTP_PORT','587'))
    context = ssl.create_default_context()
    if port==465:
        client = smtplib.SMTP_SSL(host,port,timeout=10,context=context)
    else:
        client = smtplib.SMTP(host,port,timeout=10)
    with client:
        if port!=465:
            client.starttls(context=context)
        if os.getenv('SMTP_USER'):
            client.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD'])
        client.send_message(message)


def process_mail(db):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE outbox SET status='PENDING' WHERE status='SENDING' AND next_attempt<=?",(epoch(),))
        job = db.execute("""SELECT o.*,u.email,u.status account_status FROM outbox o JOIN users u ON u.id=o.user_id
            WHERE o.status='PENDING' AND next_attempt<=? ORDER BY next_attempt LIMIT 1""",(epoch(),)).fetchone()
        if not job:
            return
        if job['account_status']!=('INVITED' if job['kind']=='activate' else 'ACTIVE'):
            db.execute("UPDATE outbox SET status='CANCELLED' WHERE id=?",(job['id'],))
            return
        if not os.getenv('SMTP_HOST'):
            db.execute("UPDATE outbox SET status='FAILED' WHERE id=?",(job['id'],))
            return
        lease = epoch()+300
        db.execute("UPDATE outbox SET status='SENDING',next_attempt=? WHERE id=?",(lease,job['id']))
        link = issue_token(db,job['user_id'],job['kind'])

    attempts = job['attempts']+1
    try:
        send(job['email'],link,job['kind'])
        status, next_attempt = 'SENT',epoch()
    except (OSError,ValueError,KeyError,smtplib.SMTPException):
        delay = [60,300,1800,1800,1800][min(attempts-1,4)]
        status, next_attempt = ('FAILED' if attempts>=5 else 'PENDING'),epoch()+delay
    db.execute("UPDATE outbox SET status=?,attempts=?,next_attempt=? WHERE id=? AND status='SENDING' AND next_attempt=?",
               (status,attempts,next_attempt,job['id'],lease))


def deadlines(db):
    for row in db.execute("""SELECT r.id,r.assignee_id,r.committed_due_at,
        CASE WHEN r.committed_due_at<? THEN '확정 기한을 초과했습니다.' ELSE '확정 기한이 임박했습니다.' END message
        FROM requests r JOIN users u ON u.id=r.assignee_id
        WHERE r.status!='CLOSED' AND r.lifecycle IN ('ACTIVE','HOLD') AND u.status='ACTIVE'
        AND r.processing_completed_at IS NULL
        AND julianday(r.committed_due_at)<=julianday('now','+1 day')""",(utc(),)):
        if not db.execute('SELECT 1 FROM notifications WHERE request_id=? AND user_id=? AND safe_message=?',
                          (row['id'],row['assignee_id'],row['message'])).fetchone():
            db.execute('INSERT INTO notifications VALUES(?,?,?,?,NULL,?)',(new_id(),row['assignee_id'],row['id'],row['message'],utc()))


def run():
    reconciled = False
    while True:
        db = connect()
        try:
            if not reconciled:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    for row in db.execute("""SELECT * FROM requests WHERE lifecycle='ACTIVE' AND (
                                            status IN ('TECH_REVIEW','ACCESS_REVIEW','UAT') OR
                                            (type='CS' AND status='RECEIVED' AND assignee_id IS NOT NULL))"""):
                        sync_approval_tasks(db,row)
                reconciled = True
            process_mail(db)
            process_slack(db)
            with db:
                db.execute('BEGIN IMMEDIATE')
                deadlines(db)
        except sqlite3.OperationalError:
            logging.error('Outbox database operation failed')
        finally:
            db.close()
        time.sleep(5)
