import jwt
import datetime
from flask import current_app

def generate_token(user):
  
    payload = {
        'user_id': user.id,
        'username': user.username,
        'user_type': user.user_type,
        'employee_id': user.employee_id,
        'department_id': user.department_id,
        'branch_id': user.branch_id,
        'exp': datetime.datetime.utcnow() + datetime.timedelta(days=360)
    }
    return jwt.encode(payload, current_app.config['SECRET_KEY'], algorithm='HS256')

def verify_token(token):
  
    try:
        payload = jwt.decode(token, current_app.config['SECRET_KEY'], algorithms=['HS256'])
        return payload
    except:
        return None


from functools import wraps
from flask import request, jsonify
from app.models.user import User

import re

# طلبات غير القراءة المسموحة لمستخدم الموارد البشرية (hr_viewer): كلها تخص حسابه فقط.
_HR_VIEWER_WRITE_WHITELIST = (
    ('PUT', re.compile(r'^/api/notifications/\d+/(read|unread)$')),
    ('PUT', re.compile(r'^/api/notifications/mark-all-read$')),
    ('DELETE', re.compile(r'^/api/notifications/\d+$')),
    ('POST', re.compile(r'^/api/notifications/device-token$')),
    ('DELETE', re.compile(r'^/api/notifications/device-token$')),
    ('PUT', re.compile(r'^/api/notifications/settings$')),
)
# مسارات تخص حساب المستخدم نفسه فقط (رقم المستخدم في المسار يجب أن يطابقه):
# تغيير كلمة المرور، وتعديل البروفايل (الاسم/كلمة المرور فقط، يفرضه update_user)
_HR_VIEWER_OWN_ACCOUNT = (
    re.compile(r'^/api/users/(\d+)/change-password$'),
    re.compile(r'^/api/auth/update/(\d+)$'),
)


def _hr_viewer_request_allowed(user):
    """هل يُسمح لمستخدم الموارد البشرية بهذا الطلب؟ القراءة دائماً، والتعديل لحسابه فقط."""
    method = request.method.upper()
    if method in ('GET', 'HEAD', 'OPTIONS'):
        return True
    path = request.path.rstrip('/')
    for allowed_method, pattern in _HR_VIEWER_WRITE_WHITELIST:
        if method == allowed_method and pattern.match(path):
            return True
    if method == 'PUT':
        for pattern in _HR_VIEWER_OWN_ACCOUNT:
            m = pattern.match(path)
            if m and int(m.group(1)) == user.id:
                return True
    return False


def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None

        # التحقق من وجود الرمز في رأس الطلب
        if 'Authorization' in request.headers:
            try:
                token = request.headers['Authorization'].split(" ")[1]
            except IndexError:
                return jsonify({'message': 'صيغة الرمز غير صالحة'}), 401

        if not token:
            return jsonify({'message': 'الرمز مفقود'}), 401

        # التحقق من صحة الرمز
        payload = verify_token(token)
        if not payload:
            return jsonify({'message': 'رمز غير صالح أو منتهي الصلاحية'}), 401

        # الحصول على المستخدم من قاعدة البيانات
        user = User.query.get(payload['user_id'])
        if not user:
            return jsonify({'message': 'المستخدم غير موجود'}), 404
        
        if not user.is_active:
            return jsonify({'message': 'الحساب غير نشط'}), 403

        # مستخدم الموارد البشرية (hr_viewer) للعرض فقط: يُرفض أي طلب تعديل
        # مركزياً هنا، إلا ما يخص حسابه الشخصي (الإشعارات وكلمة مروره).
        if user.is_hr_viewer() and not _hr_viewer_request_allowed(user):
            return jsonify({'message': 'حساب الموارد البشرية للعرض فقط: لا يمكنك تعديل البيانات'}), 403

        # تمرير كائن المستخدم إلى المسار
        return f(user, *args, **kwargs)

    return decorated

def super_admin_required(f):
    """يُوضع تحت token_required: يسمح فقط للمدير العام (super_admin أو dev)."""
    @wraps(f)
    def decorated_function(user, *args, **kwargs):
        if not user.is_super_admin():
            return jsonify({'message': 'هذه العملية متاحة للمدير العام فقط'}), 403
        return f(user, *args, **kwargs)
    return decorated_function


def permission_required(action, resource):
    def decorator(f):
        @wraps(f)
        def decorated_function(user, *args, **kwargs):
            # التحقق من صلاحيات المستخدم
            if not user.has_permission(action, resource):
                return jsonify({'message': 'ليس لديك صلاحية للوصول إلى هذا المورد'}), 403
            
            return f(user, *args, **kwargs)
        return decorated_function
    return decorator