from sqlalchemy.dialects.postgresql import JSONB

from app import db


class ApprovalRequest(db.Model):
    __tablename__ = "approval_requests"
    __table_args__ = {"schema": "office"}

    request_id = db.Column(db.Integer, primary_key=True)
    entity_type = db.Column(db.Text, nullable=False)
    entity_id = db.Column(db.Integer, nullable=False)
    action = db.Column(db.Text, nullable=False)
    old_data = db.Column(JSONB)
    new_data = db.Column(JSONB)
    status = db.Column(db.Text, nullable=False, default="pending")
    requested_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )
    requested_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    reviewed_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )
    reviewed_at = db.Column(db.DateTime(timezone=True))
    review_note = db.Column(db.Text)

    requested_by = db.relationship(
        "OfficeUser",
        foreign_keys=[requested_by_user_id],
    )
    reviewed_by = db.relationship(
        "OfficeUser",
        foreign_keys=[reviewed_by_user_id],
    )

    def __repr__(self):
        return f"<ApprovalRequest {self.request_id} {self.entity_type}:{self.entity_id} {self.status}>"
