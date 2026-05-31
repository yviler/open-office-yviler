from app import db


class Employee(db.Model):
    __tablename__ = "employees"
    __table_args__ = {"schema": "office"}

    employee_id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.Text, nullable=False)
    nickname = db.Column(db.Text)
    role = db.Column(db.Text)
    join_date = db.Column(db.Date)
    leave_date = db.Column(db.Date)
    bank_name = db.Column(db.Text)
    bank_account_no = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.Text)

    salary_history = db.relationship(
        "EmployeeSalaryHistory",
        back_populates="employee",
        cascade="all, delete-orphan",
    )
    attendance = db.relationship(
        "EmployeeAttendance",
        back_populates="employee",
        cascade="all, delete-orphan",
    )
    loans = db.relationship(
        "EmployeeLoan",
        back_populates="employee",
        cascade="all, delete-orphan",
    )
    payroll_lines = db.relationship("PayrollLine", back_populates="employee")

    def __repr__(self):
        return f"<Employee {self.employee_id} {self.full_name}>"


class EmployeeSalaryHistory(db.Model):
    __tablename__ = "employee_salary_history"
    __table_args__ = {"schema": "office"}

    salary_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("office.employees.employee_id"),
        nullable=False,
    )
    start_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    note = db.Column(db.Text)

    employee = db.relationship("Employee", back_populates="salary_history")

    def __repr__(self):
        return f"<EmployeeSalary {self.salary_id} emp={self.employee_id} {self.amount}>"


class EmployeeAttendance(db.Model):
    __tablename__ = "employee_attendance"
    __table_args__ = {"schema": "office"}

    attendance_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("office.employees.employee_id"),
        nullable=False,
    )
    date = db.Column(db.Date, nullable=False)
    status = db.Column(db.Text, nullable=False)  # 'present','absent','sick',...
    note = db.Column(db.Text)

    employee = db.relationship("Employee", back_populates="attendance")

    def __repr__(self):
        return f"<Attendance {self.attendance_id} emp={self.employee_id} {self.date} {self.status}>"


class EmployeeLoan(db.Model):
    __tablename__ = "employee_loans"
    __table_args__ = {"schema": "office"}

    loan_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("office.employees.employee_id"),
        nullable=False,
    )
    created_date = db.Column(db.Date, nullable=False)
    principal = db.Column(db.Numeric(14, 2), nullable=False)
    reason = db.Column(db.Text)
    status = db.Column(db.Text, nullable=False, default="active")  # 'active','closed'
    monthly_deduction = db.Column(db.Numeric(14, 2))
    note = db.Column(db.Text)

    employee = db.relationship("Employee", back_populates="loans")
    payments = db.relationship(
        "EmployeeLoanPayment",
        back_populates="loan",
        cascade="all, delete-orphan",
    )

    def __repr__(self):
        return f"<EmployeeLoan {self.loan_id} emp={self.employee_id} {self.principal}>"


class EmployeeLoanPayment(db.Model):
    __tablename__ = "employee_loan_payments"
    __table_args__ = {"schema": "office"}

    payment_id = db.Column(db.Integer, primary_key=True)
    loan_id = db.Column(
        db.Integer,
        db.ForeignKey("office.employee_loans.loan_id"),
        nullable=False,
    )
    payment_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    via_salary = db.Column(db.Boolean, nullable=False, default=True)

    wallet_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallets.wallet_id"),
        nullable=True,
    )
    tx_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallet_transactions.tx_id"),
        nullable=True,
    )
    note = db.Column(db.Text)

    loan = db.relationship("EmployeeLoan", back_populates="payments")
    wallet = db.relationship("Wallet", back_populates="employee_loan_payments")
    tx = db.relationship("WalletTransaction", back_populates="employee_loan_payments")

    def __repr__(self):
        return f"<EmployeeLoanPayment {self.payment_id} loan={self.loan_id} {self.amount}>"


class PayrollRun(db.Model):
    __tablename__ = "payroll_runs"
    __table_args__ = {"schema": "office"}

    payroll_id = db.Column(db.Integer, primary_key=True)
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    run_date = db.Column(db.Date, nullable=False)
    description = db.Column(db.Text)

    lines = db.relationship(
        "PayrollLine",
        back_populates="payroll",
        cascade="all, delete-orphan",
    )

    def __repr__(self):
        return f"<PayrollRun {self.payroll_id} {self.period_start}..{self.period_end}>"


class PayrollLine(db.Model):
    __tablename__ = "payroll_lines"
    __table_args__ = {"schema": "office"}

    payroll_line_id = db.Column(db.Integer, primary_key=True)
    payroll_id = db.Column(
        db.Integer,
        db.ForeignKey("office.payroll_runs.payroll_id"),
        nullable=False,
    )
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("office.employees.employee_id"),
        nullable=False,
    )

    base_salary = db.Column(db.Numeric(14, 2), nullable=False)
    bonus = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    deductions = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    loan_deduction = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    final_amount = db.Column(db.Numeric(14, 2), nullable=False)

    wallet_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallets.wallet_id"),
        nullable=True,
    )
    tx_id = db.Column(
        db.Integer,
        db.ForeignKey("office.wallet_transactions.tx_id"),
        nullable=True,
    )
    note = db.Column(db.Text)

    payroll = db.relationship("PayrollRun", back_populates="lines")
    employee = db.relationship("Employee", back_populates="payroll_lines")
    wallet = db.relationship("Wallet", back_populates="payroll_lines")
    tx = db.relationship("WalletTransaction", back_populates="payroll_lines")

    def __repr__(self):
        return f"<PayrollLine {self.payroll_line_id} emp={self.employee_id} {self.final_amount}>"
