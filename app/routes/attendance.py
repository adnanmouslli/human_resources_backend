from datetime import datetime, time, timedelta
from flask import Blueprint, json, request, jsonify
from sqlalchemy import func ,cast, Date
from app import db
from app.services import currency_service
from app.models import Attendance, Employee, Shift
from app.models.holiday import Holiday
from app.models.user import User
from app.utils import token_required
import json
from json import JSONDecodeError  # استيراد JSONDecodeError مباشرة من مكتبة json

from sqlalchemy import or_, cast
attendance_bp = Blueprint('attendance', __name__)

# Create Attendance
@attendance_bp.route('/api/attendances', methods=['POST'])
@token_required
def create_attendance(user_id):
    data = request.get_json()

    # Validate required fields
    required_fields = ['empId']
    missing_fields = [field for field in required_fields if field not in data]
    if missing_fields:
        return jsonify({'message': f'Missing fields: {", ".join(missing_fields)}'}), 400

    attendance = Attendance(
        empId=data['empId'],
        checkInTime=data['checkInTime'],  # تأكد من أن القيمة في الصيغة الصحيحة
        checkOutTime=data['checkOutTime'],  # تأكد من أن القيمة في الصيغة الصحيحة
    )
    db.session.add(attendance)
    db.session.commit()

    return jsonify({'message': 'Attendance created', 'attendance': {
        'id': attendance.id,
        'empId': attendance.empId,
        'checkInTime': str(attendance.checkInTime),  # Convert to string
        'checkOutTime': str(attendance.checkOutTime) if attendance.checkOutTime else None,  # Convert to string
        'createdAt': str(attendance.createdAt)  # Ensure it's a string
    }}), 201

# ////////////////////////////////////////////////////////////////////////////////////////////////////

# Get All Attendances
@attendance_bp.route('/api/attendances', methods=['GET'])
@token_required
def get_all_attendances(current_user):
    # جلب المستخدم
    user = User.query.get(current_user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    # الموظفون المسموح الوصول إليهم
    accessible_employees = user.get_accessible_employees()
    accessible_employee_ids = [emp.id for emp in accessible_employees]
    if not accessible_employee_ids:
        return jsonify([]), 200

    # فلترة اختيارية بالحالة ?status=pending|approved|rejected
    status_param = request.args.get('status')
    q = Attendance.query.filter(Attendance.empId.in_(accessible_employee_ids))
    if status_param:
        q = q.filter(Attendance.status == status_param)

    attendances = q.order_by(Attendance.createdAt.desc()).all()

    # تجهيز النتيجة
    result = []
    for att in attendances:
        employee = Employee.query.get(att.empId)
        # ✅ استخدام full_name وهو الاسم الصحيح للحقل
        employee_name = employee.full_name if employee else 'Unknown'
        
        result.append({
            'id': att.id,
            'empId': att.empId,
            'employeeName': employee_name,  # ✅ اسم الموظف الرباعي
            'checkInTime': att.checkInTime.isoformat() if att.checkInTime else None,
            'checkOutTime': att.checkOutTime.isoformat() if att.checkOutTime else None,
            'createdAt': att.createdAt.isoformat() if att.createdAt else None,
            'status': att.status if att.status is not None else 'approved',
            'checkInReason': att.checkInReason,
            'checkOutReason': att.checkOutReason,
            'source': att.source,
        })

    return jsonify(result), 200

    
# جلب جميع البصمات مع الحالة
@attendance_bp.route('/api/attendances/by-status', methods=['GET'])
@token_required
def get_attendances_by_status(current_user):
    """
    جلب جميع البصمات مقسمة حسب الحالة (pending, approved, rejected)
    يعرض فقط: ID البصمة، الحالة، واسم الموظف
    """
    # جلب المستخدم
    user = User.query.get(current_user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    # الموظفون المسموح الوصول إليهم
    accessible_employees = user.get_accessible_employees()
    accessible_employee_ids = [emp.id for emp in accessible_employees]
    
    if not accessible_employee_ids:
        return jsonify({
            'pending': [],
            'approved': [],
            'rejected': [],
            'total': 0
        }), 200

    # جلب البصمات مع معلومات الموظف
    from app.models.employee import Employee
    
    attendances_query = db.session.query(
        Attendance, Employee
    ).join(
        Employee, Attendance.empId == Employee.id
    ).filter(
        Attendance.empId.in_(accessible_employee_ids)
    ).order_by(
        Attendance.createdAt.desc()
    ).all()

    # تقسيم البصمات حسب الحالة
    pending = []
    approved = []
    rejected = []

    for att, emp in attendances_query:
        # بيانات مبسطة: البصمة، الحالة، واسم الموظف فقط
        attendance_data = {
    'attendanceId': att.id,      # معرّف سجل الحضور
    'employeeId': att.empId,     # معرّف الموظف
    'status': att.status if att.status else 'approved',
    'employeeName': emp.full_name
} 

        # تصنيف حسب الحالة
        status = att.status if att.status else 'approved'
        if status == 'pending':
            pending.append(attendance_data)
        elif status == 'approved':
            approved.append(attendance_data)
        elif status == 'rejected':
            rejected.append(attendance_data)

    # النتيجة النهائية
    result = {
        'pending': pending,
        'approved': approved,
        'rejected': rejected,
        'total': len(attendances_query),
        'counts': {
            'pending': len(pending),
            'approved': len(approved),
            'rejected': len(rejected)
        }
    }

    return jsonify(result), 200

# جلب حضور موظف لهذا اليوم
@attendance_bp.route('/api/employees/attendance-today/<int:employee_id>', methods=['GET'])
@token_required
def get_employee_attendance_today(current_user, employee_id):
    """
    جلب حالة حضور موظف معين لهذا اليوم
    """
    from datetime import date
    from app.models.employee import Employee
    
    # جلب المستخدم
    user = User.query.get(current_user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    # التحقق من صلاحية الوصول للموظف
    accessible_employees = user.get_accessible_employees()
    accessible_employee_ids = [emp.id for emp in accessible_employees]
    
    if employee_id not in accessible_employee_ids:
        return jsonify({'message': 'Access denied to this employee'}), 403

    # جلب بيانات الموظف
    employee = Employee.query.get(employee_id)
    if not employee:
        return jsonify({'message': 'Employee not found'}), 404

    # البحث عن سجل حضور اليوم
    today = date.today()
    attendance_today = Attendance.query.filter_by(
        empId=employee_id,
        createdAt=today
    ).first()

    # تحضير البيانات الأساسية للموظف
    employee_data = {
        'employeeId': employee.id,
        'employeeName': employee.full_name
    }

    # تقسيم الاستجابة حسب وجود سجل حضور
    if attendance_today:
        # إضافة تفاصيل سجل الحضور مع استخدام getattr للأمان
        attendance_details = {
            **employee_data,
            'attendanceId': attendance_today.id,
            'checkInTime': attendance_today.checkInTime.strftime('%H:%M:%S') if attendance_today.checkInTime else None,
            'checkOutTime': attendance_today.checkOutTime.strftime('%H:%M:%S') if attendance_today.checkOutTime else None,
            'status': getattr(attendance_today, 'status', None),
            'workingHours': getattr(attendance_today, 'working_hours', None) or getattr(attendance_today, 'workHours', None),  # جرّب الاسمين
            'notes': getattr(attendance_today, 'notes', None),
            'createdAt': attendance_today.createdAt.strftime('%Y-%m-%d') if attendance_today.createdAt else None
        }
        
        result = {
            'hasAttendance': attendance_details,
            'noAttendance': None
        }
    else:
        result = {
            'hasAttendance': None,
            'noAttendance': employee_data
        }

    return jsonify(result), 200

# Get Attendance by ID
@attendance_bp.route('/api/attendances/<int:id>', methods=['GET'])
@token_required
def get_attendance(current_user, id):
    # جلب السجل
    attendance = Attendance.query.get(id)
    if not attendance:
        return jsonify({'message': 'Attendance not found'}), 404

    # التحقق من الصلاحية: هل هذا الموظف ضمن نطاق وصول المستخدم؟
    user = User.query.get(current_user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    accessible_ids = [e.id for e in user.get_accessible_employees()]
    if attendance.empId not in accessible_ids:
        return jsonify({'message': 'غير مسموح: هذا السجل خارج نطاق صلاحياتك'}), 403

    # تجهيز الرد (مع status + الحقول الاختيارية)
    return jsonify({
        'id': attendance.id,
        'empId': attendance.empId,
        'createdAt': attendance.createdAt.isoformat() if attendance.createdAt else None,
        'checkInTime': attendance.checkInTime.isoformat() if attendance.checkInTime else None,
        'checkOutTime': attendance.checkOutTime.isoformat() if attendance.checkOutTime else None,
        'checkInReason': attendance.checkInReason,
        'checkOutReason': attendance.checkOutReason,
        'productionQuantity': attendance.productionQuantity,
        'status': attendance.status if attendance.status is not None else 'approved'
    }), 200

# Update Attendance (admins can update anything incl. status; employee limited while pending)
@attendance_bp.route('/api/attendances/<int:id>', methods=['PUT'])
@token_required
def update_attendance(current_user, id):
    from datetime import datetime, time as _time

    att = Attendance.query.get(id)
    if not att:
        return jsonify({'message': 'Attendance not found'}), 404

    # جلب المستخدم من الداتا للتأكّد من الصلاحيات والوصول
    user = User.query.get(current_user.id)
    if not user:
        return jsonify({'message': 'User not found'}), 404

    # الموظفون المتاحون لهذا المستخدم (لمنع تعديل سجلات خارج النطاق)
    accessible_ids = [e.id for e in user.get_accessible_employees()]
    if (att.empId not in accessible_ids) and not (user.user_type == 'employee' and user.employee_id == att.empId):
        return jsonify({'message': 'غير مسموح: هذا السجل خارج نطاق صلاحياتك'}), 403

    data = request.get_json() or {}

    # هل هو دور إداري؟
    admin_like_roles = {'super_admin', 'branch_head', 'branch_deputy', 'department_head', 'department_deputy'}
    is_admin_like = user.user_type in admin_like_roles

    # منع المدير (رئيس قسم/فرع...) من تعديل بصمته الخاصة — فقط مديره الأعلى منه يفعل ذلك
    if is_admin_like and user.employee_id and att.empId == user.employee_id:
        return jsonify({'message': 'غير مسموح: لا يمكنك تعديل بصمتك بنفسك، يقوم مديرك الأعلى بذلك'}), 403

    # الحقول المسموح تعديلها
    if is_admin_like:
        allowed = {'checkInTime', 'checkOutTime', 'checkInReason', 'checkOutReason',
                   'productionQuantity', 'status', 'createdAt'}
    else:
        # موظّف: تعديل محدود وعلى سجله فقط، ولازم تكون الحالة ما زالت pending
        if user.employee_id != att.empId:
            return jsonify({'message': 'غير مسموح: لا يمكنك تعديل سجل موظف آخر'}), 403
        if att.status != 'pending':
            return jsonify({'message': 'لا يمكنك تعديل سجل تم البتّ في حالته'}), 400
        allowed = {'checkOutTime', 'checkOutReason', 'checkInReason', 'productionQuantity'}
        # ممنوع تغيير الحالة من الموظّف
        if 'status' in data:
            return jsonify({'message': 'غير مسموح: تعديل الحالة مخصّص للإدارة'}), 403

    # أدوات تحويل
    def parse_time(val):
        if val is None or val == '':
            return None
        parts = str(val).split(':')
        if len(parts) < 2:
            raise ValueError
        h = int(parts[0]); m = int(parts[1]); s = int(parts[2]) if len(parts) > 2 else 0
        if not (0 <= h <= 23 and 0 <= m <= 59 and 0 <= s <= 59):
            raise ValueError
        return _time(h, m, s)

    def parse_date(val):
        if val is None or val == '':
            return None
        return datetime.strptime(val, '%Y-%m-%d').date()

    # تطبيق التعديلات بأمان
    try:
        if 'checkInTime' in data and 'checkInTime' in allowed:
            att.checkInTime = parse_time(data['checkInTime'])

        if 'checkOutTime' in data and 'checkOutTime' in allowed:
            att.checkOutTime = parse_time(data['checkOutTime'])

        if 'createdAt' in data and 'createdAt' in allowed:
            parsed = parse_date(data['createdAt'])
            if parsed:
                att.createdAt = parsed

        if 'checkInReason' in data and 'checkInReason' in allowed:
            att.checkInReason = data['checkInReason']

        if 'checkOutReason' in data and 'checkOutReason' in allowed:
            att.checkOutReason = data['checkOutReason']

        if 'productionQuantity' in data and 'productionQuantity' in allowed:
            att.productionQuantity = float(data['productionQuantity']) if data['productionQuantity'] is not None else None

        if 'status' in data and 'status' in allowed:
            if data['status'] not in ('pending', 'approved', 'rejected'):
                return jsonify({'message': 'قيمة status غير صحيحة (المسموح: pending/approved/rejected)'}), 400
            att.status = data['status']

        # التحقق المنطقي: وقت الخروج لا يسبق وقت الدخول (لنفس اليوم)
        if att.checkInTime and att.checkOutTime and att.checkOutTime < att.checkInTime:
            return jsonify({'message': 'وقت الانصراف لا يمكن أن يكون قبل وقت الحضور في نفس اليوم'}), 400

        db.session.commit()

    except ValueError:
        db.session.rollback()
        return jsonify({'message': 'صيغة الوقت/التاريخ غير صحيحة'}), 400
    except Exception:
        db.session.rollback()
        return jsonify({'message': 'Failed to update attendance record'}), 500

    # رد شامل يتضمن status
    return jsonify({
        'message': 'Attendance updated',
        'attendance': {
            'id': att.id,
            'empId': att.empId,
            'createdAt': att.createdAt.isoformat() if att.createdAt else None,
            'checkInTime': att.checkInTime.isoformat() if att.checkInTime else None,
            'checkOutTime': att.checkOutTime.isoformat() if att.checkOutTime else None,
            'checkInReason': att.checkInReason,
            'checkOutReason': att.checkOutReason,
            'productionQuantity': att.productionQuantity,
            'status': att.status if att.status is not None else 'approved'
        }
    }), 200


# Delete Attendance
@attendance_bp.route('/api/attendances/<int:id>', methods=['DELETE'])
@token_required
def delete_attendance(user_id, id):
    attendance = Attendance.query.get(id)

    if not attendance:
        return jsonify({'message': 'Attendance not found'}), 404

    if not _can_modify_attendance_of(user_id, attendance.empId):
        return jsonify({'message': 'غير مسموح: الموظف خارج نطاق صلاحياتك'}), 403

    db.session.delete(attendance)
    db.session.commit()

    return jsonify({'message': 'Attendance deleted'}), 200


def _can_modify_attendance_of(user, emp_id):
    """المدير العام، أو مدير فرع/قسم لموظف ضمن نطاقه (وليس لنفسه)."""
    return user.can_modify_attendance_of(emp_id)


@attendance_bp.route('/api/attendances/employee/<int:empId>/date/<date_str>', methods=['DELETE'])
@token_required
def delete_employee_daily_attendance(user_id, empId, date_str):
    """
    حذف جميع سجلات الحضور للموظف في تاريخ معين
    """
    if not _can_modify_attendance_of(user_id, empId):
        return jsonify({'status': 'error', 'message': 'غير مسموح: الموظف خارج نطاق صلاحياتك'}), 403
    try:
        # التحقق من صحة تنسيق التاريخ
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()

        # البحث عن الموظف للتأكد من وجوده
        employee = Employee.query.get(empId)
        if not employee:
            return jsonify({
                'status': 'error',
                'message': f'Employee with ID {empId} not found'
            }), 404

        # العثور على جميع سجلات الحضور للموظف في التاريخ المحدد
        attendance_records = Attendance.query.filter(
            Attendance.empId == empId,
            cast(Attendance.createdAt, Date) == target_date
        ).all()

        if not attendance_records:
            return jsonify({
                'status': 'warning',
                'message': f'No attendance records found for employee {employee.full_name} on {date_str}'
            }), 404

        # حفظ معلومات السجلات المحذوفة للعرض في الرد
        deleted_records_info = []
        for record in attendance_records:
            deleted_records_info.append({
                'id': record.id,
                'checkInTime': str(record.checkInTime) if record.checkInTime else None,
                'checkOutTime': str(record.checkOutTime) if record.checkOutTime else None,
                'checkInReason': record.checkInReason,
                'checkOutReason': record.checkOutReason
            })

        # حذف جميع السجلات
        for record in attendance_records:
            db.session.delete(record)

        # حفظ التغييرات في قاعدة البيانات
        db.session.commit()

        return jsonify({
            'status': 'success',
            'message': f'Successfully deleted {len(attendance_records)} attendance record(s) for {employee.full_name} on {date_str}',
            'data': {
                'employee_id': empId,
                'employee_name': employee.full_name,
                'date': date_str,
                'deleted_records_count': len(attendance_records),
                'deleted_records': deleted_records_info
            }
        }), 200

    except ValueError:
        return jsonify({
            'status': 'error',
            'message': 'Invalid date format. Please use YYYY-MM-DD'
        }), 400

    except Exception as e:
        db.session.rollback()
        return jsonify({
            'status': 'error',
            'message': f'Error deleting attendance records: {str(e)}'
        }), 500


@attendance_bp.route('/api/attendances/employee/<int:empId>/date/<date_str>/period/<int:attendance_id>', methods=['DELETE'])
@token_required  
def delete_single_attendance_period(user_id, empId, date_str, attendance_id):
    """
    حذف فترة حضور واحدة محددة (سجل واحد فقط)
    """
    if not _can_modify_attendance_of(user_id, empId):
        return jsonify({'status': 'error', 'message': 'غير مسموح: الموظف خارج نطاق صلاحياتك'}), 403
    try:
        # ✅ محاولة تحويل التاريخ بعدة تنسيقات
        target_date = None
        date_formats = ['%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%Y/%m/%d']
        
        for date_format in date_formats:
            try:
                target_date = datetime.strptime(date_str, date_format).date()
                break
            except ValueError:
                continue
        
        # إذا فشلت جميع المحاولات
        if target_date is None:
            return jsonify({
                'status': 'error',
                'message': f'Invalid date format: {date_str}. Please use YYYY-MM-DD or DD/MM/YYYY'
            }), 400

        # البحث عن السجل المحدد
        attendance_record = Attendance.query.filter(
            Attendance.id == attendance_id,
            Attendance.empId == empId,
            cast(Attendance.createdAt, Date) == target_date
        ).first()

        if not attendance_record:
            return jsonify({
                'status': 'error',
                'message': 'Attendance record not found'
            }), 404

        # حفظ معلومات السجل المحذوف
        deleted_record_info = {
            'id': attendance_record.id,
            'employee_name': attendance_record.employee.full_name,
            'checkInTime': str(attendance_record.checkInTime) if attendance_record.checkInTime else None,
            'checkOutTime': str(attendance_record.checkOutTime) if attendance_record.checkOutTime else None,
            'checkInReason': attendance_record.checkInReason,
            'checkOutReason': attendance_record.checkOutReason
        }

        # حذف السجل
        db.session.delete(attendance_record)
        db.session.commit()

        return jsonify({
            'status': 'success',
            'message': f'Successfully deleted attendance period for {attendance_record.employee.full_name}',
            'data': deleted_record_info
        }), 200

    except Exception as e:
        db.session.rollback()
        return jsonify({
            'status': 'error',
            'message': f'Error deleting attendance record: {str(e)}'
        }), 500   
    
# Check-in Attendance for Employee
from datetime import datetime, date, time
from flask import request, jsonify
from app import db
from app.models import Attendance, Employee

def _parse_time_or_none(value, field_name):
    """يحاول تحويل HH:MM أو HH:MM:SS إلى time، وإلا يرفع خطأ."""
    if value in (None, "", "null"):
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(value.strip(), fmt).time()
        except ValueError:
            pass
    raise ValueError(field_name)

# Check-in Attendance for Employee / Manager
@attendance_bp.route('/api/attendances/checkin', methods=['POST'])
@token_required
def bulk_check_in(user):
    can_self_punch = user.can_self_manual_attendance()
    if user.user_type == 'employee' and not can_self_punch:
        return jsonify({'message': 'غير مسموح للموظف بتسجيل الدخول حالياً'}), 403
    
    data = request.get_json() or {}
    
    # دعم كلا الشكلين: موظف واحد أو قائمة
    employees_data = data.get('employees', [])
    if not employees_data:
        # التوافق مع النسخة القديمة
        employees_data = [data]
    elif not isinstance(employees_data, list):
        return jsonify({'message': 'employees يجب أن تكون قائمة'}), 400

    if not employees_data:
        return jsonify({'message': 'لا توجد بيانات موظفين لتسجيل الحضور'}), 400

    is_manager = user.user_type in [
        'super_admin', 'branch_head', 'branch_deputy',
        'department_head', 'department_deputy'
    ]


    # جلب صلاحيات المدير مرة واحدة (لتوفير الأداء)
    accessible_emp_ids = None
    if is_manager:
        accessible_emp_ids = {e.id for e in user.get_accessible_employees()}

    results = []
    today = date.today()

    for idx, item in enumerate(employees_data):
        result = {'index': idx, 'success': False, 'message': '', 'attendance': None}

        # تحديد emp_id: الموظف المفعّل للبصمة اليدوية يسجّل لنفسه فقط
        if can_self_punch and not is_manager:
            emp_id = user.employee_id
        elif is_manager:
            emp_id = item.get('empId')
        else:
            emp_id = user.employee_id if user.user_type == 'employee' else item.get('empId')
        if not emp_id:
            result['message'] = 'معرف الموظف مفقود'
            results.append(result)
            continue

        is_self_punch = bool(user.employee_id and emp_id == user.employee_id)

        # منع تسجيل البصمة للنفس إلا عند تفعيل allow_manual_attendance
        if is_self_punch and not can_self_punch:
            result['message'] = 'غير مسموح: لا يمكنك تسجيل بصمتك بنفسك، يقوم مديرك الأعلى بذلك'
            results.append(result)
            continue

        # التحقق من الصلاحيات (للمدير على موظفين آخرين)
        if is_manager and not is_self_punch and accessible_emp_ids is not None and emp_id not in accessible_emp_ids:
            result['message'] = 'غير مسموح: الموظف خارج نطاق صلاحياتك'
            results.append(result)
            continue

        # التاريخ: البصمة الذاتية لليوم فقط
        target_date = today
        if is_manager and not is_self_punch and item.get('date'):
            try:
                target_date = datetime.strptime(item['date'], '%Y-%m-%d').date()
            except ValueError:
                result['message'] = 'صيغة التاريخ غير صحيحة (YYYY-MM-DD)'
                results.append(result)
                continue

        # منع التكرار
        existing = Attendance.query.filter_by(empId=emp_id, createdAt=target_date).first()
        if existing:
            result['message'] = 'يوجد تسجيل حضور لهذا اليوم بالفعل'
            result['attendance'] = _attendance_to_dict(existing)
            results.append(result)
            continue

        # وقت الحضور
        try:
            check_in_time = _parse_time_or_none(item.get('checkInTime'), 'checkInTime') or datetime.now().time()
        except ValueError:
            result['message'] = 'صيغة وقت الدخول غير صحيحة (HH:MM أو HH:MM:SS)'
            results.append(result)
            continue

        # الحالة: البصمة الذاتية دائماً pending حتى اعتماد المدير
        if is_self_punch and can_self_punch:
            status = 'pending'
        elif is_manager:
            status = item.get('status', 'approved')
            if status not in ['pending', 'approved', 'rejected']:
                status = 'approved'
        else:
            status = 'pending'

        # إنشاء السجل
        new_attendance = Attendance(
            empId=emp_id,
            createdAt=target_date,
            checkInTime=check_in_time,
            checkInReason=item.get('checkInReason'),
            status=status,
            source='manual',
            created_by=user.username,
            created_by_user_id=user.id
        )

        try:
            db.session.add(new_attendance)
            db.session.commit()
            result['success'] = True
            result['message'] = (
                'تم تسجيل الحضور يدوياً وبانتظار الموافقة'
                if status == 'pending' else 'تم تسجيل الحضور بنجاح'
            )
            result['attendance'] = _attendance_to_dict(new_attendance)
        except Exception as e:
            db.session.rollback()
            result['message'] = 'فشل في حفظ السجل'

        results.append(result)

    # إحصائيات سريعة
    success_count = sum(1 for r in results if r['success'])
    payload = {
        'message': f'تم معالجة {len(results)} موظف، نجح {success_count}',
        'total': len(results),
        'success': success_count,
        'failed': len(results) - success_count,
        'results': results
    }
    # توافق تطبيق البصمة اليومية (يتوقع attendance في الجذر)
    if len(results) == 1 and results[0].get('attendance'):
        payload['attendance'] = results[0]['attendance']
    return jsonify(payload), 200 if success_count > 0 else 400


def _attendance_to_dict(att):
    # معلومات الموظف
    employee_info = None
    if hasattr(att, 'employee') and att.employee:
        emp = att.employee
        employee_info = {
            'id': emp.id,
            'fingerprint_id': emp.fingerprint_id,
            'full_name': emp.full_name,
            'employee_type': emp.employee_type,
            'branch_id': emp.branch_id,
            'department_id': emp.department_id,
            'position': emp.position
        }

    return {
        'id': att.id,
        'empId': att.empId,
        'date': att.createdAt.isoformat(),
        'checkInTime': att.checkInTime.isoformat() if att.checkInTime else None,
        'checkOutTime': att.checkOutTime.isoformat() if att.checkOutTime else None,
        'checkInReason': att.checkInReason,
        'checkOutReason': att.checkOutReason,
        'productionQuantity': att.productionQuantity,
        'status': att.status,
        'source': att.source if hasattr(att, 'source') else None,
        'created_by': att.created_by if hasattr(att, 'created_by') else None,
        'created_by_user_id': att.created_by_user_id if hasattr(att, 'created_by_user_id') else None,
        'employee': employee_info
    }

# Get Attendance by Employee ID (empId)
@attendance_bp.route('/api/attendances/employee/<int:empId>', methods=['GET'])
@token_required
def get_attendance_by_empId(user_id, empId):
    # جلب سجلات الحضور للموظف (ممكن ترتيبها من الأحدث للأقدم)
    attendances = (
        Attendance.query
        .filter_by(empId=empId)
        .order_by(Attendance.createdAt.desc(), Attendance.id.desc())
        .all()
    )

    if not attendances:
        return jsonify({'message': 'No attendance records found for this employee'}), 404

    result = []
    for att in attendances:
        result.append({
            'id': att.id,
            'empId': att.empId,
            'createdAt': att.createdAt.isoformat() if att.createdAt else None,
            'checkInTime': att.checkInTime.isoformat() if att.checkInTime else None,
            'checkOutTime': att.checkOutTime.isoformat() if att.checkOutTime else None,
            'checkInReason': att.checkInReason,
            'checkOutReason': att.checkOutReason,
            'productionQuantity': att.productionQuantity,
            'status': att.status if att.status is not None else 'approved'  # <-- الجديد
        })

    return jsonify(result), 200


# Get Attendance within Date Range (startDate to endDate)
@attendance_bp.route('/api/attendances/range', methods=['GET'])
@token_required
def get_attendance_by_date_range(user_id):
    start_date = request.args.get('startDate')
    end_date = request.args.get('endDate')

    if not start_date or not end_date:
        return jsonify({'message': 'Both startDate and endDate are required'}), 400

    try:
        start_date = datetime.strptime(start_date, '%Y-%m-%d')
        end_date = datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        return jsonify({'message': 'Invalid date format. Please use YYYY-MM-DD'}), 400

    attendances = Attendance.query.filter(
        Attendance.createdAt >= start_date,
        Attendance.createdAt <= end_date,
        or_(
            Attendance.status == 'approved',
            Attendance.status.is_(None)
        )
        ).all()

    if not attendances:
        return jsonify({'message': 'No attendance records found for the given date range'}), 404

    return jsonify([{
        'id': att.id,
        'empId': att.empId,
        'checkInTime': str(att.checkInTime),
        'checkOutTime': str(att.checkOutTime) if att.checkOutTime else None,
        'createdAt': str(att.createdAt)
    } for att in attendances]), 200
# Set Check-Out Time for Latest Attendance and Update Production Quantity

from datetime import datetime, date, time
from flask import request, jsonify
from app import db
from app.models import Attendance, Employee

def _parse_time_or_none(value, field_name):
    """يحاول تحويل HH:MM أو HH:MM:SS إلى time، وإلا يرفع خطأ."""
    if value in (None, "", "null"):
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(value.strip(), fmt).time()
        except ValueError:
            pass
    raise ValueError(field_name)

@attendance_bp.route('/api/attendances/checkout', methods=['POST'])
@token_required
def bulk_check_out(user):
    can_self_punch = user.can_self_manual_attendance()
    if user.user_type == 'employee' and not can_self_punch:
        return jsonify({'message': 'غير مسموح للموظف بتسجيل الانصراف حالياً'}), 403
    
    data = request.get_json() or {}
    
    employees_data = data.get('employees', [])
    if not employees_data:
        employees_data = [data]
    elif not isinstance(employees_data, list):
        return jsonify({'message': 'employees يجب أن تكون قائمة'}), 400

    if not employees_data:
        return jsonify({'message': 'لا توجد بيانات لتسجيل الانصراف'}), 400

    is_manager = user.user_type in [
        'super_admin', 'branch_head', 'branch_deputy',
        'department_head', 'department_deputy'
    ]

    accessible_emp_ids = None
    if is_manager:
        accessible_emp_ids = {e.id for e in user.get_accessible_employees()}

    results = []
    today = date.today()

    for idx, item in enumerate(employees_data):
        result = {'index': idx, 'success': False, 'message': '', 'attendance': None, 'swapPerformed': False}

        if can_self_punch and not is_manager:
            emp_id = user.employee_id
        elif is_manager:
            emp_id = item.get('empId')
        else:
            emp_id = user.employee_id if user.user_type == 'employee' else item.get('empId')
        if not emp_id:
            result['message'] = 'معرف الموظف مفقود'
            results.append(result)
            continue

        is_self_punch = bool(user.employee_id and emp_id == user.employee_id)

        if is_self_punch and not can_self_punch:
            result['message'] = 'غير مسموح: لا يمكنك تسجيل بصمتك بنفسك، يقوم مديرك الأعلى بذلك'
            results.append(result)
            continue

        if is_manager and not is_self_punch and accessible_emp_ids is not None and emp_id not in accessible_emp_ids:
            result['message'] = 'غير مسموح: الموظف خارج نطاق صلاحياتك'
            results.append(result)
            continue

        target_date = today
        if is_manager and not is_self_punch and item.get('date'):
            try:
                target_date = datetime.strptime(item['date'], '%Y-%m-%d').date()
            except ValueError:
                result['message'] = 'صيغة التاريخ غير صحيحة'
                results.append(result)
                continue

        # الفترة المفتوحة (آخر سجل بدون انصراف) إن وجدت، وإلا أول سجل في اليوم
        day_records = Attendance.query.filter_by(
            empId=emp_id, createdAt=target_date
        ).order_by(Attendance.id.desc()).all()
        att = next(
            (r for r in day_records
             if r.checkInTime and (not r.checkOutTime or str(r.checkOutTime) in ['00:00:00', '0:00:00'])),
            day_records[-1] if day_records else None,
        )
        if not att:
            result['message'] = 'لا يوجد سجل حضور لهذا اليوم'
            results.append(result)
            continue

        if att.checkOutTime and str(att.checkOutTime) not in ['00:00:00', '0:00:00']:
            result['message'] = f'تم تسجيل الانصراف مسبقًا: {att.checkOutTime}'
            result['attendance'] = _attendance_to_dict(att)
            results.append(result)
            continue

        # البصمة الذاتية لا تُضاف إلى سجل مرفوض (يراجعه المدير الأعلى)
        if is_self_punch and can_self_punch and att.status == 'rejected':
            result['message'] = 'سجل حضورك لهذا اليوم مرفوض، راجع مديرك الأعلى'
            result['attendance'] = _attendance_to_dict(att)
            results.append(result)
            continue

        try:
            check_out_time = _parse_time_or_none(item.get('checkOutTime'), 'checkOutTime') or datetime.now().time()
        except ValueError:
            result['message'] = 'صيغة وقت الانصراف غير صحيحة'
            results.append(result)
            continue

        swap_message = None
        if not att.checkInTime:
            att.checkInTime = check_out_time
            att.checkOutTime = None
            swap_message = "تم تسجيل وقت الدخول فقط"
        elif check_out_time < att.checkInTime:
            temp = att.checkInTime
            att.checkInTime = check_out_time
            att.checkOutTime = temp
            swap_message = f"تم تبديل الأوقات تلقائيًا"
            result['swapPerformed'] = True
        else:
            att.checkOutTime = check_out_time

        if item.get('checkOutReason'):
            att.checkOutReason = item['checkOutReason']
        if item.get('productionQuantity') is not None:
            try:
                att.productionQuantity = float(item['productionQuantity'])
            except (ValueError, TypeError):
                result['message'] = 'كمية الإنتاج يجب أن تكون رقم'
                results.append(result)
                continue

        if is_self_punch and can_self_punch:
            # البصمة الذاتية دائماً بانتظار موافقة من فوقه، حتى لو كان سجل اليوم معتمداً
            # (مثلاً دخول من جهاز البصمة): وقت الانصراف اليدوي لا ينزل معتمداً مباشرة.
            att.status = 'pending'
        elif is_manager:
            status = item.get('status', att.status or 'approved')
            if status in ['pending', 'approved', 'rejected']:
                att.status = status
        else:
            att.status = att.status or 'pending'

        # تسجيل التعديل اليدوي للخروج
        if att.source != 'manual':
            att.source = 'manual'
            att.created_by = user.username
            att.created_by_user_id = user.id

        try:
            db.session.commit()
            result['success'] = True
            result['message'] = swap_message or (
                'تم تسجيل الانصراف يدوياً وبانتظار الموافقة'
                if is_self_punch and can_self_punch and att.status == 'pending'
                else 'تم تسجيل الانصراف بنجاح'
            )
            result['attendance'] = _attendance_to_dict(att)
        except Exception:
            db.session.rollback()
            result['message'] = 'فشل في تحديث السجل'

        results.append(result)

    success_count = sum(1 for r in results if r['success'])
    payload = {
        'message': f'تم معالجة {len(results)} موظف، نجح {success_count}',
        'total': len(results),
        'success': success_count,
        'failed': len(results) - success_count,
        'results': results
    }
    if len(results) == 1 and results[0].get('attendance'):
        payload['attendance'] = results[0]['attendance']
    return jsonify(payload), 200 if success_count > 0 else 400

@attendance_bp.route('/api/fingerprint/check-in', methods=['POST'])
def fingerprint_check_in():
    data = request.get_json()
    if not data or 'fingerprint_id' not in data:
        return jsonify({
            'status': 'error',
            'message': 'Fingerprint ID is required'
        }), 400
    
    return jsonify(check_in_by_fingerprint(data['fingerprint_id']))

@attendance_bp.route('/api/fingerprint/check-out', methods=['POST'])
def fingerprint_check_out():
    data = request.get_json()
    if not data or 'fingerprint_id' not in data:
        return jsonify({
            'status': 'error',
            'message': 'Fingerprint ID is required'
        }), 400
    
    return jsonify(check_out_by_fingerprint(data['fingerprint_id']))

# @attendance_bp.route('/api/fingerprint/sync', methods=['POST'])
# def fingerprint_sync():
#     return sync_fingerprint_records()

# def sync_fingerprint_records():
#     """
#     مزامنة سجلات البصمة المحسّنة مع معالجة جميع السيناريوهات:
#     1. إضافة سجلات جديدة
#     2. تحديث سجلات موجودة (إضافة خروج لسجل دخول موجود)
#     3. معالجة بصمات متعددة في نفس اليوم
#     4. تجنب المزامنة المتكررة للبيانات نفسها
#     """
#     try:
#         data = request.get_json()
        
#         print("البيانات المستلمة:", data)
        
#         if not data or 'records' not in data:
#             return jsonify({
#                 'status': 'error',
#                 'message': 'No records provided for synchronization'
#             }), 400
        
#         records = data['records']
        
#         if not isinstance(records, list) or len(records) == 0:
#             return jsonify({
#                 'status': 'error',
#                 'message': 'Records must be provided as a non-empty list'
#             }), 400
        
#         results = {
#             'success': 0,
#             'updated': 0,
#             'failed': 0,
#             'skipped': 0,
#             'employees_processed': 0,
#             'days_processed': 0,
#             'details': [],
#             'processing_summary': []
#         }
        
#         # تجميع السجلات حسب الموظف والتاريخ
#         employee_date_records = {}
        
#         print(f"بدء معالجة {len(records)} سجل")
        
#         # المرحلة 1: معالجة السجلات الخام وتجميعها
#         for i, record in enumerate(records):
#             try:
#                 print(f"معالجة السجل {i+1}: {record}")
                
#                 if not all(k in record for k in ('fingerprint_id', 'timestamp')):
#                     results['failed'] += 1
#                     results['details'].append({
#                         'record_index': i,
#                         'record': record,
#                         'status': 'failed',
#                         'reason': 'Missing required fields (fingerprint_id, timestamp)'
#                     })
#                     continue
                
#                 fingerprint_id = str(record['fingerprint_id']).strip()
                
#                 # البحث عن الموظف
#                 employee = Employee.query.filter_by(fingerprint_id=fingerprint_id).first()
                
#                 if not employee:
#                     results['failed'] += 1
#                     results['details'].append({
#                         'record_index': i,
#                         'fingerprint_id': fingerprint_id,
#                         'status': 'failed',
#                         'reason': f'No employee found with fingerprint ID: {fingerprint_id}'
#                     })
#                     continue
                
#                 # تحويل الطابع الزمني
#                 try:
#                     if isinstance(record['timestamp'], str):
#                         record_time = datetime.strptime(record['timestamp'], "%Y-%m-%d %H:%M:%S")
#                     else:
#                         record_time = record['timestamp']
                    
#                     record_date = record_time.date()
#                     date_key = record_date.isoformat()
#                 except (ValueError, TypeError) as e:
#                     results['failed'] += 1
#                     results['details'].append({
#                         'record_index': i,
#                         'fingerprint_id': fingerprint_id,
#                         'status': 'failed',
#                         'reason': f'Invalid timestamp format: {record["timestamp"]} - {str(e)}'
#                     })
#                     continue
                
#                 # تجميع البصمات
#                 if employee.id not in employee_date_records:
#                     employee_date_records[employee.id] = {}
                
#                 if date_key not in employee_date_records[employee.id]:
#                     employee_date_records[employee.id][date_key] = {
#                         'employee': employee,
#                         'date': record_date,
#                         'fingerprint_id': fingerprint_id,
#                         'timestamps': []
#                     }
                
#                 employee_date_records[employee.id][date_key]['timestamps'].append({
#                     'time': record_time,
#                     'status': record.get('status', 0),
#                     'punch': record.get('punch', 0),
#                     'device_name': record.get('device_name', 'Unknown'),
#                     'original_index': i
#                 })
                
#             except Exception as e:
#                 results['failed'] += 1
#                 results['details'].append({
#                     'record_index': i,
#                     'status': 'error',
#                     'reason': f'Processing error: {str(e)}'
#                 })
#                 print(f"خطأ في معالجة السجل {i}: {str(e)}")
        
#         print(f"تم تجميع السجلات لـ {len(employee_date_records)} موظف")
        
#         # المرحلة 2: معالجة البصمات بذكاء
#         for emp_id, date_records in employee_date_records.items():
#             employee_name = None
            
#             for date_key, day_data in date_records.items():
#                 try:
#                     employee = day_data['employee']
#                     employee_name = employee.full_name
#                     record_date = day_data['date']
#                     timestamps = day_data['timestamps']
#                     fingerprint_id = day_data['fingerprint_id']
                    
#                     if len(timestamps) == 0:
#                         continue
                    
#                     # ترتيب البصمات زمنياً
#                     timestamps.sort(key=lambda x: x['time'])
                    
#                     print(f"معالجة الموظف {employee_name} ({fingerprint_id}) - التاريخ {date_key}: {len(timestamps)} بصمة")
                    
#                     # البحث عن السجل الموجود لهذا الموظف في هذا اليوم
#                     existing_attendance = Attendance.query.filter(
#                         Attendance.empId == emp_id,
#                         cast(Attendance.createdAt, Date) == record_date
#                     ).first()
                    
#                     # استخراج أول وآخر بصمة
#                     first_timestamp = timestamps[0]
#                     last_timestamp = timestamps[-1] if len(timestamps) > 1 else None
                    
#                     # تحديد أوقات الدخول والخروج
#                     check_in_time = first_timestamp['time'].time()
#                     check_in_datetime = first_timestamp['time']
#                     check_out_time = None
#                     check_out_datetime = None
                    
#                     if last_timestamp and len(timestamps) > 1:
#                         time_diff = (last_timestamp['time'] - first_timestamp['time']).total_seconds()
#                         if time_diff > 300:  # أكثر من 5 دقائق
#                             check_out_time = last_timestamp['time'].time()
#                             check_out_datetime = last_timestamp['time']
                    
#                     # معالجة السيناريوهات المختلفة
#                     if existing_attendance is None:
#                         # السيناريو 1: لا يوجد سجل سابق - إنشاء سجل جديد
#                         attendance = Attendance(
#                             empId=employee.id,
#                             checkInTime=check_in_time,
#                             createdAt=check_in_datetime,
#                             checkInReason=f'Fingerprint sync - first of {len(timestamps)} records',
#                             checkOutTime=check_out_time,
#                             checkOutReason=f'Fingerprint sync - last of {len(timestamps)} records' if check_out_time else None
#                         )
                        
#                         db.session.add(attendance)
#                         results['success'] += 1
#                         action = 'created'
                        
#                         print(f"✓ تم إنشاء سجل جديد للموظف {employee_name}")
                        
#                     else:
#                         # السيناريو 2: يوجد سجل سابق
#                         action = 'no_change'
                        
#                         # فحص ما إذا كنا بحاجة للتحديث
#                         need_update = False
#                         update_reasons = []
                        
#                         # التحقق من وقت الدخول - القاعدة: دائماً أقدم وقت دخول
#                         if existing_attendance.checkInTime != check_in_time:
#                             # مقارنة أوقات الدخول - نأخذ الأقدم دائماً
#                             existing_check_in_datetime = datetime.combine(record_date, existing_attendance.checkInTime)
                            
#                             if check_in_datetime < existing_check_in_datetime:
#                                 # الوقت الجديد أقدم - نحديث
#                                 old_time = existing_attendance.checkInTime.strftime("%H:%M:%S")
#                                 existing_attendance.checkInTime = check_in_time
#                                 existing_attendance.createdAt = check_in_datetime
#                                 existing_attendance.checkInReason = f'Fingerprint sync - checkin updated to earliest time from {len(timestamps)} records'
#                                 need_update = True
#                                 update_reasons.append(f'تحديث وقت الدخول إلى الأقدم: من {old_time} إلى {check_in_time.strftime("%H:%M:%S")}')
#                             elif check_in_datetime > existing_check_in_datetime:
#                                 # الوقت الجديد أحدث - نبقي على الموجود الأقدم
#                                 print(f"  - تم تجاهل وقت دخول أحدث للموظف {employee_name}: الجديد {check_in_time.strftime('%H:%M:%S')} > الموجود {existing_attendance.checkInTime.strftime('%H:%M:%S')}")
#                             else:
#                                 # نفس الوقت - لا حاجة للتحديث
#                                 print(f"  - وقت الدخول مطابق للموجود للموظف {employee_name}: {check_in_time.strftime('%H:%M:%S')}")
                        
#                         # التحقق من وقت الخروج - القاعدة: دائماً آخر وقت خروج
#                         if check_out_time is not None:
#                             if existing_attendance.checkOutTime is None:
#                                 # إضافة وقت خروج جديد
#                                 existing_attendance.checkOutTime = check_out_time
#                                 existing_attendance.checkOutReason = f'Fingerprint sync - checkout added from {len(timestamps)} records'
#                                 need_update = True
#                                 update_reasons.append(f'إضافة وقت الخروج: {check_out_time.strftime("%H:%M:%S")}')
#                             elif existing_attendance.checkOutTime != check_out_time:
#                                 # مقارنة أوقات الخروج - نأخذ الأحدث دائماً
#                                 existing_check_out_datetime = datetime.combine(record_date, existing_attendance.checkOutTime)
                                
#                                 if check_out_datetime > existing_check_out_datetime:
#                                     # الوقت الجديد أحدث - نحديث
#                                     old_time = existing_attendance.checkOutTime.strftime("%H:%M:%S")
#                                     existing_attendance.checkOutTime = check_out_time
#                                     existing_attendance.checkOutReason = f'Fingerprint sync - checkout updated to latest time from {len(timestamps)} records'
#                                     need_update = True
#                                     update_reasons.append(f'تحديث وقت الخروج إلى الأحدث: من {old_time} إلى {check_out_time.strftime("%H:%M:%S")}')
#                                 elif check_out_datetime < existing_check_out_datetime:
#                                     # الوقت الجديد أقدم - نبقي على الموجود الأحدث
#                                     print(f"  - تم تجاهل وقت خروج أقدم للموظف {employee_name}: الجديد {check_out_time.strftime('%H:%M:%S')} < الموجود {existing_attendance.checkOutTime.strftime('%H:%M:%S')}")
#                                 else:
#                                     # نفس الوقت - لا حاجة للتحديث
#                                     print(f"  - وقت الخروج مطابق للموجود للموظف {employee_name}: {check_out_time.strftime('%H:%M:%S')}")
                        
#                         if need_update:
#                             results['updated'] += 1
#                             action = 'updated'
#                             print(f"✓ تم تحديث سجل الموظف {employee_name}: {', '.join(update_reasons)}")
#                         else:
#                             results['skipped'] += 1
#                             action = 'skipped'
#                             print(f"- تم تجاهل سجل الموظف {employee_name}: لا توجد تحديثات مطلوبة")
                    
#                     # إضافة تفاصيل العملية
#                     processing_info = {
#                         'employee_id': employee.id,
#                         'employee_name': employee.full_name,
#                         'fingerprint_id': fingerprint_id,
#                         'date': date_key,
#                         'action': action,
#                         'status': 'success',
#                         'total_fingerprints': len(timestamps),
#                         'check_in_time': check_in_time.strftime("%H:%M:%S"),
#                         'check_out_time': check_out_time.strftime("%H:%M:%S") if check_out_time else None,
#                         'all_timestamps': [ts['time'].strftime("%H:%M:%S") for ts in timestamps],
#                         'had_existing_record': existing_attendance is not None
#                     }
                    
#                     results['processing_summary'].append(processing_info)
                    
#                 except Exception as e:
#                     error_msg = f"خطأ في معالجة الموظف {employee_name or emp_id} في التاريخ {date_key}: {str(e)}"
#                     print(error_msg)
#                     results['failed'] += 1
#                     results['details'].append({
#                         'employee_id': emp_id,
#                         'date': date_key,
#                         'status': 'error',
#                         'reason': error_msg
#                     })
        
#         # إحصائيات العملية
#         results['employees_processed'] = len(employee_date_records)
#         results['days_processed'] = sum(len(date_records) for date_records in employee_date_records.values())
        
#         # حفظ التغييرات في قاعدة البيانات
#         try:
#             db.session.commit()
#             print(f"تم حفظ جميع التغييرات في قاعدة البيانات")
#         except Exception as e:
#             db.session.rollback()
#             print(f"خطأ في حفظ قاعدة البيانات: {str(e)}")
#             return jsonify({
#                 'status': 'error',
#                 'message': f'Database commit failed: {str(e)}',
#                 'partial_results': results
#             }), 500
        
#         # إعداد رسالة النجاح
#         success_message = f'تمت معالجة سجلات الحضور: '
#         success_message += f'{results["success"]} سجل جديد، '
#         success_message += f'{results["updated"]} سجل محدث، '
#         success_message += f'{results["skipped"]} سجل تم تجاهله، '
#         success_message += f'{results["failed"]} فشل، '
#         success_message += f'{results["employees_processed"]} موظف، '
#         success_message += f'{results["days_processed"]} يوم'
        
#         print("انتهاء المعالجة بنجاح")
#         print(f"الملخص: {success_message}")
        
#         return jsonify({
#             'status': 'success',
#             'message': success_message,
#             'results': results
#         }), 200
        
#     except Exception as e:
#         error_msg = f"خطأ عام في معالجة طلب المزامنة: {str(e)}"
#         print(error_msg)
#         return jsonify({
#             'status': 'error',
#             'message': error_msg
#         }), 500


@attendance_bp.route('/api/fingerprint/sync', methods=['POST'])
def fingerprint_sync():
    return sync_fingerprint_records()


@attendance_bp.route('/api/fingerprint/sync-excel', methods=['POST'])
def fingerprint_sync_excel():
    """
    استيراد سجلات البصمات من ملف Excel ومزامنتها مع قاعدة البيانات.

    يتوقع الملف عمودين على الأقل:
    - رقم البصمة (fingerprint_id): رقم بصمة الموظف
    - التاريخ والوقت (timestamp): بصيغة YYYY-MM-DD HH:MM:SS أو أي صيغة يفهمها pandas

    يمكن أن تكون أسماء الأعمدة:
    - fingerprint_id أو Fingerprint ID أو رقم البصمة أو ID أو No. أو الرقم
    - timestamp أو Timestamp أو Date Time أو التاريخ أو datetime أو date_time
    """
    try:
        import pandas as pd
        import io
    except ImportError:
        return jsonify({
            'status': 'error',
            'message': 'مكتبة pandas غير مثبتة. قم بتشغيل: pip install pandas openpyxl'
        }), 500

    if 'file' not in request.files:
        return jsonify({
            'status': 'error',
            'message': 'لم يتم إرسال ملف. يجب إرسال الملف بالمفتاح "file"'
        }), 400

    file = request.files['file']

    if file.filename == '':
        return jsonify({
            'status': 'error',
            'message': 'لم يتم اختيار ملف'
        }), 400

    filename_lower = file.filename.lower()
    if not (filename_lower.endswith('.xlsx') or filename_lower.endswith('.xls') or filename_lower.endswith('.csv')):
        return jsonify({
            'status': 'error',
            'message': 'صيغة الملف غير مدعومة. يرجى رفع ملف Excel (.xlsx, .xls) أو CSV (.csv)'
        }), 400

    try:
        file_bytes = file.read()
        if filename_lower.endswith('.csv'):
            df = pd.read_csv(io.BytesIO(file_bytes))
        else:
            df = pd.read_excel(io.BytesIO(file_bytes))
    except Exception as e:
        return jsonify({
            'status': 'error',
            'message': f'تعذّر قراءة الملف: {str(e)}'
        }), 400

    if df.empty:
        return jsonify({
            'status': 'error',
            'message': 'الملف فارغ'
        }), 400

    # --- تحديد أعمدة fingerprint_id و timestamp ---
    columns_lower = {col.strip().lower(): col for col in df.columns}

    fingerprint_col = None
    for candidate in ['fingerprint_id', 'fingerprint id', 'رقم البصمة', 'id', 'no.', 'no', 'الرقم', 'emp_id', 'employee_id']:
        if candidate in columns_lower:
            fingerprint_col = columns_lower[candidate]
            break

    timestamp_col = None
    for candidate in ['timestamp', 'date time', 'date_time', 'datetime', 'التاريخ والوقت', 'التاريخ', 'الوقت', 'time', 'check time', 'punch time']:
        if candidate in columns_lower:
            timestamp_col = columns_lower[candidate]
            break

    if fingerprint_col is None or timestamp_col is None:
        return jsonify({
            'status': 'error',
            'message': (
                f'لم يتم العثور على الأعمدة المطلوبة. '
                f'أعمدة الملف: {list(df.columns)}. '
                f'يجب أن يحتوي الملف على عمود رقم البصمة وعمود التاريخ والوقت.'
            )
        }), 400

    # --- تحويل البيانات إلى قائمة السجلات ---
    records = []
    parse_errors = []
    for i, row in df.iterrows():
        raw_fp = row[fingerprint_col]
        raw_ts = row[timestamp_col]

        if pd.isna(raw_fp) or pd.isna(raw_ts):
            parse_errors.append({'row': i + 2, 'reason': 'قيمة فارغة في رقم البصمة أو التاريخ'})
            continue

        fingerprint_id = str(raw_fp).strip()
        # إزالة .0 إن وجدت (من أرقام صحيحة تقرأ كـ float)
        if fingerprint_id.endswith('.0'):
            fingerprint_id = fingerprint_id[:-2]

        try:
            if isinstance(raw_ts, str):
                # محاولة تحليل الصيغة الشائعة أولاً
                for fmt in ('%Y-%m-%d %H:%M:%S', '%Y/%m/%d %H:%M:%S',
                            '%d/%m/%Y %H:%M:%S', '%d-%m-%Y %H:%M:%S',
                            '%m/%d/%Y %H:%M:%S', '%Y-%m-%d %H:%M',
                            '%d/%m/%Y %H:%M', '%d-%m-%Y %H:%M'):
                    try:
                        ts = datetime.strptime(raw_ts.strip(), fmt)
                        break
                    except ValueError:
                        continue
                else:
                    ts = pd.to_datetime(raw_ts).to_pydatetime()
            else:
                ts = pd.to_datetime(raw_ts).to_pydatetime()
        except Exception:
            parse_errors.append({'row': i + 2, 'fingerprint_id': fingerprint_id, 'reason': f'تنسيق تاريخ غير صالح: {raw_ts}'})
            continue

        records.append({
            'fingerprint_id': fingerprint_id,
            'timestamp': ts.strftime('%Y-%m-%d %H:%M:%S')
        })

    if not records:
        return jsonify({
            'status': 'error',
            'message': 'لا توجد سجلات صالحة في الملف',
            'parse_errors': parse_errors
        }), 400

    print(f"تم استخراج {len(records)} سجل من ملف Excel")

    # --- إعادة استخدام منطق sync_fingerprint_records مباشرة ---
    from datetime import date as date_type
    from sqlalchemy import cast, Date

    results = {
        'success': 0,
        'updated': 0,
        'failed': 0,
        'skipped': 0,
        'employees_processed': 0,
        'details': [],
        'parse_errors': parse_errors
    }

    employee_date_records = {}

    for i, record in enumerate(records):
        try:
            fingerprint_id = str(record['fingerprint_id']).strip()
            employee = Employee.query.filter_by(fingerprint_id=fingerprint_id).filter(Employee.is_active == True).first()

            if not employee:
                results['failed'] += 1
                results['details'].append({
                    'record_index': i,
                    'fingerprint_id': fingerprint_id,
                    'status': 'failed',
                    'reason': f'لا يوجد موظف برقم بصمة: {fingerprint_id}'
                })
                continue

            record_time = datetime.strptime(record['timestamp'], '%Y-%m-%d %H:%M:%S')
            record_date = record_time.date()
            date_key = record_date.isoformat()

            if employee.id not in employee_date_records:
                employee_date_records[employee.id] = {}

            if date_key not in employee_date_records[employee.id]:
                employee_date_records[employee.id][date_key] = {
                    'employee': employee,
                    'date': record_date,
                    'fingerprint_id': fingerprint_id,
                    'timestamps': []
                }

            employee_date_records[employee.id][date_key]['timestamps'].append({
                'time': record_time,
                'original_index': i
            })

        except Exception as e:
            results['failed'] += 1
            results['details'].append({
                'record_index': i,
                'status': 'error',
                'reason': f'خطأ في المعالجة: {str(e)}'
            })

    for emp_id, date_records in employee_date_records.items():
        employee_name = None

        for date_key, day_data in date_records.items():
            try:
                employee = day_data['employee']
                employee_name = employee.full_name
                record_date = day_data['date']
                timestamps = day_data['timestamps']
                fingerprint_id = day_data['fingerprint_id']

                if not timestamps:
                    continue

                timestamps.sort(key=lambda x: x['time'])

                existing_attendance = Attendance.query.filter(
                    Attendance.empId == emp_id,
                    cast(Attendance.createdAt, Date) == record_date
                ).first()

                for ts_data in timestamps:
                    record_time = ts_data['time']

                    if existing_attendance is None:
                        attendance = Attendance(
                            empId=employee.id,
                            checkInTime=record_time.time(),
                            createdAt=record_time,
                            checkInReason=f'Excel sync - Check-in at {record_time.strftime("%H:%M:%S")}',
                            source='fingerprint'
                        )
                        db.session.add(attendance)
                        existing_attendance = attendance
                        results['success'] += 1
                        results['details'].append({
                            'employee_id': employee.id,
                            'employee_name': employee.full_name,
                            'fingerprint_id': fingerprint_id,
                            'date': date_key,
                            'action': 'created_check_in',
                            'time': record_time.strftime('%H:%M:%S'),
                            'status': 'success'
                        })

                    else:
                        existing_check_in_datetime = datetime.combine(record_date, existing_attendance.checkInTime)

                        if record_time < existing_check_in_datetime:
                            old_time = existing_attendance.checkInTime.strftime('%H:%M:%S')
                            existing_attendance.checkInTime = record_time.time()
                            existing_attendance.createdAt = record_time
                            existing_attendance.checkInReason = 'Excel sync - Check-in updated to earlier time'
                            results['updated'] += 1
                            results['details'].append({
                                'employee_id': employee.id,
                                'employee_name': employee.full_name,
                                'fingerprint_id': fingerprint_id,
                                'date': date_key,
                                'action': 'updated_check_in_earlier',
                                'old_time': old_time,
                                'new_time': record_time.strftime('%H:%M:%S'),
                                'status': 'success'
                            })

                        else:
                            time_diff = (record_time - existing_check_in_datetime).total_seconds()

                            if time_diff > 300:
                                if existing_attendance.checkOutTime is None:
                                    existing_attendance.checkOutTime = record_time.time()
                                    existing_attendance.checkOutReason = f'Excel sync - Check-out at {record_time.strftime("%H:%M:%S")}'
                                    results['updated'] += 1
                                    results['details'].append({
                                        'employee_id': employee.id,
                                        'employee_name': employee.full_name,
                                        'fingerprint_id': fingerprint_id,
                                        'date': date_key,
                                        'action': 'added_check_out',
                                        'time': record_time.strftime('%H:%M:%S'),
                                        'status': 'success'
                                    })

                                else:
                                    existing_check_out_datetime = datetime.combine(record_date, existing_attendance.checkOutTime)

                                    if record_time > existing_check_out_datetime:
                                        old_time = existing_attendance.checkOutTime.strftime('%H:%M:%S')
                                        existing_attendance.checkOutTime = record_time.time()
                                        existing_attendance.checkOutReason = 'Excel sync - Check-out updated to later time'
                                        results['updated'] += 1
                                        results['details'].append({
                                            'employee_id': employee.id,
                                            'employee_name': employee.full_name,
                                            'fingerprint_id': fingerprint_id,
                                            'date': date_key,
                                            'action': 'updated_check_out_later',
                                            'old_time': old_time,
                                            'new_time': record_time.strftime('%H:%M:%S'),
                                            'status': 'success'
                                        })
                                    else:
                                        results['skipped'] += 1
                                        results['details'].append({
                                            'employee_id': employee.id,
                                            'employee_name': employee.full_name,
                                            'fingerprint_id': fingerprint_id,
                                            'date': date_key,
                                            'action': 'skipped_older_checkout',
                                            'time': record_time.strftime('%H:%M:%S'),
                                            'status': 'skipped'
                                        })
                            else:
                                results['skipped'] += 1
                                results['details'].append({
                                    'employee_id': employee.id,
                                    'employee_name': employee.full_name,
                                    'fingerprint_id': fingerprint_id,
                                    'date': date_key,
                                    'action': 'skipped_duplicate',
                                    'time': record_time.strftime('%H:%M:%S'),
                                    'reason': 'Too close to check-in (< 5 min)',
                                    'status': 'skipped'
                                })

            except Exception as e:
                import traceback
                error_msg = f'خطأ في معالجة الموظف {employee_name or emp_id} في التاريخ {date_key}: {str(e)}'
                print(error_msg)
                print(traceback.format_exc())
                results['failed'] += 1
                results['details'].append({
                    'employee_id': emp_id,
                    'date': date_key,
                    'status': 'error',
                    'reason': error_msg
                })

    results['employees_processed'] = len(employee_date_records)
    results['total_rows_in_file'] = len(df)
    results['valid_rows_parsed'] = len(records)

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        import traceback
        print(traceback.format_exc())
        return jsonify({
            'status': 'error',
            'message': f'فشل حفظ البيانات: {str(e)}',
            'partial_results': results
        }), 500

    success_message = (
        f'تمت معالجة ملف Excel: '
        f'{results["success"]} سجل جديد، '
        f'{results["updated"]} سجل محدث، '
        f'{results["skipped"]} تم تجاهله، '
        f'{results["failed"]} فشل'
    )

    return jsonify({
        'status': 'success',
        'message': success_message,
        'results': results
    }), 200


def ingest_fingerprint_records(records):
    """
    معالجة قائمة سجلات بصمة (مشتركة بين /api/fingerprint/sync و ADMS).

    records: list[dict] بمفاتيح fingerprint_id, timestamp، واختياري status/punch/device_name

    العوائد:
        (payload: dict, http_status: int) — بدون jsonify حتى يستدعيه أي مصدر
    """
    try:
        if not isinstance(records, list) or len(records) == 0:
            return {
                'status': 'error',
                'message': 'Records must be provided as a non-empty list'
            }, 400

        results = {
            'success': 0,
            'updated': 0,
            'failed': 0,
            'skipped': 0,
            'employees_processed': 0,
            'details': []
        }
        
        # تجميع السجلات حسب الموظف والتاريخ
        employee_date_records = {}
        
        print(f"بدء معالجة {len(records)} سجل")
        
        # المرحلة 1: معالجة السجلات الخام وتجميعها
        for i, record in enumerate(records):
            try:
                print(f"معالجة السجل {i+1}: {record}")
                
                if not all(k in record for k in ('fingerprint_id', 'timestamp')):
                    results['failed'] += 1
                    results['details'].append({
                        'record_index': i,
                        'record': record,
                        'status': 'failed',
                        'reason': 'Missing required fields (fingerprint_id, timestamp)'
                    })
                    continue
                
                fingerprint_id = str(record['fingerprint_id']).strip()

                # البحث عن الموظف المفعّل فقط
                employee = Employee.query.filter_by(fingerprint_id=fingerprint_id).filter(Employee.is_active == True).first()

                if not employee:
                    results['failed'] += 1
                    results['details'].append({
                        'record_index': i,
                        'fingerprint_id': fingerprint_id,
                        'status': 'failed',
                        'reason': f'No employee found with fingerprint ID: {fingerprint_id}'
                    })
                    continue
                
                # تحويل الطابع الزمني
                try:
                    if isinstance(record['timestamp'], str):
                        record_time = datetime.strptime(record['timestamp'], "%Y-%m-%d %H:%M:%S")
                    else:
                        record_time = record['timestamp']
                    
                    record_date = record_time.date()
                    date_key = record_date.isoformat()
                except (ValueError, TypeError) as e:
                    results['failed'] += 1
                    results['details'].append({
                        'record_index': i,
                        'fingerprint_id': fingerprint_id,
                        'status': 'failed',
                        'reason': f'Invalid timestamp format: {record["timestamp"]} - {str(e)}'
                    })
                    continue
                
                # تجميع البصمات
                if employee.id not in employee_date_records:
                    employee_date_records[employee.id] = {}
                
                if date_key not in employee_date_records[employee.id]:
                    employee_date_records[employee.id][date_key] = {
                        'employee': employee,
                        'date': record_date,
                        'fingerprint_id': fingerprint_id,
                        'timestamps': []
                    }
                
                employee_date_records[employee.id][date_key]['timestamps'].append({
                    'time': record_time,
                    'status': record.get('status', 0),
                    'punch': record.get('punch', 0),
                    'device_name': record.get('device_name', 'Unknown'),
                    'original_index': i
                })
                
            except Exception as e:
                results['failed'] += 1
                results['details'].append({
                    'record_index': i,
                    'status': 'error',
                    'reason': f'Processing error: {str(e)}'
                })
                print(f"خطأ في معالجة السجل {i}: {str(e)}")
        
        print(f"تم تجميع السجلات لـ {len(employee_date_records)} موظف")
        
        # المرحلة 2: معالجة البصمات بذكاء - سجل واحد في كل مرة
        for emp_id, date_records in employee_date_records.items():
            employee_name = None
            
            for date_key, day_data in date_records.items():
                try:
                    employee = day_data['employee']
                    employee_name = employee.full_name
                    record_date = day_data['date']
                    timestamps = day_data['timestamps']
                    fingerprint_id = day_data['fingerprint_id']
                    
                    if len(timestamps) == 0:
                        continue
                    
                    # ترتيب البصمات زمنياً
                    timestamps.sort(key=lambda x: x['time'])
                    
                    print(f"\n{'='*60}")
                    print(f"معالجة الموظف: {employee_name} ({fingerprint_id})")
                    print(f"التاريخ: {date_key}")
                    print(f"عدد البصمات في هذه الدفعة: {len(timestamps)}")
                    for idx, ts in enumerate(timestamps):
                        print(f"  البصمة {idx+1}: {ts['time'].strftime('%H:%M:%S')}")
                    
                    # البحث عن السجل الموجود لهذا الموظف في هذا اليوم
                    existing_attendance = Attendance.query.filter(
                        Attendance.empId == emp_id,
                        cast(Attendance.createdAt, Date) == record_date
                    ).first()
                    
                    # معالجة كل بصمة على حدة
                    for ts_data in timestamps:
                        record_time = ts_data['time']
                        
                        if existing_attendance is None:
                            # ═══════════════════════════════════════════════════════
                            # السيناريو 1: لا يوجد سجل اليوم → إنشاء سجل دخول جديد
                            # ═══════════════════════════════════════════════════════
                            attendance = Attendance(
                                empId=employee.id,
                                checkInTime=record_time.time(),
                                createdAt=record_time,
                                checkInReason=f'Fingerprint sync - Check-in at {record_time.strftime("%H:%M:%S")}',
                                source='fingerprint'
                            )
                            
                            db.session.add(attendance)
                            existing_attendance = attendance
                            results['success'] += 1
                            
                            print(f"✓ تم إنشاء سجل دخول جديد: {record_time.strftime('%H:%M:%S')}")
                            
                            results['details'].append({
                                'employee_id': employee.id,
                                'employee_name': employee.full_name,
                                'fingerprint_id': fingerprint_id,
                                'date': date_key,
                                'action': 'created_check_in',
                                'time': record_time.strftime("%H:%M:%S"),
                                'status': 'success'
                            })
                            
                        else:
                            # يوجد سجل مسبق - نحتاج لتحديد ماذا نفعل بهذه البصمة
                            
                            # ═══════════════════════════════════════════════════════
                            # التحقق 1: هل وقت البصمة الجديدة أقدم من الدخول الحالي؟
                            # ═══════════════════════════════════════════════════════
                            existing_check_in_datetime = datetime.combine(record_date, existing_attendance.checkInTime)
                            
                            if record_time < existing_check_in_datetime:
                                # البصمة الجديدة أقدم من الدخول الحالي → تحديث الدخول
                                old_time = existing_attendance.checkInTime.strftime("%H:%M:%S")
                                existing_attendance.checkInTime = record_time.time()
                                existing_attendance.createdAt = record_time
                                existing_attendance.checkInReason = f'Fingerprint sync - Check-in updated to earlier time'
                                results['updated'] += 1
                                
                                print(f"✓ تم تحديث وقت الدخول للأقدم: من {old_time} إلى {record_time.strftime('%H:%M:%S')}")
                                
                                results['details'].append({
                                    'employee_id': employee.id,
                                    'employee_name': employee.full_name,
                                    'fingerprint_id': fingerprint_id,
                                    'date': date_key,
                                    'action': 'updated_check_in_earlier',
                                    'old_time': old_time,
                                    'new_time': record_time.strftime("%H:%M:%S"),
                                    'status': 'success'
                                })
                                
                            else:
                                # ═══════════════════════════════════════════════════════
                                # السيناريو 2: البصمة الجديدة أحدث من الدخول
                                # نحتاج لتحديد: هل هي خروج أم تحديث للخروج؟
                                # ═══════════════════════════════════════════════════════
                                
                                # حساب الفرق الزمني بين البصمة الجديدة والدخول
                                time_diff = (record_time - existing_check_in_datetime).total_seconds()
                                
                                # إذا كان الفرق أكثر من 5 دقائق، نعتبرها خروج
                                if time_diff > 300:  # 5 دقائق
                                    
                                    if existing_attendance.checkOutTime is None:
                                        # ═══════════════════════════════════════════════════
                                        # السيناريو 2أ: يوجد دخول فقط → إضافة خروج
                                        # ═══════════════════════════════════════════════════
                                        existing_attendance.checkOutTime = record_time.time()
                                        existing_attendance.checkOutReason = f'Fingerprint sync - Check-out at {record_time.strftime("%H:%M:%S")}'
                                        results['updated'] += 1
                                        
                                        print(f"✓ تم إضافة وقت خروج: {record_time.strftime('%H:%M:%S')}")
                                        
                                        results['details'].append({
                                            'employee_id': employee.id,
                                            'employee_name': employee.full_name,
                                            'fingerprint_id': fingerprint_id,
                                            'date': date_key,
                                            'action': 'added_check_out',
                                            'time': record_time.strftime("%H:%M:%S"),
                                            'status': 'success'
                                        })
                                        
                                    else:
                                        # ═══════════════════════════════════════════════════
                                        # السيناريو 2ب: يوجد دخول وخروج → تحديث الخروج للأحدث
                                        # ═══════════════════════════════════════════════════
                                        existing_check_out_datetime = datetime.combine(record_date, existing_attendance.checkOutTime)
                                        
                                        if record_time > existing_check_out_datetime:
                                            # البصمة الجديدة أحدث من الخروج الحالي → تحديث
                                            old_time = existing_attendance.checkOutTime.strftime("%H:%M:%S")
                                            existing_attendance.checkOutTime = record_time.time()
                                            existing_attendance.checkOutReason = f'Fingerprint sync - Check-out updated to later time'
                                            results['updated'] += 1
                                            
                                            print(f"✓ تم تحديث وقت الخروج للأحدث: من {old_time} إلى {record_time.strftime('%H:%M:%S')}")
                                            
                                            results['details'].append({
                                                'employee_id': employee.id,
                                                'employee_name': employee.full_name,
                                                'fingerprint_id': fingerprint_id,
                                                'date': date_key,
                                                'action': 'updated_check_out_later',
                                                'old_time': old_time,
                                                'new_time': record_time.strftime("%H:%M:%S"),
                                                'status': 'success'
                                            })
                                            
                                        else:
                                            # البصمة الجديدة أقدم من الخروج الحالي → تجاهل
                                            results['skipped'] += 1
                                            print(f"- تم تجاهل بصمة: {record_time.strftime('%H:%M:%S')} (أقدم من الخروج الموجود {existing_attendance.checkOutTime.strftime('%H:%M:%S')})")
                                            
                                            results['details'].append({
                                                'employee_id': employee.id,
                                                'employee_name': employee.full_name,
                                                'fingerprint_id': fingerprint_id,
                                                'date': date_key,
                                                'action': 'skipped_older_checkout',
                                                'time': record_time.strftime("%H:%M:%S"),
                                                'reason': 'Older than existing checkout',
                                                'status': 'skipped'
                                            })
                                else:
                                    # الفرق أقل من 5 دقائق → تجاهل (بصمة متكررة)
                                    results['skipped'] += 1
                                    print(f"- تم تجاهل بصمة: {record_time.strftime('%H:%M:%S')} (قريبة جداً من الدخول)")
                                    
                                    results['details'].append({
                                        'employee_id': employee.id,
                                        'employee_name': employee.full_name,
                                        'fingerprint_id': fingerprint_id,
                                        'date': date_key,
                                        'action': 'skipped_duplicate',
                                        'time': record_time.strftime("%H:%M:%S"),
                                        'reason': 'Too close to check-in time (< 5 min)',
                                        'status': 'skipped'
                                    })
                    
                    print(f"{'='*60}\n")
                    
                except Exception as e:
                    error_msg = f"خطأ في معالجة الموظف {employee_name or emp_id} في التاريخ {date_key}: {str(e)}"
                    print(error_msg)
                    import traceback
                    print(traceback.format_exc())
                    results['failed'] += 1
                    results['details'].append({
                        'employee_id': emp_id,
                        'date': date_key,
                        'status': 'error',
                        'reason': error_msg
                    })
        
        # إحصائيات العملية
        results['employees_processed'] = len(employee_date_records)
        
        # حفظ التغييرات في قاعدة البيانات
        try:
            db.session.commit()
            print(f"\n✓ تم حفظ جميع التغييرات في قاعدة البيانات")
        except Exception as e:
            db.session.rollback()
            print(f"\n✗ خطأ في حفظ قاعدة البيانات: {str(e)}")
            import traceback
            print(traceback.format_exc())
            return {
                'status': 'error',
                'message': f'Database commit failed: {str(e)}',
                'partial_results': results
            }, 500
        
        # إعداد رسالة النجاح
        success_message = f'تمت معالجة سجلات الحضور: '
        success_message += f'{results["success"]} سجل جديد، '
        success_message += f'{results["updated"]} سجل محدث، '
        success_message += f'{results["skipped"]} سجل تم تجاهله، '
        success_message += f'{results["failed"]} فشل'
        
        print("\n" + "="*60)
        print("✓ انتهاء المعالجة بنجاح")
        print(f"الملخص: {success_message}")
        print("="*60)
        
        return {
            'status': 'success',
            'message': success_message,
            'results': results
        }, 200
        
    except Exception as e:
        error_msg = f"خطأ عام في معالجة طلب المزامنة: {str(e)}"
        print(error_msg)
        import traceback
        print(traceback.format_exc())
        return {
            'status': 'error',
            'message': error_msg
        }, 500


def sync_fingerprint_records():
    """
    مزامنة سجلات البصمة عبر JSON (مسار Pull الحالي).
    يحافظ على نفس عقد /api/fingerprint/sync.
    """
    try:
        data = request.get_json()

        print("البيانات المستلمة:", data)

        if not data or 'records' not in data:
            return jsonify({
                'status': 'error',
                'message': 'No records provided for synchronization'
            }), 400

        records = data['records']
        payload, code = ingest_fingerprint_records(records)
        return jsonify(payload), code

    except Exception as e:
        error_msg = f"خطأ عام في معالجة طلب المزامنة: {str(e)}"
        print(error_msg)
        import traceback
        print(traceback.format_exc())
        return jsonify({
            'status': 'error',
            'message': error_msg
        }), 500


def check_in_by_fingerprint(fingerprint_id):
    """
    تسجيل دخول الموظف باستخدام رقم بصمته
    """
    # البحث عن الموظف المفعّل فقط
    employee = Employee.query.filter_by(fingerprint_id=fingerprint_id).filter(Employee.is_active == True).first()
    if not employee:
        return {
            'status': 'error',
            'message': f'No active employee found with fingerprint ID: {fingerprint_id}'
        }, 404

    # التحقق من عدم وجود تسجيل حضور مفتوح لهذا الموظف اليوم
    today = date.today()
    existing_open_attendance = (
        Attendance.query.filter(
            Attendance.empId == employee.id,
            cast(Attendance.createdAt, Date) == today,
            Attendance.checkOutTime == None
        ).first()
    )
    if existing_open_attendance:
        return {
            'status': 'warning',
            'message': f'Employee {employee.full_name} already has an open check-in without check-out'
        }, 400

    # إنشاء تسجيل حضور جديد (من بصمة) ➜ الحالة approved
    now = datetime.now()
    attendance = Attendance(
        empId=employee.id,
        createdAt=now.date(),            # تاريخ فقط (متوافق مع عمود Date)
        checkInTime=now.time(),
        checkInReason='Fingerprint scan',
        status='approved'                # أهم إضافة
    )

    db.session.add(attendance)
    db.session.commit()

    return {
        'status': 'success',
        'message': f'Check-in successful for {employee.full_name}',
        'data': {
            'employee_id': employee.id,
            'employee_name': employee.full_name,
            'check_in_time': str(attendance.checkInTime),
            'attendance_id': attendance.id,
            'status': attendance.status
        }
    }, 201


def check_out_by_fingerprint(fingerprint_id):
    """
    تسجيل خروج الموظف باستخدام رقم بصمته
    """
    # البحث عن الموظف المفعّل فقط
    employee = Employee.query.filter_by(fingerprint_id=fingerprint_id).filter(Employee.is_active == True).first()
    if not employee:
        return {
            'status': 'error',
            'message': f'No active employee found with fingerprint ID: {fingerprint_id}'
        }, 404

    # البحث عن آخر تسجيل حضور مفتوح لهذا الموظف اليوم
    today = date.today()
    latest_attendance = (
        Attendance.query.filter(
            Attendance.empId == employee.id,
            cast(Attendance.createdAt, Date) == today,
            Attendance.checkOutTime == None
        )
        .order_by(Attendance.createdAt.desc())
        .first()
    )
    if not latest_attendance:
        return {
            'status': 'error',
            'message': f'No open attendance record found for {employee.full_name} today'
        }, 404

    # تحديث وقت الخروج + اعتماد الحالة
    now = datetime.now()
    latest_attendance.checkOutTime = now.time()
    latest_attendance.checkOutReason = 'Fingerprint scan'

    # لو لأي سبب كانت الحالة None أو pending خلّها approved
    if latest_attendance.status in (None, 'pending'):
        latest_attendance.status = 'approved'

    db.session.commit()

    return {
        'status': 'success',
        'message': f'Check-out successful for {employee.full_name}',
        'data': {
            'employee_id': employee.id,
            'employee_name': employee.full_name,
            'check_in_time': str(latest_attendance.checkInTime),
            'check_out_time': str(latest_attendance.checkOutTime),
            'attendance_id': latest_attendance.id,
            'status': latest_attendance.status or 'approved'
        }
    }, 200

@attendance_bp.route('/api/attendances/summary', methods=['GET'])
@token_required
def get_all_attendance_summary_updated(current_user):
    """
    جلب ملخص حضور الموظفين مع تطبيق صلاحيات المستخدم
    - super_admin: يمكنه الوصول لجميع الموظفين
    - branch_head/branch_deputy: يمكنه الوصول لموظفي الفرع
    - department_head/department_deputy: يمكنه الوصول لموظفي القسم
    - employee: يمكنه الوصول لبياناته فقط
    """
    date_str = request.args.get('startDate')
    branch_id = request.args.get('branch_id', type=int)
    department_id = request.args.get('department_id', type=int)
    shift_id = request.args.get('shift_id', type=int)
    filter_incomplete = request.args.get('incomplete', type=int)
    

    if not date_str:
        return jsonify({'message': 'Date parameter is required'}), 400

    try:
        target_date = datetime.strptime(date_str, '%Y-%m-%d')
        start_datetime = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
        end_datetime = start_datetime + timedelta(days=1)

        # الحصول على الموظفين حسب صلاحيات المستخدم
        accessible_employees = current_user.get_accessible_employees()
        accessible_employee_ids = [emp.id for emp in accessible_employees]

        # ✅ بناء الاستعلام مع فلترة حسب الصلاحيات والحالة
        query = Attendance.query.filter(
            Attendance.createdAt >= start_datetime,
            Attendance.createdAt < end_datetime,
            Attendance.empId.in_(accessible_employee_ids),
            or_(
                Attendance.status == 'approved',
                Attendance.status.is_(None)
                )        
            )
    
        attendances = query.all()

        if not attendances:
            return jsonify({'message': 'No attendance records found for the given date'}), 200

        result = []

        for emp_id in set(att.empId for att in attendances):
            try:
                employee_attendances = [att for att in attendances if att.empId == emp_id]
                employee = employee_attendances[0].employee

                if not employee:
                    print(f"Employee not found for ID: {emp_id}")
                    continue

                # تطبيق الفلاتر
                if branch_id and employee.branch_id != branch_id:
                    continue
                if department_id and employee.department_id != department_id:
                    continue
                if shift_id and getattr(employee, 'shift_id', None) != shift_id:
                    continue

                # فلتر السجلات الناقصة
                if filter_incomplete:
                    total_checkins = sum(1 for a in employee_attendances if a.checkInTime is not None)
                    total_checkouts = sum(1 for a in employee_attendances if a.checkOutTime is not None)

                    if total_checkins == 0 or total_checkouts == 0 or total_checkins != total_checkouts:
                        pass
                    else:
                        continue

                # اختيار نظام الحضور حسب work_system مع النظام المحدث
                if employee.work_system == 'shift':
                    attendance_summary = process_shift_attendance_updated(employee, employee_attendances, target_date.date())
                else:
                    attendance_summary = process_hours_attendance(employee, employee_attendances, date_str)

                if attendance_summary:
                    result.append(attendance_summary)

            except Exception as emp_error:
                print(f"Error processing employee {emp_id}: {str(emp_error)}")
                continue

        return jsonify(result), 200

    except ValueError:
        return jsonify({'message': 'Invalid date format. Please use YYYY-MM-DD'}), 400
    except Exception as e:
        print(f"Error processing attendance summary: {str(e)}")
        return jsonify({'message': 'Error processing attendance records', 'error': str(e)}), 500



@attendance_bp.route('/api/attendances/raw', methods=['GET'])
@token_required
def get_raw_attendances(current_user):
    """
    جلب السجلات الخام مع الفلاتر - بدون معالجة أو دمج (بدون pagination)
    """
    try:
        # المعاملات
        start_date   = request.args.get('startDate')
        end_date     = request.args.get('endDate')
        branch_id    = request.args.get('branch_id', type=int)
        department_id= request.args.get('department_id', type=int)
        shift_id     = request.args.get('shift_id', type=int)
        employee_id  = request.args.get('employee_id', type=int)
        no_checkout  = request.args.get('no_checkout', type=bool)
        status_filter= request.args.get('status')  # pending / approved / rejected
        
        # ✅ معامل جديد لاستثناء pending
        exclude_pending = request.args.get('exclude_pending', type=bool, default=True)

        # الموظفون ضمن صلاحيات المستخدم
        user = User.query.get(current_user.id)
        accessible_employees = user.get_accessible_employees()
        accessible_employee_ids = [emp.id for emp in accessible_employees]

        # الاستعلام الأساسي
        query = Attendance.query.filter(Attendance.empId.in_(accessible_employee_ids))

        # فلاتر التاريخ
        if start_date:
            start_datetime = datetime.strptime(start_date, '%Y-%m-%d').date()
            query = query.filter(Attendance.createdAt >= start_datetime)

        if end_date:
            end_datetime = datetime.strptime(end_date, '%Y-%m-%d').date()
            query = query.filter(Attendance.createdAt <= end_datetime)

        # فلاتر خصائص الموظف
        if branch_id or department_id or shift_id or employee_id:
            query = query.join(Employee, Attendance.empId == Employee.id)
            if branch_id:
                query = query.filter(Employee.branch_id == branch_id)
            if department_id:
                query = query.filter(Employee.department_id == department_id)
            if shift_id:
                query = query.filter(Employee.shift_id == shift_id)
            if employee_id:
                query = query.filter(Employee.id == employee_id)

        # فلتر السجلات بدون خروج
        if no_checkout:
            query = query.filter(
                Attendance.checkInTime.isnot(None),
                Attendance.checkOutTime.is_(None)
            )

        # ✅ استثناء السجلات ذات الحالة pending (افتراضياً)
        if exclude_pending:
            query = query.filter(
                or_(
                    Attendance.status == 'approved',
                    Attendance.status == 'rejected',
                    Attendance.status.is_(None)  # NULL = approved
                )
            )
        
        # فلترة بالحالة (إذا تم تحديد status محدد، يتجاوز exclude_pending)
        if status_filter:
            status_filter = status_filter.strip().lower()
            if status_filter == 'approved':
                # اعتبر NULL = approved
                query = query.filter(or_(Attendance.status == 'approved',
                                         Attendance.status.is_(None)))
            elif status_filter in ('pending', 'rejected'):
                query = query.filter(Attendance.status == status_filter)

        # ترتيب النتائج
        attendances = query.order_by(Attendance.createdAt.desc(),
                                     Attendance.checkInTime.desc()).all()

        # تحضير الخرج
        result = []
        for attendance in attendances:
            employee = Employee.query.get(attendance.empId)

            attendance_data = {
                'id': attendance.id,
                'empId': attendance.empId,
                'createdAt': attendance.createdAt.isoformat(),
                'checkInTime': attendance.checkInTime.isoformat() if attendance.checkInTime else None,
                'checkOutTime': attendance.checkOutTime.isoformat() if attendance.checkOutTime else None,
                'checkInReason': attendance.checkInReason,
                'checkOutReason': attendance.checkOutReason,
                'productionQuantity': float(attendance.productionQuantity) if attendance.productionQuantity else None,
                'status': attendance.status if attendance.status is not None else 'approved',
                'employee': {
                    'id': employee.id,
                    'full_name': employee.full_name,
                    'fingerprint_id': employee.fingerprint_id,
                    'employee_type': employee.employee_type,
                    'work_system': employee.work_system,
                    'currency': currency_service.employee_currency(employee),
                    'position': employee.position,
                    'branch_name': employee.branch.name if employee.branch else None,
                    'department_name': employee.department.name if employee.department else None,
                    'shift_name': None
                } if employee else None
            }

            if employee and employee.shift_id:
                shift = Shift.query.get(employee.shift_id)
                if shift:
                    attendance_data['employee']['shift_name'] = shift.name

            result.append(attendance_data)

        return jsonify({
            'status': 'success',
            'data': result,
            'total': len(result),
            'message': f'تم جلب {len(result)} سجل'
        }), 200

    except Exception as e:
        print(f"خطأ في جلب السجلات الخام: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': f'حدث خطأ: {str(e)}'
        }), 500

@attendance_bp.route('/api/attendances/<int:attendance_id>/checkout-by-id', methods=['PUT'])
@token_required
def checkout_by_attendance_id(current_user, attendance_id):
    """
    تسجيل خروج بناءً على معرف السجل
    """
    try:
        # البحث عن السجل
        attendance = Attendance.query.get(attendance_id)
        
        if not attendance:
            return jsonify({
                'status': 'error',
                'message': 'سجل الحضور غير موجود'
            }), 404

        # التحقق من عدم وجود تسجيل خروج مسبق
        # الصلاحية: المدير العام أو مدير ضمن نطاقه، ولا أحد يسجّل خروجه لنفسه
        # (كان هذا المسار بلا أي فحص: أي مستخدم يسجّل خروج أي سجل، ومنه سجله هو)
        if not current_user.can_modify_attendance_of(attendance.empId):
            if current_user.employee_id and current_user.employee_id == attendance.empId:
                msg = 'غير مسموح: لا يمكنك تسجيل بصمتك بنفسك، يقوم مديرك الأعلى بذلك'
            else:
                msg = 'غير مسموح: هذا السجل خارج نطاق صلاحياتك'
            return jsonify({'status': 'error', 'message': msg}), 403

        if attendance.checkOutTime:
            return jsonify({
                'status': 'error',
                'message': 'تم تسجيل الخروج مسبقاً لهذا السجل'
            }), 400

        # الحصول على البيانات من الطلب
        data = request.get_json() or {}
        
        # تحديد وقت الخروج
        if 'checkOutTime' in data and data['checkOutTime']:
            try:
                time_parts = data['checkOutTime'].split(':')
                hour = int(time_parts[0])
                minute = int(time_parts[1])
                second = int(time_parts[2]) if len(time_parts) > 2 else 0
                
                if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
                    return jsonify({'message': 'تنسيق الوقت غير صحيح'}), 400
                    
                check_out_time = time(hour, minute, second)
            except (ValueError, IndexError):
                return jsonify({'message': 'تنسيق الوقت غير صحيح. استخدم HH:MM:SS'}), 400
        else:
            # استخدام الوقت الحالي
            check_out_time = datetime.now().time()

        # تحديث السجل
        attendance.checkOutTime = check_out_time
        
        if 'checkOutReason' in data:
            attendance.checkOutReason = data['checkOutReason']
        
       
        # حفظ التغييرات
        db.session.commit()

        # إعداد الرد
        employee = Employee.query.get(attendance.empId)
        
        return jsonify({
            'status': 'success',
            'message': f'تم تسجيل الخروج بنجاح للموظف {employee.full_name if employee else ""}',
            'data': {
               'id': attendance.id,
               'empId': attendance.empId,
               'employee_name': employee.full_name if employee else None,
               'createdAt': attendance.createdAt.isoformat(),
               'checkInTime': attendance.checkInTime.isoformat() if attendance.checkInTime else None,
               'checkOutTime': attendance.checkOutTime.isoformat(),
               'checkOutReason': attendance.checkOutReason,
               'productionQuantity': attendance.productionQuantity,
               'status': attendance.status or 'approved'  # ← NEW
                   }

        }), 200

    except Exception as e:
        db.session.rollback()
        print(f"خطأ في تسجيل الخروج: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': f'فشل في تسجيل الخروج: {str(e)}'
        }), 500


@attendance_bp.route('/api/attendances/raw/stats', methods=['GET'])
@token_required
def get_raw_attendance_stats(current_user):
    """
    الحصول على إحصائيات سريعة للسجلات الخام
    """
    try:
        start_date = request.args.get('startDate')
        end_date = request.args.get('endDate')
        
        if not start_date or not end_date:
            return jsonify({
                'status': 'error',
                'message': 'تاريخ البداية والنهاية مطلوبان'
            }), 400

        # تحويل التواريخ
        start_datetime = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_datetime = datetime.strptime(end_date, '%Y-%m-%d').date()

        # الحصول على الموظفين المسموح للمستخدم برؤيتهم
        user = User.query.get(current_user.id)
        accessible_employees = user.get_accessible_employees()
        accessible_employee_ids = [emp.id for emp in accessible_employees]

        # الاستعلام الأساسي
        base_query = Attendance.query.filter(
            Attendance.empId.in_(accessible_employee_ids),
            Attendance.createdAt >= start_datetime,
            Attendance.createdAt <= end_datetime
        )

        # حساب الإحصائيات
        total_records = base_query.count()
        records_with_checkin = base_query.filter(Attendance.checkInTime.isnot(None)).count()
        records_with_checkout = base_query.filter(Attendance.checkOutTime.isnot(None)).count()
        incomplete_records = base_query.filter(
            Attendance.checkInTime.isnot(None),
            Attendance.checkOutTime.is_(None)
        ).count()

        return jsonify({
            'status': 'success',
            'data': {
                'total_records': total_records,
                'records_with_checkin': records_with_checkin,
                'records_with_checkout': records_with_checkout,
                'incomplete_records': incomplete_records,
                'period': f'{start_date} إلى {end_date}'
            }
        }), 200

    except Exception as e:
        print(f"خطأ في حساب الإحصائيات: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': f'حدث خطأ: {str(e)}'
        }), 500

@attendance_bp.route('/api/attendances/filter-by-status', methods=['GET'])
@token_required
def filter_employees_by_status_updated(user_id):
    date_str = request.args.get('date')
    status_filter = request.args.get('status')

    if not date_str:
        return jsonify({'message': 'التاريخ مطلوب'}), 400

    try:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'message': 'تنسيق التاريخ غير صحيح، يجب أن يكون YYYY-MM-DD'}), 400

    employees = Employee.query.filter(Employee.is_active == True).all()
    results = []

    for employee in employees:
        attendance = Attendance.query.filter(
            Attendance.empId == employee.id,
            cast(Attendance.createdAt, Date) == target_date
        ).first()

        check_in_time = None
        emp_status = 'غائب'

        if attendance and attendance.checkInTime:
            check_in_time = str(attendance.checkInTime)

            if employee.work_system == 'shift':
                # وضع رمضان (أيام فعالة فقط): استخدام أوقات وردية رمضان لتحديد متأخر/حاضر
                if is_ramadan_active_day(target_date):
                    ramadan_cfg = is_ramadan_day(target_date)[1]
                else:
                    ramadan_cfg = None
                if ramadan_cfg:
                    shift_start_seconds = time_to_seconds(ramadan_cfg['period1_start'])
                    checkin_seconds = time_to_seconds(attendance.checkInTime)
                    delay_allowed_seconds = ramadan_cfg['allowed_delay_minutes'] * 60
                    if checkin_seconds > shift_start_seconds + delay_allowed_seconds:
                        emp_status = 'متأخر'
                    else:
                        emp_status = 'حاضر'
                else:
                    shift = Shift.query.get(employee.shift_id)
                    if shift:
                        # استخدام النظام الجديد للحصول على أوقات الوردية
                        is_working_day, shift_start_time, shift_end_time = get_shift_schedule_for_date(shift, target_date)
                        
                        if is_working_day and shift_start_time:
                            from app.models.shift_exception import resolve_check_in_grace_minutes
                            grace_in, open_in, _ = resolve_check_in_grace_minutes(shift, target_date)
                            shift_start_seconds = time_to_seconds(shift_start_time)
                            checkin_seconds = time_to_seconds(attendance.checkInTime)

                            if open_in or checkin_seconds <= shift_start_seconds + (grace_in or 0) * 60:
                                emp_status = 'حاضر'
                            else:
                                emp_status = 'متأخر'
                        else:
                            emp_status = 'حاضر (يوم إجازة)'
                    else:
                        emp_status = 'غير محدد (لا يوجد وردية)'
            else:
                emp_status = 'حاضر'
        else:
            # التحقق من كون اليوم يوم إجازة
            if employee.work_system == 'shift' and employee.shift_id:
                # أثناء رمضان: الأيام الفعالة = يوم عمل؛ الأيام غير الفعالة (مثل الجمعة) = إجازة
                if is_ramadan_active_day(target_date):
                    emp_status = 'غائب'
                elif is_ramadan_day(target_date)[0]:
                    emp_status = 'إجازة'  # يوم غير فعال برمضان (مثل الجمعة)
                else:
                    shift = Shift.query.get(employee.shift_id)
                    if shift:
                        is_working_day, _, _ = get_shift_schedule_for_date(shift, target_date)
                        if not is_working_day:
                            emp_status = 'إجازة'
                        else:
                            emp_status = 'غائب'
                    else:
                        emp_status = 'غائب'

        # تطبيق الفلتر
        if status_filter is None or emp_status == status_filter:
            results.append({
                'employee_id': employee.id,
                'full_name': employee.full_name,
                'work_system': employee.work_system,
                'check_in_time': check_in_time,
                'status': emp_status
            })

    return jsonify(results), 200


# تقرير الحضور الشهري للموظف الواحد
@attendance_bp.route('/api/attendances/employee-monthly-report/<int:employee_id>', methods=['GET'])
@token_required
def get_employee_monthly_attendance_report(user, employee_id):
    """
    تقرير الحضور الشهري المفصل لموظف واحد محدد
    يعرض تفاصيل الحضور للموظف المحدد خلال الفترة المطلوبة
    """
    start_date_str = request.args.get('startDate')
    end_date_str = request.args.get('endDate')

    # التحقق من وجود التواريخ المطلوبة
    if not start_date_str or not end_date_str:
        return jsonify({
            'status': 'error',
            'message': 'تاريخ البداية والنهاية مطلوبان'
        }), 400

    try:
        # تحويل التواريخ
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()

        # التحقق من صحة الفترة
        if start_date > end_date:
            return jsonify({
                'status': 'error',
                'message': 'تاريخ البداية يجب أن يكون قبل تاريخ النهاية'
            }), 400

        # حساب عدد الأيام
        total_days = (end_date - start_date).days + 1

        if total_days > 93:  # حوالي 3 أشهر
            return jsonify({
                'status': 'error',
                'message': 'الفترة المحددة طويلة جداً. الحد الأقصى 3 أشهر'
            }), 400

    except ValueError:
        return jsonify({
            'status': 'error',
            'message': 'تنسيق التاريخ غير صحيح. يجب استخدام YYYY-MM-DD'
        }), 400

    try:
        # الحصول على المستخدم وصلاحياته
        current_user = User.query.get(user.id)
        if not current_user:
            return jsonify({'status': 'error', 'message': 'المستخدم غير موجود'}), 404

        # التحقق من وجود الموظف
        employee = Employee.query.get(employee_id)
        if not employee:
            return jsonify({
                'status': 'error',
                'message': 'الموظف المطلوب غير موجود'
            }), 404

        # التحقق من صلاحية المستخدم لرؤية بيانات هذا الموظف
        accessible_employees = current_user.get_accessible_employees()
        accessible_employee_ids = [emp.id for emp in accessible_employees]

        if employee_id not in accessible_employee_ids:
            return jsonify({
                'status': 'error',
                'message': 'ليس لديك صلاحية لرؤية بيانات هذا الموظف'
            }), 403

        # جلب سجلات الحضور للموظف في الفترة المحددة
        start_datetime = datetime.combine(start_date, datetime.min.time())
        end_datetime = datetime.combine(end_date, datetime.max.time())

        attendances = Attendance.query.filter(
            Attendance.empId == employee_id,
            Attendance.createdAt >= start_datetime,
            Attendance.createdAt <= end_datetime,
             or_(
                Attendance.status == 'approved',
                Attendance.status.is_(None)
            )
        ).order_by(Attendance.createdAt).all()

        # تجميع سجلات الحضور حسب التاريخ
        attendance_by_date = {}
        for attendance in attendances:
            # إصلاح الخطأ: التحقق من نوع البيانات
            if hasattr(attendance.createdAt, 'date'):
                attendance_date = attendance.createdAt.date()
            else:
                attendance_date = attendance.createdAt

            if attendance_date not in attendance_by_date:
                attendance_by_date[attendance_date] = []

            attendance_by_date[attendance_date].append(attendance)

        # إنشاء التقرير المفصل للموظف
        employee_report = generate_comprehensive_employee_report_updated(
            employee, 
            start_date, 
            end_date, 
            attendance_by_date
        )

        if not employee_report:
            return jsonify({
                'status': 'warning',
                'message': 'لا توجد بيانات حضور للموظف في الفترة المحددة',
                'data': {
                    'employee': {
                        'id': employee.id,
                        'full_name': employee.full_name,
                        'department_name': employee.department.name if employee.department else 'غير محدد',
                        'branch_name': employee.branch.name if employee.branch else 'غير محدد'
                    },
                    'period': {
                        'start_date': start_date_str,
                        'end_date': end_date_str,
                        'total_days': total_days
                    },
                    'attendance_records': [],
                    'summary': {}
                }
            }), 200

        # إضافة معلومات إضافية عن الموظف
        enhanced_report = {
            **employee_report,
            'employee_details': {
                'id': employee.id,
                'fingerprint_id': getattr(employee, 'fingerprint_id', None),
                'position': getattr(employee, 'position', None),
                'employee_type': getattr(employee, 'employee_type', None),
                'shift_id': getattr(employee, 'shift_id', None),
                'phone1': getattr(employee, 'phone1', None)
            },
            'report_metadata': {
                'generated_at': datetime.now().isoformat(),
                'generated_by': current_user.username,
                'report_type': 'employee_monthly_attendance',
                'period_days': total_days,
                'data_source': 'attendance_system'
            }
        }

        return jsonify({
            'status': 'success',
            'message': f'تم إنشاء تقرير الحضور الشهري للموظف {employee.full_name}',
            'data': enhanced_report
        }), 200

    except Exception as e:
        print(f"خطأ في إنشاء تقرير الحضور الشهري للموظف: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': f'حدث خطأ أثناء إنشاء التقرير: {str(e)}'
        }), 500


def process_shift_attendance(employee, employee_attendances, date_str):
    """معالجة حضور الموظف في نظام الورديات"""
    shift = Shift.query.filter_by(id=employee.shift_id).first()
    if not shift:
        return None

    first_check_in = min(att.checkInTime for att in employee_attendances)
    last_check_out = max(
        (att.checkOutTime for att in employee_attendances if att.checkOutTime),
        default=None
    )

    # حساب أوقات الحضور والانصراف الفعلية مع مراعاة التأخير المسموح به
    allowed_delay = timedelta(minutes=shift.allowed_delay_minutes)
    allowed_exit = timedelta(minutes=shift.allowed_exit_minutes)

    shift_start_time = time_to_seconds(shift.start_time)
    shift_end_time = time_to_seconds(shift.end_time)
    first_check_in_seconds = time_to_seconds(first_check_in)
    last_check_out_seconds = time_to_seconds(last_check_out) if last_check_out else None

    # حساب حالة الحضور
    if first_check_in_seconds <= shift_start_time + allowed_delay.total_seconds():
        actual_check_in_time = shift.start_time
        check_in_status = "On Time"
    else:
        actual_check_in_time = first_check_in
        check_in_status = "Late"

    # حساب حالة الانصراف
    if last_check_out:
        if last_check_out_seconds >= shift_end_time - allowed_exit.total_seconds():
            actual_check_out_time = shift.end_time
            check_out_status = "On Time"
        else:
            actual_check_out_time = last_check_out
            check_out_status = "Early"
    else:
        actual_check_out_time = None
        check_out_status = "No Check-out"

    # حساب إجمالي وقت العمل والاستراحة
    total_work_time, total_break_time = calculate_work_and_break_time(employee_attendances)

    return format_attendance_summary(
        employee, date_str, actual_check_in_time, check_in_status,
        actual_check_out_time, check_out_status, total_work_time,
        total_break_time, employee_attendances
    )

def process_hours_attendance(employee, employee_attendances, date_str):
    """معالجة حضور الموظف في نظام الساعات"""
    first_check_in = min(att.checkInTime for att in employee_attendances)
    last_check_out = max(
        (att.checkOutTime for att in employee_attendances if att.checkOutTime),
        default=None
    )

    # في نظام الساعات، نعتبر كل تسجيل دخول وخروج كفترة عمل منفصلة
    total_work_time, total_break_time = calculate_work_and_break_time(employee_attendances)

    # لا نحتاج لحساب التأخير في نظام الساعات
    check_in_status = "Recorded"
    check_out_status = "Recorded" if last_check_out else "No Check-out"

    return format_attendance_summary(
        employee, date_str, first_check_in, check_in_status,
        last_check_out, check_out_status, total_work_time,
        total_break_time, employee_attendances
    )

def calculate_work_and_break_time(employee_attendances):
    """حساب إجمالي وقت العمل والاستراحة"""
    total_work_time = timedelta()
    total_break_time = timedelta()

    # حساب وقت العمل
    for attendance in employee_attendances:
        if attendance.checkInTime and attendance.checkOutTime:
            work_time_seconds = time_to_seconds(attendance.checkOutTime) - time_to_seconds(attendance.checkInTime)
            total_work_time += timedelta(seconds=work_time_seconds)

    # حساب وقت الاستراحة بين الفترات
    for i in range(1, len(employee_attendances)):
        if employee_attendances[i].checkInTime and employee_attendances[i - 1].checkOutTime:
            break_time_seconds = (
                time_to_seconds(employee_attendances[i].checkInTime) -
                time_to_seconds(employee_attendances[i - 1].checkOutTime)
            )
            total_break_time += timedelta(seconds=break_time_seconds)

    return total_work_time, total_break_time


def format_attendance_summary(employee, date_str, check_in_time, check_in_status,
                            check_out_time, check_out_status, total_work_time,
                            total_break_time, employee_attendances):
    """تنسيق ملخص الحضور مع كامل بيانات الموظف"""
    
    # تحويل أوقات العمل والاستراحة
    total_work_hours, remainder_work = divmod(total_work_time.seconds, 3600)
    total_work_minutes = remainder_work // 60

    total_break_hours, remainder_break = divmod(total_break_time.seconds, 3600)
    total_break_minutes = remainder_break // 60

    # تحديد الإجراء التالي
    last_attendance = max(employee_attendances, key=lambda att: att.id)
    next_action = "check-out" if last_attendance.checkInTime and not last_attendance.checkOutTime else "check-in"

    # تجميع فترات الحضور
    attendance_periods = [{
        'checkInTime': str(att.checkInTime),
        'checkOutTime': str(att.checkOutTime) if att.checkOutTime else None ,
        'checkInReason': att.checkInReason,  # إضافة سبب تسجيل الدخول
        'checkOutReason': att.checkOutReason,  # إضافة سبب تسجيل الخروج
        'attendanceId': att.id  # إضافة معرف سجل الحضور للمرجعية
    } for att in employee_attendances]

    # تجميع بيانات الموظف الكاملة
    employee_data = {
        'id': employee.id,
        'fingerprint_id': employee.fingerprint_id,
        'full_name': employee.full_name,
        'employee_type': employee.employee_type,
        'position': employee.position,
        'profession_id': employee.profession_id,
        'salary': float(employee.salary) if employee.salary else 0,
        'currency': currency_service.employee_currency(employee),
        'advancePercentage': float(employee.advancePercentage) if employee.advancePercentage else None,
        'certificates': employee.certificates,
        'date_of_birth': employee.date_of_birth.isoformat() if employee.date_of_birth else None,
        'place_of_birth': employee.place_of_birth,
        'id_card_number': employee.id_card_number,
        'national_id': employee.national_id,
        'residence': employee.residence,
        'mobile_1': employee.mobile_1,
        'mobile_2': employee.mobile_2,
        'mobile_3': employee.mobile_3,
        'work_system': employee.work_system,
        'shift_id': employee.shift_id,
        'worker_agreement': employee.worker_agreement,
        'notes': employee.notes,
        'insurance_deduction': float(employee.insurance_deduction) if employee.insurance_deduction else 0,
        'allowances': float(employee.allowances) if employee.allowances else 0,
        'date_of_joining': employee.date_of_joining.isoformat() if employee.date_of_joining else None,
        'created_at': employee.created_at.isoformat() if employee.created_at else None,
        'updated_at': employee.updated_at.isoformat() if employee.updated_at else None
    }

    # إضافة بيانات المسمى الوظيفي إذا كان موظفاً دائماً
    if employee.job_title:
        employee_data['job_title'] = {
            'id': employee.job_title.id,
            'title_name': employee.job_title.title_name
        }

    # إضافة بيانات المهنة إذا كان موظفاً مؤقتاً
    if employee.profession:
        employee_data['profession'] = {
            'id': employee.profession.id,
            'name': employee.profession.name,
            'hourly_rate': float(employee.profession.hourly_rate),
            'daily_rate': float(employee.profession.daily_rate)
        }

    # تجميع النتيجة النهائية
    return {
        'employee': employee_data,
        'date': date_str,
        'actualCheckIn': str(check_in_time),
        'checkInStatus': check_in_status,
        'actualCheckOut': str(check_out_time) if check_out_time else None,
        'checkOutStatus': check_out_status,
        'totalWorkTime': f"{total_work_hours} hours {total_work_minutes} minutes",
        'totalBreakTime': f"{total_break_hours} hours {total_break_minutes} minutes",
        'nextAction': next_action,
        'attendancePeriods': attendance_periods,
        'firstCheckIn': str(check_in_time),
        'lastCheckOut': str(check_out_time) if check_out_time else None
    }

def time_to_seconds(t):
    """Convert a time object to seconds since midnight."""
    if t is None:
        return 0
    return t.hour * 3600 + t.minute * 60 + t.second


def _attendance_registration_source(attendance):
    """مصدر التسجيل في السجل: manual أو fingerprint (افتراضي fingerprint)."""
    if attendance is None:
        return None
    s = getattr(attendance, 'source', None)
    if s is None or s == '':
        return 'fingerprint'
    return s


def _registration_source_for_punch(day_attendances, t, punch):
    """إيجاد السجل الذي يحمل وقت الدخول/الخروج المطابق لاستخراج المصدر."""
    if t is None or not day_attendances:
        return None
    for att in day_attendances:
        if punch == 'in' and att.checkInTime == t:
            return _attendance_registration_source(att)
        if punch == 'out' and att.checkOutTime == t:
            return _attendance_registration_source(att)
    return None


def _parse_comma_separated_ints(value):
    """Parse query values like '12,45,90' into a list of ints; empty/invalid parts skipped."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    out = []
    for part in s.split(','):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            continue
    return out if out else None


# تقارير الحضور الشهرية
@attendance_bp.route('/api/attendances/monthly-report', methods=['GET'])
@token_required
def get_monthly_attendance_report(user):
    """
    تقرير الحضور الشهري المفصل لجميع الموظفين
    يعرض تفاصيل الحضور لكل موظف خلال الفترة المحددة
    """
    start_date_str = request.args.get('startDate')
    end_date_str = request.args.get('endDate')
    branch_id = request.args.get('branch_id', type=int)
    department_id = request.args.get('department_id', type=int)
    shift_id = request.args.get('shift_id', type=int)
    employee_id = request.args.get('employee_id', type=int)

    branch_ids = _parse_comma_separated_ints(request.args.get('branch_ids'))
    department_ids = _parse_comma_separated_ints(request.args.get('department_ids'))
    shift_ids = _parse_comma_separated_ints(request.args.get('shift_ids'))
    employee_ids_param = _parse_comma_separated_ints(request.args.get('employee_ids'))
    
    # التحقق من وجود التواريخ المطلوبة
    if not start_date_str or not end_date_str:
        return jsonify({
            'status': 'error',
            'message': 'تاريخ البداية والنهاية مطلوبان'
        }), 400

    try:
        # تحويل التواريخ
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        # التحقق من صحة الفترة
        if start_date > end_date:
            return jsonify({
                'status': 'error',
                'message': 'تاريخ البداية يجب أن يكون قبل تاريخ النهاية'
            }), 400
            
        # حساب عدد الأيام
        total_days = (end_date - start_date).days + 1
        
        if total_days > 93:  # حوالي 3 أشهر
            return jsonify({
                'status': 'error',
                'message': 'الفترة المحددة طويلة جداً. الحد الأقصى 3 أشهر'
            }), 400

    except ValueError:
        return jsonify({
            'status': 'error',
            'message': 'تنسيق التاريخ غير صحيح. يجب استخدام YYYY-MM-DD'
        }), 400

    try:
        # الحصول على المستخدم وصلاحياته
        user = User.query.get(user.id)
        if not user:
            return jsonify({'status': 'error', 'message': 'المستخدم غير موجود'}), 404

        # جلب الموظفين المسموح للمستخدم برؤيتهم
        accessible_employees = user.get_accessible_employees()
        
        # تطبيق الفلاتر على الموظفين
        employees_query = accessible_employees

        # employee_id صريح يطغى على employee_ids (مثل إعادة تحميل بعد تفاصيل موظف)
        if employee_id is not None:
            employees_query = [emp for emp in employees_query if emp.id == employee_id]
        elif employee_ids_param:
            id_set = set(employee_ids_param)
            employees_query = [emp for emp in employees_query if emp.id in id_set]

        if branch_ids:
            bset = set(branch_ids)
            employees_query = [emp for emp in employees_query if getattr(emp, 'branch_id', None) in bset]
        elif branch_id:
            employees_query = [emp for emp in employees_query if emp.branch_id == branch_id]

        if department_ids:
            dset = set(department_ids)
            employees_query = [emp for emp in employees_query if getattr(emp, 'department_id', None) in dset]
        elif department_id:
            employees_query = [emp for emp in employees_query if emp.department_id == department_id]

        if shift_ids:
            sset = set(shift_ids)
            employees_query = [emp for emp in employees_query if getattr(emp, 'shift_id', None) in sset]
        elif shift_id:
            employees_query = [emp for emp in employees_query if getattr(emp, 'shift_id', None) == shift_id]

        if not employees_query:
            return jsonify({
                'status': 'warning',
                'message': 'لا يوجد موظفين يطابقون المعايير المحددة',
                'data': {
                    'employees': [],
                    'summary': {}
                }
            }), 200

        # جلب جميع سجلات الحضور في الفترة المحددة
        start_datetime = datetime.combine(start_date, datetime.min.time())
        end_datetime = datetime.combine(end_date, datetime.max.time())
        
        emp_ids_for_attendance = [emp.id for emp in employees_query]

        attendances = Attendance.query.filter(
            Attendance.empId.in_(emp_ids_for_attendance),
            Attendance.createdAt >= start_datetime,
            Attendance.createdAt <= end_datetime,
             or_(
                Attendance.status == 'approved',
                Attendance.status.is_(None)
            )
        ).order_by(Attendance.createdAt).all()

        # تجميع سجلات الحضور حسب الموظف والتاريخ
        attendance_by_employee = {}
        for attendance in attendances:
            emp_id = attendance.empId
            if hasattr(attendance.createdAt, 'date'):
                attendance_date = attendance.createdAt.date()
            else:
                attendance_date = attendance.createdAt
            
            if emp_id not in attendance_by_employee:
                attendance_by_employee[emp_id] = {}
            
            if attendance_date not in attendance_by_employee[emp_id]:
                attendance_by_employee[emp_id][attendance_date] = []

            attendance_by_employee[emp_id][attendance_date].append(attendance)

        # حساب عدد البصمات المسجلة يدوياً لكل موظف ضمن الفترة والفلاتر الحالية
        manual_count_by_employee = {}
        for attendance in attendances:
            if attendance.source == 'manual':
                manual_count_by_employee[attendance.empId] = \
                    manual_count_by_employee.get(attendance.empId, 0) + 1

        # إعداد التقرير النهائي
        report_data = []
        overall_summary = {
            'total_employees': len(employees_query),
            'period_from': start_date_str,
            'period_to': end_date_str,
            'total_working_days': total_days,
            'total_present_days': 0,
            'total_absent_days': 0,
            'total_late_days': 0,
            'total_early_leave_days': 0,
            'total_overtime_hours': 0,
            'total_vacation_work_days': 0,
            'total_manual_attendance_count': 0,
            'employees_summary': []
        }

        # معالجة كل موظف
        for employee in employees_query:
            employee_report = generate_comprehensive_employee_report_updated(
                employee, 
                start_date, 
                end_date, 
                attendance_by_employee.get(employee.id, {})
            )
            
            if employee_report:
                # عدد البصمات المسجلة يدوياً لهذا الموظف ضمن الفترة والفلاتر
                manual_count = manual_count_by_employee.get(employee.id, 0)
                employee_report['manual_attendance_count'] = manual_count
                employee_report['summary']['manual_attendance_count'] = manual_count

                report_data.append(employee_report)

                # تحديث الملخص العام
                emp_summary = employee_report['summary']
                overall_summary['total_present_days'] += emp_summary['actual_working_days']
                overall_summary['total_absent_days'] += emp_summary['absent_days']
                overall_summary['total_late_days'] += emp_summary['late_days']
                overall_summary['total_early_leave_days'] += emp_summary['early_leave_days']
                overall_summary['total_overtime_hours'] += emp_summary['total_overtime_hours']
                overall_summary['total_vacation_work_days'] += emp_summary['vacation_work_days']
                overall_summary['total_manual_attendance_count'] += manual_count

                overall_summary['employees_summary'].append({
                    'employee_id': employee.id,
                    'employee_name': employee.full_name,
                    'department_name': emp_summary['department_name'],
                    'attendance_percentage': emp_summary['attendance_percentage'],
                    'punctuality_percentage': emp_summary['punctuality_percentage']
                })

        return jsonify({
            'status': 'success',
            'message': f'تم إنشاء تقرير الحضور الشهري لـ {len(report_data)} موظف',
            'data': {
                'employees': report_data,
                'summary': overall_summary,
                'generated_at': datetime.now().isoformat(),
                'report_period': f'{start_date_str} إلى {end_date_str}'
            }
        }), 200

    except Exception as e:
        print(f"خطأ في إنشاء تقرير الحضور الشهري: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': f'حدث خطأ أثناء إنشاء التقرير: {str(e)}'
        }), 500



def generate_comprehensive_employee_report_updated(employee, start_date, end_date, employee_attendances):
    """إنشاء تقرير مفصل وشامل لموظف واحد مع النظام المحدث ودعم العطل"""
    try:
        # جلب بيانات الوردية
        shift = None
        if employee.work_system == 'shift' and employee.shift_id:
            shift = Shift.query.get(employee.shift_id)

        # حساب عدد الأيام في الفترة
        current_date = start_date
        daily_records = []
        
        # إحصائيات مفصلة للموظف
        actual_working_days = 0
        absent_days = 0
        late_days = 0
        early_leave_days = 0
        vacation_work_days = 0
        holiday_work_days = 0
        holiday_days = 0
        
        total_work_hours_inside_shift = 0
        total_overtime_hours = 0
        total_late_hours = 0
        total_early_leave_hours = 0
        total_actual_work_hours = 0
        total_actual_work_hours_excluding_vacation = 0  # ✅ جديد: استثناء أيام الإجازة
        total_required_work_hours = 0

        # معالجة كل يوم في الفترة
        while current_date <= end_date:
            day_attendances = employee_attendances.get(current_date, [])
            
            is_vacation_day, holiday_info = is_employee_vacation_day_updated(employee, current_date, shift)
            
            if day_attendances:
                daily_record = process_comprehensive_daily_attendance_updated(
                    employee, current_date, day_attendances, shift, is_vacation_day, holiday_info
                )
                
                if holiday_info:
                    holiday_work_days += 1
                elif is_vacation_day:
                    vacation_work_days += 1
                else:
                    actual_working_days += 1
                
                if daily_record['is_late'] and not holiday_info:
                    late_days += 1
                    total_late_hours += daily_record['late_hours']
                    
                if daily_record['is_early_leave'] and not holiday_info:
                    early_leave_days += 1
                    total_early_leave_hours += daily_record['early_leave_hours']
                
                total_work_hours_inside_shift += daily_record['work_hours_inside_shift']
                total_overtime_hours += daily_record['overtime_hours']
                total_actual_work_hours += daily_record['total_actual_work_hours']
                
                # ✅ جديد: استثناء ساعات العمل في أيام الإجازة
                if not is_vacation_day:
                    total_actual_work_hours_excluding_vacation += daily_record['total_actual_work_hours']
                
                total_required_work_hours += daily_record['required_work_hours']
                
            else:
                daily_record = create_absent_day_record_updated(current_date, shift, is_vacation_day, holiday_info)
                
                if holiday_info:
                    holiday_days += 1
                elif not is_vacation_day:
                    absent_days += 1
            
            daily_records.append(daily_record)
            current_date += timedelta(days=1)

        # حساب النسب المئوية
        total_days = len(daily_records)
        working_days_count = actual_working_days + absent_days
        
        attendance_percentage = round((actual_working_days / working_days_count) * 100, 2) if working_days_count > 0 else 0
        punctuality_percentage = round(((actual_working_days - late_days) / working_days_count) * 100, 2) if working_days_count > 0 else 0
        
        # ✅ جديد: حساب صافي الإضافي/التأخير
        hours_difference = total_actual_work_hours_excluding_vacation - total_required_work_hours
        
        if hours_difference > 0:
            net_overtime = hours_difference  # صافي الإضافي
            net_late = 0
        else:
            net_overtime = 0
            net_late = abs(hours_difference)  # صافي التأخير

        # إعداد ملخص الموظف الشامل
        employee_summary = {
            'employee_id': employee.id,
            'employee_name': employee.full_name,
            'fingerprint_id': employee.fingerprint_id,
            'employee_code': employee.employee_code,
            'advance_number': employee.advance_number,
            'work_system': employee.work_system,
            'position': employee.position,
            'department_name': employee.department.name if employee.department else 'غير محدد',
            'branch_name': employee.branch.name if employee.branch else 'غير محدد',
            'shift_name': shift.name if shift else 'لا توجد وردية',
            'daily_records': daily_records,
            'summary': {
                'total_days_in_period': total_days,
                'actual_working_days': actual_working_days,
                'absent_days': absent_days,
                'vacation_work_days': vacation_work_days,
                'holiday_work_days': holiday_work_days,
                'holiday_days': holiday_days,
                'late_days': late_days,
                'early_leave_days': early_leave_days,
                'attendance_percentage': attendance_percentage,
                'punctuality_percentage': punctuality_percentage,
                
                'total_late_hours': round(total_late_hours, 2),
                'total_early_leave_hours': round(total_early_leave_hours, 2),
                'total_overtime_hours': round(total_overtime_hours, 2),
                'work_hours_inside_shift': round(total_work_hours_inside_shift, 2),
                'total_actual_work_hours': round(total_actual_work_hours_excluding_vacation, 2), # it was total_actual_work_hours
                'total_actual_work_hours_excluding_vacation': round(total_actual_work_hours_excluding_vacation, 2),  # ✅ جديد
                'required_work_hours': round(total_required_work_hours, 2),
                
                'net_overtime': round(net_overtime, 2),  # ✅ محدث
                'net_late': round(net_late, 2),  # ✅ محدث
                
                'average_daily_hours': round(total_actual_work_hours / (actual_working_days + vacation_work_days + holiday_work_days), 2) if (actual_working_days + vacation_work_days + holiday_work_days) > 0 else 0,
                'department_name': employee.department.name if employee.department else 'غير محدد'
            }
        }

        return employee_summary

    except Exception as e:
        import traceback
        print(f"خطأ في إنشاء تقرير الموظف {employee.full_name}: {str(e)}")
        traceback.print_exc()
        return None

def process_comprehensive_daily_attendance_updated(employee, date, day_attendances, shift, is_vacation_day, holiday_info=None):
    """معالجة شاملة لحضور يوم واحد للموظف مع النظام المحدث ودعم العطل والإجازات المعتمدة"""
    try:
        # ترتيب سجلات اليوم حسب الوقت
        day_attendances.sort(key=lambda x: x.createdAt)
       
        # الحصول على أول دخول وآخر خروج (مع السجل المرتبط لمعرفة مصدر التسجيل)
        first_check_in = None
        last_check_out = None
        first_check_in_att = None
        last_check_out_att = None
       
        for attendance in day_attendances:
            if attendance.checkInTime:
                if not first_check_in:
                    first_check_in = attendance.checkInTime
                    first_check_in_att = attendance
            if attendance.checkOutTime:
                last_check_out = attendance.checkOutTime
                last_check_out_att = attendance
        # الحصول على معلومات الإجازات الساعية المعتمدة لهذا اليوم
        leave_hours, leave_details = get_leave_hours_for_day(employee, date)
        # حساب إجمالي ساعات العمل من الدخول للخروج
        total_actual_work_hours = 0
        if first_check_in and last_check_out:
            start_datetime = datetime.combine(date, first_check_in)
            end_datetime = datetime.combine(date, last_check_out)
            work_duration = end_datetime - start_datetime
            total_actual_work_hours = work_duration.total_seconds() / 3600
        # حساب ساعات العمل الفعلية (مجموع فترات العمل)
        actual_work_periods_hours = 0
        for attendance in day_attendances:
            if attendance.checkInTime and attendance.checkOutTime:
                period_start = datetime.combine(date, attendance.checkInTime)
                period_end = datetime.combine(date, attendance.checkOutTime)
                period_duration = period_end - period_start
                actual_work_periods_hours += period_duration.total_seconds() / 3600

        # وضع رمضان: حساب ساعات اليوم داخل النوافذ فقط وتجاهل الفترة الفاصلة
        # شكل الـ response يجب أن يطابق تماماً المسار العادي (نفس المفاتيح) لعدم التأثير على الفرونت
        ramadan_data = get_ramadan_work_hours_for_day(day_attendances, date)
        if ramadan_data is not None:
            total_actual_work_hours = ramadan_data['total_work_hours']
            work_hours_inside_shift = ramadan_data['work_hours_inside_shift']
            required_work_hours = ramadan_data['required_work_hours']
            is_late = ramadan_data['is_late']
            late_hours = ramadan_data['late_hours']
            is_early_leave = ramadan_data['is_early_leave']
            early_leave_hours = ramadan_data['early_leave_hours']
            shift_start_time = ramadan_data['period1_start']
            shift_end_time = ramadan_data['period2_end']
            overtime_hours = max(0.0, total_actual_work_hours - required_work_hours)
            # إرجاع كل بصمات الفترات (الأولى والثانية) في التقرير الشهري مع تسمية الفترة
            p2_start_seconds = time_to_seconds(RAMADAN_PERIOD2_START)
            attendance_periods = []
            for attendance in day_attendances:
                t_ref = attendance.checkInTime or attendance.checkOutTime
                if t_ref and time_to_seconds(t_ref) < p2_start_seconds:
                    period_label = 'الفترة الأولى'
                    period = 1
                else:
                    period_label = 'الفترة الثانية'
                    period = 2
                attendance_periods.append({
                    'check_in': str(attendance.checkInTime) if attendance.checkInTime else None,
                    'check_out': str(attendance.checkOutTime) if attendance.checkOutTime else None,
                    'check_in_reason': attendance.checkInReason,
                    'check_out_reason': attendance.checkOutReason,
                    'check_in_source': _attendance_registration_source(attendance) if attendance.checkInTime else None,
                    'check_out_source': _attendance_registration_source(attendance) if attendance.checkOutTime else None,
                    'period': period,
                    'period_label': period_label,
                    'attendance_id': getattr(attendance, 'id', None),
                })
            status = 'حاضر'
            if is_late:
                status = 'متأخر'
            if not ramadan_data.get('last_check_out'):
                status += ' (لم يسجل خروج)'
            leave_info = None
            if holiday_info and hasattr(holiday_info, 'leave_type'):
                leave_info = {
                    'id': holiday_info.id,
                    'leave_type': holiday_info.leave_type,
                    'transaction_id': holiday_info.transaction_id,
                    'reason': holiday_info.reason,
                    'notes': holiday_info.notes
                }
            return {
                'date': date.isoformat(),
                'day_name': get_arabic_day_name(date),
                'status': status,
                'is_vacation_day': is_vacation_day,
                'is_holiday': holiday_info is not None and hasattr(holiday_info, 'name'),
                'is_on_approved_leave': holiday_info is not None and hasattr(holiday_info, 'leave_type'),
                'holiday_info': {
                    'name': holiday_info.name,
                    'type': holiday_info.holiday_type,
                    'is_paid': holiday_info.is_paid,
                    'description': holiday_info.description
                } if holiday_info and hasattr(holiday_info, 'name') else None,
                'leave_info': leave_info,
                'approved_leave_hours': leave_hours,
                'leave_details': leave_details,
                'required_check_in': str(shift_start_time),
                'required_check_out': str(shift_end_time),
                'actual_check_in': str(ramadan_data['first_check_in']) if ramadan_data['first_check_in'] else None,
                'actual_check_out': str(ramadan_data['last_check_out']) if ramadan_data['last_check_out'] else "",
                'check_in_source': _registration_source_for_punch(
                    day_attendances, ramadan_data.get('first_check_in'), 'in'),
                'check_out_source': _registration_source_for_punch(
                    day_attendances, ramadan_data.get('last_check_out'), 'out'),
                'total_actual_work_hours': round(total_actual_work_hours, 2),
                'work_hours_inside_shift': round(work_hours_inside_shift, 2),
                'required_work_hours': round(required_work_hours, 2),
                'overtime_hours': round(overtime_hours, 2),
                'is_late': is_late,
                'is_early_leave': is_early_leave,
                'late_hours': round(late_hours, 2),
                'early_leave_hours': round(early_leave_hours, 2),
                'attendance_periods': attendance_periods,
                'shift_name': 'وردية رمضان',
                'notes': f"فترات الحضور: {len(attendance_periods)} - وردية رمضان (فترتان)"
            }

        # متغيرات التحليل
        is_late = False
        is_early_leave = False
        late_hours = 0
        early_leave_hours = 0
        overtime_hours = 0
        work_hours_inside_shift = 0
        required_work_hours = 0
        shift_start_time = None
        shift_end_time = None
        # إذا كان يوم عطلة، لا نحسب التأخير أو الساعات الإضافية
        if is_vacation_day and holiday_info and hasattr(holiday_info, 'name'):
            # في حالة العطل الرسمية، نحتفظ بساعات العمل كما هي لكن بدون خصومات أو مكافآت
            work_hours_inside_shift = actual_work_periods_hours
        elif shift and employee.work_system == 'shift':
            # تحليل بناءً على الوردية المحدثة
            is_working_day, shift_start_time, shift_end_time = get_shift_schedule_for_date(shift, date)
           
            if is_working_day and shift_start_time and shift_end_time:
                required_work_hours = calculate_shift_duration_for_date(shift, date)
               
                # طرح ساعات الإجازة المعتمدة من الساعات المطلوبة
                adjusted_required_hours = max(0, required_work_hours - leave_hours)
               
                from app.models.shift_exception import (
                    resolve_check_in_grace_minutes,
                    resolve_check_out_grace_minutes,
                )
                grace_in, open_in, exc_in = resolve_check_in_grace_minutes(shift, date)
                grace_out, open_out, exc_out = resolve_check_out_grace_minutes(shift, date)

                # تحليل التأخير (مع مراعاة الإجازات الساعية واستثناءات الوردية)
                if first_check_in:
                    expected_start = datetime.combine(date, shift_start_time)
                    actual_start = datetime.combine(date, first_check_in)

                    is_on_leave, leave_info = is_employee_on_hourly_leave(employee, date, first_check_in)

                    if open_in:
                        is_late = False
                        late_hours = 0
                    else:
                        allowed_delay = timedelta(minutes=grace_in or 0)
                        if not is_on_leave and actual_start > expected_start + allowed_delay:
                            is_late = True
                            late_hours = (actual_start - expected_start).total_seconds() / 3600

                # تحليل الخروج المبكر والإضافي
                if last_check_out:
                    expected_end = datetime.combine(date, shift_end_time)
                    actual_end = datetime.combine(date, last_check_out)

                    if open_out:
                        is_early_leave = False
                        early_leave_hours = 0
                    else:
                        allowed_early = timedelta(minutes=grace_out or 0)
                        if actual_end < expected_end - allowed_early:
                            is_on_leave, leave_info = is_employee_on_hourly_leave(employee, date, last_check_out)
                            if not is_on_leave:
                                is_early_leave = True
                                early_leave_hours = (expected_end - actual_end).total_seconds() / 3600
                    overtime_hours = max(0, total_actual_work_hours - required_work_hours)
                # حساب ساعات العمل داخل الوردية (مع مراعاة الإجازات)
                if first_check_in and last_check_out:
                    shift_start_dt = datetime.combine(date, shift_start_time)
                    shift_end_dt = datetime.combine(date, shift_end_time)
                    actual_start_dt = datetime.combine(date, first_check_in)
                    actual_end_dt = datetime.combine(date, last_check_out)
                   
                    effective_start = max(actual_start_dt, shift_start_dt)
                    effective_end = min(actual_end_dt, shift_end_dt)
                   
                    if effective_end > effective_start:
                        work_hours_inside_shift = (effective_end - effective_start).total_seconds() / 3600
                        # إضافة ساعات الإجازة المعتمدة للعمل داخل الوردية
                        work_hours_inside_shift += leave_hours
        else:
            # في حالة عدم وجود وردية أو نظام ساعات
            work_hours_inside_shift = actual_work_periods_hours + leave_hours
            required_work_hours = 8
        # تجهيز فترات الحضور
        attendance_periods = []
        for attendance in day_attendances:
            attendance_periods.append({
                'check_in': str(attendance.checkInTime) if attendance.checkInTime else None,
                'check_out': str(attendance.checkOutTime) if attendance.checkOutTime else None,
                'check_in_reason': attendance.checkInReason,
                'check_out_reason': attendance.checkOutReason,
                'check_in_source': _attendance_registration_source(attendance) if attendance.checkInTime else None,
                'check_out_source': _attendance_registration_source(attendance) if attendance.checkOutTime else None,
            })
        # تحديد الحالة
        status = 'حاضر'
        if is_vacation_day:
            if holiday_info and hasattr(holiday_info, 'name'):
                status = f'حاضر (عطلة رسمية - {holiday_info.name})'
            elif holiday_info and hasattr(holiday_info, 'leave_type'):
                if holiday_info.leave_type == 'daily_leave':
                    status = 'حاضر (إجازة يومية معتمدة)'
                else:
                    status = 'حاضر (يوم إجازة)'
            else:
                status = 'حاضر (يوم إجازة)'
        elif is_late:
            status = 'متأخر'
       
        if not last_check_out:
            status += ' (لم يسجل خروج)'
        # إعداد معلومات الإجازة المعتمدة
        leave_info = None
        if holiday_info and hasattr(holiday_info, 'leave_type'):
            leave_info = {
                'id': holiday_info.id,
                'leave_type': holiday_info.leave_type,
                'transaction_id': holiday_info.transaction_id,
                'reason': holiday_info.reason,
                'notes': holiday_info.notes
            }
        return {
            'date': date.isoformat(),
            'day_name': get_arabic_day_name(date),
            'status': status,
            'is_vacation_day': is_vacation_day,
            'is_holiday': holiday_info is not None and hasattr(holiday_info, 'name'),
            'is_on_approved_leave': holiday_info is not None and hasattr(holiday_info, 'leave_type'),
            'holiday_info': {
                'name': holiday_info.name,
                'type': holiday_info.holiday_type,
                'is_paid': holiday_info.is_paid,
                'description': holiday_info.description
            } if holiday_info and hasattr(holiday_info, 'name') else None,
            'leave_info': leave_info,
            'approved_leave_hours': leave_hours,
            'leave_details': leave_details,
           
            # أوقات الحضور والانصراف المحدثة
            'required_check_in': str(shift_start_time) if shift_start_time else None,
            'required_check_out': str(shift_end_time) if shift_end_time else None,
            'actual_check_in': str(first_check_in) if first_check_in else None,
            'actual_check_out': str(last_check_out) if last_check_out else "",
            'check_in_source': _attendance_registration_source(first_check_in_att) if first_check_in else None,
            'check_out_source': _attendance_registration_source(last_check_out_att) if last_check_out else None,
           
            # ساعات العمل (مع مراعاة الإجازات المعتمدة)
            'total_actual_work_hours': round(total_actual_work_hours, 2),
            'work_hours_inside_shift': round(work_hours_inside_shift, 2),
            'required_work_hours': round(required_work_hours, 2) if not is_vacation_day else 0,
            'overtime_hours': round(overtime_hours, 2) if not (is_vacation_day and holiday_info and hasattr(holiday_info, 'name')) else 0,
           
            # التأخير والخروج المبكر (لا يطبق في العطل الرسمية أو الإجازات المعتمدة)
            'is_late': is_late and not (is_vacation_day and holiday_info),
            'is_early_leave': is_early_leave and not (is_vacation_day and holiday_info),
            'late_hours': round(late_hours, 2) if not (is_vacation_day and holiday_info) else 0,
            'early_leave_hours': round(early_leave_hours, 2) if not (is_vacation_day and holiday_info) else 0,
           
            'attendance_periods': attendance_periods,
            'shift_name': shift.name if shift else 'لا توجد وردية',
            'notes': f"فترات الحضور: {len(attendance_periods)}" +
                    (f" - عطلة رسمية: {holiday_info.name}" if holiday_info and hasattr(holiday_info, 'name') else
                     f" - إجازة معتمدة: {holiday_info.leave_type}" if holiday_info and hasattr(holiday_info, 'leave_type') else
                     " - يوم إجازة" if is_vacation_day else "") +
                    (f" - ساعات إجازة معتمدة: {leave_hours}" if leave_hours > 0 else "") +
                    (f" - استثناء دخول: {exc_in.reason}" if 'exc_in' in locals() and exc_in else "") +
                    (f" - استثناء خروج: {exc_out.reason}" if 'exc_out' in locals() and exc_out else "")
        }
   
    except Exception as e:
        print(f"خطأ في معالجة حضور اليوم {date}: {str(e)}")
        return create_absent_day_record_updated(date, shift, is_vacation_day, holiday_info)
    

def create_absent_day_record_updated(date, shift, is_vacation_day, holiday_info=None):
    """إنشاء سجل لليوم الغائب مع النظام المحدث ودعم العطل - الساعات المطلوبة = 0 للغائبين"""
    status = 'غائب'
    notes = 'لم يسجل حضور'

    # holiday_info قد يكون عطلة رسمية (Holiday) أو إجازة معتمدة (Leave) — كما في is_employee_vacation_day_updated
    is_official_holiday = holiday_info is not None and hasattr(holiday_info, 'name')
    is_approved_leave = holiday_info is not None and hasattr(holiday_info, 'leave_type')

    if is_vacation_day:
        if is_official_holiday:
            # يوم عطلة رسمية
            status = f'عطلة رسمية ({holiday_info.name})'
            notes = f'عطلة رسمية: {holiday_info.name}'
            if holiday_info.description:
                notes += f' - {holiday_info.description}'
        elif is_approved_leave:
            # إجازة معتمدة (يومية)
            status = 'إجازة يومية معتمدة' if holiday_info.leave_type == 'daily_leave' else 'إجازة معتمدة'
            notes = f'إجازة معتمدة: {holiday_info.leave_type}'
            if holiday_info.reason:
                notes += f' - {holiday_info.reason}'
        else:
            # إجازة أسبوعية أو حسب الوردية
            status = 'إجازة أسبوعية'
            notes = 'إجازة أسبوعية حسب الوردية'
    
    # الحصول على أوقات الوردية للتاريخ المحدد
    shift_start_time = None
    shift_end_time = None
    shift_name = shift.name if shift else 'لا توجد وردية'
    # تم تعديل هذا الجزء: الساعات المطلوبة = 0 للغائبين
    required_work_hours = 0  # دائماً 0 للغائبين بغض النظر عن اليوم

    if not is_vacation_day:
        is_ram, ramadan_cfg = is_ramadan_day(date)
        if is_ram and ramadan_cfg and is_ramadan_active_day(date):
            shift_start_time = ramadan_cfg['period1_start']
            shift_end_time = ramadan_cfg['period2_end']
            shift_name = 'وردية رمضان'
        elif shift:
            is_working_day, shift_start_time, shift_end_time = get_shift_schedule_for_date(shift, date)
    
    return {
        'date': date.isoformat(),
        'day_name': get_arabic_day_name(date),
        'status': status,
        'is_vacation_day': is_vacation_day,
        'is_holiday': is_official_holiday,
        'is_on_approved_leave': is_approved_leave,
        'holiday_info': {
            'name': holiday_info.name,
            'type': holiday_info.holiday_type,
            'is_paid': holiday_info.is_paid,
            'description': holiday_info.description
        } if is_official_holiday else None,
        'leave_info': {
            'id': holiday_info.id,
            'leave_type': holiday_info.leave_type,
            'transaction_id': holiday_info.transaction_id,
            'reason': holiday_info.reason,
            'notes': holiday_info.notes
        } if is_approved_leave else None,

        # أوقات مطلوبة محدثة
        'required_check_in': str(shift_start_time) if shift_start_time else None,
        'required_check_out': str(shift_end_time) if shift_end_time else None,
        'actual_check_in': None,
        'actual_check_out': None,
        'check_in_source': None,
        'check_out_source': None,
        
        # ساعات صفر
        'total_actual_work_hours': 0,
        'work_hours_inside_shift': 0,
        'required_work_hours': 0,  # دائماً 0 للغائبين
        'overtime_hours': 0,
        
        # لا يوجد تأخير أو خروج مبكر في العطل
        'is_late': False,
        'is_early_leave': False,
        'late_hours': 0,
        'early_leave_hours': 0,
        
        'attendance_periods': [],
        'shift_name': shift_name,
        'notes': notes
    }


def is_employee_vacation_day(employee, date, shift):
    """
    تحديد ما إذا كان اليوم يوم إجازة للموظف
    يمكن تطوير هذه الدالة حسب نظام الإجازات في الشركة
    """
    # مثال: الجمعة والسبت إجازة أسبوعية
    weekday = date.weekday()
    
    # إذا كان الموظف له وردية، تحقق من أيام عمل الوردية
    if shift:
        # يمكن إضافة حقل working_days في جدول Shift
        # افتراضياً: الجمعة (4) والسبت (5) إجازة
        if weekday in [4, 5]:  # الجمعة والسبت
            return True
    
    # يمكن إضافة فحص للإجازات الرسمية من جدول منفصل
    # مثال: جدول public_holidays
    
    return False




def get_arabic_day_name(date):
    """الحصول على اسم اليوم باللغة العربية"""
    arabic_days = {
        0: 'الاثنين',
        1: 'الثلاثاء', 
        2: 'الأربعاء',
        3: 'الخميس',
        4: 'الجمعة',
        5: 'السبت',
        6: 'الأحد'
    }
    return arabic_days.get(date.weekday(), 'غير محدد')


def is_employee_on_leave_updated(employee, target_date, shift):
    """
    تحديد ما إذا كان الموظف في إجازة في التاريخ المحدد
    يدعم الإجازات المعتمدة من نظام المعاملات
    """
    # أولاً: التحقق من العطل الرسمية
    holiday = Holiday.is_holiday(
        target_date, 
        employee.branch_id if hasattr(employee, 'branch_id') else None,
        employee.department_id if hasattr(employee, 'department_id') else None
    )
    
    if holiday:
        return True, holiday, 'holiday'  # إرجاع نوع الإجازة أيضاً
    
    # ثانياً: التحقق من الإجازات المعتمدة
    from app.models.leave import Leave
    leaves = Leave.get_employee_leaves_for_date(employee.id, target_date)
    
    for leave in leaves:
        if leave.is_date_covered_by_leave(target_date):
            return True, leave, 'approved_leave'
    
    # ثالثاً: التحقق من جدول الوردية إذا وجد
    if not shift:
        # إذا لم تكن هناك وردية، اعتبر الجمعة والسبت إجازة
        weekday = target_date.weekday()
        is_weekend = weekday in [4, 5]  # الجمعة والسبت
        return is_weekend, None, 'weekend'
    
    # تحقق من جدول الوردية الجديد
    is_working_day, _, _ = get_shift_schedule_for_date(shift, target_date)
    return not is_working_day, None, 'shift_off'

def is_employee_on_hourly_leave(employee, target_date, check_time):
    """
    فحص ما إذا كان الموظف في إجازة ساعية في الوقت المحدد
    """
    from app.models.leave import Leave
    leaves = Leave.get_employee_leaves_for_date(employee.id, target_date)
    
    for leave in leaves:
        if leave.leave_type == 'hourly_leave' and leave.is_time_covered_by_leave(target_date, check_time):
            return True, leave
    
    return False, None

def get_leave_hours_for_day(employee, target_date):
    """
    الحصول على عدد ساعات الإجازة المعتمدة للموظف في يوم محدد
    """
    from app.models.leave import Leave
    leaves = Leave.get_employee_leaves_for_date(employee.id, target_date)
    
    total_leave_hours = 0
    leave_details = []
    
    for leave in leaves:
        if leave.leave_type == 'hourly_leave' and leave.is_date_covered_by_leave(target_date):
            total_leave_hours += leave.hours or 0
            leave_details.append({
                'id': leave.id,
                'hours': leave.hours,
                'start_time': str(leave.start_time) if leave.start_time else None,
                'end_time': str(leave.end_time) if leave.end_time else None,
                'reason': leave.reason,
                'transaction_id': leave.transaction_id
            })
    
    return total_leave_hours, leave_details



# =======================
# Helper Functions المحدثة
# =======================

def get_day_name_english(date):
    """تحويل التاريخ إلى اسم اليوم بالإنجليزية"""
    days = {
        0: 'monday',    # الاثنين
        1: 'tuesday',   # الثلاثاء
        2: 'wednesday', # الأربعاء
        3: 'thursday',  # الخميس
        4: 'friday',    # الجمعة
        5: 'saturday',  # السبت
        6: 'sunday'     # الأحد
    }
    return days.get(date.weekday())

def get_shift_schedule_for_date(shift, target_date):
    """
    الحصول على جدول الوردية لتاريخ محدد
    يرجع: (is_working_day, start_time, end_time)
    يحترم التناوب الأسبوعي إن كان مفعّلاً على الوردية؛ وإلا السلوك السابق.
    """
    if not shift:
        return False, None, None
    if hasattr(shift, 'get_schedule_for_date'):
        return shift.get_schedule_for_date(target_date)

    # مسار احتياطي للتوافق إن لم تتوفر الدالة على الموديل
    if not shift.daily_schedule:
        return False, None, None

    day_name = get_day_name_english(target_date)
    day_schedule = shift.daily_schedule.get(day_name, {})

    if not day_schedule.get('is_active', False):
        return False, None, None

    try:
        start_time = time.fromisoformat(day_schedule.get('start_time', ''))
        end_time = time.fromisoformat(day_schedule.get('end_time', ''))
        return True, start_time, end_time
    except (ValueError, TypeError):
        return False, None, None

def calculate_shift_duration_for_date(shift, target_date):
    """حساب مدة الوردية لتاريخ محدد"""
    is_working_day, start_time, end_time = get_shift_schedule_for_date(shift, target_date)
    
    if not is_working_day or not start_time or not end_time:
        return 0
    
    start_seconds = start_time.hour * 3600 + start_time.minute * 60
    end_seconds = end_time.hour * 3600 + end_time.minute * 60
    
    # التعامل مع الورديات التي تمتد لليوم التالي
    if end_seconds < start_seconds:
        end_seconds += 24 * 3600
    
    duration_seconds = end_seconds - start_seconds
    return duration_seconds / 3600


# =======================
# Ramadan (وضع رمضان) - وردية مزدوجة الفترات
# =======================
# سلوك حساب ساعات العمل موثّق بالكامل في: docs/ramadan-work-hours-calculation.md
# ملخص: تُحسب كل ساعات العمل الفعلية (دخول→خروج) مع خصم الفجوة [16:30–20:15] فقط.
RAMADAN_ENABLED = True
RAMADAN_START_DATE = datetime(2026, 2, 19).date()   # 19/02/2026
RAMADAN_END_DATE = datetime(2026, 3, 20).date()    # 20/03/2026
RAMADAN_PERIOD1_START = time(10, 0, 0)             # 10:00
RAMADAN_PERIOD1_END = time(16, 30, 0)               # 16:30
RAMADAN_PERIOD2_START = time(20, 15, 0)             # 20:15
RAMADAN_PERIOD2_END = time(21, 37, 0)              # 21:37
RAMADAN_ALLOWED_DELAY_MINUTES = 15
RAMADAN_ALLOWED_EXIT_MINUTES = 15
# أيام غير فعالة في وردية رمضان (مثل الجمعة): تُعتبر يوم إجازة، والحضور فيها = يوم عمل بيوم إجازة
# نفس فكرة is_active في جدول الوردية. أرقام الأيام: 0=الاثنين، 4=الجمعة، 5=السبت
RAMADAN_INACTIVE_WEEKDAYS = [4]  # الجمعة


def is_ramadan_day(target_date):
    """هل التاريخ يقع ضمن فترة وضع رمضان؟ يرجع (is_ramadan, config أو None)."""
    if not RAMADAN_ENABLED:
        return False, None
    if not (RAMADAN_START_DATE <= target_date <= RAMADAN_END_DATE):
        return False, None
    config = {
        'period1_start': RAMADAN_PERIOD1_START,
        'period1_end': RAMADAN_PERIOD1_END,
        'period2_start': RAMADAN_PERIOD2_START,
        'period2_end': RAMADAN_PERIOD2_END,
        'allowed_delay_minutes': RAMADAN_ALLOWED_DELAY_MINUTES,
        'allowed_exit_minutes': RAMADAN_ALLOWED_EXIT_MINUTES,
        'inactive_weekdays': RAMADAN_INACTIVE_WEEKDAYS,
    }
    return True, config


def is_ramadan_active_day(target_date):
    """هل اليوم داخل نطاق رمضان وهو يوم فعال (غير مستثنى)؟ في الأيام غير الفعالة (مثل الجمعة) لا تُستخدم وردية رمضان ويُعتبر اليوم إجازة."""
    is_ram, config = is_ramadan_day(target_date)
    if not is_ram or not config:
        return False
    inactive = config.get('inactive_weekdays', [])
    return target_date.weekday() not in inactive


def _clip_time_to_ramadan_windows(t_start, t_end, config):
    """حساب عدد الساعات من (t_start, t_end) التي تقع داخل نوافذ رمضان فقط (للمرجعية/ساعات داخل الوردية)."""
    p1_s, p1_e = config['period1_start'], config['period1_end']
    p2_s, p2_e = config['period2_start'], config['period2_end']

    def to_seconds(t):
        return t.hour * 3600 + t.minute * 60 + t.second

    start_s = to_seconds(t_start)
    end_s = to_seconds(t_end)
    p1_s_s, p1_e_s = to_seconds(p1_s), to_seconds(p1_e)
    p2_s_s, p2_e_s = to_seconds(p2_s), to_seconds(p2_e)

    total = 0.0
    if start_s < p1_e_s and end_s > p1_s_s:
        total += (min(end_s, p1_e_s) - max(start_s, p1_s_s)) / 3600.0
    if start_s < p2_e_s and end_s > p2_s_s:
        total += (min(end_s, p2_e_s) - max(start_s, p2_s_s)) / 3600.0
    return total


def _ramadan_attendance_duration_hours(check_in_time, check_out_time):
    """حساب مدة الحضور الفعلية (دخول→خروج) بالساعات (للمرجعية)."""
    if not check_in_time or not check_out_time:
        return 0.0
    s_in = time_to_seconds(check_in_time)
    s_out = time_to_seconds(check_out_time)
    dur_seconds = s_out - s_in
    if dur_seconds < 0:
        dur_seconds += 24 * 3600  # فترة تمتد لليوم التالي
    return dur_seconds / 3600.0


def _ramadan_duration_minus_gap(check_in_time, check_out_time, config):
    """
    حساب مدة الحضور (دخول→خروج) مع استبعاد الوقت الواقع في الفجوة بين الفترتين.
    الفجوة = من نهاية الفترة الأولى (16:30) إلى بداية الفترة الثانية (20:15) — لا تُحسب كعمل (أساس وردية رمضان).
    ما قبل 10:00 أو بعد 21:37 أو داخل الفترتين يُحسب كاملاً.
    """
    if not check_in_time or not check_out_time:
        return 0.0
    p1_e = config['period1_end']   # 16:30
    p2_s = config['period2_start'] # 20:15
    gap_start_s = time_to_seconds(p1_e)
    gap_end_s = time_to_seconds(p2_s)

    start_s = time_to_seconds(check_in_time)
    end_s = time_to_seconds(check_out_time)
    if end_s <= start_s:
        end_s += 24 * 3600  # فترة تتجاوز منتصف الليل
    total_seconds = end_s - start_s
    # تقاطع فترة الحضور مع الفجوة [16:30, 20:15]
    overlap_start = max(start_s, gap_start_s)
    overlap_end = min(end_s, gap_end_s)
    overlap_seconds = max(0, overlap_end - overlap_start)
    counted_seconds = total_seconds - overlap_seconds
    return counted_seconds / 3600.0


def get_ramadan_work_hours_for_day(day_attendances, target_date):
    """
    حساب ساعات العمل لليوم في وضع رمضان.
    - تُحسب كل ساعات العمل الفعلية (دخول→خروج) ما عدا الوقت الواقع في الفجوة بين الفترتين
      (من 16:30 إلى 20:15) — لا يُحسب كعمل (أساس وردية رمضان).
    - ما قبل 10:00 أو بعد 21:37 أو داخل الفترة الأولى أو الثانية يُحسب كاملاً.
    يرجع dict أو None إذا لم يكن اليوم رمضاني أو كان يوماً غير فعال (مثل الجمعة).
    """
    is_ram, config = is_ramadan_day(target_date)
    if not is_ram or not config:
        return None
    if not is_ramadan_active_day(target_date):
        return None  # يوم غير فعال (مثل الجمعة): لا تُحسب وردية رمضان

    p1_s, p1_e = config['period1_start'], config['period1_end']
    p2_s, p2_e = config['period2_start'], config['period2_end']
    required_work_hours = (
        (time_to_seconds(p1_e) - time_to_seconds(p1_s)) / 3600.0 +
        (time_to_seconds(p2_e) - time_to_seconds(p2_s)) / 3600.0
    )

    first_check_in = None
    last_check_out = None
    total_work_hours = 0.0  # مجموع كل ساعات العمل الفعلية (كل فترة دخول→خروج)

    sorted_attendances = sorted(day_attendances, key=lambda x: x.createdAt if x.createdAt else datetime.min)
    for att in sorted_attendances:
        if not att.checkInTime or not att.checkOutTime:
            continue
        if first_check_in is None:
            first_check_in = att.checkInTime
        else:
            first_check_in = min(first_check_in, att.checkInTime)
        if last_check_out is None:
            last_check_out = att.checkOutTime
        else:
            last_check_out = max(last_check_out, att.checkOutTime)
        # احتساب ساعات العمل الفعلية مع خصم الوقت بين الفترتين (16:30–20:15)
        total_work_hours += _ramadan_duration_minus_gap(att.checkInTime, att.checkOutTime, config)

    if first_check_in is None:
        return {
            'total_work_hours': 0.0,
            'required_work_hours': required_work_hours,
            'period1_start': p1_s,
            'period2_end': p2_e,
            'first_check_in': None,
            'last_check_out': None,
            'is_late': False,
            'late_hours': 0.0,
            'is_early_leave': False,
            'early_leave_hours': 0.0,
            'work_hours_inside_shift': 0.0,
        }

    allowed_delay = timedelta(minutes=config['allowed_delay_minutes'])
    allowed_exit = timedelta(minutes=config['allowed_exit_minutes'])
    # التأخير: إذا أول دخول في الفترة الثانية فقط (≥ 20:15) يُقارن ببداية الفترة الثانية، وإلا ببداية الفترة الأولى
    if time_to_seconds(first_check_in) >= time_to_seconds(p2_s):
        expected_start = datetime.combine(target_date, p2_s)  # حضر الفترة الثانية فقط
    else:
        expected_start = datetime.combine(target_date, p1_s)
    actual_start = datetime.combine(target_date, first_check_in)
    is_late = actual_start > expected_start + allowed_delay
    late_hours = max(0.0, (actual_start - expected_start - allowed_delay).total_seconds() / 3600.0) if is_late else 0.0

    is_early_leave = False
    early_leave_hours = 0.0
    if last_check_out:
        if time_to_seconds(last_check_out) < time_to_seconds(p2_s):
            # لم يرجع في الفترة الثانية: الخروج المبكر من نهاية الفترة الأولى فقط
            expected_end = datetime.combine(target_date, p1_e)
            actual_end = datetime.combine(target_date, last_check_out)
            if actual_end < expected_end - allowed_exit:
                is_early_leave = True
                early_leave_hours = (expected_end - actual_end).total_seconds() / 3600.0
        else:
            # رجع في الفترة الثانية: خروج مبكر من نهاية الفترة الثانية
            expected_end_p2 = datetime.combine(target_date, p2_e)
            actual_end = datetime.combine(target_date, last_check_out)
            if actual_end < expected_end_p2 - allowed_exit:
                is_early_leave = True
                early_leave_hours = (expected_end_p2 - actual_end).total_seconds() / 3600.0
            # بالإضافة: خروج مبكر من الفترة الأولى (مثلاً طلع 3 والفترة الأولى بتخلص 4:30) = ساعة ونص تُحسب وتُخصم
            period1_last_out = None
            for att in sorted_attendances:
                if not att.checkInTime or not att.checkOutTime:
                    continue
                if time_to_seconds(att.checkOutTime) < time_to_seconds(p2_s):
                    if period1_last_out is None or time_to_seconds(att.checkOutTime) > time_to_seconds(period1_last_out):
                        period1_last_out = att.checkOutTime
            if period1_last_out is not None:
                expected_end_p1 = datetime.combine(target_date, p1_e)
                actual_end_p1 = datetime.combine(target_date, period1_last_out)
                if actual_end_p1 < expected_end_p1 - allowed_exit:
                    early_leave_hours += (expected_end_p1 - actual_end_p1).total_seconds() / 3600.0
                    if not is_early_leave:
                        is_early_leave = True

    return {
        'total_work_hours': total_work_hours,
        'required_work_hours': required_work_hours,
        'period1_start': p1_s,
        'period2_end': p2_e,
        'first_check_in': first_check_in,
        'last_check_out': last_check_out,
        'is_late': is_late,
        'late_hours': late_hours,
        'is_early_leave': is_early_leave,
        'early_leave_hours': early_leave_hours,
        'work_hours_inside_shift': total_work_hours,
    }


def is_employee_vacation_day_updated(employee, date, shift):
    """تحديد ما إذا كان اليوم يوم إجازة للموظف مع دعم نظام العطل والإجازات المعتمدة"""
    
    # أولاً: التحقق من العطل الرسمية
    holiday = Holiday.is_holiday(
        date, 
        employee.branch_id if hasattr(employee, 'branch_id') else None,
        employee.department_id if hasattr(employee, 'department_id') else None
    )
    
    if holiday:
        return True, holiday  # إرجاع معلومات العطلة الرسمية
    
    # ثانياً: التحقق من الإجازات المعتمدة
    from app.models.leave import Leave
    leaves = Leave.get_employee_leaves_for_date(employee.id, date)
    
    for leave in leaves:
        if leave.is_date_covered_by_leave(date):
            # إذا كانت إجازة يومية، اعتبر اليوم كله إجازة
            if leave.leave_type == 'daily_leave':
                return True, leave
            # إذا كانت إجازة ساعية، لا نعتبر اليوم كله إجازة
            # ولكن نتعامل معها في معالجة الحضور
    
    # ثالثاً: أثناء وضع رمضان، الأيام الفعالة فقط تعتبر أيام عمل؛ الأيام غير الفعالة (مثل الجمعة) = إجازة
    if is_ramadan_day(date)[0]:
        if not is_ramadan_active_day(date):
            return True, None  # يوم غير فعال برمضان (مثل الجمعة) = يوم إجازة، والحضور فيه = يوم عمل بيوم إجازة
        return False, None

    # رابعاً: التحقق من جدول الوردية إذا وجد
    if not shift:
        # إذا لم تكن هناك وردية، اعتبر الجمعة والسبت إجازة
        weekday = date.weekday()
        is_weekend = weekday in [4, 5]  # الجمعة والسبت
        return is_weekend, None
    
    # تحقق من جدول الوردية الجديد
    is_working_day, _, _ = get_shift_schedule_for_date(shift, date)
    return not is_working_day, None
    


# =======================
# Updated Functions
# =======================

def process_shift_attendance_updated(employee, employee_attendances, target_date):
    """معالجة حضور الموظف في نظام الورديات المحدث"""
    # وضع رمضان: تجاهل وردية الموظف واستخدام وردية رمضان المزدوجة (نفس شكل الـ response للفرونت)
    if is_ramadan_active_day(target_date):
        ramadan_data = get_ramadan_work_hours_for_day(employee_attendances, target_date)
        if ramadan_data is not None:
            total_work_seconds = int(ramadan_data['total_work_hours'] * 3600)
            total_work_time = timedelta(seconds=total_work_seconds)
            total_break_time = timedelta(0)
            p1_start = ramadan_data['period1_start']
            p2_end = ramadan_data['period2_end']
            first_ci = ramadan_data.get('first_check_in')
            last_co = ramadan_data.get('last_check_out')
            check_in_status = "Late" if ramadan_data['is_late'] else "On Time"
            if last_co is None:
                check_out_status = "No Check-out"
                actual_check_out_time = None
            else:
                check_out_status = "Early" if ramadan_data['is_early_leave'] else "On Time"
                actual_check_out_time = last_co
            actual_check_in_time = first_ci if first_ci else p1_start
            return format_attendance_summary_updated(
                employee, target_date, actual_check_in_time, check_in_status,
                actual_check_out_time, check_out_status, total_work_time,
                total_break_time, employee_attendances, p1_start, p2_end
            )

    shift = Shift.query.filter_by(id=employee.shift_id).first()
    if not shift:
        return None

    # الحصول على جدول الوردية لهذا التاريخ
    is_working_day, shift_start_time, shift_end_time = get_shift_schedule_for_date(shift, target_date)
    
    if not is_working_day:
        first_check_in = min(att.checkInTime for att in employee_attendances if att.checkInTime)
        last_check_out = max(
            (att.checkOutTime for att in employee_attendances if att.checkOutTime),
            default=None
        )

        total_work_time, total_break_time = calculate_work_and_break_time(employee_attendances)

        return format_attendance_summary_updated(
            employee, target_date, first_check_in, "Out of Shift",
            last_check_out, "Out of Shift", total_work_time,
            total_break_time, employee_attendances, None, None
        )

    # باقي المنطق في حال اليوم فعلاً من أيام العمل
    first_check_in = min(att.checkInTime for att in employee_attendances if att.checkInTime)
    last_check_out = max(
        (att.checkOutTime for att in employee_attendances if att.checkOutTime),
        default=None
    )

    from app.models.shift_exception import (
        resolve_check_in_grace_minutes,
        resolve_check_out_grace_minutes,
    )
    grace_in, open_in, _exc_in = resolve_check_in_grace_minutes(shift, target_date)
    grace_out, open_out, _exc_out = resolve_check_out_grace_minutes(shift, target_date)

    shift_start_seconds = time_to_seconds(shift_start_time)
    shift_end_seconds = time_to_seconds(shift_end_time)
    first_check_in_seconds = time_to_seconds(first_check_in)
    last_check_out_seconds = time_to_seconds(last_check_out) if last_check_out else None

    # حساب حالة الحضور (مع استثناءات الوردية إن وُجدت)
    if open_in or first_check_in_seconds <= shift_start_seconds + (grace_in or 0) * 60:
        actual_check_in_time = shift_start_time
        check_in_status = "On Time"
    else:
        actual_check_in_time = first_check_in
        check_in_status = "Late"

    # حساب حالة الانصراف (مع استثناءات الخروج المبكر إن وُجدت)
    if last_check_out:
        if open_out or last_check_out_seconds >= shift_end_seconds - (grace_out or 0) * 60:
            actual_check_out_time = shift_end_time
            check_out_status = "On Time"
        else:
            actual_check_out_time = last_check_out
            check_out_status = "Early"
    else:
        actual_check_out_time = None
        check_out_status = "No Check-out"

    total_work_time, total_break_time = calculate_work_and_break_time(employee_attendances)

    return format_attendance_summary_updated(
        employee, target_date, actual_check_in_time, check_in_status,
        actual_check_out_time, check_out_status, total_work_time,
        total_break_time, employee_attendances, shift_start_time, shift_end_time
    )


def format_attendance_summary_updated(employee, date_str, check_in_time, check_in_status,
                                    check_out_time, check_out_status, total_work_time,
                                    total_break_time, employee_attendances, 
                                    required_start_time, required_end_time):
    """تنسيق ملخص الحضور مع كامل بيانات الموظف المحدث"""
    
    # تحويل أوقات العمل والاستراحة
    total_work_hours, remainder_work = divmod(total_work_time.seconds, 3600)
    total_work_minutes = remainder_work // 60

    total_break_hours, remainder_break = divmod(total_break_time.seconds, 3600)
    total_break_minutes = remainder_break // 60

    # تحديد الإجراء التالي
    last_attendance = max(employee_attendances, key=lambda att: att.id)
    next_action = "check-out" if last_attendance.checkInTime and not last_attendance.checkOutTime else "check-in"

    # تجميع فترات الحضور
    attendance_periods = [{
        'checkInTime': str(att.checkInTime),
        'checkOutTime': str(att.checkOutTime) if att.checkOutTime else None,
        'checkInReason': att.checkInReason,
        'checkOutReason': att.checkOutReason,
        'attendanceId': att.id
    } for att in employee_attendances]

    # الحصول على الأوقات الفعلية للدخول والخروج (بدون قص)
    first_actual_check_in = min(att.checkInTime for att in employee_attendances if att.checkInTime)
    last_actual_check_out = max(
        (att.checkOutTime for att in employee_attendances if att.checkOutTime),
        default=None
    )

    # تجميع بيانات الموظف الكاملة
    employee_data = {
    'id': employee.id,
    'fingerprint_id': employee.fingerprint_id,
    'full_name': employee.full_name,
    'employee_type': employee.employee_type,
    'position': employee.position,
    'profession_id': employee.profession_id,
    'salary': float(employee.salary) if employee.salary else 0,
    'currency': currency_service.employee_currency(employee),
    'advancePercentage': float(employee.advancePercentage) if employee.advancePercentage else None,
    'certificates': employee.certificates,
    'date_of_birth': employee.date_of_birth.isoformat() if employee.date_of_birth else None,
    'place_of_birth': employee.place_of_birth,
    'id_card_number': employee.id_card_number,
    'national_id': employee.national_id,
    'residence': employee.residence,
    'mobile_1': employee.mobile_1,
    'mobile_2': employee.mobile_2,
    'mobile_3': employee.mobile_3,
    'work_system': employee.work_system,
    'shift_id': employee.shift_id,
    'worker_agreement': employee.worker_agreement,
    'notes': employee.notes,
    'insurance_deduction': float(employee.insurance_deduction) if employee.insurance_deduction else 0,
    'allowances': float(employee.allowances) if employee.allowances else 0,
    'date_of_joining': employee.date_of_joining.isoformat() if employee.date_of_joining else None,
    'created_at': employee.created_at.isoformat() if employee.created_at else None,
    'updated_at': employee.updated_at.isoformat() if employee.updated_at else None
}

    # إضافة بيانات المسمى الوظيفي إذا كان موظفاً دائماً
    if hasattr(employee, 'job_title') and employee.job_title:
        employee_data['job_title'] = {
            'id': employee.job_title.id,
            'title_name': employee.job_title.title_name
        }

    # إضافة بيانات المهنة إذا كان موظفاً مؤقتاً
    if hasattr(employee, 'profession') and employee.profession:
        employee_data['profession'] = {
            'id': employee.profession.id,
            'name': employee.profession.name,
            'hourly_rate': float(employee.profession.hourly_rate),
            'daily_rate': float(employee.profession.daily_rate)
        }

    # تجميع النتيجة النهائية
    return {
        'employee': employee_data,
        'date': date_str,
        'requiredCheckIn': str(required_start_time) if required_start_time else None,  # الوقت المطلوب المحدث
        'requiredCheckOut': str(required_end_time) if required_end_time else None,    # الوقت المطلوب المحدث
        'actualCheckIn': str(check_in_time),
        'checkInStatus': check_in_status,
        'actualCheckOut': str(check_out_time) if check_out_time else None,
        'checkOutStatus': check_out_status,
        'totalWorkTime': f"{total_work_hours} hours {total_work_minutes} minutes",
        'totalBreakTime': f"{total_break_hours} hours {total_break_minutes} minutes",
        'nextAction': next_action,
        'attendancePeriods': attendance_periods,
        'firstCheckIn': str(first_actual_check_in),  # الوقت الفعلي للدخول الأول
        'lastCheckOut': str(last_actual_check_out) if last_actual_check_out else None  # الوقت الفعلي للخروج الأخير
    }


# ========================================================================
# إدارة سجلات الحضور اليدوية
# ========================================================================

@attendance_bp.route('/api/attendances/manual/<int:attendance_id>', methods=['PUT'])
@token_required
def update_manual_attendance(user, attendance_id):
    """
    تعديل سجل حضور يدوي فقط
    - يسمح فقط بتعديل السجلات ذات source='manual'
    - يتطلب صلاحيات مدير
    """
    if user.user_type not in ['super_admin', 'branch_head', 'branch_deputy', 'department_head', 'department_deputy']:
        return jsonify({'message': 'غير مسموح: يتطلب صلاحيات مدير'}), 403

    attendance = Attendance.query.get(attendance_id)
    if not attendance:
        return jsonify({'message': 'سجل الحضور غير موجود'}), 404

    # التحقق من أن السجل يدوي
    if attendance.source != 'manual':
        return jsonify({'message': 'لا يمكن تعديل سجلات البصمة التلقائية'}), 403

    # التحقق من صلاحيات الوصول للموظف
    accessible_emp_ids = {e.id for e in user.get_accessible_employees()}
    if attendance.empId not in accessible_emp_ids:
        return jsonify({'message': 'غير مسموح: الموظف خارج نطاق صلاحياتك'}), 403

    data = request.get_json() or {}

    # تحديث الحقول المسموحة
    try:
        if 'checkInTime' in data:
            if data['checkInTime']:
                attendance.checkInTime = _parse_time_or_none(data['checkInTime'], 'checkInTime')
            else:
                attendance.checkInTime = None

        if 'checkOutTime' in data:
            if data['checkOutTime']:
                attendance.checkOutTime = _parse_time_or_none(data['checkOutTime'], 'checkOutTime')
            else:
                attendance.checkOutTime = None

        if 'checkInReason' in data:
            attendance.checkInReason = data['checkInReason']

        if 'checkOutReason' in data:
            attendance.checkOutReason = data['checkOutReason']

        if 'productionQuantity' in data:
            if data['productionQuantity'] is not None:
                attendance.productionQuantity = float(data['productionQuantity'])
            else:
                attendance.productionQuantity = None

        if 'status' in data and data['status'] in ['pending', 'approved', 'rejected']:
            attendance.status = data['status']

        # تحديث معلومات آخر تعديل
        attendance.created_by = user.username
        attendance.created_by_user_id = user.id

        db.session.commit()

        return jsonify({
            'message': 'تم تعديل سجل الحضور بنجاح',
            'attendance': _attendance_to_dict(attendance)
        }), 200

    except ValueError as e:
        db.session.rollback()
        return jsonify({'message': f'خطأ في صيغة البيانات: {str(e)}'}), 400
    except Exception as e:
        db.session.rollback()
        return jsonify({'message': f'فشل في تعديل السجل: {str(e)}'}), 500


@attendance_bp.route('/api/attendances/manual/<int:attendance_id>', methods=['DELETE'])
@token_required
def delete_manual_attendance(user, attendance_id):
    """
    حذف سجل حضور يدوي فقط
    - يسمح فقط بحذف السجلات ذات source='manual'
    - يتطلب صلاحيات مدير
    """
    if user.user_type not in ['super_admin', 'branch_head', 'branch_deputy', 'department_head', 'department_deputy']:
        return jsonify({'message': 'غير مسموح: يتطلب صلاحيات مدير'}), 403

    attendance = Attendance.query.get(attendance_id)
    if not attendance:
        return jsonify({'message': 'سجل الحضور غير موجود'}), 404

    # التحقق من أن السجل يدوي
    if attendance.source != 'manual':
        return jsonify({'message': 'لا يمكن حذف سجلات البصمة التلقائية'}), 403

    # التحقق من صلاحيات الوصول للموظف
    accessible_emp_ids = {e.id for e in user.get_accessible_employees()}
    if attendance.empId not in accessible_emp_ids:
        return jsonify({'message': 'غير مسموح: الموظف خارج نطاق صلاحياتك'}), 403

    try:
        attendance_info = _attendance_to_dict(attendance)
        db.session.delete(attendance)
        db.session.commit()

        return jsonify({
            'message': 'تم حذف سجل الحضور بنجاح',
            'deleted_attendance': attendance_info
        }), 200

    except Exception as e:
        db.session.rollback()
        return jsonify({'message': f'فشل في حذف السجل: {str(e)}'}), 500


@attendance_bp.route('/api/attendances/manual', methods=['GET'])
@token_required
def get_manual_attendances(user):
    """
    الحصول على جميع سجلات الحضور اليدوية
    - يمكن فلترة حسب الموظف والتاريخ
    - يعرض فقط السجلات ضمن صلاحيات المستخدم
    """
    if user.user_type not in ['super_admin', 'dev', 'hr_viewer', 'branch_head', 'branch_deputy', 'department_head', 'department_deputy']:
        return jsonify({'message': 'غير مسموح: يتطلب صلاحيات مدير'}), 403

    # الحصول على معاملات الاستعلام
    emp_id = request.args.get('empId', type=int)
    start_date = request.args.get('startDate')
    end_date = request.args.get('endDate')

    # التحقق من صلاحيات الوصول
    accessible_emp_ids = {e.id for e in user.get_accessible_employees()}

    # بناء الاستعلام
    query = Attendance.query.filter(Attendance.source == 'manual')

    if emp_id:
        if emp_id not in accessible_emp_ids:
            return jsonify({'message': 'غير مسموح: الموظف خارج نطاق صلاحياتك'}), 403
        query = query.filter(Attendance.empId == emp_id)
    else:
        query = query.filter(Attendance.empId.in_(accessible_emp_ids))

    if start_date:
        try:
            start = datetime.strptime(start_date, '%Y-%m-%d').date()
            query = query.filter(Attendance.createdAt >= start)
        except ValueError:
            return jsonify({'message': 'صيغة تاريخ البداية غير صحيحة'}), 400

    if end_date:
        try:
            end = datetime.strptime(end_date, '%Y-%m-%d').date()
            query = query.filter(Attendance.createdAt <= end)
        except ValueError:
            return jsonify({'message': 'صيغة تاريخ النهاية غير صحيحة'}), 400

    # تنفيذ الاستعلام
    attendances = query.order_by(Attendance.createdAt.desc()).all()

    return jsonify({
        'count': len(attendances),
        'attendances': [_attendance_to_dict(att) for att in attendances]
    }), 200