# app/services/currency_service.py
# عملات الزبون وعملة كل موظف.
#
# المبالغ في القاعدة أرقام بلا عملة. كل موظف له عملة واحدة (employees.currency، فارغ = الافتراضية)
# وكل مبالغه بها: الراتب والبدلات والسلف والمكافآت والجزاءات، وقيم المسمى الوظيفي/المهنة تُحسب بعملته.
# عملات الزبون في app/config.py:
#   CURRENCIES = ['SYP', 'USD']     # المسموحة (الأولى افتراضية إن لم يُحدَّد DEFAULT_CURRENCY)
#   DEFAULT_CURRENCY = 'SYP'
# بلا إعداد: جنيه مصري فقط (سلوك النظام قبل دعم العملات).

from decimal import Decimal, InvalidOperation

from flask import current_app, has_app_context

CATALOG = {
    'EGP': {'code': 'EGP', 'name': 'جنيه مصري', 'symbol': 'ج.م', 'decimals': 2},
    'SYP': {'code': 'SYP', 'name': 'ليرة سورية', 'symbol': 'ل.س', 'decimals': 2},
    'USD': {'code': 'USD', 'name': 'دولار أمريكي', 'symbol': '$', 'decimals': 2},
    'SAR': {'code': 'SAR', 'name': 'ريال سعودي', 'symbol': 'ر.س', 'decimals': 2},
    'EUR': {'code': 'EUR', 'name': 'يورو', 'symbol': '€', 'decimals': 2},
    'TRY': {'code': 'TRY', 'name': 'ليرة تركية', 'symbol': 'ل.ت', 'decimals': 2},
}

FALLBACK = 'EGP'


def _config(key, default=None):
    if not has_app_context():
        return default
    return current_app.config.get(key, default)


def client_currency_codes():
    """رموز العملات المسموحة لهذا الزبون، مرتبة، الافتراضية أولاً."""
    codes = []
    for code in _config('CURRENCIES') or [FALLBACK]:
        code = str(code).strip().upper()
        if code in CATALOG and code not in codes:
            codes.append(code)
    if not codes:
        codes = [FALLBACK]
    default = str(_config('DEFAULT_CURRENCY') or codes[0]).strip().upper()
    if default in codes:
        codes.remove(default)
        codes.insert(0, default)
    return codes


def default_currency():
    return client_currency_codes()[0]


def is_allowed(code):
    return bool(code) and str(code).strip().upper() in client_currency_codes()


def normalize(code):
    """رمز صالح لهذا الزبون أو None (للتحقق من مدخلات المستخدم)."""
    if code is None or str(code).strip() == '':
        return None
    code = str(code).strip().upper()
    return code if is_allowed(code) else None


def employee_currency(employee):
    """عملة الموظف الفعلية: عملته إن كانت مسموحة، وإلا الافتراضية."""
    code = getattr(employee, 'currency', None) if employee is not None else None
    return normalize(code) or default_currency()


def info(code):
    return CATALOG.get(str(code or '').upper()) or CATALOG[default_currency()]


def symbol(code):
    return info(code)['symbol']


def format_amount(amount, code, with_symbol=True):
    """1500000 + SYP → '1,500,000 ل.س'؛ 1234.5 + USD → '1,234.50 $'."""
    cur = info(code)
    try:
        value = Decimal(str(amount if amount is not None else 0))
    except (InvalidOperation, ValueError):
        return str(amount)
    # الكسور تظهر فقط إن وُجدت: 1500000 → "1,500,000" و 12.5 → "12.50"
    decimals = 0 if value == value.to_integral_value() else cur['decimals']
    text = f"{value:,.{decimals}f}"
    return f"{text} {cur['symbol']}" if with_symbol else text


def settings_payload():
    """ما تحتاجه الواجهة والتطبيق: الافتراضية + العملات المسموحة بأسمائها ورموزها."""
    codes = client_currency_codes()
    return {
        'default': codes[0],
        'multi': len(codes) > 1,
        'currencies': [dict(CATALOG[c]) for c in codes],
    }
