"""Organisation (tenant) - spec Part 0.1."""
from app.extensions import db
from app.models.base import BaseModel, GUID


class Organisation(BaseModel):
    __tablename__ = "organisation"

    name = db.Column(db.String(200), nullable=False)
    legal_name = db.Column(db.String(200))
    org_code = db.Column(db.String(50), unique=True, nullable=False, index=True)
    logo_url = db.Column(db.String(500))
    primary_contact_name = db.Column(db.String(120))
    primary_contact_email = db.Column(db.String(120))
    primary_contact_phone = db.Column(db.String(30))
    registered_address = db.Column(db.Text)
    affiliation_cert_number = db.Column(db.String(120))
    affiliation_valid_till = db.Column(db.Date)
    # its leave policy: a PDF the org admin uploads (and replaces); trainers
    # and coordinators read it from the Leave Policy page (api/leave_policy.py)
    leave_policy_url = db.Column(db.String(500))
    leave_policy_name = db.Column(db.String(200))
    leave_policy_updated_at = db.Column(db.DateTime)
    leave_policy_updated_by = db.Column(GUID())

    @property
    def initials(self):
        """'Sahyog Skills Foundation' -> 'SSF' - a trainer's VTP. A word already
        in capitals ('RNAF') is kept whole; 'of', 'and', '&' ... are skipped."""
        import re
        words = [w for w in re.findall(r"[A-Za-z]+", self.name or "")
                 if w.lower() not in ("of", "and", "the", "for", "in")]
        return "".join(w if len(w) > 1 and w.isupper() else w[0].upper() for w in words)

    def __repr__(self):
        return f"<Organisation {self.org_code}>"
