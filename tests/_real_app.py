"""
استيراد وحدات app الحقيقية مرة واحدة لكل تشغيل اختبارات.

بعض الاختبارات (tests/_bootstrap_*.py) تضع حزمة app وهمية في sys.modules. هنا نستورد الوحدات
الحقيقية (مرة واحدة فقط، لأن استيراد النماذج مرتين ينشئ سجلّي SQLAlchemy متعارضين)،
ثم نعيد الوهمية كما كانت حتى لا تتأثر تلك الاختبارات.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace

_cache: SimpleNamespace | None = None


def real_app() -> SimpleNamespace:
    global _cache
    if _cache is not None:
        return _cache

    stubbed = {k: v for k, v in sys.modules.items() if k == 'app' or k.startswith('app.')}
    real_loaded = 'app' in stubbed and hasattr(stubbed['app'], 'create_app')
    if not real_loaded:
        for k in stubbed:
            del sys.modules[k]
    try:
        from app import utils
        from app.models.user import User
        from app.routes import auth, user, attendance, MonthlyAttendance
        from app.routes import branch_dept, employee_transfer, reports
        from app.routes import employee as employee_routes, payroll as payroll_routes, currency as currency_routes
        from app.services import currency_service
        from app.services import employee_transfer_service, push_service, employee_notifications
        from sqlalchemy.orm import configure_mappers

        # نحلّ علاقات النماذج الآن (وهي محمّلة)، ونحتفظ بمراجع قوية لكل الوحدات:
        # سجلّ SQLAlchemy يحفظ الأصناف بمراجع ضعيفة، فلو أُزيلت من sys.modules قد تُحذف
        # (مثل Notification) قبل أن تُحلّ علاقة User إليها.
        configure_mappers()
        real_modules = {k: v for k, v in sys.modules.items() if k == 'app' or k.startswith('app.')}
    finally:
        if not real_loaded:
            for k in [k for k in sys.modules if k == 'app' or k.startswith('app.')]:
                del sys.modules[k]
            sys.modules.update(stubbed)

    _cache = SimpleNamespace(utils=utils, User=User, auth_routes=auth, user_routes=user,
                             attendance_routes=attendance, monthly_routes=MonthlyAttendance,
                             branch_dept_routes=branch_dept, transfer_routes=employee_transfer,
                             transfer_service=employee_transfer_service,
                             employee_routes=employee_routes, payroll_routes=payroll_routes,
                             currency_routes=currency_routes, currency_service=currency_service,
                             _modules=real_modules)
    return _cache
