from flask_login import UserMixin

from app import db


class OfficeUser(UserMixin, db.Model):
    """
    Users for the office app (separate from public.users used by POS).
    """

    __tablename__ = "users"
    __table_args__ = {"schema": "office"}

    user_id = db.Column(db.Integer, primary_key=True)

    def get_id(self):
        return str(self.user_id)

    username = db.Column(db.Text, nullable=False, unique=True)
    full_name = db.Column(db.Text)
    role = db.Column(db.Text, nullable=False, default="staff")  # 'admin','staff','viewer'
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    password_hash = db.Column(db.Text)

    wallet_transactions = db.relationship(
        "WalletTransaction",
        back_populates="created_by",
    )
    bills_created = db.relationship(
        "Bill",
        back_populates="created_by",
    )
    bill_attachments_uploaded = db.relationship(
        "BillAttachment",
        back_populates="uploaded_by",
    )

    def __repr__(self):
        return f"<OfficeUser {self.user_id} {self.username} ({self.role}) {self.is_active}>"
