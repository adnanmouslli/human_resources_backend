from datetime import datetime

from app import db


class EmployeeTransfer(db.Model):
    """
    سجل نقل الموظف بين الأقسام/الفروع.

    أرقام الأقسام والفروع والمنفّذ أعمدة عادية بلا مفاتيح أجنبية، مع نسخة من الأسماء وقت النقل:
    حتى يبقى السجل صحيحاً ومقروءاً بعد حذف قسم أو فرع أو حساب مستخدم.
    """
    __tablename__ = 'employee_transfers'

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer, db.ForeignKey('employees.id', ondelete='CASCADE'), nullable=False, index=True
    )

    from_department_id = db.Column(db.Integer, nullable=True)
    from_department_name = db.Column(db.Unicode(100), nullable=True)
    to_department_id = db.Column(db.Integer, nullable=True)
    to_department_name = db.Column(db.Unicode(100), nullable=True)

    from_branch_id = db.Column(db.Integer, nullable=True)
    from_branch_name = db.Column(db.Unicode(100), nullable=True)
    to_branch_id = db.Column(db.Integer, nullable=True)
    to_branch_name = db.Column(db.Unicode(100), nullable=True)

    effective_date = db.Column(db.Date, nullable=False)  # تاريخ سريان النقل
    reason = db.Column(db.UnicodeText, nullable=True)
    notes = db.Column(db.UnicodeText, nullable=True)

    transferred_by_id = db.Column(db.Integer, nullable=True)
    transferred_by_name = db.Column(db.Unicode(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    def to_dict(self):
        return {
            'id': self.id,
            'employee_id': self.employee_id,
            'from_department_id': self.from_department_id,
            'from_department_name': self.from_department_name,
            'to_department_id': self.to_department_id,
            'to_department_name': self.to_department_name,
            'from_branch_id': self.from_branch_id,
            'from_branch_name': self.from_branch_name,
            'to_branch_id': self.to_branch_id,
            'to_branch_name': self.to_branch_name,
            'effective_date': self.effective_date.isoformat() if self.effective_date else None,
            'reason': self.reason,
            'notes': self.notes,
            'transferred_by_id': self.transferred_by_id,
            'transferred_by_name': self.transferred_by_name,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<EmployeeTransfer emp={self.employee_id} {self.from_department_id}->{self.to_department_id}>"
