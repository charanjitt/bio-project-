"""Admin Panel UI for verification_admin and system_admin (counts-only, zero medical images)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.auth.permissions import AuthenticationError, AuthorizationError
from src.auth.security import AuthSession
from src.auth.service import (
    assign_doctor_to_patient,
    create_doctor_account,
    renew_doctor_account,
)
from src.config import get_settings
from src.db.connection import get_db
from src.services.admin import (
    get_audit_logs,
    get_six_month_review_summary,
    list_case_lifecycle_summary,
    list_doctor_assignments,
    list_doctors_for_admin,
    list_patients_for_assignment,
    record_admin_review,
    unassign_doctor_from_patient,
)
from src.services.audit import log_audit_event
from src.services.lifecycle import close_case, run_daily_cleanup
from src.ui.theme import friendly_error_message, render_banner


def _render_counts_dashboard(session: AuthSession) -> None:
    """Display counts-only system overview (never patient medical images)."""
    try:
        summary = get_six_month_review_summary(session)
        patients = list_patients_for_assignment(session)
    except (AuthenticationError, AuthorizationError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    c1, c2 = st.columns(2)
    c1.metric("Active Doctors", summary["active_doctors_count"])
    c2.metric("Expiring / Locked Doctors", summary["expiring_or_expired_doctors_count"])
    c3, c4 = st.columns(2)
    c3.metric("Registered Patients", len(patients))
    c4.metric("Cases Due Deletion", summary["cases_due_deletion_count"])


def _render_verification_tab(session: AuthSession) -> None:
    st.subheader("🩺 Doctor Verification & 6-Month Renewal")
    render_banner(
        "Doctors cannot self-register. Verify physical ID and Medical Council Registration in person; "
        "store verification metadata only.",
        variant="info",
        icon="🪪",
    )

    with st.form("create_doctor_form"):
        full_name = st.text_input("Doctor Full Name")
        council_reg = st.text_input("Medical Council Registration Number (e.g. KMC-45210)")
        email = st.text_input("Doctor Email")
        phone = st.text_input("Doctor Phone (optional if email provided)")
        validity_days = st.number_input("Validity (days)", min_value=30, max_value=365, value=180)
        submitted = st.form_submit_button("✅ Verify & Create Doctor Account", type="primary")

    if submitted:
        try:
            res = create_doctor_account(
                session,
                full_name=full_name,
                council_reg_number=council_reg,
                email=email or None,
                phone=phone or None,
                validity_days=int(validity_days),
            )
            render_banner(
                f"Doctor #{res['doctor_user_id']} created (expires {res['expires_on']}).",
                variant="normal",
                icon="✅",
            )
            render_banner(
                f"One-time temporary password (doctor must change on first login): {res['temporary_password']}",
                variant="caution",
                icon="🔑",
            )
        except (AuthenticationError, AuthorizationError, ValueError) as exc:
            render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    st.divider()
    st.subheader("Registered Doctors & In-Person Renewal")
    try:
        doctors = list_doctors_for_admin(session)
        if doctors:
            st.dataframe(pd.DataFrame(doctors), use_container_width=True, hide_index=True)
            doc_choices = {
                f"#{d['id']} - {d['full_name']} ({d['council_reg_number']}) | locked={bool(d['is_locked'])}": int(d["id"])
                for d in doctors
            }
            sel_doc = st.selectbox("Select Doctor to Renew (+6 Months)", list(doc_choices.keys()))
            if st.button("🔄 Renew Selected Doctor In Person", key="admin_renew_btn"):
                renewed = renew_doctor_account(session, doc_choices[sel_doc])
                render_banner(
                    f"Renewed doctor #{renewed['doctor_user_id']} until {renewed['expires_on']}.",
                    variant="normal",
                    icon="✅",
                )
                st.rerun()
        else:
            st.caption("No doctors registered yet.")
    except (AuthenticationError, AuthorizationError, ValueError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")


def _render_assignments_tab(session: AuthSession) -> None:
    st.subheader("🔗 Doctor ↔ Patient Assignments")
    st.caption("Doctors can view only patients actively assigned to them.")

    try:
        doctors = [d for d in list_doctors_for_admin(session) if not d["is_locked"] and d["is_active"]]
        patients = list_patients_for_assignment(session)
        if not doctors or not patients:
            st.info("Need at least one active doctor and one registered patient to assign.")
        else:
            doc_map = {f"#{d['id']} {d['full_name']} ({d['council_reg_number']})": int(d["id"]) for d in doctors}
            pat_map = {f"{p['patient_code']} - {p['full_name']}": int(p["patient_id"]) for p in patients}

            doc_label = st.selectbox("Doctor", list(doc_map.keys()), key="assign_doc_sel")
            pat_label = st.selectbox("Patient", list(pat_map.keys()), key="assign_pat_sel")

            b1, b2 = st.columns(2)
            with b1:
                if st.button("✅ Assign Doctor", type="primary", key="assign_btn"):
                    assign_doctor_to_patient(
                        session,
                        doctor_user_id=doc_map[doc_label],
                        patient_id=pat_map[pat_label],
                    )
                    st.success("Assignment saved.")
                    st.rerun()
            with b2:
                if st.button("🚫 Unassign", type="secondary", key="unassign_btn"):
                    unassign_doctor_from_patient(
                        session,
                        doctor_user_id=doc_map[doc_label],
                        patient_id=pat_map[pat_label],
                    )
                    st.info("Assignment deactivated.")
                    st.rerun()

        assignments = list_doctor_assignments(session)
        if assignments:
            st.dataframe(pd.DataFrame(assignments), use_container_width=True, hide_index=True)
    except (AuthenticationError, AuthorizationError, ValueError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")


def _render_six_month_review_tab(session: AuthSession) -> None:
    st.subheader("📅 6-Month System & Compliance Review")
    settings = get_settings()
    st.caption(
        f"Retention policy: `RETENTION_DAYS={settings.retention_days}`, "
        f"`RETENTION_NOTICE_DAYS={settings.retention_notice_days}` (configurable for DPDP Act 2023)."
    )

    try:
        summary = get_six_month_review_summary(session)
    except (AuthenticationError, AuthorizationError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")
        return

    if summary["expiring_or_expired_doctors"]:
        st.markdown("**Expiring or Locked Doctor Accounts**")
        st.dataframe(
            pd.DataFrame(summary["expiring_or_expired_doctors"]),
            use_container_width=True,
            hide_index=True,
        )

    st.markdown("**Anonymised Aggregate Screening Counts (Zero PII)**")
    if summary["anonymised_stats"]:
        st.dataframe(pd.DataFrame(summary["anonymised_stats"]), use_container_width=True, hide_index=True)
    else:
        st.caption("No real screening statistics recorded yet.")

    with st.form("record_6month_review_form"):
        notes = st.text_area("Review Notes (renewals checked, backups verified)")
        save_review = st.form_submit_button("✅ Complete & Log 6-Month Review", type="primary")
    if save_review:
        review_id = record_admin_review(session, notes=notes)
        st.success(f"6-Month Review #{review_id} recorded.")
        st.rerun()

    if summary["past_reviews"]:
        st.markdown("**Previous Review Sign-Offs**")
        st.dataframe(pd.DataFrame(summary["past_reviews"]), use_container_width=True, hide_index=True)


def _render_retention_tab(session: AuthSession) -> None:
    st.subheader("🗑️ Case Lifecycle & Daily Cleanup Job")
    try:
        cases = list_case_lifecycle_summary(session)
        if cases:
            st.dataframe(pd.DataFrame(cases), use_container_width=True, hide_index=True)
            open_cases = [c for c in cases if c["case_status"] == "open"]
            if open_cases:
                case_map = {
                    f"Report #{c['report_id']} ({c['patient_code']} | {c['body_part']})": int(c["report_id"])
                    for c in open_cases
                }
                sel = st.selectbox("Select Open Case to Close", list(case_map.keys()))
                confirm_close = st.checkbox(
                    "Confirm closing case (starts retention countdown)", key="admin_confirm_close"
                )
                if st.button("Close Selected Case", disabled=not confirm_close):
                    closed = close_case(session, case_map[sel])
                    st.success(f"Case closed. Scheduled delete_after: `{closed['delete_after']}`")
                    st.rerun()
        else:
            st.caption("No screening cases in database.")
    except (AuthenticationError, AuthorizationError, ValueError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")

    st.divider()
    render_banner(
        "Running cleanup locks expired doctors, sends 30-day notices, and permanently purges expired records & images.",
        variant="caution",
        icon="⚠️",
    )
    confirm_purge = st.checkbox(
        "Confirm running daily retention & hard-deletion cleanup now",
        key="admin_confirm_cleanup",
    )
    if st.button("🧹 Run Daily Cleanup Job Now", type="primary", disabled=not confirm_purge):
        summary = run_daily_cleanup()
        with get_db(get_settings().database_url) as db:
            log_audit_event(
                db,
                actor_user_id=session.user_id,
                actor_role="system_admin",
                action="ADMIN_MANUAL_CLEANUP_TRIGGERED",
                details=summary,
            )
        st.success("Daily cleanup completed.")
        st.json(summary)


def _render_audit_tab(session: AuthSession) -> None:
    st.subheader("📜 Security & Admin Audit Log (No PII)")
    action_filter = st.text_input("Filter by exact action (or ALL)", value="ALL")
    role_filter = st.selectbox(
        "Filter by actor role",
        ["ALL", "patient", "doctor", "verification_admin", "system_admin", "system_cron", "anonymous"],
    )

    try:
        logs = get_audit_logs(
            session,
            action_filter=action_filter.strip() or "ALL",
            role_filter=role_filter,
            limit=150,
        )
        if logs:
            st.dataframe(pd.DataFrame(logs), use_container_width=True, hide_index=True)
        else:
            st.caption("No matching audit log entries.")
    except (AuthenticationError, AuthorizationError) as exc:
        render_banner(friendly_error_message(exc), variant="caution", icon="⚠️")


def render_admin_page(session: AuthSession) -> None:
    """Render counts-only Admin Portal separated by verification_admin and system_admin."""
    st.header("🛡️ Administration & Compliance")
    subrole = session.admin_subrole or "admin"
    st.caption(f"Signed in as `{subrole}` — counts & metadata only (patient images restricted).")

    _render_counts_dashboard(session)

    if subrole == "verification_admin":
        tabs = st.tabs(["Doctor Creation & Renewal", "Assignments", "6-Month Review", "Audit Log"])
        with tabs[0]:
            _render_verification_tab(session)
        with tabs[1]:
            _render_assignments_tab(session)
        with tabs[2]:
            _render_six_month_review_tab(session)
        with tabs[3]:
            _render_audit_tab(session)
    else:
        tabs = st.tabs(["6-Month Review", "Retention & Cleanup", "Assignments", "Audit Log"])
        with tabs[0]:
            _render_six_month_review_tab(session)
        with tabs[1]:
            _render_retention_tab(session)
        with tabs[2]:
            _render_assignments_tab(session)
        with tabs[3]:
            _render_audit_tab(session)
