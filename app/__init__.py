import os
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_cors import CORS

db = SQLAlchemy()
migrate = Migrate()

def create_app():
    app = Flask(__name__)
    app.config.from_object('app.config.Config')
    app.config['JSON_AS_ASCII'] = False

    # Enable CORS for Angular frontend
    CORS(app, resources={
        r"/api/*": {
            "origins": ["http://localhost:4200", "http://127.0.0.1:4200"],
            "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            "allow_headers": ["Authorization", "Content-Type", "X-Recruitment-Unlock"],
            "supports_credentials": True
        }
    })

    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)

    # Register CLI commands (Moved after db init to avoid circular imports)
    from app.commands import (
        reset_db,
        init_db,
        fix_migrations,
        clean_migrations,
        fresh_migrate,
        show_tables,
        clear_table,
        seed_db,
        check_connection,
        test_users,
        cleanup_dev_approvals,
        sync_transaction_approvers,
        backfill_user_accounts,
        fix_recruitment_work_systems
    )

    app.cli.add_command(reset_db)
    app.cli.add_command(init_db)
    app.cli.add_command(fix_migrations)
    app.cli.add_command(clean_migrations)
    app.cli.add_command(fresh_migrate)
    app.cli.add_command(show_tables)
    app.cli.add_command(clear_table)
    app.cli.add_command(seed_db)
    app.cli.add_command(check_connection)
    app.cli.add_command(test_users)
    app.cli.add_command(cleanup_dev_approvals)
    app.cli.add_command(sync_transaction_approvers)
    app.cli.add_command(backfill_user_accounts)
    app.cli.add_command(fix_recruitment_work_systems)

    # Register blueprints
    from app.routes.auth import auth_routes
    from app.routes.employee import employee_bp
    from app.routes.employee_extras import employee_extras_bp
    from app.routes.shift import shift_bp
    from app.routes.jobTitle import job_title_bp
    from app.routes.attendance import attendance_bp
    from app.routes.advance import advances_bp
    from app.routes.productionPiece import production_piece_bp
    from app.routes.ProductionMonitoring import production_monitoring_bp
    from app.routes.profession import profession_bp
    from app.routes.MonthlyAttendance import monthly_attendance_bp
    from app.routes.payroll import payroll_bp
    from app.routes.reward import rewards_bp
    from app.routes.penalty import penalties_bp
    from app.routes.branch_dept import branch_dept_bp
    # from app.routes.reports import reports_bp
    from app.routes.user import user_bp
    from app.routes.absence_transaction import absence_transaction_bp
    from app.routes.absence_answer import absence_answer_bp
    from app.routes.absence_question import absence_question_bp
    from app.routes.holiday import holiday_bp
    from app.routes.transaction_routes import transaction_bp
    from app.routes.leave_routes import leave_bp
    from app.routes.kpi import kpi_bp
    from app.routes.notification import notification_bp
    from app.recruitment.routes import recruitment_bp
    from app.recruitment.lock import recruitment_lock_bp
    from app.routes.backup import backup_bp
    from app.routes.adms import adms_bp
    from app.routes.employee_transfer import employee_transfer_bp
    from app.routes.currency import currency_bp

    app.register_blueprint(auth_routes)
    app.register_blueprint(employee_bp)
    app.register_blueprint(employee_extras_bp)
    app.register_blueprint(shift_bp)
    app.register_blueprint(job_title_bp)
    app.register_blueprint(attendance_bp)
    app.register_blueprint(adms_bp)
    app.register_blueprint(advances_bp)
    app.register_blueprint(production_piece_bp)
    app.register_blueprint(production_monitoring_bp)
    app.register_blueprint(profession_bp)
    app.register_blueprint(monthly_attendance_bp)
    app.register_blueprint(payroll_bp)
    app.register_blueprint(rewards_bp)
    app.register_blueprint(penalties_bp)
    app.register_blueprint(branch_dept_bp)
    # app.register_blueprint(reports_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(absence_transaction_bp)
    app.register_blueprint(absence_answer_bp)
    app.register_blueprint(absence_question_bp)
    app.register_blueprint(holiday_bp)
    app.register_blueprint(transaction_bp)
    app.register_blueprint(leave_bp)
    app.register_blueprint(kpi_bp)
    app.register_blueprint(notification_bp)
    app.register_blueprint(recruitment_bp)
    app.register_blueprint(recruitment_lock_bp)
    app.register_blueprint(backup_bp)
    app.register_blueprint(employee_transfer_bp)
    app.register_blueprint(currency_bp)

    app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'uploads')
    app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

    # إنشاء جدول رموز أجهزة الجوال إذا لم يكن موجوداً (آمن للتكرار)
    with app.app_context():
        try:
            from app.services.push_service import PushService
            PushService.ensure_table()
        except Exception as e:
            app.logger.warning(f'device_tokens: تعذر التحقق من الجدول: {e}')

        # جدول إعدادات قفل قسم التوظيف (آمن للتكرار)
        try:
            from app.recruitment.models import RecruitmentLockSettings
            RecruitmentLockSettings.__table__.create(bind=db.engine, checkfirst=True)
        except Exception as e:
            app.logger.warning(f'recruitment_lock_settings: تعذر التحقق من الجدول: {e}')

        # سجل نقل الموظفين بين الأقسام/الفروع (آمن للتكرار)
        try:
            from app.models.employee_transfer import EmployeeTransfer
            EmployeeTransfer.__table__.create(bind=db.engine, checkfirst=True)
        except Exception as e:
            app.logger.warning(f'employee_transfers: تعذر التحقق من الجدول: {e}')

        # إعدادات الرواتب المحفوظة من الشاشة (آمن للتكرار)
        try:
            from app.models.payroll_setting import PayrollSetting
            PayrollSetting.__table__.create(bind=db.engine, checkfirst=True)
        except Exception as e:
            app.logger.warning(f'payroll_settings: تعذر التحقق من الجدول: {e}')

        # بدلات اليوم المحدد (ea0ae69): لم تُنشأ في القواعد الأقدم من الميزة (jana) فكانت تعطي 500 (آمن للتكرار)
        try:
            from app.models.employee_extras import EmployeeDayAllowance
            EmployeeDayAllowance.__table__.create(bind=db.engine, checkfirst=True)
        except Exception as e:
            app.logger.warning(f'employee_day_allowances: تعذر التحقق من الجدول: {e}')

        # خبرات المتقدمين: تقسيم "الوظيفة" إلى "المسمى الوظيفي" (job_title) و"المهام" (tasks)
        # عند إضافة job_title لأول مرة تُنقل قيم الوظيفة القديمة (position) إلى المهام - مرة واحدة فقط
        # كل ذلك في معاملة واحدة: إما أن ينجح بالكامل أو لا يتغير شيء (آمن للتكرار)
        try:
            from sqlalchemy import inspect, text
            table = 'recruitment_application_experiences'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                mssql = db.engine.dialect.name == 'mssql'
                with db.engine.begin() as conn:
                    if 'tasks' not in cols:
                        conn.execute(text(f"ALTER TABLE {table} ADD tasks {'NVARCHAR(MAX)' if mssql else 'TEXT'} NULL"))
                    if 'job_title' not in cols:
                        conn.execute(text(f"ALTER TABLE {table} ADD job_title {'NVARCHAR(255)' if mssql else 'VARCHAR(255)'} NULL"))
                        moved = conn.execute(text(
                            f"UPDATE {table} SET tasks = position "
                            f"WHERE position IS NOT NULL AND position <> '' AND (tasks IS NULL OR tasks = '')"
                        )).rowcount
                        app.logger.info(f'{table}: أُضيف job_title ونُقلت {moved} قيمة من الوظيفة إلى المهام')
        except Exception as e:
            app.logger.warning(f'recruitment_application_experiences: تعذر ترحيل أعمدة الخبرات: {e}')

        # الموظفين: كود الموظف ورقم السلفة (حقول يدوية اختيارية - آمن للتكرار)
        try:
            from sqlalchemy import inspect, text
            table = 'employees'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                col_type = 'NVARCHAR(50)' if db.engine.dialect.name == 'mssql' else 'VARCHAR(50)'
                with db.engine.begin() as conn:
                    for col in ('employee_code', 'advance_number'):
                        if col not in cols:
                            conn.execute(text(f"ALTER TABLE {table} ADD {col} {col_type} NULL"))
                            app.logger.info(f'{table}: أُضيف عمود {col}')
        except Exception as e:
            app.logger.warning(f'employees: تعذر إضافة أعمدة employee_code/advance_number: {e}')

        # الموظفين: عملة الراتب (رمز ISO مثل SYP/USD؛ فارغ = عملة الزبون الافتراضية) — آمن للتكرار
        try:
            from sqlalchemy import inspect, text
            table = 'employees'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                if 'currency' not in cols:
                    with db.engine.begin() as conn:
                        conn.execute(text(f"ALTER TABLE {table} ADD currency VARCHAR(3) NULL"))
                    app.logger.info(f'{table}: أُضيف عمود currency')
        except Exception as e:
            app.logger.warning(f'employees: تعذر إضافة عمود currency: {e}')

        # الإجازات: كم يوم راتب يُخصم عن كل يوم إجازة (0 = مجانية) — آمن للتكرار
        try:
            from sqlalchemy import inspect, text
            table = 'leaves'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                if 'deduction_days' not in cols:
                    constraint = 'CONSTRAINT DF_leaves_deduction_days ' if db.engine.dialect.name == 'mssql' else ''
                    with db.engine.begin() as conn:
                        conn.execute(text(
                            f"ALTER TABLE {table} ADD deduction_days NUMERIC(4,2) NOT NULL {constraint}DEFAULT 0"
                        ))
                    app.logger.info(f'{table}: أُضيف عمود deduction_days')
        except Exception as e:
            app.logger.warning(f'leaves: تعذر إضافة عمود deduction_days: {e}')

        # الموظفين: إعدادات حد السلف (نسبة/ثابت + فترة) — آمن للتكرار
        try:
            from sqlalchemy import inspect, text
            table = 'employees'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                mssql = db.engine.dialect.name == 'mssql'
                with db.engine.begin() as conn:
                    if 'advance_limit_mode' not in cols:
                        mode_type = 'NVARCHAR(20)' if mssql else 'VARCHAR(20)'
                        if mssql:
                            conn.execute(text(
                                f"ALTER TABLE {table} ADD advance_limit_mode {mode_type} NOT NULL "
                                "CONSTRAINT DF_employees_advance_limit_mode DEFAULT 'percentage'"
                            ))
                        else:
                            conn.execute(text(
                                f"ALTER TABLE {table} ADD advance_limit_mode {mode_type} NOT NULL "
                                "DEFAULT 'percentage'"
                            ))
                        app.logger.info(f'{table}: أُضيف عمود advance_limit_mode')
                    if 'advance_fixed_limit' not in cols:
                        num_type = 'DECIMAL(12,2)' if mssql else 'NUMERIC(12,2)'
                        conn.execute(text(f"ALTER TABLE {table} ADD advance_fixed_limit {num_type} NULL"))
                        app.logger.info(f'{table}: أُضيف عمود advance_fixed_limit')
                    if 'advance_limit_period' not in cols:
                        period_type = 'NVARCHAR(20)' if mssql else 'VARCHAR(20)'
                        if mssql:
                            conn.execute(text(
                                f"ALTER TABLE {table} ADD advance_limit_period {period_type} NOT NULL "
                                "CONSTRAINT DF_employees_advance_limit_period DEFAULT 'monthly'"
                            ))
                        else:
                            conn.execute(text(
                                f"ALTER TABLE {table} ADD advance_limit_period {period_type} NOT NULL "
                                "DEFAULT 'monthly'"
                            ))
                        app.logger.info(f'{table}: أُضيف عمود advance_limit_period')
        except Exception as e:
            app.logger.warning(f'employees: تعذر إضافة أعمدة حد السلف: {e}')

        # المستخدمون: صلاحية البصمة اليدوية من التطبيق (آمن للتكرار، افتراضي false)
        try:
            from sqlalchemy import inspect, text
            table = 'users'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                if 'allow_manual_attendance' not in cols:
                    with db.engine.begin() as conn:
                        if db.engine.dialect.name == 'mssql':
                            conn.execute(text(
                                "ALTER TABLE users ADD allow_manual_attendance BIT NOT NULL "
                                "CONSTRAINT DF_users_allow_manual_attendance DEFAULT 0"
                            ))
                        else:
                            conn.execute(text(
                                "ALTER TABLE users ADD allow_manual_attendance BOOLEAN NOT NULL DEFAULT FALSE"
                            ))
                    app.logger.info(f'{table}: أُضيف عمود allow_manual_attendance')
                if 'app_access_require_checkin' not in cols:
                    with db.engine.begin() as conn:
                        if db.engine.dialect.name == 'mssql':
                            conn.execute(text(
                                "ALTER TABLE users ADD app_access_require_checkin BIT NOT NULL "
                                "CONSTRAINT DF_users_app_access_require_checkin DEFAULT 0"
                            ))
                        else:
                            conn.execute(text(
                                "ALTER TABLE users ADD app_access_require_checkin BOOLEAN NOT NULL DEFAULT FALSE"
                            ))
                    app.logger.info(f'{table}: أُضيف عمود app_access_require_checkin')
        except Exception as e:
            app.logger.warning(f'users: تعذر إضافة أعمدة allow_manual_attendance/app_access_require_checkin: {e}')

        # طلبات التوظيف: عمود صورة المرشح (آمن للتكرار)
        try:
            from sqlalchemy import inspect, text
            table = 'recruitment_applications'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                if 'photo_path' not in cols:
                    with db.engine.begin() as conn:
                        conn.execute(text(f"ALTER TABLE {table} ADD photo_path VARCHAR(500) NULL"))
                    app.logger.info(f'{table}: أُضيف عمود photo_path')
        except Exception as e:
            app.logger.warning(f'recruitment_applications: تعذر إضافة عمود photo_path: {e}')

        # استثناءات الوردية: جدول يومي لتأخير الدخول / الخروج المبكر (آمن للتكرار)
        try:
            from app.models.shift_exception import ShiftException
            ShiftException.__table__.create(bind=db.engine, checkfirst=True)
        except Exception as e:
            app.logger.warning(f'shift_exceptions: تعذر إنشاء الجدول: {e}')

        # الورديات: أعمدة التناوب الأسبوعي (آمن للتكرار، افتراضي مغلق)
        try:
            from sqlalchemy import inspect, text
            table = 'shift'
            inspector = inspect(db.engine)
            if inspector.has_table(table):
                cols = {c['name'] for c in inspector.get_columns(table)}
                mssql = db.engine.dialect.name == 'mssql'
                with db.engine.begin() as conn:
                    if 'weekly_rotation_enabled' not in cols:
                        if mssql:
                            conn.execute(text(
                                "ALTER TABLE shift ADD weekly_rotation_enabled BIT NOT NULL "
                                "CONSTRAINT DF_shift_weekly_rotation_enabled DEFAULT 0"
                            ))
                        else:
                            conn.execute(text(
                                "ALTER TABLE shift ADD weekly_rotation_enabled BOOLEAN NOT NULL DEFAULT FALSE"
                            ))
                        app.logger.info(f'{table}: أُضيف عمود weekly_rotation_enabled')
                    if 'alternate_daily_schedule' not in cols:
                        json_type = 'NVARCHAR(MAX)' if mssql else 'JSON'
                        conn.execute(text(
                            f"ALTER TABLE {table} ADD alternate_daily_schedule {json_type} NULL"
                        ))
                        app.logger.info(f'{table}: أُضيف عمود alternate_daily_schedule')
                    if 'rotation_week_start_day' not in cols:
                        col_type = 'NVARCHAR(20)' if mssql else 'VARCHAR(20)'
                        if mssql:
                            conn.execute(text(
                                f"ALTER TABLE {table} ADD rotation_week_start_day {col_type} NOT NULL "
                                "CONSTRAINT DF_shift_rotation_week_start_day DEFAULT 'saturday'"
                            ))
                        else:
                            conn.execute(text(
                                f"ALTER TABLE {table} ADD rotation_week_start_day {col_type} NOT NULL "
                                "DEFAULT 'saturday'"
                            ))
                        app.logger.info(f'{table}: أُضيف عمود rotation_week_start_day')
                    if 'rotation_anchor_date' not in cols:
                        conn.execute(text(f"ALTER TABLE {table} ADD rotation_anchor_date DATE NULL"))
                        app.logger.info(f'{table}: أُضيف عمود rotation_anchor_date')
        except Exception as e:
            app.logger.warning(f'shift: تعذر إضافة أعمدة التناوب الأسبوعي: {e}')

        # دعم حالة cancelled للمعاملات + عمود cancelled_at
        try:
            from sqlalchemy import inspect, text
            inspector = inspect(db.engine)
            mssql = db.engine.dialect.name == 'mssql'
            if inspector.has_table('transactions'):
                cols = {c['name'] for c in inspector.get_columns('transactions')}
                with db.engine.begin() as conn:
                    if 'cancelled_at' not in cols:
                        col_type = 'DATETIME' if mssql else 'TIMESTAMP'
                        conn.execute(text(
                            f"ALTER TABLE transactions ADD cancelled_at {col_type} NULL"
                        ))
                        app.logger.info('transactions: أُضيف عمود cancelled_at')
                    if mssql:
                        row = conn.execute(text(
                            "SELECT definition FROM sys.check_constraints "
                            "WHERE parent_object_id = OBJECT_ID('transactions') "
                            "AND name = 'check_transaction_status'"
                        )).fetchone()
                        definition = (row[0] if row else '') or ''
                        if 'cancelled' not in definition.lower():
                            if row:
                                conn.execute(text(
                                    "ALTER TABLE transactions DROP CONSTRAINT check_transaction_status"
                                ))
                            conn.execute(text(
                                "ALTER TABLE transactions ADD CONSTRAINT check_transaction_status "
                                "CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled'))"
                            ))
                            app.logger.info('transactions: قيد الحالة يشمل cancelled')
        except Exception as e:
            app.logger.warning(f'transactions: تعذر تحديث حالة cancelled: {e}')

    return app