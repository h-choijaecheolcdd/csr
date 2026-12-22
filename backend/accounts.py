import csv
import io
import json
import re
import secrets
import zipfile
from xml.etree import ElementTree

from .common import Error, audit, exists, page, require, text
from .store import ROLES, digest, encode, epoch, issue_token, new_id, password_hash, password_matches

HIGH_ROLES = {'ADMIN', 'CTO', 'CEO'}
MASTERS = {'departments', 'organizations', 'services', 'environments'}
COLUMNS = ['employee_no', 'email', 'name', 'department_code', 'roles']


def public_user(row):
    data = dict(row)
    data.pop('password', None)
    data['roles'] = json.loads(data['roles'])
    return data


def rate_limit(ctx, key, limit):
    ctx.db.execute('DELETE FROM attempts WHERE at<?', (epoch()-900,))
    count = ctx.db.execute('SELECT count(*) FROM attempts WHERE key=?', (key,)).fetchone()[0]
    require(count < limit, '잠시 후 다시 시도하세요.', 429)
    ctx.db.execute('INSERT INTO attempts VALUES(?,?)', (key,epoch()))


def auth(ctx, path):
    db, body = ctx.db, ctx.body
    if path == ['me'] and ctx.method == 'GET':
        ctx.require_user()
        return {'user': ctx.user, 'csrf_token': ctx.session['csrf']}
    require(ctx.method == 'POST', '경로를 찾을 수 없습니다.', 404)
    if path == ['login']:
        email = text(body, 'email', 254).lower()
        rate_limit(ctx, 'login:ip:'+ctx.client_ip, 60)
        rate_limit(ctx, 'login:account:'+digest(email), 8)
        user = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if not password_matches(body.get('password'), user['password'] if user and user['status']=='ACTIVE' else None):
            audit(ctx, 'LOGIN_FAILED')
            raise Error(401, '이메일 또는 비밀번호를 확인하세요.', commit=True)
        if not user['password'].startswith('$argon2id$'):
            db.execute('UPDATE users SET password=? WHERE id=?',(password_hash(body['password']),user['id']))
        db.execute('DELETE FROM attempts WHERE key=?', ('login:account:'+digest(email),))
        db.execute('DELETE FROM sessions WHERE expires<=? OR seen<=? OR token=?', (epoch(),epoch()-1800,ctx.cookie_hash))
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)', (digest(token),user['id'],csrf,epoch()+43200,epoch()))
        ctx.set_cookie(token, 43200)
        audit(ctx, 'LOGIN', actor=user['id'])
        return {'user': public_user(user), 'csrf_token': csrf}
    if path == ['logout']:
        ctx.require_user()
        db.execute('DELETE FROM sessions WHERE token=?', (ctx.cookie_hash,))
        ctx.set_cookie('', 0)
        audit(ctx, 'LOGOUT')
        return {}
    if path == ['password', 'forgot']:
        email = text(body, 'email', 254).lower()
        rate_limit(ctx, 'reset:ip:'+ctx.client_ip, 30)
        rate_limit(ctx, 'reset:account:'+digest(email), 4)
        user = db.execute("SELECT id FROM users WHERE email=? AND status='ACTIVE'", (email,)).fetchone()
        if user:
            db.execute('INSERT INTO outbox(id,kind,user_id,next_attempt) VALUES(?,?,?,?)',
                       (new_id(),'reset-password',user['id'],epoch()))
        return {'message':'등록된 계정이면 재설정 안내가 진행됩니다.'}
    if path in (['activate'], ['password','reset']):
        purpose = 'activate' if path == ['activate'] else 'reset-password'
        password = text(body, 'password', 256)
        require(len(password) >= 12, '비밀번호는 12자 이상이어야 합니다.')
        token = db.execute('SELECT t.*,u.status FROM tokens t JOIN users u ON u.id=t.user_id WHERE token=? AND purpose=? AND expires>?',
                           (digest(text(body, 'token', 128)),purpose,epoch())).fetchone()
        require(token and token['status'] == ('INVITED' if purpose=='activate' else 'ACTIVE'), '링크가 유효하지 않습니다.')
        db.execute("UPDATE users SET password=?,status='ACTIVE' WHERE id=?", (password_hash(password),token['user_id']))
        db.execute('DELETE FROM sessions WHERE user_id=?', (token['user_id'],))
        db.execute('DELETE FROM tokens WHERE user_id=?', (token['user_id'],))
        audit(ctx, purpose.upper(), actor=token['user_id'])
        return {}
    raise Error(404, '경로를 찾을 수 없습니다.')


def valid_master(db, kind, identifier):
    return bool(identifier and db.execute('SELECT 1 FROM master WHERE id=? AND kind=? AND active=1', (identifier,kind)).fetchone())


def roles_for(body, bulk=False):
    roles = body.get('roles') or ['REQUESTER']
    require(isinstance(roles,list) and all(isinstance(role,str) and role in ROLES for role in roles), '유효한 역할을 선택하세요.')
    require(not bulk or not HIGH_ROLES.intersection(roles), '고권한 역할은 개별 부여하세요.')
    return sorted(set(roles))


def user_values(db, body, bulk=False):
    email = text(body, 'email', 254).lower()
    require(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email), '이메일 형식을 확인하세요.')
    department = body.get('department_id') or None
    if bulk:
        code = text(body, 'department_code', 80)
        found = db.execute("SELECT id FROM master WHERE kind='departments' AND code=? AND active=1", (code,)).fetchone()
        department = found['id'] if found else None
        require(department, '부서 코드를 확인하세요.')
    if department:
        require(valid_master(db,'departments',department), '부서를 확인하세요.')
    return (email,text(body,'employee_no',80,False) or None,text(body,'name',100),department,encode(roles_for(body,bulk)))


def create_user(ctx, values):
    identifier = new_id()
    ctx.db.execute("INSERT INTO users(id,email,employee_no,name,department_id,roles,status) VALUES(?,?,?,?,?,?,'INVITED')",
                   (identifier,*values))
    audit(ctx,'USER_CREATED',identifier)
    return {'id':identifier,'email':values[0], 'link':issue_token(ctx.db,identifier,'activate')}


def spreadsheet(raw):
    if not raw.startswith(b'PK'):
        return list(csv.reader(io.StringIO(raw.decode('utf-8-sig')), strict=True))
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        names = book.namelist()
        require(len(names) <= 150 and sum(x.file_size for x in book.infolist()) <= 12_000_000, '문서 크기 제한을 초과했습니다.')
        require(not any('vbaproject' in name.lower() or 'externallink' in name.lower() for name in names), '매크로와 외부 링크는 허용되지 않습니다.')
        def xml(name):
            raw_xml = book.read(name)
            require(b'<!DOCTYPE' not in raw_xml.upper() and b'<!ENTITY' not in raw_xml.upper(), '지원하지 않는 XML입니다.')
            return ElementTree.fromstring(raw_xml)
        for name in names:
            if name.endswith('.rels'):
                require(not any(node.get('TargetMode','').lower() == 'external' for node in xml(name)), '외부 링크는 허용되지 않습니다.')
        sheets = [name for name in names if re.fullmatch(r'xl/worksheets/sheet\d+\.xml',name)]
        require(len(sheets)==1, '시트 하나를 포함한 XLSX를 사용하세요.')
        shared = [''.join(n.itertext()) for n in xml('xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in names else []
        sheet = xml(sheets[0])
        require(sheet.find('.//{*}f') is None, '수식은 허용되지 않습니다.')
        rows = []
        for row in sheet.findall('.//{*}row'):
            values = ['']*5
            for cell in row.findall('{*}c'):
                match = re.fullmatch(r'([A-E])\d+',cell.get('r',''))
                require(match, '템플릿의 열 5개를 사용하세요.')
                value = cell.findtext('{*}v', '')
                if cell.get('t') == 's':
                    value = shared[int(value)]
                elif cell.get('t') == 'inlineStr':
                    value = ''.join(node.text or '' for node in cell.findall('.//{*}t'))
                values[ord(match[1])-65] = value
            rows.append(values)
        return rows


def validate_rows(ctx, rows):
    errors, values = {}, []
    emails, numbers = set(), set()
    for index, cells in enumerate(rows, 2):
        try:
            require(len(cells)==5 and all(not value.lstrip().startswith(('=','+','@')) for value in cells),
                    '템플릿의 열 5개를 사용하고 수식을 제거하세요.')
            body = dict(zip(COLUMNS,cells,strict=True))
            body['roles'] = [role.strip() for role in body['roles'].split(';') if role.strip()]
            row = user_values(ctx.db,body,bulk=True)
            email, number = row[:2]
            require(email not in emails and (not number or number not in numbers), '파일에 중복 이메일 또는 사번이 있습니다.')
            emails.add(email)
            numbers.add(number)
            require(not ctx.db.execute('SELECT 1 FROM users WHERE email=? OR employee_no=?',(email,number)).fetchone(), '이미 등록된 이메일 또는 사번입니다.')
            values.append(row)
        except Error as exc:
            errors[str(index)] = str(exc)
    return errors, values


def import_users(ctx, path):
    db = ctx.db
    if path == ['preview'] and ctx.method == 'POST':
        raw = ctx.upload(2_000_000)[1]
        try:
            rows = spreadsheet(raw)
        except (ValueError, KeyError, IndexError, csv.Error, zipfile.BadZipFile, ElementTree.ParseError):
            raise Error(422,'CSV 또는 XLSX 형식을 확인하세요.') from None
        require(2 <= len(rows) <= 1001 and rows[0]==COLUMNS,'템플릿 헤더와 최대 1,000행 제한을 확인하세요.')
        rows = rows[1:]
        errors, _ = validate_rows(ctx,rows)
        identifier = None
        checksum = digest(encode(rows))
        if not errors:
            identifier = new_id()
            db.execute('DELETE FROM imports WHERE created<?',(epoch()-86400,))
            db.execute('INSERT INTO imports VALUES(?,?,?,?,0,?)',(identifier,ctx.user['id'],checksum,encode(rows),epoch()))
        return {'id':identifier,'file_hash':checksum,'total_count':len(rows),'field_errors':errors}
    require(path, '경로를 찾을 수 없습니다.',404)
    job = exists(db.execute('SELECT * FROM imports WHERE id=? AND owner=? AND created>=?', (path[0],ctx.user['id'],epoch()-86400)).fetchone())
    rows = json.loads(job['rows'])
    if len(path)==1 and ctx.method=='GET':
        return {'id':job['id'],'completed':bool(job['completed']),'total_count':len(rows)}
    if path[1:]==['commit'] and ctx.method=='POST':
        require(not job['completed'], '이미 확정된 등록입니다.',409)
        require(ctx.body.get('file_hash') == job['digest'] == digest(encode(rows)), '미리보기 파일이 일치하지 않습니다.',409)
        errors, values = validate_rows(ctx,rows)
        if errors:
            raise Error(422,'등록 데이터를 수정하세요.',errors)
        users = [create_user(ctx,value) for value in values]
        db.execute("UPDATE imports SET completed=1 WHERE id=?",(job['id'],))
        return {'users':users}
    raise Error(404,'경로를 찾을 수 없습니다.')


def admin(ctx, path):
    db, body, method = ctx.db, ctx.body, ctx.method
    ctx.require_role('ADMIN')
    if path[0] == 'user-imports':
        return import_users(ctx,path[1:])
    if path == ['audit-logs'] and method=='GET':
        if ctx.query.get('scope')=='csr':
            # Older drafts have both CREATED and SUBMITTED audit records.
            records = db.execute("""
                SELECT a.*,u.name AS actor_name,r.request_no
                FROM audit a JOIN requests r ON r.id=a.resource_id
                LEFT JOIN users u ON u.id=a.actor_id
                WHERE a.action IN ('REQUEST_SUBMITTED','REQUEST_FINAL_CONFIRMED')
                   OR (a.action='REQUEST_CREATED' AND r.lifecycle!='DRAFT'
                       AND r.id NOT IN (SELECT request_id FROM legacy_records)
                       AND r.id NOT IN (SELECT resource_id FROM audit
                                        WHERE action='REQUEST_SUBMITTED' AND resource_id IS NOT NULL))
                ORDER BY a.occurred_at DESC,a.rowid DESC""")
            return page(ctx,[dict(row) for row in records])
        return page(ctx,[dict(row) for row in db.execute('SELECT * FROM audit ORDER BY occurred_at DESC,rowid DESC')])
    if path == ['services','bulk-delete'] and method=='POST':
        ids = body.get('ids')
        require(isinstance(ids,list) and 1 <= len(ids) <= 100 and
                all(isinstance(item,str) for item in ids) and len(set(ids))==len(ids),
                '삭제할 서비스를 선택하세요.')
        for identifier in ids:
            changed = db.execute("UPDATE master SET active=0,deleted=1 WHERE kind='services' AND id=? AND deleted=0",
                                 (identifier,))
            require(changed.rowcount==1,'서비스 목록이 변경되었습니다. 새로고침 후 다시 선택하세요.',409)
            audit(ctx,'SERVICE_DELETED',identifier)
        return {'deleted':len(ids)}
    if path[0] in MASTERS:
        kind = path[0]
        if len(path)==1 and method=='GET':
            return page(ctx,[dict(row) for row in db.execute('SELECT * FROM master WHERE kind=? AND deleted=0 ORDER BY code',(kind,))])
        if len(path)==1 and method=='POST':
            identifier = new_id()
            active = body.get('active',True)
            require(type(active) is bool, '활성 상태를 확인하세요.')
            db.execute('INSERT INTO master(id,kind,code,name,active) VALUES(?,?,?,?,?)',
                       (identifier,kind,text(body,'code',80).upper(),text(body,'name',100),active))
        elif len(path)==2 and method=='PATCH':
            identifier = path[1]
            row = exists(db.execute('SELECT * FROM master WHERE id=? AND kind=? AND deleted=0',(identifier,kind)).fetchone())
            active = body.get('active',bool(row['active']))
            require(type(active) is bool, '활성 상태를 확인하세요.')
            db.execute('UPDATE master SET name=?,active=? WHERE id=?',(text({'name':body.get('name',row['name'])},'name',100),active,identifier))
        else:
            raise Error(404,'경로를 찾을 수 없습니다.')
        audit(ctx,'MASTER_CHANGED',identifier)
        return {'id':identifier}
    if path == ['account-delivery'] and method=='GET':
        return page(ctx,[dict(row) for row in db.execute('SELECT o.*,u.email FROM outbox o JOIN users u ON u.id=o.user_id ORDER BY o.next_attempt DESC')])
    if len(path)==3 and path[0]=='account-delivery' and method=='POST':
        job = exists(db.execute('SELECT * FROM outbox WHERE id=?',(path[1],)).fetchone())
        if path[2]=='retry':
            require(job['status']=='FAILED','실패한 발송만 재시도할 수 있습니다.',409)
            db.execute("UPDATE outbox SET status='PENDING',attempts=0,next_attempt=? WHERE id=?",(epoch(),job['id']))
            return {}
        if path[2]=='manual':
            require(job['status'] in ('FAILED','PENDING'),'이미 통보된 요청입니다.',409)
            expected = 'INVITED' if job['kind']=='activate' else 'ACTIVE'
            require(db.execute('SELECT 1 FROM users WHERE id=? AND status=?',(job['user_id'],expected)).fetchone(),
                    '계정 상태를 확인하세요.',409)
            link = issue_token(db,job['user_id'],job['kind'])
            db.execute("UPDATE outbox SET status='MANUAL' WHERE id=?",(job['id'],))
            audit(ctx,'ACCOUNT_LINK_ISSUED',job['user_id'])
            return {'link':link}
    require(path[0]=='users','경로를 찾을 수 없습니다.',404)
    if path==['users'] and method=='GET':
        return page(ctx,[public_user(row)|{'department_access':[item[0] for item in db.execute(
            'SELECT department_id FROM department_access WHERE user_id=?',(row['id'],))]}
            for row in db.execute('SELECT * FROM users ORDER BY email')])
    if path==['users'] and method=='POST':
        roles_for(body,bulk=True)
        return create_user(ctx,user_values(db,body))
    require(len(path)>=2,'경로를 찾을 수 없습니다.',404)
    user = exists(db.execute('SELECT * FROM users WHERE id=?',(path[1],)).fetchone())
    uid = user['id']
    action = path[2:] 
    if not action and method=='PATCH':
        department = body.get('department_id',user['department_id']) or None
        require(not department or valid_master(db,'departments',department),'부서를 확인하세요.')
        db.execute('UPDATE users SET name=?,department_id=? WHERE id=?',
                   (text({'name':body.get('name',user['name'])},'name',100),department,uid))
    elif action==['roles'] and method=='PUT':
        roles = roles_for(body)
        require(uid!=ctx.user['id'] or 'ADMIN' in roles,'현재 관리자 역할은 제거할 수 없습니다.',409)
        db.execute('UPDATE users SET roles=? WHERE id=?',(encode(roles),uid))
        from .requests import sync_user_approval_tasks
        sync_user_approval_tasks(db,uid)
    elif action==['departments'] and method=='PUT':
        departments = body.get('department_ids')
        require(isinstance(departments,list) and all(isinstance(x,str) and valid_master(db,'departments',x) for x in departments),'부서 권한을 확인하세요.')
        db.execute('DELETE FROM department_access WHERE user_id=?',(uid,))
        db.executemany('INSERT INTO department_access VALUES(?,?)',[(uid,x) for x in set(departments)])
        from .requests import sync_user_approval_tasks
        sync_user_approval_tasks(db,uid)
    elif action==['disable'] and method=='POST':
        require(uid!=ctx.user['id'],'현재 계정은 비활성화할 수 없습니다.',409)
        affected = list(db.execute("""SELECT r.* FROM requests r WHERE r.status!='CLOSED' AND r.processing_completed_at IS NULL
            AND r.lifecycle IN ('ACTIVE','HOLD','DRAFT') AND (r.assignee_id=:uid OR r.verifier_id=:uid OR r.approver_id=:uid
            OR (r.status!='DEPLOYED' AND EXISTS(SELECT 1 FROM approvals a WHERE a.request_id=r.id AND a.approver_id=:uid
                      AND a.decision='APPROVE' AND a.invalidated_at IS NULL)))""",{'uid':uid}))
        replacement = body.get('replacement_id')
        from .requests import change, invalidate, event
        db.execute("UPDATE users SET status='DISABLED' WHERE id=?",(uid,))
        for request in affected:
            keys = ('assignee_id','verifier_id','approver_id')
            replacing = uid in (request[key] for key in keys)
            roles = set()
            if replacing:
                target = db.execute("SELECT roles FROM users WHERE id=? AND status='ACTIVE'",(replacement,)).fetchone() if replacement else None
                require(target and replacement!=ctx.user['id'],'미완료 업무의 별도 대체 담당자를 선택하세요.',409)
                roles = set(json.loads(target['roles']))
            if request['assignee_id']==uid:
                eligible = 'CS_AGENT' if request['type']=='CS' else 'DEVELOPER'
                require(eligible in roles,'대체 담당자의 처리 역할을 확인하세요.',409)
            if request['approver_id']==uid:
                require('CTO' in roles,'대체 승인자의 CTO 역할을 확인하세요.',409)
            if request['type']=='DEV' and request['verifier_id']==uid:
                require('BO' in roles,'대체 현업 검수자의 BO 역할을 확인하세요.',409)
            parties = {key: replacement if request[key]==uid else request[key] for key in keys}
            if (request['type']=='DATA' or request['risk'] in ('HIGH','CRITICAL')) and parties['assignee_id']:
                require(parties['assignee_id'] not in (parties['verifier_id'],parties['approver_id']),
                        '대체 처리자와 승인·검증자를 분리하세요.',409)
            if request['status']=='DEPLOYED':
                change(ctx,request,**parties)
                event(ctx,request,'REASSIGNED',reason='계정 비활성화로 재배정')
                continue
            invalidate(ctx,request['id'])
            review = {'CS':'RECEIVED','DEV':'TECH_REVIEW','DATA':'ACCESS_REVIEW'}[request['type']]
            if request['status'] not in ('RECEIVED','DEPLOYED','DATA_PROCESSING'):
                parties['status'] = review
            if request['status']=='DATA_PROCESSING':
                parties.update(status='ACCESS_REVIEW',lifecycle='HOLD')
            change(ctx,request,scope_version=request['scope_version']+1,**parties)
            event(ctx,request,'REASSIGNED',parties.get('status'),'계정 비활성화로 재배정')
        for table in ('sessions','tokens'):
            db.execute(f'DELETE FROM {table} WHERE user_id=?',(uid,))
        db.execute("UPDATE outbox SET status='CANCELLED' WHERE user_id=? AND status='PENDING'",(uid,))
    elif action==['reinvite'] and method=='POST':
        require(user['status']=='INVITED','초대 상태의 계정만 재통보할 수 있습니다.',409)
        audit(ctx,'REINVITE',uid)
        return {'link':issue_token(db,uid,'activate')}
    elif action==['email-invite'] and method=='POST':
        require(user['status']=='INVITED','초대 상태를 확인하세요.',409)
        db.execute('INSERT INTO outbox(id,kind,user_id,next_attempt) VALUES(?,?,?,?)',(new_id(),'activate',uid,epoch()))
    else:
        raise Error(404,'경로를 찾을 수 없습니다.')
    audit(ctx,'USER_'+('_'.join(action).upper() or 'PROFILE'),uid)
    return {'id':uid}
