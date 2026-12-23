# Report-Ready Sections

## Security and Data Governance (Copy-Ready Paragraph)

The AI-Based Vitamin Deficiency Detection System incorporates defense-in-depth safeguards aligned with clinical privacy principles and India's Digital Personal Data Protection (DPDP) Act, 2023. User credentials are protected using salted `bcrypt` password hashing, brute-force login lockouts, signed expiring sessions, and OTP-verified patient onboarding with explicit consent tracking that separates screening consent from optional anonymised model-training consent. Role-based access control (`patient`, `doctor`, `verification_admin`, and `system_admin`) is enforced strictly on the server from authenticated database records rather than UI controls or chatbot text, ensuring patients view only their own records, doctors access only assigned patients following in-person verification and 6-month renewal cycles, and administrators view only account metadata, aggregate counts, and non-identifying audit trails. Uploaded images undergo file-type, size, PIL structural, and OpenCV blur checks, are assigned random UUID filenames, and are encrypted at rest with Fernet (`cryptography`) outside the public web root. Configurable case-retention policies trigger a 30-day advance deletion notice before hard-deleting database rows, chat logs, and encrypted image artifacts while retaining only non-identifying `audit_log` IDs and anonymised aggregate statistics. For live deployment, TLS/HTTPS termination via a reverse proxy is required to protect all data in transit.

---

## Limitations (Copy-Ready Paragraph)

This system is designed strictly as a low-cost, non-invasive screening aid and is not a replacement for laboratory haematology or clinical diagnosis. Visual screening from smartphone images of the lower inner eyelid (and planned future modules for tongue, nails, and skin) can be affected by ambient lighting, camera sensor differences, makeup, conjunctivitis, or severe motion blur, even after quality filtering and data augmentation. Furthermore, overlapping clinical signs across deficiencies (such as iron, vitamin B12, and folate-related pallor) cannot be definitively differentiated from surface imagery alone; therefore, every screening output must be confirmed with a standard blood test and physician evaluation. Finally, model accuracy and subgroup fairness depend on the size, demographic diversity, and skin-tone representation of the training dataset, and the local SQLite configuration used for demonstration should be migrated to PostgreSQL behind HTTPS for multi-clinic production use.

---

## Template Tables for Real Experimental Runs (Do Not Invent Values)

> Run `.venv/bin/python -m src.ml.evaluate --body-part eyelid --target-sensitivity 0.85` after training on your real dataset and paste the computed output below.

### Table 1: Test-Set Classification Metrics (`eyelid` MobileNetV2)

| Model | Threshold | Accuracy | Sensitivity | Specificity | ROC-AUC |
| :--- | :--- | :--- | :--- | :--- | :--- |
| MobileNetV2 (`eyelid`) | *Run `evaluate.py`* | — | — | — | — |

### Table 2: Test-Set Confusion Matrix

| Actual \ Predicted | Normal (`0`) | Likely Deficient (`1`) |
| :--- | :--- | :--- |
| **Normal (`0`)** | `TN = —` | `FP = —` |
| **Likely Deficient (`1`)** | `FN = —` | `TP = —` |
