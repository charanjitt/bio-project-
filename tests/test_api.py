"""End-to-end API, database, authentication, RBAC, and evaluation tests."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image


def _make_textured_png(rgb: tuple[int, int, int], size: tuple[int, int] = (128, 128)) -> bytes:
    """Generate a synthetic PNG with mild texture so Laplacian blur check passes."""
    rng = np.random.default_rng(7)
    base = np.zeros((size[1], size[0], 3), dtype=np.int16)
    base[:, :] = rgb
    noise = rng.integers(-18, 19, size=(size[1], size[0], 3))
    arr = np.clip(base + noise, 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def _make_flat_png(rgb: tuple[int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    """Generate a completely flat/blurry PNG with near-zero Laplacian variance."""
    arr = np.full((size[1], size[0], 3), rgb, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def test_health_and_unauthenticated_rejection(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Protected routes reject unauthenticated calls with 401
    assert client.get("/api/v1/patients").status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/analytics/evaluation").status_code == 401


def test_register_login_and_patient_rbac(
    client: TestClient,
    clinician_headers: dict[str, str],
) -> None:
    # Duplicate email fails with 409
    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "clinician@vitascan.test",
            "full_name": "Duplicate",
            "password": "StrongPassword123",
            "role": "clinician",
        },
    )
    assert dup.status_code == 409

    # Wrong password returns 401
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "clinician@vitascan.test", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    # Valid login works
    ok_login = client.post(
        "/api/v1/auth/login",
        json={"email": "clinician@vitascan.test", "password": "StrongPassword123"},
    )
    assert ok_login.status_code == 200
    assert ok_login.json()["user"]["role"] == "clinician"

    # Clinician creates another patient
    other_pat = client.post(
        "/api/v1/patients",
        headers=clinician_headers,
        json={"external_code": "PAT-OTHER", "full_name": "Other Patient", "age": 45, "sex": "male"},
    ).json()

    # Register a patient user (auto-creates linked patient record)
    pat_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "patient1@vitascan.test",
            "full_name": "Kiran Verma",
            "password": "PatientPassword123",
            "role": "patient",
            "age": 26,
            "sex": "female",
            "skin_tone_fitzpatrick": 4,
        },
    )
    assert pat_reg.status_code == 201
    pat_data = pat_reg.json()
    pat_headers = {"Authorization": f"Bearer {pat_data['access_token']}"}
    own_patient_id = pat_data["user"]["patient_id"]
    assert own_patient_id is not None

    # Patient can see only their own patient profile
    visible = client.get("/api/v1/patients", headers=pat_headers).json()
    assert len(visible) == 1
    assert visible[0]["id"] == own_patient_id

    # Patient cannot view other patient or run clinician-only endpoints
    assert client.get(f"/api/v1/patients/{other_pat['id']}", headers=pat_headers).status_code == 403
    assert client.get("/api/v1/analytics/evaluation", headers=pat_headers).status_code == 403
    assert (
        client.post(
            "/api/v1/blood-tests",
            headers=pat_headers,
            json={"patient_id": own_patient_id, "test_date": "2026-12-10", "hemoglobin_g_dl": 12.5},
        ).status_code
        == 403
    )

    # Patient can upload their own screening image
    own_screen = client.post(
        "/api/v1/screenings/analyze",
        headers=pat_headers,
        data={"patient_id": str(own_patient_id), "body_region": "eyes"},
        files={"file": ("self_eye.png", _make_textured_png((215, 190, 190)), "image/png")},
    )
    assert own_screen.status_code == 201


def test_patient_crud_and_duplicate_conflict(
    client: TestClient,
    clinician_headers: dict[str, str],
) -> None:
    payload = {
        "external_code": "PAT-001",
        "full_name": "Asha Rao",
        "age": 29,
        "sex": "female",
        "skin_tone_fitzpatrick": 4,
    }
    create_resp = client.post("/api/v1/patients", headers=clinician_headers, json=payload)
    assert create_resp.status_code == 201
    patient = create_resp.json()
    pid = patient["id"]

    assert client.post("/api/v1/patients", headers=clinician_headers, json=payload).status_code == 409

    patch_resp = client.patch(f"/api/v1/patients/{pid}", headers=clinician_headers, json={"age": 30})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["age"] == 30

    assert len(client.get("/api/v1/patients", headers=clinician_headers).json()) == 1
    assert client.get(f"/api/v1/patients/{pid}", headers=clinician_headers).status_code == 200

    assert client.delete(f"/api/v1/patients/{pid}", headers=clinician_headers).status_code == 204
    assert client.get(f"/api/v1/patients/{pid}", headers=clinician_headers).status_code == 404


def test_screening_upload_quality_and_deletion(
    client: TestClient,
    clinician_headers: dict[str, str],
) -> None:
    p = client.post(
        "/api/v1/patients",
        headers=clinician_headers,
        json={"external_code": "PAT-002", "full_name": "Ravi Kumar", "age": 35, "sex": "male"},
    ).json()
    pid = p["id"]

    bad_resp = client.post(
        "/api/v1/screenings/analyze",
        headers=clinician_headers,
        data={"patient_id": str(pid), "body_region": "eyes"},
        files={"file": ("bad.png", b"not-an-image", "image/png")},
    )
    assert bad_resp.status_code == 400

    blurry_resp = client.post(
        "/api/v1/screenings/analyze",
        headers=clinician_headers,
        data={"patient_id": str(pid), "body_region": "eyes", "enforce_quality": "true"},
        files={"file": ("flat.png", _make_flat_png((180, 180, 180)), "image/png")},
    )
    assert blurry_resp.status_code == 422

    ok_resp = client.post(
        "/api/v1/screenings/analyze",
        headers=clinician_headers,
        data={"patient_id": str(pid), "body_region": "eyes", "model_backbone": "mobilenet_v2"},
        files={"file": ("conjunctiva.png", _make_textured_png((225, 215, 215)), "image/png")},
    )
    assert ok_resp.status_code == 201
    body = ok_resp.json()
    sample = body["sample"]
    pred = body["prediction"]
    assert sample["quality_passed"] is True
    assert pred["target_vitamin"] == "iron"
    assert Path(sample["file_path"]).exists()

    del_resp = client.delete(f"/api/v1/screenings/samples/{sample['id']}", headers=clinician_headers)
    assert del_resp.status_code == 204
    assert not Path(sample["file_path"]).exists()


def test_blood_test_and_analytics_evaluation(
    client: TestClient,
    clinician_headers: dict[str, str],
) -> None:
    p1 = client.post(
        "/api/v1/patients",
        headers=clinician_headers,
        json={"external_code": "PAT-DEF", "full_name": "Deficient Subject", "age": 27, "sex": "female"},
    ).json()
    p2 = client.post(
        "/api/v1/patients",
        headers=clinician_headers,
        json={"external_code": "PAT-NOR", "full_name": "Normal Subject", "age": 31, "sex": "male"},
    ).json()

    empty_bt = client.post(
        "/api/v1/blood-tests",
        headers=clinician_headers,
        json={"patient_id": p1["id"], "test_date": "2026-12-01"},
    )
    assert empty_bt.status_code == 422

    bt1 = client.post(
        "/api/v1/blood-tests",
        headers=clinician_headers,
        json={
            "patient_id": p1["id"],
            "test_date": "2026-12-10",
            "hemoglobin_g_dl": 9.4,
            "ferritin_ng_ml": 12.0,
            "vitamin_b12_pg_ml": 380.0,
        },
    ).json()
    assert bt1["clinical_status"] == "deficient"

    bt2 = client.post(
        "/api/v1/blood-tests",
        headers=clinician_headers,
        json={
            "patient_id": p2["id"],
            "test_date": "2026-12-10",
            "hemoglobin_g_dl": 15.1,
            "ferritin_ng_ml": 85.0,
            "vitamin_b12_pg_ml": 520.0,
        },
    ).json()
    assert bt2["clinical_status"] == "normal"

    s1 = client.post(
        "/api/v1/screenings/analyze",
        headers=clinician_headers,
        data={"patient_id": p1["id"], "body_region": "eyes"},
        files={"file": ("p1_eye.png", _make_textured_png((230, 225, 225)), "image/png")},
    ).json()
    s2 = client.post(
        "/api/v1/screenings/analyze",
        headers=clinician_headers,
        data={"patient_id": p2["id"], "body_region": "eyes"},
        files={"file": ("p2_eye.png", _make_textured_png((200, 90, 90)), "image/png")},
    ).json()

    assert (
        client.post(
            "/api/v1/analytics/compare",
            headers=clinician_headers,
            json={"prediction_id": s1["prediction"]["id"], "blood_test_id": bt2["id"]},
        ).status_code
        == 400
    )

    c1 = client.post(
        "/api/v1/analytics/compare",
        headers=clinician_headers,
        json={"prediction_id": s1["prediction"]["id"], "blood_test_id": bt1["id"]},
    )
    assert c1.status_code == 201
    assert c1.json()["ground_truth_label"] == "likely_deficient"

    c2 = client.post(
        "/api/v1/analytics/compare",
        headers=clinician_headers,
        json={"prediction_id": s2["prediction"]["id"], "blood_test_id": bt2["id"]},
    )
    assert c2.status_code == 201
    assert c2.json()["ground_truth_label"] == "normal"

    metrics = client.get("/api/v1/analytics/evaluation", headers=clinician_headers).json()
    assert metrics["total_paired_comparisons"] == 2
    assert "eyes" in metrics["by_region"]
    assert metrics["hemoglobin_pearson_r"] is not None


def test_all_body_regions_supported(
    client: TestClient,
    clinician_headers: dict[str, str],
) -> None:
    p = client.post(
        "/api/v1/patients",
        headers=clinician_headers,
        json={"external_code": "PAT-REG", "full_name": "Multi Region", "age": 40, "sex": "other"},
    ).json()

    expected_targets = {
        "eyes": "iron",
        "tongue": "vitamin_b12",
        "nails": "biotin_zinc",
        "skin": "vitamin_d_c",
    }
    for region, expected_target in expected_targets.items():
        resp = client.post(
            "/api/v1/screenings/analyze",
            headers=clinician_headers,
            data={"patient_id": str(p["id"]), "body_region": region},
            files={"file": (f"{region}.png", _make_textured_png((210, 150, 145)), "image/png")},
        )
        assert resp.status_code == 201
        assert resp.json()["prediction"]["target_vitamin"] == expected_target

    samples = client.get(
        f"/api/v1/screenings/samples?patient_id={p['id']}",
        headers=clinician_headers,
    ).json()
    assert len(samples) == 4
