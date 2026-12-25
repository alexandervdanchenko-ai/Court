"""Temporary personal in-process version-transition hold.

No setting, environment variable, IPC request, idle probe or elapsed time can
release it. A future globally verified cross-process admission coordinator must
replace this contract before any in-app activation/restart/rollback is enabled.
Download/check remain available. No user DB access or activation side effect.
"""
HOLD_MESSAGE = ("Установка, откат и автоматический перезапуск временно недоступны: "
                "безопасная остановка всех связанных процессов ещё не подтверждена. "
                "Для обновления нужна отдельно проверенная установка после резервного "
                "копирования и подтверждения завершения всех операций.")


def activation_allowed():
    return False
