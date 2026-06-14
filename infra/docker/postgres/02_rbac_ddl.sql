-- ============================================================
-- RBAC Schema — DDL
-- Enterprise AI Platform
-- Deterministic UUIDs: uuid_generate_v5(uuid_ns_dns(), <natural_key>)
--   users       → email
--   groups      → group_name
--   collections → name
--   documents   → title || '::' || coalesce(collection_name, 'none')
-- ============================================================

-- users
CREATE TABLE users (
    user_id        UUID        PRIMARY KEY DEFAULT uuid_generate_v5(uuid_ns_dns(), ''),
    username       TEXT        NOT NULL UNIQUE,
    email          TEXT        NOT NULL UNIQUE,
    department     TEXT,
    is_active      BOOLEAN     NOT NULL DEFAULT TRUE,
    is_superuser   BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- Always supply user_id explicitly: uuid_generate_v5(uuid_ns_dns(), email)

CREATE INDEX idx_users_superuser ON users(user_id) WHERE is_superuser = TRUE;

-- groups
CREATE TABLE groups (
    group_id    UUID        PRIMARY KEY DEFAULT uuid_generate_v5(uuid_ns_dns(), ''),
    group_name  TEXT        NOT NULL UNIQUE,
    description TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- Always supply group_id explicitly: uuid_generate_v5(uuid_ns_dns(), group_name)

-- user_group_memberships
CREATE TABLE user_group_memberships (
    user_id    UUID NOT NULL REFERENCES users(user_id)   ON DELETE CASCADE,
    group_id   UUID NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    granted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, group_id)
);

CREATE INDEX idx_ugm_group_id ON user_group_memberships(group_id);
CREATE INDEX idx_ugm_user_id  ON user_group_memberships(user_id);

-- collections
CREATE TABLE collections (
    collection_id UUID   PRIMARY KEY DEFAULT uuid_generate_v5(uuid_ns_dns(), ''),
    name          TEXT   NOT NULL UNIQUE,
    description   TEXT,
    tags          TEXT[] DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- Always supply collection_id explicitly: uuid_generate_v5(uuid_ns_dns(), name)

-- documents  (registry only — content lives in Elasticsearch / Milvus)
CREATE TABLE documents (
    doc_id        UUID        PRIMARY KEY DEFAULT uuid_generate_v5(uuid_ns_dns(), ''),
    title         TEXT        NOT NULL,
    collection_id UUID        REFERENCES collections(collection_id) ON DELETE SET NULL,
    department    TEXT,
    tags          TEXT[]      DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active     BOOLEAN     NOT NULL DEFAULT TRUE
);
-- Always supply doc_id explicitly: uuid_generate_v5(uuid_ns_dns(), title || '::' || coalesce(collection_name,'none'))

CREATE INDEX idx_doc_collection ON documents(collection_id);
CREATE INDEX idx_doc_department ON documents(department);
CREATE INDEX idx_doc_tags       ON documents USING GIN(tags);

-- document_access  (user OR group → single document)
CREATE TABLE document_access (
    access_id  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    doc_id     UUID        NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    user_id    UUID        REFERENCES users(user_id)   ON DELETE CASCADE,
    group_id   UUID        REFERENCES groups(group_id) ON DELETE CASCADE,
    granted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_da_principal CHECK (
        (user_id IS NOT NULL AND group_id IS NULL) OR
        (user_id IS NULL     AND group_id IS NOT NULL)
    ),
    CONSTRAINT uq_da_doc_user  UNIQUE (doc_id, user_id),
    CONSTRAINT uq_da_doc_group UNIQUE (doc_id, group_id)
);

CREATE INDEX idx_da_group_doc ON document_access(group_id, doc_id) WHERE group_id IS NOT NULL;
CREATE INDEX idx_da_user_doc  ON document_access(user_id,  doc_id) WHERE user_id  IS NOT NULL;

-- collection_access  (user OR group → entire collection, inherits to all docs)
CREATE TABLE collection_access (
    access_id     UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    collection_id UUID        NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    user_id       UUID        REFERENCES users(user_id)   ON DELETE CASCADE,
    group_id      UUID        REFERENCES groups(group_id) ON DELETE CASCADE,
    granted_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_ca_principal CHECK (
        (user_id IS NOT NULL AND group_id IS NULL) OR
        (user_id IS NULL     AND group_id IS NOT NULL)
    ),
    CONSTRAINT uq_ca_col_user  UNIQUE (collection_id, user_id),
    CONSTRAINT uq_ca_col_group UNIQUE (collection_id, group_id)
);

CREATE INDEX idx_ca_group ON collection_access(group_id) WHERE group_id IS NOT NULL;
CREATE INDEX idx_ca_user  ON collection_access(user_id)  WHERE user_id  IS NOT NULL;

-- ============================================================
-- Materialized view: pre-computed effective access per user
-- Refresh: REFRESH MATERIALIZED VIEW CONCURRENTLY user_effective_doc_ids;
-- ============================================================
CREATE MATERIALIZED VIEW user_effective_doc_ids AS

    -- 1. Direct user → document
    SELECT da.user_id, da.doc_id
    FROM document_access da
    WHERE da.user_id IS NOT NULL

    UNION

    -- 2. Group → document (expanded to members)
    SELECT ugm.user_id, da.doc_id
    FROM document_access da
    JOIN user_group_memberships ugm ON ugm.group_id = da.group_id
    WHERE da.group_id IS NOT NULL

    UNION

    -- 3. Direct user → collection → documents
    SELECT ca.user_id, d.doc_id
    FROM collection_access ca
    JOIN documents d ON d.collection_id = ca.collection_id
    WHERE ca.user_id IS NOT NULL

    UNION

    -- 4. Group → collection → documents (expanded to members)
    SELECT ugm.user_id, d.doc_id
    FROM collection_access ca
    JOIN user_group_memberships ugm ON ugm.group_id = ca.group_id
    JOIN documents d ON d.collection_id = ca.collection_id
    WHERE ca.group_id IS NOT NULL

    UNION

    -- 5. Superusers → ALL active documents (no grants required)
    SELECT u.user_id, d.doc_id
    FROM users u
    CROSS JOIN documents d
    WHERE u.is_superuser = TRUE
      AND u.is_active    = TRUE
      AND d.is_active    = TRUE;

CREATE UNIQUE INDEX idx_mv_user_doc ON user_effective_doc_ids(user_id, doc_id);
CREATE INDEX        idx_mv_doc      ON user_effective_doc_ids(doc_id);
