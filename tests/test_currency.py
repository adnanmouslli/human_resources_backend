"""
العملات: عملات الزبون من config، عملة لكل موظف، ومجاميع رواتب منفصلة لكل عملة.
قاعدة SQLite في الذاكرة بالنماذج الحقيقية، والطلبات تمرّ عبر token_required الحقيقي.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_currency -v
"""
from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from flask import Flask

from tests._real_app import real_app

_real = real_app()
_m = _real._modules
db = _m['app'].db
utils = _real.utils
User = _real.User
Employee = _m['app.models.employee'].Employee
Advance = _m['app.models.advance'].Advance
cs = _real.currency_service
payroll = _real.payroll_routes


class CurrencyTestBase(unittest.TestCase):
    CONFIG = {'CURRENCIES': ['SYP', 'USD'], 'DEFAULT_CURRENCY': 'SYP'}

    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(SQLALCHEMY_DATABASE_URI='sqlite://', SQLALCHEMY_TRACK_MODIFICATIONS=False,
                               TESTING=True, **self.CONFIG)
        db.init_app(self.app)
        for bp in (_real.employee_routes.employee_bp, _real.payroll_routes.payroll_bp,
                   _real.currency_routes.currency_bp):
            self.app.register_blueprint(bp)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self._patches = [
            patch.dict(sys.modules, _m),
            patch.object(utils, 'verify_token', side_effect=lambda _t: {'user_id': self.admin.id}),
        ]
        for p in self._patches:
            p.start()
        self.client = self.app.test_client()
        self.admin = User(username='admin', user_type='super_admin', is_active=True)
        self.admin.set_password('x')
        db.session.add(self.admin)
        db.session.commit()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def call(self, method, url, json=None):
        return getattr(self.client, method)(url, json=json, headers={'Authorization': 'Bearer t'})

    def emp(self, name, currency=None, salary=1000):
        e = Employee(full_name=name, employee_type='permanent', work_system='monthly',
                     salary=salary, currency=currency, is_active=True)
        db.session.add(e)
        db.session.commit()
        return e


class TestCurrencyService(CurrencyTestBase):
    def test_client_settings(self):
        self.assertEqual(cs.client_currency_codes(), ['SYP', 'USD'])
        self.assertEqual(cs.default_currency(), 'SYP')
        self.assertEqual(cs.normalize('usd'), 'USD')
        self.assertIsNone(cs.normalize('EGP'))  # غير مسموحة لهذا الزبون
        self.assertIsNone(cs.normalize(''))

    def test_employee_currency_falls_back_to_default(self):
        self.assertEqual(cs.employee_currency(self.emp('a')), 'SYP')
        self.assertEqual(cs.employee_currency(self.emp('b', 'USD')), 'USD')
        self.assertEqual(cs.employee_currency(self.emp('c', 'EGP')), 'SYP')  # لم تعد مسموحة

    def test_format_amount(self):
        self.assertEqual(cs.format_amount(1500000, 'SYP'), '1,500,000 ل.س')
        self.assertEqual(cs.format_amount(Decimal('1234.5'), 'USD'), '1,234.50 $')

    def test_settings_endpoint(self):
        r = self.call('get', '/api/settings/currencies')
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body['default'], 'SYP')
        self.assertTrue(body['multi'])
        self.assertEqual([c['code'] for c in body['currencies']], ['SYP', 'USD'])


class TestDefaultClient(CurrencyTestBase):
    """زبون بلا إعداد عملات (jana): جنيه مصري فقط كما كان."""
    CONFIG = {}

    def test_defaults_to_egp(self):
        self.assertEqual(cs.client_currency_codes(), ['EGP'])
        self.assertEqual(cs.employee_currency(self.emp('a')), 'EGP')
        body = self.call('get', '/api/settings/currencies').get_json()
        self.assertEqual((body['default'], body['multi']), ('EGP', False))


class TestEmployeeCurrency(CurrencyTestBase):
    def test_create_with_currency(self):
        r = self.call('post', '/api/employees', {
            'full_name': 'موظف دولار', 'employee_type': 'permanent', 'work_system': 'monthly',
            'position': None, 'salary': 300, 'currency': 'usd'})
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertEqual(r.get_json()['employee']['currency'], 'USD')
        self.assertEqual(Employee.query.filter_by(full_name='موظف دولار').one().currency, 'USD')

    def test_create_rejects_currency_not_allowed(self):
        r = self.call('post', '/api/employees', {
            'full_name': 'x', 'employee_type': 'permanent', 'work_system': 'monthly',
            'position': None, 'currency': 'EGP'})
        self.assertEqual(r.status_code, 400)

    def test_get_returns_effective_currency(self):
        e = self.emp('بلا عملة')
        self.assertEqual(self.call('get', f'/api/employees/{e.id}').get_json()['currency'], 'SYP')

    def test_change_currency_without_records(self):
        e = self.emp('a')
        r = self.call('put', f'/api/employees/{e.id}', {'currency': 'USD'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(Employee.query.get(e.id).currency, 'USD')

    def test_change_currency_refused_when_money_recorded(self):
        e = self.emp('a')
        db.session.add(Advance(employee_id=e.id, amount=100, date=date.today(), document_number='D1'))
        db.session.commit()
        r = self.call('put', f'/api/employees/{e.id}', {'currency': 'USD'})
        self.assertEqual(r.status_code, 409)
        self.assertIsNone(Employee.query.get(e.id).currency)
        # إرسال نفس العملة الفعلية (الافتراضية) ليس تغييراً
        self.assertEqual(self.call('put', f'/api/employees/{e.id}', {'currency': 'SYP'}).status_code, 200)


class TestPayrollTotals(CurrencyTestBase):
    def test_totals_are_split_by_currency(self):
        totals = {}
        for cur, net in (('SYP', '1500000'), ('USD', '300'), ('SYP', '500000'), (None, '1000')):
            payroll._add_currency_totals(totals, {
                'currency': cur, 'net_salary': net, 'basic_salary': net,
                'allowances': '0', 'additions': '0', 'deductions': '0'})
        rows = {r['currency']: r for r in payroll._currency_totals_list(totals)}
        self.assertEqual(list(rows), ['SYP', 'USD'])  # الافتراضية أولاً
        self.assertEqual(Decimal(rows['SYP']['total_payroll']), Decimal('2001000'))
        self.assertEqual(rows['SYP']['employee_count'], 3)
        self.assertEqual(Decimal(rows['USD']['total_payroll']), Decimal('300'))
        self.assertEqual(rows['USD']['currency_symbol'], '$')

    def test_calculate_period_reports_currency_totals(self):
        self.emp('سوري', 'SYP', salary=1000000)
        self.emp('دولار', 'USD', salary=300)
        end = date.today() - timedelta(days=1)
        r = self.call('post', '/api/payroll/calculate-period',
                      {'start_date': end.replace(day=1).isoformat() if end.day > 1 else end.isoformat(),
                       'end_date': end.isoformat()})
        self.assertEqual(r.status_code, 200, r.get_json())
        stats = r.get_json()['general_statistics']
        self.assertTrue(stats['multi_currency'])
        self.assertEqual({t['currency'] for t in stats['totals_by_currency']}, {'SYP', 'USD'})
        results = [e for group in r.get_json()['employees_by_system'].values() for e in group]
        self.assertEqual({e['employee_name']: e['currency'] for e in results}, {'سوري': 'SYP', 'دولار': 'USD'})


if __name__ == '__main__':
    unittest.main()
