from app import db


class Vendor(db.Model):
    __tablename__ = "vendors"
    __table_args__ = {"schema": "office"}

    vendor_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.Text, nullable=False, unique=True)
    contact_person = db.Column(db.Text)
    phone = db.Column(db.Text)
    address = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.Text)

    items = db.relationship(
        "VendorItem",
        back_populates="vendor",
        cascade="all, delete-orphan",
    )
    bills = db.relationship("Bill", back_populates="vendor")
    credits = db.relationship("VendorCredit", back_populates="vendor")

    def __repr__(self):
        return f"<Vendor {self.vendor_id} {self.name}>"


class VendorItem(db.Model):
    __tablename__ = "vendor_items"
    __table_args__ = {"schema": "office"}

    vendor_item_id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(
        db.Integer,
        db.ForeignKey("office.vendors.vendor_id"),
        nullable=False,
    )
    item_id = db.Column(
        db.Integer,
        db.ForeignKey("office.items.item_id"),
        nullable=True,
    )
    item_name = db.Column(db.Text)   # optional override / free text
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    default_price = db.Column(db.Numeric(14, 2))
    stock_group = db.Column(db.Text)

    vendor = db.relationship("Vendor", back_populates="items")
    item = db.relationship("Item", back_populates="vendor_items")

    def __repr__(self):
        return f"<VendorItem {self.vendor_item_id} vendor={self.vendor_id} item={self.item_id}>"


class Bill(db.Model):
    __tablename__ = "bills"
    __table_args__ = {"schema": "office"}

    bill_id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(
        db.Integer,
        db.ForeignKey("office.vendors.vendor_id"),
        nullable=True,
    )
    category_id = db.Column(
        db.Integer,
        db.ForeignKey("office.categories.category_id"),
        nullable=True,
    )

    bill_date = db.Column(db.Date, nullable=False)
    due_date = db.Column(db.Date)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    currency = db.Column(db.Text, nullable=False, default="IDR")
    description = db.Column(db.Text)

    status = db.Column(db.Text, nullable=False, default="unpaid")  # unpaid/partial/paid/cancelled
    has_document = db.Column(db.Boolean, nullable=False, default=False)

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

    vendor = db.relationship("Vendor", back_populates="bills")
    category = db.relationship("Category", back_populates="bills")
    created_by = db.relationship("OfficeUser", back_populates="bills_created")

    payments = db.relationship(
        "BillPayment",
        back_populates="bill",
        cascade="all, delete-orphan",
    )
    attachments = db.relationship(
        "BillAttachment",
        back_populates="bill",
        cascade="all, delete-orphan",
    )

    def __repr__(self):
        return f"<Bill {self.bill_id} {self.amount} {self.status}>"


class BillPayment(db.Model):
    __tablename__ = "bill_payments"
    __table_args__ = {"schema": "office"}

    payment_id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(
        db.Integer,
        db.ForeignKey("office.bills.bill_id"),
        nullable=False,
    )
    wallet_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallets.wallet_id"),
        nullable=False,
    )
    payment_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)

    tx_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallet_transactions.tx_id"),
        nullable=True,
    )
    vendor_credit_id = db.Column(
        db.Integer,
        db.ForeignKey("office.vendor_credits.credit_id"),
        nullable=True,
    )
    note = db.Column(db.Text)
    reimbursed_at = db.Column(db.DateTime(timezone=True))

    bill = db.relationship("Bill", back_populates="payments")
    wallet = db.relationship("Wallet", back_populates="bill_payments")
    tx = db.relationship("WalletTransaction", back_populates="bill_payments")
    vendor_credit = db.relationship("VendorCredit", back_populates="applied_payments")

    def __repr__(self):
        return f"<BillPayment {self.payment_id} bill={self.bill_id} amount={self.amount}>"


class BillAttachment(db.Model):
    __tablename__ = "bill_attachments"
    __table_args__ = {"schema": "office"}

    attachment_id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(
        db.Integer,
        db.ForeignKey("office.bills.bill_id"),
        nullable=False,
    )
    kind = db.Column(db.Text, nullable=False)  # 'bill', 'payment_proof'
    file_path = db.Column(db.Text, nullable=False)
    uploaded_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    uploaded_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )

    bill = db.relationship("Bill", back_populates="attachments")
    uploaded_by = db.relationship(
        "OfficeUser",
        back_populates="bill_attachments_uploaded",
    )

    def __repr__(self):
        return f"<BillAttachment {self.attachment_id} bill={self.bill_id} {self.kind}>"


class VendorOrderLine(db.Model):
    __tablename__ = "vendor_order_lines"
    __table_args__ = {"schema": "office"}

    line_id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(
        db.Integer,
        db.ForeignKey("office.bills.bill_id"),
        nullable=False,
    )
    vendor_id = db.Column(
        db.Integer,
        db.ForeignKey("office.vendors.vendor_id"),
        nullable=False,
    )
    order_date = db.Column(db.Date, nullable=False)
    item_name = db.Column(db.Text, nullable=False)
    unit = db.Column(db.Text)
    qty = db.Column(db.Numeric(14, 2), nullable=False)
    price = db.Column(db.Numeric(14, 2), nullable=False)
    note = db.Column(db.Text)
    created_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("office.users.user_id"),
        nullable=True,
    )

    def __repr__(self):
        return f"<VendorOrderLine {self.line_id} bill={self.bill_id}>"


class VendorCredit(db.Model):
    __tablename__ = "vendor_credits"
    __table_args__ = {"schema": "office"}

    credit_id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(
        db.Integer,
        db.ForeignKey("office.vendors.vendor_id"),
        nullable=False,
    )
    wallet_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallets.wallet_id"),
        nullable=False,
    )
    tx_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallet_transactions.tx_id"),
        nullable=True,
    )
    credit_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    remaining_amount = db.Column(db.Numeric(14, 2), nullable=False)
    note = db.Column(db.Text)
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

    vendor = db.relationship("Vendor", back_populates="credits")
    wallet = db.relationship("Wallet")
    tx = db.relationship("WalletTransaction")
    applied_payments = db.relationship("BillPayment", back_populates="vendor_credit")

    def __repr__(self):
        return f"<VendorCredit {self.credit_id} vendor={self.vendor_id} remaining={self.remaining_amount}>"
