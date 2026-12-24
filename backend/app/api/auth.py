"""Authentication - JWT access + refresh, rate-limited - spec Part 7.8."""
from datetime import datetime, timedelta

from flask import Blueprint, request, jsonify, abort
from flask_jwt_extended import (
    create_access_token, create_refresh_token, jwt_required, get_jwt_identity,
)

from app.extensions import db, limiter
from app.models.user import User
from app.rbac import login_required, current_user
from app.rbac.decorators import SWITCHED_OFF
from app.rbac.roles import ROLE_LABELS, Role
from app.services import audit
from app.utils.security import validate_password
from app.services.cache import cached_json

bp = Blueprint("auth", __name__, url_prefix="/api/auth")

MAX_FAILED = 5
LOCK_MINUTES = 15
# who gets a locked-out trainer back in (a district manager resets it from Trainers)
ASK_FOR_RESET = "or ask your coordinator to reset your password"


def _password_ok(user, password):
    """The password as typed - or without spaces around it, as a password
    pasted from a message or a spreadsheet often has."""
    if user.check_password(password):
        return True
    trimmed = password.strip()
    return bool(trimmed) and trimmed != password and user.check_password(trimmed)


@bp.post("/login")
@limiter.limit("10 per minute")
def login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    user = db.session.query(User).filter(
        User.email == email, User.is_deleted.is_(False)
    ).first()

    # account lockout after repeated failures (brute-force protection)
    if user and user.locked_until and user.locked_until > datetime.utcnow():
        mins = int((user.locked_until - datetime.utcnow()).total_seconds() // 60) + 1
        abort(429, description=f"This login is locked after {MAX_FAILED} wrong passwords. "
                               f"Try again in {mins} minute{'s' if mins != 1 else ''}, {ASK_FOR_RESET}.")

    if user is None or not _password_ok(user, password):
        if user is None:
            abort(401, description="Invalid email or password.")
        # each wrong password says how many are left before the lock - so a
        # trainer stops and asks for a reset instead of locking themselves out
        user.failed_attempts = (user.failed_attempts or 0) + 1
        if user.failed_attempts >= MAX_FAILED:
            user.locked_until = datetime.utcnow() + timedelta(minutes=LOCK_MINUTES)
            user.failed_attempts = 0
            db.session.commit()
            abort(429, description=f"That was the {MAX_FAILED}th wrong password: this login is locked for "
                                   f"{LOCK_MINUTES} minutes. Try again after that, {ASK_FOR_RESET}.")
        left = MAX_FAILED - user.failed_attempts
        db.session.commit()
        abort(401, description=f"Invalid email or password. {left} more wrong "
                               f"{'try' if left == 1 else 'tries'} and this login is locked for {LOCK_MINUTES} minutes.")

    if user.status != "active":
        abort(403, description="Account is not active")

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = datetime.utcnow()
    db.session.commit()

    identity = str(user.id)
    return jsonify({
        "access_token": create_access_token(identity=identity),
        "refresh_token": create_refresh_token(identity=identity),
        "user": user.public_dict(),
    })


@bp.post("/refresh")
@jwt_required(refresh=True)
def refresh():
    """A new access token - only while the account is still on: a deleted
    trainer's 14-day refresh token stops working the moment they're removed."""
    uid = get_jwt_identity()
    user = db.session.get(User, uid)
    if user is None or user.is_deleted or user.status != "active":
        abort(401, description=SWITCHED_OFF)
    return jsonify({"access_token": create_access_token(identity=uid)})


@bp.get("/me")
@login_required
@cached_json("me", ttl=300)
def me():
    user = current_user()
    org = None
    if user.organisation_id:
        from app.models.organisation import Organisation
        o = db.session.get(Organisation, user.organisation_id)
        if o:
            org = {"id": str(o.id), "name": o.name, "org_code": o.org_code, "logo_url": o.logo_url}
    return jsonify({
        "user": user.public_dict(),
        "role_label": ROLE_LABELS.get(Role(user.role), user.role),
        "organisation": org,
    })


@bp.post("/change-password")
@login_required
def change_password():
    """Anyone signed in sets a new password for themselves (My Profile). Being
    signed in is the proof asked for - not their current password; if someone
    is locked out, their admin resets it from Users & Access."""
    user = current_user()
    data = request.get_json(silent=True) or {}
    new = data.get("new_password") or ""
    ok, msg = validate_password(new)
    if not ok:
        abort(400, description=msg)
    user.set_password(new)
    user.must_change_password = False
    audit.record(user, "update", "app_user", user.id, after={"password": "changed"})
    db.session.commit()
    return jsonify({"changed": True})
