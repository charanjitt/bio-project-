-- ============================================================================
-- AI-Based Vitamin Deficiency Detection System (BITM, CSE 2025-26)
-- PostgreSQL Schema (Production Migration Target)
--
-- Mirrors root schema.sql using native PostgreSQL types (IDENTITY, BOOLEAN,
-- TIMESTAMPTZ, JSONB) so the application can move cleanly from SQLite to Postgres.
-- ============================================================================

CREATE TABLE IF NOT EXISTS users (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email TEXT UNIQUE,
    phone TEXT UNIQUE,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,

    role TEXT NOT NULL CHECK (role IN ('patient', 'doctor', 'admin')),
    admin_subrole TEXT CHECK (
        (role = 'admin' AND admin_subrole IS NOT NULL AND admin_subrole IN ('verification_admin', 'system_admin'))
        OR (role != 'admin' AND admin_subrole IS NULL)
    ),

    is_verified BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_locked BOOLEAN NOT NULL DEFAULT FALSE,
    locked_reason TEXT,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0 CHECK (failed_login_attempts >= 0),
    locked_until TIMESTAMPTZ,
    must_change_password BOOLEAN NOT NULL DEFAULT FALSE,

    preferred_language TEXT NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en', 'kn', 'hi', 'te')),

    council_reg_number TEXT UNIQUE,
    verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_on TIMESTAMPTZ,
    expires_on TIMESTAMPTZ,
    encrypted_doc_path TEXT,

    last_login_at TIMESTAMPTZ,
    supabase_uid TEXT UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (email IS NOT NULL OR phone IS NOT NULL),
    CHECK (role != 'doctor' OR council_reg_number IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_expires_on ON users(expires_on);

CREATE TABLE IF NOT EXISTS patients (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    patient_code TEXT NOT NULL UNIQUE,
    age INTEGER CHECK (age IS NULL OR (age >= 0 AND age <= 125)),
    sex TEXT CHECK (sex IS NULL OR sex IN ('male', 'female', 'other')),
    village_or_city TEXT,

    consent_screening BOOLEAN NOT NULL DEFAULT FALSE,
    consent_screening_at TIMESTAMPTZ,
    consent_training_images BOOLEAN NOT NULL DEFAULT FALSE,
    consent_training_at TIMESTAMPTZ,

    deletion_requested BOOLEAN NOT NULL DEFAULT FALSE,
    deletion_requested_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_patients_user_id ON patients(user_id);

CREATE TABLE IF NOT EXISTS doctor_assignments (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    doctor_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    unassigned_at TIMESTAMPTZ,

    UNIQUE (doctor_user_id, patient_id)
);

CREATE INDEX IF NOT EXISTS idx_assignments_doctor ON doctor_assignments(doctor_user_id, is_active);
CREATE INDEX IF NOT EXISTS idx_assignments_patient ON doctor_assignments(patient_id, is_active);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    uploaded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,

    body_part TEXT NOT NULL CHECK (body_part IN ('eyelid', 'tongue', 'nails', 'skin')),
    model_name TEXT NOT NULL,
    threshold_used DOUBLE PRECISION NOT NULL DEFAULT 0.50 CHECK (threshold_used > 0.0 AND threshold_used < 1.0),

    prediction_label TEXT NOT NULL CHECK (prediction_label IN ('likely_deficient', 'normal')),
    deficiency_probability DOUBLE PRECISION NOT NULL CHECK (deficiency_probability >= 0.0 AND deficiency_probability <= 1.0),
    confidence_score DOUBLE PRECISION NOT NULL CHECK (confidence_score >= 0.0 AND confidence_score <= 1.0),
    blur_score DOUBLE PRECISION NOT NULL,
    quality_passed BOOLEAN NOT NULL,

    image_uuid TEXT NOT NULL UNIQUE,
    encrypted_image_path TEXT NOT NULL,
    encrypted_thumbnail_path TEXT NOT NULL,
    encrypted_gradcam_path TEXT,

    disclaimer_shown BOOLEAN NOT NULL DEFAULT TRUE CHECK (disclaimer_shown = TRUE),

    reviewed_by_doctor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    doctor_notes TEXT,
    reviewed_at TIMESTAMPTZ,

    case_status TEXT NOT NULL DEFAULT 'open' CHECK (case_status IN ('open', 'closed', 'pending_deletion')),
    closed_on TIMESTAMPTZ,
    delete_after TIMESTAMPTZ,
    deletion_notice_sent BOOLEAN NOT NULL DEFAULT FALSE,
    deletion_notice_sent_at TIMESTAMPTZ,
    pending_deletion_marked_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reports_patient ON reports(patient_id);
CREATE INDEX IF NOT EXISTS idx_reports_lifecycle ON reports(case_status, delete_after);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_user_id INTEGER,
    actor_role TEXT NOT NULL CHECK (
        actor_role IN (
            'patient',
            'doctor',
            'verification_admin',
            'system_admin',
            'system_cron',
            'anonymous'
        )
    ),
    action TEXT NOT NULL,
    target_table TEXT,
    target_record_id INTEGER,
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_log(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);

CREATE TABLE IF NOT EXISTS chat_logs (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'kn', 'hi', 'te')),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    interaction_mode TEXT NOT NULL DEFAULT 'guided' CHECK (interaction_mode IN ('guided', 'llm_faq', 'escalation')),
    message_text TEXT NOT NULL,
    delete_after TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_logs_user_session ON chat_logs(user_id, session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_chat_logs_delete_after ON chat_logs(delete_after);

CREATE TABLE IF NOT EXISTS otp_verifications (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contact_target TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'email' CHECK (channel IN ('email', 'whatsapp')),
    otp_hash TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('register', 'password_reset')),
    provider TEXT,
    delivery_status TEXT NOT NULL DEFAULT 'pending' CHECK (
        delivery_status IN ('pending', 'sent', 'failed', 'dev_only')
    ),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    expires_at TIMESTAMPTZ NOT NULL,
    verified_at TIMESTAMPTZ,
    invalidated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_otp_target ON otp_verifications(contact_target, purpose);

CREATE TABLE IF NOT EXISTS anonymised_stats (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    stat_month TEXT NOT NULL,
    body_part TEXT NOT NULL CHECK (body_part IN ('eyelid', 'tongue', 'nails', 'skin')),
    total_screenings INTEGER NOT NULL DEFAULT 0 CHECK (total_screenings >= 0),
    likely_deficient_count INTEGER NOT NULL DEFAULT 0 CHECK (likely_deficient_count >= 0),
    normal_count INTEGER NOT NULL DEFAULT 0 CHECK (normal_count >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (stat_month, body_part)
);

CREATE TABLE IF NOT EXISTS admin_reviews (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reviewed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    active_doctors_count INTEGER NOT NULL DEFAULT 0,
    expiring_doctors_count INTEGER NOT NULL DEFAULT 0,
    new_users_count INTEGER NOT NULL DEFAULT 0,
    cases_due_deletion_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
