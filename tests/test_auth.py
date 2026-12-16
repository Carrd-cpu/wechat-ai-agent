from __future__ import annotations

import pytest

from agentapp.auth import (
    AuthService,
    AuthValidationError,
    DuplicateUserError,
    hash_password,
    verify_password,
)


def test_password_hash_and_verify():
    hashed = hash_password("password123")
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password("password123", hashed)
    assert not verify_password("wrong-password", hashed)
    assert not verify_password("password123", "not-a-valid-hash")
    assert hashed != hash_password("password123")


def test_password_minimum_length():
    with pytest.raises(AuthValidationError):
        hash_password("short")


def test_seed_demo_accounts_and_authenticate(tmp_path):
    auth = AuthService(tmp_path / "state.db")
    admin = auth.authenticate("t1", "admin", "admin123")
    agent = auth.authenticate("t1", "agent", "agent123")
    assert admin and admin["role"] == "admin"
    assert agent and agent["role"] == "agent"
    assert auth.authenticate("t1", "admin", "wrong") is None
    assert auth.authenticate("missing-tenant", "admin", "admin123") is None


def test_create_tenant_user_and_duplicate(tmp_path):
    auth = AuthService(tmp_path / "state.db")
    auth.create_tenant("acme", "Acme")
    user = auth.create_user("acme", "alice", "password123", "agent")
    assert user["tenant_id"] == "acme"
    assert user["role"] == "agent"

    with pytest.raises(DuplicateUserError):
        auth.create_user("acme", "alice", "password456")

    # Same username is allowed in another tenant; login always requires tenant.
    auth.create_tenant("t2")
    auth.create_user("t2", "alice", "password123", "agent")
    assert auth.authenticate("acme", "alice", "password123")["tenant_id"] == "acme"
    assert auth.authenticate("t2", "alice", "password123")["tenant_id"] == "t2"

    with pytest.raises(AuthValidationError):
        auth.create_user("acme", "bob", "short")
    with pytest.raises(AuthValidationError):
        auth.create_user("acme", "bob", "password123", "owner")
    with pytest.raises(AuthValidationError):
        auth.create_user("missing", "bob", "password123")


def test_session_lifecycle_and_password_change(tmp_path):
    auth = AuthService(tmp_path / "state.db")
    user = auth.authenticate("t1", "agent", "agent123")
    session = auth.create_session(user["id"], "t1")
    context = auth.get_session(session["token"])
    assert context["tenant_id"] == "t1"
    assert context["csrf_token"] == session["csrf_token"]
    assert context["role"] == "agent"

    auth.revoke_session(session["token"])
    assert auth.get_session(session["token"]) is None

    session2 = auth.create_session(user["id"], "t1")
    assert auth.set_password("t1", "agent", "newpassword123")
    # Password change revokes existing sessions.
    assert auth.get_session(session2["token"]) is None
    assert auth.authenticate("t1", "agent", "agent123") is None
    assert auth.authenticate("t1", "agent", "newpassword123") is not None


def test_expired_session_is_rejected(tmp_path):
    auth = AuthService(tmp_path / "state.db", session_ttl_seconds=-1)
    user = auth.authenticate("t1", "agent", "agent123")
    session = auth.create_session(user["id"], "t1")
    assert auth.get_session(session["token"]) is None
