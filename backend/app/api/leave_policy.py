"""The organisation's leave policy: one PDF, uploaded (and replaced) by the
org admin, read by trainers and coordinators from the Leave Policy page.

GET  /api/leave-policy   VT, DM, OA: a link to open the PDF, its name, and
                         when (and by whom) it was last changed
PUT  /api/leave-policy   OA: {key, name} - a PDF already uploaded through
                         /uploads/presign takes the old one's place

A replaced PDF is never deleted from storage: the audit log keeps its key.
"""
from datetime import datetime

from flask import Blueprint, abort, jsonify, request

from app.extensions import db
from app.models.organisation import Organisation
from app.models.user import User
from app.rbac import current_user, login_required
from app.rbac.roles import Role
from app.services import audit, storage

bp = Blueprint("leave_policy", __name__, url_prefix="/api/leave-policy")

READERS = {Role.TRAINER.value, Role.DISTRICT_MANAGER.value, Role.ORG_ADMIN.value}


def _org(user):
    org = db.session.get(Organisation, user.organisation_id) if user.organisation_id else None
    if org is None:
        abort(404, description="Your login isn't linked to an organisation.")
    return org


def _shown(org):
    if not org.leave_policy_url:
        return {"url": None, "name": None, "updated_at": None, "updated_by_name": None}
    try:
        url = storage.presign_download(org.leave_policy_url)
    except Exception:  # storage not configured: the page says it can't be opened
        url = None
    by = db.session.get(User, org.leave_policy_updated_by) if org.leave_policy_updated_by else None
    return {
        "url": url,
        "name": org.leave_policy_name,
        "updated_at": org.leave_policy_updated_at.isoformat() if org.leave_policy_updated_at else None,
        "updated_by_name": by.full_name if by else None,
    }


@bp.get("")
@login_required
def show():
    user = current_user()
    if user.role not in READERS:
        abort(403, description="The leave policy is for the trainers, the coordinators and the org admin.")
    return jsonify(_shown(_org(user)))


@bp.put("")
@login_required
def replace():
    user = current_user()
    if user.role != Role.ORG_ADMIN.value:
        abort(403, description="Only the org admin uploads the leave policy.")
    org = _org(user)
    data = request.get_json(silent=True) or {}
    key = str(data.get("key") or "").strip()
    if not key.startswith("uploads/") or not key.split("?")[0].lower().endswith(".pdf"):
        abort(400, description="The leave policy must be a PDF.")
    name = (str(data.get("name") or "").strip() or key.rsplit("/", 1)[-1])[:200]

    first = not org.leave_policy_url
    before = None if first else {"name": org.leave_policy_name, "file_url": org.leave_policy_url}
    org.leave_policy_url, org.leave_policy_name = key, name
    org.leave_policy_updated_at, org.leave_policy_updated_by = datetime.utcnow(), user.id
    audit.record(user, "create" if first else "update", "leave_policy", org.id,
                 before=before, after={"name": name, "file_url": key})
    db.session.commit()
    return jsonify(_shown(org))
