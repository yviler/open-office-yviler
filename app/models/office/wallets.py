import datetime as dt
from app import db

class Wallet(db.Model):
    __tablename__ = "wallets"
    __table_args__ = {"schema": "office"}

    wallet_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.Text, nullable=False, unique=True)
    kind = db.Column(db.Text, nullable=False)  # 'cash', 'bank', 'virtual', 'external'
    track_balance = db.Column(db.Boolean, nullable=False, default=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.Text)

    outgoing_transactions = db.relationship(
        "WalletTransaction",
        foreign_keys="WalletTransaction.from_wallet_id",
        back_populates="from_wallet",
    )
    incoming_transactions = db.relationship(
        "WalletTransaction",
        foreign_keys="WalletTransaction.to_wallet_id",
        back_populates="to_wallet",
    )

    bill_payments = db.relationship("BillPayment", back_populates="wallet")
    payroll_lines = db.relationship("PayrollLine", back_populates="wallet")
    employee_loan_payments = db.relationship(
        "EmployeeLoanPayment", back_populates="wallet"
    )

    def __repr__(self):
        return f"<Wallet {self.wallet_id} {self.name} ({self.kind}) {self.is_active}>"

class WalletTransaction(db.Model):
    __tablename__ = "wallet_transactions"
    __table_args__ = {"schema": "office"}

    tx_id = db.Column(db.Integer, primary_key=True)
    tx_date = db.Column(db.Date, nullable=False, default=dt.date.today)

    from_wallet_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallets.wallet_id"),
        nullable=True,
    )
    to_wallet_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallets.wallet_id"),
        nullable=True,
    )

    amount = db.Column(db.Numeric(14, 2), nullable=False)
    type = db.Column(db.Text, nullable=False)  # 'transfer','pasar','bill_payment',...
    description = db.Column(db.Text)
    source_table = db.Column(db.Text)
    source_id = db.Column(db.Integer)

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    created_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )

    from_wallet = db.relationship(
        "Wallet",
        foreign_keys=[from_wallet_id],
        back_populates="outgoing_transactions",
    )
    to_wallet = db.relationship(
        "Wallet",
        foreign_keys=[to_wallet_id],
        back_populates="incoming_transactions",
    )

    created_by = db.relationship("OfficeUser", back_populates="wallet_transactions")

    bill_payments = db.relationship("BillPayment", back_populates="tx")
    payroll_lines = db.relationship("PayrollLine", back_populates="tx")
    employee_loan_payments = db.relationship(
        "EmployeeLoanPayment", back_populates="tx"
    )

    def __repr__(self):
        return f"<WalletTx {self.tx_id} {self.type} {self.amount}>"
