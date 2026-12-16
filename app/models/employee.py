# employee.py

from app import db
from sqlalchemy import NVARCHAR, event, CheckConstraint

from app.models.department import Department

class Employee(db.Model):
    __tablename__ = 'employees'

    id = db.Column(db.Integer, primary_key=True)
    fingerprint_id = db.Column(db.String(50), nullable=True)  # رقم الموظف على جهاز البصمة
    employee_code = db.Column(db.Unicode(50), nullable=True)  # كود الموظف (يُدخل يدوياً - اختياري)
    advance_number = db.Column(db.Unicode(50), nullable=True)  # رقم السلفة: ربط يدوي بالموظف في برنامج المحاسبة (اختياري)
    full_name = db.Column(db.String(255), nullable=False)  # الاسم الرباعي
    employee_type = db.Column(db.String(50), nullable=True)  # 'permanent' or 'temporary'

    # New fields for department and branch connections
    branch_id = db.Column(db.Integer, db.ForeignKey('branches.id'), nullable=True)  # ربط مع الفرع
    department_id = db.Column(db.Integer, db.ForeignKey('departments.id'), nullable=True)  # ربط مع القسم
    

    position = db.Column(db.Integer, db.ForeignKey('job_titles.id'), nullable=True)  # ربط مع جدول المسمى الوظيفي
    salary = db.Column(db.Numeric(10, 2), default=0)  # المرتب
    # عملة الموظف (SYP/USD/EGP...): كل مبالغه (الراتب، البدلات، السلف، المكافآت، الجزاءات) بها.
    # فارغ = عملة الزبون الافتراضية (DEFAULT_CURRENCY). استخدم currency_service.employee_currency()
    currency = db.Column(db.String(3), nullable=True)
    advancePercentage = db.Column(db.Numeric(5, 2), nullable=True)  # حقل نسبة السلفة
    # إعدادات حد السلف: نسبة أو قيمة ثابتة، بفترة يومية/أسبوعية/شهرية
    advance_limit_mode = db.Column(db.String(20), nullable=False, default='percentage', server_default='percentage')
    advance_fixed_limit = db.Column(db.Numeric(12, 2), nullable=True)  # القيمة الثابتة عند mode=fixed
    advance_limit_period = db.Column(db.String(20), nullable=False, default='monthly', server_default='monthly')
    certificates = db.Column(db.Text, nullable=True)  # الشهادات الحاصل عليها
    date_of_birth = db.Column(db.Date, nullable=True)  # تاريخ الولادة
    place_of_birth = db.Column(db.String(255), nullable=True)  # مكان الولادة
    id_card_number = db.Column(db.String(50), nullable=True)  # رقم البطاقة
    national_id = db.Column(db.String(50), nullable=True)  # الرقم الوطني
    residence = db.Column(db.String(255), nullable=True)  # مكان الإقامة
    mobile_1 = db.Column(db.String(15), nullable=True)  # رقم الموبايل 1
    mobile_2 = db.Column(db.String(15), nullable=True)  # رقم الموبايل 2
    mobile_3 = db.Column(db.String(15), nullable=True)  # رقم الموبايل 3
    worker_agreement = db.Column(db.Text, nullable=True)  # اتفاق العامل
    notes = db.Column(db.Text, nullable=True)  # ملاحظات

    work_system = db.Column(db.String(100), nullable=True)  # نظام العمل
    shift_id = db.Column(db.Integer, db.ForeignKey('shift.id'), nullable=True)  # رقم الوردية (ربط مع جدول الورديات)
    profession_id = db.Column(db.Integer, db.ForeignKey('professions.id'), nullable=True)  # ربط بالمهن المؤقتة

    insurance_deduction = db.Column(db.Float, default=0)  # خصم التأمينات
    allowances = db.Column(db.Float, default=0)  # البدلات
    insurance_start_date = db.Column(db.Date, nullable=True)
    insurance_end_date = db.Column(db.Date, nullable=True)

    # الحقول الجديدة المضافة
    overtime_multiplier = db.Column(db.Numeric(3, 2), default=1.5)  # معامل الإضافي (مثل 1.5 للوقت الإضافي)
    daily_rate = db.Column(db.Numeric(10, 2), nullable=True)  # سعر اليوم للموظف
    hourly_rate = db.Column(db.Numeric(10, 2), nullable=True)  # سعر الساعة للموظف

    date_of_joining = db.Column(db.Date, nullable=True)  # موعد التعيين
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())  # تاريخ الإضافة
    updated_at = db.Column(db.DateTime, default=db.func.current_timestamp(), onupdate=db.func.current_timestamp())  # تاريخ التحديث

    # حالة التفعيل - عند False يُعتبر الموظف كأنه غير موجود في النظام (soft delete)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default='1')
    deactivated_at = db.Column(db.DateTime, nullable=True)

    user_account = db.relationship('User', backref=db.backref('employee', lazy=True), uselist=False)
    salary_components = db.relationship('EmployeeSalaryComponent', backref='employee', lazy='dynamic', cascade='all, delete-orphan')
    day_allowances = db.relationship('EmployeeDayAllowance', backref='employee', lazy='dynamic', cascade='all, delete-orphan')
    custom_dates = db.relationship('EmployeeCustomDate', backref='employee', lazy='dynamic', cascade='all, delete-orphan')
    attachments = db.relationship('EmployeeAttachment', backref='employee', lazy='dynamic', cascade='all, delete-orphan')

     # قيود إضافية
    __table_args__ = (
        # قيد للتأكد من أن تاريخ نهاية التأمين بعد تاريخ البداية
        CheckConstraint('insurance_end_date IS NULL OR insurance_end_date > insurance_start_date', name='check_insurance_dates'),
        # قيود للحقول الجديدة
        # 0 = لا يُحتسب أي أجر إضافي حتى لو عمل ساعات إضافية
        CheckConstraint('overtime_multiplier >= 0', name='check_overtime_multiplier_non_negative'),
        CheckConstraint('daily_rate IS NULL OR daily_rate >= 0', name='check_daily_rate_non_negative'),
        CheckConstraint('hourly_rate IS NULL OR hourly_rate >= 0', name='check_hourly_rate_non_negative'),
    )

    def __repr__(self):
        return f"<Employee {self.full_name}>"
   
    def get_full_address(self):
        """الحصول على العنوان الكامل للموظف"""
        return self.residence or "لا يوجد عنوان مسجل"
    
    def get_age(self):
        """حساب عمر الموظف"""
        if self.date_of_birth:
            from datetime import datetime
            today = datetime.now().date()
            return today.year - self.date_of_birth.year - ((today.month, today.day) < (self.date_of_birth.month, self.date_of_birth.day))
        return None
    
    def has_user_account(self):
        """التحقق مما إذا كان للموظف حساب مستخدم"""
        return self.user_account is not None
    
    def get_job_title(self):
        """الحصول على المسمى الوظيفي"""
        if hasattr(self, 'job_title') and self.job_title:
            return self.job_title.title_name
        return None
    
    def get_user_type(self):
        """الحصول على نوع المستخدم المرتبط بالموظف"""
        if self.has_user_account():
            return self.user_account.user_type
        return None
    
    def is_department_head(self):
        """التحقق مما إذا كان الموظف رئيس قسم"""
        return self.has_user_account() and self.user_account.is_department_head()
    
    def is_branch_head(self):
        """التحقق مما إذا كان الموظف رئيس فرع"""
        return self.has_user_account() and self.user_account.is_branch_head()
    
    def calculate_overtime_pay(self, overtime_hours):
        """حساب أجر الساعات الإضافية — 0 للمعامل يعني بدون أجر إضافي"""
        if not self.hourly_rate or overtime_hours <= 0:
            return 0
        multiplier = float(self.overtime_multiplier) if self.overtime_multiplier is not None else 1.5
        if multiplier <= 0:
            return 0
        return float(self.hourly_rate) * multiplier * overtime_hours
    
    def calculate_daily_overtime_pay(self, overtime_days):
        """حساب أجر الأيام الإضافية — 0 للمعامل يعني بدون أجر إضافي"""
        if not self.daily_rate or overtime_days <= 0:
            return 0
        multiplier = float(self.overtime_multiplier) if self.overtime_multiplier is not None else 1.5
        if multiplier <= 0:
            return 0
        return float(self.daily_rate) * multiplier * overtime_days
    
    def auto_calculate_rates(self):
        """حساب تلقائي لسعر اليوم والساعة بناءً على الراتب الأساسي"""
        if self.salary:
            # افتراض 30 يوم في الشهر و 8 ساعات في اليوم
            monthly_salary = float(self.salary)
            self.daily_rate = monthly_salary / 30
            self.hourly_rate = self.daily_rate / 8
            return True
        return False