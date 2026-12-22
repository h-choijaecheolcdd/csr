# Roles, evidence fields and approval gates for each transition.
RULES = {
    'CS': {
        ('RECEIVED', 'CHECKING'): ('CS_AGENT PM', '', 'CS_APPROVAL'),
        ('CHECKING', 'ANSWERED'): ('CS_AGENT', 'answer delivery_method', ''),
        ('ANSWERED', 'CHECKING'): ('CS_AGENT PM', '', ''),
    },
    'DEV': {
        ('RECEIVED', 'TECH_REVIEW'): ('PM TECH_LEAD', '', ''),
        ('TECH_REVIEW', 'APPROVED'): ('CTO', 'estimate_md impact scope', 'DEV_APPROVAL'),
        ('APPROVED', 'DEV_WAITING'): ('PM TECH_LEAD', '', ''),
        ('DEV_WAITING', 'DEVELOPING'): ('DEVELOPER TECH_LEAD', '', ''),
        ('DEVELOPING', 'DEV_DONE'): ('DEVELOPER', 'result_summary test_result', ''),
        ('DEV_DONE', 'UAT'): ('TECH_LEAD PM', 'technical_verification', ''),
        ('UAT', 'DEPLOYED'): ('DEVELOPER TECH_LEAD', 'deployment_result', 'UAT DEPLOYMENT'),
        ('UAT', 'DEVELOPING'): ('BO TECH_LEAD', '', ''),
    },
    'DATA': {
        ('RECEIVED', 'ACCESS_REVIEW'): ('PM TECH_LEAD', 'purpose environment target_scope', ''),
        ('ACCESS_REVIEW', 'APPROVED'): ('CTO', 'authority_reference scope privacy_review', 'DATA_APPROVAL'),
        ('APPROVED', 'DATA_PROCESSING'): ('DEVELOPER', 'processing_plan', 'DATA_APPROVAL'),
        ('DATA_PROCESSING', 'ACCESS_REVIEW'): ('TECH_LEAD', '', ''),
    },
}
GATES = {
    'CS_APPROVAL': ('CS','RECEIVED','CTO',''),
    'DEV_APPROVAL': ('DEV','TECH_REVIEW','CTO','estimate_md impact scope'),
    'UAT': ('DEV','UAT','BO',''),
    'DEPLOYMENT': ('DEV','UAT','CTO',''),
    'DATA_APPROVAL': ('DATA','ACCESS_REVIEW','CTO','authority_reference scope privacy_review'),
}
INITIAL_GATES = {'CS':'CS_APPROVAL','DEV':'DEV_APPROVAL','DATA':'DATA_APPROVAL'}
COMPLETION = {
    'CS': ('ANSWERED','CS_AGENT','delivery_confirmed result_summary'),
    'DEV': ('DEPLOYED','DEVELOPER','stability_check result_summary'),
    'DATA': ('DATA_PROCESSING','DEVELOPER','processed_count actual_scope verification_result'),
}
DETAILS = {
    'CS': 'inquiry_context desired_answer answer delivery_method delivery_confirmed result_summary',
    'DEV': 'as_is to_be reproduction acceptance_criteria estimate_md impact scope test_result deployment_result technical_verification stability_check result_summary',
    'DATA': 'operation_kind purpose environment date_from date_to target_scope requested_fields recipient authority_reference verification_criteria rollback_plan scope privacy_review processing_plan processed_count actual_scope verification_result delivery_reference disposal_reference',
}
