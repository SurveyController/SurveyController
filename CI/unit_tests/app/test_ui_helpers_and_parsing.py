from __future__ import annotations

from PySide6.QtCore import QAbstractAnimation
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import IndeterminateProgressRing

import software.ui.helpers.qfluent_compat as qfluent_compat


class UiHelperTests:
    def test_indeterminate_progress_ring_active_state_is_explicit(self, qtbot) -> None:
        parent = QWidget()
        parent.resize(240, 120)
        ring = IndeterminateProgressRing(parent, start=False)
        qtbot.addWidget(parent)
        parent.show()

        qfluent_compat.set_indeterminate_progress_ring_active(ring, True)
        assert ring.isVisible()
        assert ring.aniGroup.state() == QAbstractAnimation.State.Running

        qfluent_compat.set_indeterminate_progress_ring_active(ring, False)
        assert not ring.isVisible()
        assert ring.aniGroup.state() == QAbstractAnimation.State.Stopped
        assert ring.property("surveycontroller_active") is False

    def test_mask_dialog_parent_resolves_to_owner_window(self, qtbot, monkeypatch) -> None:
        window = QWidget()
        child = QWidget(window)
        qtbot.addWidget(window)

        assert qfluent_compat.resolve_mask_dialog_parent(child) is window
        monkeypatch.setattr(QApplication, "activeWindow", lambda: window)
        assert qfluent_compat.resolve_mask_dialog_parent(None) is window
