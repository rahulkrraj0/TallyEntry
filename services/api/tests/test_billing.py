from datetime import datetime, timedelta, timezone
import re
import uuid

from tests.conftest import uid

def test_signup_accepts_optional_referral_code(api):
    org_id = api.get("/auth/me").json()["organization"]["id"]
    referral_code = api.get("/billing").json()["referral_code"]
    assert re.fullmatch(r"[A-Z0-9]{6}", referral_code)

    import httpx

    with httpx.Client(base_url=str(api.base_url), timeout=15) as referred:
        response = referred.post(
            "/auth/register",
            json={
                "full_name": "Referred User",
                "organization_name": "Referred Org",
                "email": f"referred-{uuid.uuid4().hex[:8]}@example.com",
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
                "referral_code": referral_code.lower(),
            },
        )
        assert response.status_code == 201, response.text
        assert response.json()["user"]["contact_phone"] == "9876543210"
        billing = referred.get("/billing")
        assert billing.status_code == 200
        assert re.fullmatch(r"[A-Z0-9]{6}", billing.json()["referral_code"])
        assert billing.json()["status"] == "trial_pending"
        assert billing.json()["trial_days"] == 5
        assert billing.json()["starts_at"] is None
        assert billing.json()["expires_at"] is None
    assert api.get("/billing").json()["organization_id"] == org_id


def test_trial_allows_subscription_gated_access_until_expiration(api, db_exec_function):
    import asyncio

    from app.core.database import SessionLocal
    from app.core.dependencies import _check_active_subscription

    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        """update organization_subscriptions
           set status = 'trial', expires_at = :expires_at where organization_id = :org_id""",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).replace(tzinfo=None),
        org_id=org_id.replace("-", ""),
    )

    async def has_access():
        async with SessionLocal() as session:
            return await _check_active_subscription(session, uuid.UUID(org_id))

    assert asyncio.run(has_access()) is True


def test_expired_trial_blocks_subscription_gated_access(api, db_exec_function):
    import asyncio

    from app.core.database import SessionLocal
    from app.core.dependencies import _check_active_subscription

    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        """update organization_subscriptions
           set status = 'trial', expires_at = :expires_at where organization_id = :org_id""",
        expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).replace(tzinfo=None),
        org_id=org_id.replace("-", ""),
    )
    assert api.get("/billing").json()["status"] == "expired"

    async def has_access():
        async with SessionLocal() as session:
            return await _check_active_subscription(session, uuid.UUID(org_id))

    assert asyncio.run(has_access()) is False


def test_signup_requires_mobile_number(server):
    import httpx

    with httpx.Client(base_url=server + "/api/v1", timeout=15) as client:
        response = client.post(
            "/auth/register",
            json={
                "full_name": "Missing Phone",
                "organization_name": "Missing Phone Org",
                "email": f"missing-phone-{uuid.uuid4().hex[:8]}@example.com",
                "password": "Valid-Passw0rd",
            },
        )
    assert response.status_code == 422


def test_admin_audit_paginates_newest_entries_first(api, db_exec_function):
    from app.core.config import get_settings

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    me = api.get("/auth/me").json()
    admin_email = me["user"]["email"]
    admin_id = me["user"]["id"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        settings.platform_admin_emails = [admin_email]
        for index in range(30):
            entry_id = uuid.uuid4()
            db_exec_function(
                """insert into platform_admin_audit
                   (id, actor_user_id, organization_id, payment_id, target_user_id, action, reason, created_at)
                   values (:id, :actor, null, null, null, :action, :reason, :created)""",
                id=entry_id.hex,
                actor=admin_id.replace("-", ""),
                action="test_audit_entry",
                reason=f"entry-{index:02}",
                created=now + timedelta(seconds=index - 30),
            )

        first = api.get("/billing/admin/audit?limit=25&offset=0")
        second = api.get("/billing/admin/audit?limit=25&offset=25")
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json()["total"] >= 30
        assert len(first.json()["items"]) == 25
        assert len(second.json()["items"]) >= 5
        assert first.json()["items"][0]["reason"] == "entry-29"
        assert second.json()["items"][0]["reason"] == "entry-04"
    finally:
        settings.platform_admin_emails = previous_admin_emails


def test_admin_soft_deletes_non_owner_and_preserves_audit_and_organization_data(api, db_exec_function):
    from app.core.config import get_settings
    from app.domains.auth.passwords import hash_password

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    me = api.get("/auth/me").json()
    admin_email = me["user"]["email"]
    admin_id = me["user"]["id"]
    org_id = me["organization"]["id"]
    target_id = uuid.uuid4()
    target_email = f"member-{target_id.hex[:8]}@example.com"
    try:
        settings.platform_admin_emails = [admin_email]
        db_exec_function(
            """insert into users
               (id, email, password_hash, full_name, contact_phone, is_active, created_at)
               values (:id, :email, :password_hash, :full_name, :phone, true, :created_at)""",
            id=target_id.hex,
            email=target_email,
            password_hash=hash_password("Valid-Passw0rd"),
            full_name="Organization Member",
            phone="9876543210",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db_exec_function(
            """insert into organization_members (id, organization_id, user_id, role, created_at)
               values (:id, :organization_id, :user_id, 'member', :created_at)""",
            id=uuid.uuid4().hex,
            organization_id=org_id.replace("-", ""),
            user_id=target_id.hex,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )

        deleted = api.request(
            "DELETE",
            f"/billing/admin/users/{target_id}",
            json={"reason": "User requested account removal"},
        )
        assert deleted.status_code == 200, deleted.text
        assert "records were retained" in deleted.json()["message"]
        row = next(item for item in api.get("/billing/admin/overview").json()["users"] if item["user_id"] == str(target_id))
        assert row["is_deleted"] is True
        assert row["is_active"] is False
        audit = api.get("/billing/admin/audit?limit=25&offset=0").json()
        assert any(item["action"] == "user_deleted" and item["target_user_id"] == str(target_id) for item in audit["items"]), audit["items"]
        organization = next(item for item in api.get("/billing/admin/overview").json()["organizations"] if item["organization_id"] == org_id)
        assert organization["member_count"] >= 2
    finally:
        settings.platform_admin_emails = previous_admin_emails


def test_admin_cannot_delete_account_that_owns_an_organization(api, db_exec_function):
    from app.core.config import get_settings
    from app.domains.auth.passwords import hash_password

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    me = api.get("/auth/me").json()
    email = me["user"]["email"]
    org_id = me["organization"]["id"]
    target_id = uuid.uuid4()
    try:
        settings.platform_admin_emails = [email]
        db_exec_function(
            """insert into users
               (id, email, password_hash, full_name, is_active, created_at)
               values (:id, :email, :password_hash, :full_name, true, :created_at)""",
            id=target_id.hex,
            email=f"owner-{target_id.hex[:8]}@example.com",
            password_hash=hash_password("Valid-Passw0rd"),
            full_name="Organization Owner",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db_exec_function(
            """insert into organization_members (id, organization_id, user_id, role, created_at)
               values (:id, :organization_id, :user_id, 'owner', :created_at)""",
            id=uuid.uuid4().hex,
            organization_id=org_id.replace("-", ""),
            user_id=target_id.hex,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        response = api.request(
            "DELETE",
            f"/billing/admin/users/{target_id}",
            json={"reason": "Testing owner deletion safeguards"},
        )
        assert response.status_code == 409
        assert "Transfer organization ownership" in response.json()["detail"]
        assert api.get(f"/billing/admin/overview").status_code == 200
        assert db_exec_function(
            "select id from organization_members where organization_id = :org and role = 'owner'",
            org=org_id.replace("-", ""),
        )
    finally:
        settings.platform_admin_emails = previous_admin_emails


def test_invalid_referral_code_is_rejected(api):
    import httpx

    with httpx.Client(base_url=str(api.base_url), timeout=15) as client:
        response = client.post(
            "/auth/register",
            json={
                "full_name": "New User",
                "organization_name": "New Org",
                "email": f"invalid-referral-{uuid.uuid4().hex[:8]}@example.com",
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
                "referral_code": "ZZZZZZ",
            },
        )
    assert response.status_code == 422
    assert response.json()["detail"] == "That referral code is not valid"


def test_platform_admin_requires_allowlisted_verified_account(api):
    response = api.get("/billing/admin/overview")
    assert response.status_code == 403


def test_verified_allowlisted_platform_admin_does_not_require_mfa(api, db_exec_function):
    from app.core.config import get_settings

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    initial_session = api.get("/auth/me").json()
    email = initial_session["user"]["email"]
    expires_at = datetime.now(timezone.utc) + timedelta(days=3)
    db_exec_function(
        "update organization_subscriptions set status = 'trial', expires_at = :expires where organization_id = :org",
        expires=expires_at.replace(tzinfo=None),
        org=uid(initial_session["organization"]["id"]),
    )
    try:
        settings.platform_admin_emails = [email]
        session = api.get("/auth/me").json()

        assert session["user"]["email_verified"] is True
        assert session["user"]["mfa_enabled"] is False
        assert session["user"]["is_platform_admin"] is True

        overview = api.get("/billing/admin/overview")
        assert overview.status_code == 200, overview.text
        organization = next(
            org for org in overview.json()["organizations"] if org["organization_id"] == session["organization"]["id"]
        )
        assert organization["subscription_status"] == "trial"
        assert organization["expires_at"] is not None
        account = next(user for user in overview.json()["users"] if user["email"] == email)
        assert "contact_phone" in account
        assert organization["owner_name"] == account["full_name"]
        assert organization["owner_contact_phone"] == account["contact_phone"]
        assert any(org["id"] == organization["organization_id"] for org in account["organizations"])
    finally:
        settings.platform_admin_emails = previous_admin_emails


def test_account_cannot_accept_its_own_referral(api):
    own_code = api.get("/billing").json()["referral_code"]
    owner_email = api.get("/auth/me").json()["user"]["email"]
    import httpx
    with httpx.Client(base_url=str(api.base_url), timeout=15) as client:
        response = client.post(
            "/auth/register",
            json={
                "full_name": "Duplicate Owner",
                "organization_name": "Duplicate Org",
                "email": owner_email,
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
                "referral_code": own_code,
            },
        )
    assert response.status_code == 409


def test_owner_can_save_referral_payout_details(api):
    response = api.patch(
        "/billing/payout-details",
        json={
            "payout_upi_id": "merchant@ibl",
            "payout_contact_phone": "+91 9876543210",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["payout_upi_id"] == "merchant@ibl"
    assert response.json()["payout_contact_phone"] == "919876543210"


def test_user_can_update_own_profile(api):
    response = api.patch(
        "/auth/profile",
        json={"full_name": "  Updated User  ", "contact_phone": "+91 9876543210"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["full_name"] == "Updated User"
    assert response.json()["user"]["contact_phone"] == "919876543210"
    assert response.json()["user"]["email"] == api.get("/auth/me").json()["user"]["email"]


def test_user_profile_rejects_invalid_contact_number(api):
    response = api.patch(
        "/auth/profile",
        json={"full_name": "Updated User", "contact_phone": "123"},
    )
    assert response.status_code == 422


def test_login_reports_unknown_email_and_wrong_password(server):
    import httpx
    import uuid

    with httpx.Client(base_url=server + "/api/v1", timeout=15) as client:
        missing = client.post(
            "/auth/login",
            json={"email": "missing-login@example.com", "password": "Valid-Passw0rd"},
        )
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Email address is not registered"

        existing_email = f"login-{uuid.uuid4().hex[:8]}@example.com"
        registered = client.post(
            "/auth/register",
            json={
                "full_name": "Login Test",
                "organization_name": "Login Test Org",
                "email": existing_email,
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
            },
        )
        assert registered.status_code == 201
        existing = client.post(
            "/auth/login",
            json={"email": existing_email, "password": "Definitely-Wrong-9"},
        )
        assert existing.status_code == 401
        assert existing.json()["detail"] == "Wrong password"


def test_pending_subscription_blocks_subscription_gated_access(api, db_exec_function):
    import asyncio

    from app.core.database import SessionLocal
    from app.core.dependencies import _check_active_subscription

    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        "update organization_subscriptions set status = 'pending' where organization_id = :o",
        o=org_id.replace("-", ""),
    )

    async def has_access():
        async with SessionLocal() as session:
            return await _check_active_subscription(session, uuid.UUID(org_id))

    assert asyncio.run(has_access()) is False


def test_manual_payment_approval_and_renewal_reward(api, db_exec_function):
    import httpx

    from app.core.config import get_settings

    me = api.get("/auth/me").json()
    owner_email = me["user"]["email"]
    org_id = me["organization"]["id"]
    referrer_code = api.get("/billing").json()["referral_code"]
    db_exec_function(
        "update users set email_verified_at = :now, mfa_enabled_at = :now where email = :email",
        now=datetime.now(timezone.utc).replace(tzinfo=None),
        email=owner_email,
    )
    get_settings().platform_admin_emails = [owner_email]

    trial_expiry_value = api.get("/billing").json()["expires_at"]
    trial_expiry = datetime.fromisoformat(trial_expiry_value) if trial_expiry_value else datetime.now(timezone.utc)
    if trial_expiry.tzinfo is None:
        trial_expiry = trial_expiry.replace(tzinfo=timezone.utc)
    grant = api.post(
        f"/billing/admin/organizations/{org_id}/grant-28-days",
        json={"reason": "Manual test activation"},
    )
    assert grant.status_code == 200, grant.text
    expected_expiry = trial_expiry + timedelta(days=28)
    granted_expiry = datetime.fromisoformat(grant.json()["expires_at"])
    assert abs((granted_expiry - expected_expiry).total_seconds()) < 2

    with httpx.Client(base_url=str(api.base_url), timeout=15) as referred:
        signup = referred.post(
            "/auth/register",
            json={
                "full_name": "Referral Customer",
                "organization_name": "Referral Customer Org",
                "email": f"renewal-{uuid.uuid4().hex[:8]}@example.com",
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
                "referral_code": referrer_code,
            },
        )
        assert signup.status_code == 201, signup.text
        referred_user_id = referred.get("/auth/me").json()["user"]["id"]
        disabled = api.patch(
            f"/billing/admin/users/{referred_user_id}/active",
            json={"is_active": False, "reason": "Test account suspension"},
        )
        assert disabled.status_code == 200, disabled.text
        assert referred.get("/auth/me").status_code == 401
        enabled = api.patch(
            f"/billing/admin/users/{referred_user_id}/active",
            json={"is_active": True, "reason": "Test account restored"},
        )
        assert enabled.status_code == 200, enabled.text
        assert referred.post(
            "/auth/login",
            json={"email": signup.json()["user"]["email"], "password": "Valid-Passw0rd"},
        ).status_code == 200
        first_submission = referred.post(
            "/billing/payments", json={"payment_reference": "  first-payment-0001 "}
        )
        assert first_submission.status_code == 201
        assert first_submission.json()["payment_reference"] == "FIRST-PAYMENT-0001"
        referred_org_id = signup.json()["organization"]["id"]
        first = api.get("/billing/admin/overview").json()["payments"]
        first_payment = next(item for item in first if item["payment_reference"] == "FIRST-PAYMENT-0001")
        activated = api.post(
            f"/billing/admin/payments/{first_payment['id']}/approve", json={}
        )
        assert activated.status_code == 200, activated.text
        assert activated.json()["referral_reward_paise"] == 0
        initial_expiry = datetime.fromisoformat(activated.json()["expires_at"])

        assert referred.post(
            "/billing/payments", json={"payment_reference": "RENEWAL-PAYMENT-0002"}
        ).status_code == 201
        duplicate = api.post(
            "/billing/payments", json={"payment_reference": "RENEWAL-PAYMENT-0002"}
        )
        assert duplicate.status_code == 409
        payments = api.get("/billing/admin/overview").json()["payments"]
        renewal = next(item for item in payments if item["payment_reference"] == "RENEWAL-PAYMENT-0002")
        renewed = api.post(f"/billing/admin/payments/{renewal['id']}/approve", json={"note": "Verified manually"})
        assert renewed.status_code == 200, renewed.text
        assert renewed.json()["referral_reward_paise"] == 10000
        renewed_expiry = datetime.fromisoformat(renewed.json()["expires_at"])
        assert renewed_expiry - initial_expiry == timedelta(days=28)
        admin_data = api.get("/billing/admin/overview").json()
        assert any(
            reward["referred_organization_id"] == signup.json()["organization"]["id"]
            and reward["amount_paise"] == 10000
            for reward in admin_data["referral_rewards"]
        )
        assert any(org["organization_id"] == org_id for org in admin_data["organizations"])
        reward = next(item for item in admin_data["referral_rewards"] if item["amount_paise"] == 10000)
        payout = api.post(f"/billing/admin/rewards/{reward['id']}/mark-paid", json={})
        assert payout.status_code == 200, payout.text
        assert api.post(f"/billing/admin/rewards/{reward['id']}/mark-paid", json={}).status_code == 409
