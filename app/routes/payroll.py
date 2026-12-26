from flask import Blueprint, current_app, render_template_string, request, jsonify
from datetime import datetime, date, timedelta
from decimal import Decimal
from app.models import Employee
from app.models.monthly_attendance import AttendanceTypeEnum
from app.utils import super_admin_required, token_required
from app.services import currency_service
from app.services.payroll_data import PayrollData
from app.services.payroll_settings import (
    daily_amount, get_settings, prorate, save_settings, settings_history, settings_payload,
)

payroll_bp = Blueprint('payroll', __name__)


@payroll_bp.route('/api/payroll/settings', methods=['GET'])
@token_required
def get_payroll_settings(user):
    """قواعد الرواتب ودورتها لهذا الزبون؛ وللمدير العام سجل التغييرات"""
    payload = settings_payload()
    if user.is_super_admin():
        payload['history'] = settings_history()
    return jsonify(payload), 200


@payroll_bp.route('/api/payroll/settings', methods=['PUT'])
@token_required
@super_admin_required
def update_payroll_settings(user):
    """حفظ قواعد الرواتب (المدير العام فقط). تسري فوراً على كل حساب لاحق."""
    try:
        save_settings(request.get_json(silent=True), user)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    return jsonify({**settings_payload(), 'history': settings_history()}), 200


@payroll_bp.route('/api/payroll/calculate-period', methods=['POST'])
@token_required
def calculate_period_payroll(user):
    """
    حساب الرواتب لفترة محددة بين تاريخين
    """
    try:
        # التحقق من صحة المستخدم
        user = user.query.get(user.id)
        if not user:
            return {'message': 'User not found'}, 404

        data = request.get_json()
        required_fields = ['start_date', 'end_date']
        missing_fields = [field for field in required_fields if field not in data]
        if missing_fields:
            return jsonify({'message': f'Missing fields: {", ".join(missing_fields)}'}), 400

        # تحويل التواريخ
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'message': 'Invalid date format. Use YYYY-MM-DD'}), 400

        # التحقق من صحة الفترة
        if start_date > end_date:
            return jsonify({'message': 'Start date cannot be after end date'}), 400

        if end_date > date.today():
            return jsonify({'message': 'End date cannot be in the future'}), 400

        # حساب عدد الأيام في الفترة
        period_days = (end_date - start_date).days + 1

        # جلب جميع الموظفين
        employees = user.get_accessible_employees()

        # تهيئة المتغيرات لتجميع النتائج
        monthly_system_employees = []
        production_system_employees = []
        shift_system_employees = []
        hourly_employees = []

        # إحصائيات عامة
        general_statistics = {
            'total_employees': len(employees),
            'total_payroll': Decimal('0'),
            'total_basic_salaries': Decimal('0'),
            'total_allowances': Decimal('0'),
            'total_additions': Decimal('0'),
            'total_deductions': Decimal('0'),
            'calculation_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'period': {
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'total_days': period_days
            }
        }

        # إحصائيات لكل نظام
        systems_statistics = {
            'monthly_system': {
                'employee_count': 0,
                'total_salaries': Decimal('0'),
                'total_additions': Decimal('0'),
                'total_deductions': Decimal('0'),
                'attendance_summary': {
                    'full_days': 0,
                    'half_days': 0,
                    'online_days': 0,
                    'excused_absences': 0,
                    'unexcused_absences': 0
                }
            },
            'production_system': {
                'employee_count': 0,
                'total_salaries': Decimal('0'),
                'total_production_value': Decimal('0'),
                'total_pieces': 0,
                'quality_summary': {
                    'A': {'count': 0, 'value': Decimal('0')},
                    'B': {'count': 0, 'value': Decimal('0')},
                    'C': {'count': 0, 'value': Decimal('0')},
                    'D': {'count': 0, 'value': Decimal('0')},
                    'E': {'count': 0, 'value': Decimal('0')}
                }
            },
            'shift_system': {
                'employee_count': 0,
                'total_salaries': Decimal('0'),
                'total_working_hours': 0,
                'total_overtime_hours': 0,
                'total_delay_minutes': 0,
                'total_break_minutes': 0,
                'total_absent_days': 0,
                'total_absence_deductions': Decimal('0')
            }
        }

        # مجاميع لكل عملة (المجاميع العامة أعلاه صحيحة فقط حين تكون العملة واحدة)
        currency_totals = {}

        # كل بيانات الفترة لكل الموظفين دفعة واحدة
        payroll_data = PayrollData(employees, start_date, end_date, get_settings())

        # معالجة كل موظف
        for employee in employees:
            salary_result = calculate_employee_salary_period(employee, start_date, end_date, payroll_data)
            # التفاصيل اليومية ثقيلة ولا تعرضها القائمة؛ تأتي مع طلب راتب الموظف الواحد
            for heavy in ('daily_records', 'shift_info'):
                salary_result['system_details'].pop(heavy, None)
            _add_currency_totals(currency_totals, salary_result)

            # تحديث الإحصائيات العامة
            general_statistics['total_basic_salaries'] += Decimal(salary_result['basic_salary'])
            general_statistics['total_allowances'] += Decimal(salary_result['allowances'])
            general_statistics['total_additions'] += Decimal(salary_result['additions'])
            general_statistics['total_deductions'] += Decimal(salary_result['deductions'])
            general_statistics['total_payroll'] += Decimal(salary_result['net_salary'])

            # تصنيف الموظف حسب نظام عمله
            if not employee.job_title and salary_result['system_type'] != 'shift':
               hourly_employees.append(salary_result)
            elif employee.job_title and employee.job_title.month_system:
                monthly_system_employees.append(salary_result)
                update_monthly_system_statistics(systems_statistics['monthly_system'], salary_result)
                _system_currency_total(systems_statistics['monthly_system'], salary_result)
            elif employee.job_title and employee.job_title.production_system:
                production_system_employees.append(salary_result)
                update_production_system_statistics(systems_statistics['production_system'], salary_result)
                _system_currency_total(systems_statistics['production_system'], salary_result)
            elif not employee.job_title or employee.job_title.shift_system:
                shift_system_employees.append(salary_result)
                update_shift_system_statistics(systems_statistics['shift_system'], salary_result)
                _system_currency_total(systems_statistics['shift_system'], salary_result)
            else:
                hourly_employees.append(salary_result)

        # تحديث عدد الموظفين في كل نظام
        systems_statistics['monthly_system']['employee_count'] = len(monthly_system_employees)
        systems_statistics['production_system']['employee_count'] = len(production_system_employees)
        systems_statistics['shift_system']['employee_count'] = len(shift_system_employees)

        # تنسيق القيم العشرية إلى نصوص
        format_decimal_values(general_statistics)
        format_system_statistics(systems_statistics)

        general_statistics['currency'] = currency_service.default_currency()
        general_statistics['currencies'] = currency_service.settings_payload()['currencies']
        general_statistics['totals_by_currency'] = _currency_totals_list(currency_totals)
        general_statistics['multi_currency'] = len(currency_totals) > 1
        for stats in systems_statistics.values():
            if 'totals_by_currency' in stats:
                stats['totals_by_currency'] = {c: str(v) for c, v in stats['totals_by_currency'].items()}

        results = monthly_system_employees + production_system_employees + shift_system_employees + hourly_employees
        general_statistics['failed_employees'] = sum(1 for r in results if r.get('failed'))
        general_statistics['employees_with_warnings'] = sum(1 for r in results if r['warnings'])
        # أيام عمل بلا أي بصمة في الشركة كلها (الأجهزة متوقفة غالباً): لم تُخصم وتحتاج مراجعة
        general_statistics['days_without_data'] = sorted({
            day for r in results for day in r['system_details'].get('days_without_data', [])
        })

        # تجميع النتيجة النهائية
        result = {
            'general_statistics': general_statistics,
            'systems_statistics': systems_statistics,
            'employees_by_system': {
                'monthly_system': monthly_system_employees,
                'production_system': production_system_employees,
                'shift_system': shift_system_employees,
                'hourly_employees': hourly_employees
            }
        }

        return jsonify(result), 200

    except Exception as e:
        print(f"Error in calculate_period_payroll: {str(e)}")
        return jsonify({'message': f'Error calculating payroll: {str(e)}'}), 500

def _currency_fields(employee):
    code = currency_service.employee_currency(employee)
    return {'currency': code, 'currency_symbol': currency_service.symbol(code)}


_TOTAL_KEYS = ('total_payroll', 'total_basic_salaries', 'total_allowances', 'total_additions', 'total_deductions')


def _add_currency_totals(totals, salary_result):
    """مجاميع منفصلة لكل عملة: لا تُجمع عملتان في رقم واحد."""
    code = salary_result.get('currency') or currency_service.default_currency()
    bucket = totals.setdefault(code, {
        'currency': code, 'currency_symbol': currency_service.symbol(code), 'employee_count': 0,
        **{k: Decimal('0') for k in _TOTAL_KEYS},
    })
    bucket['employee_count'] += 1
    bucket['total_payroll'] += Decimal(salary_result['net_salary'])
    bucket['total_basic_salaries'] += Decimal(salary_result['basic_salary'])
    bucket['total_allowances'] += Decimal(salary_result['allowances'])
    bucket['total_additions'] += Decimal(salary_result['additions'])
    bucket['total_deductions'] += Decimal(salary_result['deductions'])


def _system_currency_total(stats, salary_result):
    code = salary_result.get('currency') or currency_service.default_currency()
    by_cur = stats.setdefault('totals_by_currency', {})
    by_cur[code] = by_cur.get(code, Decimal('0')) + Decimal(salary_result['net_salary'])


def _currency_totals_list(totals):
    """قائمة مرتبة (الافتراضية أولاً) مع القيم نصوصاً كباقي الاستجابة."""
    order = currency_service.client_currency_codes()
    rows = sorted(totals.values(), key=lambda b: order.index(b['currency']) if b['currency'] in order else len(order))
    return [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in row.items()} for row in rows]


def calculate_employee_salary_period(employee, start_date, end_date, data=None):
    """
    حساب راتب موظف واحد لفترة محددة.
    data: بيانات محمّلة مسبقاً لمجموعة موظفين (PayrollData)؛ تُحمَّل لهذا الموظف وحده إن لم تُمرَّر.
    """
    if data is None:
        data = PayrollData([employee], start_date, end_date, get_settings())
    settings = data.settings

    # من بدأ العمل خلال الفترة يُحسب من تاريخ تعيينه (إن كان الإعداد مفعّلاً)
    pay_start = start_date
    if settings.prorate_joining and employee.date_of_joining:
        pay_start = max(start_date, employee.date_of_joining)

    # الراتب الأساسي والبدلات والتأمينات بشكل نسبي للفترة
    basic_salary = Decimal(str(employee.salary or 0))
    period_basic_salary = prorate(basic_salary, pay_start, end_date, settings)
    period_allowances = prorate(Decimal(str(employee.allowances or 0)), pay_start, end_date, settings)
    insurance_deduction = calculate_insurance_for_period(employee, pay_start, end_date, settings)

    try:
        period_days = (end_date - start_date).days + 1

        total_additions = Decimal('0')
        total_deductions = insurance_deduction
        notes = []
        warnings = []
        system_details = {}
        system_type = 'none'
        # بنود الإضافات والخصومات: مجموع كل قائمة = المجموع الكلي المعروض
        breakdown = {'additions': [], 'deductions': _insurance_lines(insurance_deduction)}

        if pay_start > start_date:
            notes.append(f"تاريخ التعيين {pay_start.isoformat()}: الراتب محسوب من هذا التاريخ")

        if insurance_deduction > 0:
            notes.append(f"التأمينات للفترة: {_money(insurance_deduction)}")

        # === الإضافات والخصومات الديناميكية (بدلات/خصومات مخصصة لكل موظف) ===
        # تُحسب نسبياً لفترة الحساب بنفس منطق الراتب والبدلات
        dynamic_components = []
        for comp in data.components.get(employee.id, []):
            amount = Decimal(str(comp.amount or 0))
            proportional = prorate(amount, pay_start, end_date, settings)
            if comp.component_type == 'addition':
                total_additions += proportional
            elif comp.component_type == 'deduction':
                total_deductions += proportional
            dynamic_components.append({
                'id': comp.id,
                'name': comp.name,
                'type': comp.component_type,
                'monthly_amount': str(amount),
                'period_amount': str(proportional),
            })
            if comp.component_type in ('addition', 'deduction'):
                breakdown[f'{comp.component_type}s'] += _lines(
                    comp.name, proportional, '' if proportional == amount else f'{_money(amount)} شهرياً')

        if dynamic_components:
            names = [f"{c['name']}({c['type'][:3]}):{_money(c['period_amount'])}" for c in dynamic_components]
            notes.append("مكونات ديناميكية: " + ", ".join(names))

        # حساب نظام العمل
        job_title = employee.job_title
        calculate_system = None
        if employee.profession and not job_title:
            system_type, calculate_system = 'hourly', calculate_hourly_system_period
        elif job_title and job_title.month_system:
            system_type, calculate_system = 'monthly', calculate_monthly_system_period
        elif job_title and job_title.production_system:
            system_type, calculate_system = 'production', calculate_production_system_period
        elif job_title and job_title.shift_system:
            system_type, calculate_system = 'shift', calculate_shift_system_period
        elif settings.use_attendance and not job_title and employee.shift_id:
            system_type, calculate_system = 'shift', calculate_shift_system_period
            notes.append('بلا مسمى وظيفي: محسوب حسب الوردية')

        if calculate_system:
            system_result = calculate_system(employee, pay_start, end_date, data)
            total_additions += Decimal(str(system_result.get('additions', '0')))
            total_deductions += Decimal(str(system_result.get('deductions', '0')))
            system_details = system_result.get('details', {})
            notes.append(system_result.get('notes', ''))
            warnings.extend(system_result.get('warnings', []))
            for kind, lines in system_result.get('breakdown', {}).items():
                breakdown[kind] += lines
        elif settings.use_attendance:
            warnings.append('لا يوجد نظام عمل محدد للموظف: لم يُحسب الغياب')

        # مبالغ لمرة واحدة ضمن الفترة (بدون تقسيط شهري): بدلات اليوم والمكافآت والجزاءات
        day_allowances_result = calculate_day_allowances_period(data.day_allowances.get(employee.id, []))
        if day_allowances_result['amount'] > 0:
            total_additions += day_allowances_result['amount']
            notes.append(day_allowances_result['notes'])
            breakdown['additions'] += _lines('بدلات ليوم محدد', day_allowances_result['amount'], items=[
                _item(x['date'], _join(x['name'], x['notes']), x['amount']) for x in day_allowances_result['details']])
            for item in day_allowances_result['details']:
                dynamic_components.append(
                    _one_time_component(item['id'], item['name'], 'addition', item['amount'], item['date']))

        for rows, label, component_type in (
            (data.rewards.get(employee.id, []), 'مكافأة', 'addition'),
            (data.penalties.get(employee.id, []), 'جزاء', 'deduction'),
        ):
            total = sum((Decimal(str(row.amount or 0)) for row in rows), Decimal('0'))
            if not rows:
                continue
            if component_type == 'addition':
                total_additions += total
                notes.append(f"إجمالي المكافآت: {_money(total)}")
            else:
                total_deductions += total
                notes.append(f"إجمالي الجزاءات: {_money(total)}")
            breakdown[f'{component_type}s'] += _lines(
                'المكافآت' if component_type == 'addition' else 'الجزاءات', total, items=[
                    _item(row.date.isoformat(), _document(row.document_number, row.notes), row.amount or 0)
                    for row in rows])
            for row in rows:
                name = f"{label} {row.document_number}" if row.document_number else label
                dynamic_components.append(
                    _one_time_component(row.id, name, component_type, str(row.amount or 0), row.date.isoformat()))

        # السلف
        advances_result = calculate_advances_period(data.advances.get(employee.id, []))
        advance_amount = advances_result['amount']
        total_deductions += advance_amount
        if advance_amount > 0:
            notes.append(advances_result['notes'])
            breakdown['deductions'] += _lines('السلف', advance_amount, items=[
                _item(x['date'], _document(x['document_number'], x['notes']), x['amount'])
                for x in advances_result['details']])

        # حساب صافي الراتب
        net_salary = period_basic_salary + period_allowances + total_additions - total_deductions
        if settings.use_attendance and net_salary < 0:
            warnings.append('الخصومات أكبر من الراتب: الصافي سالب')

        # إنشاء النتيجة النهائية
        result = {
            'employee_id': employee.id,
            'employee_name': employee.full_name,
            'fingerprint_id': employee.fingerprint_id,
            **_currency_fields(employee),
            'position': job_title.title_name if job_title else (
                employee.profession.name if employee.profession else 'غير محدد'
            ),
            'system_type': system_type,
            'basic_salary': str(period_basic_salary),
            'allowances': str(period_allowances),
            'additions': str(total_additions),
            'deductions': str(total_deductions),
            'net_salary': str(net_salary),
            'notes': " | ".join(filter(None, notes)),
            'warnings': warnings,
            'calculation_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'period_info': {
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'total_days': period_days
            },
            'system_details': system_details,
            'dynamic_components': dynamic_components,
            'day_allowances': day_allowances_result['details'],
            'breakdown': breakdown,
        }

        # إضافة تفاصيل السلف إذا وجدت
        if advance_amount > 0:
            result['advances'] = advances_result['details']

        return result

    except Exception as e:
        # النتيجة هنا راتب أساسي فقط: تُعلَّم بـ failed حتى لا تُقرأ كراتب صحيح
        current_app.logger.exception(f"payroll: فشل حساب راتب الموظف {employee.id}")
        return create_basic_result_period(
            employee, period_basic_salary, period_allowances,
            Decimal('0'), insurance_deduction,
            f"خطأ في حساب الراتب: {str(e)}", start_date, end_date
        )


def _money(value):
    """للنصوص: خانتان عشريتان كحد أقصى."""
    text = f"{Decimal(str(value)):,.2f}"
    return text[:-3] if text.endswith('.00') else text


def _lines(label, amount, detail='', items=()):
    """بند في تفاصيل الإضافات/الخصومات (قائمة فارغة إن كان المبلغ صفراً)."""
    if not amount:
        return []
    return [{'label': label, 'amount': str(amount), 'detail': detail, 'items': list(items)}]


def _item(day, label, amount):
    return {'date': day, 'label': label, 'amount': str(amount)}


def _join(*parts):
    return ' - '.join(str(p) for p in parts if p)


def _document(number, notes):
    return _join(f'مستند {number}' if number else '', notes)


def _insurance_lines(amount):
    return _lines('التأمينات', amount)


def _minutes_items(daily_records, key, minute_value):
    return [_item(r['date'], f'{r[key]} دقيقة', Decimal(r[key]) * minute_value) for r in daily_records if r[key]]


def _one_time_component(row_id, name, component_type, amount, day):
    return {
        'id': row_id, 'name': name, 'type': component_type,
        'monthly_amount': amount, 'period_amount': amount,
        'allowance_date': day, 'one_time': True,
    }


def calculate_insurance_for_period(employee, start_date, end_date, settings):
    """التأمينات عن الأيام التي يغطيها التأمين من الفترة"""
    if not (employee.insurance_deduction and employee.insurance_start_date and employee.insurance_end_date):
        return Decimal('0')
    return prorate(
        Decimal(str(employee.insurance_deduction)),
        max(employee.insurance_start_date, start_date),
        min(employee.insurance_end_date, end_date),
        settings,
    )


class AbsenceCounter:
    """أيام الغياب المخصومة لموظف واحد، مع ما لم يُخصم ويحتاج مراجعة."""

    def __init__(self, employee, data):
        self.employee = employee
        self.data = data
        self.salary = Decimal(str(employee.salary or 0))
        self.absent_dates = []
        self.no_data_dates = []
        self.deducted_days = Decimal('0')
        self.leave_days = Decimal('0')
        self.leave_amount = Decimal('0')
        self.amount = Decimal('0')
        self.items, self.leave_items = [], []
        self.capped = False
        has_records = bool(data.attendances.get(employee.id) or data.monthly.get(employee.id))
        self.unidentified = (
            data.settings.skip_employees_without_fingerprint
            and not (employee.fingerprint_id or '').strip() and not has_records
        )

    def deduct(self, day, days, reason):
        amount = daily_amount(self.salary, day, self.data.settings) * days
        self.deducted_days += days
        self.amount += amount
        if amount:
            self.items.append(_item(day.isoformat(), f'{reason} ({_days(days)} يوم)', amount))

    def on_leave(self, day, days, reason=None):
        """إجازة معتمدة. days: كم يوم راتب يُخصم عنها في هذا اليوم (0 = مجانية)."""
        self.leave_days += days
        amount = daily_amount(self.salary, day, self.data.settings) * days
        self.leave_amount += amount
        if amount:
            self.leave_items.append(_item(day.isoformat(), _join(f'إجازة ({_days(days)} يوم)', reason), amount))

    def cap(self, limit):
        """الغياب والإجازات معاً لا يتجاوزان راتب الفترة (مع خصم يومين عن كل يوم مثلاً)."""
        self.capped = self.amount + self.leave_amount > limit
        self.amount = min(self.amount, limit)
        self.leave_amount = min(self.leave_amount, limit - self.amount)

    def absent(self, day, covered=Decimal('0')):
        """يوم عمل بلا حضور. covered: الجزء المغطى بإجازة ساعية (0..1). يرجع وصف اليوم."""
        if day >= date.today():
            return 'اليوم لم ينتهِ بعد'
        if self.unidentified:
            return 'الموظف بلا رقم بصمة - لا يوجد خصم'
        if self.data.settings.skip_days_without_data and day not in self.data.dates_with_punches:
            self.no_data_dates.append(day)
            return 'لا توجد بصمات لأي موظف في هذا اليوم - لا يوجد خصم'
        decided = self.data.absence_days.get((self.employee.id, day))
        if decided is not None:
            days = Decimal(str(decided))  # قرار معاملة الغياب المعتمدة
        else:
            days = self.data.settings.absence_deduction_days * (1 - min(covered, Decimal('1')))
        self.absent_dates.append(day)
        self.deduct(day, days, 'غياب')
        return f'غياب بدون إجازة - خصم {_days(days)} يوم'

    def lines(self):
        limit = ' - الخصم محدود براتب الفترة' if self.capped else ''
        return (_lines('الغياب', self.amount, f'{_days(self.deducted_days)} يوم{limit}', self.items)
                + _lines('الإجازات', self.leave_amount, f'{_days(self.leave_days)} يوم{limit}', self.leave_items))

    def warnings(self, present_days):
        result = []
        if self.unidentified:
            result.append('الموظف بلا رقم بصمة وبلا أي حضور: لم يُخصم غياب')
        elif self.absent_dates and not present_days:
            result.append('لم يسجل الموظف أي حضور خلال الفترة')
        pending = self.data.pending_punches.get(self.employee.id, 0)
        if pending:
            result.append(f'بصمات بانتظار الموافقة لم تُحسب: {pending}')
        return result

    def details(self):
        return {
            'absent_days': len(self.absent_dates),
            'absent_dates': [d.isoformat() for d in self.absent_dates],
            'absence_deducted_days': _days(self.deducted_days),
            'absence_deductions': str(self.amount),
            'leave_deducted_days': _days(self.leave_days),
            'leave_deductions': str(self.leave_amount),
            'days_without_data': [d.isoformat() for d in self.no_data_dates],
        }


def _days(value):
    return f"{Decimal(value):.2f}".rstrip('0').rstrip('.')


def _date_range(start_date, end_date):
    for offset in range((end_date - start_date).days + 1):
        yield start_date + timedelta(days=offset)


def calculate_monthly_system_period(employee, start_date, end_date, data):
    """النظام الشهري: الراتب كامل، ويُخصم منه الغياب وأنصاف الأيام"""
    if not data.settings.use_attendance:
        raise ValueError('حساب النظام الشهري يحتاج تفعيل use_attendance في إعدادات PAYROLL')

    records = {r.date: r for r in data.monthly.get(employee.id, [])}
    punches = data.attendances.get(employee.id, {})
    shift = data.shifts.get(employee.shift_id)
    absence = AbsenceCounter(employee, data)
    counts = dict.fromkeys(
        ('full_days', 'half_days', 'online_days', 'excused_absences', 'unexcused_absences', 'missing_days',
         'holiday_days', 'leave_days'), 0)

    for day in _date_range(start_date, end_date):
        record = records.get(day)
        kind = record.attendance_type if record else None

        if kind == AttendanceTypeEnum.FULL_DAY or (kind is None and day in punches):
            counts['full_days'] += 1
            continue
        if kind == AttendanceTypeEnum.HALF_DAY:
            counts['half_days'] += 1
            absence.deduct(day, Decimal('0.5'), 'نصف دوام')
            continue
        if kind == AttendanceTypeEnum.ONLINE_DAY:
            counts['online_days'] += 1
            absence.deduct(day, Decimal('0.5'), 'دوام أونلاين')
            continue

        # بلا حضور: العطل والإجازات لا تُخصم، وبلا وردية الجمعة والسبت عطلة (مثل تقارير الحضور)
        working_day = data.schedule(shift, day)[0] if shift else day.weekday() not in (4, 5)
        if not working_day:
            continue
        holiday = data.holiday(employee, day)
        if holiday:
            counts['holiday_days'] += 1
            if holiday.is_paid is False:
                absence.deduct(day, Decimal('1'), 'عطلة غير مدفوعة')
            continue
        leave = _daily_leave(_leaves_on(employee, day, data))
        if leave:
            counts['leave_days'] += 1
            absence.on_leave(day, leave.deduction_days, leave.reason)
            continue
        if kind == AttendanceTypeEnum.ABSENT and record.is_excused_absence:
            counts['excused_absences'] += 1
            absence.deduct(day, Decimal('1'), 'غياب بعذر')
            continue

        before = len(absence.absent_dates)
        absence.absent(day)
        if len(absence.absent_dates) > before:
            counts['unexcused_absences'] += 1
            if kind is None:
                counts['missing_days'] += 1

    present_days = counts['full_days'] + counts['half_days'] + counts['online_days']
    period_days = (end_date - start_date).days + 1
    absence.cap(prorate(absence.salary, start_date, end_date, data.settings))
    deductions = absence.amount + absence.leave_amount
    return {
        'additions': Decimal('0'),
        'deductions': deductions,
        'breakdown': {'deductions': absence.lines()},
        'warnings': absence.warnings(present_days),
        'details': {
            **counts,
            **absence.details(),
            'period_days': period_days,
            'daily_rate': str(daily_amount(absence.salary, end_date, data.settings)),
            'total_deductions': str(deductions),
        },
        'notes': (
            f"الفترة: {period_days} يوم | "
            f"أيام كاملة: {counts['full_days']}, "
            f"أنصاف أيام: {counts['half_days']}, "
            f"أيام أونلاين: {counts['online_days']}, "
            f"غياب بعذر: {counts['excused_absences']}, "
            f"غياب بدون عذر: {counts['unexcused_absences']}, "
            f"خصم الغياب: {_money(absence.amount)}"
            + (f", خصم الإجازات: {_money(absence.leave_amount)}" if absence.leave_amount else "")
        )
    }


def _daily_leave(leaves):
    """الإجازة اليومية من إجازات اليوم؛ عند تداخل إجازتين تُعتمد الأعلى خصماً."""
    return max((x for x in leaves if x.leave_type == 'daily_leave'), key=lambda x: x.deduction_days, default=None)


def _leaves_on(employee, day, data):
    return [x for x in data.leaves.get(employee.id, []) if x.start_date <= day <= (x.end_date or x.start_date)]


def calculate_production_system_period(employee, start_date, end_date, data):
    """حساب راتب نظام الإنتاج لفترة محددة"""
    try:
        # جلب سجلات الإنتاج للفترة المحددة
        production_records = data.production.get(employee.id, [])

        # تهيئة المتغيرات للحساب
        total_production_value = Decimal('0')
        production_details = {
            'pieces': [],
            'quality_summary': {
                'A': {'count': 0, 'value': Decimal('0')},
                'B': {'count': 0, 'value': Decimal('0')},
                'C': {'count': 0, 'value': Decimal('0')},
                'D': {'count': 0, 'value': Decimal('0')},
                'E': {'count': 0, 'value': Decimal('0')}
            },
            'total_pieces': 0,
            'total_value': Decimal('0'),
            'daily_production': {},
            'period_info': {
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'total_days': (end_date - start_date).days + 1
            }
        }

        # معالجة كل سجل إنتاج
        for record in production_records:
            piece = record.piece
            date = record.date.strftime('%Y-%m-%d')
            quality_grade = record.quality_grade
            quantity = record.quantity
            
            # جلب سعر القطعة حسب مستوى الجودة
            price_levels = piece.price_levels
            piece_price = Decimal(str(price_levels.get(quality_grade, 0)))
            piece_total_value = piece_price * Decimal(str(quantity))

            # إضافة قيمة الإنتاج للمجموع
            total_production_value += piece_total_value
            
            # تحديث ملخص الجودة
            production_details['quality_summary'][quality_grade]['count'] += quantity
            production_details['quality_summary'][quality_grade]['value'] += piece_total_value
            
            # تحديث إجمالي القطع
            production_details['total_pieces'] += quantity

            # تجميع الإنتاج اليومي
            if date not in production_details['daily_production']:
                production_details['daily_production'][date] = {
                    'pieces': [],
                    'total_value': Decimal('0'),
                    'total_pieces': 0
                }

            # إضافة تفاصيل القطعة
            piece_details = {
                'piece_id': piece.id,
                'piece_number': piece.piece_number,
                'piece_name': piece.piece_name,
                'quantity': quantity,
                'quality_grade': quality_grade,
                'price': str(piece_price),
                'total_value': str(piece_total_value),
                'notes': record.notes
            }

            production_details['pieces'].append(piece_details)
            production_details['daily_production'][date]['pieces'].append(piece_details)
            production_details['daily_production'][date]['total_value'] += piece_total_value
            production_details['daily_production'][date]['total_pieces'] += quantity

        # تحويل القيم العشرية إلى نصوص للـ JSON
        for grade in production_details['quality_summary']:
            production_details['quality_summary'][grade]['value'] = str(
                production_details['quality_summary'][grade]['value']
            )

        for date in production_details['daily_production']:
            production_details['daily_production'][date]['total_value'] = str(
                production_details['daily_production'][date]['total_value']
            )

        production_details['total_value'] = str(total_production_value)

        # إنشاء ملخص للملاحظات
        quality_summary_notes = []
        for grade in 'ABCDE':
            count = production_details['quality_summary'][grade]['count']
            if count > 0:
                value = production_details['quality_summary'][grade]['value']
                quality_summary_notes.append(f"جودة {grade}: {count} قطعة بقيمة {value}")

        period_days = (end_date - start_date).days + 1
        notes = (
            f"الفترة: {period_days} يوم | "
            f"إجمالي القطع: {production_details['total_pieces']}, "
            f"إجمالي القيمة: {total_production_value}"
        )
        
        if quality_summary_notes:
            notes += f" | {' | '.join(quality_summary_notes)}"

        return {
            'additions': total_production_value,
            'breakdown': {'additions': _lines(
                'الإنتاج', total_production_value, f"{production_details['total_pieces']} قطعة",
                [_item(day, f"{x['total_pieces']} قطعة", x['total_value'])
                 for day, x in sorted(production_details['daily_production'].items())])},
            'notes': notes,
            'details': production_details
        }

    except Exception as e:
        raise Exception(f"Error in production system period calculation: {str(e)}")


def calculate_shift_system_period(employee, start_date, end_date, data):
    """نظام الورديات: الراتب كامل، يُخصم منه الغياب والتأخير ويُضاف الإضافي"""
    settings = data.settings
    shift = data.shifts.get(employee.shift_id)
    if not shift:
        return {
            'additions': Decimal('0'),
            'deductions': Decimal('0'),
            'details': {},
            'warnings': ['لا توجد وردية محددة للموظف: لم يُحسب الغياب'] if settings.use_attendance else [],
            'notes': "لا توجد وردية محددة للموظف"
        }

    job_title = employee.job_title
    allowed_break_minutes = convert_time_to_minutes((job_title and job_title.allowed_break_time) or "00:00")
    overtime_hour_value = Decimal(str((job_title and job_title.overtime_hour_value) or 0))
    delay_minute_value = Decimal('0')
    if settings.deduct_delays and job_title:
        delay_minute_value = Decimal(str(job_title.delay_minute_value or 0))

    monthly_salary = Decimal(str(employee.salary or 0))
    if settings.use_attendance:
        daily_rate = daily_amount(monthly_salary, end_date, settings)
    else:
        daily_rate = Decimal(str(employee.daily_rate)) if employee.daily_rate else monthly_salary / Decimal('30')

    punches = data.attendances.get(employee.id, {})
    absence = AbsenceCounter(employee, data)
    totals = dict.fromkeys(('working_minutes', 'overtime_minutes', 'delay_minutes', 'excess_break_minutes'), 0)
    total_approved_leave_value = Decimal('0')
    working_days = present_days = leave_days = holiday_days = off_days_worked = missing_checkouts = 0
    daily_records = []
    leave_summary = []

    for day in _date_range(start_date, end_date):
        is_working_day, day_start, day_end = data.schedule(shift, day)
        day_punches = punches.get(day, [])
        record = {
            'date': day.isoformat(), 'day_name': get_day_name_english(day), 'is_working_day': is_working_day,
            'working_minutes': 0, 'overtime_minutes': 0, 'delay_minutes': 0,
            'break_minutes': 0, 'excess_break_minutes': 0,
        }
        daily_records.append(record)

        if not is_working_day:
            record['notes'] = 'يوم غير عمل حسب الوردية'
            if day_punches:
                off_days_worked += 1
                record['notes'] += ' - يوجد حضور'
            continue

        working_days += 1
        record['scheduled_start'] = day_start.strftime('%H:%M')
        record['scheduled_end'] = day_end.strftime('%H:%M')

        # الإجازات المعتمدة: اليوم ضمن الراتب أصلاً فلا يُضاف، وقد يُخصم حسب deduction_days لكل إجازة
        # (السلوك القديم فقط كان يضيف قيمتها فوق الراتب الكامل)
        leaves = _leaves_on(employee, day, data)
        daily_leave = _daily_leave(leaves)
        hourly_leaves = [x for x in leaves if x.leave_type == 'hourly_leave']
        leave_hours = sum(x.hours or 0 for x in hourly_leaves)
        for leave in leaves:
            hours = None if leave.leave_type == 'daily_leave' else (leave.hours or 0)
            value = daily_rate if hours is None else daily_rate / Decimal('8') * hours
            if not settings.use_attendance:
                total_approved_leave_value += value
            leave_summary.append({
                'date': day.isoformat(), 'leave_type': leave.leave_type, 'hours': hours,
                'transaction_id': leave.transaction_id, 'value': str(value), 'reason': leave.reason,
            })
        record['approved_leave_hours'] = leave_hours

        if not settings.use_attendance:
            continue

        holiday = data.holiday(employee, day)
        if holiday:
            holiday_days += 1
            record['notes'] = f'عطلة: {holiday.name}'
            if day_punches:
                present_days += 1
            elif holiday.is_paid is False:
                absence.deduct(day, Decimal('1'), 'عطلة غير مدفوعة')
                record['notes'] += ' (غير مدفوعة)'
            continue

        if daily_leave:
            leave_days += 1
            absence.on_leave(day, daily_leave.deduction_days, daily_leave.reason)
            record['notes'] = 'إجازة يومية معتمدة'
            continue

        day_hours = Decimal(calculate_day_duration_minutes(day_start, day_end)) / 60
        covered = leave_hours / day_hours
        for leave in hourly_leaves:
            # بنسبة ساعاتها من اليوم، ومجموع الساعات لا يتجاوز يوماً كاملاً
            share = (leave.hours or 0) / max(day_hours, Decimal(leave_hours))
            absence.on_leave(day, leave.deduction_days * share, _join(f'{leave.hours} ساعة', leave.reason))

        if not day_punches:
            record['notes'] = absence.absent(day, covered)
            continue

        present_days += 1
        result = process_shift_day(
            day_punches, day_start, day_end,
            data.grace_minutes(shift, day, 'check_in'),
            data.grace_minutes(shift, day, 'check_out'),
            allowed_break_minutes, leave_hours * 60,
        )
        record.update(result)
        missing_checkouts += result['missing_checkout']
        for key in totals:
            totals[key] += result[key]

    # معامل الإضافي للموظف: 0 = بدون أجر إضافي حتى لو وُجدت دقائق إضافي
    overtime_value = Decimal(totals['overtime_minutes']) / Decimal('60') * overtime_hour_value
    if employee.overtime_multiplier is not None and Decimal(str(employee.overtime_multiplier)) == 0:
        overtime_hour_value = overtime_value = Decimal('0')
    delay_deductions = Decimal(totals['delay_minutes']) * delay_minute_value
    break_deductions = Decimal(totals['excess_break_minutes']) * delay_minute_value
    absence.cap(prorate(monthly_salary, start_date, end_date, settings))

    period_days = (end_date - start_date).days + 1
    warnings = []
    notes = [f"الفترة: {period_days} يوم", f"أيام العمل: {working_days}"]
    if settings.use_attendance:
        warnings = absence.warnings(present_days)
        if missing_checkouts:
            warnings.append(f'أيام بلا بصمة خروج: {missing_checkouts}')
        notes += [
            f"أيام الحضور: {present_days}",
            f"أيام الغياب: {len(absence.absent_dates)}",
            f"خصم الغياب: {_money(absence.amount)}",
        ]
        if leave_days:
            notes.append(f"أيام إجازة: {leave_days}")
        if absence.leave_amount:
            notes.append(f"خصم الإجازات: {_money(absence.leave_amount)}")
        if holiday_days:
            notes.append(f"عطل رسمية: {holiday_days}")
        if off_days_worked:
            notes.append(f"حضور في أيام العطلة: {off_days_worked}")
        notes += [
            f"ساعات العمل: {totals['working_minutes'] // 60}",
            f"ساعات إضافي: {totals['overtime_minutes'] // 60}",
            f"دقائق تأخير: {totals['delay_minutes']}",
            f"دقائق استراحة زائدة: {totals['excess_break_minutes']}",
        ]
    elif total_approved_leave_value:
        notes.append(f"قيمة الإجازات المعتمدة: {_money(total_approved_leave_value)}")

    return {
        'additions': overtime_value + total_approved_leave_value,
        'deductions': absence.amount + absence.leave_amount + delay_deductions + break_deductions,
        'breakdown': {
            'additions': (
                _lines('الإضافي', overtime_value, f"{totals['overtime_minutes']} دقيقة",
                       _minutes_items(daily_records, 'overtime_minutes', overtime_hour_value / 60))
                + _lines('قيمة الإجازات المعتمدة', total_approved_leave_value, items=[
                    _item(x['date'], _join('إجازة' if x['hours'] is None else f"إجازة {x['hours']} ساعة", x['reason']),
                          x['value']) for x in leave_summary])
            ),
            'deductions': (
                absence.lines()
                + _lines('التأخير والخروج المبكر', delay_deductions, f"{totals['delay_minutes']} دقيقة",
                         _minutes_items(daily_records, 'delay_minutes', delay_minute_value))
                + _lines('الاستراحة الزائدة', break_deductions, f"{totals['excess_break_minutes']} دقيقة",
                         _minutes_items(daily_records, 'excess_break_minutes', delay_minute_value))
            ),
        },
        'warnings': warnings,
        'details': {
            'period_info': {
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'total_days': period_days,
                'working_days': working_days
            },
            # بلا حساب من الحضور لا تُعرض أصفار توحي بأن الغياب حُسب
            **({
                'present_days': present_days,
                'leave_days': leave_days,
                'holiday_days': holiday_days,
                'off_days_worked': off_days_worked,
                **absence.details(),
            } if settings.use_attendance else {}),
            **{f'total_{key}': value for key, value in totals.items()},
            'overtime_value': str(overtime_value),
            'delay_deductions': str(delay_deductions),
            'break_deductions': str(break_deductions),
            'approved_leave_value': str(total_approved_leave_value),
            'daily_rate': str(daily_rate),
            'daily_records': daily_records,
            'leave_summary': leave_summary,
            'shift_info': {
                'shift_name': shift.name,
                'allowed_delay_minutes': shift.allowed_delay_minutes,
                'allowed_exit_minutes': shift.allowed_exit_minutes,
                'allowed_break_minutes': allowed_break_minutes,
                'daily_schedule': shift.daily_schedule,
                'weekly_rotation_enabled': bool(shift.weekly_rotation_enabled),
                'alternate_daily_schedule': shift.alternate_daily_schedule,
                'rotation_week_start_day': shift.rotation_week_start_day,
                'rotation_anchor_date': (
                    shift.rotation_anchor_date.strftime('%Y-%m-%d') if shift.rotation_anchor_date else None
                ),
            }
        },
        'notes': " | ".join(notes[:1]) + " | " + ", ".join(notes[1:])
    }


def process_shift_day(punches, day_start_time, day_end_time, grace_in, grace_out,
                      allowed_break_minutes, leave_minutes):
    """
    تحليل بصمات يوم عمل واحد بالدقائق. يدعم الوردية الليلية (تنتهي في اليوم التالي)
    والبصمة الناقصة (دخول بلا خروج أو العكس).
    """
    shift_start = time_to_minutes(day_start_time)
    shift_minutes = calculate_day_duration_minutes(day_start_time, day_end_time)
    shift_end = shift_start + shift_minutes
    overnight = shift_end > 24 * 60

    def minutes(value):
        if value is None:
            return None
        result = time_to_minutes(value)
        # بصمة بعد منتصف الليل في وردية ليلية تتبع اليوم التالي
        return result + 24 * 60 if overnight and result < shift_start - 12 * 60 else result

    check_ins, check_outs, periods = [], [], []
    for punch in punches:
        check_in, check_out = minutes(punch.checkInTime), minutes(punch.checkOutTime)
        if check_in is not None and check_out is not None:
            if check_out < check_in:
                check_out += 24 * 60
            periods.append((check_in, check_out))
        if check_in is not None:
            check_ins.append(check_in)
        if check_out is not None:
            check_outs.append(check_out)

    working_minutes = break_minutes = 0
    previous_end = None
    for period_start, period_end in sorted(periods):
        if previous_end is not None:
            break_minutes += max(0, period_start - previous_end)
            period_start = max(period_start, previous_end)
        working_minutes += max(0, period_end - period_start)
        previous_end = max(previous_end or 0, period_end)

    # بعد آخر دخول بلا خروج لا نعرف وقت الانصراف: لا يُحسب خروجاً مبكراً
    missing_checkout = not check_outs or (bool(check_ins) and max(check_ins) > max(check_outs))
    late = max(0, min(check_ins) - shift_start - grace_in) if check_ins else 0
    early = 0 if missing_checkout else max(0, shift_end - max(check_outs) - grace_out)
    delay_minutes = max(0, min(late + early, shift_minutes) - leave_minutes)

    return {
        'working_minutes': working_minutes,
        'overtime_minutes': max(0, working_minutes - shift_minutes),
        'delay_minutes': delay_minutes,
        'break_minutes': break_minutes,
        'excess_break_minutes': max(0, break_minutes - allowed_break_minutes),
        'missing_checkout': missing_checkout,
        'periods': [{'start': s, 'end': e, 'duration': e - s} for s, e in sorted(periods)],
        'first_check_in': minutes_to_time_str(min(check_ins) if check_ins else None),
        'last_check_out': minutes_to_time_str(max(check_outs) if check_outs else None),
        'notes': f'يوم عمل - عمل فعلي: {working_minutes} دقيقة'
    }


def get_day_name_english(date):
    """الحصول على اسم اليوم بالإنجليزية"""
    days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
    return days[date.weekday()]


def calculate_day_duration_minutes(start_time, end_time):
    """مدة الوردية بالدقائق؛ إن انتهت قبل بدايتها فهي تمتد لليوم التالي"""
    duration = time_to_minutes(end_time) - time_to_minutes(start_time)
    return duration if duration > 0 else duration + 24 * 60


def calculate_hourly_system_period(employee, start_date, end_date, data):
    """النظام الساعي: الأعلى بين أجر الساعات وأجر أيام الحضور"""
    hourly_rate = Decimal(str(employee.profession.hourly_rate))
    daily_rate = Decimal(str(employee.profession.daily_rate))

    period_details = []
    total_hours = Decimal('0')
    missing_checkouts = 0
    for day, punches in sorted(data.attendances.get(employee.id, {}).items()):
        if day < start_date:
            continue
        periods = []
        day_hours = Decimal('0')
        for punch in punches:
            if not (punch.checkInTime and punch.checkOutTime):
                missing_checkouts += 1
                continue
            hours = calculate_hours_worked(punch.checkInTime, punch.checkOutTime)
            day_hours += hours
            periods.append({
                'check_in': punch.checkInTime.strftime('%H:%M'),
                'check_out': punch.checkOutTime.strftime('%H:%M'),
                'hours': str(hours)
            })
        period_details.append({
            'date': day.isoformat(),
            'total_hours': str(day_hours),
            'amount_by_hours': str(day_hours * hourly_rate),
            'amount_by_day': str(daily_rate),
            'periods': periods
        })
        total_hours += day_hours

    total_days = len(period_details)
    amount_by_hours = total_hours * hourly_rate
    amount_by_days = Decimal(total_days) * daily_rate
    by_hours = amount_by_hours > amount_by_days
    period_days = (end_date - start_date).days + 1

    return {
        'additions': max(amount_by_hours, amount_by_days),
        'breakdown': {'additions': _lines(
            'أجر الساعات' if by_hours else 'أجر الأيام', max(amount_by_hours, amount_by_days),
            f'{_money(total_hours)} ساعة' if by_hours else f'{total_days} يوم',
            [_item(x['date'], f"{_money(x['total_hours'])} ساعة",
                   x['amount_by_hours'] if by_hours else x['amount_by_day']) for x in period_details])},
        'deductions': Decimal('0'),
        'warnings': [f'سجلات ناقصة (دخول أو خروج) لم تُحسب ساعاتها: {missing_checkouts}'] if missing_checkouts else [],
        'details': {
            'period_info': {
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'total_days': period_days
            },
            'total_days': total_days,
            'total_hours': str(total_hours),
            'hourly_rate': str(hourly_rate),
            'daily_rate': str(daily_rate),
            'total_amount_by_hours': str(amount_by_hours),
            'total_amount_by_days': str(amount_by_days),
            'daily_records': period_details
        },
        'notes': (
            f"الفترة: {period_days} يوم | "
            f"أيام العمل: {total_days}, "
            f"ساعات العمل: {_money(total_hours)}, "
            f"المبلغ حسب الساعات: {_money(amount_by_hours)}, "
            f"المبلغ حسب الأيام: {_money(amount_by_days)}"
        ) if total_days else "لا توجد سجلات حضور للفترة المحددة"
    }


def calculate_advances_period(advances):
    """مجموع السلف وتفاصيلها"""
    total = sum((Decimal(str(advance.amount)) for advance in advances), Decimal('0'))
    return {
        'amount': total,
        'details': [{
            'date': advance.date.strftime('%Y-%m-%d'),
            'amount': str(advance.amount),
            'document_number': advance.document_number,
            'notes': advance.notes
        } for advance in advances],
        'notes': f"إجمالي السلف للفترة: {_money(total)}" if total > 0 else ""
    }


def calculate_day_allowances_period(rows):
    """بدلات اليوم المحدد (مرة واحدة بدون تقسيط شهري)"""
    total = sum((Decimal(str(row.amount or 0)) for row in rows), Decimal('0'))
    return {
        'amount': total,
        'details': [{
            'id': row.id,
            'date': row.allowance_date.strftime('%Y-%m-%d'),
            'name': row.name,
            'amount': str(row.amount or 0),
            'notes': row.notes,
        } for row in rows],
        'notes': f"بدلات ليوم محدد: {_money(total)}" if total > 0 else "",
    }

def create_basic_result_period(employee, basic_salary, allowances, additions, deductions, notes, start_date, end_date):
    """إنشاء نتيجة أساسية للراتب للفترة المحددة"""
    net_salary = basic_salary + allowances + additions - deductions
    period_days = (end_date - start_date).days + 1
    
    return {
        'employee_id': employee.id,
        'employee_name': employee.full_name,
        'fingerprint_id': employee.fingerprint_id,
        **_currency_fields(employee),
        'position': employee.job_title.title_name if employee.job_title else 'غير محدد',
        'system_type': 'none',
        'failed': True,
        'warnings': ['تعذر حساب الراتب: الرقم المعروض هو الراتب الأساسي فقط'],
        'system_details': {},
        'dynamic_components': [],
        'day_allowances': [],
        'breakdown': {'additions': [], 'deductions': _insurance_lines(deductions)},
        'basic_salary': str(basic_salary),
        'allowances': str(allowances),
        'additions': str(additions),
        'deductions': str(deductions),
        'net_salary': str(net_salary),
        'notes': notes,
        'calculation_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'period_info': {
            'start_date': start_date.strftime('%Y-%m-%d'),
            'end_date': end_date.strftime('%Y-%m-%d'),
            'total_days': period_days
        }
    }

# إضافة endpoint للحصول على راتب موظف واحد لفترة محددة
@payroll_bp.route('/api/payroll/employee/<int:employee_id>/period', methods=['POST'])
@token_required
def calculate_employee_period_payroll(user, employee_id):
    """
    حساب راتب موظف معين لفترة محددة
    """
    try:
        data = request.get_json()
        required_fields = ['start_date', 'end_date']
        missing_fields = [field for field in required_fields if field not in data]
        if missing_fields:
            return jsonify({'message': f'Missing fields: {", ".join(missing_fields)}'}), 400

        # تحويل التواريخ
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'message': 'Invalid date format. Use YYYY-MM-DD'}), 400

        # التحقق من صحة الفترة
        if start_date > end_date:
            return jsonify({'message': 'Start date cannot be after end date'}), 400

        if end_date > date.today():
            return jsonify({'message': 'End date cannot be in the future'}), 400

        # البحث عن الموظف
        employee = Employee.query.get(employee_id)
        if not employee:
            return jsonify({'message': f'Employee with ID {employee_id} not found'}), 404
        if not user.can_view_employee(employee):
            return jsonify({'message': 'ليس لديك صلاحية الوصول لهذا الموظف'}), 403

        # حساب راتب الموظف للفترة المحددة
        salary_result = calculate_employee_salary_period(employee, start_date, end_date)
        
        return jsonify(salary_result), 200

    except Exception as e:
        print(f"Error in calculate_employee_period_payroll: {str(e)}")
        return jsonify({'message': f'Error calculating employee payroll: {str(e)}'}), 500

# دوال مساعدة (نفس الدوال الموجودة في الكود الأصلي)
def update_monthly_system_statistics(stats, salary_result):
    """تحديث إحصائيات النظام الشهري"""
    stats['total_salaries'] += Decimal(salary_result['net_salary'])
    stats['total_additions'] += Decimal(salary_result['additions'])
    stats['total_deductions'] += Decimal(salary_result['deductions'])
    
    if 'system_details' in salary_result:
        attendance = salary_result['system_details']
        stats['attendance_summary']['full_days'] += attendance.get('full_days', 0)
        stats['attendance_summary']['half_days'] += attendance.get('half_days', 0)
        stats['attendance_summary']['online_days'] += attendance.get('online_days', 0)
        stats['attendance_summary']['excused_absences'] += attendance.get('excused_absences', 0)
        stats['attendance_summary']['unexcused_absences'] += attendance.get('unexcused_absences', 0)

def update_production_system_statistics(stats, salary_result):
    """تحديث إحصائيات نظام الإنتاج"""
    stats['total_salaries'] += Decimal(salary_result['net_salary'])
    
    if 'system_details' in salary_result:
        production = salary_result['system_details']
        stats['total_production_value'] += Decimal(production.get('total_value', '0'))
        stats['total_pieces'] += production.get('total_pieces', 0)
        
        # تحديث ملخص الجودة
        for grade in 'ABCDE':
            if 'quality_summary' in production and grade in production['quality_summary']:
                grade_stats = production['quality_summary'][grade]
                stats['quality_summary'][grade]['count'] += grade_stats.get('count', 0)
                stats['quality_summary'][grade]['value'] += Decimal(str(grade_stats.get('value', '0')))

def update_shift_system_statistics(stats, salary_result):
    """تحديث إحصائيات نظام الورديات مع إضافة خصومات الغياب"""
    stats['total_salaries'] += Decimal(salary_result['net_salary'])
    
    if 'system_details' in salary_result:
        shift = salary_result['system_details']
        stats['total_working_hours'] += shift.get('total_working_minutes', 0) // 60
        stats['total_overtime_hours'] += shift.get('total_overtime_minutes', 0) // 60
        stats['total_delay_minutes'] += shift.get('total_delay_minutes', 0)
        stats['total_break_minutes'] += shift.get('total_excess_break_minutes', 0)
        
        stats['total_absence_deductions'] += Decimal(shift.get('absence_deductions', '0'))
        stats['total_absent_days'] += shift.get('absent_days', 0)

def format_decimal_values(statistics):
    """تنسيق القيم العشرية إلى نصوص"""
    for key in statistics:
        if isinstance(statistics[key], Decimal):
            statistics[key] = str(statistics[key])

def format_system_statistics(systems_stats):
    """تنسيق إحصائيات الأنظمة"""
    for system in systems_stats.values():
        for key, value in system.items():
            if isinstance(value, Decimal):
                system[key] = str(value)
            elif isinstance(value, dict):
                for sub_key, sub_value in value.items():
                    if isinstance(sub_value, dict):
                        for k, v in sub_value.items():
                            if isinstance(v, Decimal):
                                sub_value[k] = str(v)

def time_to_minutes(time_obj):
    """تحويل كائن الوقت إلى دقائق"""
    return time_obj.hour * 60 + time_obj.minute

def minutes_to_time_str(minutes):
    """تحويل الدقائق إلى نص يمثل الوقت"""
    if minutes is None:
        return None
    hours = minutes // 60
    mins = minutes % 60
    return f"{hours:02d}:{mins:02d}"

def convert_time_to_minutes(time_str):
    """تحويل نص الوقت إلى دقائق"""
    try:
        hours, minutes = map(int, time_str.split(':'))
        return hours * 60 + minutes
    except:
        return 0

def calculate_hours_worked(check_in, check_out):
    """حساب عدد ساعات العمل بين وقتين"""
    try:
        check_in_minutes = check_in.hour * 60 + check_in.minute
        check_out_minutes = check_out.hour * 60 + check_out.minute
        total_minutes = check_out_minutes - check_in_minutes
        if total_minutes < 0:
            total_minutes += 24 * 60  # الخروج بعد منتصف الليل
        return Decimal(str(total_minutes)) / Decimal('60')
    except Exception as e:
        print(f"Error calculating hours worked: {str(e)}")
        return Decimal('0')
    



# ==================== HTML Templates ====================

PAYSLIP_HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>وصل الراتب - {{ employee_name }}</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        @page {
            size: A4;
            margin: 10mm;
        }

        @media print {
            body {
                margin: 0;
                padding: 0;
            }
            
            .payslip-container {
                page-break-inside: avoid;
                margin: 0;
                padding: 0;
            }

            .no-print {
                display: none !important;
            }

            a {
                color: inherit;
                text-decoration: none;
            }
        }

        body {
            font-family: 'Arial', 'Segoe UI', sans-serif;
            line-height: 1.6;
            color: #333;
            background-color: #f5f5f5;
            padding: 20px;
        }

        .payslip-container {
            background-color: white;
            max-width: 21cm;
            height: 29.7cm;
            margin: 0 auto;
            padding: 20mm;
            box-shadow: 0 0 10px rgba(0,0,0,0.1);
        }

        /* ========== Header ========== */
        .payslip-header {
            text-align: center;
            border-bottom: 3px solid #1f4788;
            padding-bottom: 15px;
            margin-bottom: 20px;
        }

        .company-name {
            font-size: 18px;
            font-weight: bold;
            color: #1f4788;
            margin-bottom: 5px;
        }

        .payslip-title {
            font-size: 16px;
            font-weight: bold;
            color: #34568B;
            margin-bottom: 10px;
        }

        .company-details {
            font-size: 9px;
            color: #666;
        }

        /* ========== Employee Info ========== */
        .employee-info {
            background-color: #f0f4f8;
            border: 1px solid #d0d0d0;
            padding: 12px;
            margin-bottom: 15px;
            display: grid;
            grid-template-columns: 1fr 1fr 1fr;
            gap: 10px;
            font-size: 10px;
        }

        .info-item {
            text-align: right;
        }

        .info-label {
            font-weight: bold;
            color: #1f4788;
            display: inline;
        }

        .info-value {
            color: #333;
            display: inline;
        }

        /* ========== Salary Details Table ========== */
        .salary-table {
            width: 100%;
            border-collapse: collapse;
            margin-bottom: 15px;
            font-size: 10px;
        }

        .salary-table th {
            background-color: #1f4788;
            color: white;
            padding: 10px;
            text-align: right;
            font-weight: bold;
            border: 1px solid #1f4788;
        }

        .salary-table td {
            padding: 8px 10px;
            text-align: right;
            border: 1px solid #d0d0d0;
        }

        .salary-table tr:nth-child(even) {
            background-color: #f9f9f9;
        }

        .salary-table tr:hover {
            background-color: #f0f4f8;
        }

        .table-section-header {
            background-color: #34568B;
            color: white;
            font-weight: bold;
        }

        .total-row {
            background-color: #27ae60 !important;
            color: white;
            font-weight: bold;
            font-size: 11px;
        }

        .total-row td {
            border-color: #27ae60;
        }

        .separator-row {
            background-color: white !important;
            border-top: 2px solid #1f4788;
            border-bottom: 2px solid #1f4788;
        }

        .separator-row td {
            background-color: white !important;
            border: none;
            padding: 3px;
        }

        /* ========== Breakdown Details ========== */
        .breakdown-section {
            margin-bottom: 12px;
        }

        .breakdown-title {
            font-size: 10px;
            font-weight: bold;
            color: #34568B;
            margin-bottom: 6px;
            padding-bottom: 3px;
            border-bottom: 1px solid #d0d0d0;
        }

        .breakdown-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 9px;
        }

        .breakdown-table td {
            padding: 4px 8px;
            text-align: right;
            border: 1px solid #e0e0e0;
        }

        .breakdown-table tr:nth-child(even) {
            background-color: #fafafa;
        }

        .breakdown-label {
            background-color: #f0f4f8;
            font-weight: bold;
            width: 70%;
        }

        .breakdown-value {
            background-color: white;
            text-align: center;
            width: 30%;
        }

        /* ========== Notes ========== */
        .notes-section {
            background-color: #fff8dc;
            border-left: 3px solid #ffa500;
            padding: 8px;
            margin-bottom: 12px;
            font-size: 9px;
            color: #666;
            text-align: right;
        }

        .notes-section strong {
            color: #333;
            display: block;
            margin-bottom: 3px;
        }

        /* ========== Signatures ========== */
        .signatures-section {
            margin-top: 15px;
            padding-top: 15px;
            border-top: 1px solid #d0d0d0;
        }

        .signatures-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 9px;
        }

        .signatures-table td {
            padding: 20px 10px 5px 10px;
            text-align: center;
            border: none;
        }

        .signature-line {
            border-top: 1px solid #000;
            padding-top: 3px;
        }

        .signature-label {
            font-weight: bold;
            font-size: 9px;
        }

        /* ========== Footer ========== */
        .payslip-footer {
            text-align: center;
            font-size: 8px;
            color: #999;
            margin-top: 10px;
            padding-top: 10px;
            border-top: 1px dotted #d0d0d0;
        }

        /* ========== Print Controls ========== */
        .print-controls {
            no-print: true;
            text-align: center;
            margin-bottom: 20px;
            display: flex;
            gap: 10px;
            justify-content: center;
            flex-wrap: wrap;
        }

        .btn {
            padding: 10px 20px;
            border: none;
            border-radius: 4px;
            cursor: pointer;
            font-size: 14px;
            font-weight: bold;
            transition: all 0.3s ease;
        }

        .btn-print {
            background-color: #27ae60;
            color: white;
        }

        .btn-print:hover {
            background-color: #229954;
        }

        .btn-download {
            background-color: #3498db;
            color: white;
        }

        .btn-download:hover {
            background-color: #2980b9;
        }

        .btn-close {
            background-color: #e74c3c;
            color: white;
        }

        .btn-close:hover {
            background-color: #c0392b;
        }

        /* ========== Responsive ========== */
        @media screen and (max-width: 768px) {
            .employee-info {
                grid-template-columns: 1fr;
            }

            .salary-table th,
            .salary-table td {
                padding: 6px;
                font-size: 9px;
            }

            .payslip-container {
                padding: 15mm;
                height: auto;
            }
        }

        /* ========== Page Break ========== */
        .page-break {
            page-break-after: always;
        }

        /* ========== Status Badge ========== */
        .status-badge {
            display: inline-block;
            padding: 3px 8px;
            border-radius: 3px;
            font-size: 9px;
            font-weight: bold;
            margin-left: 5px;
        }

        .status-success {
            background-color: #d4edda;
            color: #155724;
        }

        .status-warning {
            background-color: #fff3cd;
            color: #856404;
        }

        .status-error {
            background-color: #f8d7da;
            color: #721c24;
        }
    </style>
</head>
<body>
    <!-- Print Controls -->
    <div class="print-controls no-print">
        <button class="btn btn-print" onclick="window.print()">
            🖨️ طباعة
        </button>
        <button class="btn btn-download" onclick="downloadHTML()">
            ⬇️ تحميل HTML
        </button>
        <button class="btn btn-close" onclick="window.close()">
            ✕ إغلاق
        </button>
    </div>

    <!-- Payslip Container -->
    <div class="payslip-container">
        <!-- Header -->
        <div class="payslip-header">
            <div class="company-name">شركتنا للخدمات</div>
            <div class="company-details">
                العنوان: مصر | الهاتف: 0500000000 | الرقم الضريبي: 123456789
            </div>
            <div class="payslip-title">وصل الراتب الشهري</div>
        </div>

        <!-- Employee Information -->
        <div class="employee-info">
            <div class="info-item">
                <span class="info-label">الاسم:</span>
                <span class="info-value">{{ employee_name }}</span>
            </div>
            <div class="info-item">
                <span class="info-label">رقم الموظف:</span>
                <span class="info-value">{{ employee_id }}</span>
            </div>
            <div class="info-item">
                <span class="info-label">البصمة:</span>
                <span class="info-value">{{ fingerprint_id }}</span>
            </div>
            <div class="info-item">
                <span class="info-label">المنصب:</span>
                <span class="info-value">{{ position }}</span>
            </div>
            <div class="info-item">
                <span class="info-label">نظام العمل:</span>
                <span class="info-value">{{ system_type }}</span>
            </div>
            <div class="info-item">
                <span class="info-label">الفترة:</span>
                <span class="info-value">{{ period_start }} إلى {{ period_end }} ({{ period_days }} يوم)</span>
            </div>
        </div>

        <!-- Salary Details Table -->
        <table class="salary-table">
            <thead>
                <tr>
                    <th>البند</th>
                    <th>المبلغ ({{ currency_symbol }})</th>
                    <th>ملاحظات</th>
                </tr>
            </thead>
            <tbody>
                {% if basic_salary > 0 %}
                <tr>
                    <td>الراتب الأساسي</td>
                    <td>{{ "%.2f"|format(basic_salary) }}</td>
                    <td>أساسي</td>
                </tr>
                {% endif %}

                {% if allowances > 0 %}
                <tr>
                    <td>البدلات</td>
                    <td>{{ "%.2f"|format(allowances) }}</td>
                    <td>إضافات شهرية</td>
                </tr>
                {% endif %}

                {% if additions > 0 %}
                <tr>
                    <td>الإضافات</td>
                    <td>{{ "%.2f"|format(additions) }}</td>
                    <td>من نظام {{ system_type }}</td>
                </tr>
                {% endif %}

                {% if deductions > 0 %}
                <tr>
                    <td>الخصومات</td>
                    <td>-{{ "%.2f"|format(deductions) }}</td>
                    <td>تأمين وسلف</td>
                </tr>
                {% endif %}

                <tr class="separator-row">
                    <td colspan="3"></td>
                </tr>

                <tr class="total-row">
                    <td>الراتب الصافي</td>
                    <td>{{ "%.2f"|format(net_salary) }}</td>
                    <td>المبلغ المستحق</td>
                </tr>
            </tbody>
        </table>

        <!-- Breakdown Details -->
        {% if system_details %}
        <div class="breakdown-section">
            <div class="breakdown-title">{{ breakdown_title }}</div>
            <table class="breakdown-table">
                {% for key, value in breakdown_details.items() %}
                <tr>
                    <td class="breakdown-label">{{ key }}</td>
                    <td class="breakdown-value">{{ value }}</td>
                </tr>
                {% endfor %}
            </table>
        </div>
        {% endif %}

        <!-- Notes -->
        {% if notes %}
        <div class="notes-section">
            <strong>ملاحظات:</strong>
            {{ notes }}
        </div>
        {% endif %}

        <!-- Signatures -->
        <div class="signatures-section">
            <table class="signatures-table">
                <tr>
                    <td style="width: 33%">توقيع الموظف</td>
                    <td style="width: 33%">توقيع المدير</td>
                    <td style="width: 33%">توقيع الحسابات</td>
                </tr>
                <tr>
                    <td class="signature-line">__________________</td>
                    <td class="signature-line">__________________</td>
                    <td class="signature-line">__________________</td>
                </tr>
                <tr>
                    <td>{{ current_date }}</td>
                    <td></td>
                    <td></td>
                </tr>
            </table>
        </div>

        <!-- Footer -->
        <div class="payslip-footer">
            <p>هذا الوصل يثبت استلام الراتب. يرجى مراجعة الحسابات والتأكد من صحة البيانات</p>
            <p>{{ generated_at }}</p>
        </div>
    </div>

    <script>
        function downloadHTML() {
            const element = document.querySelector('.payslip-container');
            const html = `
                <!DOCTYPE html>
                <html lang="ar" dir="rtl">
                <head>
                    <meta charset="UTF-8">
                    <title>وصل الراتب - {{ employee_name }}</title>
                    <style>
                        ${document.querySelector('style').textContent}
                    </style>
                </head>
                <body>
                    ${element.outerHTML}
                </body>
                </html>
            `;
            
            const blob = new Blob([html], { type: 'text/html' });
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = 'payslip_{{ employee_id }}_{{ period_start }}.html';
            a.click();
            window.URL.revokeObjectURL(url);
        }
    </script>
</body>
</html>
"""

# ==================== Helper Functions ====================

def format_currency(value):
    """تنسيق القيمة كعملة"""
    try:
        val = float(value)
        return f"{val:,.2f}"
    except:
        return str(value)

def get_system_type_display(system_type):
    """الحصول على اسم نظام العمل للعرض"""
    system_map = {
        'monthly': 'نظام شهري',
        'production': 'نظام إنتاج',
        'shift': 'نظام ورديات',
        'hourly': 'نظام ساعي',
        'none': 'غير محدد'
    }
    return system_map.get(system_type, system_type)

def get_breakdown_details(salary_result, system_type):
    """الحصول على تفاصيل النظام للعرض"""
    details = {}
    system_details = salary_result.get('system_details', {})
    
    if system_type == 'monthly' and system_details:
        details = {
            'أيام كاملة': str(system_details.get('full_days', 0)),
            'أنصاف أيام': str(system_details.get('half_days', 0)),
            'أيام أونلاين': str(system_details.get('online_days', 0)),
            'غياب بعذر': str(system_details.get('excused_absences', 0)),
            'غياب بدون عذر': str(system_details.get('unexcused_absences', 0)),
            'خصم الغياب': format_currency(system_details.get('total_deductions', 0)),
        }
    
    elif system_type == 'production' and system_details:
        details = {
            'إجمالي القطع': str(system_details.get('total_pieces', 0)),
            'إجمالي القيمة': format_currency(system_details.get('total_value', 0)),
        }
        quality = system_details.get('quality_summary', {})
        for grade in ['A', 'B', 'C', 'D', 'E']:
            if grade in quality and quality[grade]['count'] > 0:
                details[f"جودة {grade}"] = f"{quality[grade]['count']} قطعة"
    
    elif system_type == 'shift' and system_details:
        details = {
            **({
                'أيام الحضور': str(system_details['present_days']),
                'أيام الغياب': str(system_details['absent_days']),
                'خصم الغياب': format_currency(system_details['absence_deductions']),
            } if 'absent_days' in system_details else {}),
            **({'خصم الإجازات': format_currency(system_details['leave_deductions'])}
               if float(system_details.get('leave_deductions', 0)) else {}),
            'قيمة اليوم': format_currency(system_details.get('daily_rate', 0)),
            'ساعات العمل': f"{system_details.get('total_working_minutes', 0) // 60} ساعة",
            'ساعات إضافية': f"{system_details.get('total_overtime_minutes', 0) // 60} ساعة",
            'دقائق التأخير': str(system_details.get('total_delay_minutes', 0)),
            'قيمة الإضافي': format_currency(system_details.get('overtime_value', 0)),
        }
        if system_details.get('approved_leave_value'):
            details['قيمة الإجازات'] = format_currency(system_details.get('approved_leave_value', 0))
    
    elif system_type == 'hourly' and system_details:
        details = {
            'إجمالي الساعات': system_details.get('total_hours', '0'),
            'معدل الساعة': format_currency(system_details.get('hourly_rate', 0)),
            'أجر اليوم': format_currency(system_details.get('daily_rate', 0)),
        }
    
    return details

# ==================== API Routes ====================

@payroll_bp.route('/api/reports/payslip/<int:employee_id>/period', methods=['POST'])
@token_required
def generate_payslip_html(user, employee_id):
    """
    إنشاء وصل راتب HTML قابل للطباعة
    
    URL: POST /api/payslip/2/period
    
    البيانات المطلوبة:
    {
        "start_date": "2024-12-01",
        "end_date": "2024-12-31"
    }
    
    الرد: صفحة HTML
    """
    try:
        data = request.get_json()
        
        # التحقق من البيانات المطلوبة
        if not data or 'start_date' not in data or 'end_date' not in data:
            return jsonify({
                'message': 'Missing required fields: start_date, end_date',
                'example': {
                    'start_date': '2024-12-01',
                    'end_date': '2024-12-31'
                }
            }), 400
        
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
        except ValueError:
            return jsonify({
                'message': 'Invalid date format. Use YYYY-MM-DD',
                'example': '2024-12-01'
            }), 400
        
        # التحقق من صحة الفترة
        if start_date > end_date:
            return jsonify({
                'message': 'Start date cannot be after end date'
            }), 400
        
        if end_date > date.today():
            return jsonify({
                'message': 'End date cannot be in the future'
            }), 400
        
        # البحث عن الموظف
        employee = Employee.query.get(employee_id)
        if not employee:
            return jsonify({
                'message': f'Employee with ID {employee_id} not found'
            }), 404
        if not user.can_view_employee(employee):
            return jsonify({'message': 'ليس لديك صلاحية الوصول لهذا الموظف'}), 403
        
        # حساب الراتب
        salary_result = calculate_employee_salary_period(employee, start_date, end_date)
        
        # تجهيز البيانات للنموذج
        system_type = salary_result.get('system_type', 'none')
        breakdown_details = get_breakdown_details(salary_result, system_type)
        
        context = {
            'currency_symbol': salary_result.get('currency_symbol') or currency_service.symbol(currency_service.employee_currency(employee)),
            'employee_name': employee.full_name,
            'employee_id': employee.id,
            'fingerprint_id': employee.fingerprint_id or '-',
            'position': salary_result.get('position', '-'),
            'system_type': get_system_type_display(system_type),
            'period_start': start_date.strftime('%Y-%m-%d'),
            'period_end': end_date.strftime('%Y-%m-%d'),
            'period_days': salary_result['period_info']['total_days'],
            'basic_salary': float(salary_result['basic_salary']),
            'allowances': float(salary_result['allowances']),
            'additions': float(salary_result['additions']),
            'deductions': float(salary_result['deductions']),
            'net_salary': float(salary_result['net_salary']),
            'system_details': bool(breakdown_details),
            'breakdown_title': f"تفاصيل {get_system_type_display(system_type)}",
            'breakdown_details': breakdown_details,
            'notes': salary_result.get('notes', ''),
            'current_date': datetime.now().strftime('%Y-%m-%d'),
            'generated_at': f"تم التوليد في: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        }
        
        # توليد HTML
        html_content = render_template_string(PAYSLIP_HTML_TEMPLATE, **context)
        
        return html_content, 200, {
            'Content-Type': 'text/html; charset=utf-8',
            'Content-Disposition': f'inline; filename="payslip_{employee_id}.html"'
        }
        
    except Exception as e:
        print(f"Error generating payslip: {str(e)}")
        return jsonify({
            'message': 'Error generating payslip',
            'error': str(e)
        }), 500

@payroll_bp.route('/api/payslip/<int:employee_id>/preview', methods=['POST'])
@token_required
def preview_payslip_data(user, employee_id):
    """
    معاينة بيانات الراتب (JSON)
    
    URL: POST /api/payslip/2/preview
    """
    try:
        data = request.get_json()
        
        if not data or 'start_date' not in data or 'end_date' not in data:
            return jsonify({
                'message': 'Missing required fields: start_date, end_date'
            }), 400
        
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
        except ValueError:
            return jsonify({
                'message': 'Invalid date format. Use YYYY-MM-DD'
            }), 400
        
        if start_date > end_date:
            return jsonify({
                'message': 'Start date cannot be after end date'
            }), 400
        
        # البحث عن الموظف
        employee = Employee.query.get(employee_id)
        if not employee:
            return jsonify({
                'message': f'Employee with ID {employee_id} not found'
            }), 404
        if not user.can_view_employee(employee):
            return jsonify({'message': 'ليس لديك صلاحية الوصول لهذا الموظف'}), 403
        
        # حساب الراتب
        salary_result = calculate_employee_salary_period(employee, start_date, end_date)
        
        # تحضير البيانات
        preview_data = {
            'status': 'success',
            'employee': {
                'id': employee.id,
                'full_name': employee.full_name,
                'fingerprint_id': employee.fingerprint_id,
                'position': salary_result.get('position', '-')
            },
            'salary_calculation': salary_result,
            'generated_at': datetime.now().isoformat()
        }
        
        return jsonify(preview_data), 200
        
    except Exception as e:
        return jsonify({
            'message': 'Error previewing payslip',
            'error': str(e)
        }), 500

@payroll_bp.route('/api/payslip/batch/html', methods=['POST'])
@token_required
def generate_batch_payslips_html(user):
    """
    إنشاء صفحة HTML تحتوي على عدة وصلات راتب
    
    URL: POST /api/payslip/batch/html
    
    البيانات:
    {
        "employee_ids": [1, 2, 3],
        "start_date": "2024-12-01",
        "end_date": "2024-12-31"
    }
    """
    try:
        data = request.get_json()
        
        if not data or 'employee_ids' not in data:
            return jsonify({
                'message': 'Missing required field: employee_ids (array of employee IDs)'
            }), 400
        
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
        except ValueError:
            return jsonify({
                'message': 'Invalid date format. Use YYYY-MM-DD'
            }), 400
        
        employee_ids = data.get('employee_ids', [])
        if not employee_ids or not isinstance(employee_ids, list):
            return jsonify({
                'message': 'employee_ids must be a non-empty list'
            }), 400
        
        # توليد وصلات متعددة
        payslips_html_parts = []
        errors = []
        
        by_id = {}
        for i in range(0, len(employee_ids), 1000):
            by_id.update((e.id, e) for e in Employee.query.filter(Employee.id.in_(employee_ids[i:i + 1000])))
        if not user.can_view_all():
            allowed = {e.id for e in user.get_accessible_employees(include_inactive=True)} | {user.employee_id}
            if any(emp_id not in allowed for emp_id in by_id):
                return jsonify({'message': 'ليس لديك صلاحية الوصول لبعض الموظفين المحددين'}), 403
        payroll_data = PayrollData(list(by_id.values()), start_date, end_date, get_settings())

        for emp_id in employee_ids:
            try:
                employee = by_id.get(emp_id)
                if not employee:
                    errors.append(f"Employee {emp_id} not found")
                    continue
                
                salary_result = calculate_employee_salary_period(employee, start_date, end_date, payroll_data)
                
                system_type = salary_result.get('system_type', 'none')
                breakdown_details = get_breakdown_details(salary_result, system_type)
                
                context = {
                    'currency_symbol': salary_result.get('currency_symbol') or currency_service.symbol(currency_service.employee_currency(employee)),
                    'employee_name': employee.full_name,
                    'employee_id': employee.id,
                    'fingerprint_id': employee.fingerprint_id or '-',
                    'position': salary_result.get('position', '-'),
                    'system_type': get_system_type_display(system_type),
                    'period_start': start_date.strftime('%Y-%m-%d'),
                    'period_end': end_date.strftime('%Y-%m-%d'),
                    'period_days': salary_result['period_info']['total_days'],
                    'basic_salary': float(salary_result['basic_salary']),
                    'allowances': float(salary_result['allowances']),
                    'additions': float(salary_result['additions']),
                    'deductions': float(salary_result['deductions']),
                    'net_salary': float(salary_result['net_salary']),
                    'system_details': bool(breakdown_details),
                    'breakdown_title': f"تفاصيل {get_system_type_display(system_type)}",
                    'breakdown_details': breakdown_details,
                    'notes': salary_result.get('notes', ''),
                    'current_date': datetime.now().strftime('%Y-%m-%d'),
                    'generated_at': f"تم التوليد في: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                }
                
                payslip_html = render_template_string(PAYSLIP_HTML_TEMPLATE, **context)
                payslips_html_parts.append(payslip_html)
                
            except Exception as e:
                errors.append(f"Error processing employee {emp_id}: {str(e)}")
                continue
        
        if not payslips_html_parts:
            return jsonify({
                'message': 'Could not generate any payslips',
                'errors': errors
            }), 400
        
        # دمج جميع الوصلات
        batch_html = f"""
        <!DOCTYPE html>
        <html lang="ar" dir="rtl">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>وصلات الراتب - دفعة متعددة</title>
            <style>
                body {{
                    font-family: Arial, sans-serif;
                    background-color: #f5f5f5;
                    padding: 20px;
                }}
                .batch-controls {{
                    text-align: center;
                    margin-bottom: 20px;
                    display: flex;
                    gap: 10px;
                    justify-content: center;
                    flex-wrap: wrap;
                }}
                .btn {{
                    padding: 10px 20px;
                    border: none;
                    border-radius: 4px;
                    cursor: pointer;
                    font-size: 14px;
                    font-weight: bold;
                }}
                .btn-print {{
                    background-color: #27ae60;
                    color: white;
                }}
                .btn-print:hover {{
                    background-color: #229954;
                }}
                @media print {{
                    .batch-controls {{ display: none !important; }}
                    .page-separator {{ page-break-after: always; }}
                }}
            </style>
        </head>
        <body>
            <div class="batch-controls">
                <button class="btn btn-print" onclick="window.print()">🖨️ طباعة الكل</button>
            </div>
        """
        
        for i, payslip in enumerate(payslips_html_parts):
            if i > 0:
                batch_html += '<div class="page-separator"></div>'
            batch_html += payslip
        
        batch_html += """
        </body>
        </html>
        """
        
        return batch_html, 200, {
            'Content-Type': 'text/html; charset=utf-8',
            'Content-Disposition': 'inline; filename="payslips_batch.html"'
        }
        
    except Exception as e:
        print(f"Error generating batch payslips: {str(e)}")
        return jsonify({
            'message': 'Error generating batch payslips',
            'error': str(e)
        }), 500
