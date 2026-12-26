# app/services/payroll_settings.py
# قواعد حساب الرواتب لكل زبون + دورة الراتب والتوزيع النسبي.
# المصدر بالترتيب: ما حُفظ من شاشة "إعدادات الرواتب"، ثم PAYROLL في app/config.py، ثم DEFAULTS.
#
# بلا إعداد: السلوك القديم كما هو (شهر تقويمي، بلا خصم غياب ولا قراءة للبصمات)
# حتى لا تتغير رواتب زبون قائم عند تحديث النسخة. مثال sdi في app/config.example.py.

from collections import namedtuple
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from flask import current_app

from app import db
from app.models.payroll_setting import PayrollSetting

DEFAULTS = {
    # أول يوم في دورة الراتب (1..28). 26 = من 26 الشهر السابق إلى 25 الشهر الحالي
    'period_start_day': 1,
    # على كم يوم يُقسم الراتب: 'period' = عدد أيام الدورة الفعلية (28..31)،
    # 'end_month' = أيام الشهر الذي تنتهي فيه الدورة، أو رقم ثابت مثل 30
    'month_days': 'period',
    # حساب الرواتب من سجلات الحضور (غياب، تأخير، إضافي، ساعات). False = السلوك القديم
    'use_attendance': False,
    # كم يوم راتب يُخصم عن كل يوم غياب بلا إجازة (1 = اليوم نفسه، 2 = يومان، 0 = بلا خصم)
    'absence_deduction_days': 1,
    # خصم دقائق التأخير والخروج المبكر والاستراحة الزائدة (بقيمة الدقيقة في المسمى الوظيفي)
    'deduct_delays': True,
    # إدخال المكافآت والجزاءات المسجلة ضمن الفترة في الراتب
    'include_rewards_penalties': False,
    # من بدأ العمل خلال الفترة يُحسب راتبه من تاريخ التعيين
    'prorate_joining': False,
    # لا يُخصم غياب ليوم لا توجد فيه بصمة لأي موظف (الأجهزة متوقفة)، بل يظهر تنبيه
    'skip_days_without_data': True,
    # لا يُخصم غياب لموظف بلا رقم بصمة وبلا أي حضور في الفترة، بل يظهر تنبيه
    'skip_employees_without_fingerprint': True,
}

# إعدادات أُلغيت وقد تبقى في صفوف محفوظة أو واجهة قديمة: تُتجاهل.
# خصم الإجازة صار يُحدد على كل إجازة (Leave.deduction_days)
_RETIRED = {'leave_deduction_days'}

PayrollSettings = namedtuple('PayrollSettings', list(DEFAULTS))


_FLAGS = [key for key, value in DEFAULTS.items() if isinstance(value, bool)]


def _without_retired(raw):
    return {key: value for key, value in raw.items() if key not in _RETIRED}


def parse(raw):
    """قيم خام → PayrollSettings. قيمة غير صالحة = خطأ واضح بدل رواتب خاطئة بصمت."""
    raw = _without_retired(raw)
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"إعدادات رواتب غير معروفة: {', '.join(sorted(unknown))}")
    values = {**DEFAULTS, **raw}

    day = values['period_start_day']
    if isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= 28:
        raise ValueError('يوم بداية الدورة يجب أن يكون بين 1 و 28')

    basis = values['month_days']
    fixed = isinstance(basis, int) and not isinstance(basis, bool) and 1 <= basis <= 31
    if basis not in ('period', 'end_month') and not fixed:
        raise ValueError('قسمة الراتب: أيام الدورة، أو أيام شهر نهايتها، أو رقم صحيح بين 1 و 31')

    try:
        absence = values['absence_deduction_days'] = Decimal(str(values['absence_deduction_days']))
    except InvalidOperation:
        raise ValueError('خصم يوم الغياب يجب أن يكون رقماً')
    if not absence.is_finite() or not 0 <= absence <= 10:
        raise ValueError('خصم يوم الغياب يجب أن يكون بين 0 و 10')

    for key in _FLAGS:
        if not isinstance(values[key], bool):
            raise ValueError(f'{key} يجب أن يكون true أو false')
    return PayrollSettings(**values)


def _stored():
    """(القيم الخام، المصدر)"""
    row = PayrollSetting.query.order_by(PayrollSetting.id.desc()).first()
    if row:
        return row.values, 'screen'
    configured = current_app.config.get('PAYROLL')
    return (configured, 'config') if configured else ({}, 'default')


def get_settings():
    return parse(_stored()[0])


def save_settings(changes, user):
    """يدمج التغييرات مع الإعدادات السارية ويحفظها صفاً جديداً. ValueError إن كانت غير صالحة."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError('لا توجد إعدادات للحفظ')
    values = _without_retired({**DEFAULTS, **_stored()[0], **changes})
    parse(values)
    db.session.add(PayrollSetting(values=values, changed_by_id=user.id, changed_by_name=user.username))
    db.session.commit()


def settings_history(limit=20):
    rows = PayrollSetting.query.order_by(PayrollSetting.id.desc()).limit(limit)
    return [{
        'changed_by': r.changed_by_name, 'changed_at': r.created_at.isoformat(), 'values': r.values,
    } for r in rows]


def _add_month(d):
    return date(d.year + 1, 1, d.day) if d.month == 12 else date(d.year, d.month + 1, d.day)


def period_for(target, start_day):
    """(بداية، نهاية) دورة الراتب التي يقع فيها التاريخ."""
    if target.day >= start_day:
        start = target.replace(day=start_day)
    else:
        previous_month = target.replace(day=1) - timedelta(days=1)
        start = previous_month.replace(day=start_day)
    return start, _add_month(start) - timedelta(days=1)


def month_divisor(target, settings):
    """عدد الأيام الذي يُقسم عليه الراتب الشهري في دورة هذا التاريخ."""
    if isinstance(settings.month_days, int):
        return settings.month_days
    start, end = period_for(target, settings.period_start_day)
    if settings.month_days == 'end_month':
        return (_add_month(end.replace(day=1)) - timedelta(days=1)).day
    return (end - start).days + 1


def daily_amount(monthly_amount, target, settings):
    return monthly_amount / Decimal(month_divisor(target, settings))


def prorate(monthly_amount, start_date, end_date, settings):
    """
    حصة الفترة من مبلغ شهري. الدورة الكاملة = المبلغ كاملاً مهما كان عدد أيامها،
    والجزء من دورة = أيامه × (المبلغ ÷ أيام الشهر).
    """
    total = Decimal('0')
    current = start_date
    while current <= end_date:
        cycle_start, cycle_end = period_for(current, settings.period_start_day)
        part_end = min(cycle_end, end_date)
        if current == cycle_start and part_end == cycle_end:
            total += monthly_amount
        else:
            days = (part_end - current).days + 1
            share = monthly_amount * Decimal(days) / Decimal(month_divisor(current, settings))
            total += min(share, monthly_amount)
        current = part_end + timedelta(days=1)
    return total


def settings_payload(today=None):
    """للواجهة: يوم بداية الدورة + الدورة الحالية وآخر دورة مكتملة."""
    raw, source = _stored()
    settings = parse(raw)
    today = today or date.today()
    current = period_for(today, settings.period_start_day)
    completed = current if current[1] <= today else period_for(
        current[0] - timedelta(days=1), settings.period_start_day)

    def as_dict(period):
        return {'start_date': period[0].isoformat(), 'end_date': period[1].isoformat()}

    return {
        'period_start_day': settings.period_start_day,
        'use_attendance': settings.use_attendance,
        'values': {key: float(v) if isinstance(v, Decimal) else v for key, v in settings._asdict().items()},
        'source': source,
        'current_period': as_dict(current),
        'last_completed_period': as_dict(completed),
    }
