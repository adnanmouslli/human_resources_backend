# قالب ملف الإعدادات — انسخه إلى app/config.py (الملف الحقيقي في .gitignore) وعدّل القيم لكل بيئة
import os
from urllib.parse import quote_plus

class Config:
    DB_SERVER   = os.environ.get('DB_SERVER',   'localhost')
    DB_PORT     = os.environ.get('DB_PORT',     '1433')
    DB_NAME     = os.environ.get('DB_NAME',     'hr_db')
    DB_USER     = os.environ.get('DB_USER',     'sa')
    DB_PASSWORD = quote_plus(os.environ.get('DB_PASSWORD', 'change-me'))

    SQLALCHEMY_DATABASE_URI = (
        f"mssql+pyodbc://{DB_USER}:{DB_PASSWORD}@{DB_SERVER},{DB_PORT}/{DB_NAME}"
        "?driver=ODBC+Driver+17+for+SQL+Server"
        "&Connection+Timeout=30"
        "&TrustServerCertificate=yes"
    )

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    JSON_AS_ASCII = False

    # يوقّع توكنات الدخول (JWT) — يجب أن يكون عشوائياً وطويلاً في كل سيرفر:
    #   python -c "import secrets; print(secrets.token_hex(32))"
    SECRET_KEY = os.environ.get('SECRET_KEY', 'change-me')

    # إعدادات التشغيل (يقرؤها run.py، ويمكن تجاوزها بمتغيرات بيئة بنفس الاسم)
    HOST = '0.0.0.0'
    PORT = 5000                # السيرفر: المنفذ الخاص بالزبون
    DEBUG = False              # True في اللوكال فقط — لا تفعّله على السيرفر أبداً
    CREATE_SUPER_ADMIN = False

    # ZKTeco ADMS / Push (/iclock/*) — لا يؤثر على /api/fingerprint/sync (Pull)
    ADMS_ENABLED = True
    # قائمة سيريالات مسموحة؛ فارغة = قبول أي جهاز (للتجربة فقط ثم قيّدها)
    ADMS_ALLOWED_SERIALS = []
    # مثال askf:
    # ADMS_ALLOWED_SERIALS = ['UFS2253400795', 'UFS2253400796']

    # العملات (app/services/currency_service.py): المسموحة لهذا الزبون + الافتراضية.
    # كل موظف عملته واحدة منها (فارغ = الافتراضية)، ومجاميع الرواتب منفصلة لكل عملة.
    # الرموز المتاحة: EGP, SYP, USD, SAR, EUR, TRY. مثال sdi: ['SYP', 'USD'] و 'SYP'
    CURRENCIES = ['EGP']
    DEFAULT_CURRENCY = 'EGP'

    # قواعد حساب الرواتب (app/services/payroll_settings.py فيه كل الخيارات وشرحها).
    # هذه قيم البداية فقط: ما يُحفظ من شاشة "إعدادات الرواتب" يحل محلها.
    # زبون بلا PAYROLL = الحساب القديم (بلا غياب ولا بصمات)، حتى لا تتغير رواتبه عند التحديث.
    #   period_start_day: أول يوم في دورة الراتب (26 = من 26 الشهر السابق إلى 25 الحالي)
    #   month_days: قسمة الراتب على أيام الدورة 'period'، أو أيام شهر نهايتها 'end_month'، أو رقم ثابت مثل 30
    #   absence_deduction_days: كم يوم راتب يُخصم عن كل يوم غياب بلا إجازة
    #   deduct_delays: خصم التأخير والخروج المبكر (False = الغياب فقط)
    # مثال sdi: نفس القيم مع 'period_start_day': 26 و 'deduct_delays': False
    PAYROLL = {
        'period_start_day': 1,
        'month_days': 'period',
        'use_attendance': True,
        'absence_deduction_days': 1,
        'include_rewards_penalties': True,
        'prorate_joining': True,
    }
