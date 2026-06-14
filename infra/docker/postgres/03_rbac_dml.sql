-- ============================================================
-- RBAC Seed Data — DML
-- Enterprise AI Platform
-- All PKs/FKs derived deterministically via uuid_generate_v5(uuid_ns_dns(), <natural_key>)
-- ============================================================

-- Users  (shiva and krishnan are platform superusers)
INSERT INTO users (user_id, username, email, department, is_superuser) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'yashnshah.96@gmail.com'),  'yash',     'yashnshah.96@gmail.com',  'Legal',       FALSE),
  (uuid_generate_v5(uuid_ns_dns(), 'shivagoel9@gmail.com'),    'shiva',    'shivagoel9@gmail.com',    'Finance',     TRUE),
  (uuid_generate_v5(uuid_ns_dns(), 'kchathadi@gmail.com'),     'krishnan', 'kchathadi@gmail.com',     'Engineering', TRUE),
  (uuid_generate_v5(uuid_ns_dns(), 'vats.parul401@gmail.com'), 'parul',    'vats.parul401@gmail.com', 'HR',          FALSE),
  (uuid_generate_v5(uuid_ns_dns(), 'navneetdua9@gmail.com'),   'navneet',  'navneetdua9@gmail.com',   'IT',          FALSE);

-- Groups
INSERT INTO groups (group_id, group_name, description) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'engineering'), 'engineering', 'Engineering team'),
  (uuid_generate_v5(uuid_ns_dns(), 'finance'),     'finance',     'Finance team'),
  (uuid_generate_v5(uuid_ns_dns(), 'legal'),       'legal',       'Legal team'),
  (uuid_generate_v5(uuid_ns_dns(), 'hr'),          'hr',          'Human Resources team'),
  (uuid_generate_v5(uuid_ns_dns(), 'it'),          'it',          'IT / Platform team');

-- Group memberships
INSERT INTO user_group_memberships (user_id, group_id) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'yashnshah.96@gmail.com'),  uuid_generate_v5(uuid_ns_dns(), 'legal')),
  (uuid_generate_v5(uuid_ns_dns(), 'shivagoel9@gmail.com'),    uuid_generate_v5(uuid_ns_dns(), 'finance')),
  (uuid_generate_v5(uuid_ns_dns(), 'kchathadi@gmail.com'),     uuid_generate_v5(uuid_ns_dns(), 'engineering')),
  (uuid_generate_v5(uuid_ns_dns(), 'vats.parul401@gmail.com'), uuid_generate_v5(uuid_ns_dns(), 'hr')),
  (uuid_generate_v5(uuid_ns_dns(), 'navneetdua9@gmail.com'),   uuid_generate_v5(uuid_ns_dns(), 'it')),
  (uuid_generate_v5(uuid_ns_dns(), 'shivagoel9@gmail.com'),    uuid_generate_v5(uuid_ns_dns(), 'it')),  -- shiva cross-team
  (uuid_generate_v5(uuid_ns_dns(), 'kchathadi@gmail.com'),     uuid_generate_v5(uuid_ns_dns(), 'it'));  -- krishnan cross-team

-- Collections
INSERT INTO collections (collection_id, name, tags) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'Engineering Specs'), 'Engineering Specs', ARRAY['engineering','technical']),
  (uuid_generate_v5(uuid_ns_dns(), 'Financial Reports'), 'Financial Reports', ARRAY['finance','confidential']);

-- Documents (10)
INSERT INTO documents (doc_id, title, collection_id, department, tags) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'API Design Guide::Engineering Specs'),
    'API Design Guide',       uuid_generate_v5(uuid_ns_dns(), 'Engineering Specs'), 'Engineering', ARRAY['api','design']),

  (uuid_generate_v5(uuid_ns_dns(), 'System Architecture::Engineering Specs'),
    'System Architecture',    uuid_generate_v5(uuid_ns_dns(), 'Engineering Specs'), 'Engineering', ARRAY['architecture']),

  (uuid_generate_v5(uuid_ns_dns(), 'Security Hardening SOP::Engineering Specs'),
    'Security Hardening SOP', uuid_generate_v5(uuid_ns_dns(), 'Engineering Specs'), 'Engineering', ARRAY['security']),

  (uuid_generate_v5(uuid_ns_dns(), 'Q1 Budget Report::Financial Reports'),
    'Q1 Budget Report',       uuid_generate_v5(uuid_ns_dns(), 'Financial Reports'), 'Finance',     ARRAY['budget','q1']),

  (uuid_generate_v5(uuid_ns_dns(), 'Q2 Forecast::Financial Reports'),
    'Q2 Forecast',            uuid_generate_v5(uuid_ns_dns(), 'Financial Reports'), 'Finance',     ARRAY['budget','q2']),

  (uuid_generate_v5(uuid_ns_dns(), 'Vendor Contracts::none'),
    'Vendor Contracts',       NULL, 'Legal',       ARRAY['contracts','legal']),

  (uuid_generate_v5(uuid_ns_dns(), 'NDA Template::none'),
    'NDA Template',           NULL, 'Legal',       ARRAY['legal','template']),

  (uuid_generate_v5(uuid_ns_dns(), 'Employee Handbook::none'),
    'Employee Handbook',      NULL, 'HR',          ARRAY['hr','policy']),

  (uuid_generate_v5(uuid_ns_dns(), 'Compliance Checklist::none'),
    'Compliance Checklist',   NULL, 'Legal',       ARRAY['compliance']),

  (uuid_generate_v5(uuid_ns_dns(), 'Product Roadmap::none'),
    'Product Roadmap',        NULL, 'Engineering', ARRAY['roadmap','strategy']);

-- ============================================================
-- Access rules
-- ============================================================

-- engineering group → Engineering Specs collection (inherits all 3 docs inside)
INSERT INTO collection_access (collection_id, group_id) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'Engineering Specs'), uuid_generate_v5(uuid_ns_dns(), 'engineering'));

-- finance group → Financial Reports collection (inherits Q1 Budget Report + Q2 Forecast)
INSERT INTO collection_access (collection_id, group_id) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'Financial Reports'), uuid_generate_v5(uuid_ns_dns(), 'finance'));

-- legal group → specific legal documents (direct grants)
INSERT INTO document_access (doc_id, group_id) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'Vendor Contracts::none'),     uuid_generate_v5(uuid_ns_dns(), 'legal')),
  (uuid_generate_v5(uuid_ns_dns(), 'NDA Template::none'),         uuid_generate_v5(uuid_ns_dns(), 'legal')),
  (uuid_generate_v5(uuid_ns_dns(), 'Compliance Checklist::none'), uuid_generate_v5(uuid_ns_dns(), 'legal'));

-- yash (direct grant) → Product Roadmap (crosses dept — legal analyst needs strategy context)
INSERT INTO document_access (doc_id, user_id) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'Product Roadmap::none'),
   uuid_generate_v5(uuid_ns_dns(), 'yashnshah.96@gmail.com'));

-- Employee Handbook → all groups (company-wide policy document)
INSERT INTO document_access (doc_id, group_id) VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'Employee Handbook::none'), uuid_generate_v5(uuid_ns_dns(), 'engineering')),
  (uuid_generate_v5(uuid_ns_dns(), 'Employee Handbook::none'), uuid_generate_v5(uuid_ns_dns(), 'finance')),
  (uuid_generate_v5(uuid_ns_dns(), 'Employee Handbook::none'), uuid_generate_v5(uuid_ns_dns(), 'legal')),
  (uuid_generate_v5(uuid_ns_dns(), 'Employee Handbook::none'), uuid_generate_v5(uuid_ns_dns(), 'hr')),
  (uuid_generate_v5(uuid_ns_dns(), 'Employee Handbook::none'), uuid_generate_v5(uuid_ns_dns(), 'it'));

-- Populate materialized view
REFRESH MATERIALIZED VIEW user_effective_doc_ids;
