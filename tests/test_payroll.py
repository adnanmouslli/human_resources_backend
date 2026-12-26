"""
حساب الرواتب: دورة 26→25، قسمة الراتب على أيام الشهر، خصم الغياب، والحالات الخاصة.
قاعدة SQLite في الذاكرة بالنماذج الحقيقية، والطلبات تمرّ عبر token_required الحقيقي.

التشغيل:  venv/Scripts/python.exe -m unittest tests.test_payroll -v
"""
from __future__ import annotations

import unittest
from datetime import date, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import event

from tests.test_currency import CurrencyTestBase, _m, db, payroll

ps = _m['app.services.payroll_settings']
M = _m['app.models']
AttendanceKind = _m['app.models.monthly_attendance'].AttendanceTypeEnum

SDI = {'period_start_day': 26, 'use_attendance': True, 'absence_deduction_days': 1,
       'include_rewards_penalties': True, 'prorate_joining': True}
# دورة أيلول 2026: من 26/8 إلى 25/9 = 31 يوماً (أيام آب)
START, END = date(2026, 8, 26), date(2026, 9, 25)
WEEK_OFF = (4, 5)


def settings(**kw):
    return ps.PayrollSettings(**{**ps.DEFAULTS, **kw})


class ProrationTest(unittest.TestCase):
    def test_full_cycle_always_pays_full_salary(self):
        s = settings(period_start_day=26)
        for year in (2026, 2027, 2028):
            for month in range(1, 13):
                start, end = ps.period_for(date(year, month, 25), 26)
                self.assertEqual((start.day, end), (26, date(year, month, 25)))
                self.assertEqual(ps.prorate(Decimal('1000'), start, end, s), Decimal('1000'))

    def test_calendar_month_cycle_unchanged(self):
        s = settings()
        self.assertEqual(ps.prorate(Decimal('3100'), date(2026, 7, 1), date(2026, 7, 31), s), 3100)
        self.assertEqual(ps.prorate(Decimal('3100'), date(2026, 7, 1), date(2026, 7, 10), s), 1000)
        self.assertEqual(ps.prorate(Decimal('100'), date(2026, 7, 1), date(2026, 8, 31), s), 200)
        self.assertEqual(ps.prorate(Decimal('100'), date(2026, 7, 2), date(2026, 7, 1), s), 0)

    def test_daily_rate_follows_month_length(self):
        s = settings(period_start_day=26)
        self.assertEqual(ps.month_divisor(date(2026, 9, 1), s), 31)    # 26/8 → 25/9
        self.assertEqual(ps.month_divisor(date(2026, 10, 1), s), 30)   # 26/9 → 25/10
        self.assertEqual(ps.month_divisor(date(2027, 3, 1), s), 28)    # 26/2 → 25/3
        self.assertEqual(ps.month_divisor(date(2028, 3, 1), s), 29)
        self.assertEqual(ps.month_divisor(date(2026, 9, 1), settings(period_start_day=26, month_days='end_month')), 30)
        self.assertEqual(ps.month_divisor(date(2026, 9, 1), settings(period_start_day=26, month_days=30)), 30)

    def test_year_boundary(self):
        self.assertEqual(ps.period_for(date(2027, 1, 10), 26), (date(2026, 12, 26), date(2027, 1, 25)))
        self.assertEqual(ps.period_for(date(2026, 12, 26), 26), (date(2026, 12, 26), date(2027, 1, 25)))


class ShiftDayTest(unittest.TestCase):
    def day(self, punches, start=time(8), end=time(17), leave=0, grace_in=0, grace_out=0):
        rows = [SimpleNamespace(checkInTime=i, checkOutTime=o) for i, o in punches]
        return payroll.process_shift_day(rows, start, end, grace_in, grace_out, 0, leave)

    def test_late_early_and_leave(self):
        r = self.day([(time(8, 20), time(16, 30))])
        self.assertEqual((r['delay_minutes'], r['overtime_minutes']), (50, 0))
        self.assertEqual(self.day([(time(8, 20), time(16, 30))], leave=60)['delay_minutes'], 0)
        self.assertEqual(self.day([(time(8, 20), time(16, 30))], grace_in=15, grace_out=30)['delay_minutes'], 5)

    def test_missing_checkout_is_not_early_exit(self):
        r = self.day([(time(8), None)])
        self.assertEqual((r['delay_minutes'], r['missing_checkout']), (0, True))
        self.assertTrue(self.day([(time(8), time(12)), (time(13), None)])['missing_checkout'])
        self.assertFalse(self.day([(None, time(17))])['missing_checkout'])

    def test_overnight_shift(self):
        r = self.day([(time(22), time(6))], start=time(22), end=time(6))
        self.assertEqual((r['working_minutes'], r['delay_minutes'], r['overtime_minutes']), (480, 0, 0))
        r = self.day([(time(22), time(1)), (time(2), time(7))], start=time(22), end=time(6))
        self.assertEqual((r['working_minutes'], r['break_minutes'], r['delay_minutes']), (480, 60, 0))


class PayrollBase(CurrencyTestBase):
    CONFIG = {**CurrencyTestBase.CONFIG, 'PAYROLL': SDI}

    def setUp(self):
        super().setUp()
        week = {d: {'is_active': d not in ('friday', 'saturday'), 'start_time': '08:00:00', 'end_time': '17:00:00'}
                for d in ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')}
        self.shift = M.Shift(name='صباحي', daily_schedule=week)
        self.title = M.JobTitle(title_name='عامل', shift_system=True)
        db.session.add_all([self.shift, self.title])
        db.session.commit()
        self.worker = self.make('عامل')
        # زميل مداوم دائماً، فلا يبدو أي يوم "بلا بيانات"
        self.colleague = self.make('زميل')
        self.punch(self.colleague)

    def make(self, name, **kw):
        fields = dict(full_name=name, employee_type='permanent', work_system='shift', salary=3100, is_active=True,
                      fingerprint_id=name, shift_id=self.shift.id, position=self.title.id)
        fields.update(kw)
        e = M.Employee(**fields)
        db.session.add(e)
        db.session.commit()
        return e

    @staticmethod
    def workdays(start=START, end=END):
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        return [d for d in days if d.weekday() not in WEEK_OFF]

    def punch(self, employee, skip=(), days=None, **kw):
        fields = dict(checkInTime=time(8), checkOutTime=time(17), status='approved')
        fields.update(kw)
        for d in (self.workdays() if days is None else days):
            if d not in skip:
                db.session.add(M.Attendance(empId=employee.id, createdAt=d, **fields))
        db.session.commit()

    def add(self, *rows):
        db.session.add_all(rows)
        db.session.commit()

    def pay(self, employee=None, start=START, end=END):
        employee = employee or self.worker
        r = self.call('post', f'/api/payroll/employee/{employee.id}/period',
                      {'start_date': start.isoformat(), 'end_date': end.isoformat()})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertFalse(body.get('failed'), body['notes'])
        self.check_breakdown(body)
        return body

    def check_breakdown(self, r):
        """مجموع البنود = المجموع المعروض، ومجموع أيام كل بند = البند (إلا إن وصل الخصم لسقف الراتب)."""
        def total(rows):
            return sum((Decimal(x['amount']) for x in rows), Decimal('0'))
        for kind, lines in r['breakdown'].items():
            self.assertAlmostEqual(total(lines), Decimal(r[kind]), 6)
            for line in lines:
                if line['items'] and 'محدود' not in line['detail']:
                    self.assertAlmostEqual(total(line['items']), Decimal(line['amount']), 6)

    def lines(self, r, kind='deductions'):
        return {x['label']: (round(Decimal(x['amount']), 2), len(x['items'])) for x in r['breakdown'][kind]}

    def net(self, *a, **kw):
        return round(Decimal(self.pay(*a, **kw)['net_salary']), 2)


class SdiPayrollTest(PayrollBase):
    def test_full_attendance_pays_full_salary(self):
        self.punch(self.worker)
        self.assertEqual(self.net(), 3100)

    def test_each_absent_day_deducts_one_day(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:3])
        r = self.pay()
        self.assertEqual(round(Decimal(r['net_salary']), 2), 2800)      # 3100/31 × 3
        self.assertEqual(r['system_details']['absent_dates'], [x.isoformat() for x in d[:3]])

    def test_30_day_cycle(self):
        start, end = date(2026, 9, 26), date(2026, 10, 25)
        self.punch(self.colleague, days=self.workdays(start, end))
        days = self.workdays(start, end)
        self.punch(self.worker, days=days[1:])
        self.assertEqual(self.net(start=start, end=end), round(Decimal(3100) - Decimal(3100) / 30, 2))

    def test_additions_and_deductions(self):
        self.punch(self.worker)
        common = dict(employee_id=self.worker.id, document_number='1')
        inside, outside = date(2026, 9, 25), date(2026, 9, 26)
        self.add(M.Reward(date=START, amount=200, **common), M.Penalty(date=inside, amount=50, **common),
                 M.Advance(date=inside, amount=500, **common), M.Penalty(date=outside, amount=999, **common),
                 M.EmployeeSalaryComponent(employee_id=self.worker.id, name='نقل', amount=31, component_type='addition'),
                 M.EmployeeDayAllowance(employee_id=self.worker.id, name='مهمة', amount=10, allowance_date=inside))
        self.assertEqual(self.net(), 3100 + 200 - 50 - 500 + 31 + 10)
        r = self.pay()
        self.assertEqual(self.lines(r), {'الجزاءات': (50, 1), 'السلف': (500, 1)})
        self.assertEqual(self.lines(r, 'additions'), {'نقل': (31, 0), 'بدلات ليوم محدد': (10, 1), 'المكافآت': (200, 1)})

    def test_leaves_and_holidays_not_deducted_nor_added(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:4])
        self.add(M.Leave(employee_id=self.worker.id, leave_type='daily_leave', start_date=d[0], end_date=d[1]),
                 M.Holiday(name='عيد', date=d[2], created_by=self.admin.id),
                 M.Holiday(name='غير مدفوعة', date=d[3], is_paid=False, created_by=self.admin.id))
        self.assertEqual(self.net(), 3000)

    def test_holiday_of_other_branch_ignored(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:1])
        self.add(M.Holiday(name='فرع آخر', date=d[0], branch_id=99, created_by=self.admin.id))
        self.assertEqual(self.net(), 3000)

    def test_hourly_leave_covers_part_of_absent_day(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:1])
        self.add(M.Leave(employee_id=self.worker.id, leave_type='hourly_leave', start_date=d[0], hours=3))
        self.assertEqual(self.net(), round(3100 - Decimal(100) * 6 / 9, 2))

    def test_rejected_and_pending_punches(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:2])
        self.punch(self.worker, days=d[:1], status='rejected')
        self.punch(self.worker, days=d[1:2], status='pending')
        r = self.pay()
        self.assertEqual(round(Decimal(r['net_salary']), 2), 2900)
        self.assertTrue(any('بانتظار الموافقة' in w for w in r['warnings']))

    def test_day_without_any_punch_is_not_deducted(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:1])
        M.Attendance.query.filter_by(createdAt=d[0]).delete()
        db.session.commit()
        r = self.pay()
        self.assertEqual(Decimal(r['net_salary']), 3100)
        self.assertEqual(r['system_details']['days_without_data'], [d[0].isoformat()])

    def test_employee_without_fingerprint(self):
        e = self.make('بلا بصمة', fingerprint_id=None)
        r = self.pay(e)
        self.assertEqual(Decimal(r['net_salary']), 3100)
        self.assertTrue(r['warnings'])
        self.punch(e, days=self.workdays()[:1])     # له حضور يدوي: يُحاسب كغيره
        self.assertLess(self.net(e), 3100)

    def test_joined_mid_period(self):
        joined = date(2026, 9, 6)
        e = self.make('جديد', date_of_joining=joined)
        self.punch(e, days=self.workdays(joined))
        self.assertEqual(self.net(e), 2000)         # 20 يوماً من 31
        self.assertEqual(self.net(self.make('مستقبلي', date_of_joining=date(2026, 10, 1))), 0)

    def test_approved_absence_decision_wins(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:2])
        q = M.AbsenceQuestion(question_text='بلا إبلاغ؟', deduction_value=1.5)
        t = M.AbsenceTransaction(employee_id=self.worker.id, absence_date=d[0], status='approved')
        self.add(q, t)
        self.add(M.AbsenceAnswer(absence_transaction_id=t.id, absence_question_id=q.id, is_answered=True))
        self.assertEqual(self.net(), 2850)

    def test_delay_and_overtime_values(self):
        self.title.delay_minute_value, self.title.overtime_hour_value = 2, 10
        self.worker.overtime_multiplier = 1.5
        d = self.workdays()
        self.punch(self.worker, days=d[2:])
        self.punch(self.worker, days=d[:1], checkInTime=time(8, 30))
        self.punch(self.worker, days=d[1:2], checkOutTime=time(19))
        self.assertEqual(self.net(), 3100 - 60 + 20)
        r = self.pay()
        self.assertEqual(self.lines(r), {'التأخير والخروج المبكر': (60, 1)})
        self.assertEqual(self.lines(r, 'additions'), {'الإضافي': (20, 1)})
        # بلا خصم تأخير: الغياب وحده يُخصم، والدقائق تبقى للعرض
        M.Attendance.query.filter_by(empId=self.worker.id, createdAt=d[5]).delete()
        db.session.commit()
        self.app.config['PAYROLL'] = {**SDI, 'deduct_delays': False}
        r = self.pay()
        self.assertEqual(round(Decimal(r['net_salary']), 2), 3100 - 100 + 20)
        self.assertEqual(self.lines(r), {'الغياب': (100, 1)})
        self.assertEqual(r['breakdown']['deductions'][0]['items'][0]['date'], d[5].isoformat())
        self.assertEqual(r['system_details']['total_delay_minutes'], 30)

    def test_employee_without_job_title_follows_shift(self):
        e = self.make('بلا مسمى', position=None)
        self.punch(e, skip=self.workdays()[:2])
        self.assertEqual(self.net(e), 2900)
        r = self.call('post', '/api/payroll/calculate-period',
                      {'start_date': START.isoformat(), 'end_date': END.isoformat()}).get_json()
        self.assertIn(e.id, [x['employee_id'] for x in r['employees_by_system']['shift_system']])
        self.app.config['PAYROLL'] = {}
        self.assertEqual(self.pay(e)['system_type'], 'none')

    def test_monthly_and_hourly_systems(self):
        d = self.workdays()
        monthly = M.JobTitle(title_name='شهري', month_system=True)
        prof = M.Profession(name='مياوم', hourly_rate=10, daily_rate=50)
        self.add(monthly, prof)
        e = self.make('شهري', position=monthly.id)
        for i, day in enumerate(d[1:]):
            kind = AttendanceKind.HALF_DAY if i == 0 else AttendanceKind.FULL_DAY
            db.session.add(M.MonthlyAttendance(employee_id=e.id, date=day, attendance_type=kind))
        h = self.make('مياوم', position=None, profession_id=prof.id, salary=0)
        self.punch(h, days=d[:2])
        self.assertEqual(self.net(e), 2950)         # يوم غياب + نصف يوم
        self.assertEqual(self.net(h), 180)          # 18 ساعة × 10 أعلى من يومين × 50

    def test_missing_shift_is_flagged(self):
        self.assertTrue(self.pay(self.make('بلا وردية', shift_id=None))['warnings'])

    def test_bulk_equals_single_with_constant_queries(self):
        self.punch(self.worker, skip=self.workdays()[:2])
        counter = []
        event.listen(db.engine, 'before_cursor_execute', lambda *a: counter.append(1))
        body = {'start_date': START.isoformat(), 'end_date': END.isoformat()}

        def run():
            db.session.expire_all()
            counter.clear()
            r = self.call('post', '/api/payroll/calculate-period', body)
            self.assertEqual(r.status_code, 200, r.get_json())
            return r.get_json(), len(counter)

        first, few = run()
        for i in range(30):
            self.make(f'موظف {i}')
        second, many = run()
        self.assertEqual(few, many)
        rows = {r['employee_id']: r for r in second['employees_by_system']['shift_system']}
        self.assertEqual(rows[self.worker.id]['net_salary'], self.pay()['net_salary'])
        self.assertEqual(second['general_statistics']['failed_employees'], 0)
        self.assertEqual(first['systems_statistics']['shift_system']['total_absent_days'], 2)

    def test_payslips_and_settings_endpoint(self):
        self.punch(self.worker, skip=self.workdays()[:1])
        body = {'start_date': START.isoformat(), 'end_date': END.isoformat()}
        r = self.call('post', f'/api/reports/payslip/{self.worker.id}/period', body)
        self.assertEqual(r.status_code, 200)
        self.assertIn('أيام الغياب', r.get_data(as_text=True))
        r = self.call('post', '/api/payslip/batch/html', {**body, 'employee_ids': [self.worker.id, self.colleague.id]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.call('get', '/api/payroll/settings').get_json()['period_start_day'], 26)
        with self.app.app_context():
            p = ps.settings_payload(date(2026, 12, 26))
        self.assertEqual(p['last_completed_period'], {'start_date': '2026-11-26', 'end_date': '2026-12-25'})
        self.assertEqual(p['current_period']['start_date'], '2026-12-26')

    def test_leave_deduction_setting(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:2])
        self.add(M.Leave(employee_id=self.worker.id, leave_type='daily_leave', start_date=d[0], end_date=d[1]),
                 M.Leave(employee_id=self.worker.id, leave_type='hourly_leave', start_date=d[3], hours=3))
        daily, hourly = M.Leave.query.order_by(M.Leave.id)
        for days, net in ((0, 3100), (1, 2900 - Decimal(100) / 3), (2, 2700 - Decimal(200) / 3)):
            daily.deduction_days = hourly.deduction_days = days
            db.session.commit()
            self.assertEqual(self.net(), round(net, 2))

    def test_each_leave_has_its_own_deduction(self):
        d = self.workdays()
        self.punch(self.worker, skip=d[:4])
        # مجانية، يوم بيوم، يوم بيومين، ثم غياب بلا إجازة
        self.add(*[M.Leave(employee_id=self.worker.id, leave_type='daily_leave', start_date=d[n], end_date=d[n],
                           deduction_days=n, reason=f'سبب {n}') for n in range(3)])
        r = self.pay()
        self.assertEqual(round(Decimal(r['net_salary']), 2), 3100 - 100 - 200 - 100)
        self.assertEqual(self.lines(r), {'الغياب': (100, 1), 'الإجازات': (300, 2)})
        items = r['breakdown']['deductions'][1]['items']
        self.assertEqual([x['label'] for x in items], ['إجازة (1 يوم) - سبب 1', 'إجازة (2 يوم) - سبب 2'])

    def test_deductions_never_exceed_salary(self):
        self.punch(self.worker, days=self.workdays()[:1])
        self.app.config['PAYROLL'] = {**SDI, 'absence_deduction_days': 3}
        self.assertEqual(self.net(), 0)

    def test_settings_screen(self):
        url = '/api/payroll/settings'
        self.assertEqual(self.call('get', url).get_json()['source'], 'config')
        self.punch(self.worker, skip=self.workdays()[:1])
        self.assertEqual(self.net(), 3000)
        r = self.call('put', url, {'absence_deduction_days': 2, 'month_days': 30})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = self.call('get', url).get_json()
        self.assertEqual((body['source'], body['values']['absence_deduction_days'], body['period_start_day']),
                         ('screen', 2, 26))
        self.assertEqual(body['history'][0]['changed_by'], 'admin')
        self.assertEqual(self.net(), round(3100 - Decimal(3100) / 30 * 2, 2))    # يسري فوراً

        for bad in ({}, {'period_start_day': 31}, {'use_attendance': 'yes'}, {'x': 1}, {'absence_deduction_days': 'a'}):
            self.assertEqual(self.call('put', url, bad).status_code, 400, bad)
        self.assertEqual(len(self.call('get', url).get_json()['history']), 1)

        # إعداد ملغى من واجهة قديمة أو صف محفوظ قبل الإلغاء: يُتجاهل بلا خطأ
        db.session.add(M.PayrollSetting(values={**SDI, 'leave_deduction_days': 2}))
        db.session.commit()
        self.assertNotIn('leave_deduction_days', self.call('get', url).get_json()['values'])
        r = self.call('put', url, {'leave_deduction_days': 1, 'absence_deduction_days': 1})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertNotIn('leave_deduction_days', M.PayrollSetting.query.order_by(M.PayrollSetting.id.desc()).first().values)

        self.admin.user_type = 'employee'
        db.session.commit()
        self.assertEqual(self.call('put', url, {'period_start_day': 1}).status_code, 403)
        self.assertNotIn('history', self.call('get', url).get_json())

    def test_bad_settings_are_rejected(self):
        for bad in ({'period_start_day': 31}, {'month_days': 'x'}, {'typo': 1}, {'absence_deduction_days': -1}):
            self.app.config['PAYROLL'] = bad
            with self.assertRaises(ValueError):
                ps.get_settings()


class UnconfiguredClientTest(PayrollBase):
    """زبون بلا PAYROLL (jana وغيره): الأرقام القديمة نفسها حتى يُفعَّل الإعداد."""
    CONFIG = CurrencyTestBase.CONFIG

    def test_no_absence_deduction(self):
        self.add(M.Penalty(employee_id=self.worker.id, date=date(2026, 7, 5), amount=50, document_number='1'))
        self.assertEqual(self.net(start=date(2026, 7, 1), end=date(2026, 7, 31)), 3100)
        self.assertNotIn('absent_days', self.pay()['system_details'])
        r = self.call('post', f'/api/reports/payslip/{self.worker.id}/period',
                      {'start_date': '2026-07-01', 'end_date': '2026-07-31'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('أيام الغياب', r.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
