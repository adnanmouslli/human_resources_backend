# app/routes/employee_transfer.py
# نقل الموظف بين الأقسام/الفروع وسجل النقل.

from datetime import datetime

from flask import Blueprint, jsonify, request

from app import db
from app.models.employee import Employee
from app.models.employee_transfer import EmployeeTransfer
from app.services.employee_transfer_service import TransferError, transfer_employee, transfer_options
from app.utils import token_required

employee_transfer_bp = Blueprint('employee_transfer', __name__)


def _can_view_employee(user, employee):
    if user.can_view_all():
        return True
    if user.employee_id == employee.id:
        return True
    return employee.id in {e.id for e in user.get_accessible_employees(include_inactive=True)}


@employee_transfer_bp.route('/api/employees/<int:emp_id>/transfer', methods=['POST'])
@token_required
def transfer(user, emp_id):
    """
    نقل موظف. الجسم: {department_id, branch_id?, effective_date?, reason?, notes?}
    branch_id غائب = يبقى الفرع نفسه. للمدير العام، ولرئيس الفرع بين أقسام فروعه.
    """
    employee = Employee.query.get(emp_id)
    if not employee:
        return jsonify({'message': 'الموظف غير موجود'}), 404

    data = request.get_json(silent=True) or {}
    try:
        record, warnings = transfer_employee(user, employee, data)
    except TransferError as e:
        return jsonify({'message': e.message}), e.status
    except Exception as e:
        db.session.rollback()
        return jsonify({'message': 'حدث خطأ أثناء نقل الموظف', 'error': str(e)}), 500

    return jsonify({
        'message': 'تم نقل الموظف بنجاح',
        'transfer': record.to_dict(),
        'warnings': warnings,
        'employee': {
            'id': employee.id,
            'full_name': employee.full_name,
            'department_id': employee.department_id,
            'department_name': record.to_department_name,
            'branch_id': employee.branch_id,
            'branch_name': record.to_branch_name,
        },
    }), 200


@employee_transfer_bp.route('/api/employees/<int:emp_id>/transfer-options', methods=['GET'])
@token_required
def employee_transfer_options(user, emp_id):
    """هل يستطيع المستخدم الحالي نقل هذا الموظف، وإلى أي فروع/أقسام؟"""
    employee = Employee.query.get(emp_id)
    if not employee:
        return jsonify({'message': 'الموظف غير موجود'}), 404
    if not _can_view_employee(user, employee):
        return jsonify({'message': 'ليس لديك صلاحية عرض هذا الموظف'}), 403
    options = transfer_options(user, employee)
    options['current'] = {
        'department_id': employee.department_id,
        'department_name': employee.department.name if employee.department else None,
        'branch_id': employee.branch_id,
        'branch_name': employee.branch.name if employee.branch else None,
    }
    return jsonify(options), 200


@employee_transfer_bp.route('/api/employees/<int:emp_id>/transfers', methods=['GET'])
@token_required
def employee_transfers(user, emp_id):
    """سجل نقل موظف واحد (الأحدث أولاً) لمن يحق له رؤية الموظف."""
    employee = Employee.query.get(emp_id)
    if not employee:
        return jsonify({'message': 'الموظف غير موجود'}), 404
    if not _can_view_employee(user, employee):
        return jsonify({'message': 'ليس لديك صلاحية عرض هذا الموظف'}), 403

    rows = (EmployeeTransfer.query.filter_by(employee_id=emp_id)
            .order_by(EmployeeTransfer.effective_date.desc(), EmployeeTransfer.id.desc()).all())
    return jsonify({'employee_id': emp_id, 'transfers': [r.to_dict() for r in rows]}), 200


@employee_transfer_bp.route('/api/employee-transfers', methods=['GET'])
@token_required
def all_transfers(user):
    """
    كل عمليات النقل للمدير العام والموارد البشرية.
    فلاتر اختيارية: department_id (من أو إلى)، branch_id (من أو إلى)، from_date، to_date (YYYY-MM-DD).
    """
    if not user.can_view_all():
        return jsonify({'message': 'ليس لديك صلاحية عرض سجل النقل'}), 403

    query = EmployeeTransfer.query
    dept_id = request.args.get('department_id', type=int)
    if dept_id:
        query = query.filter(db.or_(EmployeeTransfer.from_department_id == dept_id,
                                    EmployeeTransfer.to_department_id == dept_id))
    branch_id = request.args.get('branch_id', type=int)
    if branch_id:
        query = query.filter(db.or_(EmployeeTransfer.from_branch_id == branch_id,
                                    EmployeeTransfer.to_branch_id == branch_id))
    for arg, op in (('from_date', '__ge__'), ('to_date', '__le__')):
        value = request.args.get(arg)
        if value:
            try:
                day = datetime.strptime(value, '%Y-%m-%d').date()
            except ValueError:
                return jsonify({'message': f'صيغة {arg} غير صحيحة (المطلوب YYYY-MM-DD)'}), 400
            query = query.filter(getattr(EmployeeTransfer.effective_date, op)(day))

    rows = query.order_by(EmployeeTransfer.effective_date.desc(), EmployeeTransfer.id.desc()).all()
    names = dict(db.session.query(Employee.id, Employee.full_name)
                 .filter(Employee.id.in_({r.employee_id for r in rows})).all()) if rows else {}
    result = []
    for r in rows:
        item = r.to_dict()
        item['employee_name'] = names.get(r.employee_id)
        result.append(item)
    return jsonify({'transfers': result, 'total': len(result)}), 200
