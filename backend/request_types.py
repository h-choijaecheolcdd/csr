from datetime import date

from .common import require


# Field labels and required status are shared by the API and the registration UI.
TYPES = {
    'NEW': ('신규 개발', 'DEV', {
        'acceptance_criteria': '인수 기준',
    }, 'acceptance_criteria'),
    'ENH': ('기능 개선', 'DEV', {
        'as_is': '현재 기능 및 불편 사항',
        'to_be': '개선 후 동작',
        'affected_features': '영향 화면 및 기존 기능',
        'acceptance_criteria': '인수 기준',
    }, 'as_is to_be affected_features acceptance_criteria'),
    'BUG': ('결함 수정', 'DEV', {
        'bug_environment': '발생 환경 및 버전',
        'actual_behavior': '오류 증상',
        'expected_behavior': '정상 동작',
        'reproduction': '재현 절차 또는 발생 조건',
        'frequency': '발생 빈도',
        'error_reference': '오류 증빙 위치',
    }, 'bug_environment actual_behavior expected_behavior reproduction'),
    'DAT': ('데이터 처리', 'DATA', {
        'operation_kind': '처리 구분',
        'purpose': '처리 목적',
        'environment': '대상 환경',
        'target_scope': '대상 데이터 및 범위',
        'requested_fields': '요청 필드 (쉼표 구분)',
        'date_from': '조회 시작일',
        'date_to': '조회 종료일',
        'recipient': '제공 대상',
        'authority_reference': '권한 근거',
        'verification_criteria': '검증 기준',
        'rollback_plan': '백업 및 복구 계획',
    }, 'operation_kind purpose environment target_scope requested_fields recipient authority_reference verification_criteria'),
    'AI': ('AI 개발', 'DEV', {
        'ai_component': '대상 구성요소',
        'ai_asset': 'Agent·Workflow·RAG·모델 이름 및 버전',
        'to_be': '목표 동작',
        'evaluation_criteria': '평가 방법 및 통과 기준',
        'dataset_reference': '평가 데이터 참조',
    }, 'ai_component ai_asset to_be evaluation_criteria'),
    'INF': ('인프라', 'DEV', {
        'infrastructure_target': '대상 서버·네트워크·클라우드 리소스',
        'infrastructure_environment': '대상 환경',
        'to_be': '변경 내용',
        'outage_impact': '서비스 중단 및 영향 범위',
        'maintenance_window': '희망 작업 시간',
        'rollback_plan': '복구 계획',
    }, 'infrastructure_target infrastructure_environment to_be outage_impact rollback_plan'),
    'SEC': ('보안', 'DEV', {
        'security_category': '보안 요청 분류',
        'security_asset': '영향 자산 및 범위',
        'security_risk': '위험 및 업무 영향',
        'security_response': '요청 조치',
        'verification_criteria': '조치 검증 기준',
        'evidence_reference': '제한 자료 보관 위치',
    }, 'security_category security_asset security_risk security_response verification_criteria'),
    'CS': ('단순 문의', 'CS', {
        'inquiry_context': '현재 상황',
        'desired_answer': '희망 답변',
    }, ''),
    'DEV': ('개발 요청 (기존)', 'DEV', {
        'as_is': '현재 상태',
        'to_be': '목표 상태',
        'reproduction': '재현 절차',
        'acceptance_criteria': '인수 조건',
    }, ''),
}

TYPES['DATA'] = ('운영 데이터 요청 (기존)', 'DATA',
                 {key:label for key,label in TYPES['DAT'][2].items() if key!='rollback_plan'}, TYPES['DAT'][3])
LEGACY = {'DEV','DATA'}
CHOICES = {
    'operation_kind': {'EXTRACT':'추출', 'UPDATE':'변경'},
    'ai_component': {'AGENT':'Agent', 'WORKFLOW':'Workflow', 'RAG':'RAG', 'MODEL':'모델', 'OTHER':'기타'},
    'security_category': {'VULNERABILITY':'취약점 조치', 'ACCESS':'접근제어', 'PRIVACY':'개인정보보호', 'OTHER':'기타'},
}
SHORT_FIELDS = {'operation_kind','ai_component','security_category','ai_asset','bug_environment','frequency',
                'infrastructure_environment','maintenance_window','environment','requested_fields','recipient'}


def catalog():
    return [
        {'code':code,'label':label,'workflow_type':family,'legacy':code in LEGACY,
         'fields':[{'key':key,'label':field_label,'required':key in mandatory.split(),
                    'required_when':{'operation_kind':'UPDATE'} if code=='DAT' and key=='rollback_plan' else None,
                    'control':'date' if key in ('date_from','date_to') else 'text' if key in SHORT_FIELDS else 'textarea',
                    'choices':CHOICES.get(key)} for key,field_label in fields.items()]}
        for code,(label,family,fields,mandatory) in TYPES.items()
    ]


def public_type(row):
    return row['work_type'] or row['type']


def validate_values(kind, details):
    fields = TYPES[kind][2]
    for key in fields.keys() & CHOICES.keys() & details.keys():
        value = details[key]
        require(not value or value in CHOICES[key], f'{fields[key]} 항목을 확인하세요.')
    if kind!='DAT':
        return
    dates = {}
    for key in ('date_from','date_to'):
        if details.get(key):
            value = details[key]
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                parsed = None
            require(parsed and parsed.isoformat()==value, f'{fields[key]}을 확인하세요.')
            dates[key] = parsed
    require(len(dates)<2 or dates['date_from']<=dates['date_to'],'조회 종료일은 시작일 이후여야 합니다.')
