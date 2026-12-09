"""
دور الموارد البشرية (hr_viewer): عرض ومتابعة فقط.
- القفل المركزي في token_required يرفض أي طلب تعديل، إلا ما يخص حساب المستخدم نفسه.
- دوال الصلاحيات في نموذج User تعامله كمن يرى كل الموظفين، للقراءة فقط.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_hr_viewer_role -v
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from flask import Flask, jsonify


from tests._real_app import real_app

_real = real_app()
utils, User = _real.utils, _real.User


def _make_user(user_type, user_id=7):
    user = User(username='u', user_type=user_type, is_active=True)
    user.id = user_id
    return user


class TestHrViewerModel(unittest.TestCase):
    def test_role_helpers(self):
        hr = _make_user('hr_viewer')
        self.assertTrue(hr.is_hr_viewer())
        self.assertTrue(hr.can_view_all())
        self.assertFalse(hr.is_super_admin())

        for t in ('super_admin', 'dev'):
            self.assertTrue(_make_user(t).can_view_all())
        for t in ('branch_head', 'department_head', 'branch_deputy', 'department_deputy', 'employee'):
            self.assertFalse(_make_user(t).can_view_all())
            self.assertFalse(_make_user(t).is_hr_viewer())

    def test_has_permission_view_only(self):
        hr = _make_user('hr_viewer')
        for resource in ('employees', 'departments', 'branches', 'attendances'):
            self.assertTrue(hr.has_permission('view', resource))
            for action in ('create', 'update', 'delete'):
                self.assertFalse(hr.has_permission(action, resource))


class TestHrViewerWriteLock(unittest.TestCase):
    """يمرّ كل طلب عبر token_required الحقيقي مع مستخدم وهمي."""

    def setUp(self):
        self.app = Flask(__name__)
        self.current = None

        @utils.token_required
        def endpoint(user, **kwargs):
            return jsonify({'ok': True, 'user': user.id}), 200

        for rule in (
            '/api/employees', '/api/employees/<int:i>', '/api/attendances',
            '/api/attendances/manual/<int:i>', '/api/leaves', '/api/kpi/evaluations/daily',
            '/api/notifications', '/api/notifications/<int:i>', '/api/notifications/<int:i>/read',
            '/api/notifications/<int:i>/unread', '/api/notifications/mark-all-read',
            '/api/notifications/device-token', '/api/notifications/settings',
            '/api/notifications/send', '/api/users/<int:i>/change-password', '/api/users',
        ):
            self.app.add_url_rule(rule, endpoint=rule, view_func=endpoint,
                                  methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH'])
        self.client = self.app.test_client()

        query = MagicMock()
        query.get.side_effect = lambda _id: self.current
        self._patches = [
            patch.object(utils, 'verify_token', return_value={'user_id': 7}),
            # نستبدل User داخل utils فقط (الوصول إلى User.query الحقيقي يحتاج سياق تطبيق وقاعدة بيانات)
            patch.object(utils, 'User', MagicMock(query=query)),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def _call(self, method, path):
        return self.client.open(path, method=method, headers={'Authorization': 'Bearer x'})

    def test_hr_viewer_can_read_everything(self):
        self.current = _make_user('hr_viewer')
        for path in ('/api/employees', '/api/employees/3', '/api/attendances', '/api/leaves',
                     '/api/kpi/evaluations/daily', '/api/notifications', '/api/users'):
            self.assertEqual(self._call('GET', path).status_code, 200, path)

    def test_hr_viewer_writes_are_blocked(self):
        self.current = _make_user('hr_viewer')
        blocked = [
            ('POST', '/api/employees'), ('PUT', '/api/employees/3'), ('DELETE', '/api/employees/3'),
            ('POST', '/api/attendances'), ('PUT', '/api/attendances/manual/5'),
            ('DELETE', '/api/attendances/manual/5'), ('POST', '/api/leaves'),
            ('POST', '/api/kpi/evaluations/daily'), ('PATCH', '/api/employees/3'),
            ('POST', '/api/notifications/send'), ('POST', '/api/users'),
            # كلمة مرور مستخدم آخر
            ('PUT', '/api/users/99/change-password'),
        ]
        for method, path in blocked:
            res = self._call(method, path)
            self.assertEqual(res.status_code, 403, f'{method} {path}')
            self.assertIn('للعرض فقط', res.get_json()['message'])

    def test_hr_viewer_own_account_writes_allowed(self):
        self.current = _make_user('hr_viewer', user_id=7)
        allowed = [
            ('PUT', '/api/notifications/12/read'), ('PUT', '/api/notifications/12/unread'),
            ('PUT', '/api/notifications/mark-all-read'), ('DELETE', '/api/notifications/12'),
            ('POST', '/api/notifications/device-token'), ('DELETE', '/api/notifications/device-token'),
            ('PUT', '/api/notifications/settings'), ('PUT', '/api/users/7/change-password'),
        ]
        for method, path in allowed:
            self.assertEqual(self._call(method, path).status_code, 200, f'{method} {path}')

    def test_other_roles_not_affected_by_lock(self):
        for user_type in ('super_admin', 'dev', 'branch_head', 'department_head',
                          'branch_deputy', 'department_deputy', 'employee'):
            self.current = _make_user(user_type)
            for method in ('POST', 'PUT', 'DELETE'):
                self.assertEqual(self._call(method, '/api/employees/3').status_code, 200,
                                 f'{user_type} {method}')


if __name__ == '__main__':
    unittest.main()
