"""Read-only local staff fixture window orchestration.

The only accepted data source is the existing strict Flask fixture reader.
No login, socket, URL, credentials, role override or mutation in this module.
A host clears the actual displayed rows before every manual action.
"""
from admin_client.staff_presenter import StaffFixturePresenter, StaffPageView
from admin_client.staff_readonly import ReadOnlyStaffReader


class StaffFixtureSession:
    def __init__(self, reader: ReadOnlyStaffReader, *, clear_display, display):
        self._presenter = StaffFixturePresenter(reader)
        self._clear_display = clear_display
        self._display = display
        self._closed = False

    def request(self, action, email=None):
        # This callback is the actual GUI clear, not just a model reset.
        # If it fails, do not request new data.
        self._clear_display()
        if self._closed:
            return self._publish(StaffPageView(notice="Локальный проверочный сеанс закрыт."))
        try:
            if action == "accounts":
                view = self._presenter.show_accounts(email=email)
            elif action == "payments" and email is None:
                view = self._presenter.show_payments()
            elif action == "next" and email is None:
                view = self._presenter.next_page()
            else:
                self._presenter.clear()
                view = StaffPageView(notice="Недопустимое действие режима чтения.")
        except Exception:
            # No exception body/raw response leaves the fixture reader.
            self._presenter.clear()
            view = StaffPageView(notice="Чтение не подтверждено. Данные скрыты.")
        return self._publish(view)

    def close(self):
        # Close only this local view; server logout/revocation is owned by the
        # test fixture, not a new POST or an invented authentication flow.
        self._clear_display()
        self._closed = True
        if self._presenter is not None:
            self._presenter.clear()
            self._presenter = None
        return self._publish(StaffPageView(notice="Локальный проверочный сеанс закрыт."))

    def _publish(self, view):
        try:
            self._display(view)
        except Exception:
            if self._presenter is not None:
                self._presenter.clear()
            self._clear_display()
            raise
        return view
