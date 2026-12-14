from PySide6.QtCore import QObject, Signal


class EngineSignals(QObject):
    state_changed = Signal(str, dict)  # state_name, context
    log = Signal(str, str)  # level, message
    progress = Signal(int, int)  # current, total
    error = Signal(str)
    login_required = Signal(str)  # reason
    courses_loaded = Signal(list)  # list of course dicts
    assignments_loaded = Signal(list)  # list of assignment dicts
    questions_loaded = Signal(list)  # list of question dicts
    answer_generated = Signal(dict)  # answer dict
    submitted = Signal(dict)  # result


signals = EngineSignals()
