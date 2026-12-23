# AI-Based Vitamin Deficiency Detection System — Controlled FAQ Knowledge Base

## 1. Medical Screening Disclaimer & Emergencies
- This system is a **non-invasive public screening aid only**, designed for everyday people, families, and community clinics.
- It is **NOT a medical diagnosis tool** and never replaces a doctor or laboratory blood test.
- Every screening result must be confirmed with a blood test (such as CBC / Hemoglobin / Vitamin panel) and reviewed by a qualified doctor.
- **Emergency Symptoms**: If you or someone else experiences **fainting, chest pain, heavy bleeding, severe breathlessness, or loss of consciousness**, stop using the app and **seek a doctor or emergency medical services (call 108 / 112) immediately**.

## 2. Privacy & Chat Safety Rules
- **Never share passwords, OTPs, Aadhaar/ID numbers, or full medical photos inside the chat.** Always use the dedicated secure Sign-In, OTP Registration, or Upload forms.
- Names, images, and personal IDs are never sent to the external chatbot API.
- Chat history keeps only recent turns for context and follows the same retention and deletion schedule as your screening case.
- You can click **Talk to a Human / Admin** anytime if you need help from the clinic or hospital office.

## 3. For Patients
### Registration & OTP Verification
- Patients can self-register using the **Patient Self-Registration (OTP)** tab.
- Step 1: Enter your email or phone number, request a 6-digit OTP, and verify it (maximum 3 tries, valid for 10 minutes).
- Step 2: Fill in your name, password (at least 8 characters with uppercase, lowercase, and a number), and explicitly check the **Screening Consent** box. Optional consent for anonymised training images is separate and never required.

### Photo-Taking Tips (Lower Inner Eyelid / Conjunctiva)
- Stand in bright, even **natural daylight** (avoid harsh yellow bulbs or direct camera flash glare).
- Gently pull down the lower eyelid with clean hands so the inner pink/pale conjunctiva is clearly visible.
- Hold the camera steady at ~15–20 cm so the image is sharp (not blurry).
- Upload only **JPG, JPEG, or PNG** files up to **5 MB**. Blurry or very dark photos will be flagged by the quality check.

### Meaning of Results & Confidence Scores
- **"Likely Deficient"** means the MobileNetV2 screening model detected visual patterns (such as conjunctival pallor) that may be associated with deficiency/anaemia. It is **not** a diagnosis—schedule a blood test and consult a doctor.
- **"Normal"** means no strong deficiency pattern was detected in the photo, though mild deficiencies may not show visually. If you still have fatigue or symptoms, consult a doctor.
- **Confidence Score** shows how strongly the model favoured that label (e.g., 85%). **Grad-CAM** highlights the region of the eyelid image that influenced the prediction.

### Consent & Data Deletion
- Screening requires explicit consent; anonymised model-training consent is optional.
- When a clinical case is closed, records are kept for the configured retention period (default **180 days**, configurable per medical-record and DPDP Act 2023 rules). **30 days before deletion**, the record is marked `pending_deletion` and a notice is sent. Afterward, database rows, images, thumbnails, and Grad-CAM files are hard-deleted, keeping only anonymised aggregate counts.
- You can request earlier deletion anytime using **"Request Deletion of My Data"** on the Screening page.

## 4. For Doctors
### Physical Verification & Onboarding
- Doctors **cannot self-register** online.
- Visit the hospital/college **Verification Admin** office in person with:
  1. Valid government photo ID proof.
  2. State/National Medical Council Registration Certificate (`council_reg_number`).
- The Verification Admin stores only verification metadata (`verified_by`, `verified_on`, `council_reg_number`) and issues a **one-time temporary password**. You must change this password immediately on first login.

### 6-Month Validity & Renewal
- Doctor accounts are valid for **6 months (180 days)**.
- Expired accounts are automatically locked (not deleted) until renewed in person at the Verification Admin office.

### Viewing Assigned Patients & Confidence Scores
- Doctors can view **only** patients explicitly assigned to them via `doctor_assignments`.
- Use the **Confidence Score**, **Grad-CAM** region, and **Decision Threshold** together as screening context, then add a follow-up clinical note advising confirmatory lab tests and close the case when appropriate.

## 5. For Administrators (`verification_admin` and `system_admin`)
### Verification Checklist (`verification_admin`)
- Confirm the doctor's physical photo ID and active Medical Council Registration number in person.
- Record only verification metadata (avoid storing raw ID scans unless unavoidable; if stored, keep Fernet-encrypted separately outside the web root).
- Issue the generated one-time temporary password directly to the doctor and remind them of the 6-month renewal date.

### Renewal Reminders & 6-Month Review
- Every 6 months, use the **6-Month Review** screen to inspect active doctors, expiring/locked doctors (within 30 days), new user counts, cases due for deletion, and anonymised aggregate screening statistics.
- Admins **cannot** browse patient medical images or clinical pixel outputs unless explicitly required for an assigned maintenance task (which is logged).

### Retention & Cleanup Rules (`system_admin`)
- Retention is configurable (`RETENTION_DAYS=180`, `RETENTION_NOTICE_DAYS=30`) to align with applicable medical-record and data-protection laws (e.g., India's DPDP Act 2023).
- Run `scripts/daily_cleanup.py` daily (via cron/Task Scheduler) to lock expired doctors, issue 30-day notices, and hard-delete expired records, encrypted files, and chat logs while writing only record IDs to `audit_log`.
