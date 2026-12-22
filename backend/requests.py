import json
import os
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .accounts import valid_master
from .common import Error, audit, exists, page, require, text
from .request_types import TYPES, public_type, validate_values
from .store import digest, encode, epoch, new_id, utc
from .workflow import COMPLETION, DETAILS, GATES, INITIAL_GATES, RULES

PARTIES = ('requester_id','assignee_id','verifier_id','approver_id')
LIMITED = {'RESTRICTED','SECRET'}
COMMITTED = {'DEPLOYED','DATA_PROCESSING','CLOSED'}
DATA_RESULT = {'processed_count','actual_scope'}
DATA_VERIFICATION = {'verification_result','delivery_reference','disposal_reference'}
EVIDENCE = {
    'CS': set('answer delivery_method delivery_confirmed result_summary'.split()),
    'DEV': set('test_result deployment_result technical_verification stability_check result_summary'.split()),
    'DATA': set('processing_plan processed_count actual_scope verification_result delivery_reference disposal_reference'.split()),
}


def intake_details(kind,supplied):
    details = details_for(kind,supplied)
    require(not (details.keys()-TYPES[kind][2].keys()),'처리 증빙은 요청 등록 후 기록하세요.')
    return details


def has(ctx, roles):
    return bool(set(roles.split()).intersection(ctx.user['roles']))


def get_request(ctx, identifier):
    row = ctx.db.execute('SELECT * FROM requests WHERE id=?',(identifier,)).fetchone()
    require(row and visible(ctx,row),'요청을 찾을 수 없습니다.',404)
    return row


def visible(ctx, row):
    uid = ctx.user['id']
    if row['lifecycle']=='DRAFT':
        return uid==row['requester_id']
    if uid in (row[key] for key in PARTIES):
        return True
    if ctx.db.execute('SELECT 1 FROM acl WHERE request_id=? AND user_id=?',(row['id'],uid)).fetchone():
        return True
    return row['classification'] not in LIMITED and bool(ctx.db.execute(
        'SELECT 1 FROM department_access WHERE user_id=? AND department_id=?',(uid,row['department_id'])).fetchone())


def details_for(kind, supplied):
    _, family, fields, _ = TYPES[kind]
    workflow_fields = set(DETAILS[family].split()) - TYPES[family][2].keys()
    require(isinstance(supplied,dict) and not (supplied.keys()-(workflow_fields | fields.keys())), '요청 유형의 세부 항목을 확인하세요.')
    for key, value in supplied.items():
        if key=='requested_fields':
            require(isinstance(value,list) and len(value)<=200 and all(isinstance(x,str) and x.strip() and len(x)<=200 for x in value),'요청 필드를 확인하세요.')
        elif key in ('estimate_md','processed_count'):
            require(type(value) in (int,float) and 0<=value<=1_000_000 and (key!='processed_count' or type(value) is int),f'{key} 값을 확인하세요.')
        else:
            require(isinstance(value,str) and len(value)<=20000,f'{key} 값을 확인하세요.')
    validate_values(kind,supplied)
    return supplied


def missing_fields(details, fields):
    return [key for key in fields.split() if key not in details or details[key] is None or
               (isinstance(details[key],str) and not details[key].strip()) or details[key]==[]]


def present(details, fields, labels=None):
    missing = missing_fields(details,fields)
    if labels:
        missing = [labels[key] for key in missing]
    require(not missing,'필수 업무 정보를 입력하세요. '+', '.join(missing))


def validate_intake(ctx,row):
    require(row['title'].strip() and row['description'].strip() and row['contact_channel'].strip(),
            '제목, 요청 내용, 연락 창구를 입력하세요.')
    require(valid_master(ctx.db,'services',row['service_id']),'활성 서비스를 선택하세요.')
    require(not row['organization_id'] or valid_master(ctx.db,'organizations',row['organization_id']),'기관을 확인하세요.')
    kind = public_type(row)
    details = json.loads(row['details'])
    _, family, fields, mandatory = TYPES[kind]
    validate_values(kind,details)
    present(details,mandatory,fields)
    if family=='DATA':
        require(details['operation_kind'] in ('EXTRACT','UPDATE'),'추출 또는 변경 구분을 확인하세요.')
    if kind=='DAT' and details['operation_kind']=='UPDATE':
        present(details,'rollback_plan',fields)


def metadata(body):
    values = {}
    if 'channel_ref' in body:
        values['channel_ref'] = text(body,'channel_ref',200,False)
    for key in ('urgent','contains_personal_data'):
        if key in body:
            require(type(body[key]) is bool,f'{key} 여부를 확인하세요.')
            values[key] = int(body[key])
    if 'desired_due_at' in body:
        values['desired_due_at'] = date_value(body,'desired_due_at')
    return values


def classification(body, fallback='INTERNAL', kind=None):
    personal = body.get('contains_personal_data',False)
    require(type(personal) is bool,'개인정보 포함 여부를 확인하세요.')
    value = body.get('classification',fallback)
    require(value in ('INTERNAL','RESTRICTED','SECRET'),'보안 분류를 확인하세요.')
    return 'RESTRICTED' if (personal or kind=='SEC') and value=='INTERNAL' else value


def risk_for(body, details, level, fallback='LOW'):
    risk = body.get('risk',fallback)
    require(risk in ('LOW','MEDIUM','HIGH','CRITICAL'),'위험도를 확인하세요.')
    if (level in LIMITED or details.get('operation_kind')=='UPDATE') and risk in ('LOW','MEDIUM'):
        return 'HIGH'
    return risk


def serializer(row):
    data = dict(row)
    data['workflow_type'] = row['type']
    data['type'] = public_type(row)
    del data['work_type']
    data['details'] = json.loads(data['details'])
    return data


def list_visible(ctx, scope=None):
    uid = ctx.user['id']
    rows = list(ctx.db.execute("""SELECT r.*, assignee.name AS assignee_name FROM requests r
        LEFT JOIN users assignee ON assignee.id=r.assignee_id
        WHERE (lifecycle='DRAFT' AND requester_id=:uid)
           OR (lifecycle!='DRAFT' AND (
             :uid IN (requester_id,assignee_id,verifier_id,approver_id)
             OR EXISTS(SELECT 1 FROM acl WHERE request_id=r.id AND user_id=:uid)
             OR (classification='INTERNAL' AND EXISTS(
                SELECT 1 FROM department_access WHERE department_id=r.department_id AND user_id=:uid))))
        ORDER BY created_at DESC,request_no DESC""",{'uid':uid}))
    query = ctx.query
    if query.get('type'):
        rows = [row for row in rows if public_type(row)==query['type']]
    for key in ('status','lifecycle','organization_id','assignee_id','priority'):
        if query.get(key):
            column = 'lifecycle' if key=='status' and query[key]=='REJECTED' else key
            rows = [row for row in rows if row[column]==query[key]]
    assignee_name = query.get('assignee_name','').strip().casefold()
    if assignee_name:
        rows = [row for row in rows if assignee_name in (row['assignee_name'] or '').casefold()]
    for key, operator in (('from',lambda a,b:a>=b),('to',lambda a,b:a<=b)):
        if query.get(key):
            rows = [row for row in rows if operator(row['created_at'][:10],query[key])]
    if scope=='mine':
        rows = [row for row in rows if row['requester_id']==ctx.user['id']]
    if scope=='work':
        rows = [row for row in rows if row['assignee_id']==ctx.user['id'] and row['status']!='CLOSED'
                and not row['processing_completed_at'] and row['lifecycle'] in ('ACTIVE','HOLD')]
    search = query.get('q','').casefold()
    if search:
        rows = [row for row in rows if any(search in row[key].casefold() for key in ('title','request_no'))]
    sort = query.get('sort','newest')
    require(sort in ('newest','oldest','due'),'정렬 옵션을 확인하세요.')
    if sort=='oldest':
        rows.reverse()
    if sort=='due':
        rows.sort(key=lambda row: row['committed_due_at'] or '9999')
    return rows


def summary(ctx):
    now = datetime.now(ZoneInfo('Asia/Seoul'))
    month_start = now.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    next_month = (month_start+timedelta(days=32)).replace(day=1)
    start,end = (date.astimezone(timezone.utc).isoformat(timespec='seconds') for date in (month_start,next_month))
    rows = [row for row in list_visible(ctx) if start<=row['created_at']<end
            and row['lifecycle'] not in ('DRAFT','REJECTED','CANCELLED')]
    closed = [row for row in rows if row['status']=='CLOSED']
    delayed = [row for row in rows if row['status']!='CLOSED' and not row['processing_completed_at']
               and row['committed_due_at'] and row['committed_due_at']<utc()]
    averages = [(datetime.fromisoformat(row['closed_at'])-datetime.fromisoformat(row['created_at'])).total_seconds()/86400 for row in closed]
    workloads = {}
    for row in rows:
        if row['assignee_id'] and row['status']!='CLOSED' and not row['processing_completed_at']:
            uid = row['assignee_id']
            workloads[uid] = workloads.get(uid,0)+1
    assignees = [{'name':ctx.db.execute('SELECT name FROM users WHERE id=?',(uid,)).fetchone()[0],'count':count}
                 for uid,count in sorted(workloads.items(),key=lambda item:(-item[1],item[0]))]
    result = {'month':month_start.strftime('%Y-%m'),
            'received':sum(row['status']=='RECEIVED' for row in rows),
            'in_progress':sum(row['status'] not in ('RECEIVED','CLOSED') for row in rows),
            'closed':len(closed),'overdue':len(delayed),
            'lead_time_days':round(sum(averages)/len(averages),2) if averages else None,
            'pending_approvals':sum(1 for _ in pending_items(ctx,rows)),
            'workloads':assignees,
            'types':{kind:sum(public_type(row)==kind for row in rows) for kind in TYPES},
            'recent':[card(row) for row in rows[:8]],'delayed':[card(row) for row in delayed[:20]]}
    if has(ctx,'CEO'):
        rows = ctx.db.execute("""SELECT COALESCE(work_type,type) kind,COUNT(*) total,
            SUM(status='CLOSED') closed FROM requests
            WHERE lifecycle IN ('ACTIVE','HOLD') AND classification='INTERNAL' AND risk IN ('LOW','MEDIUM')
              AND contains_personal_data=0 AND created_at>=? AND created_at<?
            GROUP BY kind ORDER BY kind""",(start,end))
        result['executive'] = [dict(row) for row in rows]
    return result


def card(row):
    return {key:row[key] for key in ('id','request_no','status','lifecycle','title','priority','risk','version','assignee_id','assignee_name','committed_due_at','created_at','processing_completed_at')} | {
        'type':public_type(row),'workflow_type':row['type']}


def event(ctx,row,name,target=None,reason=None,notify=True):
    db = ctx.db
    db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?)',
               (new_id(),row['id'],ctx.user['id'],name,row['status'],target,reason,utc()))
    # Intermediate steps already have immutable entries in events.
    if name in ('SUBMITTED','FINAL_CONFIRMED','ACL_UPDATED','LEGACY_IMPORTED') or (
            name=='CREATED' and row['lifecycle']!='DRAFT'):
        audit(ctx,'REQUEST_'+name,row['id'])
    if notify:
        current = exists(db.execute('SELECT * FROM requests WHERE id=?',(row['id'],)).fetchone())
        recipients = set(current[key] for key in PARTIES)
        recipients.update(item[0] for item in db.execute('SELECT user_id FROM acl WHERE request_id=?',(row['id'],)))
        recipients -= {None,ctx.user['id']}
        messages = {'APPROVAL_APPROVE':'결재가 승인되었습니다.', 'APPROVAL_REJECT':'결재가 반려되었습니다.',
                    'PROCESSING_COMPLETED':'처리가 완료되었습니다. 요청자의 최종 확인을 기다립니다.',
                    'FINAL_CONFIRMED':'요청자가 처리 결과를 최종 확인했습니다.'}
        db.executemany('INSERT INTO notifications VALUES(?,?,?,?,NULL,?)',
                       [(new_id(),uid,row['id'],messages.get(name,'업무 요청이 업데이트되었습니다.'),utc()) for uid in recipients])
        sync_approval_tasks(db,current)


def change(ctx,row,**fields):
    result = ctx.db.execute('UPDATE requests SET '+','.join(f'{key}=?' for key in fields)+',version=version+1 WHERE id=? AND version=?',
                            (*fields.values(),row['id'],row['version']))
    require(result.rowcount==1,'다른 사용자가 요청을 수정했습니다.',409)


def invalidate(ctx,identifier,gates=None):
    sql = 'UPDATE approvals SET invalidated_at=? WHERE request_id=? AND invalidated_at IS NULL'
    args = [utc(),identifier]
    if gates:
        sql += ' AND gate IN ('+','.join('?' for _ in gates)+')'
        args.extend(gates)
    ctx.db.execute(sql,args)


def grant_intake(ctx,row):
    if row['classification'] not in LIMITED:
        return
    user_id = os.getenv('CSR_INTAKE_USER_ID')
    user = ctx.db.execute("SELECT roles FROM users WHERE id=? AND status='ACTIVE'",(user_id,)).fetchone()
    if user and {'PM','TECH_LEAD'}.intersection(json.loads(user['roles'])) and user_id!=row['requester_id']:
        ctx.db.execute('INSERT OR IGNORE INTO acl VALUES(?,?)',(row['id'],user_id))


def create(ctx, *, owner=None, notify=True):
    body = ctx.body
    owner = owner or ctx.user
    kind = body.get('type')
    require(isinstance(kind,str) and kind in TYPES,'요청 유형을 선택하세요.')
    draft = body.get('draft',False)
    require(type(draft) is bool,'임시저장 여부를 확인하세요.')
    if body.get('parent_id'):
        get_request(ctx,body['parent_id'])
    references = body.get('reference_ids',[])
    require(isinstance(references,list) and all(isinstance(item,str) and item for item in references),
            '참고 CSR을 확인하세요.')
    reference_ids = list(dict.fromkeys(references))
    for reference_id in reference_ids:
        get_request(ctx,reference_id)
    detail = intake_details(kind,body.get('details',{}))
    level = classification(body,kind=kind)
    family = TYPES[kind][1]
    year = datetime.now(ZoneInfo('Asia/Seoul')).year
    number = ctx.db.execute('INSERT INTO counters VALUES(?,1) ON CONFLICT(year) DO UPDATE SET number=number+1 RETURNING number',(year,)).fetchone()[0]
    identifier = new_id()
    data = dict(id=identifier,request_no=f'CSR-{year}-{number:05}',type=family,work_type=kind if kind!=family else None,status='RECEIVED',
                lifecycle='DRAFT' if draft else 'ACTIVE',requester_id=owner['id'],department_id=owner['department_id'],
                parent_id=body.get('parent_id'),classification=level,risk=risk_for(body,detail,level),
                title=text(body,'title',200,not draft),description=text(body,'description',20000,not draft),
                organization_id=body.get('organization_id') or None,service_id=body.get('service_id') or None,
                contact_channel=text(body,'contact_channel',200,not draft),priority='P3',details=encode(detail),created_at=utc(),**metadata(body))
    if not draft:
        validate_intake(ctx,data)
    ctx.db.execute('INSERT INTO requests('+','.join(data)+') VALUES('+','.join('?' for _ in data)+')',list(data.values()))
    ctx.db.executemany('INSERT INTO request_references(request_id,reference_id) VALUES(?,?)',
                       [(identifier,reference_id) for reference_id in reference_ids if reference_id!=data['parent_id']])
    row = ctx.db.execute('SELECT * FROM requests WHERE id=?',(identifier,)).fetchone()
    if not draft:
        grant_intake(ctx,row)
    event(ctx,row,'CREATED',row['status'],notify=notify)
    return serializer(row)


def approval_eligible(row,gate,user,roles):
    _,_,role,_ = GATES[gate]
    if gate=='DATA_APPROVAL':
        eligible = role in roles or user==row['approver_id']
    else:
        designated = row['verifier_id'] if gate=='UAT' else row['approver_id']
        eligible = role in roles and (not designated or user==designated)
    separated = row['type']=='DATA' or row['risk'] in ('HIGH','CRITICAL')
    return eligible and not (separated and user==row['assignee_id'])


def approval(ctx,row,gate):
    if not isinstance(gate,str) or gate not in GATES or row['lifecycle']!='ACTIVE':
        return False
    kind,status,_,_ = GATES[gate]
    return row['type']==kind and row['status']==status and approval_eligible(row,gate,ctx.user['id'],ctx.user['roles'])


def approved(db,row,gates):
    if not gates:
        return True
    records = {item['gate']:item for item in db.execute(
        "SELECT a.gate,a.approver_id FROM approvals a JOIN users u ON u.id=a.approver_id WHERE a.request_id=? AND a.scope_version=? AND a.invalidated_at IS NULL AND a.decision='APPROVE' AND u.status='ACTIVE'",
        (row['id'],row['scope_version']))}
    separated = row['type']=='DATA' or row['risk'] in ('HIGH','CRITICAL')
    return all(gate in records and (not separated or records[gate]['approver_id']!=row['assignee_id']) for gate in gates.split())


def ready_gates(db,row):
    if row['lifecycle']!='ACTIVE' or not row['assignee_id']:
        return []
    group = {gate:required for gate,(kind,status,_,required) in GATES.items()
             if row['type']==kind and row['status']==status}
    if not group:
        return []
    decided = {item[0] for item in db.execute('SELECT gate FROM approvals WHERE request_id=? AND invalidated_at IS NULL',(row['id'],))}
    details = json.loads(row['details'])
    return [gate for gate,required in group.items() if gate not in decided and not missing_fields(details,required)
            and (gate!='DEPLOYMENT' or approved(db,row,'UAT'))]


def queue_slack(db,row,gate,kind,task_id=None):
    private = row['classification'] in LIMITED or row['risk'] in ('HIGH','CRITICAL')
    db.execute('INSERT INTO slack_outbox(id,request_id,gate,kind,task_id,private,next_attempt,created_at) VALUES(?,?,?,?,?,?,?,?)',
               (new_id(),row['id'],gate,kind,task_id,int(private),epoch(),utc()))


def sync_approval_tasks(db,row):
    tasks = {item['gate']:item for item in db.execute(
        'SELECT * FROM approval_tasks WHERE request_id=? AND closed_at IS NULL',(row['id'],))}
    ready = ready_gates(db,row)
    for gate,task in tasks.copy().items():
        if gate not in ready or task['scope_version']!=row['scope_version']:
            db.execute('UPDATE approval_tasks SET closed_at=? WHERE id=?',(utc(),task['id']))
            del tasks[gate]
    if not ready:
        return
    candidates = list(db.execute("""SELECT u.id,u.roles FROM users u WHERE u.status='ACTIVE' AND
        (u.id IN (?,?,?,?) OR EXISTS(SELECT 1 FROM acl WHERE request_id=? AND user_id=u.id)
         OR (?='INTERNAL' AND EXISTS(SELECT 1 FROM department_access WHERE department_id=? AND user_id=u.id)))""",
        (*(row[key] for key in PARTIES),row['id'],row['classification'],row['department_id'])))
    for gate in ready:
        if gate in tasks:
            identifier = tasks[gate]['id']
        else:
            identifier = new_id()
            db.execute('INSERT INTO approval_tasks VALUES(?,?,?,?,?,NULL)',(identifier,row['id'],gate,row['scope_version'],utc()))
            queue_slack(db,row,gate,'REQUESTED',identifier)
        for candidate in candidates:
            uid = candidate['id']
            if approval_eligible(row,gate,uid,json.loads(candidate['roles'])) and db.execute(
                    'INSERT OR IGNORE INTO approval_task_recipients VALUES(?,?)',(identifier,uid)).rowcount:
                db.execute('INSERT INTO notifications VALUES(?,?,?,?,NULL,?)',
                           (new_id(),uid,row['id'],'검토할 결재가 도착했습니다.',utc()))


def sync_user_approval_tasks(db,uid):
    rows = db.execute("""SELECT r.* FROM requests r WHERE EXISTS(
        SELECT 1 FROM approval_tasks WHERE request_id=r.id AND closed_at IS NULL)
        AND (:uid IN (requester_id,assignee_id,verifier_id,approver_id)
             OR EXISTS(SELECT 1 FROM acl WHERE request_id=r.id AND user_id=:uid)
             OR (classification='INTERNAL' AND EXISTS(
                SELECT 1 FROM department_access WHERE department_id=r.department_id AND user_id=:uid)))""",{'uid':uid})
    for row in rows:
        sync_approval_tasks(db,row)


def transition_allowed(ctx,row,target):
    rule = RULES[row['type']].get((row['status'],target))
    if not rule or row['lifecycle']!='ACTIVE' or row['processing_completed_at']:
        return False
    roles,_,gates = rule
    uid = ctx.user['id']
    if row['type']=='DATA' and target=='APPROVED':
        return approval_eligible(row,'DATA_APPROVAL',uid,ctx.user['roles']) and approved(ctx.db,row,gates)
    if row['type']=='DEV' and target=='APPROVED':
        return approval_eligible(row,'DEV_APPROVAL',uid,ctx.user['roles']) and approved(ctx.db,row,gates)
    if not has(ctx,roles):
        return False
    if target in {'ANSWERED','DEV_DONE','DATA_PROCESSING'} and uid!=row['assignee_id']:
        return False
    if target=='DEVELOPING' and row['status']=='UAT':
        return has(ctx,'TECH_LEAD') or (has(ctx,'BO') and row['verifier_id'] in (None,uid))
    if target in {'DEVELOPING','DEPLOYED'} and uid!=row['assignee_id'] and not has(ctx,'TECH_LEAD'):
        return False
    return approved(ctx.db,row,gates)


def transition(ctx,row):
    target = text(ctx.body,'target_status',40)
    rule = RULES[row['type']].get((row['status'],target))
    require(rule,'허용되지 않는 상태 전이입니다.',409)
    require(transition_allowed(ctx,row,target),'전이 권한 또는 유효한 승인을 확인하세요.',403)
    reason = text(ctx.body,'reason',2000)
    details = json.loads(row['details'])
    present(details,rule[1])
    if target in {'CHECKING','TECH_REVIEW','ACCESS_REVIEW','DEV_WAITING'}:
        require(row['assignee_id'],'담당자를 지정하세요.')
    if target=='DEV_WAITING':
        require(row['committed_due_at'],'확정 기한을 지정하세요.')
    if target=='DATA_PROCESSING':
        require(row['verifier_id'] and row['verifier_id']!=row['assignee_id'],'별도 검증자를 지정하세요.')
        if details.get('operation_kind')=='UPDATE':
            present(details,'rollback_plan')
        for key in DATA_RESULT | DATA_VERIFICATION:
            details.pop(key,None)
    updates = {'status':target}
    if target=='DATA_PROCESSING':
        updates['details'] = encode(details)
    if target in ('CHECKING','DEVELOPING','DATA_PROCESSING') and not row['started_at']:
        updates['started_at'] = utc()
    if row['status']=='UAT' and target=='DEVELOPING':
        invalidate(ctx,row['id'],('UAT','DEPLOYMENT'))
        for key in ('test_result','technical_verification','deployment_result','result_summary'):
            details.pop(key,None)
        updates['details'] = encode(details)
    if row['status']=='DATA_PROCESSING' and target=='ACCESS_REVIEW':
        invalidate(ctx,row['id'])
        updates['scope_version'] = row['scope_version']+1
    change(ctx,row,**updates)
    event(ctx,row,'TRANSITION',target,reason)


def approve(ctx,row):
    body = ctx.body
    gate, decision = body.get('gate'),body.get('decision')
    advance = body.get('advance',False)
    require(type(advance) is bool,'승인 후 상태 변경 값을 확인하세요.')
    require(body.get('scope_version')==row['scope_version'],'승인 범위가 변경되었습니다.',409)
    require(approval(ctx,row,gate),'해당 승인 권한이 없습니다.',403)
    require(decision in ('APPROVE','REJECT'),'승인 결정을 선택하세요.')
    reason = text(body,'reason',2000)
    if gate=='DEPLOYMENT':
        require(approved(ctx.db,row,'UAT'),'현업 검수 승인이 필요합니다.',409)
    if decision=='APPROVE':
        present(json.loads(row['details']),GATES[gate][3])
    require(gate in ready_gates(ctx.db,row),'결재 요청이 아직 준비되지 않았거나 이미 처리되었습니다.',409)
    task = ctx.db.execute('SELECT id FROM approval_tasks WHERE request_id=? AND gate=? AND closed_at IS NULL',(row['id'],gate)).fetchone()
    ctx.db.execute('INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,NULL)',
                   (new_id(),row['id'],gate,row['scope_version'],ctx.user['id'],decision,reason,utc()))
    target = None
    if decision=='APPROVE':
        target = 'APPROVED' if advance and gate in ('DEV_APPROVAL','DATA_APPROVAL') else None
        change(ctx,row,status=target or row['status'])
    else:
        target = 'REJECTED'
        change(ctx,row,lifecycle=target,closed_at=utc())
    queue_slack(ctx.db,row,gate,decision,task['id'] if task else None)
    event(ctx,row,'APPROVAL_'+decision,target=target,reason=reason)


def date_value(body,key):
    value = body.get(key)
    if value in (None,''):
        return None
    try:
        value = datetime.fromisoformat(value)
        require(value.tzinfo,'시간대가 포함된 일시를 입력하세요.')
        return value.astimezone(timezone.utc).isoformat(timespec='seconds')
    except (TypeError,ValueError):
        raise Error(422,'일시 형식을 확인하세요.') from None


def assignment(ctx,row):
    manager = has(ctx,'PM TECH_LEAD') or (row['type']=='CS' and has(ctx,'CS_AGENT'))
    priority_only = has(ctx,'CTO') and ctx.body.keys()<={'expected_version','priority'}
    require(manager or priority_only,'담당자 배정 또는 우선순위 변경 권한이 없습니다.',403)
    require(row['lifecycle'] in ('ACTIVE','HOLD') and row['status'] not in COMMITTED
            and not row['processing_completed_at'],'현재 배정할 수 없습니다.',409)
    updates = {}
    for key in ('assignee_id','verifier_id','approver_id'):
        if key=='verifier_id' and row['type']=='CS':
            continue
        if key not in ctx.body:
            continue
        value = ctx.body[key] or None
        member = ctx.db.execute("SELECT roles FROM users WHERE id=? AND status='ACTIVE'",(value,)).fetchone() if value else None
        require(not value or member,'활성 사용자를 지정하세요.')
        if value and key=='assignee_id':
            eligible = {'CS':'CS_AGENT','DEV':'DEVELOPER','DATA':'DEVELOPER'}[row['type']]
            require(eligible in json.loads(member['roles']),'해당 유형의 처리 역할을 가진 담당자를 지정하세요.')
        if value and row['type'] in ('CS','DEV') and key in ('verifier_id','approver_id'):
            role = 'BO' if key=='verifier_id' else 'CTO'
            require(role in json.loads(member['roles']),'승인 단계에 해당하는 역할을 가진 사용자를 지정하세요.')
        updates[key] = value
    if row['type']=='DATA' or row['risk'] in ('HIGH','CRITICAL'):
        worker = updates.get('assignee_id',row['assignee_id'])
        others = [updates.get(key,row[key]) for key in ('verifier_id','approver_id')]
        require(not worker or worker not in others,'처리자와 승인·검증자를 분리하세요.')
    if 'committed_due_at' in ctx.body:
        updates['committed_due_at'] = date_value(ctx.body,'committed_due_at')
    if 'priority' in ctx.body:
        require(has(ctx,'CTO PM TECH_LEAD'),'우선순위 변경 권한이 없습니다.',403)
        priority = ctx.body['priority']
        require(priority in ('P0','P1','P2','P3','P4'),'우선순위를 확인하세요.')
        updates['priority'] = priority
    if any(key in updates and updates[key]!=row[key] for key in ('assignee_id','approver_id','verifier_id')):
        if row['status'] not in ('RECEIVED','CHECKING','ANSWERED','TECH_REVIEW','ACCESS_REVIEW'):
            require(row['type']!='CS','현재 상태에서는 담당자를 바꿀 수 없습니다.',409)
            updates['status'] = 'TECH_REVIEW' if row['type']=='DEV' else 'ACCESS_REVIEW'
        if row['type']!='CS' or row['status']=='RECEIVED':
            invalidate(ctx,row['id'])
            updates['scope_version'] = row['scope_version']+1
    require(updates,'변경할 배정 정보를 입력하세요.')
    change(ctx,row,**updates)
    event(ctx,row,'ASSIGNED',target=updates.get('status'))


def can_edit_description(ctx,row):
    return (ctx.user['id']==row['requester_id'] and row['lifecycle'] in ('ACTIVE','HOLD')
            and row['status'] in ('RECEIVED','TECH_REVIEW','ACCESS_REVIEW')
            and not ctx.db.execute('SELECT 1 FROM approvals WHERE request_id=? AND gate=? LIMIT 1',
                                   (row['id'],INITIAL_GATES[row['type']])).fetchone())


def edit(ctx,row):
    owner = ctx.user['id']==row['requester_id']
    worker = ctx.user['id']==row['assignee_id'] or has(ctx,'PM TECH_LEAD') or (row['type']=='CS' and has(ctx,'CS_AGENT'))
    verifier = row['type']=='DATA' and ctx.user['id']==row['verifier_id']
    require((owner or worker or verifier) and row['lifecycle'] in ('ACTIVE','HOLD','DRAFT'),'수정 권한을 확인하세요.',403)
    require(row['status']!='CLOSED' and not row['processing_completed_at'],'처리가 완료된 업무는 수정할 수 없습니다.',409)
    allowed = {'title','description','contact_channel','organization_id','service_id','details','classification','contains_personal_data','risk','expected_version',
               'channel_ref','desired_due_at','urgent'}
    require(not (ctx.body.keys()-allowed),'보호된 필드는 수정할 수 없습니다.')
    if row['lifecycle']!='DRAFT':
        permitted = {'description','details','expected_version'}
        if has(ctx,'PM TECH_LEAD'):
            permitted.update(('classification','contains_personal_data','risk'))
        require(ctx.body.keys()<=permitted,'제출된 요청의 수정 권한을 확인하세요.',403)
        if 'description' in ctx.body:
            require(owner,'요청자만 요청 내용을 수정할 수 있습니다.',403)
            require(ctx.body.keys()<={'description','expected_version'},'요청 내용은 별도로 수정하세요.',403)
            require(can_edit_description(ctx,row),'결재 결정 후에는 요청 내용을 수정할 수 없습니다.',409)
    fields = metadata(ctx.body)
    scope_fields = {'title','description','organization_id','service_id','classification','contains_personal_data','risk','channel_ref'}
    require(owner or worker or set(ctx.body) <= {'details','expected_version'},'수정 권한을 확인하세요.',403)
    scope_change = bool(ctx.body.keys() & scope_fields)
    if scope_change:
        require(row['status']!='DATA_PROCESSING','처리 중 범위 변경은 검토 상태로 먼저 이동하세요.',409)
    for key in ('title','description','contact_channel'):
        if key in ctx.body:
            fields[key] = text(ctx.body,key,20000 if key=='description' else 200,row['lifecycle']!='DRAFT')
    for key,kind in (('organization_id','organizations'),('service_id','services')):
        if key in ctx.body:
            value = ctx.body[key] or None
            require((not value and (key=='organization_id' or row['lifecycle']=='DRAFT')) or valid_master(ctx.db,kind,value),'기준정보를 확인하세요.')
            fields[key] = value
    if row['status']=='DEPLOYED':
        require(set(ctx.body)<= {'details','expected_version'} and isinstance(ctx.body.get('details'),dict)
                and set(ctx.body['details'])<={'stability_check','result_summary'},'운영 확인 증빙만 수정할 수 있습니다.',409)
    details = json.loads(row['details'])
    processing_recorded = False
    if 'details' in ctx.body:
        kind = public_type(row)
        changes = details_for(kind,ctx.body['details'])
        evidence = EVIDENCE[row['type']]
        changes = {key:value for key,value in changes.items() if value!=details.get(key)}
        require(worker or (owner and row['lifecycle']=='DRAFT' and set(changes)<=TYPES[kind][2].keys())
                or (verifier and set(changes)<=DATA_VERIFICATION),
                '수정할 수 있는 세부 항목을 확인하세요.',403)
        if row['type']=='DATA' and DATA_VERIFICATION.intersection(changes):
            require(verifier and ctx.user['id']!=row['assignee_id'],'지정 검증자가 검증 증빙을 기록해야 합니다.',403)
        result_changed = row['type']=='DATA' and bool(DATA_RESULT.intersection(changes))
        if result_changed:
            require(ctx.user['id']==row['assignee_id'],'지정 처리자가 실제 처리 결과를 기록해야 합니다.',403)
            for key in DATA_VERIFICATION:
                details.pop(key,None)
        stages = {
            'answer':{'CHECKING'},'delivery_method':{'CHECKING'},'delivery_confirmed':{'ANSWERED'},
            'test_result':{'DEVELOPING'},'technical_verification':{'DEV_DONE'},'deployment_result':{'UAT'},
            'stability_check':{'DEPLOYED'},'processing_plan':{'APPROVED'},'processed_count':{'DATA_PROCESSING'},
            'actual_scope':{'DATA_PROCESSING'},'verification_result':{'DATA_PROCESSING'},
            'delivery_reference':{'DATA_PROCESSING'},'disposal_reference':{'DATA_PROCESSING'},
        }
        for key in set(changes)&stages.keys():
            require(row['status'] in stages[key],f'{key} 항목은 현재 단계에서 입력할 수 없습니다.',409)
        if 'deployment_result' in changes:
            require(approved(ctx.db,row,'UAT DEPLOYMENT'),'현업 검수 및 배포 승인 후 운영 반영 결과를 기록하세요.',409)
        if any(key not in evidence and value!=details.get(key) for key,value in changes.items()):
            require(row['status']!='DATA_PROCESSING','처리 중 범위를 변경할 수 없습니다.',409)
            scope_change = True
        details.update(changes)
        processing_recorded = result_changed and not missing_fields(details,'processed_count actual_scope')
        fields['details'] = encode(details)
    level = classification(ctx.body,row['classification'],public_type(row))
    order = ('INTERNAL','RESTRICTED','SECRET')
    require(order.index(level)>=order.index(row['classification']),'보안 분류 하향은 허용되지 않습니다.',403)
    fields['classification'] = level
    fields['risk'] = risk_for(ctx.body,details,level,row['risk'])
    if scope_change:
        invalidate(ctx,row['id'])
        fields['scope_version'] = row['scope_version']+1
        if row['type']!='CS' and row['status']!='RECEIVED':
            fields['status'] = 'TECH_REVIEW' if row['type']=='DEV' else 'ACCESS_REVIEW'
    if row['lifecycle']!='DRAFT':
        validate_intake(ctx,dict(row)|fields)
    change(ctx,row,**fields)
    event(ctx,row,'DATA_PROCESSED' if processing_recorded else 'UPDATED',target=fields.get('status'))


def lifecycle(ctx,row):
    target = text(ctx.body,'lifecycle',20)
    reason = text(ctx.body,'reason',2000)
    owner = ctx.user['id']==row['requester_id']
    manager = has(ctx,'PM TECH_LEAD')
    require(row['status']!='CLOSED' and not row['processing_completed_at'],
            '처리가 완료된 요청은 관련 신규 요청으로 등록하세요.',409)
    if target=='ACTIVE':
        require(manager and row['lifecycle']=='HOLD','보류 업무만 재개할 수 있습니다.',403)
        required = ('DATA_APPROVAL' if row['type']=='DATA' else 'DEV_APPROVAL') if row['status'] in (
            'APPROVED','DEV_WAITING','DEVELOPING','DEV_DONE','UAT','DATA_PROCESSING') else ''
        if required:
            require(approved(ctx.db,row,required),'승인을 다시 확인해야 합니다.',409)
    elif target in ('CANCELLED','HOLD'):
        require(row['lifecycle'] in ('ACTIVE','HOLD','DRAFT'),'이미 종료된 요청입니다.',409)
        if target=='HOLD':
            require(manager and row['lifecycle']=='ACTIVE','보류 권한이 없습니다.',403)
        else:
            require(manager or owner,'요청 종료 권한이 없습니다.',403)
            require(row['status'] not in COMMITTED and not (row['type']=='DATA' and ctx.db.execute(
                "SELECT 1 FROM events WHERE request_id=? AND to_status='DATA_PROCESSING'",(row['id'],)).fetchone()),
                    '처리 시작 후에는 별도 복구 요청을 등록하세요.',409)
    else:
        raise Error(422,'유효하지 않은 요청 상태입니다.')
    change(ctx,row,lifecycle=target)
    event(ctx,row,'LIFECYCLE_'+target,reason=reason)


def attachments(ctx,row,path):
    db = ctx.db
    if not path and ctx.method=='GET':
        return page(ctx,[dict(item) for item in db.execute(
            'SELECT id,uploaded_by,name,mime,LENGTH(content) size_bytes,created_at FROM attachments WHERE request_id=? AND deleted_at IS NULL',(row['id'],))])
    if not path and ctx.method=='POST':
        scanner = os.getenv('CLAMSCAN_PATH')
        require(os.getenv('FILE_UPLOAD_ENABLED')=='1' and scanner,'파일 업로드가 비활성화되어 있습니다.',403)
        require(row['classification']=='INTERNAL','제한 자료는 별도 보안 저장소 참조를 기록하세요.',403)
        require(db.execute('SELECT count(*) FROM attachments WHERE request_id=? AND deleted_at IS NULL',(row['id'],)).fetchone()[0]<5,
                '요청당 파일은 최대 5개입니다.')
        name, raw = ctx.upload(20*1024*1024)
        require(name and len(name)<=200 and not any(ch in name for ch in ('/','\\','\r','\n','\0')),'파일 이름을 확인하세요.')
        suffix = name.rsplit('.',1)[-1].lower()
        formats = {'pdf':('application/pdf',b'%PDF-'),'png':('image/png',b'\x89PNG\r\n\x1a\n'),'jpg':('image/jpeg',b'\xff\xd8\xff'),'jpeg':('image/jpeg',b'\xff\xd8\xff')}
        if suffix=='txt':
            try:
                decoded = raw.decode('utf-8')
            except UnicodeError:
                raise Error(422,'UTF-8 텍스트 파일만 허용됩니다.') from None
            require(decoded and all(ch.isprintable() or ch in '\t\r\n' for ch in decoded),'텍스트 파일을 확인하세요.')
            mime = 'text/plain'
        else:
            require(suffix in formats and raw.startswith(formats[suffix][1]),'허용 파일 형식과 내용이 일치해야 합니다.')
            mime = formats[suffix][0]
        try:
            with tempfile.NamedTemporaryFile() as temporary:
                temporary.write(raw)
                temporary.flush()
                result = subprocess.run([scanner,'--no-summary',temporary.name],capture_output=True,timeout=45,check=False)
            require(result.returncode==0,'파일 보안 검사를 통과하지 못했습니다.')
        except (OSError,subprocess.TimeoutExpired):
            raise Error(503,'파일 검사 서비스를 확인하세요.') from None
        identifier = new_id()
        db.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,NULL)',(identifier,row['id'],ctx.user['id'],name,mime,digest(raw),raw,utc()))
        event(ctx,row,'ATTACHED')
        return {'id':identifier}
    require(path,'경로를 찾을 수 없습니다.',404)
    item = exists(db.execute('SELECT * FROM attachments WHERE id=? AND request_id=? AND deleted_at IS NULL',(path[0],row['id'])).fetchone())
    if path[1:]==['download'] and ctx.method=='GET':
        audit(ctx,'ATTACHMENT_DOWNLOAD',item['id'])
        return ctx.download(item['name'],item['mime'],item['content'])
    if len(path)==1 and ctx.method=='DELETE':
        require(item['uploaded_by']==ctx.user['id'] or has(ctx,'PM'),'삭제 권한이 없습니다.',403)
        db.execute('UPDATE attachments SET deleted_at=? WHERE id=?',(utc(),item['id']))
        event(ctx,row,'ATTACHMENT_DELETED')
        return {}
    raise Error(404,'경로를 찾을 수 없습니다.')


def pending_items(ctx,rows):
    for row in rows:
        for gate in ready_gates(ctx.db,row):
            if approval(ctx,row,gate):
                yield card(row)|{'gate':gate}


def pending(ctx):
    return page(ctx,list(pending_items(ctx,list_visible(ctx))))


def decided(ctx):
    visible_rows = {row['id']:row for row in list_visible(ctx)}
    approvals = ctx.db.execute('SELECT * FROM approvals WHERE approver_id=? ORDER BY rowid DESC',(ctx.user['id'],))
    return page(ctx,[card(visible_rows[item['request_id']]) | {
        'gate':item['gate'],'decision':item['decision'],'decided_at':item['decided_at'],'invalidated_at':item['invalidated_at']}
        for item in approvals if item['request_id'] in visible_rows])


def latest_stage_event(db,identifier,kind,target=None):
    return db.execute("""SELECT rowid,actor_id,occurred_at FROM events WHERE request_id=? AND event_type=?
                         AND (? IS NULL OR to_status=?) ORDER BY rowid DESC LIMIT 1""",
                      (identifier,kind,target,target)).fetchone()


def is_processor(ctx,row):
    return ctx.user['id']==row['assignee_id'] and has(ctx,COMPLETION[row['type']][1])


def ready_to_complete(row):
    return (row['lifecycle']=='ACTIVE' and row['status']==COMPLETION[row['type']][0]
            and not row['processing_completed_at'])


def complete_request(ctx,row):
    require(is_processor(ctx,row),'지정 처리자만 처리완료를 기록할 수 있습니다.',403)
    require(ready_to_complete(row),'현재 단계에서 처리완료를 기록할 수 없습니다.',409)
    details = json.loads(row['details'])
    present(details,COMPLETION[row['type']][2])
    if row['type']=='DATA' and details.get('operation_kind')=='EXTRACT':
        present(details,'delivery_reference disposal_reference')
    change(ctx,row,processing_completed_at=utc())
    event(ctx,row,'PROCESSING_COMPLETED',target=row['status'])


def approval_status(ctx,row):
    db,identifier = ctx.db,row['id']
    lifecycle = row['lifecycle']
    waiting = {'HOLD':'ON_HOLD','REJECTED':'STOPPED','CANCELLED':'CANCELLED'}.get(lifecycle,'PENDING')

    def stage(status, action=None, assigned=None):
        uid = action['actor_id'] if action else assigned
        user = db.execute('SELECT name FROM users WHERE id=?',(uid,)).fetchone() if uid else None
        return {'status':status,'actor_name':user['name'] if user else None,
                'occurred_at':action['occurred_at'] if action else None}

    requester = row['requester_id']
    if lifecycle=='DRAFT':
        submission = stage('DRAFT',assigned=requester)
    else:
        submitted = latest_stage_event(db,identifier,'SUBMITTED')
        submission = stage('REQUESTED',submitted or {'actor_id':requester,'occurred_at':row['created_at']})

    family = row['type']
    status = row['status']
    closed = status=='CLOSED'
    decision_record = db.execute("""SELECT approver_id AS actor_id,decided_at AS occurred_at,decision
        FROM approvals WHERE request_id=? AND gate=? AND scope_version=? AND invalidated_at IS NULL""",
        (identifier,INITIAL_GATES[family],row['scope_version'])).fetchone()
    if lifecycle=='REJECTED':
        rejection = latest_stage_event(db,identifier,'APPROVAL_REJECT') or latest_stage_event(db,identifier,'LIFECYCLE_REJECTED')
        decision = stage('REJECTED',rejection,row['approver_id'])
    elif decision_record:
        decision = stage('APPROVED',decision_record)
    elif family=='CS' and status!='RECEIVED':
        decision = stage('NOT_REQUIRED')
    else:
        decision = stage(waiting,assigned=row['approver_id'])

    completed_at = row['processing_completed_at']
    processed = None
    if completed_at:
        processed = {'actor_id':row['assignee_id'],'occurred_at':completed_at}
    elif closed and family=='DEV':
        processed = latest_stage_event(db,identifier,'TRANSITION','DEPLOYED')
    elif closed and family=='CS':
        processed = latest_stage_event(db,identifier,'TRANSITION','ANSWERED')
    elif closed and family=='DATA':
        started = latest_stage_event(db,identifier,'TRANSITION','DATA_PROCESSING')
        recorded = latest_stage_event(db,identifier,'DATA_PROCESSED')
        if started and recorded and recorded['rowid']>started['rowid'] and not missing_fields(
                json.loads(row['details']),'processed_count actual_scope'):
            processed = recorded
    if processed:
        state = 'PROCESSED'
    elif closed:
        state = 'UNRECORDED'
    elif lifecycle=='ACTIVE' and status in ('CHECKING','ANSWERED','DEVELOPING','DEV_DONE','UAT','DEPLOYED','DATA_PROCESSING'):
        state = 'IN_PROGRESS'
    else:
        state = waiting
    processing = stage(state,processed,row['assignee_id'] if state!='UNRECORDED' else None)

    confirmation = latest_stage_event(db,identifier,'FINAL_CONFIRMED')
    ready = (closed or completed_at is not None) and lifecycle=='ACTIVE'
    final = stage('CONFIRMED' if confirmation else 'READY' if ready else waiting,confirmation,requester)
    return {'request':submission,'approval':decision,'processing':processing,'confirmation':final,
            'can_confirm':ready and not confirmation and ctx.user['id']==requester}


def confirm_request(ctx,row):
    require(ctx.user['id']==row['requester_id'],'요청자만 최종 확인할 수 있습니다.',403)
    require(row['lifecycle']=='ACTIVE' and (row['processing_completed_at'] or row['status']=='CLOSED'),
            '처리가 완료된 요청만 최종 확인할 수 있습니다.',409)
    require(not latest_stage_event(ctx.db,row['id'],'FINAL_CONFIRMED'),'이미 최종 확인된 요청입니다.',409)
    change(ctx,row,status='CLOSED',closed_at=row['closed_at'] or utc())
    event(ctx,row,'FINAL_CONFIRMED',target='CLOSED')


def delivery_document(ctx,row):
    require(row['type']=='DATA','자료 전달 문서를 찾을 수 없습니다.',404)
    db = ctx.db
    names = db.execute('''SELECT o.name organization_name,s.name service_name
        FROM requests r LEFT JOIN master o ON o.id=r.organization_id LEFT JOIN master s ON s.id=r.service_id
        WHERE r.id=?''',(row['id'],)).fetchone()
    details = json.loads(row['details'])
    keys = ('operation_kind','purpose','target_scope','requested_fields','date_from','date_to','recipient')
    if row['status'] in ('DATA_PROCESSING','CLOSED'):
        keys += ('processed_count','actual_scope','verification_result','delivery_reference')
    stages = approval_status(ctx,row)
    audit(ctx,'DATA_DELIVERY_DOCUMENT_VIEWED',row['id'])
    return dict(names) | {
        'request_no':row['request_no'],'classification':row['classification'],'contains_personal_data':bool(row['contains_personal_data']),
        'request':stages['request'],'approval':stages['approval'],'processing':stages['processing'],
        'details':{key:details[key] for key in keys if key in details},
    }


def requests(ctx,path):
    db, method, body = ctx.db,ctx.method,ctx.body
    if not path:
        if method=='GET':
            scope = ctx.query.get('scope')
            require(scope in (None,'mine','work'),'목록 범위를 확인하세요.')
            result = page(ctx,[card(row) for row in list_visible(ctx,scope)])
            for row in result['items']:
                if row['risk'] in ('HIGH','CRITICAL'):
                    audit(ctx,'SENSITIVE_LIST',row['id'])
            return result
        if method=='POST':
            return create(ctx)
    require(path,'경로를 찾을 수 없습니다.',404)
    row = get_request(ctx,path[0])
    tail = path[1:]
    if not tail and method=='GET':
        if row['classification'] in LIMITED or row['risk'] in ('HIGH','CRITICAL'):
            audit(ctx,'SENSITIVE_VIEW',row['id'])
        result = serializer(row)
        service = db.execute("SELECT name FROM master WHERE id=? AND kind='services'",(row['service_id'],)).fetchone()
        result['service_name'] = service['name'] if service else None
        references = db.execute('''SELECT r.* FROM request_references link JOIN requests r ON r.id=link.reference_id
                                    WHERE link.request_id=? ORDER BY link.rowid''',(row['id'],))
        result['references'] = [{key:reference[key] for key in ('id','request_no','title')}
                                for reference in references if visible(ctx,reference)]
        legacy = db.execute('SELECT source,reference,source_status,history FROM legacy_records WHERE request_id=?',(row['id'],)).fetchone()
        if legacy:
            result['legacy'] = dict(legacy) | {'history':json.loads(legacy['history'])}
        result['participants'] = {key:db.execute('SELECT name FROM users WHERE id=?',(row[key],)).fetchone()[0]
                                  for key in PARTIES if row[key]}
        result['approval_status'] = approval_status(ctx,row)
        result['can_edit_description'] = can_edit_description(ctx,row)
        result['can_complete'] = ready_to_complete(row) and is_processor(ctx,row)
        if has(ctx,'PM TECH_LEAD') and row['lifecycle']!='DRAFT':
            result['acl_user_ids'] = [item[0] for item in db.execute('SELECT user_id FROM acl WHERE request_id=?',(row['id'],))]
        result['transitions'] = [target for source,target in RULES[row['type']] if source==row['status'] and transition_allowed(ctx,row,target)]
        result['approval_gates'] = [gate for gate in ready_gates(db,row) if approval(ctx,row,gate)]
        result['approval_waiting_for_evidence'] = any(
            approval(ctx,row,gate) and missing_fields(result['details'],required)
            for gate,(_,_,_,required) in GATES.items())
        result['deployment_approved'] = row['type']=='DEV' and row['status']=='UAT' and approved(db,row,'UAT DEPLOYMENT')
        if row['parent_id'] and not visible(ctx,exists(db.execute('SELECT * FROM requests WHERE id=?',(row['parent_id'],)).fetchone())):
            result['parent_id'] = None
        return result
    if tail==['delivery-document'] and method=='GET':
        return delivery_document(ctx,row)
    if tail and tail[0]=='attachments':
        return attachments(ctx,row,tail[1:])
    if tail in (['comments'],['events'],['approvals']) and method=='GET':
        return page(ctx,[dict(item) for item in db.execute(f'SELECT * FROM {tail[0]} WHERE request_id=? ORDER BY rowid DESC',(row['id'],))])
    if tail==['comments'] and method=='POST':
        identifier = new_id()
        db.execute('INSERT INTO comments VALUES(?,?,?,?,?)',(identifier,row['id'],ctx.user['id'],text(body,'body',10000),utc()))
        event(ctx,row,'COMMENTED')
        return {'id':identifier}
    require(method in ('PATCH','POST','PUT'),'경로를 찾을 수 없습니다.',404)
    require(type(body.get('expected_version')) is int and body['expected_version']==row['version'],'요청 버전을 새로고침하세요.',409)
    if not tail and method=='PATCH':
        edit(ctx,row)
    elif tail==['transition'] and method=='POST':
        transition(ctx,row)
    elif tail==['approvals'] and method=='POST':
        approve(ctx,row)
    elif tail==['complete'] and method=='POST':
        complete_request(ctx,row)
    elif tail==['confirm'] and method=='POST':
        confirm_request(ctx,row)
    elif tail==['assign'] and method=='POST':
        assignment(ctx,row)
    elif tail==['lifecycle'] and method=='POST':
        lifecycle(ctx,row)
    elif tail==['submit'] and method=='POST':
        require(row['lifecycle']=='DRAFT' and row['requester_id']==ctx.user['id'],'임시저장 요청만 제출할 수 있습니다.',403)
        validate_intake(ctx,row)
        change(ctx,row,lifecycle='ACTIVE')
        grant_intake(ctx,row)
        event(ctx,row,'SUBMITTED')
    elif tail==['reclassify'] and method=='POST':
        require(has(ctx,'PM') and row['lifecycle'] in ('ACTIVE','HOLD') and row['status'] in ('RECEIVED','CHECKING','TECH_REVIEW','ACCESS_REVIEW'),'승인 및 처리 전 유형 변경만 가능합니다.',403)
        require(not db.execute("SELECT 1 FROM approvals WHERE request_id=? AND decision='APPROVE'",(row['id'],)).fetchone(),'기존 승인 이력이 있습니다.',409)
        require(not db.execute("SELECT 1 FROM events WHERE request_id=? AND to_status IN ('ANSWERED','DEVELOPING','DATA_PROCESSING')",(row['id'],)).fetchone(),'기존 처리 이력이 있습니다.',409)
        kind = text(body,'type',10)
        require(kind in TYPES and kind!=public_type(row),'바꿀 유형을 선택하세요.')
        details = intake_details(kind,body.get('details',{}))
        family = TYPES[kind][1]
        level = classification({},row['classification'],kind)
        updates = dict(type=family,work_type=kind if kind!=family else None,status='RECEIVED',details=encode(details),
                       classification=level,scope_version=row['scope_version']+1,risk=risk_for({},details,level,row['risk']))
        if family!=row['type']:
            updates.update(assignee_id=None,verifier_id=None,approver_id=None)
        validate_intake(ctx,dict(row)|updates)
        invalidate(ctx,row['id'])
        change(ctx,row,**updates)
        grant_intake(ctx,dict(row)|updates)
        event(ctx,row,'RECLASSIFIED','RECEIVED',text(body,'reason',2000))
    elif tail==['acl'] and method=='PUT':
        require(has(ctx,'PM TECH_LEAD') and row['lifecycle']!='DRAFT','요청 접근 권한을 변경할 수 없습니다.',403)
        users = body.get('user_ids')
        require(isinstance(users,list) and len(users)<=100 and all(isinstance(uid,str) and db.execute(
            "SELECT 1 FROM users WHERE id=? AND status='ACTIVE'",(uid,)).fetchone() for uid in users),'활성 사용자를 지정하세요.')
        db.execute('DELETE FROM acl WHERE request_id=?',(row['id'],))
        db.executemany('INSERT INTO acl VALUES(?,?)',[(row['id'],uid) for uid in set(users)])
        change(ctx,row,status=row['status'])
        event(ctx,row,'ACL_UPDATED')
    else:
        raise Error(404,'경로를 찾을 수 없습니다.')
    return serializer(exists(db.execute('SELECT * FROM requests WHERE id=?',(row['id'],)).fetchone()))
