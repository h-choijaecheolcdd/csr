import json
import re
from types import SimpleNamespace

from .accounts import valid_master
from .common import Error, require, text
from .requests import create, date_value, event
from .store import digest, encode, new_id, utc


MAX_FILE_SIZE = 20*1024*1024
FIELDS = {'reference','source_status','requester_email','type','title','description','service_code',
          'organization_code','contact_channel','created_at','closed_at','details','history'}


def read_manifest(path):
    with path.open('rb') as file:
        data = file.read(MAX_FILE_SIZE+1)
    require(len(data)<=MAX_FILE_SIZE,'이관 파일은 최대 20MB입니다.')
    try:
        value = json.loads(data)
    except (ValueError,RecursionError):
        raise Error(422,'UTF-8 JSON 이관 파일을 확인하세요.') from None
    require(isinstance(value,dict) and set(value)=={'source','records'},'source 및 records를 입력하세요.')
    source = text(value,'source',80)
    require(re.fullmatch(r'[A-Za-z0-9_-]+',source),'source는 영문자, 숫자, 하이픈, 밑줄만 허용됩니다.')
    records = value['records']
    require(isinstance(records,list) and 1<=len(records)<=1000,'1~1000개의 이관 행을 입력하세요.')
    return source,records


def master_by_code(db, kind, code, required):
    if not code and not required:
        return None
    row = db.execute('SELECT id FROM master WHERE kind=? AND code=?',(kind,code.upper())).fetchone()
    require(row and valid_master(db,kind,row['id']),f'활성 {kind} 기준정보 코드를 확인하세요.')
    return row['id']


def import_record(ctx, source, record, seen):
    require(isinstance(record,dict) and set(record)<=FIELDS,'이관 항목을 확인하세요.')
    reference = text(record,'reference',200)
    require(reference not in seen,'파일 안에서 원본 번호가 중복됩니다.')
    seen.add(reference)
    fingerprint = digest(encode(record))
    existing = ctx.db.execute('SELECT digest FROM legacy_records WHERE source=? AND reference=?',(source,reference)).fetchone()
    if existing:
        require(existing['digest']==fingerprint,'이미 이관한 원본 번호의 내용이 변경되었습니다.',409)
        return False
    owner = ctx.db.execute("SELECT id,department_id FROM users WHERE email=? AND status='ACTIVE'",
                           (text(record,'requester_email',254).lower(),)).fetchone()
    require(owner,'활성 요청자 계정을 확인하세요.')
    service = master_by_code(ctx.db,'services',text(record,'service_code',80),True)
    organization = master_by_code(ctx.db,'organizations',text(record,'organization_code',80,False),False)
    source_status = text(record,'source_status',100)
    history = record.get('history',[])
    require(isinstance(history,list) and len(history)<=200,'원본 이력은 최대 200건의 목록으로 입력하세요.')
    source_history = []
    previous = ''
    for entry in history:
        require(isinstance(entry,dict) and set(entry)<= {'at','summary'},'원본 이력은 at, summary를 사용하세요.')
        occurred = date_value(entry,'at')
        require(occurred and occurred>=previous,'원본 이력 일시는 시간순으로 입력하세요.')
        source_history.append({'at':occurred,'summary':text(entry,'summary',2000)})
        previous = occurred
    created = date_value(record,'created_at') or utc()
    closed = date_value(record,'closed_at')
    require(created<=utc() and (not closed or created<=closed<=utc()),'원본 등록·종료 일시를 확인하세요.')
    ctx.body = {
        'type':record.get('type'),'title':text(record,'title',200),'description':text(record,'description'),
        'contact_channel':text(record,'contact_channel',200,False),'service_id':service,'organization_id':organization,
        'classification':'RESTRICTED','draft':True,'channel_ref':reference,'details':record.get('details',{}),
    }
    identifier = create(ctx,owner=owner,notify=False)['id']
    ctx.db.execute('INSERT INTO legacy_records VALUES(?,?,?,?,?,?)',
                   (source,reference,fingerprint,identifier,source_status,encode(source_history)))
    ctx.db.execute('UPDATE requests SET created_at=?,closed_at=?,status=?,lifecycle=? WHERE id=?',
                   (created,closed,'CLOSED' if closed else 'RECEIVED','ACTIVE' if closed else 'DRAFT',identifier))
    row = ctx.db.execute('SELECT * FROM requests WHERE id=?',(identifier,)).fetchone()
    event(ctx,row,'LEGACY_IMPORTED',row['status'],notify=False)
    return True


def import_ledger(db,path,admin_email,commit):
    source,records = read_manifest(path)
    db.execute('BEGIN IMMEDIATE')
    try:
        admin = db.execute("SELECT id,roles FROM users WHERE email=? AND status='ACTIVE'",(admin_email.strip().lower(),)).fetchone()
        require(admin and 'ADMIN' in json.loads(admin['roles']),'활성 관리자 계정을 확인하세요.',403)
        ctx = SimpleNamespace(db=db,user=dict(admin),correlation=new_id(),body={})
        imported = 0
        seen = set()
        for index,record in enumerate(records,1):
            try:
                imported += import_record(ctx,source,record,seen)
            except Error as error:
                raise Error(error.status,f'{index}행: {error}') from None
        db.commit() if commit else db.rollback()
        return imported,len(records)-imported
    except BaseException:
        db.rollback()
        raise
