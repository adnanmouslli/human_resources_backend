"""
إصلاحات أمان حسابات المستخدمين:
- POST /api/auth/register: كان بدون تسجيل دخول → الآن لمدير النظام فقط.
- PUT  /api/auth/update/<id>: كان بدون تسجيل دخول → المستخدم يعدّل اسمه/كلمة مروره فقط، والمدير أي حساب.
- PUT  /api/users/<id>/change-password: كان أي مستخدم يغيّر كلمة مرور أي حساب، ولا يُطلب القديم أبداً
  → المستخدم لحسابه (مع كلمة المرور القديمة)، والمدير لأي حساب.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_auth_security -v
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from flask import Flask


from tests._real_app import real_app

_real = real_app()
utils, User = _real.utils, _real.User
auth_routes, user_routes = _real.auth_routes, _real.user_routes


def _user(user_id, user_type, password='old-pass'):
    u = User(username=f'u{user_id}', user_type=user_type, is_active=True)
    u.id = user_id
    u.employee_id = None
    u.department_id = None
    u.branch_id = None
    u.set_password(password)
    return u


class _Base(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.register_blueprint(auth_routes.auth_routes)
        self.app.register_blueprint(user_routes.user_bp)
        self.client = self.app.test_client()

        self.users = {
            1: _user(1, 'super_admin'),
            2: _user(2, 'employee'),
            3: _user(3, 'branch_head'),
            4: _user(4, 'hr_viewer'),
            5: _user(5, 'dev'),
        }
        self.current_id = None

        fake_user_cls = MagicMock()
        fake_user_cls.query.get.side_effect = lambda _id: self.users.get(_id)
        fake_user_cls.query.filter_by.return_value.first.return_value = None
        self.db = MagicMock()

        self._patches = [
            patch.object(utils, 'verify_token', side_effect=lambda _t: {'user_id': self.current_id}),
            patch.object(utils, 'User', fake_user_cls),
            patch.object(auth_routes, 'User', fake_user_cls),
            patch.object(auth_routes, 'db', self.db),
            patch.object(user_routes, 'User', fake_user_cls),
            patch.object(user_routes, 'db', self.db),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def call(self, method, path, as_user=None, json=None):
        headers = {}
        if as_user is not None:
            self.current_id = as_user
            headers['Authorization'] = 'Bearer x'
        return self.client.open(path, method=method, json=json, headers=headers)


class TestRegister(_Base):
    BODY = {'username': 'new', 'password': 'p', 'user_type': 'super_admin', 'is_active': True}

    def test_requires_login(self):
        self.assertEqual(self.call('POST', '/api/auth/register', json=self.BODY).status_code, 401)

    def test_non_admins_forbidden(self):
        for uid in (2, 3, 4):
            self.assertEqual(self.call('POST', '/api/auth/register', uid, self.BODY).status_code, 403, uid)

    def test_admin_allowed(self):
        self.assertEqual(self.call('POST', '/api/auth/register', 1, self.BODY).status_code, 201)

    def test_only_dev_creates_dev(self):
        body = dict(self.BODY, user_type='dev')
        self.assertEqual(self.call('POST', '/api/auth/register', 1, body).status_code, 403)
        self.assertEqual(self.call('POST', '/api/auth/register', 5, body).status_code, 201)


class TestUpdateUser(_Base):
    def test_requires_login(self):
        self.assertEqual(self.call('PUT', '/api/auth/update/2', json={'user_type': 'super_admin'}).status_code, 401)

    def test_cannot_update_other_user(self):
        res = self.call('PUT', '/api/auth/update/1', 2, {'password': 'hacked'})
        self.assertEqual(res.status_code, 403)
        self.assertTrue(self.users[1].check_password('old-pass'))

    def test_cannot_escalate_own_role(self):
        res = self.call('PUT', '/api/auth/update/2', 2, {'user_type': 'super_admin'})
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.users[2].user_type, 'employee')

    def test_profile_update_of_own_account(self):
        res = self.call('PUT', '/api/auth/update/2', 2, {'username': 'renamed', 'password': 'new-pass'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.users[2].username, 'renamed')
        self.assertTrue(self.users[2].check_password('new-pass'))

    def test_hr_viewer_profile_only_own(self):
        self.assertEqual(self.call('PUT', '/api/auth/update/4', 4, {'username': 'hr2'}).status_code, 200)
        self.assertEqual(self.call('PUT', '/api/auth/update/2', 4, {'username': 'x'}).status_code, 403)

    def test_admin_updates_anyone_but_not_dev(self):
        res = self.call('PUT', '/api/auth/update/2', 1, {'user_type': 'branch_head'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.users[2].user_type, 'branch_head')
        self.assertEqual(self.call('PUT', '/api/auth/update/5', 1, {'username': 'x'}).status_code, 404)
        self.assertEqual(self.call('PUT', '/api/auth/update/2', 1, {'user_type': 'dev'}).status_code, 403)


class TestChangePassword(_Base):
    def test_cannot_change_other_users_password(self):
        for uid in (2, 3):
            res = self.call('PUT', '/api/users/1/change-password', uid, {'new_password': 'hacked'})
            self.assertEqual(res.status_code, 403, uid)
        self.assertTrue(self.users[1].check_password('old-pass'))

    def test_own_password_requires_correct_old_password(self):
        path = '/api/users/2/change-password'
        self.assertEqual(self.call('PUT', path, 2, {'new_password': 'n'}).status_code, 400)
        self.assertEqual(self.call('PUT', path, 2, {'old_password': 'wrong', 'new_password': 'n'}).status_code, 400)
        self.assertTrue(self.users[2].check_password('old-pass'))
        self.assertEqual(self.call('PUT', path, 2, {'old_password': 'old-pass', 'new_password': 'n'}).status_code, 200)
        self.assertTrue(self.users[2].check_password('n'))

    def test_admin_resets_other_password_without_old(self):
        res = self.call('PUT', '/api/users/2/change-password', 1, {'new_password': 'reset'})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(self.users[2].check_password('reset'))


if __name__ == '__main__':
    unittest.main()
