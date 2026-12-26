"""
صلاحية رؤية الرواتب: كل مسار يعيد راتب موظف محدد يرفض من هو خارج نطاقه.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_salary_access -v
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from tests.test_currency import CurrencyTestBase, User, _m, _real, db, utils

M = _m['app.models']
PERIOD = {'start_date': '2026-09-01', 'end_date': '2026-09-30'}
SALARY = 7654321


class SalaryAccessTest(CurrencyTestBase):
    def setUp(self):
        super().setUp()
        self.app.register_blueprint(_m['app.routes.reports'].reports_bp)
        self.app.register_blueprint(_real.branch_dept_routes.branch_dept_bp)
        self.current = self.admin
        p = patch.object(utils, 'verify_token', side_effect=lambda _t: {'user_id': self.current.id})
        p.start()
        self.addCleanup(p.stop)

        self.b1, self.b2 = M.Branch(name='b1'), M.Branch(name='b2')
        self.dept = M.Department(name='d1')
        db.session.add_all([self.b1, self.b2, self.dept])
        db.session.commit()
        self.me, self.mate, self.other = (self.emp(n, salary=SALARY) for n in ('me', 'mate', 'other'))
        self.me.branch_id = self.mate.branch_id = self.b1.id
        self.other.branch_id = self.b2.id
        db.session.commit()

    def user(self, user_type, **kw):
        u = User(username=user_type, user_type=user_type, is_active=True, **kw)
        u.set_password('x')
        db.session.add(u)
        db.session.commit()
        return u

    def statuses(self, emp):
        i = emp.id
        return {url: self.call(method, url, body).status_code for method, url, body in (
            ('get', f'/api/employees/{i}', None),
            ('post', f'/api/payroll/employee/{i}/period', PERIOD),
            ('post', f'/api/reports/payslip/{i}/period', PERIOD),
            ('post', f'/api/payslip/{i}/preview', PERIOD),
            ('post', f'/api/reports/payslip-preview/{i}', PERIOD),
            ('post', '/api/payslip/batch/html', {**PERIOD, 'employee_ids': [i]}),
        )}

    def check(self, emp, code):
        got = self.statuses(emp)
        self.assertEqual(got, {u: code for u in got})

    def test_ordinary_employee_sees_only_self(self):
        self.current = self.user('employee', employee_id=self.me.id)
        self.check(self.me, 200)
        self.check(self.mate, 403)
        self.check(self.other, 403)

    def test_account_without_employee_sees_nobody(self):
        self.current = self.user('employee')
        self.check(self.me, 403)

    def test_branch_head_sees_own_branch(self):
        self.current = self.user('branch_head', branch_id=self.b1.id)
        self.check(self.mate, 200)
        self.check(self.other, 403)
        self.mate.is_active = False   # قسيمة موظف سابق تبقى متاحة لمديره
        db.session.commit()
        self.check(self.mate, 200)

    def test_manager_outside_own_branch_still_sees_self(self):
        self.current = self.user('branch_head', branch_id=self.b1.id, employee_id=self.other.id)
        self.check(self.other, 200)

    def test_super_admin_sees_all(self):
        for e in (self.me, self.mate, self.other):
            self.check(e, 200)

    def test_batch_with_one_forbidden_employee_leaks_nothing(self):
        self.current = self.user('employee', employee_id=self.me.id)
        r = self.call('post', '/api/payslip/batch/html', {**PERIOD, 'employee_ids': [self.me.id, self.other.id]})
        self.assertEqual(r.status_code, 403)
        self.assertNotIn('7,654,321', r.get_data(as_text=True))

    def test_missing_employee_is_404(self):
        self.current = self.user('employee', employee_id=self.me.id)
        self.assertEqual(self.call('get', '/api/employees/99999').status_code, 404)

    def test_employee_with_several_photos_returns_latest(self):
        photos = [M.EmployeeAttachment(employee_id=self.me.id, label=_real.employee_routes.EMPLOYEE_PHOTO_LABEL,
                                       file_path=f'{n}.jpg', original_filename=f'{n}.jpg') for n in 'ab']
        for p in photos:
            db.session.add(p)
            db.session.commit()
        r = self.call('get', f'/api/employees/{self.me.id}')
        self.assertEqual((r.status_code, r.get_json()['photo_attachment_id']), (200, photos[1].id))

    def test_department_head_salary_hidden_from_others(self):
        head = self.user('department_head', employee_id=self.other.id)
        db.session.add(M.UserDepartmentHead(user_id=head.id, department_id=self.dept.id, role_type='head'))
        db.session.commit()
        viewer = self.user('employee', employee_id=self.me.id)
        for who, salary in ((viewer, None), (self.admin, SALARY), (head, SALARY)):
            self.current = who
            body = self.call('get', f'/api/departments/{self.dept.id}/head').get_json()
            self.assertEqual((body['head']['full_name'], body['head']['salary']), ('other', salary))
            body = self.call('get', f'/api/departments/{self.dept.id}/managers').get_json()
            self.assertEqual(body['managers'][0]['salary'], salary)


if __name__ == '__main__':
    unittest.main()
