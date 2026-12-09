from flask import Blueprint, request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from app.models import User
from app.utils import generate_token, token_required
from app import db

auth_routes = Blueprint('auth', __name__)

@auth_routes.route('/api/auth/register', methods=['POST'])
@token_required
def register(current_user):
    # أمان: كان هذا المسار مفتوحاً بدون تسجيل دخول (أي أحد يقدر ينشئ super_admin).
    # الآن لمدير النظام فقط. (الواجهة تنشئ المستخدمين عبر POST /api/users.)
    if not current_user.is_super_admin():
        return jsonify({'message': 'غير مصرح: لمدير النظام فقط'}), 403

    data = request.get_json() or {}

    # لا ينشئ حساب dev إلا dev آخر
    if data.get('user_type') == 'dev' and not current_user.is_dev():
        return jsonify({'message': 'غير مصرح بإنشاء هذا النوع من المستخدمين'}), 403

    # تحقق من الحقول المطلوبة
    required_fields = ['username', 'password', 'user_type', 'is_active']
    for field in required_fields:
        if field not in data:
            return jsonify({'message': f'الرجاء إدخال الحقل: {field}'}), 400

    # تحقق من عدم تكرار اسم المستخدم
    if User.query.filter_by(username=data['username']).first():
        return jsonify({'message': 'اسم المستخدم مستخدم بالفعل'}), 409

    # إنشاء المستخدم
    hashed_password = generate_password_hash(data['password'])
    new_user = User(
        username=data['username'],
        password=hashed_password,
        user_type=data['user_type'],
        is_active=data.get('is_active', True),
        employee_id=data.get('employee_id'),
        department_id=data.get('department_id'),
        branch_id=data.get('branch_id')
    )

    db.session.add(new_user)
    db.session.commit()
    
    return jsonify({'message': 'تم إنشاء المستخدم بنجاح'}), 201

# حقول يستطيع المستخدم تعديلها في حسابه هو (صفحة البروفايل)
_SELF_EDITABLE_FIELDS = {'username', 'password'}


@auth_routes.route('/api/auth/update/<int:user_id>', methods=['PUT'])
@token_required
def update_user(current_user, user_id):
    # أمان: كان هذا المسار مفتوحاً بدون تسجيل دخول (أي أحد يغيّر نوع/كلمة مرور أي مستخدم).
    # الآن: المستخدم يعدّل اسمه وكلمة مروره فقط في حسابه، ومدير النظام يعدّل أي مستخدم.
    data = request.get_json() or {}

    user = User.query.get(user_id)
    if not user:
        return jsonify({'message': 'المستخدم غير موجود'}), 404

    # حسابات dev لا يصل إليها إلا dev
    if user.is_dev() and not current_user.is_dev():
        return jsonify({'message': 'المستخدم غير موجود'}), 404

    is_self = current_user.id == user.id
    if not current_user.is_super_admin():
        if not is_self:
            return jsonify({'message': 'غير مصرح: لا يمكنك تعديل حساب مستخدم آخر'}), 403
        forbidden = sorted(set(data) - _SELF_EDITABLE_FIELDS)
        if forbidden:
            return jsonify({'message': 'غير مصرح بتعديل هذه الحقول: ' + ', '.join(forbidden)}), 403

    # لا يرقّي أحدٌ مستخدماً إلى dev إلا dev
    if data.get('user_type') == 'dev' and not current_user.is_dev():
        return jsonify({'message': 'غير مصرح بهذا النوع من المستخدمين'}), 403

    # تحديث اسم المستخدم إن وجد
    if 'username' in data:
        # تحقق من التكرار
        if User.query.filter_by(username=data['username']).first() and data['username'] != user.username:
            return jsonify({'message': 'اسم المستخدم مستخدم بالفعل'}), 409
        user.username = data['username']

    # تحديث كلمة المرور
    if 'password' in data and data['password']:
        user.password = generate_password_hash(data['password'])

    # تحديث نوع المستخدم
    if 'user_type' in data:
        user.user_type = data['user_type']

    # تحديث حالة التفعيل
    if 'is_active' in data:
        user.is_active = data['is_active']

    # تحديث الربط بالموظف، القسم، الفرع
    user.employee_id = data.get('employee_id', user.employee_id)
    user.department_id = data.get('department_id', user.department_id)
    user.branch_id = data.get('branch_id', user.branch_id)

    db.session.commit()

    return jsonify({'message': 'تم تحديث بيانات المستخدم بنجاح'}), 200


@auth_routes.route('/api/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    
    if not data or not data.get('username') or not data.get('password'):
        return jsonify({'message': 'يرجى إدخال اسم المستخدم وكلمة المرور'}), 400
    
    user = User.query.filter_by(username=data.get('username')).first()
    
    if not user or not user.check_password(data.get('password')):
        return jsonify({'message': 'اسم المستخدم أو كلمة المرور غير صحيحة'}), 401
    
    if not user.is_active:
        return jsonify({'message': 'الحساب غير نشط'}), 403
    
    # توليد الرمز
    token = generate_token(user)
    
    # معلومات المستخدم (القسم/الفرع الأساسي للانتماء + كل الإدارات المتعددة)
    managed_departments = user.get_managed_departments_details()
    managed_branches = user.get_managed_branches_details()
    user_info = {
        'id': user.id,
        'username': user.username,
        'user_type': user.user_type,
        'allow_manual_attendance': bool(getattr(user, 'allow_manual_attendance', False)),
        'app_access_require_checkin': bool(getattr(user, 'app_access_require_checkin', False)),
        'employee': {
            'id': user.employee.id,
            'full_name': user.employee.full_name
        } if user.employee else None,
        'department': {
            'id': user.department.id,
            'name': user.department.name
        } if user.department else None,
        'branch': {
            'id': user.branch.id,
            'name': user.branch.name
        } if user.branch else None,
        'managed_departments': managed_departments,
        'managed_branches': managed_branches,
    }
    
    return jsonify({
        'token': token,
        'user': user_info
    }), 200


def create_super_admin():
    """
    إنشاء حساب super admin إذا لم يكن موجوداً
    """
    # التحقق من وجود super admin (أو اسم المستخدم admin بأي نوع، لتجنب تكرار اسم المستخدم)
    admin = User.query.filter(
        db.or_(User.user_type == 'super_admin', User.username == 'admin')
    ).first()
    if not admin:
        # إنشاء مستخدم super admin جديد
        admin = User(
            username='admin',
            user_type='super_admin',
            is_active=True
        )
        admin.set_password('admin')  # كلمة مرور افتراضية (يجب تغييرها)
        
        db.session.add(admin)
        db.session.commit()
        print("تم إنشاء حساب super admin بنجاح")
    else:
        print("حساب super admin موجود بالفعل")

@auth_routes.route('/api/health', methods=['GET'])
def health():
    return jsonify({
        'status' : "success" 
    })
