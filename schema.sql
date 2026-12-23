-- ============================================================================
-- AI-Based Vitamin Deficiency Detection System (BITM, CSE 2025-26)
-- SQLite Schema (Demo / Local Deployment)
--
-- Notes for portability & privacy:
--   1. All timestamps use ISO-8601 UTC strings (YYYY-MM-DDTHH:MM:SSZ).
--   2. Passwords and OTPs are stored ONLY as salted hashes (bcrypt / SHA-256).
--   3. audit_log intentionally has NO foreign-key cascades so deletion records
--      (storing only record IDs, never names/images) survive hard-deletion.
--   4. anonymised_stats stores aggregate counts with zero user/patient links.
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- 1. USERS: Authenticated accounts for patients, doctors, and admins
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE,
    phone TEXT UNIQUE,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,

    -- Role-based access control (server-enforced; never taken from chat/UI input)
    role TEXT NOT NULL CHECK (role IN ('patient', 'doctor', 'admin')),
    admin_subrole TEXT CHECK (
        (role = 'admin' AND admin_subrole IS NOT NULL AND admin_subrole IN ('verification_admin', 'system_admin'))
        OR (role != 'admin' AND admin_subrole IS NULL)
    ),

    -- Verification, activation, and brute-force / expiry lockout state
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    is_locked INTEGER NOT NULL DEFAULT 0 CHECK (is_locked IN (0, 1)),
    locked_reason TEXT,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0 CHECK (failed_login_attempts >= 0),
    locked_until TEXT,
    must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),

    -- UI & chatbot language preference: English, Kannada, Hindi, Telugu
    preferred_language TEXT NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en', 'kn', 'hi', 'te')),

    -- Doctor physical verification metadata (NULL for patients/admins)
    -- Privacy-first: store metadata rather than raw ID scans; if a scan is ever
    -- unavoidable, store only the Fernet-encrypted file path outside web root.
    council_reg_number TEXT UNIQUE,
    verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_on TEXT,
    expires_on TEXT,
    encrypted_doc_path TEXT,

    last_login_at TEXT,
    supabase_uid TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CHECK (email IS NOT NULL OR phone IS NOT NULL),
    CHECK (role != 'doctor' OR council_reg_number IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_expires_on ON users(expires_on);

-- ----------------------------------------------------------------------------
-- 2. PATIENTS: Patient profile, explicit consent, and deletion requests
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    patient_code TEXT NOT NULL UNIQUE,
    age INTEGER CHECK (age IS NULL OR (age >= 0 AND age <= 125)),
    sex TEXT CHECK (sex IS NULL OR sex IN ('male', 'female', 'other')),
    village_or_city TEXT,

    -- Explicit consent flags required under privacy rules (e.g. DPDP Act 2023)
    consent_screening INTEGER NOT NULL DEFAULT 0 CHECK (consent_screening IN (0, 1)),
    consent_screening_at TEXT,
    consent_training_images INTEGER NOT NULL DEFAULT 0 CHECK (consent_training_images IN (0, 1)),
    consent_training_at TEXT,

    -- Early deletion request flag (triggers purge workflow)
    deletion_requested INTEGER NOT NULL DEFAULT 0 CHECK (deletion_requested IN (0, 1)),
    deletion_requested_at TEXT,

    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_patients_user_id ON patients(user_id);

-- ----------------------------------------------------------------------------
-- 3. DOCTOR ASSIGNMENTS: Controls which doctor can view which patient
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS doctor_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    assigned_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    unassigned_at TEXT,

    UNIQUE (doctor_user_id, patient_id)
);

CREATE INDEX IF NOT EXISTS idx_assignments_doctor ON doctor_assignments(doctor_user_id, is_active);
CREATE INDEX IF NOT EXISTS idx_assignments_patient ON doctor_assignments(patient_id, is_active);

-- ----------------------------------------------------------------------------
-- 4. REPORTS: Screening image metadata, CNN output, and retention lifecycle
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    uploaded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,

    -- Scope: eyelid built first; tongue, nails, skin supported as separate models
    body_part TEXT NOT NULL CHECK (body_part IN ('eyelid', 'tongue', 'nails', 'skin')),
    model_name TEXT NOT NULL,
    threshold_used REAL NOT NULL DEFAULT 0.50 CHECK (threshold_used > 0.0 AND threshold_used < 1.0),

    -- Non-diagnostic screening result
    prediction_label TEXT NOT NULL CHECK (prediction_label IN ('likely_deficient', 'normal')),
    deficiency_probability REAL NOT NULL CHECK (deficiency_probability >= 0.0 AND deficiency_probability <= 1.0),
    confidence_score REAL NOT NULL CHECK (confidence_score >= 0.0 AND confidence_score <= 1.0),
    blur_score REAL NOT NULL,
    quality_passed INTEGER NOT NULL CHECK (quality_passed IN (0, 1)),

    -- UUID-named, Fernet-encrypted files stored OUTSIDE web root
    image_uuid TEXT NOT NULL UNIQUE,
    encrypted_image_path TEXT NOT NULL,
    encrypted_thumbnail_path TEXT NOT NULL,
    encrypted_gradcam_path TEXT,

    -- Enforces medical disclaimer display on every report
    disclaimer_shown INTEGER NOT NULL DEFAULT 1 CHECK (disclaimer_shown = 1),

    -- Optional clinician follow-up
    reviewed_by_doctor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    doctor_notes TEXT,
    reviewed_at TEXT,

    -- Data lifecycle & configurable retention (default: closed_on + 180 days)
    case_status TEXT NOT NULL DEFAULT 'open' CHECK (case_status IN ('open', 'closed', 'pending_deletion')),
    closed_on TEXT,
    delete_after TEXT,
    deletion_notice_sent INTEGER NOT NULL DEFAULT 0 CHECK (deletion_notice_sent IN (0, 1)),
    deletion_notice_sent_at TEXT,
    pending_deletion_marked_at TEXT,

    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_reports_patient ON reports(patient_id);
CREATE INDEX IF NOT EXISTS idx_reports_lifecycle ON reports(case_status, delete_after);

-- ----------------------------------------------------------------------------
-- 5. AUDIT LOG: Tamper-evident security & admin log (NO PII, NO CASCADE)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_log(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);

-- ----------------------------------------------------------------------------
-- 6. CHAT LOGS: Multilingual chatbot turns (subject to same retention rules)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chat_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'kn', 'hi', 'te')),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    interaction_mode TEXT NOT NULL DEFAULT 'guided' CHECK (interaction_mode IN ('guided', 'llm_faq', 'escalation')),
    message_text TEXT NOT NULL,
    delete_after TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_chat_logs_user_session ON chat_logs(user_id, session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_chat_logs_delete_after ON chat_logs(delete_after);

-- ----------------------------------------------------------------------------
-- 7. SUPPORTING TABLE: OTP VERIFICATIONS (hashed OTPs with expiry & attempts)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS otp_verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_target TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'email' CHECK (channel IN ('email', 'whatsapp')),
    otp_hash TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('register', 'password_reset')),
    provider TEXT,
    delivery_status TEXT NOT NULL DEFAULT 'pending' CHECK (
        delivery_status IN ('pending', 'sent', 'failed', 'dev_only')
    ),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    expires_at TEXT NOT NULL,
    verified_at TEXT,
    invalidated_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_otp_target ON otp_verifications(contact_target, purpose);

-- ----------------------------------------------------------------------------
-- 8. SUPPORTING TABLE: ANONYMISED STATS (retained after case hard-deletion)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS anonymised_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stat_month TEXT NOT NULL,
    body_part TEXT NOT NULL CHECK (body_part IN ('eyelid', 'tongue', 'nails', 'skin')),
    total_screenings INTEGER NOT NULL DEFAULT 0 CHECK (total_screenings >= 0),
    likely_deficient_count INTEGER NOT NULL DEFAULT 0 CHECK (likely_deficient_count >= 0),
    normal_count INTEGER NOT NULL DEFAULT 0 CHECK (normal_count >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    UNIQUE (stat_month, body_part)
);

-- ----------------------------------------------------------------------------
-- 9. SUPPORTING TABLE: ADMIN 6-MONTH SYSTEM REVIEWS
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reviewed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    active_doctors_count INTEGER NOT NULL DEFAULT 0,
    expiring_doctors_count INTEGER NOT NULL DEFAULT 0,
    new_users_count INTEGER NOT NULL DEFAULT 0,
    cases_due_deletion_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    reviewed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
