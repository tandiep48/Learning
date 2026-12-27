import os
import sys
from flask import Blueprint, request, jsonify

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from entity.translation.service import get_lesson_translations
from routes.auth.lesson_access import lesson_access_error

translation_bp = Blueprint('translation', __name__, url_prefix='/api/translation')


@translation_bp.route('/lesson', methods=['GET'])
def get_lesson_translation():
    hsk_level = request.args.get('hsk_level')
    lesson = request.args.get('lesson')
    if not hsk_level or not lesson:
        return jsonify({"error": "hsk_level and lesson are required"}), 400
    level = hsk_level.upper().removeprefix("HSK").removeprefix("H")
    denied = lesson_access_error(f"H{level}_{lesson}_1")
    if denied:
        return denied

    translations = get_lesson_translations(hsk_level, lesson)
    return jsonify({"translations": translations})
