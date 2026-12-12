# Vitamin Deficiency AI Screening — Backend & API

Python backend, SQLite database, and REST APIs for non-invasive screening of vitamin/micronutrient deficiencies from images (`nails`, `tongue`, `eyes`, `skin`) and validation against laboratory blood test panels.

## Project Structure

```text
app/
├── main.py                      # FastAPI entrypoint & /health endpoint
├── config.py                    # Environment paths & clinical blood-test thresholds
├── database.py                  # SQLite schema & connection management
├── schemas.py                   # Pydantic v2 request/response models
├── routers/
│   ├── patients.py              # Patient profile CRUD
│   ├── screenings.py            # Image upload, quality checks & AI predictions
│   ├── blood_tests.py           # Lab blood panel ingestion & marker flagging
│   └── analytics.py             # Prediction-vs-blood-test pairing & evaluation metrics
└── services/
    ├── image_analysis.py        # Gray-World color normalization, blur/brightness & colorimetry
    ├── cnn_model.py             # TensorFlow/Keras MobileNetV2 & ResNet50 builders
    ├── ml_inference.py          # Trained .keras checkpoint loader + colorimetry fallback
    └── clinical_comparison.py   # Reference range checks, confusion matrix & Pearson correlation
scripts/
└── train_cnn.py                 # CLI to fine-tune MobileNetV2 / ResNet50 on labeled images
tests/
├── conftest.py
└── test_api.py
```

## Database Schema (SQLite)

- `users` — Authenticated accounts (`email`, `full_name`, `role` in `clinician`/`patient`, salted `password_hash`, linked `patient_id`).
- `patients` — Subject demographics (`external_code`, `age`, `sex`, `skin_tone_fitzpatrick`).
- `image_samples` — Uploaded image metadata, quality scores (`blur_score`, `brightness_score`), and colorimetry indices (`pallor_index`, `erythema_index`).
- `predictions` — Model outputs (`model_name`, `target_vitamin`, `predicted_label`, `deficiency_probability`, `confidence_score`).
- `blood_tests` — Lab biomarkers (`hemoglobin_g_dl`, `ferritin_ng_ml`, `vitamin_b12_pg_ml`, `folate_ng_ml`, `vitamin_d_ng_ml`, `zinc_ug_dl`, `biotin_pg_ml`) and evaluated `clinical_status`.
- `prediction_comparisons` — Paired AI prediction vs. blood-test ground truth concordance records.

## Running the API Server

```bash
.venv/bin/uvicorn app.main:app --reload
```

Interactive OpenAPI docs will be available at `http://127.0.0.1:8000/docs`.

## Key Endpoints

- `GET /health` — Service & database check plus discovered `.keras` model checkpoints.
- `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me` — Salted PBKDF2 + HS256 JWT authentication (`clinician` and `patient` roles).
- `POST /api/v1/patients`, `GET /api/v1/patients`, `PATCH /api/v1/patients/{id}`, `DELETE /api/v1/patients/{id}`
- `POST /api/v1/screenings/analyze` — Upload an image (`nails`, `tongue`, `eyes`, `skin`), run quality checks + ML inference, and store results.
- `GET /api/v1/screenings/samples`, `GET /api/v1/screenings/samples/{id}`, `DELETE /api/v1/screenings/samples/{id}`
- `POST /api/v1/blood-tests`, `GET /api/v1/blood-tests`, `GET /api/v1/blood-tests/{id}`, `DELETE /api/v1/blood-tests/{id}`
- `POST /api/v1/analytics/compare` — Compare a prediction against a patient's blood test.
- `GET /api/v1/analytics/comparisons`, `GET /api/v1/analytics/evaluation` — Confusion matrix, sensitivity, specificity, precision, F1, and Pearson correlation against Hemoglobin & Vitamin B12.

## Training Transfer-Learning CNN Checkpoints

Place labeled folders (`normal/` and `likely_deficient/`) under a dataset directory and train:

```bash
.venv/bin/python -m scripts.train_cnn \
  --data-dir path/to/eyes_dataset \
  --region eyes \
  --backbone mobilenet_v2 \
  --epochs 12
```

Saved checkpoints in `models/{region}_{backbone}.keras` are automatically loaded by `/api/v1/screenings/analyze`. When no `.keras` checkpoint is present yet, the backend falls back cleanly to a calibrated physiological colorimetry scorer (`physiological_baseline_fallback`).

## Running Tests

```bash
.venv/bin/pytest -v
```

## Running with Docker

Ensure Docker Desktop (or Colima/OrbStack) is installed and running, then start both services:

```bash
docker compose up --build
```

- Frontend (Nginx + Vite production build): `http://127.0.0.1:5173`
- Backend API + Swagger Docs: `http://127.0.0.1:8000/docs`
- SQLite DB, uploaded images, and `.jwt_secret` persist in the `vitascan_data` Docker volume.

## Running the Frontend (React + Vite)

```bash
npm --prefix frontend run dev
```

Open `http://127.0.0.1:5173` while the FastAPI backend is running on port `8000` (Vite proxies `/api` and `/health` automatically).

