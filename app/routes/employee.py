from datetime import date
import os
from flask import Blueprint, current_app, request, jsonify
from werkzeug.utils import secure_filename

from app import db
from app.models.user import User
from app.models.branch import Branch
from app.models.department import Department

from app.utils import token_required, super_admin_required
from app.services.user_account_service import ensure_employee_user_account
from app.services import currency_service
from app.services.advance_limit_service import (
    employee_limit_fields_payload,
    normalize_limit_fields_from_data,
)

# ✅ استيرادات الموديلات بالشكل الصحيح
from app.models import Employee, Attendance, Advance, JobTitle, ProductionMonitoring, MonthlyAttendance, Branch , Department,BranchDepartment, Profession
from app.models.employee_extras import EmployeeAttachment



employee_bp = Blueprint('employee', __name__)


def _advance_limit_payload(emp):
    """حقول حد السلفة في ردود الموظف."""
    return employee_limit_fields_payload(emp)


# ─────────────────────────────────────────────────────────────────────
# صلاحيات المدراء (رئيس/نائب فرع أو قسم) على الموظفين
# ─────────────────────────────────────────────────────────────────────
_MANAGER_TYPES = ('branch_head', 'branch_deputy', 'department_head', 'department_deputy')


def _can_manage_employee(user, employee):
    """المدير العام يدير الجميع، والمدير يدير الموظفين ضمن نطاقه فقط."""
    if user.is_super_admin():
        return True
    if user.user_type not in _MANAGER_TYPES:
        return False
    # المدير لا يعدّل/يحذف سجله الوظيفي بنفسه (مثل الراتب)
    if user.employee_id and employee.id == user.employee_id:
        return False
    accessible_ids = {e.id for e in user.get_accessible_employees(include_inactive=True)}
    return employee.id in accessible_ids


def _parse_currency(data):
    """(رمز العملة أو None, رسالة خطأ أو None) من data['currency']؛ فارغ = الافتراضية."""
    raw = data.get('currency')
    if raw is None or str(raw).strip() == '':
        return None, None
    code = currency_service.normalize(raw)
    if not code:
        allowed = '، '.join(currency_service.client_currency_codes())
        return None, f'العملة {raw} غير مسموحة. المسموح: {allowed}'
    return code, None


def _has_financial_records(employee):
    """هل للموظف مبالغ مسجلة بعملته؟ (تغيير العملة بعدها يجعل السجلات القديمة بعملة خاطئة)"""
    from app.models import Reward, Penalty
    from app.models.employee_extras import EmployeeDayAllowance, EmployeeSalaryComponent
    for model in (Advance, Reward, Penalty, EmployeeDayAllowance, EmployeeSalaryComponent):
        if model.query.filter_by(employee_id=employee.id).first() is not None:
            return True
    return False


def _manager_scope_ids(user):
    """(الفروع, الأقسام) التي يديرها المستخدم، مع الحقول القديمة."""
    branch_ids, department_ids = [], []
    if user.is_branch_head() or user.is_branch_deputy():
        branch_ids = list(user.get_effective_managed_branch_ids())
    elif user.is_department_head() or user.is_department_deputy():
        department_ids = list(user.get_effective_managed_department_ids())
    return branch_ids, department_ids


def _employee_management_payload(emp):
    """معلومات الإدارة المتعددة للعرض في الواجهات (بدون كسر الحقول القديمة)."""
    if not emp.has_user_account():
        return {
            'managed_departments': [],
            'managed_branches': [],
            'user_type': None,
            'is_department_head': False,
            'is_branch_head': False,
            'is_department_deputy': False,
            'is_branch_deputy': False,
        }
    ua = emp.user_account
    return {
        'managed_departments': ua.get_managed_departments_details(),
        'managed_branches': ua.get_managed_branches_details(),
        'user_type': ua.user_type,
        'is_department_head': ua.is_department_head(),
        'is_branch_head': ua.is_branch_head(),
        'is_department_deputy': ua.is_department_deputy(),
        'is_branch_deputy': ua.is_branch_deputy(),
    }


# تحديد المجلدات المسموح بها لحفظ الملفات
ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx', 'xlsx', 'xls'}

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


# تسمية ثابتة لتمييز صورة الموظف ضمن نظام المرفقات
EMPLOYEE_PHOTO_LABEL = 'employee_photo'
ALLOWED_PHOTO_EXTENSIONS = {'png', 'jpg', 'jpeg'}


def _allowed_photo(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_PHOTO_EXTENSIONS


def _save_employee_photo(employee, photo_file, notes=None):
    """
    حفظ صورة الموظف كمرفق عادي بنفس آلية رفع المرفقات
    (label = employee_photo). تُرجع كائن المرفق أو None إن لم تُحفظ.
    """
    from datetime import datetime

    if not photo_file or photo_file.filename == '' or not _allowed_photo(photo_file.filename):
        return None

    folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'employee_attachments')
    if not os.path.exists(folder):
        os.makedirs(folder)

    original = secure_filename(photo_file.filename)
    ext = original.rsplit('.', 1)[1].lower() if '.' in original else ''
    unique_name = f"emp{employee.id}_{int(datetime.now().timestamp() * 1000)}_{original}"
    full_path = os.path.join(folder, unique_name)
    photo_file.save(full_path)

    attachment = EmployeeAttachment(
        employee_id=employee.id,
        label=EMPLOYEE_PHOTO_LABEL,
        file_path=f"/uploads/employee_attachments/{unique_name}",
        original_filename=original,
        file_type=ext or None,
        file_size=os.path.getsize(full_path),
        notes=notes or None,
    )
    db.session.add(attachment)
    db.session.commit()
    return attachment


import pandas as pd
from werkzeug.utils import secure_filename


def _clean_optional_code(value):
    """
    تنظيف الحقول النصية الاختيارية (كود الموظف / رقم السلفة): الفراغ → None.
    الأرقام التي يقرأها Excel كـ float (مثل 123.0) تُعاد إلى 123.
    """
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if text.endswith('.0') and text[:-2].isdigit():
        text = text[:-2]
    return text or None


# تابع استيراد بيانات الموظفين من ملف Excel
@employee_bp.route('/api/employees/import', methods=['POST'])
@token_required
def import_employees(user_id):
    # Check if file is present in the request
    if 'file' not in request.files:
        return jsonify({'message': 'No file part in the request'}), 400
    
    file = request.files['file']
    
    # Check if a file was selected
    if file.filename == '':
        return jsonify({'message': 'No selected file'}), 400
    
    # Check file type
    if not allowed_file(file.filename):
        return jsonify({'message': 'Invalid file type. Only Excel files are allowed.'}), 400
    
    try:
        # Read Excel file using pandas
        df = pd.read_excel(file, dtype={
            'رقم البصمة': 'Int64',
            'الراتب الأساسي': float,
            'نسبة السلفة': float,
            'معرف الوردية': 'Int64',
            'تاريخ الميلاد': 'datetime64[ns]',
            'تاريخ بداية التأمين': 'datetime64[ns]',
            'تاريخ نهاية التأمين': 'datetime64[ns]',
            'كود الموظف': str,
            'رقم حساب السلفة': str,
            'رقم السلفة': str,  # الاسم القديم للعمود
        })

        # Rename columns to match Employee table fields
        df.rename(columns={
            'رقم البصمة': 'fingerprint_id',
            'كود الموظف': 'employee_code',
            'رقم حساب السلفة': 'advance_number',
            'رقم السلفة': 'advance_number',
            'الاسم الكامل': 'full_name',
            'نوع الموظف': 'employee_type',
            'المسمى الوظيفي': 'job_title_name',
            'المهنة': 'profession_name',
            'الشهادة': 'certificates',
            'الراتب الأساسي': 'salary',
            'نسبة السلفة': 'advancePercentage',
            'تاريخ الميلاد': 'date_of_birth',
            'مكان الميلاد': 'place_of_birth',
            'رقم الهوية الوطنية': 'national_id',
            'رقم هوية إضافي': 'id_card_number',
            'نوع العقد': 'contract_type',
            'العنوان': 'residence',
            'رقم الجوال الأساسي': 'mobile_1',
            'رقم جوال إضافي': 'mobile_2',
            'رقم الطوارئ': 'mobile_3',
            'نظام العمل': 'work_system',
            'معرف الوردية': 'shift_id',
            'قيمة التأمينات': 'insurance_deduction',
            'البدلات': 'allowances',
            'تاريخ بداية التأمين': 'insurance_start_date',
            'تاريخ نهاية التأمين': 'insurance_end_date',
            'ملاحظات': 'notes'
        }, inplace=True)
        
        # Check for required columns
        required_columns = ['fingerprint_id', 'full_name', 'employee_type']
        missing_columns = [col for col in required_columns if col not in df.columns]
        if missing_columns:
            return jsonify({'message': f'Missing required columns: {", ".join(missing_columns)}'}), 400
        
        # Print columns for debugging
        print("DataFrame columns:", df.columns.tolist())
        
        # Fill missing values based on data type
        numeric_cols = ['salary', 'advancePercentage', 'insurance_deduction', 'allowances']
        df[numeric_cols] = df[numeric_cols].fillna(0)
        nullable_int_cols = ['fingerprint_id', 'shift_id']
        df[nullable_int_cols] = df[nullable_int_cols].fillna(pd.NA).astype('Int64')

        # معالجة التواريخ بشكل آمن
        datetime_cols = ['date_of_birth', 'insurance_start_date', 'insurance_end_date']
        for col in datetime_cols:
            if col in df.columns:
                # تحويل التواريخ وتنظيف القيم غير الصالحة
                df[col] = pd.to_datetime(df[col], errors='coerce')
                
        string_cols = [
            'full_name', 'employee_type', 'job_title_name', 'profession_name',
            'certificates', 'place_of_birth', 'national_id', 'id_card_number',
            'contract_type', 'residence', 'mobile_1', 'mobile_2', 'mobile_3',
            'work_system', 'notes'
        ]
        df[string_cols] = df[string_cols].fillna('')

        # Print data after filling NaN
        print("DataFrame after filling NaN:", df.head())
        
        # Ensure numeric columns are properly converted
        df['fingerprint_id'] = pd.to_numeric(df['fingerprint_id'], errors='coerce').fillna(pd.NA).astype('Int64')
        df['salary'] = pd.to_numeric(df['salary'], errors='coerce').fillna(0)
        df['advancePercentage'] = pd.to_numeric(df['advancePercentage'], errors='coerce').fillna(0)
        df['shift_id'] = pd.to_numeric(df['shift_id'], errors='coerce').fillna(pd.NA).astype('Int64')
        df['insurance_deduction'] = pd.to_numeric(df['insurance_deduction'], errors='coerce').fillna(0)
        df['allowances'] = pd.to_numeric(df['allowances'], errors='coerce').fillna(0)
        
        # دالة مساعدة لمعالجة التواريخ
        def safe_date_convert(date_value):
            """تحويل آمن للتواريخ - إرجاع None للقيم غير الصالحة"""
            if pd.isna(date_value) or date_value is pd.NaT:
                return None
            try:
                if hasattr(date_value, 'date'):
                    return date_value.date()
                else:
                    return date_value
            except:
                return None
        
        # Convert to list of dictionaries
        employees_data = df.to_dict(orient='records')
        
        # ======================= جمع جميع المراجع المطلوبة مسبقاً =======================
        
        # جمع جميع job_titles وprofessions وshift_ids المطلوبة
        all_job_titles = set()
        all_professions = set()
        all_shift_ids = set()
        
        for data in employees_data:
            job_title = str(data.get('job_title_name', '')).strip()
            if job_title:
                all_job_titles.add(job_title)
            
            profession = str(data.get('profession_name', '')).strip()
            if profession:
                all_professions.add(profession)
            
            shift_id = data.get('shift_id')
            if pd.notna(shift_id) and shift_id not in ['', None]:
                try:
                    shift_id = int(float(shift_id))
                    if shift_id > 0:  # تجاهل الـ shift_id السالبة أو الصفر
                        all_shift_ids.add(shift_id)
                except (ValueError, TypeError):
                    pass
        
        print(f"Found job titles to process: {all_job_titles}")
        print(f"Found professions to process: {all_professions}")
        print(f"Found shift IDs to validate: {all_shift_ids}")
        
        # ======================= التحقق من صحة shift_ids =======================
        
        valid_shift_ids = set()
        if all_shift_ids:
            try:
                from app.models.shift import Shift  # استبدل بالمسار الصحيح لـ Shift model
                existing_shifts = Shift.query.filter(Shift.id.in_(all_shift_ids)).all()
                valid_shift_ids = {shift.id for shift in existing_shifts}
                
                invalid_shift_ids = all_shift_ids - valid_shift_ids
                if invalid_shift_ids:
                    print(f"WARNING: Invalid shift IDs found: {invalid_shift_ids}")
                    print(f"Valid shift IDs: {valid_shift_ids}")
                    
            except ImportError:
                print("Shift model not found - shift_id validation skipped")
                # إذا لم يوجد Shift model، اعتبر جميع shift_ids غير صالحة
                valid_shift_ids = set()
        
        # ======================= إنشاء أو جلب job_titles وprofessions =======================
        
        job_title_cache = {}
        profession_cache = {}
        
        # معالجة job_titles
        for job_title_name in all_job_titles:
            job_title_obj = JobTitle.query.filter_by(title_name=job_title_name).first()
            if not job_title_obj:
                job_title_obj = JobTitle(title_name=job_title_name)
                db.session.add(job_title_obj)
                db.session.flush()
            job_title_cache[job_title_name] = job_title_obj
        
        # معالجة professions (hourly_rate و daily_rate إلزاميان في DB)
        for profession_name in all_professions:
            profession_obj = Profession.query.filter_by(name=profession_name).first()
            if not profession_obj:
                # استخدم أسعار أول موظف يحمل هذه المهنة إن وُجدت، وإلا 0
                sample = next(
                    (d for d in employees_data if d.get('profession') == profession_name),
                    {}
                )
                hourly = sample.get('hourly_rate')
                daily = sample.get('daily_rate')
                try:
                    hourly = float(hourly) if hourly not in (None, '') else 0
                except (TypeError, ValueError):
                    hourly = 0
                try:
                    daily = float(daily) if daily not in (None, '') else 0
                except (TypeError, ValueError):
                    daily = 0
                profession_obj = Profession(
                    name=profession_name,
                    hourly_rate=hourly,
                    daily_rate=daily,
                )
                db.session.add(profession_obj)
                db.session.flush()
            profession_cache[profession_name] = profession_obj
        
        print(f"Job title cache: {len(job_title_cache)} items")
        print(f"Profession cache: {len(profession_cache)} items")
        
        # ======================= معالجة كل سجل على حدة =======================
        
        processed_employees = []
        for data in employees_data:
            # معالجة التواريخ
            birth_date = safe_date_convert(data.get('date_of_birth'))
            insurance_start = safe_date_convert(data.get('insurance_start_date'))
            insurance_end = safe_date_convert(data.get('insurance_end_date'))
            
            # التحقق من صحة تواريخ التأمين
            if insurance_start and insurance_end:
                if insurance_start >= insurance_end:
                    print(f"تحذير: تواريخ تأمين غير صالحة للموظف {data.get('full_name', 'Unknown')}")
                    insurance_start = None
                    insurance_end = None
            elif insurance_start and not insurance_end:
                insurance_start = None
            elif insurance_end and not insurance_start:
                insurance_end = None
            
            processed_data = data.copy()
            processed_data['date_of_birth'] = birth_date
            processed_data['insurance_start_date'] = insurance_start
            processed_data['insurance_end_date'] = insurance_end
            
            processed_employees.append(processed_data)
        
        # ======================= إدراج البيانات =======================
        
        successful_imports = 0
        failed_imports = []
        
        for i, data in enumerate(processed_employees):
            try:
                # معالجة القيم الرقمية بشكل آمن
                def safe_int_convert(value):
                    if pd.isna(value) or value is None or value == '':
                        return None
                    try:
                        return int(float(value))
                    except (ValueError, TypeError):
                        return None
                
                def safe_float_convert(value, default=0.0):
                    if pd.isna(value) or value is None or value == '':
                        return default
                    try:
                        return float(value)
                    except (ValueError, TypeError):
                        return default
                
                # معالجة القيم
                fingerprint_id = safe_int_convert(data.get('fingerprint_id'))
                salary = safe_float_convert(data.get('salary'), 0)
                advance_percentage = safe_float_convert(data.get('advancePercentage'))
                insurance_deduction = safe_float_convert(data.get('insurance_deduction'), 0)
                allowances = safe_float_convert(data.get('allowances'), 0)
                
                # معالجة shift_id مع التحقق من الصحة
                shift_id = safe_int_convert(data.get('shift_id'))
                if shift_id and shift_id not in valid_shift_ids:
                    print(f"Row {i+1}: Invalid shift_id {shift_id}, setting to None")
                    shift_id = None
                
                # التحقق من القيم المطلوبة
                if not fingerprint_id:
                    failed_imports.append(f"Row {i+1}: Missing or invalid fingerprint_id")
                    continue
                
                full_name = str(data.get('full_name', '')).strip()
                if not full_name:
                    failed_imports.append(f"Row {i+1}: Missing full_name")
                    continue
                
                employee_type = str(data.get('employee_type', '')).strip()
                if not employee_type:
                    failed_imports.append(f"Row {i+1}: Missing employee_type")
                    continue
                
                # التحقق من وجود fingerprint_id مسبقاً
                existing_employee = Employee.query.filter_by(fingerprint_id=fingerprint_id).first()
                if existing_employee:
                    failed_imports.append(f"Row {i+1}: Fingerprint ID {fingerprint_id} already exists")
                    continue
                
                # الحصول على job_title وprofession من الـ cache
                job_title_name = str(data.get('job_title_name', '')).strip()
                job_title_obj = job_title_cache.get(job_title_name) if job_title_name else None
                
                profession_name = str(data.get('profession_name', '')).strip()
                profession_obj = profession_cache.get(profession_name) if profession_name else None
                
                # Create Employee object
                employee = Employee(
                    fingerprint_id=fingerprint_id,
                    employee_code=_clean_optional_code(data.get('employee_code')),
                    advance_number=_clean_optional_code(data.get('advance_number')),
                    full_name=full_name,
                    employee_type=employee_type,
                    position=job_title_obj.id if job_title_obj else None,
                    profession_id=profession_obj.id if profession_obj else None,
                    salary=salary,
                    advancePercentage=advance_percentage,
                    work_system=str(data.get('work_system', '')).strip() or None,
                    date_of_birth=data.get('date_of_birth'),
                    place_of_birth=str(data.get('place_of_birth', '')).strip() or None,
                    national_id=str(data.get('national_id', '')).strip() or None,
                    id_card_number=str(data.get('id_card_number', '')).strip() or None,
                    residence=str(data.get('residence', '')).strip() or None,
                    mobile_1=str(data.get('mobile_1', '')).strip() or None,
                    mobile_2=str(data.get('mobile_2', '')).strip() or None,
                    mobile_3=str(data.get('mobile_3', '')).strip() or None,
                    shift_id=shift_id,  # سيكون None إذا كان غير صالح
                    insurance_deduction=insurance_deduction,
                    allowances=allowances,
                    insurance_start_date=data.get('insurance_start_date'),
                    insurance_end_date=data.get('insurance_end_date'),
                    notes=str(data.get('notes', '')).strip() or None,
                    certificates=str(data.get('certificates', '')).strip() or None
                )
                
                db.session.add(employee)
                successful_imports += 1
                
            except Exception as e:
                failed_imports.append(f"Row {i+1}: {str(e)}")
                print(f"Error processing row {i+1}: {str(e)}")
                continue
        
        # Commit changes
        db.session.commit()
        
        response_message = f'Import completed: {successful_imports} employees imported successfully'
        if failed_imports:
            response_message += f', {len(failed_imports)} failed'
        
        return jsonify({
            'message': response_message,
            'successful': successful_imports,
            'failed': len(failed_imports),
            'errors': failed_imports[:10],  # عرض أول 10 أخطاء فقط
            'validation_info': {
                'total_shift_ids_found': len(all_shift_ids),
                'valid_shift_ids': list(valid_shift_ids),
                'invalid_shift_ids': list(all_shift_ids - valid_shift_ids) if all_shift_ids else [],
                'job_titles_created': len(job_title_cache),
                'professions_created': len(profession_cache)
            }
        }), 201
    
    except Exception as e:
        # Rollback changes on error
        db.session.rollback()
        print(f"Full error: {str(e)}")
        return jsonify({'message': 'Error importing employees', 'error': str(e)}), 500
    
@employee_bp.route('/api/employees', methods=['POST'])
@token_required
def create_employee(user_id):
    user = user_id
    if not user.is_super_admin() and user.user_type not in _MANAGER_TYPES:
        return jsonify({'message': 'ليس لديك صلاحية إضافة موظفين'}), 403

    # الحصول على بيانات الموظف
    if request.is_json:
        data = dict(request.get_json() or {})
        certificate_file = None
        photo_file = None
    else:
        data = request.form.to_dict()
        certificate_file = request.files.get('certificates')
        photo_file = request.files.get('photo')

    # المدير: الموظف الجديد يجب أن يكون ضمن فرعه/قسمه (افتراضياً الأول)
    if not user.is_super_admin():
        scope_branches, scope_departments = _manager_scope_ids(user)
        if scope_branches:
            try:
                req_branch = int(data.get('branch_id') or 0)
            except (ValueError, TypeError):
                req_branch = 0
            if req_branch and req_branch not in scope_branches:
                return jsonify({'message': 'الفرع خارج نطاق صلاحياتك'}), 403
            data['branch_id'] = req_branch or scope_branches[0]
        elif scope_departments:
            try:
                req_dept = int(data.get('department_id') or 0)
            except (ValueError, TypeError):
                req_dept = 0
            if req_dept and req_dept not in scope_departments:
                return jsonify({'message': 'القسم خارج نطاق صلاحياتك'}), 403
            data['department_id'] = req_dept or scope_departments[0]
        else:
            return jsonify({'message': 'لا يوجد فرع أو قسم مرتبط بحسابك'}), 403
    
    # Validate required fields (adjust based on frontend inputs)
    required_fields = ['full_name', 'employee_type', 'work_system']
    missing_fields = [field for field in required_fields if field not in data or not data[field]]
    if missing_fields:
        return jsonify({'message': f'Missing fields: {", ".join(missing_fields)}'}), 400    
    
    # Additional validation based on employee type
    if data['employee_type'] == 'permanent' and 'position' not in data:
        return jsonify({'message': 'Position is required for permanent employees'}), 400
    elif data['employee_type'] == 'temporary' and 'profession' not in data:
        return jsonify({'message': 'Profession is required for temporary employees'}), 400
    
    # معالجة ملف الشهادة إذا تم تقديمه
    certificate_path = None
    if certificate_file and certificate_file.filename != '' and allowed_file(certificate_file.filename):
        filename = secure_filename(certificate_file.filename)
        fingerprint_prefix = data.get('fingerprint_id') or 'no_fp'
        unique_filename = f"{fingerprint_prefix}_{filename}"
        
        certificates_folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'certificates')
        if not os.path.exists(certificates_folder):
            os.makedirs(certificates_folder)
        
        file_path = os.path.join(certificates_folder, unique_filename)
        certificate_file.save(file_path)
        certificate_path = f"/uploads/certificates/{unique_filename}"

    try:
        # دالة مساعدة لمعالجة التواريخ
        def process_date(date_value):
            if not date_value or date_value == 'null' or date_value == '' or str(date_value).lower() == 'nat':
                return None
            try:
                if isinstance(date_value, str):
                    from datetime import datetime
                    date_formats = ['%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%Y-%m-%d %H:%M:%S']
                    for fmt in date_formats:
                        try:
                            return datetime.strptime(date_value, fmt).date()
                        except ValueError:
                            continue
                    return None
                elif hasattr(date_value, 'date'):
                    return date_value.date() if hasattr(date_value, 'date') else date_value
                else:
                    return None
            except:
                return None

        birth_date_value = process_date(data.get('birth_date'))
        joining_date_value = process_date(data.get('date_of_joining'))
        insurance_start_date_value = process_date(data.get('insurance_start_date'))
        insurance_end_date_value = process_date(data.get('insurance_end_date'))

        # التحقق من صحة تواريخ التأمين
        if insurance_start_date_value and insurance_end_date_value:
            if insurance_start_date_value > insurance_end_date_value:
                return jsonify({'message': 'تاريخ بداية التأمين يجب أن يكون قبل تاريخ النهاية'}), 400

        # تحويل البيانات الإضافية للفرع والقسم
        branch_id = None
        if 'branch_id' in data and data['branch_id'] and data['branch_id'] != 'null' and str(data['branch_id']).strip():
            try:
                branch_id = int(data['branch_id'])
            except (ValueError, TypeError):
                branch_id = None
            
        department_id = None
        if 'department_id' in data and data['department_id'] and data['department_id'] != 'null' and str(data['department_id']).strip():
            try:
                department_id = int(data['department_id'])
            except (ValueError, TypeError):
                department_id = None
        
        # التحقق من مدى صلاحية الفرع والقسم
        if branch_id:
            branch = Branch.query.get(branch_id)
            if not branch:
                return jsonify({'message': 'الفرع غير موجود'}), 400
        
        if department_id:
            department = Department.query.get(department_id)
            if not department:
                return jsonify({'message': 'القسم غير موجود'}), 400
            
            if branch_id:
                branch_dept_rel = BranchDepartment.query.filter_by(
                    branch_id=branch_id, department_id=department_id
                ).first()
                if not branch_dept_rel:
                    return jsonify({'message': 'القسم غير متوفر في الفرع المحدد'}), 400
        
        # معالجة القيم الرقمية
        def process_numeric(value, default=0):
            # لا نستخدم `not value` حتى لا تتحول 0 إلى القيمة الافتراضية
            if value is None or value == 'null' or value == '':
                return default
            try:
                return float(value)
            except (ValueError, TypeError):
                return default

        def process_integer(value, default=None):
            if value is None or value == 'null' or value == '':
                return default
            try:
                return int(value)
            except (ValueError, TypeError):
                return default

        salary_value = process_numeric(data.get('salary'), 0)
        advance_percentage = process_numeric(data.get('advancePercentage'))
        insurance_deduction = process_numeric(data.get('insurance_deduction'), 0)
        allowances = process_numeric(data.get('allowances'), 0)

        try:
            limit_fields = normalize_limit_fields_from_data(data)
        except ValueError as e:
            return jsonify({'message': str(e)}), 400
        
        # معالجة الحقول الجديدة — 0 مسموح (يعني بدون أجر إضافي)
        overtime_multiplier = process_numeric(data.get('overtime_multiplier'), 1.5)
        if overtime_multiplier is not None and overtime_multiplier < 0:
            overtime_multiplier = 1.5
        daily_rate = process_numeric(data.get('daily_rate'), None) if data.get('daily_rate') else None
        hourly_rate = process_numeric(data.get('hourly_rate'), None) if data.get('hourly_rate') else None
        
        shift_id = process_integer(data.get('shift_id'))
        profession_id = process_integer(data.get('profession')) if data['employee_type'] == 'temporary' else None

        currency_code, currency_error = _parse_currency(data)
        if currency_error:
            return jsonify({'message': currency_error}), 400

        employee = Employee(
            fingerprint_id=(data.get('fingerprint_id') or None),
            employee_code=_clean_optional_code(data.get('employee_code')),
            advance_number=_clean_optional_code(data.get('advance_number')),
            full_name=data['full_name'],
            employee_type=data['employee_type'],
            position=data.get('position') if data['employee_type'] == 'permanent' else None,
            profession_id=profession_id,
            salary=salary_value,
            currency=currency_code,
            advancePercentage=limit_fields.get('advancePercentage', advance_percentage),
            advance_limit_mode=limit_fields.get('advance_limit_mode', 'percentage'),
            advance_fixed_limit=limit_fields.get('advance_fixed_limit'),
            advance_limit_period=limit_fields.get('advance_limit_period', 'monthly'),
            work_system=data['work_system'],
            date_of_birth=birth_date_value,
            date_of_joining=joining_date_value,
            certificates=certificate_path,
            place_of_birth=data.get('birth_place'),
            id_card_number=data.get('id_number'),
            national_id=data.get('national_id'),
            residence=data.get('residence'),
            mobile_1=data.get('phone1'),
            mobile_2=data.get('phone2'),
            mobile_3=data.get('phone3'),
            worker_agreement=data.get('agreement'),
            notes=data.get('notes'),
            shift_id=shift_id,
            insurance_deduction=insurance_deduction,
            allowances=allowances,
            insurance_start_date=insurance_start_date_value,
            insurance_end_date=insurance_end_date_value,
            branch_id=branch_id,
            department_id=department_id,
            # الحقول الجديدة
            overtime_multiplier=overtime_multiplier,
            daily_rate=daily_rate,
            hourly_rate=hourly_rate,
        )
        
        # إذا لم يتم تحديد سعر اليوم أو الساعة، احسبهما تلقائياً
        if not daily_rate or not hourly_rate:
            if employee.auto_calculate_rates():
                # تم الحساب التلقائي بنجاح
                pass
        
        db.session.add(employee)
        db.session.flush()

        # إنشاء حساب مستخدم إذا أُضيف الموظف معيّناً في فرع/قسم
        new_user = ensure_employee_user_account(employee)
        db.session.commit()

        # حفظ صورة الموظف (إن أُرسلت) كمرفق label=employee_photo
        photo_attachment = _save_employee_photo(employee, photo_file)

        return jsonify({'message': 'Employee created', 'employee': {
            'id': employee.id,
            'employee_code': employee.employee_code,
            'advance_number': employee.advance_number,
            'full_name': employee.full_name,
            'position': employee.position,
            'currency': currency_service.employee_currency(employee),
            'certificates': employee.certificates,
            'branch_id': employee.branch_id,
            'department_id': employee.department_id,
            'overtime_multiplier': float(employee.overtime_multiplier) if employee.overtime_multiplier is not None else 1.5,
            'daily_rate': float(employee.daily_rate) if employee.daily_rate else None,
            'hourly_rate': float(employee.hourly_rate) if employee.hourly_rate else None,
            'photo_attachment_id': photo_attachment.id if photo_attachment else None,
            'username': new_user.username if new_user else None,
        }}), 201

    except Exception as e:
        db.session.rollback()
        print(f"Error creating employee: {str(e)}")
        print(f"Received data: {data}")     
        return jsonify({'message': 'Error creating employee', 'error': str(e)}), 500


@employee_bp.route('/api/employees', methods=['GET'])
@token_required
def get_all_employees(user):

    user = user.query.get(user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    # هذه الشاشة هي الوحيدة التي تعرض جميع الموظفين (حتى غير المفعلين) لإدارتهم
    include_inactive = request.args.get('include_inactive', 'true').lower() != 'false'
    accessible_employees = user.get_accessible_employees(include_inactive=include_inactive)
    result = []

    # خريطة: معرّف الموظف -> معرّف أحدث صورة (مرفق label=employee_photo)
    # تُبنى باستعلام واحد لتفادي N+1
    emp_ids = [emp.id for emp in accessible_employees]
    photo_id_by_emp = {}
    if emp_ids:
        photo_rows = (
            EmployeeAttachment.query
            .filter(
                EmployeeAttachment.employee_id.in_(emp_ids),
                EmployeeAttachment.label == EMPLOYEE_PHOTO_LABEL,
            )
            .order_by(EmployeeAttachment.employee_id, EmployeeAttachment.created_at.desc(), EmployeeAttachment.id.desc())
            .all()
        )
        for att in photo_rows:
            # أول صف لكل موظف هو الأحدث بفضل الترتيب أعلاه
            if att.employee_id not in photo_id_by_emp:
                photo_id_by_emp[att.employee_id] = att.id

    for emp in accessible_employees:
        branch_name = emp.branch.name if emp.branch else None
        department_name = emp.department.name if emp.department else None

        # الحصول على المسمى الوظيفي
        job_title_name = None
        if emp.position:
            from app.models.job_title import JobTitle
            job_title = JobTitle.query.get(emp.position)
            if job_title:
                job_title_name = job_title.title_name

        # الحصول على المهنة
        profession_name = None
        if emp.profession_id:
            from app.models.profession import Profession
            profession = Profession.query.get(emp.profession_id)
            if profession:
                profession_name = profession.name

        management = _employee_management_payload(emp)

        result.append({
            'id': emp.id,
            'fingerprint_id': emp.fingerprint_id,
            'employee_code': emp.employee_code,
            'advance_number': emp.advance_number,
            'full_name': emp.full_name,
            'employee_type': emp.employee_type,
            'position': job_title_name,
            'profession': profession_name,
            'salary': float(emp.salary) if emp.salary else 0,
            'currency': currency_service.employee_currency(emp),
            'allowances': float(emp.allowances) if emp.allowances else 0,
            'insurance_deduction': float(emp.insurance_deduction) if emp.insurance_deduction else 0,
            'insurance_start_date': emp.insurance_start_date.isoformat() if emp.insurance_start_date else None,
            'insurance_end_date': emp.insurance_end_date.isoformat() if emp.insurance_end_date else None,
            **_advance_limit_payload(emp),
            'work_system': emp.work_system,
            'certificates': emp.certificates,
            'date_of_birth': emp.date_of_birth.isoformat() if emp.date_of_birth else None,
            'place_of_birth': emp.place_of_birth,
            'date_of_joining': emp.date_of_joining.isoformat() if emp.date_of_joining else None,
            'id_card_number': emp.id_card_number,
            'national_id': emp.national_id,
            'residence': emp.residence,
            'mobile_1': emp.mobile_1,
            'mobile_2': emp.mobile_2,
            'mobile_3': emp.mobile_3,
            'shift_id': emp.shift_id,
            'worker_agreement': emp.worker_agreement,
            'notes': emp.notes,
            'created_at': emp.created_at.isoformat(),
            'updated_at': emp.updated_at.isoformat(),
            'branch_id': emp.branch_id,
            'branch_name': branch_name,
            'department_id': emp.department_id,
            'department_name': department_name,
            'is_department_head': management['is_department_head'],
            'is_branch_head': management['is_branch_head'],
            'managed_departments': management['managed_departments'],
            'managed_branches': management['managed_branches'],
            'user_type': management['user_type'],
            # الحقول الجديدة
            'overtime_multiplier': float(emp.overtime_multiplier) if emp.overtime_multiplier is not None else 1.5,
            'daily_rate': float(emp.daily_rate) if emp.daily_rate else None,
            'hourly_rate': float(emp.hourly_rate) if emp.hourly_rate else None,
            'is_active': bool(emp.is_active),
            'deactivated_at': emp.deactivated_at.isoformat() if emp.deactivated_at else None,
            # معرّف أحدث صورة للموظف (الواجهة تجلبها عبر GET /api/attachments/{id}/download)
            'photo_attachment_id': photo_id_by_emp.get(emp.id),
        })

    return jsonify(result), 200



# Get All EmployeesList
@employee_bp.route('/api/employees/list', methods=['GET'])
@token_required
def get_list_employees(user):
    from app.models.user import User

    # جلب بيانات المستخدم
    user = User.query.get(user.id)
    if not user:
        return jsonify({'message': 'المستخدم غير موجود'}), 404

    # نفس منطق الصلاحيات في كل التطبيق (فروع/أقسام متعددة + الحقول القديمة)
    employees = [e for e in user.get_accessible_employees() if e is not None]

    return jsonify([
        {
            'id': emp.id,
            'full_name': emp.full_name,
        } for emp in employees
    ]), 200



# Get Employee by ID
@employee_bp.route('/api/employees/<int:id>', methods=['GET'])
@token_required
def get_employee(user, id):
    employee = Employee.query.get(id)

    if not employee:
        return jsonify({'message': 'Employee not found'}), 404
    if not user.can_view_employee(employee):
        return jsonify({'message': 'ليس لديك صلاحية الوصول لهذا الموظف'}), 403

    branch_name = None
    if employee.branch_id:
        branch = Branch.query.get(employee.branch_id)
        if branch:
            branch_name = branch.name
    
    department_name = None
    if employee.department_id:
        department = Department.query.get(employee.department_id)
        if department:
            department_name = department.name

    return jsonify({
        'id': employee.id,
        'fingerprint_id': employee.fingerprint_id,
        'employee_code': employee.employee_code,
        'advance_number': employee.advance_number,
        'full_name': employee.full_name,
        'position': employee.job_title.title_name if employee.job_title else None,
        'salary': float(employee.salary),
        'currency': currency_service.employee_currency(employee),
        'allowances': float(employee.allowances) if employee.allowances else 0,
        'insurance_deduction': float(employee.insurance_deduction) if employee.insurance_deduction else 0,
        **_advance_limit_payload(employee),
        'work_system': employee.work_system,
        'certificates': employee.certificates,
        'date_of_birth': employee.date_of_birth.isoformat() if employee.date_of_birth else None,
        'place_of_birth': employee.place_of_birth,
        'id_card_number': employee.id_card_number,
        'national_id': employee.national_id,
        'residence': employee.residence,
        'mobile_1': employee.mobile_1,
        'mobile_2': employee.mobile_2,
        'mobile_3': employee.mobile_3,
        'worker_agreement': employee.worker_agreement,
        'notes': employee.notes,
        'shift_id': employee.shift_id,
        'profession_id': employee.profession_id,
        'date_of_joining': employee.date_of_joining.isoformat() if employee.date_of_joining else None,
        'created_at': employee.created_at.isoformat(),
        'updated_at': employee.updated_at.isoformat(),
        'branch_id': employee.branch_id,
        'branch_name': branch_name,
        'department_id': employee.department_id,
        'department_name': department_name,
        **{
            k: v for k, v in _employee_management_payload(employee).items()
            if k in (
                'managed_departments',
                'managed_branches',
                'user_type',
                'is_department_head',
                'is_branch_head',
                'is_department_deputy',
                'is_branch_deputy',
            )
        },
        # الحقول الجديدة
        'overtime_multiplier': float(employee.overtime_multiplier) if employee.overtime_multiplier is not None else 1.5,
        'daily_rate': float(employee.daily_rate) if employee.daily_rate else None,
        'hourly_rate': float(employee.hourly_rate) if employee.hourly_rate else None,
        'is_active': bool(employee.is_active),
        'deactivated_at': employee.deactivated_at.isoformat() if employee.deactivated_at else None,
        'salary_components': [c.to_dict() for c in employee.salary_components.all()],
        'custom_dates': [d.to_dict() for d in employee.custom_dates.all()],
        'attachments': [a.to_dict() for a in employee.attachments.all()],
        # معرّف أحدث صورة للموظف (label=employee_photo) لتسهيل عرضها في صفحة التفاصيل
        'photo_attachment_id': (
            EmployeeAttachment.query
            .filter_by(employee_id=employee.id, label=EMPLOYEE_PHOTO_LABEL)
            .order_by(EmployeeAttachment.created_at.desc(), EmployeeAttachment.id.desc())
            .with_entities(EmployeeAttachment.id)
            .limit(1)
            .scalar()
        ),
    }), 200


# Update Employee
# تحديث دالة update_employee في الباك إند

@employee_bp.route('/api/employees/<int:id>', methods=['PUT'])
@token_required
def update_employee(user_id, id):
    employee = Employee.query.get(id)
    
    if not employee:
        return jsonify({'message': 'Employee not found'}), 404

    if not _can_manage_employee(user_id, employee):
        return jsonify({'message': 'ليس لديك صلاحية تعديل هذا الموظف'}), 403

    data = request.get_json()

    try:
        # دالة مساعدة لمعالجة التواريخ
        def process_date(date_value):
            if not date_value or date_value == 'null' or date_value == '':
                return None
            try:
                if isinstance(date_value, str):
                    from datetime import datetime
                    date_formats = ['%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y']
                    for fmt in date_formats:
                        try:
                            return datetime.strptime(date_value, fmt).date()
                        except ValueError:
                            continue
                    return None
                return date_value
            except:
                return None

        # دالة مساعدة لمعالجة الأرقام
        def process_numeric(value, default=None):
            if value is None or value == '' or value == 'null':
                return default
            try:
                return float(value)
            except (ValueError, TypeError):
                return default

        def process_integer(value, default=None):
            if value is None or value == '' or value == 'null':
                return default
            try:
                return int(value)
            except (ValueError, TypeError):
                return default

        # تحديث الحقول الأساسية
        if 'fingerprint_id' in data:
            employee.fingerprint_id = data['fingerprint_id']

        if 'employee_code' in data:
            employee.employee_code = _clean_optional_code(data['employee_code'])

        if 'advance_number' in data:
            employee.advance_number = _clean_optional_code(data['advance_number'])

        if 'currency' in data:
            new_currency, currency_error = _parse_currency(data)
            if currency_error:
                return jsonify({'message': currency_error}), 400
            if (new_currency or currency_service.default_currency()) != currency_service.employee_currency(employee):
                if _has_financial_records(employee):
                    return jsonify({'message': 'لا يمكن تغيير عملة موظف له سلف أو مكافآت أو جزاءات أو بدلات مسجلة: '
                                               'المبالغ المسجلة ستُقرأ بالعملة الجديدة خطأً'}), 409
            employee.currency = new_currency

        if 'full_name' in data:
            employee.full_name = data['full_name']
        
        if 'employee_type' in data:
            employee.employee_type = data['employee_type']
        
        if 'position' in data:
            employee.position = data['position']
        
        if 'mobile_1' in data:
            employee.mobile_1 = data['mobile_1']
        
        if 'national_id' in data:
            employee.national_id = data['national_id']
        
        if 'residence' in data:
            employee.residence = data['residence']
        
        # إعدادات حد السلفة (نسبة/ثابت + فترة) — لجميع أنواع الموظفين
        try:
            limit_fields = normalize_limit_fields_from_data(data)
        except ValueError as e:
            return jsonify({'message': str(e)}), 400
        if 'advancePercentage' in limit_fields:
            employee.advancePercentage = limit_fields['advancePercentage']
        if 'advance_limit_mode' in limit_fields:
            employee.advance_limit_mode = limit_fields['advance_limit_mode']
        if 'advance_fixed_limit' in limit_fields:
            employee.advance_fixed_limit = limit_fields['advance_fixed_limit']
        if 'advance_limit_period' in limit_fields:
            employee.advance_limit_period = limit_fields['advance_limit_period']

        # معالجة الحقول المالية للموظفين الدائمين
        if employee.employee_type == 'permanent':
            if 'salary' in data:
                employee.salary = process_numeric(data['salary'], 0)
            
            if 'allowances' in data:
                employee.allowances = process_numeric(data['allowances'], 0)
            
            # معالجة الحقول الجديدة للإضافي — 0 مسموح (بدون أجر إضافي)
            if 'overtime_multiplier' in data:
                ot = process_numeric(data['overtime_multiplier'], 1.5)
                employee.overtime_multiplier = 1.5 if ot is not None and ot < 0 else ot
            
            if 'daily_rate' in data:
                employee.daily_rate = process_numeric(data['daily_rate'])
            
            if 'hourly_rate' in data:
                employee.hourly_rate = process_numeric(data['hourly_rate'])
            
            # معالجة التواريخ
            if 'date_of_birth' in data:
                employee.date_of_birth = process_date(data['date_of_birth'])
            
            if 'place_of_birth' in data:
                employee.place_of_birth = data['place_of_birth']

        # معالجة نظام العمل والوردية
        if 'work_system' in data:
            employee.work_system = data['work_system']
            
            # إذا كان نظام العمل وردية، تحديث الوردية
            if data['work_system'] == 'shift' and 'shift' in data:
                employee.shift_id = process_integer(data['shift'])
            elif data['work_system'] != 'shift':
                # إذا تم تغيير نظام العمل من وردية إلى شيء آخر، إزالة الوردية
                employee.shift_id = None

        # حساب تلقائي للمعدلات إذا لم يتم تحديدها
        if employee.employee_type == 'permanent' and employee.salary:
            # حساب سعر اليوم إذا لم يتم تحديده
            if not employee.daily_rate:
                employee.daily_rate = round(employee.salary / 30, 2)
            
            # حساب سعر الساعة إذا لم يتم تحديده
            if not employee.hourly_rate and employee.daily_rate:
                employee.hourly_rate = round(employee.daily_rate / 8, 2)

        db.session.commit()

        # إرجاع البيانات المحدثة
        return jsonify({
            'message': 'Employee updated successfully',
            'employee': {
                'id': employee.id,
                'fingerprint_id': employee.fingerprint_id,
                'employee_code': employee.employee_code,
                'advance_number': employee.advance_number,
                'full_name': employee.full_name,
                'employee_type': employee.employee_type,
                'position': employee.position,
                'salary': float(employee.salary) if employee.salary else 0,
                'currency': currency_service.employee_currency(employee),
                'allowances': float(employee.allowances) if employee.allowances else 0,
                **_advance_limit_payload(employee),
                'overtime_multiplier': float(employee.overtime_multiplier) if employee.overtime_multiplier is not None else 1.5,
                'daily_rate': float(employee.daily_rate) if employee.daily_rate else None,
                'hourly_rate': float(employee.hourly_rate) if employee.hourly_rate else None,
                'work_system': employee.work_system,
                'shift_id': employee.shift_id,
                'mobile_1': employee.mobile_1,
                'national_id': employee.national_id,
                'residence': employee.residence,
                'date_of_birth': employee.date_of_birth.isoformat() if employee.date_of_birth else None,
                'place_of_birth': employee.place_of_birth
            }
        }), 200

    except Exception as e:
        db.session.rollback()
        print(f"Error updating employee: {str(e)}")
        return jsonify({
            'message': 'Error updating employee',
            'error': str(e)
        }), 500
    
# Delete Employee
@employee_bp.route('/api/employees/<int:emp_id>', methods=['DELETE'])
@token_required
def delete_employee(user_id, emp_id):
    employee = Employee.query.get(emp_id)
    
    if not employee:
        return jsonify({'message': 'Employee not found'}), 404

    if not _can_manage_employee(user_id, employee):
        return jsonify({'message': 'ليس لديك صلاحية حذف هذا الموظف'}), 403

    # التحقق من الارتباطات
    has_attendances = Attendance.query.filter_by(empId=emp_id).first()
    has_advances = Advance.query.filter_by(employee_id=emp_id).first()
    has_production = ProductionMonitoring.query.filter_by(employee_id=emp_id).first()
    has_monthly_attendance = MonthlyAttendance.query.filter_by(employee_id=emp_id).first()


    if has_attendances or has_advances or has_production or has_monthly_attendance:
        return jsonify({
            'status': 400,
            'message': 'لا يمكن حذف هذا الموظف بسبب وجود سجلات مرتبطة.'
        }), 200

    # # التحقق مما إذا كان الموظف رئيس قسم وإزالة العلاقة
    # if employee.is_department_head and employee.department_id:
    #     department = Department.query.get(employee.department_id)
    #     if department and department.head_id == emp_id:
    #         department.head_id = None

    # إذا لم توجد علاقات، قم بالحذف
    db.session.delete(employee)
    db.session.commit()
    return jsonify({
        'status': 200,
        'message': 'Employee deleted successfully'
    }), 200


@employee_bp.route('/api/employees/absent', methods=['GET'])
@token_required
def get_absent_employees(current_user):
    # الحصول على التاريخ الحالي أو التاريخ المحدد في الطلب
    selected_date = request.args.get('date', date.today().isoformat())  # دعم تحديد التاريخ كـ query param

    try:
        
        # الحصول على الموظفين الذين يمكن للمستخدم الوصول إليهم حسب صلاحياته
        accessible_employees = current_user.get_accessible_employees()
        accessible_employee_ids = [emp.id for emp in accessible_employees]

        if not accessible_employee_ids:
            return jsonify({
                'message': 'لا توجد موظفين يمكن الوصول إليهم لهذا المستخدم',
                'user_type': current_user.user_type,
                'accessible_count': 0
            }), 200

        # استعلام لجلب الموظفين الغائبين من الموظفين المسموح لهم فقط
        # مع استثناء الموظفين في إجازة أو عطلة
        absent_employees = db.session.query(Employee).filter(
            Employee.id.in_(accessible_employee_ids),  # فلترة حسب الصلاحيات
            ~Employee.id.in_(
                db.session.query(Attendance.empId).filter(
                    db.func.cast(Attendance.createdAt, db.Date) == selected_date
                )
            )
        ).all()

        # فلترة إضافية لاستثناء الموظفين في إجازة أو عطلة
        from app.models.holiday import Holiday
        from app.models.leave import Leave
        from datetime import datetime
        
        selected_date_obj = datetime.strptime(selected_date, '%Y-%m-%d').date()
        
        # التحقق من العطل العامة
        general_holidays = Holiday.query.filter(
            Holiday.is_active == True,
            Holiday.branch_id.is_(None),
            Holiday.department_id.is_(None),
            Holiday.date == selected_date_obj
        ).all()
        
        is_general_holiday = len(general_holidays) > 0
        
        # فلترة الموظفين الغائبين
        filtered_absent_employees = []
        
        for emp in absent_employees:
            # التحقق من الإجازات الشخصية
            personal_leave = Leave.query.filter(
                Leave.employee_id == emp.id,
                Leave.start_date <= selected_date_obj,
                Leave.end_date >= selected_date_obj,
                Leave.status == 'approved'
            ).first()
            
            # التحقق من العطل الخاصة بالفرع أو القسم
            branch_holiday = None
            department_holiday = None
            
            if emp.branch_id:
                branch_holiday = Holiday.query.filter(
                    Holiday.is_active == True,
                    Holiday.branch_id == emp.branch_id,
                    Holiday.date == selected_date_obj
                ).first()
            
            if emp.department_id:
                department_holiday = Holiday.query.filter(
                    Holiday.is_active == True,
                    Holiday.department_id == emp.department_id,
                    Holiday.date == selected_date_obj
                ).first()
            
            # إذا كان الموظف في إجازة أو عطلة، لا نعتبره غائب
            if personal_leave or is_general_holiday or branch_holiday or department_holiday:
                continue
                
            filtered_absent_employees.append(emp)

        result = [
            {
                'id': emp.id,
                'full_name': emp.full_name,
                
            }
            for emp in filtered_absent_employees
        ]

        return jsonify(result), 200
    except Exception as e:
        return jsonify({'message': 'Error fetching absent employees', 'error': str(e)}), 500


@employee_bp.route('/api/employees/by-system/<system>', methods=['GET'])
@token_required
def get_employees_by_system(user_id, system):
    try:
        # فلترة الموظفين حسب نظام العمل
        employees = Employee.query.filter(
            Employee.work_system == system
        ).order_by(Employee.full_name).all()

        if not employees:
            return jsonify([]), 200

        return jsonify([{
            'id': str(emp.id),
            'full_name': emp.full_name,
        } for emp in employees]), 200

    except Exception as e:
        return jsonify({
            'message': 'حدث خطأ أثناء جلب بيانات الموظفين',
            'error': str(e)
        }), 500
    


@employee_bp.route('/api/employees/classify_employees', methods=['GET'])
@token_required
def classify_employees(current_user):
    user = User.query.get(current_user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    # جلب جميع الموظفين الذين يمكن للمستخدم الوصول إليهم
    accessible_employees = user.get_accessible_employees()

    # بحث اختياري (ILIKE %search%) على: full_name / position / branch.name / department.name
    search = (request.args.get('search') or '').strip()
    search_lower = search.lower() if search else None

    # التصنيفات الثلاثة
    employees_with_dept_branch = []
    employees_without_dept_branch = []
    manager_employees = []

    for emp in accessible_employees:
        branch_name = emp.branch.name if emp.branch else None
        department_name = emp.department.name if emp.department else None

        # تحديد إن كان موظف مرتبطًا بقسم وفرع
        has_dept_branch = bool(emp.department_id or emp.branch_id)

        # الحصول على المسمى الوظيفي
        job_title_name = None
        if emp.position:
            from app.models.job_title import JobTitle
            job_title = JobTitle.query.get(emp.position)
            if job_title:
                job_title_name = job_title.title_name

        # الحصول على المهنة
        profession_name = None
        if emp.profession_id:
            from app.models.profession import Profession
            profession = Profession.query.get(emp.profession_id)
            if profession:
                profession_name = profession.name

        # تطبيق فلتر البحث قبل التصنيف
        if search_lower:
            haystack_parts = [
                emp.full_name or '',
                job_title_name or '',
                branch_name or '',
                department_name or '',
                emp.fingerprint_id or '',
            ]
            if not any(search_lower in (part or '').lower() for part in haystack_parts):
                continue

        # تحديد إذا كان مدير (رئيس/نائب رئيس فرع أو قسم)
        is_manager = False
        if emp.has_user_account():
            user_type = emp.user_account.user_type
            is_manager = user_type in ['branch_head', 'branch_deputy', 'department_head', 'department_deputy']

        employee_data = {
            'id': emp.id,
            'fingerprint_id': emp.fingerprint_id,
            'full_name': emp.full_name,
            'employee_type': emp.employee_type,
            'position': job_title_name,
            'profession': profession_name,
            'salary': float(emp.salary) if emp.salary else 0,
            'currency': currency_service.employee_currency(emp),
            'allowances': float(emp.allowances) if emp.allowances else 0,
            'insurance_deduction': float(emp.insurance_deduction) if emp.insurance_deduction else 0,
            'insurance_start_date': emp.insurance_start_date.isoformat() if emp.insurance_start_date else None,
            'insurance_end_date': emp.insurance_end_date.isoformat() if emp.insurance_end_date else None,
            **_advance_limit_payload(emp),
            'work_system': emp.work_system,
            'certificates': emp.certificates,
            'date_of_birth': emp.date_of_birth.isoformat() if emp.date_of_birth else None,
            'place_of_birth': emp.place_of_birth,
            'date_of_joining': emp.date_of_joining.isoformat() if emp.date_of_joining else None,
            'id_card_number': emp.id_card_number,
            'national_id': emp.national_id,
            'residence': emp.residence,
            'mobile_1': emp.mobile_1,
            'mobile_2': emp.mobile_2,
            'mobile_3': emp.mobile_3,
            'shift_id': emp.shift_id,
            'worker_agreement': emp.worker_agreement,
            'notes': emp.notes,
            'created_at': emp.created_at.isoformat(),
            'updated_at': emp.updated_at.isoformat(),
            'branch_id': emp.branch_id,
            'branch_name': branch_name,
            'department_id': emp.department_id,
            'department_name': department_name,
            'is_manager': is_manager,
        }
        if is_manager:
            management = _employee_management_payload(emp)
            employee_data.update({
                'managed_departments': management['managed_departments'],
                'managed_branches': management['managed_branches'],
                'user_type': management['user_type'],
                'is_department_head': management['is_department_head'],
                'is_branch_head': management['is_branch_head'],
            })
        else:
            employee_data.update({
                'managed_departments': [],
                'managed_branches': [],
                'user_type': None,
                'is_department_head': False,
                'is_branch_head': False,
            })

        if is_manager:
            manager_employees.append(employee_data)
        elif has_dept_branch:
            employees_with_dept_branch.append(employee_data)
        else:
            employees_without_dept_branch.append(employee_data)

    response = {
        "with_dept_branch": employees_with_dept_branch,
        "without_dept_branch": employees_without_dept_branch,
        "manager_employees": manager_employees
    }

    return jsonify(response), 200



@employee_bp.route('/api/employees/<int:emp_id>/assignment', methods=['DELETE'])
@token_required
@super_admin_required
def remove_employee_assignment(current_user, emp_id):
    """إزالة تعيين الموظف بالكامل من الفرع والقسم وحذف الحساب الإداري"""
    try:
        employee = Employee.query.get(emp_id)
        
        if not employee:
            return jsonify({'message': 'الموظف غير موجود'}), 404
        
        print(f"Removing assignment for employee: {employee.full_name}")  # للتشخيص
        
        # حفظ المعلومات القديمة للسجل
        old_branch_name = employee.branch.name if employee.branch else None
        old_department_name = employee.department.name if employee.department else None
        old_user_type = None
        had_admin_account = False
        
        # التحقق من وجود حساب إداري والتعامل معه
        if hasattr(employee, 'user_account') and employee.user_account:
            user_account = employee.user_account
            old_user_type = user_account.user_type
            
            # التحقق مما إذا كان الحساب إداري
            if user_account.user_type in ['branch_head', 'branch_deputy', 'department_head', 'department_deputy']:
                had_admin_account = True
                
                print(f"Found administrative account with type: {old_user_type}")
                
                # التحقق من أن المستخدم الحالي ليس نفس الموظف المراد إزالة منصبه
                if current_user and current_user.employee_id == emp_id:
                    return jsonify({
                        'message': 'لا يمكنك إزالة منصبك الخاص بك'
                    }), 400
                
                # التحقق من الصلاحيات - فقط السوبر أدمن أو رئيس فرع أعلى يمكنه حذف حساب إداري
                if current_user:
                    if not current_user.is_super_admin():
                        # إذا كان المستخدم الحالي رئيس فرع، يمكنه فقط حذف حسابات في نفس الفرع أو أقل
                        if current_user.is_branch_head():
                            if user_account.user_type in ['branch_head'] and current_user.branch_id != user_account.branch_id:
                                return jsonify({
                                    'message': 'ليس لديك صلاحية لإزالة منصب رئيس فرع من فرع آخر'
                                }), 403
                        else:
                            return jsonify({
                                'message': 'ليس لديك صلاحية لإزالة المناصب الإدارية'
                            }), 403
                
                # حذف السجلات المرتبطة قبل حذف الحساب الإداري
                print(f"Deleting related records for user account {user_account.id}")
                
                # حذف المعاملات المرتبطة بهذا المستخدم
                from app.models.transaction import Transaction, TransactionApproval
                
                # حذف الموافقات على المعاملات
                transaction_approvals = TransactionApproval.query.filter_by(approver_id=user_account.id).all()
                for approval in transaction_approvals:
                    db.session.delete(approval)
                print(f"Deleted {len(transaction_approvals)} transaction approvals")
                
                # حذف المعاملات التي طلبها هذا المستخدم
                user_transactions = Transaction.query.filter_by(requested_by=user_account.id).all()
                for transaction in user_transactions:
                    # حذف الموافقات المرتبطة بهذه المعاملة أولاً
                    related_approvals = TransactionApproval.query.filter_by(transaction_id=transaction.id).all()
                    for approval in related_approvals:
                        db.session.delete(approval)
                    # ثم حذف المعاملة
                    db.session.delete(transaction)
                print(f"Deleted {len(user_transactions)} transactions")
                
                # حذف أي سجلات أخرى مرتبطة بالمستخدم (يمكن إضافة المزيد حسب الحاجة)
                # مثال: الإجازات، التقارير، إلخ
                
                # حذف الحساب الإداري نهائياً
                print(f"Deleting administrative user account for employee {emp_id}")
                db.session.delete(user_account)
                
                print(f"Successfully deleted administrative account: {old_user_type}")
            
            elif user_account.user_type == 'employee':
                # إذا كان الحساب موظف عادي، فقط قم بتحديث البيانات
                user_account.branch_id = None
                user_account.department_id = None
                print(f"Updated regular employee account")
        
        # إزالة تعيين الفرع والقسم من الموظف
        employee.branch_id = None
        employee.department_id = None
        
        # تنفيذ التغييرات
        db.session.commit()
        
        print(f"Successfully removed assignment for employee {emp_id}")
        
        # رسالة مخصصة حسب ما تم حذفه
        message = 'تم إزالة تعيين الموظف بنجاح'
        if had_admin_account:
            message += ' وحذف الحساب الإداري'
        
        return jsonify({
            'message': message,
            'employee': {
                'id': employee.id,
                'full_name': employee.full_name,
                'old_branch': old_branch_name,
                'old_department': old_department_name,
                'old_user_type': old_user_type,
                'admin_account_deleted': had_admin_account,
                'branch_id': None,
                'branch_name': None,
                'department_id': None,
                'department_name': None,
                'is_department_head': False,
                'is_branch_head': False
            }
        }), 200
    
    except Exception as e:
        db.session.rollback()
        print(f"Error removing employee assignment: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'message': 'حدث خطأ أثناء إزالة تعيين الموظف',
            'error': str(e)
        }), 500
    

@employee_bp.route('/api/employees/export', methods=['GET'])
@token_required
def export_employees(user):
    """تصدير بيانات الموظفين إلى ملف Excel للتعديل"""
    try:
        from app.models.user import User
        from io import BytesIO
        from flask import send_file
        
        # جلب المستخدم الحالي
        user = User.query.get(user.id)
        if not user:
            return jsonify({'message': 'المستخدم غير موجود'}), 404
        
        # جلب الموظفين حسب صلاحيات المستخدم
        accessible_employees = user.get_accessible_employees()
        
        if not accessible_employees:
            return jsonify({'message': 'لا توجد بيانات موظفين للتصدير'}), 404
        
        # إعداد البيانات للتصدير
        export_data = []
        for emp in accessible_employees:
            # جلب اسم المسمى الوظيفي
            job_title_name = None
            if emp.position:
                job_title = JobTitle.query.get(emp.position)
                if job_title:
                    job_title_name = job_title.title_name
            
            # جلب اسم المهنة
            profession_name = None
            if emp.profession_id:
                profession = Profession.query.get(emp.profession_id)
                if profession:
                    profession_name = profession.name
            
            # جلب اسم الفرع
            branch_name = None
            if emp.branch_id:
                branch = Branch.query.get(emp.branch_id)
                if branch:
                    branch_name = branch.name
            
            # جلب اسم القسم
            department_name = None
            if emp.department_id:
                department = Department.query.get(emp.department_id)
                if department:
                    department_name = department.name
            
            export_data.append({
                'رقم البصمة': emp.fingerprint_id,
                'كود الموظف': emp.employee_code or '',
                'رقم حساب السلفة': emp.advance_number or '',
                'الاسم الكامل': emp.full_name,
                'نوع الموظف': emp.employee_type,
                'المسمى الوظيفي': job_title_name or '',
                'المهنة': profession_name or '',
                'الشهادة': emp.certificates or '',
                'الراتب الأساسي': float(emp.salary) if emp.salary else 0,
                'العملة': currency_service.employee_currency(emp),
                'نسبة السلفة': float(emp.advancePercentage) if emp.advancePercentage else 0,
                'تاريخ الميلاد': emp.date_of_birth.strftime('%Y-%m-%d') if emp.date_of_birth else '',
                'مكان الميلاد': emp.place_of_birth or '',
                'رقم الهوية الوطنية': emp.national_id or '',
                'رقم هوية إضافي': emp.id_card_number or '',
                'العنوان': emp.residence or '',
                'رقم الجوال الأساسي': emp.mobile_1 or '',
                'رقم جوال إضافي': emp.mobile_2 or '',
                'رقم الطوارئ': emp.mobile_3 or '',
                'نظام العمل': emp.work_system or '',
                'معرف الوردية': emp.shift_id if emp.shift_id else '',
                'قيمة التأمينات': float(emp.insurance_deduction) if emp.insurance_deduction else 0,
                'البدلات': float(emp.allowances) if emp.allowances else 0,
                'تاريخ بداية التأمين': emp.insurance_start_date.strftime('%Y-%m-%d') if emp.insurance_start_date else '',
                'تاريخ نهاية التأمين': emp.insurance_end_date.strftime('%Y-%m-%d') if emp.insurance_end_date else '',
                'معامل الإضافي': float(emp.overtime_multiplier) if emp.overtime_multiplier is not None else 1.5,
                'سعر اليوم': float(emp.daily_rate) if emp.daily_rate else '',
                'سعر الساعة': float(emp.hourly_rate) if emp.hourly_rate else '',
                'تاريخ التعيين': emp.date_of_joining.strftime('%Y-%m-%d') if emp.date_of_joining else '',
                'الفرع': branch_name or '',
                'القسم': department_name or '',
                'ملاحظات': emp.notes or ''
            })
        
        # إنشاء DataFrame
        df = pd.DataFrame(export_data)
        
        # إنشاء ملف Excel في الذاكرة
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name='الموظفين')
            
            # تنسيق الأعمدة
            worksheet = writer.sheets['الموظفين']
            for column in worksheet.columns:
                max_length = 0
                column = [cell for cell in column]
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column[0].column_letter].width = adjusted_width
        
        output.seek(0)
        
        # إرسال الملف للتحميل
        from datetime import datetime
        filename = f'employees_export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
        
        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename
        )
    
    except Exception as e:
        print(f"Error exporting employees: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'message': 'حدث خطأ أثناء تصدير البيانات', 'error': str(e)}), 500


# تابع استيراد التعديلات من ملف Excel محدّث
@employee_bp.route('/api/employees/import-updates', methods=['POST'])
@token_required
def import_employee_updates(user_id):
    """
    استيراد وإدارة بيانات الموظفين من ملف Excel - CRUD كامل

    الميزات:
    1. ✨ إضافة موظفين جدد: إذا كان رقم البصمة غير موجود في قاعدة البيانات
    2. 🔄 تحديث بيانات الموظفين الموجودين بناءً على ملف Excel
    3. 🗑️ حذف الموظفين غير الموجودين في ملف Excel (مع التحقق من عدم وجود سجلات مرتبطة)
    4. 🔒 حماية الحقول الحساسة:
       - رقم البصمة: لا يمكن تعديله (معرف أساسي)
       - تاريخ التعيين: محمي من التعديل
    5. 💰 حماية الحقول المالية (فقط السوبر أدمن يمكنه تعديلها):
       - الراتب الأساسي، البدلات، قيمة التأمينات، نسبة السلفة
       - معامل الإضافي، سعر اليوم، سعر الساعة
       - تاريخ بداية ونهاية التأمين
    6. 🚫 عدم حذف الموظفين الذين لديهم حسابات إدارية
    7. 🚫 عدم حذف الموظفين الذين لديهم سجلات مرتبطة (حضور، سلف، إنتاج، إلخ)

    كيفية الاستخدام:
    - لإضافة موظف جديد: أضف سطر جديد برقم بصمة غير موجود
    - لتحديث موظف: عدّل بياناته في ملف Excel
    - لحذف موظف: احذف السطر من ملف Excel تماماً
    """

    # التحقق من وجود الملف
    if 'file' not in request.files:
        return jsonify({'message': 'لم يتم إرفاق ملف'}), 400
    
    file = request.files['file']
    
    if file.filename == '':
        return jsonify({'message': 'لم يتم اختيار ملف'}), 400
    
    if not allowed_file(file.filename):
        return jsonify({'message': 'نوع الملف غير صالح. يُسمح فقط بملفات Excel'}), 400
    
    try:
        # قراءة ملف Excel
        df = pd.read_excel(file, dtype={
            'رقم البصمة': str,
            'الراتب الأساسي': float,
            'نسبة السلفة': float,
            'معرف الوردية': 'Int64',
            'قيمة التأمينات': float,
            'البدلات': float,
            'معامل الإضافي': float,
            'سعر اليوم': float,
            'سعر الساعة': float,
            'كود الموظف': str,
            'رقم حساب السلفة': str,
            'رقم السلفة': str,  # الاسم القديم للعمود
        })
        df.rename(columns={'رقم السلفة': 'رقم حساب السلفة'}, inplace=True)

        # التحقق من وجود العمود الأساسي
        if 'رقم البصمة' not in df.columns:
            return jsonify({'message': 'الملف يجب أن يحتوي على عمود "رقم البصمة"'}), 400

        # معالجة القيم الفارغة حسب نوع العمود
        # للأعمدة الرقمية Int64، نستخدم pd.NA
        int_columns = ['معرف الوردية']
        for col in int_columns:
            if col in df.columns:
                df[col] = df[col].fillna(pd.NA)

        # للأعمدة الرقمية float، نستخدم 0 أو نتركها كما هي
        float_columns = ['الراتب الأساسي', 'نسبة السلفة', 'قيمة التأمينات', 'البدلات', 'معامل الإضافي', 'سعر اليوم', 'سعر الساعة']
        for col in float_columns:
            if col in df.columns:
                df[col] = df[col].fillna(0)

        # للأعمدة النصية والتواريخ، نستخدم ''
        text_date_columns = [col for col in df.columns if col not in int_columns + float_columns]
        df[text_date_columns] = df[text_date_columns].fillna('')

        # قائمة الحقول المحمية التي لا يمكن تعديلها
        PROTECTED_FIELDS = {
            'رقم البصمة',  # لا يمكن تعديله - معرف أساسي
            'تاريخ التعيين',  # حساس - تاريخ البدء
        }

        # الحقول التي تتطلب صلاحيات خاصة (super_admin فقط)
        RESTRICTED_FIELDS = {
            'الراتب الأساسي',
            'البدلات',
            'قيمة التأمينات',
            'نسبة السلفة',
            'معامل الإضافي',
            'سعر اليوم',
            'سعر الساعة',
            'تاريخ بداية التأمين',
            'تاريخ نهاية التأمين'
        }

        # إحصائيات العملية
        updated_count = 0
        added_count = 0
        deleted_count = 0
        errors = []
        updates_log = []
        added_log = []
        deleted_log = []
        employees_to_link = []  # موظفون أُضيفوا/عُيّنوا في فرع أو قسم ويحتاجون حساب مستخدم
        
        # جلب جميع الموظفين الحاليين
        from app.models.user import User
        # user_id هو بالفعل كائن User من الـ decorator
        user = user_id if isinstance(user_id, User) else User.query.get(user_id)
        if not user:
            return jsonify({'message': 'المستخدم غير موجود'}), 404

        # التحقق من صلاحيات المستخدم
        is_super_admin = user.is_super_admin()
        can_modify_financial = is_super_admin  # فقط السوبر أدمن يمكنه تعديل البيانات المالية

        accessible_employees = user.get_accessible_employees()
        accessible_employee_ids = {str(emp.fingerprint_id): emp for emp in accessible_employees}

        print(f"Total accessible employees: {len(accessible_employee_ids)}")
        print(f"Accessible fingerprint IDs: {list(accessible_employee_ids.keys())[:10]}")  # أول 10

        # جمع أرقام البصمة من ملف Excel (لمعرفة من سيتم حذفه)
        excel_fingerprint_ids = set()
        for index, row in df.iterrows():
            fingerprint_id_raw = row.get('رقم البصمة')

            # تنظيف رقم البصمة وتحويله للنص
            if pd.notna(fingerprint_id_raw) and fingerprint_id_raw != '' and fingerprint_id_raw is not None:
                # إزالة الأصفار العشرية إذا كان رقم
                if isinstance(fingerprint_id_raw, (int, float)):
                    fingerprint_id = str(int(fingerprint_id_raw))
                else:
                    fingerprint_id = str(fingerprint_id_raw).strip()

                if fingerprint_id and fingerprint_id != 'nan':
                    excel_fingerprint_ids.add(fingerprint_id)

        print(f"Excel fingerprint IDs found: {len(excel_fingerprint_ids)}")
        print(f"Excel fingerprint IDs: {list(excel_fingerprint_ids)[:10]}")  # أول 10

        # معالجة كل صف في ملف Excel
        for index, row in df.iterrows():
            try:
                fingerprint_id_raw = row.get('رقم البصمة')

                # تنظيف رقم البصمة (نفس المنطق المستخدم في الجمع)
                if pd.notna(fingerprint_id_raw) and fingerprint_id_raw != '' and fingerprint_id_raw is not None:
                    if isinstance(fingerprint_id_raw, (int, float)):
                        fingerprint_id = str(int(fingerprint_id_raw))
                    else:
                        fingerprint_id = str(fingerprint_id_raw).strip()
                else:
                    fingerprint_id = None

                if not fingerprint_id or fingerprint_id == 'nan':
                    continue

                # البحث عن الموظف
                employee = accessible_employee_ids.get(fingerprint_id)

                if not employee:
                    # الموظف غير موجود - سيتم إضافته كموظف جديد
                    print(f"Row {index + 2}: New employee with fingerprint ID {fingerprint_id} - will be added")

                    try:
                        nested = db.session.begin_nested()  # savepoint حتى لا يفسد الصف الفاشل بقية العملية
                        # دوال مساعدة لمعالجة البيانات
                        def safe_date_convert(date_value):
                            if pd.isna(date_value) or date_value == '' or str(date_value).lower() == 'nat':
                                return None
                            try:
                                if isinstance(date_value, str):
                                    from datetime import datetime
                                    return datetime.strptime(date_value, '%Y-%m-%d').date()
                                elif hasattr(date_value, 'date'):
                                    return date_value.date()
                                return date_value
                            except:
                                return None

                        def safe_float_convert(value, default=None):
                            if pd.isna(value) or value == '':
                                return default
                            try:
                                return float(value)
                            except:
                                return default

                        def safe_int_convert(value, default=None):
                            if pd.isna(value) or value == '':
                                return default
                            try:
                                return int(float(value))
                            except:
                                return default

                        # جمع البيانات الأساسية
                        full_name = str(row.get('الاسم الكامل', '')).strip() if pd.notna(row.get('الاسم الكامل')) else None
                        employee_type = str(row.get('نوع الموظف', '')).strip() if pd.notna(row.get('نوع الموظف')) else None

                        if not full_name or not employee_type:
                            errors.append(f"الصف {index + 2}: الاسم الكامل ونوع الموظف مطلوبان")
                            continue

                        # معالجة المسمى الوظيفي
                        job_title_id = None
                        if pd.notna(row.get('المسمى الوظيفي')) and str(row.get('المسمى الوظيفي')).strip():
                            job_title_name = str(row.get('المسمى الوظيفي')).strip()
                            job_title = JobTitle.query.filter_by(title_name=job_title_name).first()
                            if not job_title:
                                job_title = JobTitle(title_name=job_title_name)
                                db.session.add(job_title)
                                db.session.flush()
                            job_title_id = job_title.id

                        # معالجة المهنة (hourly_rate و daily_rate إلزاميان في DB)
                        profession_id = None
                        if pd.notna(row.get('المهنة')) and str(row.get('المهنة')).strip():
                            profession_name = str(row.get('المهنة')).strip()
                            profession = Profession.query.filter_by(name=profession_name).first()
                            if not profession:
                                prof_hourly = safe_float_convert(row.get('سعر الساعة'), 0) or 0
                                prof_daily = safe_float_convert(row.get('سعر اليوم'), 0) or 0
                                profession = Profession(
                                    name=profession_name,
                                    hourly_rate=prof_hourly,
                                    daily_rate=prof_daily,
                                )
                                db.session.add(profession)
                                db.session.flush()
                            profession_id = profession.id

                        # معالجة الفرع
                        branch_id = None
                        if pd.notna(row.get('الفرع')) and str(row.get('الفرع')).strip():
                            branch_name = str(row.get('الفرع')).strip()
                            branch = Branch.query.filter_by(name=branch_name).first()
                            if branch:
                                branch_id = branch.id

                        # معالجة القسم
                        department_id = None
                        if pd.notna(row.get('القسم')) and str(row.get('القسم')).strip():
                            department_name = str(row.get('القسم')).strip()
                            department = Department.query.filter_by(name=department_name).first()
                            if department:
                                department_id = department.id

                        # معالجة overtime_multiplier — 0 مسموح (بدون أجر إضافي)
                        overtime_mult = safe_float_convert(row.get('معامل الإضافي'))
                        if overtime_mult is None or overtime_mult < 0:
                            overtime_mult = 1.5  # القيمة الافتراضية

                        # إنشاء موظف جديد
                        new_employee = Employee(
                            fingerprint_id=fingerprint_id,
                            employee_code=_clean_optional_code(row.get('كود الموظف')),
                            advance_number=_clean_optional_code(row.get('رقم حساب السلفة')),
                            full_name=full_name,
                            employee_type=employee_type,
                            position=job_title_id,
                            profession_id=profession_id,
                            salary=safe_float_convert(row.get('الراتب الأساسي'), 0),
                            currency=currency_service.normalize(row.get('العملة')) if pd.notna(row.get('العملة')) else None,
                            advancePercentage=safe_float_convert(row.get('نسبة السلفة'), 0),
                            work_system=str(row.get('نظام العمل', '')).strip() if pd.notna(row.get('نظام العمل')) else None,
                            date_of_birth=safe_date_convert(row.get('تاريخ الميلاد')),
                            place_of_birth=str(row.get('مكان الميلاد', '')).strip() if pd.notna(row.get('مكان الميلاد')) else None,
                            national_id=str(row.get('رقم الهوية الوطنية', '')).strip() if pd.notna(row.get('رقم الهوية الوطنية')) else None,
                            id_card_number=str(row.get('رقم هوية إضافي', '')).strip() if pd.notna(row.get('رقم هوية إضافي')) else None,
                            residence=str(row.get('العنوان', '')).strip() if pd.notna(row.get('العنوان')) else None,
                            mobile_1=str(row.get('رقم الجوال الأساسي', '')).strip() if pd.notna(row.get('رقم الجوال الأساسي')) else None,
                            mobile_2=str(row.get('رقم جوال إضافي', '')).strip() if pd.notna(row.get('رقم جوال إضافي')) else None,
                            mobile_3=str(row.get('رقم الطوارئ', '')).strip() if pd.notna(row.get('رقم الطوارئ')) else None,
                            shift_id=safe_int_convert(row.get('معرف الوردية')),
                            insurance_deduction=safe_float_convert(row.get('قيمة التأمينات'), 0),
                            allowances=safe_float_convert(row.get('البدلات'), 0),
                            insurance_start_date=safe_date_convert(row.get('تاريخ بداية التأمين')),
                            insurance_end_date=safe_date_convert(row.get('تاريخ نهاية التأمين')),
                            notes=str(row.get('ملاحظات', '')).strip() if pd.notna(row.get('ملاحظات')) else None,
                            certificates=str(row.get('الشهادة', '')).strip() if pd.notna(row.get('الشهادة')) else None,
                            overtime_multiplier=overtime_mult,
                            daily_rate=safe_float_convert(row.get('سعر اليوم')),
                            hourly_rate=safe_float_convert(row.get('سعر الساعة')),
                            date_of_joining=safe_date_convert(row.get('تاريخ التعيين')),
                            branch_id=branch_id,
                            department_id=department_id
                        )

                        db.session.add(new_employee)
                        db.session.flush()
                        nested.commit()
                        employees_to_link.append(new_employee)
                        added_count += 1
                        added_log.append({
                            'fingerprint_id': fingerprint_id,
                            'full_name': full_name,
                            'employee_type': employee_type
                        })
                        print(f"  ✓ Added new employee: {full_name}")
                        continue

                    except Exception as e:
                        try:
                            nested.rollback()
                        except Exception:
                            db.session.rollback()
                        errors.append(f"الصف {index + 2}: خطأ في إضافة موظف جديد - {str(e)}")
                        print(f"Error adding new employee at row {index + 2}: {str(e)}")
                        continue

                # تتبع التغييرات للموظفين الموجودين
                changes = []
                
                # دالة مساعدة لمعالجة التواريخ
                def safe_date_convert(date_value):
                    if pd.isna(date_value) or date_value == '' or str(date_value).lower() == 'nat':
                        return None
                    try:
                        if isinstance(date_value, str):
                            from datetime import datetime
                            return datetime.strptime(date_value, '%Y-%m-%d').date()
                        elif hasattr(date_value, 'date'):
                            return date_value.date()
                        return date_value
                    except:
                        return None
                
                # دالة مساعدة لمعالجة الأرقام
                def safe_float_convert(value, default=None):
                    if pd.isna(value) or value == '':
                        return default
                    try:
                        return float(value)
                    except:
                        return default
                
                def safe_int_convert(value, default=None):
                    if pd.isna(value) or value == '':
                        return default
                    try:
                        return int(float(value))
                    except:
                        return default
                
                # تحديث الحقول النصية
                text_fields = {
                    'الاسم الكامل': 'full_name',
                    'نوع الموظف': 'employee_type',
                    'الشهادة': 'certificates',
                    'مكان الميلاد': 'place_of_birth',
                    'رقم الهوية الوطنية': 'national_id',
                    'رقم هوية إضافي': 'id_card_number',
                    'العنوان': 'residence',
                    'رقم الجوال الأساسي': 'mobile_1',
                    'رقم جوال إضافي': 'mobile_2',
                    'رقم الطوارئ': 'mobile_3',
                    'نظام العمل': 'work_system',
                    'ملاحظات': 'notes'
                }
                
                for excel_col, db_field in text_fields.items():
                    if excel_col in row:
                        new_value = str(row[excel_col]).strip() if row[excel_col] and row[excel_col] != '' else None
                        old_value = getattr(employee, db_field)
                        if new_value != old_value:
                            setattr(employee, db_field, new_value)
                            changes.append(f"{excel_col}: '{old_value}' → '{new_value}'")

                # كود الموظف ورقم السلفة (نصوص اختيارية قد يقرأها Excel كأرقام)
                for excel_col, db_field in (('كود الموظف', 'employee_code'), ('رقم حساب السلفة', 'advance_number')):
                    if excel_col in row:
                        new_value = _clean_optional_code(row[excel_col])
                        old_value = getattr(employee, db_field)
                        if new_value != old_value:
                            setattr(employee, db_field, new_value)
                            changes.append(f"{excel_col}: '{old_value}' → '{new_value}'")

                # تحديث المسمى الوظيفي
                if 'المسمى الوظيفي' in row and str(row['المسمى الوظيفي']).strip():
                    job_title_name = str(row['المسمى الوظيفي']).strip()
                    job_title = JobTitle.query.filter_by(title_name=job_title_name).first()
                    if not job_title:
                        job_title = JobTitle(title_name=job_title_name)
                        db.session.add(job_title)
                        db.session.flush()
                    
                    if employee.position != job_title.id:
                        old_title = employee.job_title.title_name if employee.job_title else None
                        employee.position = job_title.id
                        changes.append(f"المسمى الوظيفي: '{old_title}' → '{job_title_name}'")
                
                # تحديث المهنة (hourly_rate و daily_rate إلزاميان في DB)
                if 'المهنة' in row and str(row['المهنة']).strip():
                    profession_name = str(row['المهنة']).strip()
                    profession = Profession.query.filter_by(name=profession_name).first()
                    if not profession:
                        prof_hourly = safe_float_convert(row.get('سعر الساعة'), 0) or 0
                        prof_daily = safe_float_convert(row.get('سعر اليوم'), 0) or 0
                        profession = Profession(
                            name=profession_name,
                            hourly_rate=prof_hourly,
                            daily_rate=prof_daily,
                        )
                        db.session.add(profession)
                        db.session.flush()
                    
                    if employee.profession_id != profession.id:
                        old_profession = employee.profession.name if employee.profession else None
                        employee.profession_id = profession.id
                        changes.append(f"المهنة: '{old_profession}' → '{profession_name}'")
                
                # تحديث الحقول الرقمية (مع فحص الصلاحيات)
                numeric_fields = {
                    'الراتب الأساسي': ('salary', 0),
                    'نسبة السلفة': ('advancePercentage', 0),
                    'قيمة التأمينات': ('insurance_deduction', 0),
                    'البدلات': ('allowances', 0),
                    'معامل الإضافي': ('overtime_multiplier', 1.5),
                    'سعر اليوم': ('daily_rate', None),
                    'سعر الساعة': ('hourly_rate', None)
                }

                for excel_col, (db_field, default) in numeric_fields.items():
                    if excel_col in row:
                        # فحص الصلاحيات للحقول المالية الحساسة
                        if excel_col in RESTRICTED_FIELDS and not can_modify_financial:
                            # تخطي الحقول المالية إذا لم يكن المستخدم سوبر أدمن
                            continue

                        new_value = safe_float_convert(row[excel_col], default)

                        # حماية خاصة لـ overtime_multiplier — 0 مسموح، السالب غير مسموح
                        if db_field == 'overtime_multiplier' and (new_value is None or new_value < 0):
                            new_value = 1.5  # القيمة الافتراضية

                        old_value = float(getattr(employee, db_field)) if getattr(employee, db_field) is not None else default

                        # تقريب القيم لتجنب الفروقات الصغيرة
                        if new_value is not None and old_value is not None:
                            if abs(new_value - old_value) > 0.01:  # فرق أكبر من سنت واحد
                                setattr(employee, db_field, new_value)
                                changes.append(f"{excel_col}: {old_value} → {new_value}")
                        elif new_value != old_value:
                            setattr(employee, db_field, new_value)
                            changes.append(f"{excel_col}: {old_value} → {new_value}")
                
                # تحديث العملة (مالي: للمدير العام فقط، ويُرفض لموظف له مبالغ مسجلة)
                if 'العملة' in row and pd.notna(row['العملة']) and str(row['العملة']).strip() and can_modify_financial:
                    new_code = currency_service.normalize(row['العملة'])
                    old_code = currency_service.employee_currency(employee)
                    if not new_code:
                        errors.append(f"الصف {index + 2}: العملة '{row['العملة']}' غير مسموحة "
                                      f"(المسموح: {'، '.join(currency_service.client_currency_codes())})")
                    elif new_code != old_code:
                        if _has_financial_records(employee):
                            errors.append(f"الصف {index + 2}: لم تُغيَّر عملة {employee.full_name} لأن له سلفاً أو مكافآت أو جزاءات أو بدلات مسجلة")
                        else:
                            employee.currency = new_code
                            changes.append(f"العملة: {old_code} → {new_code}")

                # تحديث معرف الوردية
                if 'معرف الوردية' in row:
                    new_shift_id = safe_int_convert(row['معرف الوردية'])
                    if new_shift_id != employee.shift_id:
                        old_shift_id = employee.shift_id
                        employee.shift_id = new_shift_id
                        changes.append(f"معرف الوردية: {old_shift_id} → {new_shift_id}")
                
                # تحديث التواريخ (مع حماية التواريخ الحساسة)
                date_fields = {
                    'تاريخ الميلاد': 'date_of_birth',
                    'تاريخ بداية التأمين': 'insurance_start_date',
                    'تاريخ نهاية التأمين': 'insurance_end_date',
                    'تاريخ التعيين': 'date_of_joining'
                }

                for excel_col, db_field in date_fields.items():
                    if excel_col in row:
                        # حماية الحقول المحمية
                        if excel_col in PROTECTED_FIELDS:
                            continue  # تخطي الحقول المحمية مثل تاريخ التعيين

                        # حماية حقول التأمين (فقط سوبر أدمن)
                        if excel_col in RESTRICTED_FIELDS and not can_modify_financial:
                            continue

                        new_date = safe_date_convert(row[excel_col])
                        old_date = getattr(employee, db_field)
                        if new_date != old_date:
                            setattr(employee, db_field, new_date)
                            changes.append(f"{excel_col}: {old_date} → {new_date}")
                
                # تحديث الفرع
                if 'الفرع' in row and str(row['الفرع']).strip():
                    branch_name = str(row['الفرع']).strip()
                    branch = Branch.query.filter_by(name=branch_name).first()
                    if branch:
                        if employee.branch_id != branch.id:
                            old_branch = employee.branch.name if employee.branch else None
                            employee.branch_id = branch.id
                            changes.append(f"الفرع: '{old_branch}' → '{branch_name}'")
                    else:
                        errors.append(f"الصف {index + 2}: الفرع '{branch_name}' غير موجود")
                
                # تحديث القسم
                if 'القسم' in row and str(row['القسم']).strip():
                    department_name = str(row['القسم']).strip()
                    department = Department.query.filter_by(name=department_name).first()
                    if department:
                        if employee.department_id != department.id:
                            old_department = employee.department.name if employee.department else None
                            employee.department_id = department.id
                            changes.append(f"القسم: '{old_department}' → '{department_name}'")
                    else:
                        errors.append(f"الصف {index + 2}: القسم '{department_name}' غير موجود")
                
                # إذا كانت هناك تغييرات، سجلها
                if changes:
                    employees_to_link.append(employee)
                    updated_count += 1
                    updates_log.append({
                        'fingerprint_id': fingerprint_id,
                        'full_name': employee.full_name,
                        'changes': changes
                    })
            
            except Exception as e:
                errors.append(f"الصف {index + 2}: {str(e)}")
                print(f"Error processing row {index + 2}: {str(e)}")
                continue

        # ====== معالجة حذف الموظفين غير الموجودين في ملف Excel ======
        print(f"\n=== Starting deletion check ===")
        print(f"Employees in DB: {len(accessible_employee_ids)}")
        print(f"Employees in Excel: {len(excel_fingerprint_ids)}")

        # البحث عن الموظفين الموجودين في قاعدة البيانات ولكن غير موجودين في ملف Excel
        employees_to_delete = []
        for fingerprint_id, employee in accessible_employee_ids.items():
            if fingerprint_id not in excel_fingerprint_ids:
                print(f"Employee {employee.full_name} (ID: {fingerprint_id}) not found in Excel - checking if can be deleted")
                # التحقق من إمكانية الحذف (عدم وجود سجلات مرتبطة)
                has_attendances = Attendance.query.filter_by(empId=employee.id).first()
                has_advances = Advance.query.filter_by(employee_id=employee.id).first()
                has_production = ProductionMonitoring.query.filter_by(employee_id=employee.id).first()
                has_monthly_attendance = MonthlyAttendance.query.filter_by(employee_id=employee.id).first()

                if has_attendances or has_advances or has_production or has_monthly_attendance:
                    print(f"  ✗ Cannot delete - has related records (attendance: {bool(has_attendances)}, advances: {bool(has_advances)}, production: {bool(has_production)}, monthly: {bool(has_monthly_attendance)})")
                    errors.append(f"لا يمكن حذف الموظف {employee.full_name} (رقم بصمة: {fingerprint_id}) بسبب وجود سجلات مرتبطة")
                else:
                    # التحقق من عدم وجود حساب إداري
                    if hasattr(employee, 'user_account') and employee.user_account:
                        user_account = employee.user_account
                        if user_account.user_type in ['branch_head', 'branch_deputy', 'department_head', 'department_deputy', 'super_admin']:
                            print(f"  ✗ Cannot delete - has administrative account ({user_account.user_type})")
                            errors.append(f"لا يمكن حذف الموظف {employee.full_name} (رقم بصمة: {fingerprint_id}) لأنه يمتلك حساب إداري")
                            continue

                    print(f"  ✓ Can be deleted - no restrictions found")
                    employees_to_delete.append(employee)
                    deleted_log.append({
                        'fingerprint_id': fingerprint_id,
                        'full_name': employee.full_name,
                        'reason': 'غير موجود في ملف Excel'
                    })

        # حذف الموظفين
        print(f"\n=== Deleting {len(employees_to_delete)} employees ===")
        for employee in employees_to_delete:
            print(f"Deleting employee: {employee.full_name} (ID: {employee.fingerprint_id})")
            # حذف حساب المستخدم العادي إن وجد
            if hasattr(employee, 'user_account') and employee.user_account:
                if employee.user_account.user_type == 'employee':
                    print(f"  - Also deleting employee user account")
                    db.session.delete(employee.user_account)

            db.session.delete(employee)
            deleted_count += 1
            print(f"  ✓ Deleted successfully")

        # إنشاء حسابات مستخدمين للموظفين المعيّنين في فرع/قسم بدون حساب
        db.session.flush()
        for employee in employees_to_link:
            if employee not in employees_to_delete:
                ensure_employee_user_account(employee)

        # حفظ التغييرات
        db.session.commit()

        # إعداد رسالة النتيجة
        message_parts = []
        if added_count > 0:
            message_parts.append(f"تم إضافة {added_count} موظف جديد")
        if updated_count > 0:
            message_parts.append(f"تم تحديث {updated_count} موظف")
        if deleted_count > 0:
            message_parts.append(f"تم حذف {deleted_count} موظف")
        if not message_parts:
            message_parts.append("لا توجد تغييرات")

        response_message = ' و '.join(message_parts)

        return jsonify({
            'message': response_message,
            'added': added_count,
            'updated': updated_count,
            'deleted': deleted_count,
            'errors': errors[:20],  # عرض أول 20 خطأ فقط
            'added_log': added_log[:50],  # عرض أول 50 إضافة
            'updates_log': updates_log[:50],  # عرض أول 50 تحديث
            'deleted_log': deleted_log[:50],  # عرض أول 50 حذف
            'total_errors': len(errors),
            'total_added': len(added_log),
            'total_updated': len(updates_log),
            'total_deleted': len(deleted_log),
            'permissions': {
                'can_modify_financial': can_modify_financial,
                'protected_fields': list(PROTECTED_FIELDS),
                'restricted_fields': list(RESTRICTED_FIELDS)
            }
        }), 200
    
    except Exception as e:
        db.session.rollback()
        print(f"Error importing employee updates: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'message': 'حدث خطأ أثناء استيراد التعديلات', 'error': str(e)}), 500
