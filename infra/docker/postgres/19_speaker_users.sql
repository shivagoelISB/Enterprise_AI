-- ============================================================
-- Speaker users for Meeting Intelligence RBAC verification
-- Nikhil Rao and Fatima Al Nouri — General role (hr group)
-- Passwords: Nikhil123 / Fatima123  (bcrypt work factor 10)
-- ============================================================

INSERT INTO users (user_id, username, email, department, is_superuser)
VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'nikhil.rao@enterprise.ai'),
   'nikhil', 'nikhil.rao@enterprise.ai', 'Operations', FALSE),

  (uuid_generate_v5(uuid_ns_dns(), 'fatima.alnouri@enterprise.ai'),
   'fatima', 'fatima.alnouri@enterprise.ai', 'Operations', FALSE)
ON CONFLICT (username) DO NOTHING;

-- hr group → General role (mirrors parul's setup)
INSERT INTO user_group_memberships (user_id, group_id)
VALUES
  (uuid_generate_v5(uuid_ns_dns(), 'nikhil.rao@enterprise.ai'),
   uuid_generate_v5(uuid_ns_dns(), 'hr')),

  (uuid_generate_v5(uuid_ns_dns(), 'fatima.alnouri@enterprise.ai'),
   uuid_generate_v5(uuid_ns_dns(), 'hr'))
ON CONFLICT DO NOTHING;

-- bcrypt hashes for Nikhil123 and Fatima123
UPDATE users SET password_hash = '$2b$10$Hbqg9aY6sQZQoBdIZfvYzuDIFMTVc11v3V3JY2e/lTLOOGxC6ZP5u'
WHERE username = 'nikhil';

UPDATE users SET password_hash = '$2b$10$vdyYvP/UVSVnQgw5ZfFqJepPYH.JFugHyrjefEt10.F0n8kMYjh/G'
WHERE username = 'fatima';
