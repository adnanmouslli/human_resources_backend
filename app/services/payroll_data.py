# app/services/payroll_data.py
# كل ما يحتاجه حساب الرواتب لمجموعة موظفين ضمن فترة، بعدد ثابت من الاستعلامات
# (بدل عدة استعلامات لكل موظف ولكل يوم).

from collections import defaultdict

from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from app import db
from app.models import (
    AbsenceAnswer, AbsenceQuestion, AbsenceTransaction, Advance, Attendance, EmployeeDayAllowance,
    EmployeeSalaryComponent, Holiday, JobTitle, Leave, MonthlyAttendance, Penalty, ProductionMonitoring,
    Profession, Reward, Shift, ShiftException,
)

# حد SQL Server هو 2100 معامل لكل استعلام
_CHUNK = 1000


class PayrollData:
    def __init__(self, employees, start_date, end_date, settings):
        self.settings = settings
        self.start_date = start_date
        self.end_date = end_date
        ids = [e.id for e in employees]
        self.employee_ids = set(ids)

        # المراجع تبقى محمّلة فلا يستعلم employee.job_title / profession لكل موظف
        self._job_titles = JobTitle.query.all()
        self._professions = Profession.query.all()

        shift_ids = {e.shift_id for e in employees if e.shift_id}
        self.shifts = {s.id: s for s in Shift.query.all() if s.id in shift_ids}
        self._schedules = {}

        self.components = self._by_employee(EmployeeSalaryComponent, ids, EmployeeSalaryComponent.is_active == True)
        self.advances = self._in_period(Advance, Advance.date, ids)
        self.day_allowances = self._in_period(EmployeeDayAllowance, EmployeeDayAllowance.allowance_date, ids)
        self.production = self._in_period(ProductionMonitoring, ProductionMonitoring.date, ids,
                                          joinedload(ProductionMonitoring.piece))
        self.leaves = self._by_employee(
            Leave, ids, Leave.status == 'active', Leave.start_date <= end_date,
            or_(Leave.end_date >= start_date, Leave.end_date.is_(None)))

        self.rewards, self.penalties = {}, {}
        if settings.include_rewards_penalties:
            self.rewards = self._in_period(Reward, Reward.date, ids)
            self.penalties = self._in_period(Penalty, Penalty.date, ids)

        self.attendances, self.pending_punches = {}, {}
        self.monthly, self.holidays, self.exceptions, self.absence_days = {}, [], {}, {}
        self.dates_with_punches = set()
        if settings.use_attendance:
            self._load_attendance(ids)

    # ---- تحميل ----

    @staticmethod
    def _by_employee(model, ids, *filters, options=()):
        grouped = defaultdict(list)
        for i in range(0, len(ids), _CHUNK):
            query = model.query.filter(model.employee_id.in_(ids[i:i + _CHUNK]), *filters)
            for row in query.options(*options).order_by(model.id):
                grouped[row.employee_id].append(row)
        return grouped

    def _in_period(self, model, column, ids, *options):
        return self._by_employee(model, ids, column.between(self.start_date, self.end_date), options=options)

    def _load_attendance(self, ids):
        in_period = Attendance.createdAt.between(self.start_date, self.end_date)
        punched = or_(Attendance.checkInTime.isnot(None), Attendance.checkOutTime.isnot(None))

        # أعمدة فقط (لا كائنات ORM): أكبر جدول في الحساب
        self.attendances = defaultdict(lambda: defaultdict(list))
        self.pending_punches = defaultdict(int)
        for i in range(0, len(ids), _CHUNK):
            rows = db.session.query(
                Attendance.empId, Attendance.createdAt, Attendance.checkInTime,
                Attendance.checkOutTime, Attendance.status,
            ).filter(Attendance.empId.in_(ids[i:i + _CHUNK]), in_period, punched).order_by(Attendance.id)
            for row in rows:
                if row.status in (None, 'approved'):
                    self.attendances[row.empId][row.createdAt].append(row)
                elif row.status == 'pending':
                    self.pending_punches[row.empId] += 1

        # على مستوى الشركة كلها لا الموظفين المطلوبين فقط، وإلا بدا غياب موظف واحد "يوماً بلا بيانات"
        self.dates_with_punches = {
            d for (d,) in db.session.query(Attendance.createdAt).filter(in_period, punched).distinct()
        } | {
            d for (d,) in db.session.query(MonthlyAttendance.date).filter(
                MonthlyAttendance.date.between(self.start_date, self.end_date)).distinct()
        }

        self.monthly = self._in_period(MonthlyAttendance, MonthlyAttendance.date, ids)
        self.holidays = Holiday.query.filter(
            Holiday.is_active == True, Holiday.date.between(self.start_date, self.end_date)).all()
        self.exceptions = {
            (x.shift_id, x.exception_date, x.punch_type): x
            for x in ShiftException.query.filter(
                ShiftException.exception_date.between(self.start_date, self.end_date))
        }

        # أيام الخصم التي قررتها معاملة غياب معتمدة (أسئلة الغياب)
        for i in range(0, len(ids), _CHUNK):
            rows = db.session.query(
                AbsenceTransaction.employee_id, AbsenceTransaction.absence_date,
                AbsenceAnswer.is_answered, AbsenceQuestion.deduction_value,
            ).join(AbsenceAnswer, AbsenceAnswer.absence_transaction_id == AbsenceTransaction.id
            ).join(AbsenceQuestion, AbsenceQuestion.id == AbsenceAnswer.absence_question_id
            ).filter(
                AbsenceTransaction.employee_id.in_(ids[i:i + _CHUNK]),
                AbsenceTransaction.status == 'approved',
                AbsenceTransaction.absence_date.between(self.start_date, self.end_date))
            for employee_id, day, answered, value in rows:
                key = (employee_id, day)
                self.absence_days[key] = self.absence_days.get(key, 0) + ((value or 0) if answered else 0)

    # ---- قراءة ----

    def schedule(self, shift, day):
        """(يوم عمل؟، البداية، النهاية) مع حفظ النتيجة لأن الوردية مشتركة بين الموظفين."""
        key = (shift.id, day)
        if key not in self._schedules:
            self._schedules[key] = shift.get_schedule_for_date(day)
        return self._schedules[key]

    def holiday(self, employee, day):
        for h in self.holidays:
            if (h.date == day and h.branch_id in (None, employee.branch_id)
                    and h.department_id in (None, employee.department_id)):
                return h
        return None

    def grace_minutes(self, shift, day, punch_type):
        """دقائق السماح (دخول/خروج) مع استثناء الوردية لذلك اليوم؛ الاستثناء المفتوح = كل اليوم."""
        base = shift.allowed_delay_minutes if punch_type == 'check_in' else shift.allowed_exit_minutes
        exception = self.exceptions.get((shift.id, day, punch_type))
        if exception is None:
            return base or 0
        if exception.is_open or exception.duration_minutes is None:
            return 24 * 60
        return (base or 0) + exception.duration_minutes
