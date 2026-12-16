"""Integration tests for FastAPI endpoints, SQLite persistence, and human review flow."""

from fastapi.testclient import TestClient

from app.main import app


def _setup_test_env(monkeypatch, tmp_path):
    db_file = tmp_path / "test_promocheck.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    # Force deterministic fallback mode during tests so no external API call is made
    monkeypatch.setenv("OPENAI_API_KEY", "")
    return db_file


def test_demo_load_and_process_pending_without_llm_key(monkeypatch, tmp_path):
    _setup_test_env(monkeypatch, tmp_path)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["llm_configured"] is False

        demo_resp = client.post("/demo/load")
        assert demo_resp.status_code == 200
        data = demo_resp.json()
        assert data["imported_count"] == 6
        assert data["status_counts"] == {
            "Ready": 2,
            "Needs Fix": 2,
            "Needs Merchant Confirmation": 2,
        }

        process_resp = client.post("/campaigns/process-pending")
        assert process_resp.status_code == 200
        proc = process_resp.json()
        assert proc["processed_count"] == 4
        assert proc["skipped_ready_count"] == 2
        assert set(proc["needs_review_campaign_ids"]) == {
            "CMP-2003",
            "CMP-2004",
            "CMP-2005",
            "CMP-2006",
        }


def test_human_review_approve_edit_reject_persists_history(monkeypatch, tmp_path):
    _setup_test_env(monkeypatch, tmp_path)

    with TestClient(app) as client:
        client.post("/demo/load")
        client.post("/campaigns/process-pending")

        # 1. Approve draft for CMP-2003
        approve_resp = client.post(
            "/campaigns/CMP-2003/review",
            json={
                "action": "approve",
                "reviewer_name": "Asha",
                "comment": "Looks accurate for discount check.",
            },
        )
        assert approve_resp.status_code == 200
        detail_2003 = approve_resp.json()
        assert detail_2003["review_status"] == "approved"
        assert detail_2003["qa_status"] == "Needs Merchant Confirmation"
        assert len(detail_2003["review_history"]) == 1
        assert detail_2003["review_history"][0]["action"] == "approve"

        # 2. Edit draft for CMP-2004
        custom_msg = "Hi Roast & Press team, please add Iced Matcha Latte to your menu."
        edit_resp = client.post(
            "/campaigns/CMP-2004/review",
            json={
                "action": "edit",
                "reviewer_name": "Rohan",
                "edited_message": custom_msg,
                "comment": "Shortened wording.",
            },
        )
        assert edit_resp.status_code == 200
        detail_2004 = edit_resp.json()
        assert detail_2004["review_status"] == "edited"
        assert detail_2004["latest_draft"]["draft_message"] == custom_msg
        assert detail_2004["review_history"][0]["final_message"] == custom_msg

        # 3. Reject draft for CMP-2005
        reject_resp = client.post(
            "/campaigns/CMP-2005/review",
            json={
                "action": "reject",
                "reviewer_name": "Asha",
                "comment": "Fixing dates internally without emailing merchant.",
            },
        )
        assert reject_resp.status_code == 200
        detail_2005 = reject_resp.json()
        assert detail_2005["review_status"] == "rejected"
        assert detail_2005["review_history"][0]["action"] == "reject"


def test_csv_import_validation_rejects_bad_columns(monkeypatch, tmp_path):
    _setup_test_env(monkeypatch, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/campaigns/import",
            files={"file": ("bad.csv", b"campaign_id,merchant_name\nC-1,Test", "text/csv")},
        )
        assert resp.status_code == 400
        assert "missing required column" in resp.json()["detail"].lower()


def test_review_validation_requires_edited_message_on_edit(monkeypatch, tmp_path):
    _setup_test_env(monkeypatch, tmp_path)

    with TestClient(app) as client:
        client.post("/demo/load")
        resp = client.post(
            "/campaigns/CMP-2003/review",
            json={
                "action": "edit",
                "reviewer_name": "Asha",
                "edited_message": "   ",
            },
        )
        assert resp.status_code == 400
        assert "edited_message is required" in resp.json()["detail"]
