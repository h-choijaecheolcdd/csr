import csv
import io
import json
import logging
import os
import secrets
import sqlite3
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote
from wsgiref.simple_server import WSGIRequestHandler, make_server

from . import accounts, requests
from .common import Error, audit, page, require
from .request_types import catalog, public_type
from .slack import admin_delivery
from .store import BASE_URL, connect, digest, encode, epoch, new_id, utc

MAX_BODY = 21*1024*1024
COOKIE = 'csr_session'


class Response:
    def __init__(self, content, mime, headers=()):
        self.content, self.mime, self.headers = content, mime, list(headers)


class Context:
    def __init__(self, env):
        self.env = env
        self.method = env['REQUEST_METHOD']
        self.query = {key: values[-1] for key,values in parse_qs(env.get('QUERY_STRING',''),max_num_fields=40).items()}
        self.correlation = new_id()
        self.client_ip = env.get('REMOTE_ADDR','unknown')
        if os.getenv('TRUST_PROXY')=='1' and env.get('HTTP_X_REAL_IP'):
            self.client_ip = env['HTTP_X_REAL_IP']
        self.headers = []
        self.user = None
        self.session = None
        self.body = {}
        self.raw = b''
        cookie = SimpleCookie(env.get('HTTP_COOKIE','')).get(COOKIE)
        self.cookie_hash = digest(cookie.value) if cookie else ''

    def read(self):
        try:
            size = int(self.env.get('CONTENT_LENGTH') or 0)
        except ValueError:
            raise Error(422,'요청 크기를 확인하세요.') from None
        require(0<=size<=MAX_BODY,'파일 크기 제한을 초과했습니다.',413)
        media = self.env.get('CONTENT_TYPE','')
        if not media.startswith('multipart/form-data'):
            require(size<=1024*1024,'요청 크기 제한을 초과했습니다.',413)
        self.raw = self.env['wsgi.input'].read(size)
        if self.raw and not media.startswith('multipart/form-data'):
            require(media.split(';')[0]=='application/json','JSON 요청이 필요합니다.',415)
            try:
                self.body = json.loads(self.raw)
            except (ValueError,RecursionError):
                raise Error(422,'JSON 형식을 확인하세요.') from None
            require(isinstance(self.body,dict),'JSON 객체를 입력하세요.')

    def identify(self):
        if not self.cookie_hash:
            return
        row = self.db.execute('SELECT * FROM sessions WHERE token=? AND expires>? AND seen>?',
                              (self.cookie_hash,epoch(),epoch()-1800)).fetchone()
        if row:
            user = self.db.execute("SELECT * FROM users WHERE id=? AND status='ACTIVE'",(row['user_id'],)).fetchone()
            if user:
                self.session = row
                self.user = accounts.public_user(user)
                if epoch()-row['seen']>=30:
                    self.db.execute('UPDATE sessions SET seen=? WHERE token=?',(epoch(),self.cookie_hash))

    def require_user(self):
        require(self.user,'로그인이 필요합니다.',401)

    def require_role(self, role):
        self.require_user()
        require(role in self.user['roles'],'권한이 없습니다.',403)

    def set_cookie(self, value, age):
        secure = '; Secure' if BASE_URL.startswith('https://') else ''
        self.headers.append(('Set-Cookie',f'{COOKIE}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}'))

    def upload(self, limit):
        media = self.env.get('CONTENT_TYPE','')
        require(media.startswith('multipart/form-data') and '\r' not in media and '\n' not in media,'파일을 첨부하세요.')
        message = BytesParser(policy=policy.default).parsebytes(('Content-Type: '+media+'\r\n\r\n').encode()+self.raw)
        require(message.is_multipart() and not message.defects,'멀티파트 파일을 확인하세요.')
        parts = list(message.iter_parts())
        require(len(parts)==1 and parts[0].get_param('name',header='content-disposition')=='file','파일 하나를 첨부하세요.')
        part = parts[0]
        data = part.get_payload(decode=True)
        require(data and len(data)<=limit and part.get_filename(),'파일 크기 또는 이름을 확인하세요.')
        return part.get_filename(),data

    def download(self, name, mime, content):
        return Response(content,mime,[('Content-Disposition',"attachment; filename*=UTF-8''"+quote(name,safe=''))])


def route(ctx,path):
    db, method = ctx.db,ctx.method
    if path==['health','ready'] and method=='GET':
        required = max(int(file.stem) for file in Path(__file__).with_name('migrations').glob('*.sql'))
        require(db.execute('PRAGMA user_version').fetchone()[0]>=required,'데이터베이스 준비 중입니다.',503)
        return {'status':'ok'}
    if path and path[0]=='auth':
        return accounts.auth(ctx,path[1:])
    ctx.require_user()
    if path[:2]==['admin','slack-delivery']:
        return admin_delivery(ctx,path[2:])
    if path and path[0]=='admin' and len(path)>1:
        return accounts.admin(ctx,path[1:])
    if path==['requests','export'] and method=='GET':
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(['request_no','type','status','title','created_at',
                         'organization_id','organization_code','organization_name','lifecycle','closed_at'])
        scope = ctx.query.get('scope')
        require(scope in (None,'mine','work'),'목록 범위를 확인하세요.')
        organizations = {row['id']:row for row in db.execute("SELECT id,code,name FROM master WHERE kind='organizations'")}
        for row in requests.list_visible(ctx,scope):
            organization = organizations.get(row['organization_id'])
            values = [row['request_no'],public_type(row),row['status'],row['title'],row['created_at'],
                      row['organization_id'],organization['code'] if organization else None,
                      organization['name'] if organization else None,row['lifecycle'],row['closed_at']]
            writer.writerow(["'"+value if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@'))
                             else value for value in values])
            audit(ctx,'REQUEST_EXPORTED',row['id'])
        return ctx.download('requests.csv','text/csv; charset=utf-8',stream.getvalue().encode('utf-8-sig'))
    if path and path[0]=='requests':
        return requests.requests(ctx,path[1:])
    if path==['dashboard','summary'] and method=='GET':
        return requests.summary(ctx)
    if path==['approvals','pending'] and method=='GET':
        return requests.pending(ctx)
    if path==['approvals','decided'] and method=='GET':
        return requests.decided(ctx)
    if path==['request-types'] and method=='GET':
        return {'items':catalog()}
    if path==['master-data'] and method=='GET':
        return {kind:[dict(row) for row in db.execute('SELECT id,name,code FROM master WHERE kind=? AND active=1 ORDER BY name',(kind,))] for kind in accounts.MASTERS}
    if path==['directory'] and method=='GET':
        require(requests.has(ctx,'ADMIN PM TECH_LEAD CS_AGENT'),'권한이 없습니다.',403)
        return page(ctx,[dict(row) | {'roles':json.loads(row['roles'])}
                         for row in db.execute("SELECT id,name,department_id,roles FROM users WHERE status='ACTIVE' ORDER BY name")])
    if path==['notifications'] and method=='GET':
        valid = []
        for row in db.execute('SELECT * FROM notifications WHERE user_id=? ORDER BY rowid DESC',(ctx.user['id'],)):
            request = db.execute('SELECT * FROM requests WHERE id=?',(row['request_id'],)).fetchone()
            if request and requests.visible(ctx,request):
                valid.append(dict(row))
        return page(ctx,valid)
    if len(path)==3 and path[0]=='notifications' and path[2]=='read' and method=='POST':
        result = db.execute('UPDATE notifications SET read_at=? WHERE id=? AND user_id=?',(utc(),path[1],ctx.user['id']))
        require(result.rowcount==1,'알림을 찾을 수 없습니다.',404)
        return {}
    raise Error(404,'경로를 찾을 수 없습니다.')


def dispatch(ctx,path):
    writes = ctx.method not in ('GET','HEAD')
    if writes:
        require(ctx.env.get('HTTP_ORIGIN')==BASE_URL,'요청 출처를 확인하세요.',403)
        ctx.read()
    db = connect()
    ctx.db = db
    try:
        db.execute('BEGIN IMMEDIATE')
        ctx.identify()
        public = path in (['auth','login'],['auth','activate'],['auth','password','forgot'],['auth','password','reset'])
        if writes and not public:
            ctx.require_user()
            require(secrets.compare_digest(ctx.session['csrf'],ctx.env.get('HTTP_X_CSRF_TOKEN','')),'보안 토큰을 확인하세요.',403)
        key = ctx.env.get('HTTP_IDEMPOTENCY_KEY')
        if ctx.method=='POST' and path[:1]==['requests'] and not public:
            require(key and 1<=len(key)<=128,'Idempotency-Key를 입력하세요.')
            require(ctx.user,'로그인이 필요합니다.',401)
            db.execute('DELETE FROM idempotency WHERE expires<=?',(epoch(),))
            checksum = digest(('/'.join(path)+'\n').encode()+ctx.raw)
            prior = db.execute('SELECT * FROM idempotency WHERE actor_id=? AND key=?',(ctx.user['id'],key)).fetchone()
            if prior:
                require(prior['digest']==checksum,'동일 키의 요청 내용이 변경되었습니다.',409)
                if len(path)>1:
                    requests.get_request(ctx,path[1])
                response = json.loads(prior['response'])
                if 'id' in response and len(path)==1:
                    requests.get_request(ctx,response['id'])
                db.commit()
                return response
        else:
            key = None
        response = route(ctx,path)
        if key:
            # Store only the response reference and version to avoid copying request content.
            safe = {k:response[k] for k in ('id','version','status','lifecycle','request_no') if k in response}
            db.execute('INSERT INTO idempotency VALUES(?,?,?,?,?)',(ctx.user['id'],key,checksum,encode(safe),epoch()+86400))
            response = safe
        db.commit()
        return response
    except Error as exc:
        if exc.commit:
            db.commit()
        else:
            db.rollback()
        raise
    finally:
        db.close()


def application(env,start_response):
    headers = [('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer'),('X-Frame-Options','DENY'),
               ('Content-Security-Policy',"default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
               ('Cache-Control','no-store')]
    status = 200
    ctx = None
    try:
        ctx = Context(env)
        path = env.get('PATH_INFO','/')
        if path=='/api/v1/health/live' and ctx.method=='GET':
            result = {'status':'ok'}
        elif path.startswith('/api/v1/'):
            result = dispatch(ctx,path[len('/api/v1/'):].strip('/').split('/'))
        else:
            raise Error(404,'경로를 찾을 수 없습니다.')
    except Error as exc:
        status = exc.status
        result = {'message':str(exc),'field_errors':exc.fields}
    except sqlite3.IntegrityError:
        status = 409
        result = {'message':'이미 존재하는 정보이거나 참조 관계가 변경되었습니다.'}
    except (TypeError,ValueError,sqlite3.ProgrammingError):
        status = 422
        result = {'message':'요청 형식을 확인하세요.'}
    except sqlite3.OperationalError:
        status = 503
        result = {'message':'데이터베이스를 사용할 수 없습니다.'}
    except Exception as exc:
        logging.error('Unhandled %s correlation=%s',type(exc).__name__,ctx.correlation if ctx else 'unknown')
        status = 500
        result = {'message':'시스템 오류가 발생했습니다.'}
    if status>=400:
        result |= {'code':HTTPStatus(status).name,'correlation_id':ctx.correlation if ctx else new_id()}
        result.setdefault('field_errors',{})
    if not isinstance(result,Response):
        result = Response(encode(result).encode(),'application/json; charset=utf-8')
    headers += result.headers + (ctx.headers if ctx else [])
    headers += [('Content-Type',result.mime),('Content-Length',str(len(result.content)))]
    start_response(f'{status} {HTTPStatus(status).phrase}',headers)
    return [b'' if env['REQUEST_METHOD']=='HEAD' else result.content]


class QuietHandler(WSGIRequestHandler):
    def log_request(self, code='-', size='-'):
        pass


def serve(port=8000):
    with make_server('0.0.0.0',port,application,handler_class=QuietHandler) as server:
        print(f'HUSTATION CSR API 서버가 포트 {server.server_port}에서 실행 중입니다. 프런트엔드 주소: {BASE_URL}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
