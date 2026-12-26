from datetime import datetime

from app import db


class PayrollSetting(db.Model):
    """
    إعدادات الرواتب المحفوظة من الشاشة. كل حفظ صف جديد: الأحدث هو الساري، والباقي سجل التغييرات.
    اسم المستخدم نسخة وقت الحفظ (بلا مفتاح أجنبي) ليبقى السجل مقروءاً بعد حذف الحساب.
    """
    __tablename__ = 'payroll_settings'

    id = db.Column(db.Integer, primary_key=True)
    values = db.Column(db.JSON, nullable=False)
    changed_by_id = db.Column(db.Integer, nullable=True)
    changed_by_name = db.Column(db.Unicode(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
