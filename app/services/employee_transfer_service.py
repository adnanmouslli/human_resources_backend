# app/services/employee_transfer_service.py
# نقل موظف بين الأقسام/الفروع مع حفظ سجل النقل.
#
# كل سجلات الموظف (حضور، إجازات، سلف، مكافآت، جزاءات، معاملات، KPI...) مربوطة بـ employee_id فقط،
# وصلاحية رئيس القسم تُحسب من قسم الموظف الحالي. لذلك تغيير employees.department_id يكفي
# ليرى رئيس القسم الجديد كل تاريخ الموظف، وتنتقل له المعاملات المعلقة تلقائياً.

import logging
from datetime import date, datetime

from app import db
from app.models.branch import Branch
from app.models.department import BranchDepartment, Department
from app.models.employee_transfer import EmployeeTransfer
from app.models.notification import NotificationPriority, NotificationType

logger = logging.getLogger(__name__)

# أنواع الحسابات الإدارية: نقلها يغيّر صلاحيات إدارة، فيتم من شاشة التعيين لا من هنا
MANAGER_USER_TYPES = ('branch_head', 'branch_deputy', 'department_head', 'department_deputy')

# قيمة تعني "لم يُرسل فرع": يبقى فرع الموظف كما هو
KEEP = object()


class TransferError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def can_transfer(actor, employee, target_branch_id):
    """المدير العام دائماً؛ رئيس الفرع (لا النائب) بين أقسام فروعه فقط؛ ولا أحد ينقل نفسه."""
    if actor.employee_id and actor.employee_id == employee.id:
        return False
    if actor.is_super_admin():
        return True
    if actor.is_branch_head():
        managed = set(actor.get_effective_managed_branch_ids())
        return employee.branch_id in managed and target_branch_id in managed
    return False


def transfer_options(actor, employee):
    """
    خيارات النقل المتاحة للمستخدم الحالي (لشاشة النقل في الواجهة):
    {can_transfer, reason, branches: [{id, name, departments: [{id, name}]}], allow_no_branch, no_branch_departments}
    """
    result = {'can_transfer': False, 'reason': None, 'branches': [],
              'allow_no_branch': False, 'no_branch_departments': []}

    if actor.employee_id and actor.employee_id == employee.id:
        result['reason'] = 'لا يمكنك نقل نفسك'
        return result
    if actor.is_super_admin():
        branches = Branch.query.order_by(Branch.name).all()
    elif actor.is_branch_head() and employee.branch_id in set(actor.get_effective_managed_branch_ids()):
        ids = actor.get_effective_managed_branch_ids()
        branches = Branch.query.filter(Branch.id.in_(ids)).order_by(Branch.name).all()
    else:
        result['reason'] = 'نقل الموظفين متاح للمدير العام، ولرئيس الفرع بين أقسام فروعه'
        return result

    if not employee.is_active:
        result['reason'] = 'لا يمكن نقل موظف غير مفعّل'
        return result
    account = employee.user_account
    if account and account.user_type in MANAGER_USER_TYPES:
        result['reason'] = 'الموظف لديه منصب إداري (رئيس/نائب). عدّل مناصبه من شاشة تعيين الموظفين أولاً'
        return result

    result['can_transfer'] = True
    result['branches'] = [{
        'id': b.id,
        'name': b.name,
        'departments': [{'id': d.id, 'name': d.name}
                        for d in sorted(b.departments, key=lambda d: d.name)],
    } for b in branches]
    if actor.is_super_admin():
        result['allow_no_branch'] = True
        result['no_branch_departments'] = [
            {'id': d.id, 'name': d.name} for d in Department.query.order_by(Department.name).all()
        ]
    return result


def _parse_effective_date(value):
    if value in (None, ''):
        return date.today()
    if isinstance(value, date):
        parsed = value
    else:
        try:
            parsed = datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
        except ValueError:
            raise TransferError('صيغة تاريخ السريان غير صحيحة (المطلوب YYYY-MM-DD)')
    if parsed > date.today():
        raise TransferError('لا يمكن أن يكون تاريخ السريان في المستقبل: النقل يُطبَّق فور تنفيذه')
    return parsed


def _clean_text(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _manager_user_ids(department_id=None, branch_id=None):
    ids = set()
    if department_id:
        dept = Department.query.get(department_id)
        if dept:
            ids.update(u.id for u in dept.get_department_heads())
            ids.update(u.id for u in dept.get_department_deputies())
    if branch_id:
        branch = Branch.query.get(branch_id)
        if branch:
            ids.update(u.id for u in branch.get_branch_heads())
            ids.update(u.id for u in branch.get_branch_deputies())
    return ids


def _pending_transactions_count(employee_id):
    from app.models.transaction import Transaction
    return Transaction.query.filter_by(employee_id=employee_id, status='pending').count()


def transfer_employee(actor, employee, data):
    """
    ينقل الموظف ويحفظ السجل في معاملة واحدة. يرمي TransferError عند رفض الطلب.
    data: department_id (مطلوب)، branch_id (اختياري: غيابه = نفس الفرع)، effective_date، reason، notes.
    يعيد (سجل النقل, قائمة تنبيهات).
    """
    if not employee.is_active:
        raise TransferError('لا يمكن نقل موظف غير مفعّل')

    try:
        to_department_id = int(data.get('department_id'))
    except (TypeError, ValueError):
        raise TransferError('القسم الجديد (department_id) مطلوب')
    to_department = Department.query.get(to_department_id)
    if not to_department:
        raise TransferError('القسم المحدد غير موجود', 404)

    raw_branch = data['branch_id'] if 'branch_id' in data else KEEP
    if raw_branch is KEEP:
        to_branch_id = employee.branch_id
    elif raw_branch in (None, ''):
        to_branch_id = None
    else:
        try:
            to_branch_id = int(raw_branch)
        except (TypeError, ValueError):
            raise TransferError('رقم الفرع غير صحيح')
    to_branch = Branch.query.get(to_branch_id) if to_branch_id else None
    if to_branch_id and not to_branch:
        raise TransferError('الفرع المحدد غير موجود', 404)

    if to_branch_id and not BranchDepartment.query.filter_by(
        branch_id=to_branch_id, department_id=to_department_id
    ).first():
        raise TransferError('القسم غير متوفر في الفرع المحدد')

    if to_department_id == employee.department_id and to_branch_id == employee.branch_id:
        raise TransferError('الموظف موجود أصلاً في هذا القسم والفرع')

    if not can_transfer(actor, employee, to_branch_id):
        raise TransferError('ليس لديك صلاحية نقل هذا الموظف إلى هذا القسم/الفرع', 403)

    account = employee.user_account
    if account and account.user_type in MANAGER_USER_TYPES:
        raise TransferError(
            'الموظف لديه منصب إداري (رئيس/نائب). عدّل مناصبه من شاشة تعيين الموظفين أولاً، ثم انقله',
            409,
        )

    effective_date = _parse_effective_date(data.get('effective_date'))

    from_department = employee.department
    from_branch = employee.branch
    transfer = EmployeeTransfer(
        employee_id=employee.id,
        from_department_id=employee.department_id,
        from_department_name=from_department.name if from_department else None,
        to_department_id=to_department_id,
        to_department_name=to_department.name,
        from_branch_id=employee.branch_id,
        from_branch_name=from_branch.name if from_branch else None,
        to_branch_id=to_branch_id,
        to_branch_name=to_branch.name if to_branch else None,
        effective_date=effective_date,
        reason=_clean_text(data.get('reason')),
        notes=_clean_text(data.get('notes')),
        transferred_by_id=actor.id,
        transferred_by_name=actor.username,
    )

    employee.department_id = to_department_id
    employee.branch_id = to_branch_id
    # حساب الموظف العادي: نُبقي الحقول القديمة متطابقة مع انتمائه حتى لا تبقى قيمة قديمة
    if account:
        account.department_id = to_department_id
        account.branch_id = to_branch_id

    db.session.add(transfer)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    warnings = []
    pending = _pending_transactions_count(employee.id)
    if pending:
        warnings.append(
            f'للموظف {pending} معاملة معلقة: أصبحت بانتظار موافقة مدراء القسم/الفرع الجديد'
        )

    _notify_transfer(actor, employee, transfer)
    return transfer, warnings


def _notify_transfer(actor, employee, transfer):
    """إشعار مدراء القسم/الفرع القديم والجديد والموظف. فشل الإشعار لا يلغي النقل."""
    from app.services.employee_notifications import notify_employee
    from app.services.notification_service import NotificationService

    frm = transfer.from_department_name or 'بدون قسم'
    to = transfer.to_department_name or 'بدون قسم'
    extra = {'employee_id': employee.id, 'transfer_id': transfer.id}
    try:
        old_ids = _manager_user_ids(transfer.from_department_id, transfer.from_branch_id)
        new_ids = _manager_user_ids(transfer.to_department_id, transfer.to_branch_id)
        old_only = old_ids - new_ids - {actor.id}
        new_ids = new_ids - {actor.id}
        if old_only:
            NotificationService.send_notification_to_multiple(
                recipient_ids=sorted(old_only),
                title='نقل موظف من قسمك',
                message=f'نُقل الموظف {employee.full_name} من قسم {frm} إلى قسم {to}.',
                notification_type=NotificationType.GENERAL.value,
                sender_id=actor.id,
                entity_type='employee_transfer',
                entity_id=transfer.id,
                extra_data=extra,
            )
        if new_ids:
            NotificationService.send_notification_to_multiple(
                recipient_ids=sorted(new_ids),
                title='موظف جديد في قسمك',
                message=f'انضم الموظف {employee.full_name} إلى قسم {to} منقولاً من قسم {frm}. '
                        'سجلاته السابقة كلها متاحة لك.',
                notification_type=NotificationType.GENERAL.value,
                priority=NotificationPriority.MEDIUM.value,
                sender_id=actor.id,
                entity_type='employee_transfer',
                entity_id=transfer.id,
                extra_data=extra,
            )
    except Exception as e:
        db.session.rollback()
        logger.error('فشل إشعار مدراء نقل الموظف %s: %s', employee.id, e)

    notify_employee(
        employee.id,
        title='تم نقلك إلى قسم جديد',
        message=f'تم نقلك من قسم {frm} إلى قسم {to}.',
        notification_type=NotificationType.GENERAL.value,
        entity_type='employee_transfer',
        entity_id=transfer.id,
        sender_id=actor.id,
        extra_data=extra,
    )
