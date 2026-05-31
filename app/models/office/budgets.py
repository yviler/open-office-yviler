from flask_login import UserMixin

from app import db


class BudgetCycle(UserMixin, db.Model):
    __tablename__ = "budget_cycles"
    __table_args__ = {"schema": "office"}

    cycle_id = db.Column(db.Integer, primary_key=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    budget_amount = db.Column(db.Numeric(14, 2), nullable=False)
    opening_carryover = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    note = db.Column(db.Text)

    adjustments = db.relationship(
        "BudgetAdjustment",
        back_populates="cycle",
        cascade="all, delete-orphan",
    )
    purchases = db.relationship("Purchase", back_populates="cycle")

    def __repr__(self):
        return f"<BudgetCycle {self.cycle_id} {self.start_date} - {self.end_date}>"


class BudgetAdjustment(db.Model):
    __tablename__ = "budget_adjustments"
    __table_args__ = {"schema": "office"}

    adjustment_id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False)
    cycle_id = db.Column(
        db.Integer,
        db.ForeignKey("office.budget_cycles.cycle_id"),
        nullable=False,
    )
    type = db.Column(db.Text, nullable=False)  # 'misc_spend','refund', ...
    delta_available = db.Column(db.Numeric(14, 2), nullable=False)
    description = db.Column(db.Text)

    cycle = db.relationship("BudgetCycle", back_populates="adjustments")

    def __repr__(self):
        return f"<BudgetAdjustment {self.adjustment_id} {self.type} {self.delta_available}>"
