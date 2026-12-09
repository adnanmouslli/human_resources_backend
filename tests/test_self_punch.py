"""
القاعدة: لا أحد يُدخل بصمته لنفسه معتمدة مباشرة.
- المفعّل له allow_manual_attendance (موظف أو مدير) يسجّل بصمته من التطبيق، لكنها تنزل pending
  وتحتاج موافقة من فوقه — حتى الانصراف الذاتي على سجل معتمد (مثلاً دخول من الجهاز) يعيده pending.
- بدون العلم: المدير لا يسجّل بصمته لنفسه.
- PUT /api/attendances/<id>/checkout-by-id كان بلا أي فحص صلاحيات (خروج مباشر لأي سجل ومنه سجله).
- مسارات /api/monthly-attendance للتعديل كانت بلا أي فحص صلاحيات.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_self_punch -v
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from flask import Flask

from tests._real_app import real_app

_real = real_app()
utils, User = _real.utils, _real.User
attendance_routes, monthly_routes = _real.attendance_routes, _real.monthly_routes

MANAGER_TYPES = ('branch_head', 'branch_deputy', 'department_head', 'department_deputy')
OWN_EMP = 10      # الموظف المرتبط بحساب المستخدم الحالي
OTHER_EMP = 11    # موظف ضمن نطاق المدير


def _user(user_type, allow_manual=True, employee_id=OWN_EMP, user_id=7):
    u = User(username='u', user_type=user_type, is_active=True)
    u.id = user_id
    u.employee_id = employee_id
    u.allow_manual_attendance = allow_manual
    return u


class TestModelRule(unittest.TestCase):
    def test_self_punch_follows_flag(self):
        for t in MANAGER_TYPES + ('employee',):
            self.assertTrue(_user(t, allow_manual=True).can_self_manual_attendance(), t)
            self.assertFalse(_user(t, allow_manual=False).can_self_manual_attendance(), t)
        self.assertFalse(_user('employee', allow_manual=True, employee_id=None).can_self_manual_attendance())

    def test_can_modify_attendance_of(self):
        scope = [SimpleNamespace(id=OWN_EMP), SimpleNamespace(id=OTHER_EMP)]
        with patch.object(User, 'get_accessible_employees', return_value=scope):
            for t in MANAGER_TYPES:
                m = _user(t)
                self.assertFalse(m.can_modify_attendance_of(OWN_EMP), t)     # لنفسه: لا أبداً
                self.assertTrue(m.can_modify_attendance_of(OTHER_EMP), t)    # لموظف في نطاقه
                self.assertFalse(m.can_modify_attendance_of(99), t)          # خارج نطاقه
            self.assertTrue(_user('super_admin').can_modify_attendance_of(OTHER_EMP))
            for t in ('employee', 'hr_viewer'):
                self.assertFalse(_user(t).can_modify_attendance_of(OTHER_EMP), t)


class _RouteBase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.register_blueprint(attendance_routes.attendance_bp)
        self.app.register_blueprint(monthly_routes.monthly_attendance_bp)
        self.client = self.app.test_client()
        self.current = None

        fake_user_cls = MagicMock()
        fake_user_cls.query.get.side_effect = lambda _id: self.current
        scope = [SimpleNamespace(id=OWN_EMP), SimpleNamespace(id=OTHER_EMP)]

        self.attendance_cls = MagicMock()
        self.attendance_cls.query.filter_by.return_value.first.return_value = None
        self.monthly_cls = MagicMock()
        self.monthly_cls.query.filter.return_value.first.return_value = None
        self.employee_cls = MagicMock()
        self.employee_cls.query.get.side_effect = lambda i: SimpleNamespace(id=i, full_name='emp')

        self._patches = [
            patch.object(utils, 'verify_token', return_value={'user_id': 7}),
            patch.object(utils, 'User', fake_user_cls),
            patch.object(User, 'get_accessible_employees', return_value=scope),
            patch.object(attendance_routes, 'Attendance', self.attendance_cls),
            patch.object(attendance_routes, 'Employee', self.employee_cls),
            patch.object(attendance_routes, 'db', MagicMock()),
            patch.object(attendance_routes, '_attendance_to_dict', return_value={}),
            patch.object(monthly_routes, 'MonthlyAttendance', self.monthly_cls),
            patch.object(monthly_routes, 'Employee', self.employee_cls),
            patch.object(monthly_routes, 'db', MagicMock()),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def call(self, method, path, json=None):
        return self.client.open(path, method=method, json=json, headers={'Authorization': 'Bearer x'})


class TestCheckinCheckout(_RouteBase):
    def test_manager_without_flag_cannot_check_in_or_out_himself(self):
        for t in MANAGER_TYPES:
            self.current = _user(t, allow_manual=False)
            for path in ('/api/attendances/checkin', '/api/attendances/checkout'):
                res = self.call('POST', path, {'empId': OWN_EMP})
                body = res.get_json()
                self.assertEqual(body['success'], 0, f'{t} {path}')
                self.assertIn('بنفسك', body['results'][0]['message'], f'{t} {path}')

    def test_manager_with_flag_self_check_in_is_pending(self):
        for t in MANAGER_TYPES:
            self.current = _user(t, allow_manual=True)
            res = self.call('POST', '/api/attendances/checkin', {'empId': OWN_EMP, 'status': 'approved'})
            self.assertEqual(res.get_json()['success'], 1, t)
            self.assertEqual(self.attendance_cls.call_args.kwargs['status'], 'pending', t)

    def _day_record(self, status):
        from datetime import time
        rec = SimpleNamespace(id=5, empId=OWN_EMP, checkInTime=time(8, 0), checkOutTime=None,
                              status=status, source='fingerprint', checkOutReason=None)
        q = self.attendance_cls.query.filter_by.return_value.order_by.return_value
        q.all.return_value = [rec]
        return rec

    def test_self_checkout_on_approved_record_becomes_pending(self):
        for t in MANAGER_TYPES + ('employee',):
            rec = self._day_record('approved')
            self.current = _user(t, allow_manual=True)
            res = self.call('POST', '/api/attendances/checkout',
                            {'empId': OWN_EMP, 'checkOutTime': '17:00', 'status': 'approved'})
            self.assertEqual(res.get_json()['success'], 1, t)
            self.assertEqual(rec.status, 'pending', t)

    def test_self_checkout_on_rejected_record_refused(self):
        rec = self._day_record('rejected')
        self.current = _user('department_head', allow_manual=True)
        res = self.call('POST', '/api/attendances/checkout', {'empId': OWN_EMP, 'checkOutTime': '17:00'})
        self.assertEqual(res.get_json()['success'], 0)
        self.assertIsNone(rec.checkOutTime)
        self.assertEqual(rec.status, 'rejected')

    def test_manager_can_still_check_in_his_employee(self):
        self.current = _user('department_head', allow_manual=True)
        res = self.call('POST', '/api/attendances/checkin', {'empId': OTHER_EMP})
        self.assertEqual(res.get_json()['success'], 1)

    def test_employee_with_flag_can_self_check_in(self):
        self.current = _user('employee', allow_manual=True)
        res = self.call('POST', '/api/attendances/checkin', {})
        body = res.get_json()
        self.assertEqual(body['success'], 1)
        self.assertEqual(self.attendance_cls.call_args.kwargs['status'], 'pending')

    def test_checkout_by_id_blocks_own_record_and_out_of_scope(self):
        record = SimpleNamespace(id=5, empId=OWN_EMP, checkOutTime=None)
        self.attendance_cls.query.get.return_value = record
        for t in MANAGER_TYPES:
            self.current = _user(t, allow_manual=True)  # حتى مع العلم: هذا المسار يعتمد مباشرة
            res = self.call('PUT', '/api/attendances/5/checkout-by-id', {})
            self.assertEqual(res.status_code, 403, t)
            self.assertIn('بنفسك', res.get_json()['message'])
        self.assertIsNone(record.checkOutTime)

        record.empId = 99
        self.current = _user('employee')
        self.assertEqual(self.call('PUT', '/api/attendances/5/checkout-by-id', {}).status_code, 403)


class TestMonthlyAttendance(_RouteBase):
    def test_manager_cannot_create_own_monthly_record(self):
        self.current = _user('branch_head')
        res = self.call('POST', '/api/monthly-attendance',
                        {'employee_id': OWN_EMP, 'attendance_type': 'present'})
        self.assertEqual(res.status_code, 403)
        self.assertIn('بنفسك', res.get_json()['message'])

    def test_employee_cannot_touch_monthly_records(self):
        self.current = _user('employee')
        self.monthly_cls.query.get.return_value = SimpleNamespace(id=3, employee_id=OTHER_EMP, check_out=None)
        self.assertEqual(self.call('POST', '/api/monthly-attendance',
                                   {'employee_id': OTHER_EMP, 'attendance_type': 'present'}).status_code, 403)
        self.assertEqual(self.call('PUT', '/api/monthly-attendance/checkout/3').status_code, 403)
        self.assertEqual(self.call('PUT', '/api/monthly-attendance/3', {'notes': 'x'}).status_code, 403)
        self.assertEqual(self.call('DELETE', '/api/monthly-attendance/3').status_code, 403)


if __name__ == '__main__':
    unittest.main()
