UPDATE master SET active=0
WHERE kind='services' AND code='DEMO' AND name='테스트 서비스';

WITH defaults(id,code,name) AS (
  VALUES
    ('89fed2d8-ee03-4bb4-abbe-29cbeae7f185','MOSIM','모심'),
    ('38f56e66-41eb-44f0-bbf6-bce8bd77e517','RAVIS','라비스'),
    ('5613c144-ae82-4117-9a71-8eafc4f2c198','FAIRY','페어리'),
    ('a5a9364c-8acf-4c9a-ac90-22a650cd97c1','MASTER','마스터'),
    ('9d90ee6d-53a9-471c-bcfa-0f8476099b8b','RISE','라이즈'),
    ('1b274377-d785-4812-beb4-fb2d63aa80f8','ONBOARDING','온보딩')
)
INSERT INTO master(id,kind,code,name)
SELECT id,'services',code,name FROM defaults d
WHERE NOT EXISTS (
  SELECT 1 FROM master m WHERE m.kind='services' AND (m.code=d.code OR m.name=d.name)
);
