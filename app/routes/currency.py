# app/routes/currency.py
# عملات الزبون للواجهة وتطبيق الموبايل (الإعداد نفسه في app/config.py: CURRENCIES و DEFAULT_CURRENCY).

from flask import Blueprint, jsonify

from app.services.currency_service import settings_payload
from app.utils import token_required

currency_bp = Blueprint('currency', __name__)


@currency_bp.route('/api/settings/currencies', methods=['GET'])
@token_required
def get_currencies(user):
    """{default, multi, currencies: [{code, name, symbol, decimals}]}"""
    return jsonify(settings_payload()), 200
