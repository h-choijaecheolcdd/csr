from contextlib import closing
import csv
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from wsgiref.util import setup_testing_defaults

from backend import store
from backend.app import application
from backend.slack import process_slack
from backend.worker import process_mail


class CsrTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.previous = store.DATABASE
        self.addCleanup(setattr,store,'DATABASE',self.previous)
        store.DATABASE = Path(self.temp.name)/'csr.sqlite3'
        store.migrate()
        self.cookies = {}
        self.csrf = {}
        self.admin = self.seed('admin',['ADMIN'])
        self.pm = self.seed('pm',['PM','CS_AGENT'])
        self.worker = self.seed('worker',['DEVELOPER','CS_AGENT'])
        self.cto = self.seed('cto',['CTO','DEVELOPER'])
        self.bo = self.seed('bo',['BO'])
        self.tl = self.seed('lead',['TECH_LEAD'])
        self.outsider = self.seed('other',['REQUESTER'])
        self.service = self.call('POST','/admin/services','admin',{'code':'APP','name':'가상 서비스'})[1]['id']
        self.department = self.call('POST','/admin/departments','admin',{'code':'OPS','name':'가상 부서'})[1]['id']

    def seed(self, username, roles):
        identifier = store.new_id()
        with closing(store.connect()) as db, db:
            db.execute('INSERT INTO users VALUES(?,?,NULL,?,NULL,?,\'ACTIVE\',?)',
                       (identifier,username+'@example.test',username,store.encode(roles),store.password_hash('Example test password')))
        self.assertEqual(self.login(username)[0],200)
        return identifier

    def call(self, method, path, user=None, payload=None, key=None, file=None, origin=store.BASE_URL, csrf=True):
        env = {}
        setup_testing_defaults(env)
        clean,_,query = path.partition('?')
        env.update(REQUEST_METHOD=method,PATH_INFO='/api/v1'+clean,QUERY_STRING=query,HTTP_ORIGIN=origin)
        if user:
            env['HTTP_COOKIE'] = self.cookies.get(user,'')
            if csrf:
                env['HTTP_X_CSRF_TOKEN'] = self.csrf.get(user,'')
        if method=='POST' and clean.startswith('/requests'):
            env['HTTP_IDEMPOTENCY_KEY'] = key or store.new_id()
        if file:
            filename,raw = file
            payload = (f'--file-test\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'.encode()
                       +raw+b'\r\n--file-test--\r\n')
            env['CONTENT_TYPE'] = 'multipart/form-data; boundary=file-test'
        elif payload is not None:
            payload = json.dumps(payload).encode()
            env['CONTENT_TYPE'] = 'application/json'
        if payload is not None:
            env['CONTENT_LENGTH'] = str(len(payload))
            env['wsgi.input'] = io.BytesIO(payload)
        response = {}
        def headers(status, fields):
            response.update(status=int(status.split()[0]), headers=dict(fields))
        body = b''.join(application(env,headers))
        data = json.loads(body) if response['headers']['Content-Type'].startswith('application/json') else body
        cookie = response['headers'].get('Set-Cookie')
        if cookie and user:
            self.cookies[user] = cookie.split(';')[0]
            self.csrf[user] = data.get('csrf_token','')
        return response['status'],data

    def login(self, user):
        return self.call('POST','/auth/login',user,{'email':user+'@example.test','password':'Example test password'})

    def create(self, kind, **details):
        status,body = self.call('POST','/requests','pm',{'type':kind,'title':'가상 업무','description':'가상 내용',
                                                       'service_id':self.service,'contact_channel':'업무 이메일','details':details})
        self.assertEqual(status,200,body)
        return '/requests/'+body['id']

    def mutate(self,path,user='pm',tail='',method='POST',expected=200,**body):
        version = self.call('GET',path,user)[1]['version']
        status,result = self.call(method,path+tail,user,dict(expected_version=version,**body))
        self.assertEqual(status,expected,result)
        return result

    def step(self,path,target,user='pm',expected=200):
        return self.mutate(path,user,'/transition',expected=expected,target_status=target,reason='테스트 상태 변경')

    def patch(self,path,user='pm',**details):
        return self.mutate(path,user,method='PATCH',details=details)

    def grant(self,path,*ids):
        self.mutate(path,tail='/acl',method='PUT',user_ids=ids)

    def approve(self,path,gate,user='cto',expected=200,decision='APPROVE',advance=False):
        scope = self.call('GET',path,user)[1]['scope_version']
        self.mutate(path,user,'/approvals',expected=expected,gate=gate,scope_version=scope,
                    decision=decision,reason='가상 승인 근거',advance=advance)

    def test_local_uvicorn_upgrades_existing_database_before_search(self):
        import asyncio
        from importlib.util import find_spec

        if not (find_spec('uvicorn') and find_spec('a2wsgi')):
            self.skipTest('requires requirements-dev.lock')
        from uvicorn import Config

        request_path = self.create('CS')
        request_number = self.call('GET',request_path,'pm')[1]['request_no']
        new_path = self.create('NEW',acceptance_criteria='인수 기준')
        enhancement_path = self.create('ENH',as_is='현재 동작',to_be='개선 후 동작',
                                       affected_features='영향 화면',acceptance_criteria='인수 기준')
        with closing(store.connect()) as db:
            db.execute('ALTER TABLE master DROP COLUMN deleted')
            db.execute('ALTER TABLE requests DROP COLUMN processing_completed_at')
            db.execute("ALTER TABLE requests ADD COLUMN workspace_code TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE requests ADD COLUMN desired_due_reason TEXT NOT NULL DEFAULT ''")
            db.execute("""UPDATE requests SET workspace_code='이전 워크스페이스', desired_due_reason='이전 사유',
                          details=json_set(details,'$.target_users','이전 사용자','$.scope_of_work','이전 범위',
                                           '$.to_be','이전 목표 기능','$.expected_benefit','이전 기대 효과')
                          WHERE work_type='NEW'""")
            db.execute("UPDATE requests SET details=json_set(details,'$.expected_benefit','이전 기대 효과') WHERE work_type='ENH'")
            db.execute('PRAGMA user_version=6')

        config = Config('backend.asgi:app',proxy_headers=False,log_config=None)
        config.load()
        self.assertEqual(config.interface,'asgi3')

        async def call_asgi(method,path,headers,body=b'',query=b''):
            sent = []
            inbox = iter([{'type':'http.request','body':body,'more_body':False}])

            async def receive():
                return next(inbox,{'type':'http.disconnect'})

            async def send(message):
                sent.append(message)

            scope = {'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':method,
                     'path':path,'query_string':query,'root_path':'','scheme':'http',
                     'headers':headers,'server':('127.0.0.1',8001),'client':('127.0.0.1',40001)}
            await config.loaded_app(scope,receive,send)
            response = b''.join(item.get('body',b'') for item in sent[1:])
            return sent[0]['status'], dict(sent[0]['headers']), json.loads(response)

        async def exercise():
            if 'APP_BASE_URL' not in os.environ:
                self.assertEqual(store.BASE_URL,'http://localhost:3001')
            body = b'{"email":"pm@example.test","password":"Example test password"}'
            status,headers,_ = await call_asgi('POST','/api/v1/auth/login',[
                (b'origin',store.BASE_URL.encode()),(b'content-type',b'application/json'),
                (b'content-length',str(len(body)).encode()),
            ],body)
            self.assertEqual(status,200)
            cookie = headers[b'set-cookie'].split(b';',1)[0]
            status,_,result = await call_asgi('GET','/api/v1/auth/me',[(b'cookie',cookie)])
            self.assertEqual((status,result['user']['id']),(200,self.pm))

            status,_,result = await call_asgi('GET','/api/v1/requests',[(b'cookie',cookie)],
                                               query=f'q={request_number}&page_size=10'.encode())
            self.assertEqual(status,200)
            self.assertEqual([item['request_no'] for item in result['items']],[request_number])

            status,_,row = await call_asgi('GET','/api/v1'+new_path,[(b'cookie',cookie)])
            self.assertEqual(status,200)
            self.assertEqual(row['details'],{'acceptance_criteria':'인수 기준'})
            self.assertNotIn('workspace_code',row)
            self.assertNotIn('desired_due_reason',row)

            status,_,row = await call_asgi('GET','/api/v1'+enhancement_path,[(b'cookie',cookie)])
            self.assertEqual(status,200)
            self.assertEqual(row['details']['to_be'],'개선 후 동작')
            self.assertNotIn('expected_benefit',row['details'])

        async def start_and_exercise():
            lifespan = config.lifespan_class(config)
            await lifespan.startup()
            self.assertFalse(lifespan.should_exit)
            try:
                await exercise()
            finally:
                await lifespan.shutdown()

        asyncio.run(start_and_exercise())

    def test_references_require_access_and_stay_with_submitted_draft(self):
        first = self.create('CS')
        second = self.create('CS')
        hidden = self.create('CS')
        self.mutate(hidden,method='PATCH',classification='RESTRICTED')
        self.grant(first,self.cto)
        data = {'type':'CS','title':'참고 업무','description':'가상','service_id':self.service,'contact_channel':'이메일'}
        self.assertEqual(self.call('POST','/requests','cto',data|{'reference_ids':[hidden.split('/')[-1]]})[0],404)
        ids = [path.split('/')[-1] for path in (first,second,first)]
        status,created = self.call('POST','/requests','pm',data|{'draft':True,'reference_ids':ids})
        self.assertEqual(status,200,created)
        path = '/requests/'+created['id']
        logs = '/admin/audit-logs?scope=csr'
        self.assertEqual(self.call('GET',logs,'pm')[0],403)
        self.assertEqual(self.call('GET',logs,'admin')[1]['total'],3)
        self.mutate(path,tail='/submit')
        result = self.call('GET',logs,'admin')[1]
        self.assertEqual(result['total'],4)
        entry = result['items'][0]
        self.assertEqual((entry['action'],entry['resource_id'],entry['actor_name']),
                         ('REQUEST_SUBMITTED',created['id'],'pm'))
        self.assertEqual([item['id'] for item in self.call('GET',path,'pm')[1]['references']],ids[:2])
        self.grant(path,self.cto)
        reference = self.call('GET',path,'cto')[1]['references']
        self.assertEqual([item['id'] for item in reference],ids[:1])

    def test_organization_history_export_survives_deactivation(self):
        organization = self.call('POST','/admin/organizations','admin',{'code':'ORG','name':'=가상 기관'})[1]['id']
        payload = {'type':'CS','title':'가상 접수','description':'가상','service_id':self.service,'contact_channel':'이메일'}
        self.assertEqual(self.call('POST','/requests','pm',payload|{'organization_id':organization})[0],200)
        self.assertEqual(self.call('POST','/requests','pm',payload)[0],200)
        self.assertEqual(self.call('PATCH','/admin/organizations/'+organization,'admin',{'active':False})[0],200)
        route = '/requests/export?organization_id='+organization
        status,raw = self.call('GET',route,'pm')
        self.assertEqual(status,200)
        rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['organization_id'],organization)
        self.assertEqual(rows[0]['organization_code'],'ORG')
        self.assertEqual(rows[0]['organization_name'],"'=가상 기관")
        self.assertEqual(list(csv.DictReader(io.StringIO(self.call('GET',route,'other')[1].decode('utf-8-sig')))),[])

    def test_bulk_delete_services(self):
        path = self.create('CS')
        endpoint = '/admin/services/bulk-delete'
        second = self.call('POST','/admin/services','admin',{'code':'TMP','name':'임시','active':False})[1]['id']
        payload = {'ids':[self.service,second]}
        self.assertEqual(self.call('POST',endpoint,'pm',payload)[0],403)
        self.assertEqual(self.call('POST',endpoint,'admin',{'ids':[]})[0],422)
        self.assertEqual(self.call('POST',endpoint,'admin',{'ids':[self.service,self.department]})[0],409)
        self.assertEqual(self.call('POST',endpoint,'admin',payload)[1]['deleted'],2)
        listed = self.call('GET','/admin/services','admin')[1]['items']
        self.assertFalse(set(payload['ids']).intersection(item['id'] for item in listed))
        self.assertNotIn(self.service,[item['id'] for item in self.call('GET','/master-data','pm')[1]['services']])
        self.assertEqual(self.call('PATCH','/admin/services/'+self.service,'admin',{'active':True})[0],404)
        self.assertEqual(self.call('GET',path,'pm')[1]['service_name'],'가상 서비스')

    def test_request_detail_retains_inactive_service_name(self):
        path = self.create('CS')
        self.assertEqual(self.call('PATCH','/admin/services/'+self.service,'admin',{'active':False})[0],200)
        services = self.call('GET','/master-data','pm')[1]['services']
        self.assertCountEqual([item['name'] for item in services], ['모심','라비스','페어리','마스터','라이즈','온보딩'])
        self.assertEqual(self.call('GET',path,'pm')[1]['service_name'],'가상 서비스')
        self.assertEqual(self.call('GET',path,'other')[0],404)

    def test_request_list_displays_and_filters_by_assignee_name(self):
        assigned = self.create('NEW',acceptance_criteria='가상 인수 기준')
        unassigned = self.create('NEW',acceptance_criteria='가상 인수 기준')
        self.mutate(assigned,tail='/assign',assignee_id=self.worker)
        items = self.call('GET','/requests','pm')[1]['items']
        self.assertEqual({item['id']:item['assignee_name'] for item in items},
                         {assigned.rsplit('/',1)[1]:'worker',unassigned.rsplit('/',1)[1]:None})
        filtered = self.call('GET','/requests?assignee_name=WoRk','pm')[1]['items']
        self.assertEqual([item['id'] for item in filtered],[assigned.rsplit('/',1)[1]])
        self.assertFalse(self.call('GET','/requests?assignee_name=worker','other')[1]['items'])

    def test_data_delivery_document_uses_recorded_values_and_request_access(self):
        organization = self.call('POST','/admin/organizations','admin',{'code':'ORG','name':'가상 기관'})[1]['id']
        status,created = self.call('POST','/requests','pm',{
            'type':'DAT','title':'가상 데이터 전달','description':'내부 설명','contact_channel':'이메일',
            'organization_id':organization,'service_id':self.service,'contains_personal_data':True,
            'details':{'operation_kind':'EXTRACT','purpose':'가상 목적','environment':'시험','target_scope':'가상 범위',
                       'requested_fields':['sample_id'],'recipient':'가상 담당자','authority_reference':'내부 승인 근거',
                       'verification_criteria':'가상 기준'}
        })
        self.assertEqual(status,200,created)
        path = '/requests/'+created['id']
        endpoint = path+'/delivery-document'
        self.assertEqual(self.call('GET',endpoint,'other')[0],404)
        self.assertEqual(self.call('GET',self.create('CS')+'/delivery-document','pm')[0],404)
        status,draft = self.call('GET',endpoint,'pm')
        self.assertEqual(status,200,draft)
        self.assertEqual(draft['organization_name'],'가상 기관')
        self.assertNotIn('delivery_reference',draft['details'])
        self.assertNotIn('authority_reference',draft['details'])
        self.mutate(path,tail='/assign',assignee_id=self.worker,approver_id=self.cto,verifier_id=self.bo)
        self.step(path,'ACCESS_REVIEW')
        self.patch(path,scope='공유 범위',privacy_review='검토 완료')
        self.approve(path,'DATA_APPROVAL',advance=True)
        self.patch(path,'worker',processing_plan='추출 계획')
        self.step(path,'DATA_PROCESSING','worker')
        self.patch(path,'worker',processed_count=0,actual_scope='요청 범위 조회 완료')
        self.patch(path,'bo',verification_result='대상 없음 확인',delivery_reference='가상 전달 이력',disposal_reference='내부 폐기 정보')
        self.mutate(path,'worker','/complete')
        status,document = self.call('GET',endpoint,'bo')
        self.assertEqual(status,200,document)
        self.assertEqual(document['request_no'],created['request_no'])
        self.assertEqual(document['approval']['status'],'APPROVED')
        self.assertEqual(document['processing']['status'],'PROCESSED')
        self.assertEqual(document['details']['processed_count'],0)
        self.assertEqual(document['details']['delivery_reference'],'가상 전달 이력')
        self.assertNotIn('disposal_reference',document['details'])

    def test_auth_activation_csrf_and_disable(self):
        self.assertEqual(self.call('POST','/auth/signup',payload={})[0],401)
        self.assertEqual(self.call('POST','/admin/users','admin',{},csrf=False)[0],403)
        self.assertEqual(self.call('POST','/admin/users','admin',{},origin='https://foreign.test')[0],403)
        _,invited = self.call('POST','/admin/users','admin',{'email':'new@example.test','name':'가상 사용자'})
        self.assertEqual(self.login('new')[0],401)
        _,resent = self.call('POST','/admin/users/'+invited['id']+'/reinvite','admin',{})
        old = parse_qs(urlparse(invited['link']).fragment)['token'][0]
        token = parse_qs(urlparse(resent['link']).fragment)['token'][0]
        body = {'token':old,'password':'Example test password'}
        self.assertEqual(self.call('POST','/auth/activate',payload=body)[0],422)
        body['token']=token
        self.assertEqual(self.call('POST','/auth/activate',payload=body)[0],200)
        self.assertEqual(self.call('POST','/auth/activate',payload=body)[0],422)
        self.assertEqual(self.login('new')[0],200)
        self.assertEqual(self.call('POST','/admin/users/'+invited['id']+'/disable','admin',{})[0],200)
        self.assertEqual(self.call('GET','/auth/me','new')[0],401)
        self.assertEqual(self.login('new')[0],401)

    def test_bulk_all_or_nothing_and_unique_commit(self):
        header = b'employee_no,email,name,department_code,roles\n'
        invalid = header+b'E01,a@example.test,A,WRONG,REQUESTER\nE01,b@example.test,B,OPS,ADMIN\n'
        _,preview = self.call('POST','/admin/user-imports/preview','admin',file=('users.csv',invalid))
        self.assertEqual(len(preview['field_errors']),2)
        self.assertIsNone(preview['id'])
        raw = header+b'E01,a@example.test,A,OPS,REQUESTER\nE02,b@example.test,B,OPS,REQUESTER\nE03,c@example.test,C,OPS,REQUESTER\n'
        _,preview = self.call('POST','/admin/user-imports/preview','admin',file=('users.csv',raw))
        endpoint = '/admin/user-imports/'+preview['id']+'/commit'
        self.assertEqual(self.call('POST',endpoint,'admin',{'file_hash':'changed'})[0],409)
        status,result = self.call('POST',endpoint,'admin',{'file_hash':preview['file_hash']})
        self.assertEqual(status,200,result)
        self.assertEqual(len(result['users']),3)
        self.assertEqual(self.call('POST',endpoint,'admin',{'file_hash':preview['file_hash']})[0],409)

    def test_cs_permissions_and_concurrent_transition(self):
        path = self.create('CS')
        self.assertEqual(self.call('GET',path,'admin')[0],404)
        self.assertEqual(self.call('GET',path,'other')[0],404)
        self.assertEqual(self.call('GET',path+'/attachments','other')[0],404)
        self.assertEqual(self.call('GET','/dashboard/summary','other')[1]['received'],0)
        self.assertEqual(self.call('GET','/requests?q=가상','other')[1]['total'],0)
        self.step(path,'ANSWERED',expected=409)
        self.mutate(path,tail='/assign',assignee_id=self.worker,approver_id=self.cto)
        self.step(path,'CHECKING',expected=403)
        self.approve(path,'CS_APPROVAL')
        version = self.call('GET',path,'pm')[1]['version']
        payload = {'expected_version':version,'target_status':'CHECKING','reason':'동시 전이'}
        results = []
        def attempt():
            results.append(self.call('POST',path+'/transition','pm',payload)[0])
        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results),[200,409])
        self.step(path,'ANSWERED',expected=403)
        self.patch(path,'worker',answer='가상 답변',delivery_method='이메일')
        self.step(path,'ANSWERED','worker')
        self.patch(path,delivery_confirmed='가상 고객 안내 완료',result_summary='완료')
        self.mutate(path,'worker','/complete')
        self.assertEqual(self.call('POST','/admin/users/'+self.worker+'/disable','admin',{})[0],200)
        approval_status = self.call('GET',path,'pm')[1]['approval_status']
        self.assertEqual(approval_status['approval']['status'],'APPROVED')
        self.assertEqual(approval_status['processing']['actor_name'],'worker')
        self.mutate(path,tail='/confirm')
        statuses = [event['to_status'] for event in self.call('GET',path+'/events','pm')[1]['items'] if event['event_type']=='TRANSITION']
        self.assertEqual(statuses,['ANSWERED','CHECKING'])

    def test_dev_uat_rework_and_approval_invalidation(self):
        path = self.create('DEV',as_is='현재',to_be='목표')
        self.mutate(path,tail='/assign',assignee_id=self.worker,committed_due_at='2030-01-01T12:30+09:00')
        self.grant(path,self.cto,self.bo,self.tl)
        self.step(path,'TECH_REVIEW')
        self.patch(path,estimate_md=1,impact='가상 운영 영향',scope='가상 개선')
        self.step(path,'APPROVED','cto',403)
        self.approve(path,'DEV_APPROVAL')
        self.patch(path,scope='변경된 가상 개선')
        self.step(path,'APPROVED','cto',403)
        self.approve(path,'DEV_APPROVAL')
        self.step(path,'APPROVED','cto')
        self.step(path,'DEV_WAITING')
        self.step(path,'DEVELOPING','worker')
        for review in range(2):
            self.patch(path,'worker',result_summary='처리 완료',test_result='가상 테스트 통과')
            self.step(path,'DEV_DONE','worker')
            self.patch(path,'lead',technical_verification='확인')
            self.step(path,'UAT','lead')
            self.approve(path,'DEPLOYMENT',expected=409)
            self.assertFalse(self.call('GET','/approvals/pending','cto')[1]['items'])
            self.mutate(path,'worker',method='PATCH',expected=409,details={'deployment_result':'승인 전 반영'})
            self.approve(path,'UAT','bo')
            self.approve(path,'DEPLOYMENT')
            if review==0:
                self.step(path,'DEVELOPING','bo')
        self.patch(path,'worker',deployment_result='가상 배포 성공')
        self.step(path,'DEPLOYED','worker')
        self.patch(path,'lead',stability_check='가상 운영 정상')
        self.mutate(path,'worker','/complete')
        self.mutate(path,tail='/confirm')

    def test_data_separation_and_allowed_workflow(self):
        path = self.create('DATA',operation_kind='UPDATE',purpose='가상 목적',target_scope='가상 범위',environment='시험',
                           requested_fields=['sample_id'],recipient='가상 기관',authority_reference='가상 근거',verification_criteria='가상 기준')
        self.grant(path,self.cto,self.bo)
        self.mutate(path,tail='/assign',assignee_id=self.cto,verifier_id=self.bo)
        self.step(path,'ACCESS_REVIEW')
        self.patch(path,scope='가상 범위',privacy_review='검토 완료',rollback_plan='가상 복구 계획')
        self.approve(path,'DATA_APPROVAL',expected=403)
        self.mutate(path,tail='/assign',assignee_id=self.worker,approver_id=self.cto)
        self.approve(path,'DATA_APPROVAL')
        self.step(path,'APPROVED','cto')
        self.patch(path,'worker',processing_plan='가상 처리 계획')
        self.step(path,'DATA_PROCESSING','worker')
        self.patch(path,'worker',actual_scope='가상 2건',processed_count=2)
        self.mutate(path,'worker','/complete',expected=422)
        self.patch(path,'bo',verification_result='가상 검증 완료')
        self.mutate(path,'bo','/complete',expected=403)
        self.mutate(path,'worker','/complete')
        self.mutate(path,tail='/confirm')
        self.assertEqual(self.call('GET',path,'admin')[0],404)

    def test_uat_rejection_is_terminal_and_attributed_to_the_approver(self):
        path = self.create('DEV')
        self.mutate(path,tail='/assign',assignee_id=self.worker,approver_id=self.cto,
                    verifier_id=self.bo,committed_due_at='2030-01-01T12:30+09:00')
        self.step(path,'TECH_REVIEW')
        self.patch(path,estimate_md=1,impact='가상 영향',scope='가상 범위')
        self.approve(path,'DEV_APPROVAL',advance=True)
        self.step(path,'DEV_WAITING')
        self.step(path,'DEVELOPING','worker')
        self.patch(path,'worker',test_result='테스트 통과',result_summary='처리 결과')
        self.step(path,'DEV_DONE','worker')
        self.patch(path,technical_verification='확인 완료')
        self.step(path,'UAT')
        self.approve(path,'UAT','bo',decision='REJECT')
        result = self.call('GET',path,'pm')[1]
        self.assertEqual(result['lifecycle'],'REJECTED')
        self.assertEqual(result['approval_status']['approval']['actor_name'],'bo')
        self.assertFalse(result['transitions'])
        self.assertEqual(result['approval_status']['approval']['status'],'REJECTED')
        self.step(path,'DEVELOPING','bo',expected=403)
        self.approve(path,'DEPLOYMENT',expected=403)

    def test_idempotency_file_disabled_and_mail_fallback(self):
        body = {'type':'CS','title':'같은 요청','description':'가상 내용','service_id':self.service,'contact_channel':'이메일'}
        first = self.call('POST','/requests','pm',body,key='same')
        self.assertEqual(first,self.call('POST','/requests','pm',body,key='same'))
        self.assertEqual(self.call('POST','/requests','pm',body|{'title':'다른 요청'},key='same')[0],409)
        self.assertEqual(self.call('POST','/requests/'+first[1]['id']+'/attachments','pm',file=('test.txt',b'test'))[0],403)
        self.assertEqual(self.call('POST','/auth/password/forgot',payload={'email':'pm@example.test'})[0],200)
        from unittest.mock import patch
        with patch.dict(os.environ,{'SMTP_HOST':''}), closing(store.connect()) as db:
            process_mail(db)
        job = self.call('GET','/admin/account-delivery','admin')[1]['items'][0]
        self.assertEqual(job['status'],'FAILED')
        status,result = self.call('POST','/admin/account-delivery/'+job['id']+'/manual','admin',{})
        self.assertEqual(status,200,result)
        self.assertIn('/reset-password#token=',result['link'])

    def test_xlsx_preview_and_formula_rejection(self):
        import zipfile
        from xml.sax.saxutils import escape

        def workbook(formula=False):
            rows = [
                ['employee_no','email','name','department_code','roles'],
                ['X100','xlsx@example.test','가상 사용자','OPS','REQUESTER'],
            ]
            content = []
            for number, row in enumerate(rows,1):
                cells=[]
                for col,value in zip('ABCDE',row,strict=True):
                    ref=f'{col}{number}'
                    if formula and ref=='C2':
                        cells.append(f'<c r="{ref}"><f>1+1</f><v>2</v></c>')
                    else:
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
                content.append(f'<row r="{number}">'+''.join(cells)+'</row>')
            output = io.BytesIO()
            with zipfile.ZipFile(output,'w') as file:
                file.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(content)+'</sheetData></worksheet>')
            return output.getvalue()

        route = '/admin/user-imports/preview'
        self.assertEqual(self.call('POST',route,'admin',file=('empty.xlsx',workbook(True)))[0],422)
        status,result = self.call('POST',route,'admin',file=('users.xlsx',workbook()))
        self.assertEqual(status,200,result)
        self.assertTrue(result['id'])

    def test_backup_restore_and_migration(self):
        import sqlite3
        import subprocess
        import sys

        path = self.create('CS')
        saved = Path(self.temp.name)/'backup.sqlite3'
        subprocess.run([sys.executable,'-m','backend','backup',str(saved)],
                       env=dict(os.environ,DATABASE_PATH=str(store.DATABASE)),check=True)
        with closing(sqlite3.connect(saved)) as check:
            self.assertEqual(check.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertFalse(check.execute('PRAGMA foreign_key_check').fetchall())
        store.DATABASE = saved
        store.migrate()
        self.assertEqual(self.call('GET',path,'pm')[0],200)
        self.assertEqual(self.call('GET',path,'other')[0],404)

    def test_file_allowlist_scan_and_download_acl(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        path = self.create('CS')
        route = path+'/attachments'
        env = {'FILE_UPLOAD_ENABLED':'1','CLAMSCAN_PATH':'scanner-test-double'}
        with patch.dict(os.environ,env),patch('backend.requests.subprocess.run') as scanner:
            self.assertEqual(self.call('POST',route,'pm',file=('../evidence.txt',b'proof'))[0],422)
            self.assertEqual(self.call('POST',route,'pm',file=('fake.pdf',b'plain text'))[0],422)
            scanner.assert_not_called()
            scanner.return_value = SimpleNamespace(returncode=1)
            self.assertEqual(self.call('POST',route,'pm',file=('sample.txt',b'proof'))[0],422)
            self.assertEqual(self.call('GET',route,'pm')[1]['total'],0)
            scanner.return_value = SimpleNamespace(returncode=0)
            status,result = self.call('POST',route,'pm',file=('sample.txt',b'proof'))
            self.assertEqual(status,200,result)
            download = route+'/'+result['id']+'/download'
            self.assertEqual(self.call('GET',download,'other')[0],404)
            self.assertEqual(self.call('GET',download,'pm'),(200,b'proof'))

    def test_seven_type_forms_and_draft_validation(self):
        schemas = self.call('GET','/request-types','pm')[1]['items']
        codes = ['NEW','ENH','BUG','DAT','AI','INF','SEC']
        self.assertEqual([item['code'] for item in schemas if not item['legacy']],[*codes,'CS'])
        sample = {'operation_kind':'EXTRACT','requested_fields':['sample_id'],'ai_component':'AGENT',
                  'security_category':'ACCESS'}
        for schema in schemas:
            code = schema['code']
            if code not in codes:
                continue
            with self.subTest(code=code):
                details = {field['key']:sample.get(field['key'],'가상 입력') for field in schema['fields'] if field['required']}
                body = {'type':code,'title':'가상 요청','description':'설명','contact_channel':'이메일','service_id':self.service}
                self.assertEqual(self.call('POST','/requests','pm',body)[0],422)
                status,draft = self.call('POST','/requests','pm',body|{'draft':True})
                self.assertEqual(status,200,draft)
                route = '/requests/'+draft['id']
                self.mutate(route,tail='/submit',expected=422)
                self.patch(route,**details)
                self.mutate(route,tail='/submit')
                row = self.call('GET',route,'pm')[1]
                self.assertEqual(row['type'],code)
                self.assertEqual(row['workflow_type'],'DATA' if code=='DAT' else 'DEV')
                self.assertEqual(self.call('GET','/requests?type='+code,'pm')[1]['total'],1)
                self.assertEqual(self.call('GET','/dashboard/summary','pm')[1]['types'][code],1)
                if code=='DAT':
                    self.mutate(route,method='PATCH',expected=422,details={'date_from':'2030-01-02','date_to':'2030-01-01'})
                    self.mutate(route,method='PATCH',expected=422,details={'operation_kind':'UPDATE'})
                    self.patch(route,operation_kind='UPDATE',rollback_plan='가상 백업 및 복구')
                    self.assertEqual(self.call('GET',route,'pm')[1]['risk'],'HIGH')
                elif code=='SEC':
                    self.assertEqual((row['classification'],row['risk']),('RESTRICTED','HIGH'))
        self.assertEqual(self.call('POST','/requests','pm',{'type':'AI','draft':True,'details':{'reproduction':'다른 유형 필드'}})[0],422)

    def test_approval_status_simulation_for_all_seven_types(self):
        from unittest.mock import patch

        requester = self.seed('requester',['REQUESTER'])
        self.assertEqual(self.call('PATCH','/admin/users/'+requester,'admin',{'department_id':self.department})[0],200)
        self.assertEqual(self.call('PUT','/admin/users/'+self.pm+'/departments','admin',{'department_ids':[self.department]})[0],200)
        schemas = {item['code']:item for item in self.call('GET','/request-types','requester')[1]['items']}
        values = {'operation_kind':'UPDATE','requested_fields':['sample_id'],'rollback_plan':'시험 백업과 복구',
                  'ai_component':'AGENT','security_category':'ACCESS'}
        submitted_at = '2026-12-10T01:11:00+00:00'
        approved_at = '2026-12-10T01:30:00+00:00'
        reapproved_at = '2026-12-10T04:45:00+00:00'
        processed_at = '2026-12-10T05:00:00+00:00'
        confirmed_at = '2026-12-10T05:15:00+00:00'
        codes = ('NEW','ENH','BUG','DAT','AI','INF','SEC')
        request_ids = []
        with patch.dict(os.environ,{'CSR_INTAKE_USER_ID':self.pm}), patch('backend.requests.utc') as clock:
            for code in codes:
                with self.subTest(code=code):
                    family = schemas[code]['workflow_type']
                    details = {field['key']:values.get(field['key'],'가상 입력') for field in schemas[code]['fields']
                               if field['required'] or field['required_when']}
                    draft = code=='ENH'
                    clock.return_value = '2026-12-10T01:00:00+00:00' if draft else submitted_at
                    status,created = self.call('POST','/requests','requester',{
                        'type':code,'title':'시뮬레이션 '+code,'description':'가상 요청','contact_channel':'이메일',
                        'service_id':self.service,'details':details,'draft':draft
                    })
                    self.assertEqual(status,200,created)
                    identifier = created['id']
                    route = '/requests/'+identifier
                    request_ids.append(identifier)
                    if draft:
                        self.assertIsNone(self.call('GET',route,'requester')[1]['approval_status']['request']['occurred_at'])
                        clock.return_value = submitted_at
                        self.mutate(route,'requester','/submit')
                    self.mutate(route,'requester','/confirm',expected=409)
                    self.assertTrue(self.call('GET',route,'requester')[1]['can_edit_description'])
                    self.mutate(route,'requester',method='PATCH',title='제목 변경 요청',expected=403)
                    self.mutate(route,'requester',method='PATCH',description='수정한 요청 내용')
                    self.grant(route,self.pm,self.tl)
                    self.mutate(route,method='PATCH',description='권한 없는 변경',expected=403)
                    self.mutate(route,tail='/assign',assignee_id=self.worker,approver_id=self.cto,
                                verifier_id=self.bo,committed_due_at='2026-12-11T18:00+09:00')
                    clock.return_value = approved_at
                    gate = 'DATA_APPROVAL' if family=='DATA' else 'DEV_APPROVAL'
                    if family=='DATA':
                        self.step(route,'ACCESS_REVIEW')
                        self.patch(route,scope='가상 범위',privacy_review='검토 완료')
                    else:
                        self.step(route,'TECH_REVIEW')
                        self.patch(route,estimate_md=1,impact='가상 영향',scope='가상 범위')
                    self.approve(route,gate,advance=True)
                    approved_request = self.call('GET',route,'requester')[1]
                    self.assertFalse(approved_request['can_edit_description'])
                    self.mutate(route,'requester',method='PATCH',description='결재 후 변경',expected=409)
                    approval_status = approved_request['approval_status']
                    self.assertEqual(approval_status['approval'],
                                     {'status':'APPROVED','actor_name':'cto','occurred_at':approved_at})
                    self.assertIsNone(approval_status['processing']['occurred_at'])
                    clock.return_value = '2026-12-10T04:00:00+00:00'
                    if family=='DATA':
                        self.patch(route,'worker',processing_plan='가상 처리 계획')
                        self.step(route,'DATA_PROCESSING','worker')
                        self.mutate(route,'pm',method='PATCH',details={'processed_count':2,'actual_scope':'2건'},expected=403)
                        clock.return_value = '2026-12-10T04:30:00+00:00'
                        self.patch(route,'worker',processed_count=2,actual_scope='실제 처리 2건')
                        self.patch(route,'bo',verification_result='1차 검증')
                        self.step(route,'ACCESS_REVIEW','lead')
                        clock.return_value = reapproved_at
                        self.approve(route,gate,advance=True)
                        self.step(route,'DATA_PROCESSING','worker')
                        self.assertIsNone(self.call('GET',route,'requester')[1]['approval_status']['processing']['occurred_at'])
                        self.mutate(route,'worker','/complete',expected=422)
                        clock.return_value = processed_at
                        self.patch(route,'worker',processed_count=2,actual_scope='재처리 2건')
                        self.patch(route,'bo',verification_result='2차 검증')
                    else:
                        self.step(route,'DEV_WAITING')
                        self.step(route,'DEVELOPING','worker')
                        self.patch(route,'worker',test_result='가상 테스트 통과',result_summary='처리 결과')
                        self.step(route,'DEV_DONE','worker')
                        self.patch(route,'lead',technical_verification='기술 확인')
                        self.step(route,'UAT','lead')
                        self.approve(route,'UAT','bo')
                        self.approve(route,'DEPLOYMENT')
                        clock.return_value = processed_at
                        self.patch(route,'worker',deployment_result='운영 반영 증빙')
                        self.step(route,'DEPLOYED','worker')
                        self.patch(route,'lead',stability_check='반영 후 정상')
                    self.step(route,'CLOSED','lead',expected=409)
                    self.mutate(route,'requester','/confirm',expected=409)
                    self.assertTrue(self.call('GET',route,'worker')[1]['can_complete'])
                    self.mutate(route,'worker','/complete')
                    self.mutate(route,'worker','/complete',expected=409)
                    pending_request = self.call('GET',route,'requester')[1]
                    self.assertNotEqual(pending_request['status'],'CLOSED')
                    self.assertIsNone(pending_request['closed_at'])
                    self.assertEqual(pending_request['processing_completed_at'],processed_at)
                    pending = pending_request['approval_status']
                    self.assertEqual(pending['confirmation']['status'],'READY')
                    self.assertTrue(pending['can_confirm'])
                    self.assertFalse(self.call('GET',route,'worker')[1]['approval_status']['can_confirm'])
                    self.mutate(route,'worker','/confirm',expected=403)
                    clock.return_value = confirmed_at
                    self.mutate(route,'requester','/confirm')
                    self.mutate(route,'requester','/confirm',expected=409)
                    snapshot = self.call('GET',route,'requester')[1]['approval_status']
                    self.assertFalse(snapshot['can_confirm'])
                    self.assertEqual(snapshot['request'],{'status':'REQUESTED','actor_name':'requester','occurred_at':submitted_at})
                    self.assertEqual(snapshot['approval']['occurred_at'],reapproved_at if family=='DATA' else approved_at)
                    self.assertEqual(snapshot['processing'],{'status':'PROCESSED','actor_name':'worker','occurred_at':processed_at})
                    self.assertEqual(snapshot['confirmation'],{'status':'CONFIRMED','actor_name':'requester','occurred_at':confirmed_at})

        logs = self.call('GET','/admin/audit-logs?scope=csr','admin')[1]['items']
        self.assertEqual(sum(item['action']=='REQUEST_FINAL_CONFIRMED' for item in logs),7)
        # Read through a new SQLite connection after all API transactions committed.
        with closing(store.connect()) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM requests WHERE status='CLOSED'").fetchone()[0],7)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approvals WHERE decision='APPROVE' AND invalidated_at IS NULL").fetchone()[0],19)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit WHERE action='REQUEST_FINAL_CONFIRMED'").fetchone()[0],7)
            for identifier,code in zip(request_ids,codes,strict=True):
                result = db.execute('SELECT requester_id,work_type,closed_at,details FROM requests WHERE id=?',(identifier,)).fetchone()
                self.assertEqual((result['requester_id'],result['work_type'],result['closed_at']),(requester,code,confirmed_at))
                evidence = 'actual_scope' if code=='DAT' else 'deployment_result'
                self.assertEqual(json.loads(result['details'])[evidence],'재처리 2건' if code=='DAT' else '운영 반영 증빙')
                gate = 'DATA_APPROVAL' if code=='DAT' else 'DEV_APPROVAL'
                approval = db.execute("""SELECT approver_id,decided_at FROM approvals
                    WHERE request_id=? AND gate=? AND decision='APPROVE' AND invalidated_at IS NULL""",
                    (identifier,gate)).fetchone()
                self.assertEqual(tuple(approval),(self.cto,reapproved_at if code=='DAT' else approved_at))
                entry = db.execute("SELECT actor_id,occurred_at FROM events WHERE request_id=? AND event_type='FINAL_CONFIRMED'",
                                   (identifier,)).fetchone()
                self.assertEqual(tuple(entry),(requester,confirmed_at))
                entry = db.execute("""SELECT actor_id,occurred_at FROM events WHERE request_id=?
                    AND event_type='PROCESSING_COMPLETED'""",(identifier,)).fetchone()
                self.assertEqual(tuple(entry),(self.worker,processed_at))

    def test_approval_queue_with_slack_retry_and_sensitive_payload(self):
        from unittest.mock import patch

        route = self.create('SEC',security_category='ACCESS',security_asset='가상 제한 자산',
                            security_risk='가상 위험',security_response='가상 조치',verification_criteria='가상 검증')
        self.mutate(route,tail='/assign',assignee_id=self.worker,approver_id=self.cto,verifier_id=self.bo)
        self.step(route,'TECH_REVIEW')
        self.assertEqual(self.call('GET','/approvals/pending','cto')[1]['total'],0)
        self.patch(route,estimate_md=1,impact='제한 영향',scope='제한 범위')
        self.assertEqual(self.call('GET','/approvals/pending','cto')[1]['total'],1)
        self.assertEqual(self.call('GET','/approvals/pending','admin')[1]['total'],0)
        incoming = self.call('GET','/notifications','cto')[1]['items']
        self.assertEqual(sum(item['safe_message']=='검토할 결재가 도착했습니다.' for item in incoming),1)
        self.assertEqual(self.call('GET','/admin/slack-delivery','cto')[0],403)
        webhook = 'https://hooks.slack.com/services/test/team/secret'
        outcomes = [('HTTP_429',True,90),('HTTP_403',False,0),(None,False,0),(None,False,0)]
        with (
            patch.dict(os.environ,{'SLACK_WEBHOOK_URL':webhook}),
            closing(store.connect()) as db,
            patch('backend.slack.post_message',side_effect=outcomes) as send,
        ):
            process_slack(db)
            job = db.execute('SELECT * FROM slack_outbox').fetchone()
            self.assertEqual((job['status'],job['attempts']),('PENDING',1))
            self.assertGreaterEqual(job['next_attempt']-store.epoch(),89)
            process_slack(db)
            self.assertEqual(send.call_count,1)
            db.execute('UPDATE slack_outbox SET next_attempt=0')
            process_slack(db)
            self.assertEqual(db.execute('SELECT status FROM slack_outbox').fetchone()[0],'FAILED')
            self.assertEqual(self.call('POST','/admin/slack-delivery/'+job['id']+'/retry','admin',{})[0],200)
            process_slack(db)
            current = self.call('GET',route,'cto')[1]
            decision = {'gate':'DEV_APPROVAL','decision':'APPROVE','advance':True,'reason':'제한 결재 사유',
                        'scope_version':current['scope_version'],'expected_version':current['version']}
            first = self.call('POST',route+'/approvals','cto',decision,key='test-decision')
            self.assertEqual(first[0],200,first)
            self.assertEqual(first,self.call('POST',route+'/approvals','cto',decision,key='test-decision'))
            self.assertEqual(self.call('GET',route,'cto')[1]['status'],'APPROVED')
            self.assertEqual(self.call('GET','/approvals/decided','cto')[1]['total'],1)
            process_slack(db)
            jobs = self.call('GET','/admin/slack-delivery','admin')[1]['items']
            self.assertEqual([(item['kind'],item['status']) for item in jobs],[('APPROVE','SENT'),('REQUESTED','SENT')])
            for call in send.call_args_list:
                message = store.encode(call.args[1])
                for private_text in (route,'CSR-', '가상 제한 자산','제한 결재 사유','개발 승인'):
                    self.assertNotIn(private_text,message)
            self.assertNotIn(webhook,store.encode(jobs))

    def test_rejected_gate_cancels_stale_slack_request(self):
        from unittest.mock import patch

        route = self.create('DEV')
        self.mutate(route,tail='/assign',assignee_id=self.worker)
        self.grant(route,self.cto)
        self.step(route,'TECH_REVIEW')
        self.patch(route,estimate_md=2,impact='가상 영향',scope='가상 범위')
        self.mutate(route,tail='/lifecycle',lifecycle='REJECTED',reason='권한 없는 반려',expected=422)
        self.approve(route,'DEV_APPROVAL',decision='REJECT')
        rejected = self.call('GET',route,'pm')[1]
        self.assertEqual(rejected['lifecycle'],'REJECTED')
        self.assertIsNotNone(rejected['closed_at'])
        self.assertEqual(rejected['approval_status']['approval']['status'],'REJECTED')
        self.assertFalse(rejected['approval_status']['can_confirm'])
        self.mutate(route,method='PATCH',description='반려 후 수정',expected=403)
        self.mutate(route,tail='/confirm',expected=409)
        with (
            patch.dict(os.environ,{'SLACK_WEBHOOK_URL':'https://hooks.slack.com/services/test/team/secret'}),
            closing(store.connect()) as db,
            patch('backend.slack.post_message',return_value=(None,False,0)) as send,
        ):
            process_slack(db)
            send.assert_not_called()
            process_slack(db)
            self.assertIn('반려',send.call_args.args[1]['text'])
            self.assertIn('CSR-',send.call_args.args[1]['text'])
            self.assertEqual(db.execute("SELECT status FROM slack_outbox WHERE kind='REQUESTED'").fetchone()[0],'CANCELLED')

    def test_upgrade_from_v2_preserves_workflow_and_existing_references(self):
        import shutil
        from unittest.mock import patch

        database = Path(self.temp.name)/'v2.sqlite3'
        migration_dir = Path(self.temp.name)/'migrations'
        migration_dir.mkdir()
        for version in ('001','002'):
            shutil.copy(Path(store.__file__).with_name('migrations')/(version+'.sql'),migration_dir)
        with patch.object(store,'DATABASE',database), patch.object(store,'__file__',str(migration_dir.parent/'store.py')):
            store.migrate()
            with closing(store.connect()) as db:
                uid,identifier = store.new_id(),store.new_id()
                db.execute("INSERT INTO users VALUES(?,?,NULL,?,NULL,?,'ACTIVE',NULL)",
                           (uid,'legacy@example.test','legacy','["REQUESTER"]'))
                db.execute("""INSERT INTO requests(id,request_no,type,status,lifecycle,requester_id,classification,risk,title,
                           description,contact_channel,priority,details,created_at)
                           VALUES(?,?,'DEV','UAT','ACTIVE',?,'INTERNAL','LOW','기존 요청','','','P3','{}',?)""",
                           (identifier,'CSR-2025-00001',uid,store.utc()))
                db.execute("INSERT INTO approvals VALUES(?,?,'UAT',1,?,'APPROVE','기존 승인',?,NULL)",
                           (store.new_id(),identifier,uid,store.utc()))
        with patch.object(store,'DATABASE',database):
            store.migrate()
            store.migrate()
            with closing(store.connect()) as db:
                row = db.execute('SELECT * FROM requests WHERE id=?',(identifier,)).fetchone()
                self.assertEqual((row['type'],row['work_type'],row['status']),('DEV',None,'UAT'))
                self.assertEqual(db.execute('SELECT reason FROM approvals').fetchone()[0],'기존 승인')
                self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_external_ledger_preview_commit_and_source_history(self):
        from backend.common import Error
        from backend.legacy_import import import_ledger

        manifest = Path(self.temp.name)/'legacy.json'
        original = {'reference':'OLD-001','source_status':'이전 종료','requester_email':'pm@example.test',
                    'type':'BUG','title':'가상 이력','description':'가상 내용','service_code':'APP',
                    'created_at':'2025-01-01T09:00:00+09:00','closed_at':'2025-01-02T18:00:00+09:00',
                    'history':[{'at':'2025-01-02T18:00:00+09:00','summary':'원본 처리 기록'}]}
        draft = original | {'reference':'OLD-002','source_status':'이전 처리 중','closed_at':None}
        manifest.write_text(store.encode({'source':'test-ledger','records':[original,draft]}),encoding='utf-8')
        with closing(store.connect()) as db:
            self.assertEqual(import_ledger(db,manifest,'admin@example.test',False),(2,0))
            self.assertEqual(db.execute('SELECT count(*) FROM legacy_records').fetchone()[0],0)
            self.assertEqual(import_ledger(db,manifest,'admin@example.test',True),(2,0))
            self.assertEqual(import_ledger(db,manifest,'admin@example.test',True),(0,2))
            self.assertFalse(db.execute('SELECT 1 FROM approvals').fetchall())
            self.assertFalse(db.execute('SELECT 1 FROM slack_outbox').fetchall())
            records = dict(db.execute('SELECT reference,request_id FROM legacy_records'))
            manifest.write_text(store.encode({'source':'test-ledger','records':[
                draft|{'reference':'OLD-003'},original|{'title':'변경된 원본'}
            ]}),encoding='utf-8')
            with self.assertRaises(Error):
                import_ledger(db,manifest,'admin@example.test',True)
            self.assertEqual(db.execute('SELECT count(*) FROM legacy_records').fetchone()[0],2)
        route = '/requests/'+records['OLD-001']
        row = self.call('GET',route,'pm')[1]
        self.assertEqual((row['status'],row['classification']),('CLOSED','RESTRICTED'))
        self.assertEqual(row['legacy']['history'][0]['summary'],'원본 처리 기록')
        self.assertEqual(self.call('GET',route,'admin')[0],404)
        row = self.call('GET','/requests/'+records['OLD-002'],'pm')[1]
        self.assertEqual(row['lifecycle'],'DRAFT')

    def test_slack_transport_only_uses_approved_endpoint_and_parses_response(self):
        from unittest.mock import patch
        from backend.slack import post_message, webhook_target

        with patch.dict(os.environ,{'SLACK_WEBHOOK_URL':'https://hooks.slack.com@example.test/services/a/b/c'}):
            self.assertIsNone(webhook_target())
        with patch.dict(os.environ,{'SLACK_WEBHOOK_URL':'https://hooks.slack.com/services/team/bot/token'}):
            target = webhook_target()
        with patch('backend.slack.http.client.HTTPSConnection') as transport:
            client = transport.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.getheader.return_value = ''
            response.read.return_value = b'ok'
            self.assertEqual(post_message(target,{'text':'가상 알림'}),(None,False,0))
            transport.assert_called_with('hooks.slack.com',timeout=10)
            self.assertEqual(client.request.call_args.args,('POST','/services/team/bot/token'))
            self.assertEqual(json.loads(client.request.call_args.kwargs['body']),{'text':'가상 알림'})
            response.status = 429
            response.getheader.return_value = '120'
            self.assertEqual(post_message(target,{'text':'가상 알림'}),('HTTP_429',True,120))
            response.status = 302
            self.assertEqual(post_message(target,{'text':'가상 알림'})[:2],('HTTP_302',False))
