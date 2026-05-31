from app import db


class Item(db.Model):
    __tablename__ = "items"
    __table_args__ = {"schema": "office"}

    item_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.Text, unique=True, nullable=False)
    unit_default = db.Column(db.Text)

    vendor_items = db.relationship("VendorItem", back_populates="item")
    purchase_lines = db.relationship("PurchaseLine", back_populates="item")

    def __repr__(self):
        return f"<Item {self.item_id} {self.name}>"


class Category(db.Model):
    __tablename__ = "categories"
    __table_args__ = {"schema": "office"}

    category_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.Text, nullable=False)
    scope = db.Column(db.Text, nullable=False)  # 'pasar','bill','vendor','employee','general'
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.Text)

    purchase_lines = db.relationship("PurchaseLine", back_populates="category")
    bills = db.relationship("Bill", back_populates="category")

    def __repr__(self):
        return f"<Category {self.category_id} {self.scope}:{self.name}>"


class Purchase(db.Model):
    __tablename__ = "purchases"
    __table_args__ = {"schema": "office"}

    purchase_id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False)
    source = db.Column(db.Text, nullable=False)  # 'garden','market','other','cashier'
    is_draft = db.Column(db.Boolean, nullable=False, default=False)

    cycle_id = db.Column(
        db.Integer,
        db.ForeignKey("office.budget_cycles.cycle_id"),
        nullable=True,
    )
    note = db.Column(db.Text)
    created_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )

    lines = db.relationship(
        "PurchaseLine",
        back_populates="purchase",
        cascade="all, delete-orphan",
    )

    cycle = db.relationship("BudgetCycle", back_populates="purchases")
    created_by = db.relationship("OfficeUser")

    def __repr__(self):
        return f"<Purchase {self.purchase_id} {self.date} {self.source}>"


class PurchaseLine(db.Model):
    __tablename__ = "purchase_lines"
    __table_args__ = {"schema": "office"}

    line_id = db.Column(db.Integer, primary_key=True)

    purchase_id = db.Column(
        db.Integer,
        db.ForeignKey("office.purchases.purchase_id", ondelete="CASCADE"),
        nullable=False,
    )
    item_id = db.Column(
        db.Integer,
        db.ForeignKey("office.items.item_id"),
        nullable=True,
    )
    item_name = db.Column(db.Text)   # denormalized at time of purchase
    unit = db.Column(db.Text)
    qty = db.Column(db.Numeric(14, 3), nullable=False, default=0)
    price = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    note = db.Column(db.Text)

    category_id = db.Column(
        db.Integer,
        db.ForeignKey("office.categories.category_id"),
        nullable=True,
    )
    created_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )

    purchase = db.relationship("Purchase", back_populates="lines")
    item = db.relationship("Item", back_populates="purchase_lines", lazy="joined")
    category = db.relationship("Category", back_populates="purchase_lines")
    created_by = db.relationship("OfficeUser")

    @property
    def total(self):
        return (self.qty or 0) * (self.price or 0)

    def __repr__(self):
        return f"<PurchaseLine {self.line_id} {self.item_name} {self.qty}x{self.price}>"
