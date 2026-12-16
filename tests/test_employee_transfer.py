"""
نقل الموظف بين الأقسام + صلاحيات مسارات الفروع/الأقسام/التعيين.
قاعدة SQLite في الذاكرة بالنماذج الحقيقية، والطلبات تمرّ عبر token_required الحقيقي.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_employee_transfer -v
"""
from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from flask import Flask

from tests._real_app import real_app

_real = real_app()
_m = _real._modules
db = _m['app'].db
utils = _real.utils
User = _real.User
Employee = _m['app.models.employee'].Employee
Department = _m['app.models.department'].Department
BranchDepartment = _m['app.models.department'].BranchDepartment
Branch = _m['app.models.branch'].Branch
UserDepartmentHead = _m['app.models.user'].UserDepartmentHead
UserBranchHead = _m['app.models.user'].UserBranchHead
EmployeeTransfer = _m['app.models.employee_transfer'].EmployeeTransfer
Notification = _m['app.models.notification'].Notification
Transaction = _m['app.models.transaction'].Transaction
PushService = _m['app.services.push_service'].PushService


class TransferTestBase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(SQLALCHEMY_DATABASE_URI='sqlite://', SQLALCHEMY_TRACK_MODIFICATIONS=False,
                               TESTING=True)
        db.init_app(self.app)
        self.app.register_blueprint(_real.transfer_routes.employee_transfer_bp)
        self.app.register_blueprint(_real.branch_dept_routes.branch_dept_bp)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.current_user_id = None
        self._patches = [
            # الاستيرادات المؤجلة داخل الدوال يجب أن تجد وحدات app الحقيقية (نفس db)
            patch.dict(sys.modules, _m),
            patch.object(utils, 'verify_token', side_effect=lambda _t: {'user_id': self.current_user_id}),
            patch.object(PushService, 'send_to_user', return_value=None),
        ]
        for p in self._patches:
            p.start()
        self.client = self.app.test_client()
        self._seed()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _user(self, username, user_type, employee=None, department_id=None, branch_id=None):
        u = User(username=username, user_type=user_type, is_active=True,
                 employee_id=employee.id if employee else None,
                 department_id=department_id, branch_id=branch_id)
        u.set_password('x')
        db.session.add(u)
        db.session.flush()
        return u

    def _seed(self):
        self.branch1, self.branch2 = Branch(name='فرع 1'), Branch(name='فرع 2')
        self.dept_a, self.dept_b, self.dept_c = Department(name='A'), Department(name='B'), Department(name='C')
        db.session.add_all([self.branch1, self.branch2, self.dept_a, self.dept_b, self.dept_c])
        db.session.flush()
        db.session.add_all([
            BranchDepartment(branch_id=self.branch1.id, department_id=self.dept_a.id),
            BranchDepartment(branch_id=self.branch1.id, department_id=self.dept_b.id),
            BranchDepartment(branch_id=self.branch2.id, department_id=self.dept_c.id),
        ])

        def emp(name, dept, branch):
            e = Employee(full_name=name, department_id=dept.id, branch_id=branch.id, is_active=True)
            db.session.add(e)
            db.session.flush()
            return e

        self.worker = emp('عامل', self.dept_a, self.branch1)
        self.head_a_emp = emp('رئيس A', self.dept_a, self.branch1)
        self.head_b_emp = emp('رئيس B', self.dept_b, self.branch1)
        self.branch_head_emp = emp('رئيس فرع 1', self.dept_a, self.branch1)

        self.admin = self._user('admin', 'super_admin')
        self.hr = self._user('hr', 'hr_viewer')
        self.worker_user = self._user('worker', 'employee', self.worker, self.dept_a.id, self.branch1.id)
        self.head_a = self._user('head_a', 'department_head', self.head_a_emp, self.dept_a.id)
        self.head_b = self._user('head_b', 'department_head', self.head_b_emp, self.dept_b.id)
        self.branch_head = self._user('bhead', 'branch_head', self.branch_head_emp, branch_id=self.branch1.id)
        db.session.add_all([
            UserDepartmentHead(user_id=self.head_a.id, department_id=self.dept_a.id, role_type='head'),
            UserDepartmentHead(user_id=self.head_b.id, department_id=self.dept_b.id, role_type='head'),
            UserBranchHead(user_id=self.branch_head.id, branch_id=self.branch1.id, role_type='head'),
        ])
        db.session.commit()

    def call(self, method, url, user, json=None):
        self.current_user_id = user.id
        return getattr(self.client, method)(url, json=json, headers={'Authorization': 'Bearer t'})


class TestTransfer(TransferTestBase):
    def test_admin_transfer_moves_employee_and_records_history(self):
        r = self.call('post', f'/api/employees/{self.worker.id}/transfer', self.admin,
                      {'department_id': self.dept_b.id, 'reason': 'إعادة توزيع'})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['transfer']['from_department_name'], 'A')
        self.assertEqual(body['transfer']['to_department_name'], 'B')
        self.assertEqual(body['transfer']['effective_date'], date.today().isoformat())

        emp = Employee.query.get(self.worker.id)
        self.assertEqual((emp.department_id, emp.branch_id), (self.dept_b.id, self.branch1.id))
        self.assertEqual(User.query.get(self.worker_user.id).department_id, self.dept_b.id)
        self.assertEqual(EmployeeTransfer.query.count(), 1)

        # رئيس B يرى الموظف (ومعه كل سجلاته)، ورئيس A لم يعد يراه
        self.assertIn(self.worker.id, {e.id for e in User.query.get(self.head_b.id).get_accessible_employees()})
        self.assertNotIn(self.worker.id, {e.id for e in User.query.get(self.head_a.id).get_accessible_employees()})

        # إشعار لرئيس A ولرئيس B وللموظف
        recipients = {n.recipient_id for n in Notification.query.all()}
        self.assertTrue({self.head_a.id, self.head_b.id, self.worker_user.id} <= recipients)

    def test_pending_transactions_move_to_new_head(self):
        t = Transaction(transaction_number='T1', transaction_type='advance', employee_id=self.worker.id,
                        requested_by=self.worker_user.id, status='pending')
        db.session.add(t)
        db.session.commit()
        self.assertIn(self.head_a.id, {u.id for u in t.get_required_approvers()})

        r = self.call('post', f'/api/employees/{self.worker.id}/transfer', self.admin,
                      {'department_id': self.dept_b.id})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.get_json()['warnings']), 1)
        approvers = {u.id for u in Transaction.query.get(t.id).get_required_approvers()}
        self.assertIn(self.head_b.id, approvers)
        self.assertNotIn(self.head_a.id, approvers)

    def test_transfer_to_other_branch_requires_department_in_branch(self):
        r = self.call('post', f'/api/employees/{self.worker.id}/transfer', self.admin,
                      {'department_id': self.dept_c.id})  # C ليس في فرع 1
        self.assertEqual(r.status_code, 400)
        r = self.call('post', f'/api/employees/{self.worker.id}/transfer', self.admin,
                      {'department_id': self.dept_c.id, 'branch_id': self.branch2.id})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(Employee.query.get(self.worker.id).branch_id, self.branch2.id)

    def test_validation(self):
        url = f'/api/employees/{self.worker.id}/transfer'
        self.assertEqual(self.call('post', url, self.admin, {}).status_code, 400)
        self.assertEqual(self.call('post', url, self.admin, {'department_id': 9999}).status_code, 404)
        self.assertEqual(self.call('post', url, self.admin, {'department_id': self.dept_a.id}).status_code, 400)
        future = (date.today() + timedelta(days=3)).isoformat()
        self.assertEqual(self.call('post', url, self.admin,
                                   {'department_id': self.dept_b.id, 'effective_date': future}).status_code, 400)
        self.assertEqual(self.call('post', url, self.admin,
                                   {'department_id': self.dept_b.id, 'effective_date': '16-12-2026'}).status_code, 400)
        self.assertEqual(EmployeeTransfer.query.count(), 0)

    def test_manager_account_cannot_be_transferred_here(self):
        r = self.call('post', f'/api/employees/{self.head_a_emp.id}/transfer', self.admin,
                      {'department_id': self.dept_b.id})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(Employee.query.get(self.head_a_emp.id).department_id, self.dept_a.id)

    def test_permissions(self):
        url = f'/api/employees/{self.worker.id}/transfer'
        body = {'department_id': self.dept_b.id}
        for user in (self.worker_user, self.head_a, self.head_b):
            self.assertEqual(self.call('post', url, user, body).status_code, 403, user.username)
        self.assertEqual(self.call('post', url, self.hr, body).status_code, 403)
        # رئيس الفرع: داخل فرعه نعم، إلى فرع لا يديره لا
        self.assertEqual(self.call('post', url, self.branch_head,
                                   {'department_id': self.dept_c.id, 'branch_id': self.branch2.id}).status_code, 403)
        self.assertEqual(self.call('post', url, self.branch_head, body).status_code, 200)

    def test_history_visibility(self):
        self.call('post', f'/api/employees/{self.worker.id}/transfer', self.admin, {'department_id': self.dept_b.id})
        url = f'/api/employees/{self.worker.id}/transfers'
        for user in (self.admin, self.hr, self.head_b, self.worker_user):
            r = self.call('get', url, user)
            self.assertEqual(r.status_code, 200, user.username)
            self.assertEqual(len(r.get_json()['transfers']), 1)
        self.assertEqual(self.call('get', url, self.head_a).status_code, 403)

        r = self.call('get', f'/api/employee-transfers?department_id={self.dept_a.id}', self.hr)
        self.assertEqual(r.get_json()['total'], 1)
        self.assertEqual(r.get_json()['transfers'][0]['employee_name'], 'عامل')
        self.assertEqual(self.call('get', '/api/employee-transfers', self.head_b).status_code, 403)


class TestTransferOptions(TransferTestBase):
    def test_admin_sees_all_branches_and_no_branch_option(self):
        r = self.call('get', f'/api/employees/{self.worker.id}/transfer-options', self.admin)
        body = r.get_json()
        self.assertTrue(body['can_transfer'])
        self.assertEqual({b['name'] for b in body['branches']}, {'فرع 1', 'فرع 2'})
        b1 = next(b for b in body['branches'] if b['name'] == 'فرع 1')
        self.assertEqual({d['name'] for d in b1['departments']}, {'A', 'B'})
        self.assertTrue(body['allow_no_branch'])
        self.assertEqual(body['current']['department_name'], 'A')

    def test_branch_head_sees_only_managed_branches(self):
        body = self.call('get', f'/api/employees/{self.worker.id}/transfer-options', self.branch_head).get_json()
        self.assertTrue(body['can_transfer'])
        self.assertEqual([b['name'] for b in body['branches']], ['فرع 1'])
        self.assertFalse(body['allow_no_branch'])

    def test_cannot_transfer_reasons(self):
        url = f'/api/employees/{self.worker.id}/transfer-options'
        for user in (self.head_a, self.hr):
            body = self.call('get', url, user).get_json()
            self.assertFalse(body['can_transfer'], user.username)
            self.assertEqual(body['branches'], [])
            self.assertTrue(body['reason'])
        body = self.call('get', f'/api/employees/{self.head_a_emp.id}/transfer-options', self.admin).get_json()
        self.assertFalse(body['can_transfer'])
        self.assertIn('منصب إداري', body['reason'])
        # من لا يرى الموظف لا يحصل على شيء
        self.assertEqual(self.call('get', url, self.head_b).status_code, 403)
        self.assertEqual(self.call('get', f'/api/employees/{self.head_b_emp.id}/transfer-options',
                                   self.worker_user).status_code, 403)


class TestBranchDeptPermissions(TransferTestBase):
    def test_non_admin_cannot_change_structure_or_assignments(self):
        w = self.worker_user
        cases = [
            ('put', f'/api/employees/{self.worker.id}/assignment', {'department_id': self.dept_b.id}),
            ('post', f'/api/departments/{self.dept_a.id}/head/{w.id}', {}),
            ('post', f'/api/departments/{self.dept_b.id}/employees/assign', {'employee_ids': [self.worker.id]}),
            ('post', f'/api/branches/{self.branch2.id}/employees/assign', {'employee_ids': [self.worker.id]}),
            ('post', '/api/departments', {'name': 'X'}),
            ('delete', f'/api/departments/{self.dept_c.id}', None),
            ('delete', f'/api/branches/{self.branch2.id}', None),
        ]
        for user in (w, self.head_a, self.branch_head):
            for method, url, body in cases:
                r = self.call(method, url, user, body)
                self.assertEqual(r.status_code, 403, f'{user.username} {method} {url}')
        self.assertEqual(Employee.query.get(self.worker.id).department_id, self.dept_a.id)
        self.assertEqual(User.query.get(w.id).user_type, 'employee')
        self.assertIsNotNone(Department.query.get(self.dept_c.id))

    def test_admin_can_still_assign(self):
        r = self.call('put', f'/api/employees/{self.worker.id}/assignment', self.admin,
                      {'department_id': self.dept_b.id})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(Employee.query.get(self.worker.id).department_id, self.dept_b.id)

    def test_employee_lists_are_scoped(self):
        url_a = f'/api/departments/{self.dept_a.id}/employees'
        self.assertEqual(self.call('get', url_a, self.worker_user).status_code, 403)
        self.assertEqual(self.call('get', url_a, self.head_b).status_code, 403)
        self.assertEqual(self.call('get', url_a, self.head_a).status_code, 200)
        self.assertEqual(self.call('get', url_a, self.hr).status_code, 200)
        url_b1 = f'/api/branches/{self.branch1.id}/employees'
        self.assertEqual(self.call('get', url_b1, self.head_a).status_code, 403)
        self.assertEqual(self.call('get', url_b1, self.branch_head).status_code, 200)
        self.assertEqual(self.call('get', '/api/employees/unassigned', self.head_a).status_code, 403)
        self.assertEqual(self.call('get', '/api/employees/unassigned', self.admin).status_code, 200)


if __name__ == '__main__':
    unittest.main()
