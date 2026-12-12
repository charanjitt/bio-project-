"""Pydantic request and response schemas for the Vitamin Deficiency API."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class Sex(str, Enum):
    male = "male"
    female = "female"
    other = "other"


class BodyRegion(str, Enum):
    nails = "nails"
    tongue = "tongue"
    eyes = "eyes"
    skin = "skin"


class ModelBackbone(str, Enum):
    mobilenet_v2 = "mobilenet_v2"
    resnet50 = "resnet50"


class PredictedLabel(str, Enum):
    likely_deficient = "likely_deficient"
    normal = "normal"


class ClinicalStatus(str, Enum):
    deficient = "deficient"
    normal = "normal"
    inconclusive = "inconclusive"


class UserRole(str, Enum):
    clinician = "clinician"
    patient = "patient"


# --- Authentication ---


class UserRegister(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    full_name: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = UserRole.clinician
    age: int | None = Field(default=None, ge=0, le=125)
    sex: Sex | None = None
    skin_tone_fitzpatrick: int | None = Field(default=None, ge=1, le=6)

    @model_validator(mode="after")
    def validate_email_and_patient_fields(self) -> UserRegister:
        if "@" not in self.email or "." not in self.email.split("@")[-1]:
            raise ValueError("Please provide a valid email address.")
        if self.role == UserRole.patient and (self.age is None or self.sex is None):
            raise ValueError("Patient registration requires age and sex.")
        return self


class UserLogin(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: UserRole
    patient_id: int | None
    is_active: bool
    created_at: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# --- Patients ---


class PatientCreate(BaseModel):
    external_code: str = Field(..., min_length=2, max_length=64, description="Unique clinic/study ID")
    full_name: str = Field(..., min_length=1, max_length=120)
    age: int = Field(..., ge=0, le=125)
    sex: Sex
    skin_tone_fitzpatrick: int | None = Field(default=None, ge=1, le=6)


class PatientUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    age: int | None = Field(default=None, ge=0, le=125)
    sex: Sex | None = None
    skin_tone_fitzpatrick: int | None = Field(default=None, ge=1, le=6)


class PatientOut(BaseModel):
    id: int
    external_code: str
    full_name: str
    age: int
    sex: Sex
    skin_tone_fitzpatrick: int | None
    created_at: str


# --- Image Samples & Screening Predictions ---


class ImageQualityMetrics(BaseModel):
    width: int
    height: int
    blur_score: float
    brightness_score: float
    mean_rgb: tuple[float, float, float]
    pallor_index: float
    erythema_index: float
    quality_passed: bool


class PredictionOut(BaseModel):
    id: int
    sample_id: int
    model_name: str
    model_version: str
    model_mode: str
    target_vitamin: str
    predicted_label: PredictedLabel
    deficiency_probability: float
    confidence_score: float
    feature_summary: dict[str, Any]
    created_at: str


class ImageSampleOut(BaseModel):
    id: int
    patient_id: int
    body_region: BodyRegion
    file_path: str
    original_filename: str
    width: int
    height: int
    blur_score: float
    brightness_score: float
    mean_rgb_r: float
    mean_rgb_g: float
    mean_rgb_b: float
    pallor_index: float
    erythema_index: float
    quality_passed: bool
    captured_at: str | None
    created_at: str
    latest_prediction: PredictionOut | None = None


class ScreeningAnalyzeResponse(BaseModel):
    sample: ImageSampleOut
    prediction: PredictionOut
    disclaimer: str = (
        "AI screening output is for research/triage support only and is not a medical diagnosis. "
        "Confirm deficiencies with laboratory blood testing."
    )


# --- Blood Tests ---


class BloodTestCreate(BaseModel):
    patient_id: int = Field(..., gt=0)
    test_date: str = Field(..., min_length=8, max_length=32, description="ISO date YYYY-MM-DD")
    hemoglobin_g_dl: float | None = Field(default=None, ge=1.0, le=25.0)
    ferritin_ng_ml: float | None = Field(default=None, ge=0.1, le=5000.0)
    vitamin_b12_pg_ml: float | None = Field(default=None, ge=10.0, le=5000.0)
    folate_ng_ml: float | None = Field(default=None, ge=0.1, le=200.0)
    vitamin_d_ng_ml: float | None = Field(default=None, ge=1.0, le=300.0)
    zinc_ug_dl: float | None = Field(default=None, ge=5.0, le=500.0)
    biotin_pg_ml: float | None = Field(default=None, ge=10.0, le=5000.0)
    notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_at_least_one_marker(self) -> BloodTestCreate:
        markers = [
            self.hemoglobin_g_dl,
            self.ferritin_ng_ml,
            self.vitamin_b12_pg_ml,
            self.folate_ng_ml,
            self.vitamin_d_ng_ml,
            self.zinc_ug_dl,
            self.biotin_pg_ml,
        ]
        if all(m is None for m in markers):
            raise ValueError("At least one blood biomarker measurement must be provided.")
        return self


class BloodTestOut(BaseModel):
    id: int
    patient_id: int
    test_date: str
    hemoglobin_g_dl: float | None
    ferritin_ng_ml: float | None
    vitamin_b12_pg_ml: float | None
    folate_ng_ml: float | None
    vitamin_d_ng_ml: float | None
    zinc_ug_dl: float | None
    biotin_pg_ml: float | None
    deficient_markers: list[str]
    clinical_status: ClinicalStatus
    notes: str | None
    created_at: str


# --- Prediction vs Blood Test Comparison & Evaluation ---


class ComparisonCreate(BaseModel):
    prediction_id: int = Field(..., gt=0)
    blood_test_id: int = Field(..., gt=0)
    notes: str | None = Field(default=None, max_length=500)


class ComparisonOut(BaseModel):
    id: int
    prediction_id: int
    blood_test_id: int
    body_region: BodyRegion
    target_vitamin: str
    predicted_label: PredictedLabel
    deficiency_probability: float
    ground_truth_label: PredictedLabel
    is_concordant: bool
    notes: str | None
    created_at: str


class ConfusionMatrixCounts(BaseModel):
    tp: int
    fp: int
    tn: int
    fn: int


class EvaluationMetricsOut(BaseModel):
    total_paired_comparisons: int
    confusion_matrix: ConfusionMatrixCounts
    accuracy: float | None
    sensitivity_recall: float | None
    specificity: float | None
    precision: float | None
    f1_score: float | None
    hemoglobin_pearson_r: float | None
    vitamin_b12_pearson_r: float | None
    by_region: dict[str, dict[str, Any]]
