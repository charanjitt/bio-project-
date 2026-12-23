# AI-Based Vitamin Deficiency Detection System

**Public Health & Community Screening Aid**

A low-cost, non-invasive **screening aid** (not a medical diagnosis tool) for detecting visual signs of vitamin/micronutrient deficiency (starting with lower inner eyelid / conjunctiva anaemia screening) using transfer learning on **MobileNetV2**, **Grad-CAM** explainability, **DPDP-aligned data lifecycle controls**, **role-based access control**, and a **multilingual hybrid chatbot** (English, Kannada, Hindi, Telugu).

> **Medical Disclaimer:** This system is a screening aid only, not a medical diagnosis. Every result must be confirmed with a laboratory blood test and reviewed by a qualified doctor.

---

## Folder Structure

```text
.
├── app.py                         # Streamlit entrypoint (Login/OTP, Screening, History, Doctor, Admin, Chatbot)
├── schema.sql                     # Canonical SQLite DDL (users, patients, reports, doctor_assignments, audit_log, chat_logs, ...)
├── setup_db.py                    # Initializes DB, private directories, and first verification/system admins
├── cleanup_job.py                 # Standalone daily cleanup job (cron / Task Scheduler / `schedule` daemon)
├── .env.example                   # Environment variable template (copy to .env)
├── .gitignore                     # Ignores .env, data/*.db, private_storage/, models/*.keras
├── requirements.txt
├── pytest.ini
├── locales/                       # Fixed guided translations (en.json, kn.json, hi.json, te.json)
├── models/                        # Saved per-body-part .keras checkpoints (e.g. eyelid_mobilenetv2.keras)
├── data/                          # SQLite demo DB (screening.db) & datasets
├── private_storage/               # OUTSIDE web root — Fernet-encrypted images, thumbnails, Grad-CAMs
├── scripts/
│   ├── bootstrap_admin.py         # CLI helper to add extra admin accounts
│   └── daily_cleanup.py           # Wrapper forwarding to cleanup_job.py
├── docs/
│   ├── TEST_CHECKLIST.md          # Security, RBAC, expiry, deletion & chatbot injection checklist
│   └── REPORT_SECTIONS.md         # Copy-ready Security/Governance & Limitations paragraphs + Tables 1 & 2
├── src/
│   ├── config.py                  # .env settings loader
│   ├── db/                        # schema_postgres.sql, connection.py (parameterised SQL), init_db.py
│   ├── auth/                      # security.py (bcrypt/OTP/tokens), permissions.py (RBAC), service.py
│   ├── services/                  # storage.py (Fernet), screening.py, lifecycle.py, admin.py, audit.py
│   ├── ml/                        # split_data.py, train.py, evaluate.py, gradcam.py, image_validation.py, demo_data.py
│   ├── chatbot/                   # faq.md + service.py (Claude API + safety/PII/injection guards)
│   └── ui/                        # screening_page.py, admin_page.py, chatbot_panel.py
└── tests/                         # Automated pytest verification suites (Phases 1–7)
```

---

## Setup & Exact Run Commands

1. **Install dependencies into `.venv`**:
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

2. **Configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and set strong random keys for `FILE_ENCRYPTION_KEY` and `SESSION_SECRET`, plus `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL` for live chatbot Q&A.
   - For real **Email OTP delivery** (Resend): set `RESEND_API_KEY` and `EMAIL_FROM`.
   - For real **WhatsApp OTP delivery** (Meta WhatsApp Cloud API): set `WHATSAPP_PROVIDER=meta`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, and `WHATSAPP_OTP_TEMPLATE_NAME` (or `WHATSAPP_PROVIDER=twilio` with Twilio WhatsApp sandbox/sender credentials).
   - Keep `APP_ENV=development` and `DEV_MODE=true` for Local Prototype Mode (simulated OTP when provider credentials are omitted); set `APP_ENV=production` and `DEV_MODE=false` in production.

3. **Initialize the database and create the first admins**:
   ```bash
   .venv/bin/python setup_db.py \
     --verif-email verif@example.org --verif-password "StrongVerifPass123" \
     --sys-email sys@example.org --sys-password "StrongSysPass123"
   ```
   *(Omit `--verif-password` / `--sys-password` to be prompted securely without saving passwords in shell history.)*

4. **Launch the Web Application**:
   ```bash
   # Primary FastAPI + 3D interactive web frontend (http://127.0.0.1:8000)
   .venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000

   # Or the Streamlit interface
   .venv/bin/python -m streamlit run app.py
   ```

5. **Run the Daily Cleanup Job** (locks expired doctors, sends 30-day notices, purges expired DB rows + encrypted files):
   ```bash
   # One-shot (for cron or Windows Task Scheduler)
   .venv/bin/python cleanup_job.py

   # Or run continuously using the `schedule` library
   .venv/bin/python cleanup_job.py --daemon --at 02:00
   ```

6. **Run the Automated Test Suite**:
   ```bash
   .venv/bin/python -m pytest -v
   ```

---

## Testing Demo Mode & Replacing With Real Data

- **Before real data exists (DEMO ONLY)**:
  - In the Streamlit Screening page, when `models/eyelid_mobilenetv2.keras` does not exist yet, you can check **Enable Synthetic Pipeline Demo Mode (`DEMO ONLY, not real predictions`)** to test upload validation, Fernet encryption, DB storage, history, and retention end-to-end. Demo runs are stamped `DEMO ONLY, not real predictions` and never update `anonymised_stats`.
  - To test `split_data.py` -> `train.py` -> `evaluate.py` -> `gradcam.py` on tiny synthetic PNGs:
    ```bash
    .venv/bin/python -m src.ml.demo_data --output-dir data/demo_synthetic --persons 12
    .venv/bin/python -m src.ml.split_data --labels-csv data/demo_synthetic/labels.csv --body-part eyelid
    ```

- **Replacing with Real Clinical Data**:
  1. Place real lower-eyelid images in `data/real_dataset/images/` and create `data/labels.csv` with exact columns: `person_id,image_path,body_part,label,hb_value` (using `normal` / `likely_deficient` or `0` / `1`).
  2. Split strictly by person (`70/15/15`), train MobileNetV2, evaluate real metrics for Report Tables 1 & 2, and generate Grad-CAM overlays:
     ```bash
     .venv/bin/python -m src.ml.split_data --labels-csv data/labels.csv --body-part eyelid
     .venv/bin/python -m src.ml.train --body-part eyelid
     .venv/bin/python -m src.ml.evaluate --body-part eyelid --target-sensitivity 0.85
     .venv/bin/python -m src.ml.gradcam --image path/to/eyelid.jpg --output gradcam.png
     ```
  3. Once `models/eyelid_mobilenetv2.keras` exists, the Screening page automatically uses real MobileNetV2 inference and Grad-CAM. Add `tongue`, `nails`, or `skin` later by training with `--body-part tongue`, etc.

---

## Assumptions & Design Notes

1. **Auth Engine inside Streamlit**: Instead of `streamlit-authenticator`'s static YAML credentials file (which conflicts with OTP signup, lockouts, forced temp password changes, admin sub-roles, and 6-month doctor expiry), authentication and RBAC run directly against SQLite/PostgreSQL via `src/auth/` with signed expiring session tokens and `bcrypt`.
2. **Doctor ID Proof Minimisation**: Only verification metadata (`council_reg_number`, `verified_by`, `verified_on`, `expires_on`) is stored by default. If a scan is ever unavoidable, `encrypted_doc_path` stores it Fernet-encrypted under `private_storage/doctor_docs/` separate from patient images.
3. **Email & WhatsApp OTP Delivery**: Email OTPs are delivered via **Resend** (`RESEND_API_KEY`, `EMAIL_FROM`) and international E.164 mobile OTPs via **Meta WhatsApp Business Cloud API** (`WHATSAPP_PROVIDER=meta`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_OTP_TEMPLATE_NAME`), with **Twilio WhatsApp** supported as an optional alternative. Only SHA-256 OTP hashes are stored in `otp_verifications` (never plaintext OTPs). In Local Prototype Mode (`APP_ENV=development` and `DEV_MODE=true`) when credentials for a channel are omitted, a clearly labelled simulated prototype OTP is displayed in local UI / written to `private_storage/.dev_otp.txt`. When `APP_ENV=production` or real provider credentials are set, real provider delivery is mandatory and errors never silently fall back to prototype mode.
4. **Data Retention & DPDP Act 2023**: Retention (`RETENTION_DAYS=180`, `RETENTION_NOTICE_DAYS=30`) is configurable via `.env` and must follow applicable local medical-record and data-protection regulations (e.g., India's DPDP Act, 2023).
5. **PostgreSQL & Supabase Auth/DB Setup**:
   - **Supabase Auth (optional cloud identity + Google Sign-In)**: Set `AUTH_PROVIDER=supabase`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, and optionally `SUPABASE_GOOGLE_OAUTH_ENABLED=true` in `.env`. When unset/placeholders, the app safely runs in local auth fallback mode. Roles (`patient`/`doctor`/`admin`), 6-month doctor expiry, consent, and audit logs remain strictly server-enforced.
   - **PostgreSQL / Supabase Database**: Migrate to PostgreSQL using `src/db/schema_postgres.sql` + `DATABASE_URL=postgresql://...` (with `psycopg[binary]`), and always deploy behind a TLS/HTTPS reverse proxy (Nginx/Caddy) so credentials, OTPs, and uploaded images are protected in transit.
