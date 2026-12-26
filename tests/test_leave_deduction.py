"""
خصم الإجازة من الراتب يُحدد على كل إجازة: عند إنشائها، أو من الموافِق على طلبها.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_leave_deduction -v
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from sqlalchemy import inspect, text

from tests.test_currency import CurrencyTestBase, User, _m, db, utils

M = _m['app.models']
Leave = _m['app.models.leave'].Leave
leaves, transactions = _m['app.routes.leave_routes'], _m['app.routes.transaction_routes']


class LeaveDeductionTest(CurrencyTestBase):
    def setUp(self):
        super().setUp()
        self.app.register_blueprint(leaves.leave_bp)
        self.app.register_blueprint(transactions.transaction_bp)
        self.current = self.admin
        for p in (patch.object(utils, 'verify_token', side_effect=lambda _t: {'user_id': self.current.id}),
                  patch.object(leaves, 'notify_leave_added'),
                  # طباعة العربية تفشل على كونسول ويندوز وتُفشل معها إنشاء السجل
                  patch.object(_m['app.models.transaction'], 'print', create=True),
                  patch.object(transactions, 'notify_transaction_created'),
                  patch.object(transactions, 'notify_transaction_decided')):
            p.start()
            self.addCleanup(p.stop)
        self.branch = M.Branch(name='b')
        db.session.add(self.branch)
        db.session.commit()
        self.worker, self.boss_emp = self.emp('عامل'), self.emp('مدير')
        self.worker.branch_id = self.boss_emp.branch_id = self.branch.id
        self.worker_user = self.user('employee', self.worker)
        self.boss = self.user('branch_head', self.boss_emp, branch_id=self.branch.id)

    def user(self, user_type, employee, **kw):
        u = User(username=user_type, user_type=user_type, is_active=True, employee_id=employee.id, **kw)
        u.set_password('x')
        db.session.add(u)
        db.session.commit()
        return u

    def create(self, **kw):
        return self.call('post', '/api/leaves', {
            'employee_id': self.worker.id, 'leave_type': 'daily_leave', 'reason': 'سبب',
            'date_ranges': [{'start_date': '2026-12-01', 'days': 1}, {'start_date': '2026-12-05', 'days': 2}], **kw})

    def test_create_and_edit(self):
        r = self.create(deduction_days=2)
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertEqual([x['deduction_days'] for x in r.get_json()['leaves']], [2, 2])
        self.assertEqual(self.create().get_json()['leave']['deduction_days'], 0)
        r = self.call('post', '/api/leaves', {'employee_id': self.worker.id, 'leave_type': 'hourly_leave', 'hours': 2,
                                              'reason': 'سبب', 'start_date': '2026-12-10', 'deduction_days': 0.5})
        leave = r.get_json()['leave']
        self.assertEqual(leave['deduction_days'], 0.5)
        url = f"/api/leaves/{leave['id']}"
        self.assertEqual(self.call('put', url, {'deduction_days': 1}).get_json()['leave']['deduction_days'], 1)
        self.assertEqual(self.call('put', url, {'notes': 'x'}).get_json()['leave']['deduction_days'], 1)
        for bad in ('a', -1, 11, True, 'NaN'):
            self.assertEqual(self.create(deduction_days=bad).status_code, 400, bad)
            self.assertEqual(self.call('put', url, {'deduction_days': bad}).status_code, 400, bad)

    def request_leave(self, **kw):
        self.current = self.worker_user
        r = self.call('post', '/api/transactions', {
            'transaction_type': 'daily_leave', 'employee_id': self.worker.id, 'start_date': '2026-12-01', 'days': 1,
            'reason': 'سفر', **kw})
        self.assertEqual(r.status_code, 201, r.get_json())
        self.current = self.boss
        return r.get_json()['transaction']

    def test_approver_decides_not_requester(self):
        t = self.request_leave(deduction_days=0)
        self.assertNotIn('deduction_days', t['details'])
        url = f"/api/transactions/{t['id']}/approve"
        self.assertEqual(self.call('post', url, {'deduction_days': 50}).status_code, 400)
        self.assertEqual(Leave.query.count(), 0)
        r = self.call('post', url, {'deduction_days': 2})
        self.assertEqual(r.get_json()['transaction_status'], 'approved', r.get_json())
        self.assertEqual(Leave.query.one().deduction_days, 2)

    def test_approval_without_choice_is_free(self):      # تطبيق الموبايل الحالي
        t = self.request_leave()
        self.assertEqual(self.call('post', f"/api/transactions/{t['id']}/approve", {}).status_code, 200)
        self.assertEqual(Leave.query.one().deduction_days, 0)

    def test_manager_cannot_change_own_deduction(self):
        r = self.create(employee_id=self.boss_emp.id, deduction_days=1)
        url = f"/api/leaves/{r.get_json()['leave']['id']}"
        self.current = self.boss
        self.assertEqual(self.call('put', url, {'deduction_days': 0}).status_code, 403)
        self.assertEqual(self.call('put', url, {'deduction_days': 1, 'notes': 'x'}).status_code, 200)

    def test_column_has_database_default(self):
        self.assertIn('deduction_days', {c['name'] for c in inspect(db.engine).get_columns('leaves')})
        db.session.execute(text("INSERT INTO leaves (employee_id, leave_type, start_date, status) "
                                f"VALUES ({self.worker.id}, 'daily_leave', '2026-12-01', 'active')"))
        self.assertEqual(Leave.query.one().deduction_days, 0)


if __name__ == '__main__':
    unittest.main()
